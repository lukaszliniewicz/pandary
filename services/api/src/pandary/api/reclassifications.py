import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Literal, cast

from fastapi import APIRouter, HTTPException, Query, Response, status
from sqlalchemy import exists, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.api.metadata import _normalized_attribute_parts, _validate_attribute_value
from pandary.api.pagination import (
    MAX_PAGE_SIZE,
    CursorQuery,
    decode_cursor,
    newest_first,
    page_of,
)
from pandary.api.reclassification_models import (
    NodeReclassificationDecisionRequest as NodeReclassificationDecisionRequest,
)
from pandary.api.reclassification_models import (
    NodeReclassificationList as NodeReclassificationList,
)
from pandary.api.reclassification_models import (
    NodeReclassificationRequest as NodeReclassificationRequest,
)
from pandary.api.reclassification_models import (
    NodeReclassificationView as NodeReclassificationView,
)
from pandary.api.reclassification_models import (
    ReclassificationAttributeOverride as ReclassificationAttributeOverride,
)
from pandary.api.reclassification_models import (
    ReclassificationEvidenceMediaView as ReclassificationEvidenceMediaView,
)
from pandary.api.reclassification_models import (
    ReclassificationFieldOverrides as ReclassificationFieldOverrides,
)
from pandary.api.reclassification_models import (
    ReclassificationOverrides as ReclassificationOverrides,
)
from pandary.api.reclassification_values import (
    _RECLASSIFICATION_FIELD_KEYS as _RECLASSIFICATION_FIELD_KEYS,
)
from pandary.api.reclassification_values import (
    _candidate_stage_run_id as _candidate_stage_run_id,
)
from pandary.api.reclassification_values import (
    _candidate_target as _candidate_target,
)
from pandary.api.reclassification_values import (
    _CandidateTarget as _CandidateTarget,
)
from pandary.api.reclassification_values import (
    _CategorySelection as _CategorySelection,
)
from pandary.api.reclassification_values import (
    _decision_request_digest as _decision_request_digest,
)
from pandary.api.reclassification_values import (
    _request_digest as _request_digest,
)
from pandary.api.reclassification_values import (
    _semantic_baseline_digest as _semantic_baseline_digest,
)
from pandary.api.reclassification_values import (
    _semantic_entries as _semantic_entries,
)
from pandary.api.reclassification_values import (
    _with_reviewer_overrides as _with_reviewer_overrides,
)
from pandary.db.base import JsonObject
from pandary.db.models import (
    AttributeDefinition,
    AuditEvent,
    CatalogueDocument,
    ChangeEvent,
    MediaAsset,
    Node,
    NodeAttributeValue,
    NodeDecompositionProposal,
    NodeFieldValue,
    NodeKind,
    NodeKindAttribute,
    NodeReclassificationSet,
    NodeTag,
    NodeTaxonValue,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    ProcessingProfileRevision,
    ProcessingRun,
    ProcessingStageRevision,
    ReviewDecision,
    Tag,
    Taxon,
)
from pandary.dependencies import CsrfPrincipal, DatabaseSession, PrincipalDependency, role_allows
from pandary.domain.operations import (
    begin_idempotent_operation,
    complete_idempotent_operation,
    enqueue_outbox,
)
from pandary.domain.projection import project_catalogue_node
from pandary.domain.tags import normalized_tag_name, resolve_tag
from pandary.domain.taxonomy import lock_category_tree, resolve_taxon_path
from pandary.processing.proposals import (
    AttributeProposal,
    TaxonomyProposal,
    ValueProposal,
)
from pandary.processing.scheduling import (
    ProcessingProfileUnavailable,
    enqueue_processing_run,
    load_active_profile_revision,
    load_capture_default_revision,
    require_available_observation_media,
)
from pandary.texts import phrase

router = APIRouter(tags=["reclassifications"])

# The chosen capture is the problem, so choosing another one helps.
SOURCE_UNUSABLE = "source_unusable"

ReclassificationState = Literal["generating", "proposed", "accepted", "rejected", "stale", "failed"]

_TERMINAL_RUN_STATES = frozenset(
    {"succeeded", "partially_succeeded", "needs_review", "failed_permanent", "cancelled"}
)


@dataclass(frozen=True, slots=True)
class _ReclassificationNodeContext:
    title: str
    kind: str
    representative_media_id: uuid.UUID | None


async def _lock_node(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 13))"),
        {"key": f"node-reclassification:{workspace_id}:{node_id}"},
    )


async def _load_ready_node_and_observation(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    observation_id: uuid.UUID,
) -> tuple[Node, Observation]:
    node = await session.scalar(
        select(Node).where(Node.id == node_id, Node.workspace_id == workspace_id).with_for_update()
    )
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    if node.record_state != "ready" or node.archived_at is not None or node.deleted_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only an active ready record can be reclassified",
        )
    observation = await session.scalar(
        select(Observation)
        .where(Observation.id == observation_id, Observation.workspace_id == workspace_id)
        .with_for_update()
    )
    if observation is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": SOURCE_UNUSABLE,
                "message": "The source observation is unavailable in this workspace",
            },
        )
    linked = observation.node_id == node.id
    if not linked:
        linked = (
            await session.scalar(
                select(ObservationNodeLink.node_id).where(
                    ObservationNodeLink.workspace_id == workspace_id,
                    ObservationNodeLink.observation_id == observation.id,
                    ObservationNodeLink.node_id == node.id,
                )
            )
        ) is not None
    if not linked:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": SOURCE_UNUSABLE,
                "message": "The source observation is not linked to this ready record",
            },
        )
    return node, observation


async def _require_no_current_ordinary_proposals(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
) -> None:
    proposal_statements = (
        select(NodeFieldValue.id).where(
            NodeFieldValue.workspace_id == workspace_id,
            NodeFieldValue.node_id == node_id,
            NodeFieldValue.is_current,
            NodeFieldValue.review_state == "proposed",
        ),
        select(NodeAttributeValue.id).where(
            NodeAttributeValue.workspace_id == workspace_id,
            NodeAttributeValue.node_id == node_id,
            NodeAttributeValue.is_current,
            NodeAttributeValue.review_state == "proposed",
        ),
        select(NodeTaxonValue.id).where(
            NodeTaxonValue.workspace_id == workspace_id,
            NodeTaxonValue.node_id == node_id,
            NodeTaxonValue.is_current,
            NodeTaxonValue.review_state == "proposed",
        ),
        select(NodeTag.node_id).where(
            NodeTag.workspace_id == workspace_id,
            NodeTag.node_id == node_id,
            NodeTag.review_state == "proposed",
        ),
        select(NodeDecompositionProposal.id).where(
            NodeDecompositionProposal.workspace_id == workspace_id,
            NodeDecompositionProposal.node_id == node_id,
            NodeDecompositionProposal.is_current,
            NodeDecompositionProposal.review_state == "proposed",
        ),
    )
    for statement in proposal_statements:
        if await session.scalar(select(exists(statement))):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Resolve the record's current review proposals before reclassifying it",
            )


