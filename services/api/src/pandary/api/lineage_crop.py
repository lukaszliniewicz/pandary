"""Record one cover-photo crop for an existing catalogue record."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from uuid import UUID

from fastapi import HTTPException, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.api.lineage_facts import (
    _definitions,
    _quantity_for_node,
    _snapshot,
)
from pandary.api.lineage_media import (
    lock_verified_crop_source,
    ordered_available_image_ids,
)
from pandary.api.lineage_models import NodeCropRequest
from pandary.api.node_events import record_node_change as _record_node_change
from pandary.api.node_models import NodeDetail
from pandary.api.node_reads import node_detail
from pandary.config import Settings
from pandary.db.models import (
    AuditEvent,
    Node,
    NodeKind,
    NodeLineageEvent,
    NodeLineageMember,
)
from pandary.dependencies import Principal
from pandary.domain.operations import (
    begin_idempotent_operation,
    complete_idempotent_operation,
    enqueue_outbox,
    request_digest,
)
from pandary.domain.projection import project_catalogue_node
from pandary.domain.taxonomy import lock_category_tree
from pandary.media.derivatives import CropIntentError, crop_intent_from_request


@dataclass(frozen=True, slots=True)
class CropExecutionResult:
    response: NodeDetail
    commit_required: bool


async def execute_node_crop(
    *,
    node_id: UUID,
    request: NodeCropRequest,
    principal: Principal,
    session: AsyncSession,
    settings: Settings,
    idempotency_key: str | None = None,
) -> CropExecutionResult:
    serialized = request.model_dump_json(exclude={"operation_id"}, exclude_none=False).encode()
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:node-lineage",
        idempotency_key=idempotency_key or str(request.operation_id),
        http_method="POST",
        request_path=f"/api/v1/nodes/{node_id}/crop",
        digest=request_digest(f"{node_id}:".encode() + serialized),
    )
    if attempt.replay_body is not None:
        return CropExecutionResult(NodeDetail.model_validate(attempt.replay_body), False)

    await lock_category_tree(session, principal.workspace_id)

    node = await session.scalar(
        select(Node)
        .where(
            Node.id == node_id,
            Node.workspace_id == principal.workspace_id,
            Node.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Record not found")
    if node.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Record is archived")
    if node.version != request.expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "version_conflict",
                "expected_version": request.expected_version,
                "current_version": node.version,
            },
        )

    try:
        intent = crop_intent_from_request(request.crop.model_dump(mode="python"))
    except CropIntentError as error:  # Defensive: request model normally rejects this.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=str(error),
        ) from error

    available_image_ids = set(
        await ordered_available_image_ids(
            session,
            workspace_id=principal.workspace_id,
            node_id=node.id,
        )
    )
    if intent.source_media_id not in available_image_ids:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A crop must use an available image from this record's evidence",
        )
    await lock_verified_crop_source(
        session,
        workspace_id=principal.workspace_id,
        settings=settings,
        source_media_id=intent.source_media_id,
        subject="crop",
    )

    kind = await session.scalar(
        select(NodeKind).where(
            NodeKind.id == node.kind_id,
            NodeKind.workspace_id == principal.workspace_id,
        )
    )
    if kind is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Record kind is missing",
        )
    definitions = await _definitions(session, principal.workspace_id)
    quantity = await _quantity_for_node(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        definition=definitions.get("quantity"),
    )

    now = datetime.now(UTC)
    snapshot = _snapshot(node, kind.stable_key, quantity)
    expected_representative_media_id = node.representative_media_id
    event = NodeLineageEvent(
        id=uuid.uuid7(),
        workspace_id=principal.workspace_id,
        operation_id=request.operation_id,
        event_type="crop",
        actor_account_id=principal.account_id,
        device_id=principal.device_id,
        occurred_at=now,
        detail={
            "crop_intents": {str(node.id): intent.detail()},
            "crop_apply_conditions": {
                str(node.id): {
                    # A crop is a user decision about the cover, not a new
                    # record version: later edits such as a title change must
                    # not block it.  The representative is the concurrency
                    # guard because that is what the user chose against.
                    "expected_result_version": None,
                    "expected_representative_media_id": (
                        str(expected_representative_media_id)
                        if expected_representative_media_id is not None
                        else None
                    ),
                }
            },
        },
    )
    session.add(event)
    session.add_all(
        [
            NodeLineageMember(
                workspace_id=principal.workspace_id,
                event_id=event.id,
                node_id=node.id,
                role=role,
                position=0,
                snapshot=snapshot,
            )
            for role in ("source", "result")
        ]
    )
    node.version += 1
    enqueue_outbox(
        session,
        workspace_id=principal.workspace_id,
        event_key=f"lineage:{event.id}:derive-crop:{node.id}",
        topic="media.derive_crop",
        aggregate_type="node_lineage_event",
        aggregate_id=event.id,
        payload={
            "lineage_event_id": str(event.id),
            "result_node_id": str(node.id),
            "expected_result_version": None,
            "expected_representative_media_id": (
                str(expected_representative_media_id)
                if expected_representative_media_id is not None
                else None
            ),
        },
        priority=19,
    )
    _record_node_change(
        session,
        node=node,
        principal=principal,
        operation="lineage_crop_requested",
        operation_id=uuid.uuid5(request.operation_id, f"crop:{node.id}"),
        changed_fields={
            "lineage_event_id": str(event.id),
            "crop_source_media_id": str(intent.source_media_id),
            "crop_rect": intent.detail()["rect"],
            "expected_representative_media_id": (
                str(expected_representative_media_id)
                if expected_representative_media_id is not None
                else None
            ),
        },
    )
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action="node_lineage.crop",
            subject_type="node_lineage_event",
            subject_id=event.id,
            operation_id=request.operation_id,
            detail={
                "node_id": str(node.id),
                "source_media_id": str(intent.source_media_id),
            },
            occurred_at=now,
        )
    )
    await session.flush()
    await project_catalogue_node(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        source_version=node.version,
    )

    response = await node_detail(session, principal.workspace_id, node.id)
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="node_lineage_event",
        resource_id=event.id,
    )
    return CropExecutionResult(response, True)
