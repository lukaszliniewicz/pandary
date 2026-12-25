import asyncio
import signal
import uuid
from collections.abc import Awaitable, Callable
from contextlib import suppress
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, or_, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pandary.config import get_settings
from pandary.db.models import OutboxDeliveryAttempt, OutboxEvent
from pandary.db.session import create_engine, create_session_factory
from pandary.notifications.planner import plan_notifications_once
from pandary.observability import quiet_http_client_logging
from pandary.outbox import (
    CLAIM_SECONDS,
    MAX_ATTEMPTS,
    WORK_SECONDS,
    retry_delay,
    safe_delivery_failure,
)
from pandary.worker import broker, process_outbox_event

Publisher = Callable[[str, str], Awaitable[None]]
PLANNING_INTERVAL_SECONDS = 60.0


async def _taskiq_publish(event_id: str, attempt_id: str) -> None:
    await process_outbox_event.kiq(event_id, attempt_id)


async def dispatch_once(
    factory: async_sessionmaker[AsyncSession],
    *,
    publisher: Publisher = _taskiq_publish,
) -> int:
    now = datetime.now(UTC)
    claimed: list[tuple[uuid.UUID, uuid.UUID]] = []
    async with factory() as session:
        events = list(
            (
                await session.scalars(
                    select(OutboxEvent)
                    .where(
                        or_(
                            and_(
                                OutboxEvent.state.in_(["pending", "retry_wait"]),
                                OutboxEvent.available_at <= now,
                            ),
                            and_(
                                OutboxEvent.state.in_(["publishing", "published"]),
                                OutboxEvent.locked_until < now,
                            ),
                        )
                    )
                    .order_by(OutboxEvent.priority, OutboxEvent.available_at)
                    .limit(50)
                    .with_for_update(skip_locked=True)
                )
            ).all()
        )
        for event in events:
            if event.current_delivery_attempt_id is not None:
                await session.execute(
                    update(OutboxDeliveryAttempt)
                    .where(
                        OutboxDeliveryAttempt.id == event.current_delivery_attempt_id,
                        OutboxDeliveryAttempt.workspace_id == event.workspace_id,
                        OutboxDeliveryAttempt.state.in_({"claimed", "published", "running"}),
                    )
                    .values(
                        state="interrupted",
                        failure_code="delivery_lease_expired",
                        failure_detail=(
                            "The prior delivery lease expired before completion was confirmed."
                        ),
                        completed_at=now,
                    )
                )
            event.state = "publishing"
            event.attempts += 1
            event.locked_until = now + timedelta(seconds=CLAIM_SECONDS)
            event.published_at = None
            event.last_error_code = None
            event.last_error = None
            attempt = OutboxDeliveryAttempt(
                id=uuid.uuid7(),
                workspace_id=event.workspace_id,
                outbox_event_id=event.id,
                retry_generation=event.retry_generation,
                attempt_number=event.attempts,
                state="claimed",
                claimed_at=now,
            )
            session.add(attempt)
            event.current_delivery_attempt_id = attempt.id
            claimed.append((event.id, attempt.id))
        await session.commit()

    for event_id, attempt_id in claimed:
        try:
            await publisher(str(event_id), str(attempt_id))
        except Exception as error:
            failure = safe_delivery_failure(error, phase="publish")
            async with factory() as session:
                current = await session.get(OutboxEvent, event_id, with_for_update=True)
                current_attempt = await session.get(
                    OutboxDeliveryAttempt, attempt_id, with_for_update=True
                )
                if (
                    current is not None
                    and current_attempt is not None
                    and current.current_delivery_attempt_id == current_attempt.id
                    and current.state == "publishing"
                    and current_attempt.state == "claimed"
                ):
                    current.state = (
                        "dead_letter" if current.attempts >= MAX_ATTEMPTS else "retry_wait"
                    )
                    current.available_at = datetime.now(UTC) + retry_delay(current.attempts)
                    current.locked_until = None
                    current.last_error_code = failure.code
                    current.last_error = failure.detail
                    current_attempt.state = "failed"
                    current_attempt.failure_code = failure.code
                    current_attempt.failure_detail = failure.detail
                    current_attempt.completed_at = datetime.now(UTC)
                    await session.commit()
        else:
            async with factory() as session:
                current = await session.get(OutboxEvent, event_id, with_for_update=True)
                current_attempt = await session.get(
                    OutboxDeliveryAttempt, attempt_id, with_for_update=True
                )
                if (
                    current is not None
                    and current_attempt is not None
                    and current.current_delivery_attempt_id == current_attempt.id
                    and current.state == "publishing"
                    and current_attempt.state == "claimed"
                ):
                    published_at = datetime.now(UTC)
                    current.state = "published"
                    current.published_at = published_at
                    current.locked_until = published_at + timedelta(seconds=WORK_SECONDS)
                    current.last_error_code = None
                    current.last_error = None
                    current_attempt.state = "published"
                    current_attempt.published_at = published_at
                    await session.commit()
    return len(events)


async def run_forever(*, stop_requested: asyncio.Event | None = None) -> None:
    settings = get_settings()
    engine = create_engine(settings)
    factory = create_session_factory(engine)
    loop = asyncio.get_running_loop()
    registered_signals: list[signal.Signals] = []
    if stop_requested is None:
        stop_requested = asyncio.Event()
        for signal_number in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(signal_number, stop_requested.set)
            except NotImplementedError, RuntimeError:
                # Windows test/development loops may not implement POSIX signal
                # handlers. Linux production always does.
                continue
            registered_signals.append(signal_number)
    await broker.startup()
    planner_task: asyncio.Task[int] | None = None
    next_planning_at = loop.time()
    try:
        while not stop_requested.is_set():
            if loop.time() >= next_planning_at and (planner_task is None or planner_task.done()):
                planner_task = asyncio.create_task(plan_notifications_once(factory))
                next_planning_at = loop.time() + PLANNING_INTERVAL_SECONDS
            dispatched = await dispatch_once(factory)
            with suppress(TimeoutError):
                await asyncio.wait_for(stop_requested.wait(), timeout=0.1 if dispatched else 0.75)
    finally:
        if planner_task is not None and not planner_task.done():
            planner_task.cancel()
            with suppress(asyncio.CancelledError):
                await planner_task
        for signal_number in registered_signals:
            loop.remove_signal_handler(signal_number)
        await broker.shutdown()
        await engine.dispose()


def main() -> None:
    quiet_http_client_logging()
    with suppress(KeyboardInterrupt):
        asyncio.run(run_forever())


if __name__ == "__main__":
    main()
