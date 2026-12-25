"""Decide which notification messages a channel has not yet had.

One dispatcher pass computes the workspace-wide facts once and then applies each
channel's own choices and cursor. Two dispatchers cannot do it twice because the
caller holds the planner advisory lock in the same transaction.
"""

from __future__ import annotations

import logging
import uuid
from dataclasses import dataclass, field
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import and_, func, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.sql.elements import ColumnElement
from sqlalchemy.sql.selectable import Subquery

from pandary.api.catalogue_due import _DUE_NOTIFICATION_SQL
from pandary.api.catalogue_stock import LOW_STOCK_NOTIFICATION_SQL, plain_number
from pandary.api.review import _pending_affected_record_count
from pandary.db.models import (
    Account,
    CatalogueDocument,
    Node,
    NotificationChannel,
    PrintAttempt,
    PrintJob,
    ProcessingRun,
    WorkspaceMember,
)
from pandary.domain.operations import enqueue_outbox

logger = logging.getLogger(__name__)

PLANNER_ADVISORY_LOCK = 0x504C414E4E4552  # "PLANNER", stable and non-secret.
DUE_WINDOW_DAYS = 7
FAILED_ROW_LIMIT = 500
FAILURE_GRACE_SECONDS = timedelta(seconds=30)
REVIEW_MESSAGE_INTERVAL = timedelta(hours=1)
ACTIVE_PRINT_STATES = (
    "queued",
    "waiting_for_printer",
    "claimed",
    "preparing",
    "connecting",
    "sending",
    "awaiting_completion",
)
_ZERO_ID = uuid.UUID(int=0)


@dataclass(slots=True)
class _WorkspaceFacts:
    workspace_id: uuid.UUID
    review_count: int | None = None
    failed_runs: list[ProcessingRun] = field(default_factory=list)
    failed_prints: list[tuple[PrintAttempt, PrintJob]] = field(default_factory=list)
    due_rows: dict[date, list[dict[str, object]]] = field(default_factory=dict)
    low_stock: list[dict[str, object]] | None = None