async def _available_evidence_manifest(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    observation_id: uuid.UUID,
) -> JsonObject:
    rows = (
        await session.execute(
            select(ObservationMedia, MediaAsset)
            .join(
                MediaAsset,
                (MediaAsset.id == ObservationMedia.media_asset_id)
                & (MediaAsset.workspace_id == ObservationMedia.workspace_id),
            )
            .where(
                ObservationMedia.workspace_id == workspace_id,
                ObservationMedia.observation_id == observation_id,
            )
            .order_by(ObservationMedia.position, ObservationMedia.media_asset_id)
            .with_for_update()
        )
    ).all()
    unavailable = [media.id for _, media in rows if media.status != "available"]
    if unavailable:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="All source observation media must be available before reclassification",
        )
    media: list[dict[str, object]] = [
        {
            "media_asset_id": str(asset.id),
            "sha256": asset.sha256,
            "mime_type": asset.mime_type,
            "byte_size": asset.byte_size,
            "role": association.role,
            "position": association.position,
        }
        for association, asset in rows
    ]
    return {"media": media}


async def _baseline_snapshot(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node: Node,
) -> tuple[JsonObject, str]:
    fields = list(
        (
            await session.scalars(
                select(NodeFieldValue)
                .where(
                    NodeFieldValue.workspace_id == workspace_id,
                    NodeFieldValue.node_id == node.id,
                    NodeFieldValue.is_current,
                    NodeFieldValue.review_state.not_in(["rejected", "superseded"]),
                )
                .order_by(NodeFieldValue.field_key, NodeFieldValue.id)
                .with_for_update()
            )
        ).all()
    )
    attribute_rows = (
        await session.execute(
            select(NodeAttributeValue, AttributeDefinition)
            .join(
                AttributeDefinition,
                (AttributeDefinition.id == NodeAttributeValue.attribute_definition_id)
                & (AttributeDefinition.workspace_id == NodeAttributeValue.workspace_id),
            )
            .where(
                NodeAttributeValue.workspace_id == workspace_id,
                NodeAttributeValue.node_id == node.id,
                NodeAttributeValue.is_current,
                NodeAttributeValue.review_state.not_in(["rejected", "superseded"]),
            )
            .order_by(AttributeDefinition.stable_key, NodeAttributeValue.id)
            .with_for_update(of=NodeAttributeValue)
        )
    ).all()
    taxonomy_rows = (
        await session.execute(
            select(NodeTaxonValue, Taxon)
            .join(
                Taxon,
                (Taxon.id == NodeTaxonValue.taxon_id)
                & (Taxon.workspace_id == NodeTaxonValue.workspace_id),
            )
            .where(
                NodeTaxonValue.workspace_id == workspace_id,
                NodeTaxonValue.node_id == node.id,
                NodeTaxonValue.is_current,
                NodeTaxonValue.review_state.not_in(["rejected", "superseded"]),
            )
            .order_by(Taxon.stable_key, NodeTaxonValue.id)
            .with_for_update(of=NodeTaxonValue)
        )
    ).all()
    tag_rows = (
        await session.execute(
            select(NodeTag, Tag)
            .join(
                Tag,
                (Tag.id == NodeTag.tag_id) & (Tag.workspace_id == NodeTag.workspace_id),
            )
            .where(NodeTag.workspace_id == workspace_id, NodeTag.node_id == node.id)
            .order_by(Tag.normalized_name, Tag.id)
            .with_for_update(of=NodeTag)
        )
    ).all()
    snapshot: JsonObject = {
        "node": {
            "id": str(node.id),
            "record_state": node.record_state,
            "version": node.version,
            "provisional_name": node.provisional_name,
            "description": node.description,
            "properties": node.properties,
            "representative_media_id": (
                str(node.representative_media_id)
                if node.representative_media_id is not None
                else None
            ),
        },
        "fields": [
            {
                "id": str(value.id),
                "key": value.field_key,
                "value": value.value,
                "confidence": float(value.confidence) if value.confidence is not None else None,
                "source_kind": value.source_kind,
                "review_state": value.review_state,
            }
            for value in fields
        ],
        "attributes": [
            {
                "id": str(value.id),
                "definition_id": str(definition.id),
                "key": definition.stable_key,
                "value": value.value,
                "unit": value.unit,
                "confidence": float(value.confidence) if value.confidence is not None else None,
                "source_kind": value.source_kind,
                "review_state": value.review_state,
            }
            for value, definition in attribute_rows
        ],
        "taxonomy": [
            {
                "id": str(value.id),
                "taxon_id": str(taxon.id),
                "stable_key": taxon.stable_key,
                "display_name": taxon.display_name,
                "confidence": float(value.confidence) if value.confidence is not None else None,
                "source_kind": value.source_kind,
                "review_state": value.review_state,
            }
            for value, taxon in taxonomy_rows
        ],
        "tags": [
            {
                "tag_id": str(tag.id),
                "name": tag.name,
                "normalized_name": tag.normalized_name,
                "source_kind": value.source_kind,
                "review_state": value.review_state,
            }
            for value, tag in tag_rows
        ],
    }
    return snapshot, _semantic_baseline_digest(snapshot)


def _run_targets_node(run: ProcessingRun, *, node_id: uuid.UUID, observation: Observation) -> bool:
    configured_target = run.input_manifest.get("target_node_id")
    return configured_target == str(node_id) or (
        configured_target is None and observation.node_id == node_id
    )


async def _source_run(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    observation: Observation,
) -> ProcessingRun | None:
    candidates = list(
        (
            await session.scalars(
                select(ProcessingRun)
                .where(
                    ProcessingRun.workspace_id == workspace_id,
                    ProcessingRun.observation_id == observation.id,
                    ProcessingRun.state.in_(_TERMINAL_RUN_STATES),
                    ProcessingRun.input_manifest["source"].as_string() != "node_reclassification",
                )
                .order_by(ProcessingRun.created_at, ProcessingRun.id)
            )
        ).all()
    )
    exact = [
        run
        for run in candidates
        if _run_targets_node(run, node_id=node_id, observation=observation)
    ]
    return exact[0] if len(exact) == 1 else None


async def _resolve_profile_revision(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    request: NodeReclassificationRequest,
    source_run: ProcessingRun | None,
) -> ProcessingProfileRevision:
    if request.profile_revision_id is not None:
        try:
            return await load_active_profile_revision(
                session,
                workspace_id=workspace_id,
                revision_id=request.profile_revision_id,
            )
        except ProcessingProfileUnavailable as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(error),
            ) from error
    if source_run is not None:
        revision = await session.scalar(
            select(ProcessingProfileRevision).where(
                ProcessingProfileRevision.id == source_run.profile_revision_id,
                ProcessingProfileRevision.workspace_id == workspace_id,
            )
        )
        # A source profile with several stages (document support, for one) cannot
        # reclassify; the capture default still can.
        if revision is not None and await _stage_count(session, workspace_id, revision.id) == 1:
            return revision
    revision = await load_capture_default_revision(session, workspace_id=workspace_id)
    if revision is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="No workspace capture default is configured for reclassification",
        )
    return revision


async def _stage_count(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    profile_revision_id: uuid.UUID,
) -> int:
    return int(
        await session.scalar(
            select(func.count(ProcessingStageRevision.id)).where(
                ProcessingStageRevision.workspace_id == workspace_id,
                ProcessingStageRevision.profile_revision_id == profile_revision_id,
            )
        )
        or 0
    )


