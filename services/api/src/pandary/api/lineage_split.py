from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.api.lineage_facts import (
    _apply_item_proposal,
    _definitions,
    _inherit_source_facts,
    _quantity_for_node,
    _snapshot,
    _supersede_source_proposals,
)
from pandary.api.lineage_media import (
    lock_verified_crop_source as _lock_verified_crop_source,
)
from pandary.api.lineage_media import (
    ordered_available_image_ids as _ordered_available_image_ids,
)
from pandary.api.lineage_models import NodeLineageResult, NodeSplitRequest
from pandary.api.node_events import record_node_change as _record_node_change
from pandary.config import Settings
from pandary.db.models import (
    AuditEvent,
    ContainmentEvent,
    MediaAsset,
    Node,
    NodeAttributeValue,
    NodeDecompositionProposal,
    NodeFieldValue,
    NodeKind,
    NodeLineageEvent,
    NodeLineageMember,
    ObservationMedia,
    ObservationNodeLink,
    ReviewDecision,
)
from pandary.dependencies import Principal
from pandary.domain.operations import (
    begin_idempotent_operation,
    complete_idempotent_operation,
    enqueue_outbox,
    request_digest,
)
from pandary.domain.photo_order import ordered_photo_ids
from pandary.domain.projection import project_catalogue_node
from pandary.domain.taxonomy import lock_category_tree
from pandary.media.derivatives import (
    CropIntentError,
    crop_intent_from_request,
)


@dataclass(frozen=True, slots=True)
class SplitExecutionResult:
    response: NodeLineageResult
    commit_required: bool


