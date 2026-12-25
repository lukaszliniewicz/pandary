import uuid
from datetime import datetime
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ValidationError
from sqlalchemy import select

from pandary.db.models import ChangeEvent
from pandary.dependencies import DatabaseSession, PrincipalDependency

router = APIRouter(prefix="/sync", tags=["synchronization"])

SYNC_CONTRACT_VERSION: Literal["pandary.sync.v1"] = "pandary.sync.v1"


class TombstoneChangeView(BaseModel):
    tombstone_id: uuid.UUID
    node_id: uuid.UUID
    state: Literal["active", "restored"]
    deleted_at: datetime
    deletion_version: int
    purge_after: datetime
    restored_at: datetime | None
    restoration_version: int | None


class ChangeView(BaseModel):
    id: uuid.UUID
    entity_type: str
    entity_id: uuid.UUID
    operation: str
    entity_version: int | None
    changed_fields: dict[str, Any]
    operation_id: uuid.UUID | None
    created_at: datetime
    # Present only for deletion-cycle events created by the tombstone lifecycle.
    # Legacy generic changes remain exactly that: generic changes without invented
    # lifecycle metadata.
    tombstone: TombstoneChangeView | None = None


class ChangePage(BaseModel):
    contract_version: Literal["pandary.sync.v1"] = SYNC_CONTRACT_VERSION
    changes: list[ChangeView]
    next_cursor: uuid.UUID | None
    has_more: bool


def _tombstone_metadata(event: ChangeEvent) -> TombstoneChangeView | None:
    """Decode only server-written deletion-cycle snapshots from generic change data."""

    if event.entity_type != "node" or event.operation not in {"deleted", "restored"}:
        return None
    raw = event.changed_fields.get("tombstone")
    if not isinstance(raw, dict):
        return None
    try:
        return TombstoneChangeView.model_validate(raw)
    except ValidationError:
        # Historic or malformed generic change rows must not acquire an invented
        # tombstone payload merely because their operation spelling overlaps.
        return None


@router.get("/changes", response_model=ChangePage)
async def changes(
    principal: PrincipalDependency,
    session: DatabaseSession,
    after_cursor: uuid.UUID | None = None,
    limit: int = Query(default=500, ge=1, le=2000),
) -> ChangePage:
    # Pages follow commit order (commit_seq), which never skips: a stamp becomes
    # visible only after every smaller one. The cursor is an opaque alias that a
    # migration or restore can regenerate to make every client pull again.
    after_commit_seq = 0
    if after_cursor is not None:
        resolved = await session.scalar(
            select(ChangeEvent.commit_seq).where(
                ChangeEvent.workspace_id == principal.workspace_id,
                ChangeEvent.cursor_id == after_cursor,
            )
        )
        if resolved is None:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail={"code": "invalid_sync_cursor"},
            )
        after_commit_seq = resolved
    events = list(
        (
            await session.scalars(
                select(ChangeEvent)
                .where(
                    ChangeEvent.workspace_id == principal.workspace_id,
                    ChangeEvent.commit_seq > after_commit_seq,
                )
                .order_by(ChangeEvent.commit_seq)
                .limit(limit + 1)
            )
        ).all()
    )
    has_more = len(events) > limit
    events = events[:limit]
    return ChangePage(
        changes=[
            ChangeView(
                id=event.id,
                entity_type=event.entity_type,
                entity_id=event.entity_id,
                operation=event.operation,
                entity_version=event.entity_version,
                changed_fields=event.changed_fields,
                operation_id=event.operation_id,
                created_at=event.created_at,
                tombstone=_tombstone_metadata(event),
            )
            for event in events
        ],
        next_cursor=events[-1].cursor_id if events else after_cursor,
        has_more=has_more,
    )