async def _require_single_stage_profile(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    profile_revision_id: uuid.UUID,
) -> None:
    count = await _stage_count(session, workspace_id, profile_revision_id)
    if count != 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=phrase(
                "This processing profile has {count} stages; reclassification needs a "
                "profile with exactly one catalogue stage",
                count=count,
            ),
        )


async def _node_contexts(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    record_ids: set[uuid.UUID],
) -> dict[uuid.UUID, _ReclassificationNodeContext]:
    """Load the list/detail node presentation fields in one workspace-scoped query."""

    if not record_ids:
        return {}
    rows = (
        await session.execute(
            select(NodeReclassificationSet.id, Node, NodeKind, CatalogueDocument)
            .join(
                Node,
                (Node.id == NodeReclassificationSet.node_id)
                & (Node.workspace_id == NodeReclassificationSet.workspace_id),
            )
            .join(
                NodeKind,
                (NodeKind.id == Node.kind_id) & (NodeKind.workspace_id == Node.workspace_id),
            )
            .outerjoin(
                CatalogueDocument,
                (CatalogueDocument.node_id == Node.id)
                & (CatalogueDocument.workspace_id == Node.workspace_id),
            )
            .where(
                NodeReclassificationSet.workspace_id == workspace_id,
                NodeReclassificationSet.id.in_(record_ids),
                Node.workspace_id == workspace_id,
                Node.deleted_at.is_(None),
                NodeKind.workspace_id == workspace_id,
            )
        )
    ).all()
    return {
        record_id: _ReclassificationNodeContext(
            title=(
                document.title
                if document is not None and document.title
                else node.provisional_name or f"Unnamed {kind.display_name.casefold()}"
            ),
            kind=kind.stable_key,
            representative_media_id=(
                document.representative_media_id
                if document is not None and document.representative_media_id is not None
                else node.representative_media_id
            ),
        )
        for record_id, node, kind, document in rows
    }


async def _node_context(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    record_id: uuid.UUID,
) -> _ReclassificationNodeContext:
    context = (
        await _node_contexts(
            session,
            workspace_id=workspace_id,
            record_ids={record_id},
        )
    ).get(record_id)
    if context is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Reclassification not found"
        )
    return context


def _view(
    record: NodeReclassificationSet,
    *,
    context: _ReclassificationNodeContext,
    reused: bool = False,
) -> NodeReclassificationView:
    raw_media = record.evidence_manifest.get("media")
    evidence_media: list[ReclassificationEvidenceMediaView] = []
    if isinstance(raw_media, list):
        for entry in raw_media:
            if not (
                isinstance(entry, dict)
                and isinstance(entry.get("media_asset_id"), str)
                and isinstance(entry.get("mime_type"), str)
                and isinstance(entry.get("role"), str)
                and isinstance(entry.get("position"), int)
            ):
                continue
            try:
                media_asset_id = uuid.UUID(entry["media_asset_id"])
            except ValueError:
                continue
            evidence_media.append(
                ReclassificationEvidenceMediaView(
                    media_asset_id=media_asset_id,
                    mime_type=entry["mime_type"],
                    role=entry["role"],
                    position=entry["position"],
                )
            )
    if record.processing_run_id is None:
        raise RuntimeError("Reclassification set has no processing run")
    return NodeReclassificationView(
        id=record.id,
        node_id=record.node_id,
        node_title=context.title,
        node_kind=context.kind,
        representative_media_id=context.representative_media_id,
        representative_media_url=(
            f"/api/v1/media/assets/{context.representative_media_id}"
            if context.representative_media_id is not None
            else None
        ),
        source_observation_id=record.source_observation_id,
        source_processing_run_id=record.source_processing_run_id,
        processing_run_id=record.processing_run_id,
        profile_revision_id=record.profile_revision_id,
        state=record.state,
        correction_note=record.correction_note,
        evidence_media=evidence_media,
        baseline_node_version=record.baseline_node_version,
        baseline_snapshot=record.baseline_snapshot,
        candidate_snapshot=record.candidate_snapshot,
        validation_report=record.validation_report,
        failure_code=record.failure_code,
        failure_detail=record.failure_detail,
        resolved_by_account_id=record.resolved_by_account_id,
        resolved_at=record.resolved_at,
        resolution=record.resolution,
        version=record.version,
        created_at=record.created_at,
        updated_at=record.updated_at,
        reused=reused,
    )


async def _current_generating_set(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
) -> NodeReclassificationSet | None:
    return cast(
        NodeReclassificationSet | None,
        await session.scalar(
            select(NodeReclassificationSet)
            .where(
                NodeReclassificationSet.workspace_id == workspace_id,
                NodeReclassificationSet.node_id == node_id,
                NodeReclassificationSet.state == "generating",
            )
            .with_for_update()
        ),
    )


async def _lock_decision_sets(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    reclassification_id: uuid.UUID,
) -> tuple[NodeReclassificationSet, list[NodeReclassificationSet]]:
    """Lock every currently proposed competitor in deterministic order before the node."""

    existing = await session.scalar(
        select(NodeReclassificationSet).where(
            NodeReclassificationSet.id == reclassification_id,
            NodeReclassificationSet.workspace_id == workspace_id,
        )
    )
    if existing is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Reclassification not found"
        )
    proposed = list(
        (
            await session.scalars(
                select(NodeReclassificationSet)
                .where(
                    NodeReclassificationSet.workspace_id == workspace_id,
                    NodeReclassificationSet.node_id == existing.node_id,
                    NodeReclassificationSet.state == "proposed",
                )
                .order_by(NodeReclassificationSet.id)
                .with_for_update()
            )
        ).all()
    )
    target = next((record for record in proposed if record.id == reclassification_id), None)
    if target is not None:
        return target, [record for record in proposed if record.id != target.id]

    terminal = await session.scalar(
        select(NodeReclassificationSet)
        .where(
            NodeReclassificationSet.id == reclassification_id,
            NodeReclassificationSet.workspace_id == workspace_id,
        )
        .with_for_update()
    )
    if terminal is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Reclassification not found"
        )
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="This reclassification is not available for a decision",
    )


