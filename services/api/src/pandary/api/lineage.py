from __future__ import annotations

import json
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal

from fastapi import APIRouter, Header, HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.api.lineage_crop import execute_node_crop
from pandary.api.lineage_facts import (
    _canonical_tag_names as _canonical_tag_names,
)
from pandary.api.lineage_facts import (
    _canonical_taxonomy_proposals as _canonical_taxonomy_proposals,
)
from pandary.api.lineage_facts import (
    _definitions,
    _quantity_for_node,
    _snapshot,
    _supersede_source_proposals,
)
from pandary.api.lineage_models import (
    CropRectInput as CropRectInput,
)
from pandary.api.lineage_models import (
    MergeSourceInput as MergeSourceInput,
)
from pandary.api.lineage_models import (
    NodeCropRequest as NodeCropRequest,
)
from pandary.api.lineage_models import (
    NodeLineageResult as NodeLineageResult,
)
from pandary.api.lineage_models import (
    NodeMergeRequest as NodeMergeRequest,
)
from pandary.api.lineage_models import (
    NodeSplitRequest as NodeSplitRequest,
)
from pandary.api.lineage_models import (
    SplitPartCropInput as SplitPartCropInput,
)
from pandary.api.lineage_models import (
    SplitPartInput as SplitPartInput,
)
from pandary.api.lineage_split import execute_node_split
from pandary.api.node_events import record_node_change as _record_node_change
from pandary.api.node_models import NodeDetail as NodeDetail
from pandary.db.base import JsonObject, JsonValue
from pandary.db.models import (
    AttributeDefinition,
    AuditEvent,
    Node,
    NodeAttributeValue,
    NodeBookBinding,
    NodeFieldValue,
    NodeKind,
    NodeLineageEvent,
    NodeLineageMember,
    NodeTag,
    NodeTaxonValue,
    ObservationNodeLink,
    Taxon,
)
from pandary.dependencies import CsrfPrincipal, DatabaseSession, SettingsDependency
from pandary.domain.loan_commands import IS_LOAN_PROPERTY
from pandary.domain.loans import LENT_TO_KEY
from pandary.domain.operations import (
    begin_idempotent_operation,
    complete_idempotent_operation,
    request_digest,
)
from pandary.domain.projection import project_catalogue_node
from pandary.domain.taxonomy import lock_category_tree

router = APIRouter(prefix="/nodes", tags=["catalogue", "review"])


@dataclass(frozen=True)
class _FieldCandidate:
    node_id: uuid.UUID
    value: JsonValue
    source_kind: str
    review_state: str
    confidence: Decimal | None
    evidence_observation_id: uuid.UUID | None
    source_value_id: uuid.UUID | None


def _json_key(value: JsonValue) -> str:
    return json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))


def _fact_rank(review_state: str, source_kind: str) -> tuple[int, int]:
    state_rank = {"edited": 4, "accepted": 3, "good_enough": 2, "proposed": 1}
    source_rank = {"user": 4, "lineage": 3, "tool": 2, "model": 1}
    return state_rank.get(review_state, 0), source_rank.get(source_kind, 0)


def _field_candidate(value: NodeFieldValue) -> _FieldCandidate:
    return _FieldCandidate(
        node_id=value.node_id,
        value=value.value,
        source_kind=value.source_kind,
        review_state=value.review_state,
        confidence=value.confidence,
        evidence_observation_id=value.evidence_observation_id,
        source_value_id=value.id,
    )


def _core_field_candidate(node: Node, value: str) -> _FieldCandidate:
    return _FieldCandidate(
        node_id=node.id,
        value=value,
        source_kind="capture",
        review_state="accepted",
        confidence=None,
        evidence_observation_id=None,
        source_value_id=None,
    )


def _conflict_entry(
    *,
    value_type: str,
    key: str,
    target_value: JsonValue | None,
    candidates: list[_FieldCandidate],
) -> JsonObject:
    return {
        "value_type": value_type,
        "key": key,
        "target": target_value,
        "sources": [
            {"node_id": str(candidate.node_id), "value": candidate.value}
            for candidate in candidates
        ],
    }


