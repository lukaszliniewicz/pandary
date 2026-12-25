"""Shared passive queue leasing and submission rules, independent of routes."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime, timedelta
from typing import Any

from fastapi import HTTPException, status
from jsonschema import FormatChecker, SchemaError, ValidationError, validate
from sqlalchemy import exists, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models.passive import PassiveWorkItem
from pandary.db.models.processing import ProcessingRun, ProcessingRunCommand, StageRun
from pandary.processing.scheduling import enqueue_processing_run

MAX_RESULT_BYTES = 1024 * 1024


def _conflict(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_409_CONFLICT, detail=message)


async def _locked_run_and_item(
    session: AsyncSession, *, workspace_id: uuid.UUID, item_id: uuid.UUID
) -> tuple[ProcessingRun, PassiveWorkItem]:
    """Lock RUN then ITEM, using a scoped lookup only to find the run ID."""
    run_id = await session.scalar(
        select(PassiveWorkItem.run_id).where(
            PassiveWorkItem.id == item_id, PassiveWorkItem.workspace_id == workspace_id
        )
    )
    if run_id is None:
        raise HTTPException(status_code=404, detail="Passive work item not found")
    run = await session.scalar(
        select(ProcessingRun)
        .where(ProcessingRun.id == run_id, ProcessingRun.workspace_id == workspace_id)
        .with_for_update()
    )
    item = await session.scalar(
        select(PassiveWorkItem)
        .where(PassiveWorkItem.id == item_id, PassiveWorkItem.workspace_id == workspace_id)
        .with_for_update()
    )
    if run is None or item is None:
        raise HTTPException(status_code=404, detail="Passive work item not found")
    return run, item


async def _require_live_wait(
    session: AsyncSession, *, run: ProcessingRun, item: PassiveWorkItem
) -> None:
    if run.state != "waiting_external":
        raise _conflict("Processing run is no longer waiting for passive work")
    command_id = await session.scalar(
        select(ProcessingRunCommand.id).where(
            ProcessingRunCommand.workspace_id == item.workspace_id,
            ProcessingRunCommand.processing_run_id == run.id,
            ProcessingRunCommand.command_type == "cancel",
        )
    )
    if command_id is not None:
        raise _conflict("Processing run cancellation was requested")
    stage_state = await session.scalar(
        select(StageRun.state).where(
            StageRun.id == item.stage_run_id,
            StageRun.workspace_id == item.workspace_id,
            StageRun.processing_run_id == run.id,
        )
    )
    if stage_state != "waiting_external":
        raise _conflict("Processing stage is no longer waiting for passive work")


def _require_active_lease(
    item: PassiveWorkItem, *, account_id: uuid.UUID, claim_token: uuid.UUID, now: datetime
) -> None:
    if (
        item.state != "claimed"
        or item.claim_token != claim_token
        or item.claimed_by_account_id != account_id
        or item.lease_until is None
        or item.lease_until <= now
    ):
        raise _conflict("Passive work claim expired or was superseded")


def _result_payload_and_digest(result: dict[str, Any]) -> tuple[bytes, str]:
    try:
        payload = json.dumps(
            result, sort_keys=True, separators=(",", ":"), ensure_ascii=False, allow_nan=False
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise HTTPException(
            status_code=422, detail="Result must be a JSON object with finite JSON values"
        ) from exc
    if len(payload) > MAX_RESULT_BYTES:
        raise HTTPException(status_code=413, detail="Result exceeds the 1 MiB limit")
    return payload, hashlib.sha256(payload).hexdigest()


async def claim_items(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    account_id: uuid.UUID,
    client_id: str,
    lease_seconds: int,
    run_id: uuid.UUID | None,
    limit: int,
) -> list[PassiveWorkItem]:
    now = datetime.now(UTC)
    cancellation = exists(
        select(ProcessingRunCommand.id).where(
            ProcessingRunCommand.workspace_id == PassiveWorkItem.workspace_id,
            ProcessingRunCommand.processing_run_id == PassiveWorkItem.run_id,
            ProcessingRunCommand.command_type == "cancel",
        )
    )
    statement = (
        select(PassiveWorkItem)
        .join(
            ProcessingRun,
            (ProcessingRun.id == PassiveWorkItem.run_id)
            & (ProcessingRun.workspace_id == PassiveWorkItem.workspace_id),
        )
        .join(
            StageRun,
            (StageRun.id == PassiveWorkItem.stage_run_id)
            & (StageRun.workspace_id == PassiveWorkItem.workspace_id),
        )
        .where(
            PassiveWorkItem.workspace_id == workspace_id,
            ProcessingRun.state == "waiting_external",
            StageRun.state == "waiting_external",
            ~cancellation,
            or_(
                PassiveWorkItem.state == "pending",
                (PassiveWorkItem.state == "claimed") & (PassiveWorkItem.lease_until <= now),
            ),
        )
        .order_by(PassiveWorkItem.created_at, PassiveWorkItem.id)
        .limit(limit)
        .with_for_update(of=PassiveWorkItem, skip_locked=True)
    )
    if run_id is not None:
        statement = statement.where(PassiveWorkItem.run_id == run_id)
    items = list((await session.scalars(statement)).all())
    for item in items:
        item.state = "claimed"
        item.claim_token = uuid.uuid7()
        item.claimed_by_account_id = account_id
        item.client_id = client_id
        item.lease_until = now + timedelta(seconds=lease_seconds)
        item.claim_attempts += 1
    await session.flush()
    return items


async def submit_item(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    account_id: uuid.UUID,
    item_id: uuid.UUID,
    claim_token: uuid.UUID,
    result: dict[str, Any],
) -> PassiveWorkItem:
    _, digest = _result_payload_and_digest(result)
    run, item = await _locked_run_and_item(session, workspace_id=workspace_id, item_id=item_id)
    if item.state in {"submitted", "consumed"}:
        if (
            item.claim_token == claim_token
            and item.claimed_by_account_id == account_id
            and item.result_digest == digest
        ):
            return item
        raise _conflict("Passive result was already submitted with a different claim or result")
    _require_active_lease(
        item, account_id=account_id, claim_token=claim_token, now=datetime.now(UTC)
    )
    await _require_live_wait(session, run=run, item=item)
    try:
        validate(
            instance=result, schema=item.packet["response_schema"], format_checker=FormatChecker()
        )
    except ValidationError as exc:
        schema_path = "/".join(str(part) for part in exc.schema_path)[:400] or "$"
        rule = str(exc.validator)[:80]
        raise HTTPException(
            status_code=422,
            detail=f"Passive result violates schema rule {rule} at {schema_path}"[:500],
        ) from exc
    except (KeyError, SchemaError) as exc:
        raise _conflict("Passive packet has an invalid response schema") from exc
    item.result = result
    item.result_digest = digest
    item.state = "submitted"
    run.state = "runnable"
    enqueue_processing_run(session, run=run, dispatch_key=f"passive-{item.id}")
    await session.flush()
    return item