async def execute_node_split(
    *,
    node_id: UUID,
    request: NodeSplitRequest,
    principal: Principal,
    session: AsyncSession,
    settings: Settings,
    idempotency_key: str | None = None,
) -> SplitExecutionResult:
    serialized = request.model_dump_json(exclude={"operation_id"}, exclude_none=False).encode()
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:node-lineage",
        idempotency_key=idempotency_key or str(request.operation_id),
        http_method="POST",
        request_path=f"/api/v1/nodes/{node_id}/split",
        digest=request_digest(f"{node_id}:".encode() + serialized),
    )
    if attempt.replay_body is not None:
        validated_replay = NodeLineageResult.model_validate(attempt.replay_body)
        return SplitExecutionResult(validated_replay, False)

    await lock_category_tree(session, principal.workspace_id)

    source = await session.scalar(
        select(Node)
        .where(
            Node.id == node_id,
            Node.workspace_id == principal.workspace_id,
            Node.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if source is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Record not found")
    if source.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Record is archived")
    if source.version != request.expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "version_conflict",
                "expected_version": request.expected_version,
                "current_version": source.version,
            },
        )
    child = await session.scalar(
        select(Node.id)
        .where(
            Node.workspace_id == principal.workspace_id,
            Node.parent_id == source.id,
            Node.deleted_at.is_(None),
        )
        .limit(1)
    )
    if child is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only leaf records can be split",
        )
    collision = await session.scalar(
        select(Node.id).where(Node.id.in_([p.id for p in request.parts]))
    )
    if collision is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="One or more split result IDs are already in use",
        )

    proposal_record: NodeDecompositionProposal | None = None
    proposal_items: list[dict[str, Any]] = []
    if request.proposal_id is not None:
        proposal_record = await session.scalar(
            select(NodeDecompositionProposal)
            .where(
                NodeDecompositionProposal.id == request.proposal_id,
                NodeDecompositionProposal.workspace_id == principal.workspace_id,
                NodeDecompositionProposal.node_id == source.id,
                NodeDecompositionProposal.review_state == "proposed",
                NodeDecompositionProposal.is_current,
            )
            .with_for_update()
        )
        if proposal_record is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
        if len(request.parts) != len(proposal_record.items):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Every proposed item group must produce exactly one split result",
            )
        expected_positions = set(range(len(proposal_record.items)))
        actual_positions = {part.proposal_position for part in request.parts}
        if actual_positions != expected_positions:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Every proposed item position must be used exactly once",
            )
        if not all(isinstance(item, dict) for item in proposal_record.items):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The stored split proposal is invalid",
            )
        proposal_items = [dict(item) for item in proposal_record.items if isinstance(item, dict)]

    definitions = await _definitions(session, principal.workspace_id)
    quantity_definition = definitions.get("quantity")
    source_quantity = await _quantity_for_node(
        session,
        workspace_id=principal.workspace_id,
        node_id=source.id,
        definition=quantity_definition,
    )
    if request.inherit_source_facts and source_quantity:
        part_quantities = [part.quantity for part in request.parts]
        if (
            any(value is None for value in part_quantities)
            or sum(value or 0 for value in part_quantities) != source_quantity
        ):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=(
                    "Inherited quantity splits require positive part quantities whose sum "
                    "matches the current quantity"
                ),
            )

    source_kind = await session.scalar(
        select(NodeKind).where(
            NodeKind.id == source.kind_id,
            NodeKind.workspace_id == principal.workspace_id,
        )
    )
    if source_kind is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Record kind is missing")
    kind_rows = (
        await session.scalars(
            select(NodeKind).where(
                NodeKind.workspace_id == principal.workspace_id,
                NodeKind.archived_at.is_(None),
            )
        )
    ).all()
    kinds = {kind.stable_key: kind for kind in kind_rows}
    requested_kind_keys: list[str] = []
    for part in request.parts:
        item = proposal_items[part.proposal_position] if part.proposal_position is not None else {}
        item_kind = item.get("kind_key")
        proposed_kind = item_kind if isinstance(item_kind, str) and item_kind in kinds else None
        requested_kind_keys.append(part.kind_key or proposed_kind or source_kind.stable_key)
    if not set(requested_kind_keys).issubset(kinds):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="One or more split result kinds are unavailable",
        )

    requested_representatives = {
        part.representative_media_id
        for part in request.parts
        if part.representative_media_id is not None
    }
    requested_media_ids = {
        media_id for part in request.parts for media_id in (part.media_asset_ids or [])
    }
    # Source evidence in the same order node detail presents it (newest observation
    # first, then stored media position), so a result can start its photo order with
    # its own photos while the remaining evidence keeps its usual order.
    ordered_available_image_ids = await _ordered_available_image_ids(
        session,
        workspace_id=principal.workspace_id,
        node_id=source.id,
    )
    available_image_ids = set(ordered_available_image_ids)
    if not requested_representatives.issubset(available_image_ids):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A split cover must be an available image from the source evidence",
        )
    if not requested_media_ids.issubset(available_image_ids):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Split result photos must be available images from the source evidence",
        )

    # Validate every crop before adding the lineage event or result rows.  The
    # worker repeats these checks under locks later, but an invalid request must
    # remain atomic at the API boundary.
    crop_intents: dict[str, dict[str, object]] = {}
    proposal_evidence_media_ids: set[uuid.UUID] = set()
    if proposal_record is not None:
        proposal_evidence_media_ids = set(
            (
                await session.scalars(
                    select(MediaAsset.id)
                    .join(
                        ObservationMedia,
                        (ObservationMedia.media_asset_id == MediaAsset.id)
                        & (ObservationMedia.workspace_id == MediaAsset.workspace_id),
                    )
                    .where(
                        MediaAsset.workspace_id == principal.workspace_id,
                        MediaAsset.status == "available",
                        MediaAsset.mime_type.like("image/%"),
                        ObservationMedia.workspace_id == principal.workspace_id,
                        ObservationMedia.observation_id == proposal_record.evidence_observation_id,
                    )
                )
            ).all()
        )
    for part in request.parts:
        if part.crop is None:
            continue
        try:
            intent = crop_intent_from_request(part.crop.model_dump(mode="python"))
        except CropIntentError as error:  # Defensive: request model normally rejects this.
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(error),
            ) from error
        if intent.source_media_id not in available_image_ids:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="A split crop must use an available image from the source evidence",
            )
        await _lock_verified_crop_source(
            session,
            workspace_id=principal.workspace_id,
            settings=settings,
            source_media_id=intent.source_media_id,
            subject="split crop",
        )
        if proposal_record is not None:
            assert part.proposal_position is not None
            raw_media_ids = proposal_items[part.proposal_position].get("media_asset_ids")
            proposed_media_ids: set[uuid.UUID] = set()
            if isinstance(raw_media_ids, list):
                for raw_media_id in raw_media_ids:
                    try:
                        proposed_media_ids.add(uuid.UUID(str(raw_media_id)))
                    except TypeError, ValueError, AttributeError:
                        continue
            if (
                intent.source_media_id not in proposal_evidence_media_ids
                or intent.source_media_id not in proposed_media_ids
            ):
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="A proposed split crop must use media assigned to that proposal result",
                )
        crop_intents[str(part.id)] = intent.detail()

    result_media_asset_ids: dict[str, list[str]] = {}
    resolved_media_ids: dict[str, list[uuid.UUID]] = {}
    for part in request.parts:
        resolved: list[uuid.UUID] = []
        if part.media_asset_ids is not None:
            # An explicit photo set replaces the proposal-derived assignment.
            resolved.extend(part.media_asset_ids)
        elif proposal_record is not None and part.proposal_position is not None:
            raw_ids = proposal_items[part.proposal_position].get("media_asset_ids")
            if isinstance(raw_ids, list):
                for raw_id in raw_ids:
                    try:
                        media_id = uuid.UUID(str(raw_id))
                    except ValueError:
                        continue
                    if media_id in available_image_ids and media_id not in resolved:
                        resolved.append(media_id)
        if (
            part.representative_media_id is not None
            and part.representative_media_id not in resolved
        ):
            resolved.insert(0, part.representative_media_id)
        resolved_media_ids[str(part.id)] = resolved
        if resolved:
            result_media_asset_ids[str(part.id)] = [str(media_id) for media_id in resolved]

    now = datetime.now(UTC)
    crop_apply_conditions = {
        str(part.id): {
            "expected_result_version": 1,
            "expected_representative_media_id": None,
        }
        for part in request.parts
        if part.crop is not None
    }
    event = NodeLineageEvent(
        id=uuid.uuid7(),
        workspace_id=principal.workspace_id,
        operation_id=request.operation_id,
        event_type="split",
        actor_account_id=principal.account_id,
        device_id=principal.device_id,
        occurred_at=now,
        detail={
            "proposal_id": str(request.proposal_id) if request.proposal_id else None,
            "inherit_source_facts": request.inherit_source_facts,
            "note": request.note,
            "result_media_asset_ids": result_media_asset_ids,
            "crop_intents": crop_intents,
            "crop_apply_conditions": crop_apply_conditions,
        },
    )
    session.add(event)
    results = [
        Node(
            id=part.id,
            workspace_id=principal.workspace_id,
            parent_id=source.parent_id,
            # What a part turns out to be is still fitted where the part was.
            is_part=source.is_part,
            kind_id=kinds[kind_key].id,
            created_by_account_id=principal.account_id,
            provisional_name=part.provisional_name,
            description=part.description,
            representative_media_id=part.representative_media_id,
            representative_media_source=(
                "manual" if part.representative_media_id is not None else None
            ),
            photo_order_ids=(
                ordered_photo_ids(
                    resolved_media_ids[str(part.id)],
                    ordered_available_image_ids,
                )
                if resolved_media_ids[str(part.id)]
                else []
            ),
            record_state="ready",
            version=1,
        )
        for part, kind_key in zip(request.parts, requested_kind_keys, strict=True)
    ]
    session.add_all(results)
    await session.flush()

    evidence_links = (
        await session.scalars(
            select(ObservationNodeLink).where(
                ObservationNodeLink.workspace_id == principal.workspace_id,
                ObservationNodeLink.node_id == source.id,
            )
        )
    ).all()
    session.add_all(
        [
            ObservationNodeLink(
                workspace_id=principal.workspace_id,
                observation_id=link.observation_id,
                node_id=result.id,
                role="split",
                source_kind="lineage",
                lineage_event_id=event.id,
                created_at=now,
            )
            for result in results
            for link in evidence_links
        ]
    )

    result_issues: dict[str, list[str]] = {}
    for part, result in zip(request.parts, results, strict=True):
        overridden_fields: set[str] = set()
        if (
            "provisional_name" in part.model_fields_set
            and part.provisional_name is not None
            and part.provisional_name.strip()
        ):
            overridden_fields.add("title")
        if (
            "description" in part.model_fields_set
            and part.description is not None
            and part.description.strip()
        ):
            overridden_fields.add("description")
        applied = 0
        issues: list[str] = []
        if proposal_record is not None and part.proposal_position is not None:
            applied, issues = await _apply_item_proposal(
                session,
                workspace_id=principal.workspace_id,
                node=result,
                proposal_record=proposal_record,
                content=proposal_items[part.proposal_position],
                part=part,
                definitions=definitions,
            )
        else:
            for field_key, raw_value in (
                ("title", part.provisional_name),
                ("description", part.description),
            ):
                if field_key not in overridden_fields or raw_value is None:
                    continue
                session.add(
                    NodeFieldValue(
                        id=uuid.uuid7(),
                        workspace_id=principal.workspace_id,
                        node_id=result.id,
                        field_key=field_key,
                        value=raw_value.strip(),
                        source_kind="user",
                        confidence=None,
                        review_state="accepted",
                        is_current=True,
                    )
                )
        if request.inherit_source_facts:
            # After the part's own values, so a part-specific proposal wins and
            # inheritance fills only what the part does not already have.
            await _inherit_source_facts(
                session,
                workspace_id=principal.workspace_id,
                source_node_id=source.id,
                result_node_id=result.id,
                # How many to keep and to buy was said of all of it, so one part takes it over.
                inherit_stock=part is request.parts[0],
                excluded_field_keys=overridden_fields,
            )
        if part.quantity is not None:
            if quantity_definition is None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="The workspace does not have an active quantity definition",
                )
            session.add(
                NodeAttributeValue(
                    id=uuid.uuid7(),
                    workspace_id=principal.workspace_id,
                    node_id=result.id,
                    attribute_definition_id=quantity_definition.id,
                    value=part.quantity,
                    normalized_text=str(part.quantity),
                    numeric_value=Decimal(part.quantity),
                    source_kind="user",
                    confidence=None,
                    review_state="accepted",
                    evidence_observation_id=(
                        proposal_record.evidence_observation_id
                        if proposal_record is not None
                        else None
                    ),
                    is_current=True,
                )
            )
        result.record_state = "needs_review" if applied else "ready"
        if issues:
            result_issues[str(result.id)] = issues

    await session.flush()
    source_snapshot = _snapshot(source, source_kind.stable_key, source_quantity)
    source.archived_at = now
    source.record_state = "archived"
    source.version += 1
    await _supersede_source_proposals(
        session,
        workspace_id=principal.workspace_id,
        node_id=source.id,
    )
    if proposal_record is not None:
        proposal_record.is_current = False
        proposal_record.review_state = (
            "edited"
            if any(
                part.model_fields_set
                & {
                    "provisional_name",
                    "description",
                    "quantity",
                    "kind_key",
                    "representative_media_id",
                    "media_asset_ids",
                    "crop",
                }
                for part in request.parts
            )
            else "accepted"
        )
        session.add(
            ReviewDecision(
                id=uuid.uuid7(),
                workspace_id=principal.workspace_id,
                subject_type="decomposition",
                subject_id=proposal_record.id,
                decision=("edit" if proposal_record.review_state == "edited" else "accept"),
                reviewer_account_id=principal.account_id,
                before_value=proposal_record.items,
                after_value=[str(result.id) for result in results],
                note=request.note,
                decided_at=now,
            )
        )

    session.add(
        NodeLineageMember(
            workspace_id=principal.workspace_id,
            event_id=event.id,
            node_id=source.id,
            role="source",
            position=0,
            snapshot=source_snapshot,
        )
    )
    session.add_all(
        [
            NodeLineageMember(
                workspace_id=principal.workspace_id,
                event_id=event.id,
                node_id=result.id,
                role="result",
                position=position,
                snapshot=_snapshot(
                    result,
                    requested_kind_keys[position],
                    request.parts[position].quantity,
                ),
            )
            for position, result in enumerate(results)
        ]
    )
    event.detail = {**event.detail, "validation_issues": result_issues}

    # Keep crop generation asynchronous.  Its event identity is bound to the
    # immutable split lineage and result UUID rather than a retry attempt, so a
    # replay cannot enqueue a second derivation job.
    for result in results:
        if str(result.id) not in crop_intents:
            continue
        apply_condition = crop_apply_conditions[str(result.id)]
        enqueue_outbox(
            session,
            workspace_id=principal.workspace_id,
            event_key=f"lineage:{event.id}:derive-crop:{result.id}",
            topic="media.derive_crop",
            aggregate_type="node_lineage_event",
            aggregate_id=event.id,
            payload={
                "lineage_event_id": str(event.id),
                "result_node_id": str(result.id),
                "expected_result_version": apply_condition["expected_result_version"],
                "expected_representative_media_id": apply_condition[
                    "expected_representative_media_id"
                ],
            },
            priority=19,
        )

    _record_node_change(
        session,
        node=source,
        principal=principal,
        operation="split_source_archived",
        operation_id=uuid.uuid5(request.operation_id, f"source:{source.id}"),
        changed_fields={
            "lineage_event_id": str(event.id),
            "result_node_ids": [str(result.id) for result in results],
        },
    )
    for position, (part, result) in enumerate(zip(request.parts, results, strict=True)):
        node_operation_id = uuid.uuid5(request.operation_id, f"result:{result.id}")
        session.add(
            ContainmentEvent(
                id=uuid.uuid7(),
                workspace_id=principal.workspace_id,
                node_id=result.id,
                previous_parent_id=None,
                new_parent_id=result.parent_id,
                actor_account_id=principal.account_id,
                device_id=principal.device_id,
                operation_id=node_operation_id,
                node_version=1,
                occurred_at=now,
                as_part=result.is_part,
                reason="created by record split",
            )
        )
        _record_node_change(
            session,
            node=result,
            principal=principal,
            operation="split_result_created",
            operation_id=node_operation_id,
            changed_fields={
                "lineage_event_id": str(event.id),
                "source_node_id": str(source.id),
                "position": position,
                "quantity": part.quantity,
            },
        )
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action="node_lineage.split",
            subject_type="node_lineage_event",
            subject_id=event.id,
            operation_id=request.operation_id,
            detail={
                "source_node_id": str(source.id),
                "result_node_ids": [str(result.id) for result in results],
                "proposal_id": str(request.proposal_id) if request.proposal_id else None,
            },
            occurred_at=now,
        )
    )
    await session.flush()
    for node in [source, *results]:
        await project_catalogue_node(
            session,
            workspace_id=principal.workspace_id,
            node_id=node.id,
            source_version=node.version,
        )

    response = NodeLineageResult(
        event_id=event.id,
        operation_id=request.operation_id,
        event_type="split",
        source_node_ids=[source.id],
        result_node_ids=[result.id for result in results],
    )
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="node_lineage_event",
        resource_id=event.id,
    )
    return SplitExecutionResult(response, True)
