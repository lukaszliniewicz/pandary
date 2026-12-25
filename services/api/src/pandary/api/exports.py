"""Workspace export download, size summary and catalogue CSV export."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Annotated

from fastapi import APIRouter, Query, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel
from starlette.background import BackgroundTask

from pandary.api.catalogue import resolve_catalogue_filters
from pandary.db.models import AuditEvent
from pandary.dependencies import (
    AdminPrincipal,
    DatabaseSession,
    PrincipalDependency,
    SettingsDependency,
)
from pandary.exports import (
    PreparedExport,
    PreparedRecordsCsv,
    prepare_records_csv,
    prepare_workspace_export,
    stream_export_archive,
    stream_prepared_csv,
)
from pandary.search.embeddings import CatalogueSearchScope, CategoryState

router = APIRouter(prefix="/export", tags=["export"])


class WorkspaceExportSummary(BaseModel):
    records: int
    archived_records: int
    evidence: int
    files: int
    file_bytes: int


@router.get("/workspace/summary", response_model=WorkspaceExportSummary)
async def workspace_export_summary(
    request: Request,
    principal: AdminPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> WorkspaceExportSummary:
    # The export reads through a session of its own; do not hold a second connection.
    await session.commit()
    prepared = await prepare_workspace_export(
        request.app.state.session_factory,
        workspace_id=principal.workspace_id,
        media_root=settings.media_root,
        files=True,
    )
    try:
        counts = prepared.counts
        return WorkspaceExportSummary(
            records=int(counts["records"]),
            archived_records=int(counts["archived_records"]),
            evidence=int(counts["evidence"]),
            files=int(counts["files"]),
            file_bytes=int(counts["file_bytes"]),
        )
    finally:
        prepared.close()


@router.get("/workspace")
async def download_workspace_export(
    request: Request,
    principal: AdminPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
    files: bool = Query(default=True),
) -> StreamingResponse:
    await session.commit()
    prepared: PreparedExport = await prepare_workspace_export(
        request.app.state.session_factory,
        workspace_id=principal.workspace_id,
        media_root=settings.media_root,
        files=files,
    )
    try:
        session.add(
            AuditEvent(
                id=uuid.uuid7(),
                workspace_id=principal.workspace_id,
                actor_account_id=principal.account_id,
                device_id=principal.device_id,
                action="workspace.exported",
                subject_type="workspace",
                subject_id=principal.workspace_id,
                detail={
                    "files": files,
                    "records": int(prepared.counts["records"]),
                    "file_count": int(prepared.counts["files"]),
                    "file_bytes": int(prepared.counts["file_bytes"]),
                },
                occurred_at=datetime.now(UTC),
            )
        )
        await session.commit()
    except BaseException:
        prepared.close()
        raise
    date = prepared.created_at.astimezone(UTC).date().isoformat()
    filename = f"pandary-{prepared.workspace_slug}-{date}.zip"
    return StreamingResponse(
        stream_export_archive(prepared),
        media_type="application/zip",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
        background=BackgroundTask(prepared.close),
    )


@router.get("/records.csv")
async def download_records_csv(
    request: Request,
    principal: PrincipalDependency,
    session: DatabaseSession,
    q: str | None = Query(default=None, max_length=500),
    location_id: uuid.UUID | None = None,
    category_id: uuid.UUID | None = None,
    collection_id: uuid.UUID | None = None,
    kind: str | None = Query(default=None, max_length=80),
    state: str | None = Query(default=None, max_length=24),
    material: str | None = Query(default=None, max_length=160),
    colour: str | None = Query(default=None, max_length=160),
    condition: str | None = Query(default=None, max_length=160),
    tag: str | None = Query(default=None, max_length=200),
    property_filters: str | None = Query(default=None, max_length=8_192),
    loose_only: bool = False,
    include_archived: bool = False,
    code: str | None = Query(default=None, max_length=40),
    uncategorised: bool = False,
    category_state: CategoryState | None = None,
    scope: CatalogueSearchScope = "everything",
    properties: Annotated[list[str] | None, Query()] = None,
    valued: bool = False,
) -> StreamingResponse:
    resolution = await resolve_catalogue_filters(
        session,
        workspace_id=principal.workspace_id,
        q=q,
        location_id=location_id,
        category_id=category_id,
        collection_id=collection_id,
        kind=kind,
        state=state,
        material=material,
        colour=colour,
        condition=condition,
        tag=tag,
        property_filters=property_filters,
        loose_only=loose_only,
        include_archived=include_archived,
        code=code,
        uncategorised=uncategorised,
        category_state=category_state,
        scope=scope,
    )
    filtered = bool(
        resolution.normalized_query
        or location_id is not None
        or category_id is not None
        or collection_id is not None
        or kind is not None
        or state is not None
        or material is not None
        or colour is not None
        or condition is not None
        or resolution.filters.tag is not None
        or resolution.filters.property_filters
        or loose_only
        or include_archived
        or code is not None
        or uncategorised
        or category_state is not None
        or scope != "everything"
        or valued
    )
    # The export reads through a session of its own; do not hold a second connection.
    await session.commit()
    prepared: PreparedRecordsCsv = await prepare_records_csv(
        request.app.state.session_factory,
        workspace_id=principal.workspace_id,
        resolution=resolution,
        properties=properties,
        valued=valued,
    )
    try:
        session.add(
            AuditEvent(
                id=uuid.uuid7(),
                workspace_id=principal.workspace_id,
                actor_account_id=principal.account_id,
                device_id=principal.device_id,
                action="records.exported",
                subject_type="workspace",
                subject_id=principal.workspace_id,
                detail={
                    "format": "csv",
                    "records": prepared.records,
                    "filtered": filtered,
                },
                occurred_at=datetime.now(UTC),
            )
        )
        await session.commit()
    except BaseException:
        prepared.close()
        raise
    date = prepared.created_at.astimezone(UTC).date().isoformat()
    filename = f"pandary-{prepared.workspace_slug}-records-{date}.csv"
    return StreamingResponse(
        stream_prepared_csv(prepared),
        media_type="text/csv; charset=utf-8",
        headers={
            "Content-Disposition": f'attachment; filename="{filename}"',
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
        },
        background=BackgroundTask(prepared.close),
    )