async def _lock_decision_node(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
) -> Node:
    node = await session.scalar(
        select(Node)
        .where(
            Node.id == node_id,
            Node.workspace_id == workspace_id,
            Node.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if node is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Reclassification not found"
        )
    return node


async def _locked_current_facts(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
) -> tuple[
    list[NodeFieldValue],
    list[tuple[NodeAttributeValue, AttributeDefinition]],
    list[tuple[NodeTaxonValue, Taxon]],
    list[tuple[NodeTag, Tag]],
]:
    """Re-lock effective facts in the same deterministic order as the baseline digest."""

    fields = list(
        (
            await session.scalars(
                select(NodeFieldValue)
                .where(
                    NodeFieldValue.workspace_id == workspace_id,
                    NodeFieldValue.node_id == node_id,
                    NodeFieldValue.is_current,
                    NodeFieldValue.review_state.not_in(["rejected", "superseded"]),
                )
                .order_by(NodeFieldValue.field_key, NodeFieldValue.id)
                .with_for_update()
            )
        ).all()
    )
    attribute_result = await session.execute(
        select(NodeAttributeValue, AttributeDefinition)
        .join(
            AttributeDefinition,
            (AttributeDefinition.id == NodeAttributeValue.attribute_definition_id)
            & (AttributeDefinition.workspace_id == NodeAttributeValue.workspace_id),
        )
        .where(
            NodeAttributeValue.workspace_id == workspace_id,
            NodeAttributeValue.node_id == node_id,
            NodeAttributeValue.is_current,
            NodeAttributeValue.review_state.not_in(["rejected", "superseded"]),
        )
        .order_by(
            AttributeDefinition.stable_key,
            AttributeDefinition.revision.desc(),
            NodeAttributeValue.id,
        )
        .with_for_update(of=NodeAttributeValue)
    )
    attributes = list(attribute_result.tuples().all())
    taxonomy_result = await session.execute(
        select(NodeTaxonValue, Taxon)
        .join(
            Taxon,
            (Taxon.id == NodeTaxonValue.taxon_id)
            & (Taxon.workspace_id == NodeTaxonValue.workspace_id),
        )
        .where(
            NodeTaxonValue.workspace_id == workspace_id,
            NodeTaxonValue.node_id == node_id,
            NodeTaxonValue.is_current,
            NodeTaxonValue.review_state.not_in(["rejected", "superseded"]),
        )
        .order_by(Taxon.stable_key, NodeTaxonValue.id)
        .with_for_update(of=NodeTaxonValue)
    )
    taxonomy = list(taxonomy_result.tuples().all())
    tag_result = await session.execute(
        select(NodeTag, Tag)
        .join(
            Tag,
            (Tag.id == NodeTag.tag_id) & (Tag.workspace_id == NodeTag.workspace_id),
        )
        .where(NodeTag.workspace_id == workspace_id, NodeTag.node_id == node_id)
        .order_by(Tag.normalized_name, Tag.id)
        .with_for_update(of=NodeTag)
    )
    tags = list(tag_result.tuples().all())
    return fields, attributes, taxonomy, tags


async def _attribute_definitions(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_kind_id: uuid.UUID,
    keys: set[str],
) -> dict[str, AttributeDefinition]:
    if not keys:
        return {}
    rows = list(
        (
            await session.scalars(
                select(AttributeDefinition)
                .join(
                    NodeKindAttribute,
                    (NodeKindAttribute.attribute_definition_id == AttributeDefinition.id)
                    & (NodeKindAttribute.workspace_id == AttributeDefinition.workspace_id),
                )
                .where(
                    AttributeDefinition.workspace_id == workspace_id,
                    AttributeDefinition.stable_key.in_(keys),
                    AttributeDefinition.retired_at.is_(None),
                    NodeKindAttribute.node_kind_id == node_kind_id,
                )
                .order_by(AttributeDefinition.stable_key, AttributeDefinition.revision.desc())
            )
        ).all()
    )
    definitions: dict[str, AttributeDefinition] = {}
    for definition in rows:
        definitions.setdefault(definition.stable_key, definition)
    if definitions.keys() != keys:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A reclassification attribute is not defined for this archetype",
        )
    return definitions


def _same_attribute(
    current: NodeAttributeValue | None,
    target: AttributeProposal,
) -> bool:
    return current is not None and current.value == target.value and current.unit == target.unit


def _new_field_value(
    *,
    node: Node,
    field_key: str,
    value: ValueProposal,
    overridden: bool,
    previous: NodeFieldValue | None,
    record: NodeReclassificationSet,
    stage_run_id: uuid.UUID | None,
) -> NodeFieldValue:
    return NodeFieldValue(
        id=uuid.uuid7(),
        workspace_id=node.workspace_id,
        node_id=node.id,
        field_key=field_key,
        value=value.value,
        source_kind="user" if overridden else "model",
        confidence=None if overridden else value.confidence,
        review_state="edited" if overridden else "accepted",
        evidence_observation_id=record.source_observation_id,
        stage_run_id=stage_run_id,
        supersedes_id=previous.id if previous is not None else None,
        is_current=True,
    )


async def _apply_reclassification_fields(
    session: AsyncSession,
    *,
    node: Node,
    record: NodeReclassificationSet,
    fields: dict[str, ValueProposal | None],
    overridden_fields: set[str],
    current: list[NodeFieldValue],
    stage_run_id: uuid.UUID | None,
) -> bool:
    by_key = {value.field_key: value for value in current}
    changed = False
    for field_key in sorted(fields):
        target = fields[field_key]
        previous = by_key.get(field_key)
        desired = target.value if target is not None else None
        if previous is None and target is None:
            # An explicit removal is a semantic no-op when there is no current
            # value. Do not manufacture a node version bump for an already
            # absent field.
            if field_key == "title" and node.provisional_name is not None:
                node.provisional_name = None
                changed = True
            elif field_key == "description" and node.description is not None:
                node.description = None
                changed = True
            continue
        if previous is not None and previous.value == desired:
            if field_key == "title" and node.provisional_name != (
                desired.strip()[:320] if isinstance(desired, str) else None
            ):
                node.provisional_name = desired.strip()[:320] if isinstance(desired, str) else None
                changed = True
            elif field_key == "description" and node.description != desired:
                node.description = desired if isinstance(desired, str) else None
                changed = True
            continue
        if previous is not None:
            previous.is_current = False
            previous.review_state = "superseded"
        if target is not None:
            session.add(
                _new_field_value(
                    node=node,
                    field_key=field_key,
                    value=target,
                    overridden=field_key in overridden_fields,
                    previous=previous,
                    record=record,
                    stage_run_id=stage_run_id,
                )
            )
        if field_key == "title":
            node.provisional_name = desired.strip()[:320] if isinstance(desired, str) else None
        elif field_key == "description":
            node.description = desired if isinstance(desired, str) else None
        changed = True
    return changed


async def _apply_reclassification_attributes(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node: Node,
    record: NodeReclassificationSet,
    attributes: dict[str, AttributeProposal],
    overridden_keys: set[str],
    reviewer_replaced: bool,
    current: list[tuple[NodeAttributeValue, AttributeDefinition]],
    stage_run_id: uuid.UUID | None,
) -> bool:
    definitions = await _attribute_definitions(
        session,
        workspace_id=workspace_id,
        node_kind_id=node.kind_id,
        keys=set(attributes),
    )
    current_by_key: dict[str, list[NodeAttributeValue]] = {}
    for value, definition in current:
        current_by_key.setdefault(definition.stable_key, []).append(value)
    changed = False
    if reviewer_replaced:
        for key in sorted(set(current_by_key) - set(attributes)):
            for value in current_by_key[key]:
                value.is_current = False
                value.review_state = "superseded"
                changed = True
    for key in sorted(attributes):
        target = attributes[key]
        definition = definitions[key]
        previous_values = current_by_key.get(key, [])
        previous = previous_values[0] if previous_values else None
        if _same_attribute(previous, target):
            continue
        _validate_attribute_value(definition, target.value)
        for value in previous_values:
            value.is_current = False
            value.review_state = "superseded"
        normalized_text, numeric_value, boolean_value, date_value = _normalized_attribute_parts(
            target.value
        )
        session.add(
            NodeAttributeValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=node.id,
                attribute_definition_id=definition.id,
                value=target.value,
                normalized_text=normalized_text,
                numeric_value=numeric_value,
                boolean_value=boolean_value,
                date_value=date_value,
                unit=target.unit,
                source_kind="user" if key in overridden_keys else "model",
                confidence=None if key in overridden_keys else target.confidence,
                review_state="edited" if key in overridden_keys else "accepted",
                evidence_observation_id=record.source_observation_id,
                stage_run_id=stage_run_id,
                supersedes_id=previous.id if previous is not None else None,
                is_current=True,
            )
        )
        changed = True
    return changed


