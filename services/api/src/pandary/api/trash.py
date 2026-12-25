"""Trash settings and permanent erasure endpoints.

The destructive endpoints are deliberately narrower than ordinary mutations:
only a signed-in web session in a cookie, from an owner or administrator, may
preview or start an erasure.  App passwords, MCP clients and phones are refused.
"""

from __future__ import annotations

import uuid
from typing import Annotated, Literal

from fastapi import APIRouter, Depends, HTTPException, Response, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import AuditEvent, ErasureJob, Workspace
from pandary.dependencies import (
    DatabaseSession,
    Principal,
    PrincipalDependency,
    RawCsrfPrincipal,
    SettingsDependency,
    role_allows,
)
from pandary.domain.erasure import erase_nodes
from pandary.domain.erasure_jobs import recover_stuck_erasure_jobs
from pandary.domain.erasure_plan import (
    MAX_ERASURE_BATCH,
    ErasurePlan,
    ErasurePlanError,
    build_erasure_plan,
)
from pandary.domain.operations import enqueue_outbox

router = APIRouter(prefix="/trash", tags=["trash"])


async def require_erasure_principal(principal: RawCsrfPrincipal) -> Principal:
    """A normal web session of an owner or administrator, and nothing else."""

    if principal.authentication_method != "cookie" or principal.client_kind != "web":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Permanent deletion requires a signed-in web session",
        )
    if principal.must_change_password:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password change required",
        )
    if not role_allows(principal.role, "admin"):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Administrator required",
        )
    return principal


ErasurePrincipal = Annotated[Principal, Depends(require_erasure_principal)]


class ErasureTarget(BaseModel):
    node_ids: list[uuid.UUID] | None = None
    all: bool = False

    @model_validator(mode="after")
    def _exactly_one_target(self) -> ErasureTarget:
        named = self.node_ids is not None
        if named == self.all:
            raise ValueError("Name node_ids or all, not both")
        if self.node_ids is not None and not self.node_ids:
            raise ValueError("node_ids must not be empty")
        return self

    def requested_ids(self) -> list[uuid.UUID] | None:
        return None if self.all else list(self.node_ids or [])


class ErasureRequest(ErasureTarget):
    digest: str = Field(min_length=64, max_length=64, pattern=r"^[0-9a-f]{64}$")


class ErasurePreviewView(BaseModel):
    records: int
    photos: int
    notes: int
    documents: int
    bytes: int
    digest: str
    kept_shared: int
    blocked: int


class ErasureStartedView(BaseModel):
    erasure_id: uuid.UUID
    records: int


class ErasureJobView(BaseModel):
    job_id: uuid.UUID


class ErasureCurrentView(BaseModel):
    state: Literal["queued", "running", "failed"]
    done: int
    total: int
    blocked: int = 0


class TrashSettingsView(BaseModel):
    auto_empty: bool
    grace_days: int


class TrashSettingsUpdate(BaseModel):
    auto_empty: bool


def _plan_error(error: ErasurePlanError) -> HTTPException:
    status_code = {
        "not_found": status.HTTP_404_NOT_FOUND,
        "conflict": status.HTTP_409_CONFLICT,
        "preview_changed": status.HTTP_409_CONFLICT,
        "too_many": status.HTTP_422_UNPROCESSABLE_CONTENT,
    }.get(error.code, status.HTTP_409_CONFLICT)
    detail: object = error.reason
    if error.code == "preview_changed":
        detail = {"code": "erasure_preview_changed", "message": error.reason}
    if error.code == "media_gone":
        detail = {"code": "media_not_found", "message": "The photo is no longer there."}
    return HTTPException(status_code=status_code, detail=detail)


async def _plan_for(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    target: ErasureTarget,
) -> ErasurePlan:
    requested = target.requested_ids()
    if requested is not None and len(set(requested)) > MAX_ERASURE_BATCH:
        raise _plan_error(
            ErasurePlanError(
                "too_many",
                f"At most {MAX_ERASURE_BATCH} records can be deleted in one request",
            )
        )
    try:
        return await build_erasure_plan(
            session,
            workspace_id=workspace_id,
            node_ids=requested,
        )
    except ErasurePlanError as error:
        raise _plan_error(error) from error


@router.post("/erasure-preview", response_model=ErasurePreviewView)
async def erasure_preview(
    request: ErasureTarget,
    session: DatabaseSession,
    principal: ErasurePrincipal,
) -> ErasurePreviewView:
    plan = await _plan_for(session, workspace_id=principal.workspace_id, target=request)
    return ErasurePreviewView(
        records=plan.counts.records,
        photos=plan.counts.photos,
        notes=plan.counts.notes,
        documents=plan.counts.documents,
        bytes=plan.counts.bytes,
        digest=plan.digest,
        kept_shared=plan.kept_shared,
        blocked=plan.blocked,
    )


