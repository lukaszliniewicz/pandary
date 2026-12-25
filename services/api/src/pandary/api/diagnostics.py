from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, Query, Request
from pydantic import BaseModel

from pandary.dependencies import AdminPrincipal
from pandary.observability import OperationalLogBuffer, OperationalLogLevel

router = APIRouter(prefix="/diagnostics", tags=["diagnostics"])


class OperationalLogView(BaseModel):
    sequence: int
    occurred_at: datetime
    level: OperationalLogLevel
    component: str
    summary: str
    detail: dict[str, Any]


class OperationalLogFeed(BaseModel):
    entries: list[OperationalLogView]
    next_before_sequence: int | None
    scope: Literal["current_api_process"] = "current_api_process"
    retention: Literal["bounded_memory"] = "bounded_memory"


@router.get("/logs", response_model=OperationalLogFeed)
async def operational_logs(
    request: Request,
    principal: AdminPrincipal,
    before_sequence: int | None = Query(default=None, ge=1),
    level: OperationalLogLevel | None = None,
    component: str | None = Query(default=None, max_length=80),
    search: str | None = Query(default=None, max_length=160),
    limit: int = Query(default=100, ge=1, le=500),
) -> OperationalLogFeed:
    buffer: OperationalLogBuffer = request.app.state.operational_logs
    entries, next_before = buffer.snapshot(
        workspace_id=principal.workspace_id,
        before_sequence=before_sequence,
        level=level,
        component=component,
        search=search,
        limit=limit,
    )
    return OperationalLogFeed(
        entries=[
            OperationalLogView(
                sequence=entry.sequence,
                occurred_at=entry.occurred_at,
                level=entry.level,
                component=entry.component,
                summary=entry.summary,
                detail=entry.detail,
            )
            for entry in entries
        ],
        next_before_sequence=next_before,
    )