async def _apply_reclassification_taxonomy(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node: Node,
    record: NodeReclassificationSet,
    taxonomy: list[TaxonomyProposal] | None,
    category_selections: list[_CategorySelection] | None,
    reviewer_overrode: bool,
    current: list[tuple[NodeTaxonValue, Taxon]],
    stage_run_id: uuid.UUID | None,
) -> bool:
    if category_selections is not None:
        await lock_category_tree(session, workspace_id)
        desired_taxons: list[Taxon] = []
        for selection in sorted(category_selections, key=lambda value: str(value.category_id)):
            category = await session.scalar(
                select(Taxon)
                .where(
                    Taxon.workspace_id == workspace_id,
                    Taxon.id == selection.category_id,
                    Taxon.stable_key == selection.stable_key,
                    Taxon.governance_state == "governed",
                    Taxon.archived_at.is_(None),
                )
                .with_for_update()
            )
            if category is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="A reviewed Category is no longer active",
                )
            desired_taxons.append(category)
        if len({taxon.id for taxon in desired_taxons}) != len(desired_taxons):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This reclassification candidate is invalid",
            )
        desired_by_id = {
            taxon.id: selection
            for taxon, selection in zip(
                desired_taxons,
                sorted(category_selections, key=lambda value: str(value.category_id)),
                strict=True,
            )
        }
        current_by_id = {taxon.id: value for value, taxon in current}
        if set(current_by_id) == set(desired_by_id):
            return False
        removed = [
            value for taxon_id, value in current_by_id.items() if taxon_id not in desired_by_id
        ]
        added = [taxon_id for taxon_id in desired_by_id if taxon_id not in current_by_id]
        for value in removed:
            value.is_current = False
            value.review_state = "superseded"
        for index, taxon_id in enumerate(sorted(added, key=str)):
            selection = desired_by_id[taxon_id]
            previous = removed[index] if index < len(removed) else None
            session.add(
                NodeTaxonValue(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=node.id,
                    taxon_id=taxon_id,
                    source_kind="model",
                    confidence=selection.confidence,
                    review_state="accepted",
                    evidence_observation_id=record.source_observation_id,
                    stage_run_id=stage_run_id,
                    supersedes_id=previous.id if previous is not None else None,
                    is_current=True,
                )
            )
        return True
    if taxonomy is None:
        return False
    desired_taxons = [
        await resolve_taxon_path(
            session,
            workspace_id=workspace_id,
            path=proposal.path,
            provenance="reclassification_acceptance",
            source_id=record.id,
        )
        for proposal in sorted(taxonomy, key=lambda proposal: proposal.path)
    ]
    if len({taxon.id for taxon in desired_taxons}) != len(desired_taxons):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A reclassification taxonomy path is duplicated",
        )
    legacy_desired_by_id = {
        taxon.id: proposal
        for taxon, proposal in zip(
            desired_taxons, sorted(taxonomy, key=lambda proposal: proposal.path), strict=True
        )
    }
    current_by_id = {taxon.id: value for value, taxon in current}
    if set(current_by_id) == set(legacy_desired_by_id):
        return False
    removed = [
        value for taxon_id, value in current_by_id.items() if taxon_id not in legacy_desired_by_id
    ]
    added = [taxon_id for taxon_id in legacy_desired_by_id if taxon_id not in current_by_id]
    for value in removed:
        value.is_current = False
        value.review_state = "superseded"
    for index, taxon_id in enumerate(sorted(added, key=str)):
        proposal = legacy_desired_by_id[taxon_id]
        previous = removed[index] if index < len(removed) else None
        session.add(
            NodeTaxonValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=node.id,
                taxon_id=taxon_id,
                source_kind="user" if reviewer_overrode else "model",
                confidence=None if reviewer_overrode else proposal.confidence,
                review_state="edited" if reviewer_overrode else "accepted",
                evidence_observation_id=record.source_observation_id,
                stage_run_id=stage_run_id,
                supersedes_id=previous.id if previous is not None else None,
                is_current=True,
            )
        )
    return True


async def _apply_reclassification_tags(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node: Node,
    tags: list[str] | None,
    current: list[tuple[NodeTag, Tag]],
    reviewer_overrode: bool,
) -> bool:
    if tags is None:
        return False
    desired_tags = [
        await resolve_tag(session, workspace_id=workspace_id, name=name)
        for name in sorted(tags, key=lambda name: (normalized_tag_name(name), name))
    ]
    current_by_id = {tag.id: value for value, tag in current}
    desired_ids = {tag.id for tag in desired_tags}
    if set(current_by_id) == desired_ids:
        return False
    for tag_id, binding in current_by_id.items():
        if tag_id not in desired_ids:
            await session.delete(binding)
    for tag in desired_tags:
        if tag.id not in current_by_id:
            session.add(
                NodeTag(
                    workspace_id=workspace_id,
                    node_id=node.id,
                    tag_id=tag.id,
                    source_kind="user" if reviewer_overrode else "model",
                    review_state="edited" if reviewer_overrode else "accepted",
                )
            )
    return True


def _resolution_payload(
    *,
    request: NodeReclassificationDecisionRequest,
    outcome: str,
    before: JsonObject,
    after: JsonObject,
    baseline_digest: str,
    current_digest: str,
    semantic_change: bool,
    winning_reclassification_id: uuid.UUID | None = None,
) -> JsonObject:
    payload: JsonObject = {
        "operation_id": str(request.operation_id),
        "decision": request.decision,
        "note": request.note,
        "outcome": outcome,
        "expected_version": request.expected_version,
        "baseline_digest": baseline_digest,
        "current_digest": current_digest,
        "semantic_change": semantic_change,
        "before": before,
        "after": after,
    }
    if winning_reclassification_id is not None:
        payload["winning_reclassification_id"] = str(winning_reclassification_id)
    return payload


def _record_reclassification_audit(
    session: AsyncSession,
    *,
    principal: CsrfPrincipal,
    record: NodeReclassificationSet,
    action: str,
    detail: JsonObject,
    operation_id: uuid.UUID,
) -> None:
    # The durable resolution retains the review note. Audit rows need the
    # before/after evidence trail but intentionally retain only note presence and
    # length, avoiding a second free-text copy in an operational log.
    audit_detail = dict(detail)
    note = audit_detail.pop("note", None)
    if isinstance(note, str):
        audit_detail["note_present"] = True
        audit_detail["note_length"] = len(note)
    elif note is None:
        audit_detail["note_present"] = False
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action=action,
            subject_type="node_reclassification_set",
            subject_id=record.id,
            operation_id=operation_id,
            detail=audit_detail,
            occurred_at=datetime.now(UTC),
        )
    )