@router.post(
    "/erasures",
    response_model=ErasureStartedView | ErasureJobView,
)
async def start_erasure(
    request: ErasureRequest,
    response: Response,
    session: DatabaseSession,
    principal: ErasurePrincipal,
) -> ErasureStartedView | ErasureJobView:
    requested = request.requested_ids()
    if requested is not None and len(set(requested)) > MAX_ERASURE_BATCH:
        raise _plan_error(
            ErasurePlanError(
                "too_many",
                f"At most {MAX_ERASURE_BATCH} records can be deleted in one request",
            )
        )
    if requested is None:
        plan = await _plan_for(session, workspace_id=principal.workspace_id, target=request)
        if plan.digest != request.digest:
            raise _plan_error(
                ErasurePlanError(
                    "preview_changed",
                    "The Trash changed since the preview; review it and confirm again",
                )
            )
        # A job whose run event was lost must not block the Trash for ever.
        await recover_stuck_erasure_jobs(session, workspace_id=principal.workspace_id)
        running = await session.scalar(
            select(ErasureJob.id).where(
                ErasureJob.workspace_id == principal.workspace_id,
                ErasureJob.state.in_(("queued", "running")),
            )
        )
        if running is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="An erasure of the Trash is already running",
            )
        job = ErasureJob(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            source="manual",
            state="queued" if plan.node_ids else "completed",
            digest=plan.digest,
            planned=plan.planned(),
            done=0,
            total=len(plan.node_ids),
            blocked=plan.blocked,
        )
        session.add(job)
        if plan.node_ids:
            enqueue_outbox(
                session,
                workspace_id=principal.workspace_id,
                event_key=f"erasure-job:{job.id}:run",
                topic="erasure.run",
                aggregate_type="erasure_job",
                aggregate_id=job.id,
                payload={"job_id": str(job.id)},
                priority=30,
            )
        await session.commit()
        response.status_code = status.HTTP_202_ACCEPTED
        return ErasureJobView(job_id=job.id)

    try:
        result = await erase_nodes(
            session,
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            node_ids=requested,
            digest=request.digest,
        )
    except ErasurePlanError as error:
        raise _plan_error(error) from error
    await session.commit()
    return ErasureStartedView(erasure_id=result.erasure_id, records=result.records)


@router.get("/erasures/current", response_model=ErasureCurrentView | None)
async def current_erasure(
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> ErasureCurrentView | None:
    job = await session.scalar(
        select(ErasureJob)
        .where(
            ErasureJob.workspace_id == principal.workspace_id,
            ErasureJob.state.in_(("queued", "running", "failed")),
        )
        .order_by(ErasureJob.created_at.desc(), ErasureJob.id.desc())
        .limit(1)
    )
    if job is None:
        return None
    state: Literal["queued", "running", "failed"]
    if job.state == "queued":
        state = "queued"
    elif job.state == "running":
        state = "running"
    else:
        state = "failed"
    return ErasureCurrentView(state=state, done=job.done, total=job.total, blocked=job.blocked)


@router.get("/settings", response_model=TrashSettingsView)
async def read_trash_settings(
    principal: PrincipalDependency,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> TrashSettingsView:
    workspace = await session.get(Workspace, principal.workspace_id)
    if workspace is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    return TrashSettingsView(
        auto_empty=workspace.trash_auto_empty,
        grace_days=settings.node_tombstone_grace_days,
    )


@router.put("/settings", response_model=TrashSettingsView)
async def update_trash_settings(
    request: TrashSettingsUpdate,
    principal: ErasurePrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> TrashSettingsView:
    workspace = await session.scalar(
        select(Workspace).where(Workspace.id == principal.workspace_id).with_for_update()
    )
    if workspace is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")
    if workspace.trash_auto_empty != request.auto_empty:
        workspace.trash_auto_empty = request.auto_empty
        session.add(
            AuditEvent(
                id=uuid.uuid7(),
                workspace_id=principal.workspace_id,
                actor_account_id=principal.account_id,
                device_id=principal.device_id,
                action="workspace.trash_auto_empty_changed",
                subject_type="workspace",
                subject_id=principal.workspace_id,
                detail={"auto_empty": request.auto_empty},
            )
        )
        await session.commit()
    return TrashSettingsView(
        auto_empty=workspace.trash_auto_empty,
        grace_days=settings.node_tombstone_grace_days,
    )
