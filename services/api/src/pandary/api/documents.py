"""Document revision history, correction, and text export."""

from __future__ import annotations

import uuid
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Query, Response
from sqlalchemy import select

from pandary.api.node_events import record_node_change
from pandary.db.models import DocumentRevision, Node
from pandary.dependencies import CsrfPrincipal, DatabaseSession, PrincipalDependency
from pandary.documents.contracts import DocumentCorrection, DocumentRevisionView, DocumentView
from pandary.documents.service import (
    correct_document_revision,
    document_view_for_node,
    revision_view,
)
from pandary.domain.operations import (
    begin_idempotent_operation,
    complete_idempotent_operation,
    request_digest,
)
from pandary.domain.projection import project_catalogue_node

router = APIRouter(prefix="/nodes/{node_id}/document-revisions", tags=["documents"])


@router.get("", response_model=DocumentView)
async def document_revisions(
    node_id: uuid.UUID, principal: PrincipalDependency, session: DatabaseSession
) -> DocumentView:
    node = await session.scalar(
        select(Node).where(
            Node.id == node_id,
            Node.workspace_id == principal.workspace_id,
            Node.deleted_at.is_(None),
        )
    )
    if node is None:
        raise HTTPException(status_code=404, detail="Node not found")
    return await document_view_for_node(session, principal.workspace_id, node_id)


@router.post("", response_model=DocumentRevisionView, status_code=201)
async def correct_document(
    node_id: uuid.UUID,
    request: DocumentCorrection,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> DocumentRevisionView:
    serialized = request.model_dump_json(exclude={"operation_id"}).encode()
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key=f"node:{node_id}:document-correction",
        idempotency_key=idempotency_key or str(request.operation_id),
        http_method="POST",
        request_path=f"/api/v1/nodes/{node_id}/document-revisions",
        digest=request_digest(serialized),
    )
    if attempt.replay_body is not None:
        return DocumentRevisionView.model_validate(attempt.replay_body)
    node = await session.scalar(
        select(Node)
        .where(
            Node.id == node_id,
            Node.workspace_id == principal.workspace_id,
            Node.deleted_at.is_(None),
            Node.archived_at.is_(None),
        )
        .with_for_update()
    )
    if node is None:
        raise HTTPException(status_code=404, detail="Node not found")
    if node.version != request.expected_version:
        raise HTTPException(status_code=409, detail="Node version changed")
    revision = await correct_document_revision(
        session,
        principal.workspace_id,
        node,
        request.source_revision_id,
        request.payload,
        principal.account_id,
    )
    node.version += 1
    record_node_change(
        session,
        node=node,
        principal=principal,
        operation="document_corrected",
        operation_id=request.operation_id,
        changed_fields={
            "document_revision_id": str(revision.id),
            "source_revision_id": str(request.source_revision_id),
        },
    )
    await session.flush()
    await project_catalogue_node(
        session, workspace_id=principal.workspace_id, node_id=node.id, source_version=node.version
    )
    response = revision_view(revision)
    complete_idempotent_operation(
        attempt,
        response_status=201,
        response_body=response.model_dump(mode="json"),
        resource_type="document_revision",
        resource_id=revision.id,
    )
    await session.commit()
    return response


@router.get("/{revision_id}", response_model=DocumentRevisionView)
async def document_revision(
    node_id: uuid.UUID,
    revision_id: uuid.UUID,
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> DocumentRevisionView:
    node = await session.scalar(
        select(Node).where(
            Node.id == node_id,
            Node.workspace_id == principal.workspace_id,
            Node.deleted_at.is_(None),
        )
    )
    if node is None:
        raise HTTPException(status_code=404, detail="Node not found")
    revision = await session.scalar(
        select(DocumentRevision).where(
            DocumentRevision.id == revision_id,
            DocumentRevision.workspace_id == principal.workspace_id,
            DocumentRevision.node_id == node_id,
        )
    )
    if revision is None:
        raise HTTPException(status_code=404, detail="Document revision not found")
    return revision_view(revision)


@router.get("/{revision_id}/export")
async def export_document_revision(
    node_id: uuid.UUID,
    revision_id: uuid.UUID,
    principal: PrincipalDependency,
    session: DatabaseSession,
    format: Literal["html", "markdown"] = Query(default="html"),
) -> Response:
    revision = await document_revision(node_id, revision_id, principal, session)
    body = "\n\n".join(str(page[format]) for page in revision.pages)
    suffix = "html" if format == "html" else "md"
    return Response(
        content=body.encode("utf-8"),
        media_type="text/html; charset=utf-8"
        if format == "html"
        else "text/markdown; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="document-{revision.id}.{suffix}"',
            "X-Content-Type-Options": "nosniff",
        },
    )