def _resolve_record(
    record: NodeReclassificationSet,
    *,
    state: Literal["accepted", "rejected", "stale"],
    principal: CsrfPrincipal,
    resolution: JsonObject,
    failure_code: str | None = None,
    failure_detail: str | None = None,
) -> None:
    record.state = state
    record.resolved_by_account_id = principal.account_id
    record.resolved_at = datetime.now(UTC)
    record.resolution = resolution
    record.failure_code = failure_code
    record.failure_detail = failure_detail
    record.version += 1


async def _stale_competing_sets(
    session: AsyncSession,
    *,
    principal: CsrfPrincipal,
    competitors: list[NodeReclassificationSet],
    winner: NodeReclassificationSet,
    before: JsonObject,
    after: JsonObject,
    before_digest: str,
    after_digest: str,
    operation_id: uuid.UUID,
) -> None:
    for competitor in competitors:
        resolution: JsonObject = {
            "outcome": "stale",
            "reason": "another_reclassification_was_accepted",
            "winning_reclassification_id": str(winner.id),
            "before": before,
            "after": after,
            "baseline_digest": competitor.baseline_digest,
            "current_digest": after_digest,
        }
        _resolve_record(
            competitor,
            state="stale",
            principal=principal,
            resolution=resolution,
            failure_code="superseded_by_reclassification",
            failure_detail="Another reclassification was accepted for this record.",
        )
        _record_reclassification_audit(
            session,
            principal=principal,
            record=competitor,
            action="node.reclassification_stale",
            detail=resolution,
            operation_id=uuid.uuid5(operation_id, str(competitor.id)),
        )


async def _newer_accepted_reclassification(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    record: NodeReclassificationSet,
) -> uuid.UUID | None:
    winner_id = await session.scalar(
        select(NodeReclassificationSet.id)
        .where(
            NodeReclassificationSet.workspace_id == workspace_id,
            NodeReclassificationSet.node_id == record.node_id,
            NodeReclassificationSet.id != record.id,
            NodeReclassificationSet.state == "accepted",
            NodeReclassificationSet.resolved_at.is_not(None),
            NodeReclassificationSet.resolved_at >= record.created_at,
        )
        .order_by(NodeReclassificationSet.resolved_at, NodeReclassificationSet.id)
        .limit(1)
    )
    return winner_id


@router.post(
    "/nodes/{node_id}/reclassifications",
    response_model=NodeReclassificationView,
    status_code=status.HTTP_201_CREATED,
    responses={status.HTTP_200_OK: {"model": NodeReclassificationView}},
)
async def request_node_reclassification(
    node_id: uuid.UUID,
    request: NodeReclassificationRequest,
    response: Response,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> NodeReclassificationView:
    await _lock_node(session, workspace_id=principal.workspace_id, node_id=node_id)
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="node:reclassification",
        idempotency_key=request.idempotency_key,
        http_method="POST",
        request_path=f"/api/v1/nodes/{node_id}/reclassifications",
        digest=_request_digest(node_id, request),
    )
    if attempt.replay_body is not None:
        response.status_code = status.HTTP_200_OK
        replay = NodeReclassificationView.model_validate(attempt.replay_body)
        return replay.model_copy(update={"reused": True})

    node, observation = await _load_ready_node_and_observation(
        session,
        workspace_id=principal.workspace_id,
        node_id=node_id,
        observation_id=request.observation_id,
    )
    existing = await _current_generating_set(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
    )
    if existing is not None:
        same_request = (
            existing.source_observation_id == observation.id
            and existing.correction_note == request.correction_note
            and (
                request.profile_revision_id is None
                or existing.profile_revision_id == request.profile_revision_id
            )
        )
        if not same_request:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A reclassification is already generating for this record",
            )
        view = _view(
            existing,
            context=await _node_context(
                session,
                workspace_id=principal.workspace_id,
                record_id=existing.id,
            ),
            reused=True,
        )
        complete_idempotent_operation(
            attempt,
            response_status=status.HTTP_200_OK,
            response_body=view.model_dump(mode="json"),
            resource_type="node_reclassification_set",
            resource_id=existing.id,
        )
        await session.commit()
        response.status_code = status.HTTP_200_OK
        return view

    source_run = await _source_run(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        observation=observation,
    )
    profile_revision = await _resolve_profile_revision(
        session,
        workspace_id=principal.workspace_id,
        request=request,
        source_run=source_run,
    )
    await _require_single_stage_profile(
        session,
        workspace_id=principal.workspace_id,
        profile_revision_id=profile_revision.id,
    )

    await _require_no_current_ordinary_proposals(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
    )
    await require_available_observation_media(
        session,
        workspace_id=principal.workspace_id,
        observation_id=observation.id,
        purpose="reclassification",
    )
    evidence_manifest = await _available_evidence_manifest(
        session,
        workspace_id=principal.workspace_id,
        observation_id=observation.id,
    )
    baseline_snapshot, baseline_digest = await _baseline_snapshot(
        session,
        workspace_id=principal.workspace_id,
        node=node,
    )
    record_id = uuid.uuid7()
    run = ProcessingRun(
        id=uuid.uuid7(),
        workspace_id=principal.workspace_id,
        profile_revision_id=profile_revision.id,
        observation_id=observation.id,
        ingestion_entry_id=None,
        requested_by_account_id=principal.account_id,
        idempotency_key=f"reclassification:{record_id}",
        state="runnable",
        priority=10,
        input_manifest={
            "source": "node_reclassification",
            "target_node_id": str(node.id),
            "reclassification_set_id": str(record_id),
            "source_observation_id": str(observation.id),
            "source_processing_run_id": str(source_run.id) if source_run is not None else None,
            "evidence_media": evidence_manifest["media"],
            "available_media_types": [
                entry["mime_type"]
                for entry in evidence_manifest["media"]
                if isinstance(entry, dict) and isinstance(entry.get("mime_type"), str)
            ],
            "retry_generation": 0,
            "context_note": request.correction_note,
        },
    )
    record = NodeReclassificationSet(
        id=record_id,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        source_observation_id=observation.id,
        source_processing_run_id=source_run.id if source_run is not None else None,
        processing_run_id=run.id,
        profile_revision_id=profile_revision.id,
        requested_by_account_id=principal.account_id,
        idempotency_key=request.idempotency_key,
        state="generating",
        correction_note=request.correction_note,
        evidence_manifest=evidence_manifest,
        baseline_node_version=node.version,
        baseline_snapshot=baseline_snapshot,
        baseline_digest=baseline_digest,
        candidate_snapshot={},
        validation_report={},
        version=1,
    )
    # SQLAlchemy cannot infer insert order from scalar foreign-key values alone.
    # Persist the run first so the durable correction envelope can safely reference it.
    session.add(run)
    await session.flush()
    session.add(record)
    await session.flush()
    enqueue_processing_run(session, run=run, dispatch_key="node-reclassification-initial")
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action="node.reclassification_requested",
            subject_type="node_reclassification_set",
            subject_id=record.id,
            detail={
                "node_id": str(node.id),
                "observation_id": str(observation.id),
                "processing_run_id": str(run.id),
                "profile_revision_id": str(profile_revision.id),
                "source_processing_run_id": (
                    str(source_run.id) if source_run is not None else None
                ),
                "correction_note_present": request.correction_note is not None,
                "correction_note_length": len(request.correction_note or ""),
            },
        )
    )
    view = _view(
        record,
        context=await _node_context(
            session,
            workspace_id=principal.workspace_id,
            record_id=record.id,
        ),
    )
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_201_CREATED,
        response_body=view.model_dump(mode="json"),
        resource_type="node_reclassification_set",
        resource_id=record.id,
    )
    await session.commit()
    return view