def _instant(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
    except ValueError:
        return None
    return parsed.replace(tzinfo=UTC) if parsed.tzinfo is None else parsed


def _iso(value: datetime | None) -> str | None:
    return None if value is None else value.astimezone(UTC).isoformat()


def _position(value: object) -> tuple[datetime, uuid.UUID] | None:
    if not isinstance(value, dict):
        return None
    instant = _instant(value.get("position_at"))
    raw_id = value.get("position_id")
    if instant is None or not isinstance(raw_id, str):
        return None
    try:
        return instant, uuid.UUID(raw_id)
    except ValueError:
        return None


def _position_payload(instant: datetime, identifier: uuid.UUID) -> dict[str, str]:
    return {"position_at": instant.astimezone(UTC).isoformat(), "position_id": str(identifier)}


def _after(instant: datetime, identifier: uuid.UUID, position: tuple[datetime, uuid.UUID]) -> bool:
    return (instant, identifier) > position


def _run_instant(run: ProcessingRun) -> datetime:
    return run.completed_at or run.updated_at or run.created_at


def _run_position_expression() -> ColumnElement[datetime]:
    return func.coalesce(ProcessingRun.completed_at, ProcessingRun.updated_at)


def _latest_print_attempts(workspace_id: uuid.UUID) -> Subquery:
    return (
        select(
            PrintAttempt.job_id.label("job_id"),
            func.max(PrintAttempt.sequence).label("sequence"),
        )
        .where(PrintAttempt.workspace_id == workspace_id)
        .group_by(PrintAttempt.job_id)
        .subquery()
    )


def initial_cursor(*, review_count: int, now: datetime) -> dict[str, object]:
    """A new channel starts from now: no old review items and no old failures."""

    return {
        "review": {"count": review_count, "last_message_at": None},
        "failed_runs": _position_payload(now, _ZERO_ID),
        "failed_prints": _position_payload(now, _ZERO_ID),
        "due": {"last_check_date": None, "announced": []},
        "low_stock": {"last_check_date": None, "announced": []},
    }


def due_check_moment(
    now: datetime,
    *,
    time_zone: str,
    send_hour: int,
    last_check_date: str | None,
) -> tuple[date, bool]:
    """The channel-local date and whether today's due check is still owed.

    The hour is read from the zone-aware local time, so a daylight-saving change
    moves the send hour with the wall clock instead of the UTC offset.
    """

    try:
        zone = ZoneInfo(time_zone)
    except ZoneInfoNotFoundError, ValueError:
        zone = ZoneInfo("UTC")
    local = now.astimezone(zone)
    today = local.date()
    return today, local.hour >= send_hour and last_check_date != today.isoformat()


def _event_key(channel: NotificationChannel, kind: str, identity: str, now: datetime) -> str:
    """A key unique to this queueing; the cursor keeps a second one from arising."""

    return f"notification.send:{channel.id}:{kind}:{identity}:{int(now.timestamp())}"


def _enqueue(
    session: AsyncSession,
    channel: NotificationChannel,
    *,
    kind: str,
    count: int,
    items: list[dict[str, object]],
    event_key: str,
) -> None:
    enqueue_outbox(
        session,
        workspace_id=channel.workspace_id,
        event_key=event_key,
        topic="notification.send",
        aggregate_type="notification_channel",
        aggregate_id=channel.id,
        payload={
            "channel_id": str(channel.id),
            "kind": kind,
            "count": count,
            "items": items[:10],
        },
    )


async def _record_names(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: set[uuid.UUID],
) -> dict[uuid.UUID, str]:
    if not node_ids:
        return {}
    rows = (
        await session.execute(
            select(Node.id, Node.provisional_name, CatalogueDocument.title)
            .outerjoin(
                CatalogueDocument,
                and_(
                    CatalogueDocument.workspace_id == Node.workspace_id,
                    CatalogueDocument.node_id == Node.id,
                ),
            )
            .where(Node.workspace_id == workspace_id, Node.id.in_(node_ids))
        )
    ).all()
    return {
        identifier: (title or provisional_name or "Unnamed record")
        for identifier, provisional_name, title in rows
    }


def _run_node_id(run: ProcessingRun) -> uuid.UUID | None:
    raw = run.input_manifest.get("target_node_id")
    if not isinstance(raw, str):
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


async def _run_items(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    runs: list[ProcessingRun],
) -> list[dict[str, object]]:
    names = await _record_names(
        session,
        workspace_id=workspace_id,
        node_ids={node_id for run in runs if (node_id := _run_node_id(run)) is not None},
    )
    return [
        {
            "record_id": str(run.id),
            "name": names.get(_run_node_id(run) or _ZERO_ID, "Processing run"),
            "reason": run.failure_code or "processing_failed",
            "date": _run_instant(run).date().isoformat(),
        }
        for run in runs[:10]
    ]


def _print_items(rows: list[tuple[PrintAttempt, PrintJob]]) -> list[dict[str, object]]:
    items: list[dict[str, object]] = []
    for attempt, job in rows[:10]:
        raw_name = job.document_snapshot.get("name")
        name = raw_name if isinstance(raw_name, str) and raw_name else "Print job"
        finished = attempt.finished_at or attempt.created_at
        items.append(
            {
                "record_id": str(job.id),
                "name": name,
                "reason": attempt.error_code or job.last_error_code or "print_failed",
                "date": finished.date().isoformat(),
            }
        )
    return items


def _is_overdue(row: dict[str, object], today: date) -> bool:
    due_on = row.get("due_on")
    return isinstance(due_on, date) and due_on < today


def _due_item(row: dict[str, object]) -> dict[str, object]:
    due_on = row.get("due_on")
    raw_name = row.get("name")
    return {
        "record_id": str(row.get("node_id")),
        "name": raw_name if isinstance(raw_name, str) and raw_name else None,
        "reason": str(row.get("reason") or ""),
        "date": due_on.isoformat() if isinstance(due_on, date) else str(due_on or ""),
    }


async def _workspace_facts(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    channels: list[NotificationChannel],
    now: datetime,
) -> _WorkspaceFacts:
    facts = _WorkspaceFacts(workspace_id=workspace_id)
    cutoff = now - FAILURE_GRACE_SECONDS
    if any("review" in channel.events for channel in channels):
        facts.review_count = await _pending_affected_record_count(
            session, workspace_id=workspace_id
        )

    run_positions = [
        position
        for channel in channels
        if "processing_failed" in channel.events
        and (position := _position(channel.cursor.get("failed_runs"))) is not None
    ]
    if run_positions:
        floor = min(run_positions)
        position_expression = _run_position_expression()
        facts.failed_runs = list(
            (
                await session.scalars(
                    select(ProcessingRun)
                    .where(
                        ProcessingRun.workspace_id == workspace_id,
                        ProcessingRun.state == "failed_permanent",
                        position_expression <= cutoff,
                        or_(
                            position_expression > floor[0],
                            and_(position_expression == floor[0], ProcessingRun.id > floor[1]),
                        ),
                    )
                    .order_by(position_expression, ProcessingRun.id)
                    .limit(FAILED_ROW_LIMIT)
                )
            ).all()
        )

    print_positions = [
        position
        for channel in channels
        if "print_failed" in channel.events
        and (position := _position(channel.cursor.get("failed_prints"))) is not None
    ]
    if print_positions:
        floor = min(print_positions)
        latest_attempts = _latest_print_attempts(workspace_id)
        facts.failed_prints = [
            (attempt, job)
            for attempt, job in (
                await session.execute(
                    select(PrintAttempt, PrintJob)
                    .join(PrintJob, PrintJob.id == PrintAttempt.job_id)
                    .join(
                        latest_attempts,
                        and_(
                            latest_attempts.c.job_id == PrintAttempt.job_id,
                            latest_attempts.c.sequence == PrintAttempt.sequence,
                        ),
                    )
                    .where(
                        PrintAttempt.workspace_id == workspace_id,
                        PrintAttempt.state == "failed",
                        PrintAttempt.finished_at <= cutoff,
                        PrintJob.workspace_id == workspace_id,
                        PrintJob.state.not_in(ACTIVE_PRINT_STATES),
                        or_(
                            PrintAttempt.finished_at > floor[0],
                            and_(
                                PrintAttempt.finished_at == floor[0],
                                PrintAttempt.id > floor[1],
                            ),
                        ),
                    )
                    .order_by(PrintAttempt.finished_at, PrintAttempt.id)
                    .limit(FAILED_ROW_LIMIT)
                )
            ).all()
        ]
    return facts


async def _due_rows(
    session: AsyncSession,
    facts: _WorkspaceFacts,
    today: date,
) -> list[dict[str, object]]:
    if today not in facts.due_rows:
        result = await session.execute(
            _DUE_NOTIFICATION_SQL,
            {
                "workspace_id": facts.workspace_id,
                "today": today,
                "within_days": DUE_WINDOW_DAYS,
            },
        )
        facts.due_rows[today] = [dict(row) for row in result.mappings().all()]
    return facts.due_rows[today]


async def _plan_review(
    session: AsyncSession,
    channel: NotificationChannel,
    facts: _WorkspaceFacts,
    cursor: dict[str, object],
    *,
    now: datetime,
) -> int:
    if facts.review_count is None:
        return 0
    current = facts.review_count
    stored = cursor.get("review")
    review = dict(stored) if isinstance(stored, dict) else {}
    count = review.get("count")
    queued = 0
    if not isinstance(count, int):
        review = {"count": current, "last_message_at": _iso(now)}
    elif current > count:
        last_at = _instant(review.get("last_message_at"))
        if last_at is None or now - last_at >= REVIEW_MESSAGE_INTERVAL:
            _enqueue(
                session,
                channel,
                kind="review",
                count=current,
                items=[],
                event_key=_event_key(channel, "review", str(current), now),
            )
            queued = 1
            review = {"count": current, "last_message_at": _iso(now)}
    elif current < count:
        # Decisions lowered the inbox, so a later arrival must be noticed again.
        review = {"count": current, "last_message_at": review.get("last_message_at")}
    cursor["review"] = review
    return queued


def _plan_failed_runs(
    facts: _WorkspaceFacts,
    cursor: dict[str, object],
    *,
    now: datetime,
) -> list[ProcessingRun]:
    position = _position(cursor.get("failed_runs"))
    if position is None:
        cursor["failed_runs"] = _position_payload(now, _ZERO_ID)
        return []
    fresh = [run for run in facts.failed_runs if _after(_run_instant(run), run.id, position)]
    if fresh:
        cursor["failed_runs"] = _position_payload(_run_instant(fresh[-1]), fresh[-1].id)
    return fresh


def _plan_failed_prints(
    facts: _WorkspaceFacts,
    cursor: dict[str, object],
    *,
    now: datetime,
) -> list[tuple[PrintAttempt, PrintJob]]:
    position = _position(cursor.get("failed_prints"))
    if position is None:
        cursor["failed_prints"] = _position_payload(now, _ZERO_ID)
        return []
    fresh = [
        (attempt, job)
        for attempt, job in facts.failed_prints
        if _after(attempt.finished_at or attempt.created_at, attempt.id, position)
    ]
    if fresh:
        last = fresh[-1][0]
        cursor["failed_prints"] = _position_payload(last.finished_at or last.created_at, last.id)
    return fresh


async def _plan_due(
    session: AsyncSession,
    channel: NotificationChannel,
    facts: _WorkspaceFacts,
    cursor: dict[str, object],
    *,
    now: datetime,
) -> int:
    stored = cursor.get("due")
    due = dict(stored) if isinstance(stored, dict) else {}
    raw_last_check = due.get("last_check_date")
    today, check_owed = due_check_moment(
        now,
        time_zone=channel.time_zone,
        send_hour=channel.send_hour,
        last_check_date=raw_last_check if isinstance(raw_last_check, str) else None,
    )
    if not check_owed:
        cursor["due"] = due
        return 0
    rows = await _due_rows(session, facts, today)
    current = {
        f"{row.get('node_id')}:{row.get('reason')}:{_due_item(row)['date']}": row for row in rows
    }
    raw_announced = due.get("announced")
    announced = {
        key
        for key in (raw_announced if isinstance(raw_announced, list) else [])
        if isinstance(key, str) and key in current
    }
    wanted = [key for key in current if key not in announced]
    if today.weekday() == 0:
        overdue = [key for key, row in current.items() if _is_overdue(row, today)]
        wanted = list(dict.fromkeys([*wanted, *overdue]))
    if wanted:

        def order_key(key: str) -> tuple[date, str]:
            row = current[key]
            due_on = row.get("due_on")
            return (
                due_on if isinstance(due_on, date) else date.max,
                str(row.get("name") or ""),
            )

        ordered = sorted(wanted, key=order_key)
        items = [_due_item(current[key]) for key in ordered[:10]]
        unnamed = {uuid.UUID(str(item["record_id"])) for item in items if item["name"] is None}
        if unnamed:
            names = await _record_names(session, workspace_id=facts.workspace_id, node_ids=unnamed)
            for item in items:
                if item["name"] is None:
                    item["name"] = names.get(uuid.UUID(str(item["record_id"])), "Unnamed record")
        _enqueue(
            session,
            channel,
            kind="due",
            count=len(ordered),
            items=items,
            event_key=_event_key(channel, "due", today.isoformat(), now),
        )
        announced.update(ordered)
    cursor["due"] = {"last_check_date": today.isoformat(), "announced": sorted(announced)}
    return 1 if wanted else 0


async def _low_stock_items(
    session: AsyncSession, facts: _WorkspaceFacts
) -> list[dict[str, object]]:
    if facts.low_stock is None:
        rows = await session.execute(
            LOW_STOCK_NOTIFICATION_SQL, {"workspace_id": facts.workspace_id}
        )
        facts.low_stock = [
            {
                "record_id": str(row["node_id"]),
                "name": row["name"],
                "reason": "low_stock",
                "quantity": plain_number(row["quantity"]),
                "minimum": plain_number(row["minimum"]),
            }
            for row in rows.mappings()
        ]
    return facts.low_stock


async def _plan_low_stock(
    session: AsyncSession,
    channel: NotificationChannel,
    facts: _WorkspaceFacts,
    cursor: dict[str, object],
    *,
    now: datetime,
) -> int:
    """Announce once what fell below its minimum; buying enough makes it news again."""

    stored = cursor.get("low_stock")
    low = dict(stored) if isinstance(stored, dict) else {}
    raw_last_check = low.get("last_check_date")
    today, check_owed = due_check_moment(
        now,
        time_zone=channel.time_zone,
        send_hour=channel.send_hour,
        last_check_date=raw_last_check if isinstance(raw_last_check, str) else None,
    )
    if not check_owed:
        return 0
    items = await _low_stock_items(session, facts)
    raw_announced = low.get("announced")
    announced = set(raw_announced) if isinstance(raw_announced, list) else set()
    fresh = [item for item in items if item["record_id"] not in announced]
    if fresh:
        _enqueue(
            session,
            channel,
            kind="low_stock",
            count=len(fresh),
            items=fresh[:10],
            event_key=_event_key(channel, "low_stock", today.isoformat(), now),
        )
    cursor["low_stock"] = {
        "last_check_date": today.isoformat(),
        "announced": sorted(str(item["record_id"]) for item in items),
    }
    return 1 if fresh else 0


async def _plan_channel(
    session: AsyncSession,
    channel: NotificationChannel,
    facts: _WorkspaceFacts,
    *,
    workspace_id: uuid.UUID,
    now: datetime,
) -> int:
    cursor = dict(channel.cursor)
    before = dict(cursor)
    queued = 0
    if "review" in channel.events:
        queued += await _plan_review(session, channel, facts, cursor, now=now)
    if "processing_failed" in channel.events:
        fresh_runs = _plan_failed_runs(facts, cursor, now=now)
        if fresh_runs:
            _enqueue(
                session,
                channel,
                kind="processing_failed",
                count=len(fresh_runs),
                items=await _run_items(session, workspace_id=workspace_id, runs=fresh_runs),
                event_key=_event_key(channel, "processing_failed", str(fresh_runs[-1].id), now),
            )
            queued += 1
    if "print_failed" in channel.events:
        fresh_prints = _plan_failed_prints(facts, cursor, now=now)
        if fresh_prints:
            _enqueue(
                session,
                channel,
                kind="print_failed",
                count=len(fresh_prints),
                items=_print_items(fresh_prints),
                event_key=_event_key(channel, "print_failed", str(fresh_prints[-1][0].id), now),
            )
            queued += 1
    if "due" in channel.events:
        queued += await _plan_due(session, channel, facts, cursor, now=now)
    if "low_stock" in channel.events:
        queued += await _plan_low_stock(session, channel, facts, cursor, now=now)
    if cursor != before:
        channel.cursor = cursor
    return queued


async def _plan_workspace(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    channels: list[NotificationChannel],
    now: datetime,
) -> int:
    facts = await _workspace_facts(session, workspace_id=workspace_id, channels=channels, now=now)
    queued = 0
    for channel in channels:
        channel_id = channel.id
        try:
            async with session.begin_nested():
                channel_queued = await _plan_channel(
                    session,
                    channel,
                    facts,
                    workspace_id=workspace_id,
                    now=now,
                )
        except Exception as error:
            logger.warning(
                "Notification planning failed for channel %s: %s",
                channel_id,
                type(error).__name__,
            )
            continue
        queued += channel_queued
    return queued


async def plan_notifications(session: AsyncSession, *, now: datetime) -> int:
    """Queue every message that is new for the eligible channels of each workspace.

    Returns the number of queued messages. The caller owns the transaction, so the
    cursors and their outbox events commit together.
    """

    channels = list(
        (
            await session.scalars(
                select(NotificationChannel)
                .join(Account, Account.id == NotificationChannel.account_id)
                .join(
                    WorkspaceMember,
                    and_(
                        WorkspaceMember.workspace_id == NotificationChannel.workspace_id,
                        WorkspaceMember.account_id == NotificationChannel.account_id,
                    ),
                )
                .where(
                    NotificationChannel.enabled,
                    NotificationChannel.kind.in_(("webhook", "email")),
                    Account.is_active,
                    WorkspaceMember.revoked_at.is_(None),
                )
                .order_by(NotificationChannel.workspace_id, NotificationChannel.id)
                # A PATCH holds one channel row; skipping it keeps the pass short and
                # means the planner never overwrites a cursor reset with stale state.
                .with_for_update(of=NotificationChannel, skip_locked=True)
            )
        ).all()
    )
    by_workspace: dict[uuid.UUID, list[NotificationChannel]] = {}
    for channel in channels:
        by_workspace.setdefault(channel.workspace_id, []).append(channel)

    queued = 0
    for workspace_id, workspace_channels in by_workspace.items():
        try:
            async with session.begin_nested():
                workspace_queued = await _plan_workspace(
                    session,
                    workspace_id=workspace_id,
                    channels=workspace_channels,
                    now=now,
                )
        except Exception as error:
            logger.warning(
                "Notification planning failed for workspace %s: %s",
                workspace_id,
                type(error).__name__,
            )
            continue
        queued += workspace_queued
    return queued


async def plan_notifications_once(
    factory: async_sessionmaker[AsyncSession],
    *,
    now: datetime | None = None,
) -> int:
    """Run one locked planning pass in its own transaction; failures never escape."""

    try:
        async with factory() as session, session.begin():
            locked = await session.scalar(
                text("SELECT pg_try_advisory_xact_lock(:key)"),
                {"key": PLANNER_ADVISORY_LOCK},
            )
            if locked is not True:
                return 0
            return await plan_notifications(session, now=now or datetime.now(UTC))
    except Exception as error:
        logger.warning("Notification planning failed: %s", type(error).__name__)
        return 0
