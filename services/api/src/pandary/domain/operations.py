import hashlib
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from fastapi import HTTPException, status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import IdempotencyRecord, OutboxEvent


def request_digest(payload: bytes) -> bytes:
    return hashlib.sha256(payload).digest()


@dataclass(frozen=True, slots=True)
class IdempotencyAttempt:
    record: IdempotencyRecord
    replay_body: dict[str, object] | None = None


async def begin_idempotent_operation(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    scope_key: str,
    idempotency_key: str,
    http_method: str,
    request_path: str,
    digest: bytes,
) -> IdempotencyAttempt:
    lock_key = f"{workspace_id}:{scope_key}:{idempotency_key}"
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 2))"),
        {"key": lock_key},
    )
    existing = await session.scalar(
        select(IdempotencyRecord).where(
            IdempotencyRecord.workspace_id == workspace_id,
            IdempotencyRecord.scope_key == scope_key,
            IdempotencyRecord.idempotency_key == idempotency_key,
        )
    )
    if existing is not None:
        # The key names one request: the same key on another resource or route is a
        # different request even when the body matches, and must not replay.
        if (
            existing.request_hash != digest
            or existing.http_method != http_method
            or existing.request_path != request_path
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The idempotency key was already used for a different request",
            )
        if existing.state == "completed" and isinstance(existing.response_body, dict):
            if existing.response_body.get("deleted_for_good") is True:
                raise HTTPException(
                    status_code=status.HTTP_410_GONE,
                    detail={
                        "code": "deleted_for_good",
                        "message": "This record was deleted for good.",
                    },
                )
            return IdempotencyAttempt(existing, existing.response_body)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The matching request is still being processed",
        )

    record = IdempotencyRecord(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        scope_key=scope_key,
        idempotency_key=idempotency_key,
        http_method=http_method,
        request_path=request_path,
        request_hash=digest,
        state="processing",
        expires_at=datetime.now(UTC) + timedelta(hours=24),
    )
    session.add(record)
    return IdempotencyAttempt(record)


def complete_idempotent_operation(
    attempt: IdempotencyAttempt,
    *,
    response_status: int,
    response_body: dict[str, object],
    resource_type: str,
    resource_id: uuid.UUID,
) -> None:
    attempt.record.state = "completed"
    attempt.record.response_status = response_status
    attempt.record.response_body = response_body
    attempt.record.resource_type = resource_type
    attempt.record.resource_id = resource_id
    attempt.record.completed_at = datetime.now(UTC)


def enqueue_outbox(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    event_key: str,
    topic: str,
    aggregate_type: str,
    aggregate_id: uuid.UUID,
    payload: dict[str, object],
    priority: int = 100,
) -> OutboxEvent:
    event = OutboxEvent(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        event_key=event_key,
        topic=topic,
        aggregate_type=aggregate_type,
        aggregate_id=aggregate_id,
        payload=payload,
        state="pending",
        priority=priority,
    )
    session.add(event)
    return event


def canonical_uuid_parameter(value: str, *, parameter_name: str) -> uuid.UUID:
    """Accept only the stable wire spelling used by durable client operation IDs."""
    try:
        parsed = uuid.UUID(value)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{parameter_name} must be a canonical UUID",
        ) from error
    if value != str(parsed):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{parameter_name} must be a canonical UUID",
        )
    return parsed