@router.post(
    "/reclassifications/{reclassification_id}/decision",
    response_model=NodeReclassificationView,
    responses={status.HTTP_409_CONFLICT: {"model": NodeReclassificationView}},
)
async def decide_node_reclassification(
    reclassification_id: uuid.UUID,
    request: NodeReclassificationDecisionRequest,
    response: Response,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> NodeReclassificationView:
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:node-reclassification-decision",
        idempotency_key=str(request.operation_id),
        http_method="POST",
        request_path=f"/api/v1/reclassifications/{reclassification_id}/decision",
        digest=_decision_request_digest(reclassification_id, request),
    )
    if attempt.replay_body is not None:
        response.status_code = attempt.record.response_status or status.HTTP_200_OK
        return NodeReclassificationView.model_validate(attempt.replay_body).model_copy(
            update={"reused": True}
        )

    await lock_category_tree(session, principal.workspace_id)

    record, competitors = await _lock_decision_sets(
        session,
        workspace_id=principal.workspace_id,
        reclassification_id=reclassification_id,
    )
    if record.version != request.expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The reclassification changed; refresh it before deciding",
        )
    node = await _lock_decision_node(
        session,
        workspace_id=principal.workspace_id,
        node_id=record.node_id,
    )
    requested_taxonomy_paths = (
        request.overrides.taxonomy_paths
        if request.decision == "accept"
        and request.overrides is not None
        and "taxonomy_paths" in request.overrides.model_fields_set
        else None
    )
    if requested_taxonomy_paths and not role_allows(principal.role, "admin"):
        # This checks user-authored structure before interpreting model output:
        # a member must not learn whether a malformed candidate is otherwise
        # acceptable by attempting a non-empty taxonomy override.
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator required to set taxonomy paths",
        )
    if node.archived_at is not None or node.record_state != "ready":
        failure_code = "node_archived" if node.archived_at is not None else "node_not_ready"
        failure_detail = (
            "The record was archived before this correction could be decided."
            if node.archived_at is not None
            else "The record is no longer ready for a correction decision."
        )
        resolution = _resolution_payload(
            request=request,
            outcome="stale",
            before=record.baseline_snapshot,
            after=record.baseline_snapshot,
            baseline_digest=record.baseline_digest,
            current_digest=record.baseline_digest,
            semantic_change=False,
        )
        resolution["lifecycle"] = {
            "record_state": node.record_state,
            "archived": node.archived_at is not None,
        }
        _resolve_record(
            record,
            state="stale",
            principal=principal,
            resolution=resolution,
            failure_code=failure_code,
            failure_detail=failure_detail,
        )
        _record_reclassification_audit(
            session,
            principal=principal,
            record=record,
            action="node.reclassification_stale",
            detail=resolution,
            operation_id=request.operation_id,
        )
        await session.flush()
        await session.refresh(record)
        context = await _node_context(
            session,
            workspace_id=principal.workspace_id,
            record_id=record.id,
        )
        view = _view(record, context=context)
        complete_idempotent_operation(
            attempt,
            response_status=status.HTTP_409_CONFLICT,
            response_body=view.model_dump(mode="json"),
            resource_type="node_reclassification_set",
            resource_id=record.id,
        )
        await session.commit()
        response.status_code = status.HTTP_409_CONFLICT
        return view
    before, current_digest = await _baseline_snapshot(
        session,
        workspace_id=principal.workspace_id,
        node=node,
    )

    if request.decision == "reject":
        resolution = _resolution_payload(
            request=request,
            outcome="rejected",
            before=before,
            after=before,
            baseline_digest=record.baseline_digest,
            current_digest=current_digest,
            semantic_change=False,
        )
        _resolve_record(record, state="rejected", principal=principal, resolution=resolution)
        session.add(
            ReviewDecision(
                id=uuid.uuid7(),
                workspace_id=principal.workspace_id,
                subject_type="node_reclassification",
                subject_id=record.id,
                decision="reject",
                reviewer_account_id=principal.account_id,
                before_value={"candidate": record.candidate_snapshot, "effective": before},
                after_value={"effective": before},
                note=request.note,
                decided_at=datetime.now(UTC),
            )
        )
        _record_reclassification_audit(
            session,
            principal=principal,
            record=record,
            action="node.reclassification_rejected",
            detail=resolution,
            operation_id=request.operation_id,
        )
        await session.flush()
        await session.refresh(record)
        context = await _node_context(
            session,
            workspace_id=principal.workspace_id,
            record_id=record.id,
        )
        view = _view(record, context=context)
        complete_idempotent_operation(
            attempt,
            response_status=status.HTTP_200_OK,
            response_body=view.model_dump(mode="json"),
            resource_type="node_reclassification_set",
            resource_id=record.id,
        )
        await session.commit()
        return view

    if winner_id := await _newer_accepted_reclassification(
        session,
        workspace_id=principal.workspace_id,
        record=record,
    ):
        resolution = _resolution_payload(
            request=request,
            outcome="stale",
            before=before,
            after=before,
            baseline_digest=record.baseline_digest,
            current_digest=current_digest,
            semantic_change=False,
            winning_reclassification_id=winner_id,
        )
        _resolve_record(
            record,
            state="stale",
            principal=principal,
            resolution=resolution,
            failure_code="superseded_by_reclassification",
            failure_detail="Another reclassification was accepted for this record.",
        )
        _record_reclassification_audit(
            session,
            principal=principal,
            record=record,
            action="node.reclassification_stale",
            detail=resolution,
            operation_id=request.operation_id,
        )
        await session.flush()
        await session.refresh(record)
        context = await _node_context(
            session,
            workspace_id=principal.workspace_id,
            record_id=record.id,
        )
        view = _view(record, context=context)
        complete_idempotent_operation(
            attempt,
            response_status=status.HTTP_409_CONFLICT,
            response_body=view.model_dump(mode="json"),
            resource_type="node_reclassification_set",
            resource_id=record.id,
        )
        await session.commit()
        response.status_code = status.HTTP_409_CONFLICT
        return view

    if record.baseline_digest != current_digest:
        resolution = _resolution_payload(
            request=request,
            outcome="stale",
            before=before,
            after=before,
            baseline_digest=record.baseline_digest,
            current_digest=current_digest,
            semantic_change=False,
        )
        _resolve_record(
            record,
            state="stale",
            principal=principal,
            resolution=resolution,
            failure_code="baseline_stale",
            failure_detail="The record changed since this correction candidate was generated.",
        )
        _record_reclassification_audit(
            session,
            principal=principal,
            record=record,
            action="node.reclassification_stale",
            detail=resolution,
            operation_id=request.operation_id,
        )
        await session.flush()
        await session.refresh(record)
        context = await _node_context(
            session,
            workspace_id=principal.workspace_id,
            record_id=record.id,
        )
        view = _view(record, context=context)
        complete_idempotent_operation(
            attempt,
            response_status=status.HTTP_409_CONFLICT,
            response_body=view.model_dump(mode="json"),
            resource_type="node_reclassification_set",
            resource_id=record.id,
        )
        await session.commit()
        response.status_code = status.HTTP_409_CONFLICT
        return view

    candidate = _candidate_target(record)
    (
        fields,
        attributes,
        taxonomy,
        tags,
        overridden_fields,
        overridden_attributes,
        attributes_overridden,
        taxonomy_overridden,
        tags_overridden,
    ) = _with_reviewer_overrides(candidate, request.overrides)
    field_rows, attribute_rows, taxonomy_rows, tag_rows = await _locked_current_facts(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
    )
    stage_run_id = _candidate_stage_run_id(record)
    fields_changed = await _apply_reclassification_fields(
        session,
        node=node,
        record=record,
        fields=fields,
        overridden_fields=overridden_fields,
        current=field_rows,
        stage_run_id=stage_run_id,
    )
    attributes_changed = await _apply_reclassification_attributes(
        session,
        workspace_id=principal.workspace_id,
        node=node,
        record=record,
        attributes=attributes,
        overridden_keys=overridden_attributes,
        reviewer_replaced=attributes_overridden,
        current=attribute_rows,
        stage_run_id=stage_run_id,
    )
    taxonomy_changed = await _apply_reclassification_taxonomy(
        session,
        workspace_id=principal.workspace_id,
        node=node,
        record=record,
        taxonomy=taxonomy,
        category_selections=(None if taxonomy_overridden else candidate.category_selections),
        reviewer_overrode=taxonomy_overridden,
        current=taxonomy_rows,
        stage_run_id=stage_run_id,
    )
    tags_changed = await _apply_reclassification_tags(
        session,
        workspace_id=principal.workspace_id,
        node=node,
        tags=tags,
        current=tag_rows,
        reviewer_overrode=tags_overridden,
    )
    await session.flush()
    after, after_digest = await _baseline_snapshot(
        session,
        workspace_id=principal.workspace_id,
        node=node,
    )
    semantic_change = after_digest != current_digest
    # The per-category booleans provide a guard against a future mutator silently
    # bypassing the semantic digest contract.
    if any((fields_changed, attributes_changed, taxonomy_changed, tags_changed)) != semantic_change:
        raise RuntimeError("Reclassification mutation violated the semantic change invariant")
    resolution = _resolution_payload(
        request=request,
        outcome="accepted",
        before=before,
        after=after,
        baseline_digest=record.baseline_digest,
        current_digest=after_digest,
        semantic_change=semantic_change,
    )
    _resolve_record(record, state="accepted", principal=principal, resolution=resolution)
    session.add(
        ReviewDecision(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            subject_type="node_reclassification",
            subject_id=record.id,
            decision="accept",
            reviewer_account_id=principal.account_id,
            before_value={"candidate": record.candidate_snapshot, "effective": before},
            after_value={"effective": after},
            note=request.note,
            decided_at=datetime.now(UTC),
        )
    )
    _record_reclassification_audit(
        session,
        principal=principal,
        record=record,
        action="node.reclassification_accepted",
        detail=resolution,
        operation_id=request.operation_id,
    )
    if semantic_change:
        node.version += 1
        session.add(
            ChangeEvent(
                id=uuid.uuid7(),
                workspace_id=principal.workspace_id,
                entity_type="node",
                entity_id=node.id,
                operation="reclassification_accepted",
                entity_version=node.version,
                changed_fields={
                    "reclassification_set_id": str(record.id),
                    "operation_id": str(request.operation_id),
                    "before": before,
                    "after": after,
                },
                operation_id=request.operation_id,
            )
        )
        enqueue_outbox(
            session,
            workspace_id=principal.workspace_id,
            event_key=f"node:{node.id}:project:{node.version}",
            topic="catalogue.project",
            aggregate_type="node",
            aggregate_id=node.id,
            payload={"node_id": str(node.id), "source_version": node.version},
            priority=20,
        )
        await session.flush()
        await project_catalogue_node(
            session,
            workspace_id=principal.workspace_id,
            node_id=node.id,
            source_version=node.version,
        )
    await _stale_competing_sets(
        session,
        principal=principal,
        competitors=competitors,
        winner=record,
        before=before,
        after=after,
        before_digest=current_digest,
        after_digest=after_digest,
        operation_id=request.operation_id,
    )
    # The terminal response and its idempotency body must see server-managed
    # timestamps after the decision, review/audit, projection, and competitor
    # updates have all been flushed.
    await session.flush()
    await session.refresh(record)
    context = await _node_context(
        session,
        workspace_id=principal.workspace_id,
        record_id=record.id,
    )
    view = _view(record, context=context)
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=view.model_dump(mode="json"),
        resource_type="node_reclassification_set",
        resource_id=record.id,
    )
    await session.commit()
    return view