def _loan_to_carry(
    values: Iterable[NodeAttributeValue], definition_keys: Mapping[uuid.UUID, str]
) -> dict[str, NodeAttributeValue]:
    """The loan recorded last among merged records, whole.

    A loan is one fact in three properties: taking the borrower from one record and the
    return date from another would describe a loan that never was.
    """
    loans: dict[uuid.UUID, dict[str, NodeAttributeValue]] = {}
    for value in values:
        key = definition_keys[value.attribute_definition_id]
        loans.setdefault(value.node_id, {})[key] = value
    if not loans:
        return {}
    latest = max(
        loans,
        key=lambda node_id: (
            LENT_TO_KEY in loans[node_id],
            max(value.created_at for value in loans[node_id].values()),
            node_id,
        ),
    )
    return loans[latest]


async def _carry_merge_metadata(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    target: Node,
    sources: list[Node],
    summed_key: str | None,
    definition_keys: dict[uuid.UUID, str],
) -> tuple[list[JsonObject], dict[str, int], bool]:
    """Carry only unambiguous current metadata while preserving target authority."""

    source_ids = [node.id for node in sources]
    conflicts: list[JsonObject] = []
    carried = {"fields": 0, "attributes": 0, "taxons": 0, "tags": 0, "books": 0}
    carried_proposal = False

    target_field_rows = (
        await session.scalars(
            select(NodeFieldValue).where(
                NodeFieldValue.workspace_id == workspace_id,
                NodeFieldValue.node_id == target.id,
                NodeFieldValue.is_current,
                NodeFieldValue.review_state.not_in(["rejected", "superseded"]),
            )
        )
    ).all()
    source_field_rows = (
        await session.scalars(
            select(NodeFieldValue).where(
                NodeFieldValue.workspace_id == workspace_id,
                NodeFieldValue.node_id.in_(source_ids),
                NodeFieldValue.is_current,
                NodeFieldValue.review_state.not_in(["rejected", "superseded"]),
            )
        )
    ).all()
    target_fields = {value.field_key: _field_candidate(value) for value in target_field_rows}
    if "title" not in target_fields and target.provisional_name:
        target_fields["title"] = _core_field_candidate(target, target.provisional_name)
    if "description" not in target_fields and target.description:
        target_fields["description"] = _core_field_candidate(target, target.description)

    source_fields: dict[str, list[_FieldCandidate]] = {}
    source_field_keys = {(value.node_id, value.field_key) for value in source_field_rows}
    for source_field_row in source_field_rows:
        source_fields.setdefault(source_field_row.field_key, []).append(
            _field_candidate(source_field_row)
        )
    for node in sources:
        for field_key, core_value in (
            ("title", node.provisional_name),
            ("description", node.description),
        ):
            if core_value and (node.id, field_key) not in source_field_keys:
                source_fields.setdefault(field_key, []).append(
                    _core_field_candidate(node, core_value)
                )

    for field_key, field_candidates_for_key in sorted(source_fields.items()):
        target_candidate = target_fields.get(field_key)
        distinct = {_json_key(candidate.value) for candidate in field_candidates_for_key}
        if target_candidate is not None:
            if distinct - {_json_key(target_candidate.value)}:
                conflicts.append(
                    _conflict_entry(
                        value_type="field",
                        key=field_key,
                        target_value=target_candidate.value,
                        candidates=field_candidates_for_key,
                    )
                )
            continue
        if len(distinct) != 1:
            conflicts.append(
                _conflict_entry(
                    value_type="field",
                    key=field_key,
                    target_value=None,
                    candidates=field_candidates_for_key,
                )
            )
            continue
        chosen_field = max(
            field_candidates_for_key,
            key=lambda candidate: _fact_rank(candidate.review_state, candidate.source_kind),
        )
        session.add(
            NodeFieldValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=target.id,
                field_key=field_key,
                value=chosen_field.value,
                source_kind="lineage",
                confidence=chosen_field.confidence,
                review_state=chosen_field.review_state,
                evidence_observation_id=chosen_field.evidence_observation_id,
                supersedes_id=chosen_field.source_value_id,
                is_current=True,
            )
        )
        if field_key == "title" and isinstance(chosen_field.value, str):
            target.provisional_name = chosen_field.value
        elif field_key == "description" and isinstance(chosen_field.value, str):
            target.description = chosen_field.value
        carried["fields"] += 1
        carried_proposal = carried_proposal or chosen_field.review_state == "proposed"

    # A renamed property has a new definition with the same key, and values given
    # before and after the renaming are still values of one property.
    target_attributes = {
        definition_keys[value.attribute_definition_id]: value
        for value in (
            await session.scalars(
                select(NodeAttributeValue)
                .where(
                    NodeAttributeValue.workspace_id == workspace_id,
                    NodeAttributeValue.node_id == target.id,
                    NodeAttributeValue.is_current,
                    NodeAttributeValue.review_state.not_in(["rejected", "superseded"]),
                )
                .order_by(NodeAttributeValue.created_at, NodeAttributeValue.id)
            )
        ).all()
        if definition_keys[value.attribute_definition_id] != summed_key
    }
    source_attribute_rows = (
        await session.scalars(
            select(NodeAttributeValue).where(
                NodeAttributeValue.workspace_id == workspace_id,
                NodeAttributeValue.node_id.in_(source_ids),
                NodeAttributeValue.is_current,
                NodeAttributeValue.review_state.not_in(["rejected", "superseded"]),
            )
        )
    ).all()
    source_attributes: dict[str, list[NodeAttributeValue]] = {}
    for attribute_row in source_attribute_rows:
        if definition_keys[attribute_row.attribute_definition_id] == summed_key:
            continue
        source_attributes.setdefault(
            definition_keys[attribute_row.attribute_definition_id], []
        ).append(attribute_row)
    loan_definition_ids = set(
        await session.scalars(
            select(AttributeDefinition.id).where(
                AttributeDefinition.workspace_id == workspace_id, IS_LOAN_PROPERTY
            )
        )
    )
    target_has_loan = any(
        value.attribute_definition_id in loan_definition_ids for value in target_attributes.values()
    )
    carried_loan = (
        {}
        if target_has_loan
        else _loan_to_carry(
            [
                row
                for row in source_attribute_rows
                if row.attribute_definition_id in loan_definition_ids
            ],
            definition_keys,
        )
    )
    for key, attribute_candidates in source_attributes.items():
        target_attribute = target_attributes.get(key)
        distinct = {_json_key(attribute.value) for attribute in attribute_candidates}
        attribute_field_candidates = [
            _FieldCandidate(
                node_id=attribute.node_id,
                value=attribute.value,
                source_kind=attribute.source_kind,
                review_state=attribute.review_state,
                confidence=attribute.confidence,
                evidence_observation_id=attribute.evidence_observation_id,
                source_value_id=attribute.id,
            )
            for attribute in attribute_candidates
        ]
        if target_attribute is not None:
            if distinct - {_json_key(target_attribute.value)}:
                conflicts.append(
                    _conflict_entry(
                        value_type="attribute",
                        key=key,
                        target_value=target_attribute.value,
                        candidates=attribute_field_candidates,
                    )
                )
            continue
        if any(
            attribute.attribute_definition_id in loan_definition_ids
            for attribute in attribute_candidates
        ):
            chosen_attribute = carried_loan.get(key)
        elif len(distinct) == 1:
            chosen_attribute = max(
                attribute_candidates,
                key=lambda attribute: _fact_rank(attribute.review_state, attribute.source_kind),
            )
        else:
            chosen_attribute = None
        if chosen_attribute is None or distinct - {_json_key(chosen_attribute.value)}:
            conflicts.append(
                _conflict_entry(
                    value_type="attribute",
                    key=key,
                    target_value=chosen_attribute.value if chosen_attribute else None,
                    candidates=attribute_field_candidates,
                )
            )
        if chosen_attribute is None:
            continue
        session.add(
            NodeAttributeValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=target.id,
                attribute_definition_id=chosen_attribute.attribute_definition_id,
                value=chosen_attribute.value,
                normalized_text=chosen_attribute.normalized_text,
                numeric_value=chosen_attribute.numeric_value,
                boolean_value=chosen_attribute.boolean_value,
                date_value=chosen_attribute.date_value,
                unit=chosen_attribute.unit,
                source_kind="lineage",
                confidence=chosen_attribute.confidence,
                review_state=chosen_attribute.review_state,
                evidence_observation_id=chosen_attribute.evidence_observation_id,
                supersedes_id=chosen_attribute.id,
                is_current=True,
            )
        )
        carried["attributes"] += 1
        carried_proposal = carried_proposal or chosen_attribute.review_state == "proposed"

    target_taxon_ids = set(
        (
            await session.scalars(
                select(NodeTaxonValue.taxon_id).where(
                    NodeTaxonValue.workspace_id == workspace_id,
                    NodeTaxonValue.node_id == target.id,
                    NodeTaxonValue.is_current,
                    NodeTaxonValue.review_state.not_in(["rejected", "superseded"]),
                )
            )
        ).all()
    )
    source_taxon_rows = (
        await session.scalars(
            select(NodeTaxonValue)
            .join(Taxon, Taxon.id == NodeTaxonValue.taxon_id)
            .where(
                NodeTaxonValue.workspace_id == workspace_id,
                Taxon.workspace_id == workspace_id,
                Taxon.governance_state == "governed",
                Taxon.archived_at.is_(None),
                NodeTaxonValue.node_id.in_(source_ids),
                NodeTaxonValue.is_current,
                NodeTaxonValue.review_state.not_in(["rejected", "superseded"]),
            )
        )
    ).all()
    source_taxons: dict[uuid.UUID, list[NodeTaxonValue]] = {}
    for taxon_row in source_taxon_rows:
        source_taxons.setdefault(taxon_row.taxon_id, []).append(taxon_row)
    for taxon_id, taxon_candidates in source_taxons.items():
        if taxon_id in target_taxon_ids:
            continue
        chosen_taxon = max(
            taxon_candidates,
            key=lambda taxon: _fact_rank(taxon.review_state, taxon.source_kind),
        )
        session.add(
            NodeTaxonValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=target.id,
                taxon_id=taxon_id,
                source_kind="lineage",
                confidence=chosen_taxon.confidence,
                review_state=chosen_taxon.review_state,
                evidence_observation_id=chosen_taxon.evidence_observation_id,
                supersedes_id=chosen_taxon.id,
                is_current=True,
            )
        )
        carried["taxons"] += 1
        carried_proposal = carried_proposal or chosen_taxon.review_state == "proposed"

    target_tags = {
        value.tag_id: value
        for value in (
            await session.scalars(
                select(NodeTag).where(
                    NodeTag.workspace_id == workspace_id,
                    NodeTag.node_id == target.id,
                )
            )
        ).all()
    }
    source_tag_rows = (
        await session.scalars(
            select(NodeTag).where(
                NodeTag.workspace_id == workspace_id,
                NodeTag.node_id.in_(source_ids),
                NodeTag.review_state.not_in(["rejected", "superseded"]),
            )
        )
    ).all()
    source_tags: dict[uuid.UUID, list[NodeTag]] = {}
    for tag_row in source_tag_rows:
        source_tags.setdefault(tag_row.tag_id, []).append(tag_row)
    for tag_id, tag_candidates in source_tags.items():
        if tag_id in target_tags:
            continue
        chosen_tag = max(
            tag_candidates,
            key=lambda tag: _fact_rank(tag.review_state, tag.source_kind),
        )
        session.add(
            NodeTag(
                workspace_id=workspace_id,
                node_id=target.id,
                tag_id=tag_id,
                source_kind="lineage",
                review_state=chosen_tag.review_state,
            )
        )
        carried["tags"] += 1
        carried_proposal = carried_proposal or chosen_tag.review_state == "proposed"

    target_book = await session.scalar(
        select(NodeBookBinding).where(
            NodeBookBinding.workspace_id == workspace_id,
            NodeBookBinding.node_id == target.id,
            NodeBookBinding.is_current,
            NodeBookBinding.review_state.not_in(["rejected", "superseded"]),
        )
    )
    source_books = list(
        (
            await session.scalars(
                select(NodeBookBinding).where(
                    NodeBookBinding.workspace_id == workspace_id,
                    NodeBookBinding.node_id.in_(source_ids),
                    NodeBookBinding.is_current,
                    NodeBookBinding.review_state.not_in(["rejected", "superseded"]),
                )
            )
        ).all()
    )
    if source_books:
        edition_ids = {value.edition_id for value in source_books}
        if target_book is not None:
            if edition_ids - {target_book.edition_id}:
                conflicts.append(
                    {
                        "value_type": "book",
                        "key": "edition_id",
                        "target": str(target_book.edition_id),
                        "sources": [
                            {
                                "node_id": str(value.node_id),
                                "value": str(value.edition_id),
                            }
                            for value in source_books
                        ],
                    }
                )
        elif len(edition_ids) > 1:
            conflicts.append(
                {
                    "value_type": "book",
                    "key": "edition_id",
                    "target": None,
                    "sources": [
                        {"node_id": str(value.node_id), "value": str(value.edition_id)}
                        for value in source_books
                    ],
                }
            )
        else:
            chosen_book = max(
                source_books,
                key=lambda book: _fact_rank(book.review_state, book.source_kind),
            )
            session.add(
                NodeBookBinding(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=target.id,
                    edition_id=chosen_book.edition_id,
                    source_kind="lineage",
                    confidence=chosen_book.confidence,
                    review_state=chosen_book.review_state,
                    evidence_observation_id=chosen_book.evidence_observation_id,
                    supersedes_id=chosen_book.id,
                    is_current=True,
                )
            )
            carried["books"] += 1
            carried_proposal = carried_proposal or chosen_book.review_state == "proposed"

    return conflicts, carried, carried_proposal


