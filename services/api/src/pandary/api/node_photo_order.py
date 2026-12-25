"""Per-node presentation ordering for linked image evidence."""

import uuid

from fastapi import APIRouter, Header, HTTPException, status

from pandary.api.node_access import assert_node_version, load_node
from pandary.api.node_events import record_node_change
from pandary.api.node_models import NodeDetail, NodePhotoOrderUpdate
from pandary.api.node_reads import node_detail
from pandary.dependencies import CsrfPrincipal, DatabaseSession
from pandary.domain.operations import (
    begin_idempotent_operation,
    complete_idempotent_operation,
    request_digest,
)
from pandary.domain.photo_order import ordered_photo_ids
from pandary.domain.projection import project_catalogue_node

router = APIRouter()


@router.put("/{node_id}/photo-order", response_model=NodeDetail)
async def update_node_photo_order(
    node_id: uuid.UUID,
    request: NodePhotoOrderUpdate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> NodeDetail:
    digest = request_digest(
        f"{node_id}:".encode()
        + request.model_dump_json(exclude={"operation_id"}, exclude_none=False).encode()
    )
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:node-photo-order",
        idempotency_key=idempotency_key or str(request.operation_id),
        http_method="PUT",
        request_path=f"/api/v1/nodes/{node_id}/photo-order",
        digest=digest,
    )
    if attempt.replay_body is not None:
        return NodeDetail.model_validate(attempt.replay_body)

    node = await load_node(session, principal.workspace_id, node_id, for_update=True)
    assert_node_version(node, request.expected_version)
    if node.archived_at is not None or node.record_state == "archived":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Archived nodes cannot change photo order",
        )

    current_detail = await node_detail(session, principal.workspace_id, node.id)
    available_photo_ids = ordered_photo_ids(
        [],
        [
            media.id
            for observation in current_detail.observations
            for media in observation.media
            if media.mime_type.startswith("image/")
        ],
    )
    if request.photo_order and (
        len(request.photo_order) != len(available_photo_ids)
        or set(request.photo_order) != set(available_photo_ids)
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="photo_order must include every available linked image exactly once",
        )

    requested_order = list(request.photo_order)
    if node.photo_order_ids != requested_order:
        node.photo_order_ids = requested_order
        node.version += 1
        record_node_change(
            session,
            node=node,
            principal=principal,
            operation="photo_order_updated",
            operation_id=request.operation_id,
            changed_fields={"photo_order": [str(photo_id) for photo_id in requested_order]},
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
        resource_type="node",
        resource_id=node.id,
    )
    await session.commit()
    return response