@router.get("/reclassifications/{reclassification_id}", response_model=NodeReclassificationView)
async def get_node_reclassification(
    reclassification_id: uuid.UUID,
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> NodeReclassificationView:
    record = await session.scalar(
        select(NodeReclassificationSet).where(
            NodeReclassificationSet.id == reclassification_id,
            NodeReclassificationSet.workspace_id == principal.workspace_id,
        )
    )
    if record is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Reclassification not found"
        )
    return _view(
        record,
        context=await _node_context(
            session,
            workspace_id=principal.workspace_id,
            record_id=record.id,
        ),
    )


@router.get("/reclassifications", response_model=NodeReclassificationList)
async def list_node_reclassifications(
    principal: PrincipalDependency,
    session: DatabaseSession,
    node_id: uuid.UUID | None = None,
    state: Annotated[list[ReclassificationState] | None, Query()] = None,
    cursor: CursorQuery = None,
    limit: int = Query(default=50, ge=1, le=MAX_PAGE_SIZE),
) -> NodeReclassificationList:
    scope = [NodeReclassificationSet.workspace_id == principal.workspace_id]
    if node_id is not None:
        scope.append(NodeReclassificationSet.node_id == node_id)
    if state:
        scope.append(NodeReclassificationSet.state.in_(state))
    total = int(
        await session.scalar(select(func.count(NodeReclassificationSet.id)).where(*scope)) or 0
    )
    records = list(
        (
            await session.scalars(
                newest_first(
                    select(NodeReclassificationSet).where(*scope),
                    NodeReclassificationSet.created_at,
                    NodeReclassificationSet.id,
                    cursor=decode_cursor(cursor),
                    limit=limit,
                )
            )
        ).all()
    )
    page = page_of(records, limit, lambda record: (record.created_at, record.id))
    contexts = await _node_contexts(
        session,
        workspace_id=principal.workspace_id,
        record_ids={record.id for record in page.rows},
    )
    return NodeReclassificationList(
        reclassifications=[
            _view(record, context=contexts[record.id])
            for record in page.rows
            if record.id in contexts
        ],
        total=total,
        next_cursor=page.next_cursor,
        has_more=page.has_more,
    )