@router.post("/{node_id}/split", response_model=NodeLineageResult)
async def split_node(
    node_id: uuid.UUID,
    request: NodeSplitRequest,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> NodeLineageResult:
    command_result = await execute_node_split(
        node_id=node_id,
        request=request,
        principal=principal,
        session=session,
        settings=settings,
        idempotency_key=idempotency_key,
    )
    if command_result.commit_required:
        await session.commit()
    return command_result.response


@router.post("/{node_id}/crop", response_model=NodeDetail)
async def crop_node(
    node_id: uuid.UUID,
    request: NodeCropRequest,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> NodeDetail:
    command_result = await execute_node_crop(
        node_id=node_id,
        request=request,
        principal=principal,
        session=session,
        settings=settings,
        idempotency_key=idempotency_key,
    )
    if command_result.commit_required:
        await session.commit()
    return command_result.response


@router.post("/{node_id}/merge", response_model=NodeLineageResult)
async def merge_nodes(
    node_id: uuid.UUID,
    request: NodeMergeRequest,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> NodeLineageResult:
    if node_id in {source.id for source in request.sources}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The merge target cannot also be a source",
        )
    serialized = request.model_dump_json(exclude={"operation_id"}, exclude_none=False).encode()
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:node-lineage",
        idempotency_key=idempotency_key or str(request.operation_id),
        http_method="POST",
        request_path=f"/api/v1/nodes/{node_id}/merge",
        digest=request_digest(f"{node_id}:".encode() + serialized),
    )
    if attempt.replay_body is not None:
        return NodeLineageResult.model_validate(attempt.replay_body)

    await lock_category_tree(session, principal.workspace_id)

    requested_ids = [node_id, *(source.id for source in request.sources)]
    locked_nodes = list(
        (
            await session.scalars(
                select(Node)
                .where(
                    Node.workspace_id == principal.workspace_id,
                    Node.id.in_(requested_ids),
                    Node.deleted_at.is_(None),
                )
                .order_by(Node.id)
                .with_for_update()
            )
        ).all()
    )
    nodes_by_id = {node.id: node for node in locked_nodes}
    if set(nodes_by_id) != set(requested_ids):
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Record not found")
    target = nodes_by_id[node_id]
    sources = [nodes_by_id[source.id] for source in request.sources]
    archived_ids = [str(node.id) for node in locked_nodes if node.archived_at is not None]
    if archived_ids:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "record_archived", "record_ids": archived_ids},
        )

    expected_versions = {
        node_id: request.expected_version,
        **{source.id: source.expected_version for source in request.sources},
    }
    version_conflicts = [
        {
            "node_id": str(node.id),
            "expected_version": expected_versions[node.id],
            "current_version": node.version,
        }
        for node in locked_nodes
        if node.version != expected_versions[node.id]
    ]
    if version_conflicts:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "version_conflict", "records": version_conflicts},
        )
    child_parent_ids = set(
        (
            await session.scalars(
                select(Node.parent_id).where(
                    Node.workspace_id == principal.workspace_id,
                    Node.parent_id.in_(requested_ids),
                    Node.deleted_at.is_(None),
                )
            )
        ).all()
    )
    if child_parent_ids:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "non_leaf_merge",
                "record_ids": sorted(str(value) for value in child_parent_ids if value is not None),
            },
        )
    if {node.kind_id for node in locked_nodes} != {target.kind_id}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Merge records must have the same kind",
        )
    target_kind = await session.scalar(
        select(NodeKind).where(
            NodeKind.workspace_id == principal.workspace_id,
            NodeKind.id == target.kind_id,
        )
    )
    if target_kind is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Record kind is missing")

    definitions = await _definitions(session, principal.workspace_id)
    definition_keys = {
        row.id: row.stable_key
        for row in await session.execute(
            select(AttributeDefinition.id, AttributeDefinition.stable_key).where(
                AttributeDefinition.workspace_id == principal.workspace_id
            )
        )
    }
    quantity_definition = definitions.get("quantity")
    quantities: dict[uuid.UUID, int | None] = {}
    for node in locked_nodes:
        quantities[node.id] = await _quantity_for_node(
            session,
            workspace_id=principal.workspace_id,
            node_id=node.id,
            definition=quantity_definition,
        )
    source_snapshots = {
        source.id: _snapshot(source, target_kind.stable_key, quantities[source.id])
        for source in sources
    }
    target_snapshot = _snapshot(target, target_kind.stable_key, quantities[target.id])

    now = datetime.now(UTC)
    event = NodeLineageEvent(
        id=uuid.uuid7(),
        workspace_id=principal.workspace_id,
        operation_id=request.operation_id,
        event_type="merge",
        actor_account_id=principal.account_id,
        device_id=principal.device_id,
        occurred_at=now,
        detail={
            "combine_quantity": request.combine_quantity,
            "note": request.note,
        },
    )
    session.add(event)
    await session.flush()

    target_observation_ids = set(
        (
            await session.scalars(
                select(ObservationNodeLink.observation_id).where(
                    ObservationNodeLink.workspace_id == principal.workspace_id,
                    ObservationNodeLink.node_id == target.id,
                )
            )
        ).all()
    )
    source_links = list(
        (
            await session.scalars(
                select(ObservationNodeLink)
                .where(
                    ObservationNodeLink.workspace_id == principal.workspace_id,
                    ObservationNodeLink.node_id.in_([source.id for source in sources]),
                )
                .order_by(ObservationNodeLink.created_at, ObservationNodeLink.observation_id)
            )
        ).all()
    )
    evidence_added = 0
    for link in source_links:
        if link.observation_id in target_observation_ids:
            continue
        session.add(
            ObservationNodeLink(
                workspace_id=principal.workspace_id,
                observation_id=link.observation_id,
                node_id=target.id,
                role="merged",
                source_kind="lineage",
                lineage_event_id=event.id,
                created_at=now,
            )
        )
        target_observation_ids.add(link.observation_id)
        evidence_added += 1

    conflicts, carried, carried_proposal = await _carry_merge_metadata(
        session,
        workspace_id=principal.workspace_id,
        target=target,
        sources=sources,
        summed_key=quantity_definition.stable_key if quantity_definition is not None else None,
        definition_keys=definition_keys,
    )

    source_representatives = {
        source.representative_media_id
        for source in sources
        if source.representative_media_id is not None
    }
    if target.representative_media_id is not None:
        different_representatives = source_representatives - {target.representative_media_id}
        if different_representatives:
            conflicts.append(
                {
                    "value_type": "representative_media",
                    "key": "representative_media_id",
                    "target": str(target.representative_media_id),
                    "sources": [str(value) for value in sorted(different_representatives)],
                }
            )
    elif len(source_representatives) == 1:
        target.representative_media_id = next(iter(source_representatives))
        selected_sources = [
            source.representative_media_source
            for source in sources
            if source.representative_media_id == target.representative_media_id
        ]
        target.representative_media_source = (
            "manual"
            if "manual" in selected_sources
            else "automatic"
            if all(source == "automatic" for source in selected_sources)
            else "unknown"
        )
        carried["representative_media"] = 1
    elif len(source_representatives) > 1:
        conflicts.append(
            {
                "value_type": "representative_media",
                "key": "representative_media_id",
                "target": None,
                "sources": [str(value) for value in sorted(source_representatives)],
            }
        )

    merged_quantity = quantities[target.id]
    if request.combine_quantity:
        if quantity_definition is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The workspace does not have an active quantity definition",
            )
        # A record without a count is one thing; a count of 0 is none.
        counts = [quantities[node.id] for node in [target, *sources]]
        merged_quantity = sum(1 if count is None else count for count in counts)
        current_quantities = (
            await session.scalars(
                select(NodeAttributeValue)
                .join(
                    AttributeDefinition,
                    AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
                )
                .where(
                    NodeAttributeValue.workspace_id == principal.workspace_id,
                    NodeAttributeValue.node_id == target.id,
                    AttributeDefinition.stable_key == quantity_definition.stable_key,
                    NodeAttributeValue.is_current,
                )
                .order_by(NodeAttributeValue.created_at.desc())
            )
        ).all()
        for current_quantity in current_quantities:
            current_quantity.is_current = False
            current_quantity.review_state = "superseded"
        await session.flush()
        session.add(
            NodeAttributeValue(
                id=uuid.uuid7(),
                workspace_id=principal.workspace_id,
                node_id=target.id,
                attribute_definition_id=quantity_definition.id,
                value=merged_quantity,
                normalized_text=str(merged_quantity),
                numeric_value=Decimal(merged_quantity),
                source_kind="user",
                confidence=None,
                review_state="accepted",
                supersedes_id=current_quantities[0].id if current_quantities else None,
                is_current=True,
            )
        )
        carried["quantity"] = 1

    if carried_proposal:
        target.record_state = "needs_review"
    target.version += 1
    for source in sources:
        source.archived_at = now
        source.record_state = "archived"
        source.version += 1
        await _supersede_source_proposals(
            session,
            workspace_id=principal.workspace_id,
            node_id=source.id,
        )

    session.add(
        NodeLineageMember(
            workspace_id=principal.workspace_id,
            event_id=event.id,
            node_id=target.id,
            role="target",
            position=0,
            snapshot=target_snapshot,
        )
    )
    session.add_all(
        [
            NodeLineageMember(
                workspace_id=principal.workspace_id,
                event_id=event.id,
                node_id=source.id,
                role="source",
                position=position,
                snapshot=source_snapshots[source.id],
            )
            for position, source in enumerate(sources)
        ]
    )
    session.add(
        NodeLineageMember(
            workspace_id=principal.workspace_id,
            event_id=event.id,
            node_id=target.id,
            role="result",
            position=0,
            snapshot=_snapshot(target, target_kind.stable_key, merged_quantity),
        )
    )
    event.detail = {
        **event.detail,
        "source_node_ids": [str(source.id) for source in sources],
        "target_node_id": str(target.id),
        "evidence_links_added": evidence_added,
        "carried": carried,
        "conflicts": conflicts,
        "merged_quantity": merged_quantity if request.combine_quantity else None,
    }

    target_operation_id = uuid.uuid5(request.operation_id, f"target:{target.id}")
    _record_node_change(
        session,
        node=target,
        principal=principal,
        operation="merge_target_updated",
        operation_id=target_operation_id,
        changed_fields={
            "lineage_event_id": str(event.id),
            "source_node_ids": [str(source.id) for source in sources],
            "evidence_links_added": evidence_added,
            "metadata_conflicts": len(conflicts),
            "quantity": merged_quantity if request.combine_quantity else None,
        },
    )
    for source in sources:
        _record_node_change(
            session,
            node=source,
            principal=principal,
            operation="merge_source_archived",
            operation_id=uuid.uuid5(request.operation_id, f"source:{source.id}"),
            changed_fields={
                "lineage_event_id": str(event.id),
                "target_node_id": str(target.id),
            },
        )
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action="node_lineage.merge",
            subject_type="node_lineage_event",
            subject_id=event.id,
            operation_id=request.operation_id,
            detail={
                "target_node_id": str(target.id),
                "source_node_ids": [str(source.id) for source in sources],
                "metadata_conflicts": len(conflicts),
            },
            occurred_at=now,
        )
    )
    await session.flush()
    for affected_node in [target, *sources]:
        await project_catalogue_node(
            session,
            workspace_id=principal.workspace_id,
            node_id=affected_node.id,
            source_version=affected_node.version,
        )

    response = NodeLineageResult(
        event_id=event.id,
        operation_id=request.operation_id,
        event_type="merge",
        source_node_ids=[source.id for source in sources],
        result_node_ids=[target.id],
        target_node_id=target.id,
    )
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="node_lineage_event",
        resource_id=event.id,
    )
    await session.commit()
    return response
