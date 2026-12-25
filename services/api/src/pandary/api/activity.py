import uuid
from datetime import datetime
from typing import Any

from fastapi import APIRouter, HTTPException, Query
from pydantic import BaseModel
from sqlalchemy import and_, or_, select

from pandary.db.models import AuditEvent
from pandary.dependencies import DatabaseSession, PrincipalDependency

router = APIRouter(prefix="/activity", tags=["activity"])


class ActivityEventView(BaseModel):
    id: uuid.UUID
    action: str
    subject_type: str
    subject_id: uuid.UUID | None
    actor_account_id: uuid.UUID | None
    device_id: uuid.UUID | None
    operation_id: uuid.UUID | None
    detail: dict[str, Any]
    occurred_at: datetime


class ActivityFeed(BaseModel):
    events: list[ActivityEventView]
    next_before: datetime | None
    next_cursor: uuid.UUID | None = None


@router.get("", response_model=ActivityFeed)
async def activity_feed(
    principal: PrincipalDependency,
    session: DatabaseSession,
    before: datetime | None = None,
    cursor: uuid.UUID | None = None,
    subject_type: str | None = Query(default=None, max_length=80),
    limit: int = Query(default=50, ge=1, le=200),
) -> ActivityFeed:
    if before is not None and cursor is not None:
        raise HTTPException(status_code=422, detail="before and cursor cannot be combined")

    query = select(AuditEvent).where(AuditEvent.workspace_id == principal.workspace_id)
    if cursor is not None:
        anchor = await session.scalar(
            select(AuditEvent).where(
                AuditEvent.id == cursor,
                AuditEvent.workspace_id == principal.workspace_id,
            )
        )
        if anchor is None or (subject_type is not None and anchor.subject_type != subject_type):
            raise HTTPException(status_code=422, detail="Invalid activity cursor")
        query = query.where(
            or_(
                AuditEvent.occurred_at < anchor.occurred_at,
                and_(
                    AuditEvent.occurred_at == anchor.occurred_at,
                    AuditEvent.id < anchor.id,
                ),
            )
        )
    elif before is not None:
        query = query.where(AuditEvent.occurred_at < before)
    if subject_type is not None:
        query = query.where(AuditEvent.subject_type == subject_type)
    events = list(
        (
            await session.scalars(
                query.order_by(AuditEvent.occurred_at.desc(), AuditEvent.id.desc()).limit(limit + 1)
            )
        ).all()
    )
    has_more = len(events) > limit
    events = events[:limit]
    return ActivityFeed(
        events=[
            ActivityEventView(
                id=event.id,
                action=event.action,
                subject_type=event.subject_type,
                subject_id=event.subject_id,
                actor_account_id=event.actor_account_id,
                device_id=event.device_id,
                operation_id=event.operation_id,
                detail=event.detail,
                occurred_at=event.occurred_at,
            )
            for event in events
        ],
        next_before=events[-1].occurred_at if has_more and events else None,
        next_cursor=events[-1].id if has_more and events else None,
    )
