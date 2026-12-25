import asyncio
import logging
import random
import uuid
from collections.abc import AsyncGenerator
from datetime import UTC, datetime, timedelta

import httpx
from redis.exceptions import ConnectionError as RedisConnectionError
from redis.exceptions import TimeoutError as RedisTimeoutError
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from taskiq import AckableMessage, TaskiqEvents, TaskiqState
from taskiq_redis import RedisStreamBroker

from pandary.ai.budgets import ProviderRateLimitExceeded
from pandary.config import Settings, get_settings
from pandary.db.models import (
    NotificationChannel,
    OutboxDeliveryAttempt,
    OutboxEvent,
    ProcessingRun,
    TranscriptionJob,
)
from pandary.db.session import create_engine, create_session_factory
from pandary.domain.erasure_jobs import run_erasure_job_once
from pandary.domain.projection import project_catalogue_node, project_catalogue_subtree
from pandary.mail import shutdown_mail_executor
from pandary.media.derivatives import derive_crop
from pandary.media.erasure import finish_erasure
from pandary.media.image_derivatives.service import derive_image
from pandary.net.guarded import outgoing_async_client
from pandary.notifications.webhook import (
    NOTIFICATION_TIMEOUT_SECONDS,
    handle_notification_send,
)
from pandary.observability import quiet_http_client_logging
from pandary.outbox import (
    HEARTBEAT_SECONDS,
    MAX_ATTEMPTS,
    WORK_SECONDS,
    OutboxDeliveryError,
    SafeDeliveryFailure,
    retry_delay,
    safe_delivery_failure,
)
from pandary.processing.engine import execute_processing_run
from pandary.processing.transcription import execute_transcription_job, fail_transcription_delivery
from pandary.search.embeddings import (
    fail_embedding_projection_event,
    index_node_embeddings,
    lock_embedding_projection,
    purge_embedding_projection_build,
)

settings = get_settings()

quiet_http_client_logging()

logger = logging.getLogger(__name__)


class ResilientRedisStreamBroker(RedisStreamBroker):
    """Reconnect an idle stream consumer instead of killing its worker process."""

    reconnect_delay_seconds = 0.25
    maximum_reconnect_delay_seconds = 5.0

    async def _listen_once(self) -> AsyncGenerator[AckableMessage]:
        async for message in super().listen():
            yield message

    async def listen(self) -> AsyncGenerator[AckableMessage]:
        delay = self.reconnect_delay_seconds
        while True:
            try:
                async for message in self._listen_once():
                    delay = self.reconnect_delay_seconds
                    yield message
            except (RedisConnectionError, RedisTimeoutError) as error:
                logger.warning(
                    "Valkey stream read failed; reconnecting the queue consumer: %s",
                    type(error).__name__,
                )
                await asyncio.sleep(delay)
                delay = min(delay * 2, self.maximum_reconnect_delay_seconds)


broker = ResilientRedisStreamBroker(
    settings.broker_url.get_secret_value(),
    queue_name="pandary",
    consumer_group_name="pandary-workers",
    xread_block=2000,
    socket_timeout=10,
    socket_connect_timeout=5,
    health_check_interval=30,
    retry_on_timeout=True,
)


@broker.on_event(TaskiqEvents.WORKER_SHUTDOWN)
async def _close_mail_executor(state: TaskiqState) -> None:
    shutdown_mail_executor()


EMBEDDING_CAPACITY_RETRY_MIN_SECONDS = 2.0
EMBEDDING_CAPACITY_RETRY_MAX_SECONDS = 60.0


def embedding_capacity_retry_at(
    retry_after_seconds: float | None,
    *,
    deferrals: int = 0,
    now: datetime | None = None,
) -> datetime:
    """When to retry an embedding that found its provider busy.

    The wait doubles with each deferral up to a minute, with jitter, so a large build
    queued behind a small provider does not keep the outbox spinning.
    """
    ceiling = min(
        EMBEDDING_CAPACITY_RETRY_MAX_SECONDS,
        EMBEDDING_CAPACITY_RETRY_MIN_SECONDS * 2 ** min(max(deferrals, 0), 5),
    )
    delay = max(retry_after_seconds or 0.0, random.uniform(ceiling / 2, ceiling))
    return (now or datetime.now(UTC)) + timedelta(seconds=delay)


async def _handle_event(
    session: AsyncSession,
    event: OutboxEvent,
    *,
    client: httpx.AsyncClient | None = None,
    runtime_settings: Settings | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> datetime | None:
    if event.topic == "catalogue.project":
        node_id = uuid.UUID(str(event.payload["node_id"]))
        source_version = int(event.payload["source_version"])
        await project_catalogue_node(
            session,
            workspace_id=event.workspace_id,
            node_id=node_id,
            source_version=source_version,
        )
        return None
    if event.topic == "catalogue.project_subtree":
        await project_catalogue_subtree(
            session,
            workspace_id=event.workspace_id,
            root_node_id=uuid.UUID(str(event.payload["root_node_id"])),
        )
        return None
    if event.topic == "media.derive_crop":
        lineage_event_id = uuid.UUID(str(event.payload["lineage_event_id"]))
        result_node_id = uuid.UUID(str(event.payload["result_node_id"]))
        raw_result_version = event.payload.get("expected_result_version")
        expected_result_version = (
            int(raw_result_version) if raw_result_version is not None else None
        )
        raw_representative = event.payload.get("expected_representative_media_id")
        expected_representative_media_id = (
            uuid.UUID(str(raw_representative)) if raw_representative is not None else None
        )
        resolved_settings = runtime_settings or settings
        await derive_crop(
            session,
            workspace_id=event.workspace_id,
            lineage_event_id=lineage_event_id,
            result_node_id=result_node_id,
            expected_result_version=expected_result_version,
            expected_representative_media_id=expected_representative_media_id,
            media_root=resolved_settings.media_root,
        )
        return None
    if event.topic == "media.derive_image":
        resolved_settings = runtime_settings or settings
        await derive_image(
            session,
            workspace_id=event.workspace_id,
            source_media_id=uuid.UUID(str(event.payload["source_media_id"])),
            source_sha256=str(event.payload["source_sha256"]),
            profile_snapshot=event.payload["profile"],
            media_root=resolved_settings.media_root,
            encoding_concurrency=resolved_settings.image_encoding_concurrency,
            encoding_threads=resolved_settings.image_encoding_threads,
        )
        return None
    if event.topic == "processing.run":
        run_id = uuid.UUID(str(event.payload["processing_run_id"]))
        run = await session.scalar(
            select(ProcessingRun).where(
                ProcessingRun.id == run_id,
                ProcessingRun.workspace_id == event.workspace_id,
            )
        )
        if run is not None and run.observation_id is not None:
            active_asr = await session.scalar(
                select(TranscriptionJob.id)
                .where(
                    TranscriptionJob.workspace_id == event.workspace_id,
                    TranscriptionJob.observation_id == run.observation_id,
                    TranscriptionJob.state.in_(("queued", "running", "retry_wait")),
                )
                .limit(1)
            )
            if active_asr is not None:
                return datetime.now(UTC) + timedelta(seconds=15)
        resolved_settings = runtime_settings or settings
        if client is not None:
            await execute_processing_run(
                session,
                workspace_id=event.workspace_id,
                run_id=run_id,
                settings=resolved_settings,
                client=client,
            )
        else:
            async with outgoing_async_client(
                follow_redirects=False,
                headers={"Accept": "application/json", "User-Agent": "Pandary/worker"},
            ) as processing_client:
                await execute_processing_run(
                    session,
                    workspace_id=event.workspace_id,
                    run_id=run_id,
                    settings=resolved_settings,
                    client=processing_client,
                )
        return None
    if event.topic == "transcription.run":
        if client is not None:
            return await execute_transcription_job(
                session,
                workspace_id=event.workspace_id,
                job_id=uuid.UUID(str(event.payload["transcription_job_id"])),
                settings=runtime_settings or settings,
                client=client,
            )
        async with outgoing_async_client(follow_redirects=False) as transcription_client:
            return await execute_transcription_job(
                session,
                workspace_id=event.workspace_id,
                job_id=uuid.UUID(str(event.payload["transcription_job_id"])),
                settings=runtime_settings or settings,
                client=transcription_client,
            )
    if event.topic == "embedding.index":
        resolved_settings = runtime_settings or settings
        node_id = uuid.UUID(str(event.payload["node_id"]))
        source_version = int(event.payload["source_version"])
        revision_id = uuid.UUID(str(event.payload["model_revision_id"]))
        index_generation = int(event.payload["index_generation"])
        build_value = event.payload.get("projection_build_id")
        projection_build_id = uuid.UUID(build_value) if isinstance(build_value, str) else None
        # Read now: the rollback below expires the event, and reloading an expired row
        # from inside an async handler fails.
        deferrals = event.retry_generation

        async def index_with(embedding_client: httpx.AsyncClient) -> None:
            await index_node_embeddings(
                session,
                settings=resolved_settings,
                client=embedding_client,
                workspace_id=event.workspace_id,
                node_id=node_id,
                source_version=source_version,
                revision_id=revision_id,
                index_generation=index_generation,
                projection_build_id=projection_build_id,
            )

        try:
            if client is not None:
                await index_with(client)
            else:
                async with outgoing_async_client(
                    follow_redirects=False,
                    headers={"Accept": "application/json", "User-Agent": "Pandary/worker"},
                ) as embedding_client:
                    await index_with(embedding_client)
        except ProviderRateLimitExceeded as error:
            # A full provider or an exhausted rate window says nothing about this node.
            # Counting it as a failed attempt lets a busy build dead-letter healthy items
            # and fail the whole generation, so wait and try again instead.
            await session.rollback()
            return embedding_capacity_retry_at(
                error.retry_after_seconds,
                deferrals=deferrals,
            )
        return None
    if event.topic == "embedding.gc":
        build_value = event.payload.get("projection_build_id")
        if not isinstance(build_value, str):
            raise ValueError("Embedding cleanup event is missing projection_build_id")
        return await purge_embedding_projection_build(
            session,
            workspace_id=event.workspace_id,
            build_id=uuid.UUID(build_value),
        )
    if event.topic == "erasure.finish":
        resolved_settings = runtime_settings or settings
        erasure_id = uuid.UUID(str(event.payload["erasure_id"]))
        await finish_erasure(
            session,
            media_root=resolved_settings.media_root,
            erasure_id=erasure_id,
            session_factory=session_factory,
        )
        return None
    if event.topic == "erasure.run":
        job_id = uuid.UUID(str(event.payload["job_id"]))
        await run_erasure_job_once(
            session,
            workspace_id=event.workspace_id,
            job_id=job_id,
        )
        return None
    if event.topic == "notification.send":
        resolved_settings = runtime_settings or settings
        async with outgoing_async_client(
            allowlist=resolved_settings.outgoing_private_allowlist,
            timeout=httpx.Timeout(NOTIFICATION_TIMEOUT_SECONDS),
            follow_redirects=False,
            headers={"Accept": "application/json", "User-Agent": "Pandary/worker"},
        ) as notification_client:
            await handle_notification_send(
                session, event, client=notification_client, settings=resolved_settings
            )
        return None
    raise ValueError(f"Unsupported outbox topic: {event.topic}")


async def _begin_delivery(
    factory: async_sessionmaker[AsyncSession],
    *,
    event_id: uuid.UUID,
    attempt_id: uuid.UUID | None,
) -> uuid.UUID | None:
    async with factory() as session:
        event = await session.scalar(
            select(OutboxEvent).where(OutboxEvent.id == event_id).with_for_update()
        )
        if event is None:
            return None
        attempt: OutboxDeliveryAttempt | None = None
        if attempt_id is not None:
            attempt = await session.scalar(
                select(OutboxDeliveryAttempt)
                .where(
                    OutboxDeliveryAttempt.id == attempt_id,
                    OutboxDeliveryAttempt.outbox_event_id == event.id,
                    OutboxDeliveryAttempt.workspace_id == event.workspace_id,
                )
                .with_for_update()
            )
            if attempt is None or attempt.state in {
                "running",
                "succeeded",
                "failed",
                "interrupted",
                "superseded",
            }:
                return None
            if (
                event.current_delivery_attempt_id != attempt.id
                or event.retry_generation != attempt.retry_generation
            ):
                attempt.state = "superseded"
                attempt.failure_code = "delivery_superseded"
                attempt.failure_detail = "A newer delivery attempt replaced this work item."
                attempt.completed_at = datetime.now(UTC)
                await session.commit()
                return None
        elif event.current_delivery_attempt_id is not None:
            # Messages queued before the attempt-ledger migration have no attempt ID.
            return None

        if event.state == "completed":
            if attempt is not None:
                attempt.state = "superseded"
                attempt.failure_code = "event_already_completed"
                attempt.failure_detail = "The work item was already completed by another delivery."
                attempt.completed_at = datetime.now(UTC)
                await session.commit()
            return None
        if event.state not in {"publishing", "published"}:
            if attempt is not None:
                attempt.state = "superseded"
                attempt.failure_code = "delivery_no_longer_current"
                attempt.failure_detail = "The delivery was no longer eligible to run."
                attempt.completed_at = datetime.now(UTC)
                await session.commit()
            return None

        now = datetime.now(UTC)
        event.state = "published"
        event.locked_until = now + timedelta(seconds=WORK_SECONDS)
        if attempt is not None:
            attempt.state = "running"
            attempt.started_at = attempt.started_at or now
            attempt.heartbeat_at = now
        await session.commit()
        return event.workspace_id


async def _heartbeat_delivery(
    factory: async_sessionmaker[AsyncSession],
    *,
    event_id: uuid.UUID,
    attempt_id: uuid.UUID,
    stopped: asyncio.Event,
) -> None:
    while True:
        try:
            await asyncio.wait_for(stopped.wait(), timeout=HEARTBEAT_SECONDS)
            return
        except TimeoutError:
            pass
        now = datetime.now(UTC)
        try:
            async with factory() as session:
                refreshed_id = await session.scalar(
                    update(OutboxEvent)
                    .where(
                        OutboxEvent.id == event_id,
                        OutboxEvent.current_delivery_attempt_id == attempt_id,
                        OutboxEvent.state == "published",
                    )
                    .values(locked_until=now + timedelta(seconds=WORK_SECONDS))
                    .returning(OutboxEvent.id)
                )
                if refreshed_id is None:
                    await session.rollback()
                    return
                await session.execute(
                    update(OutboxDeliveryAttempt)
                    .where(
                        OutboxDeliveryAttempt.id == attempt_id,
                        OutboxDeliveryAttempt.state == "running",
                    )
                    .values(heartbeat_at=now)
                )
                await session.commit()
        except Exception as error:
            logger.warning(
                "Outbox heartbeat failed; the delivery lease may expire: %s",
                type(error).__name__,
            )


async def _finish_delivery(
    factory: async_sessionmaker[AsyncSession],
    *,
    event_id: uuid.UUID,
    attempt_id: uuid.UUID | None,
    failure: SafeDeliveryFailure | None,
    defer_until: datetime | None,
) -> None:
    async with factory() as session:
        event_hint = await session.scalar(select(OutboxEvent).where(OutboxEvent.id == event_id))
        if (
            failure is not None
            and event_hint is not None
            and event_hint.topic == "embedding.index"
            and isinstance(event_hint.payload.get("projection_build_id"), str)
        ):
            await lock_embedding_projection(session, workspace_id=event_hint.workspace_id)
        event = await session.scalar(
            select(OutboxEvent).where(OutboxEvent.id == event_id).with_for_update()
        )
        if event is None:
            return
        attempt = (
            await session.scalar(
                select(OutboxDeliveryAttempt)
                .where(
                    OutboxDeliveryAttempt.id == attempt_id,
                    OutboxDeliveryAttempt.outbox_event_id == event.id,
                    OutboxDeliveryAttempt.workspace_id == event.workspace_id,
                )
                .with_for_update()
            )
            if attempt_id is not None
            else None
        )
        is_current = (
            event.current_delivery_attempt_id == attempt_id
            if attempt_id is not None
            else event.current_delivery_attempt_id is None
        )
        now = datetime.now(UTC)
        if not is_current:
            if attempt is not None and attempt.state not in {
                "succeeded",
                "failed",
                "interrupted",
                "superseded",
            }:
                attempt.state = "superseded"
                attempt.failure_code = "delivery_superseded"
                attempt.failure_detail = "A newer delivery attempt replaced this work item."
                attempt.completed_at = now
                await session.commit()
            return

        if failure is None and defer_until is not None:
            event.state = "pending"
            event.available_at = max(defer_until, now)
            event.locked_until = None
            event.published_at = None
            event.last_error_code = None
            event.last_error = None
            event.retry_generation += 1
            event.attempts = 0
            event.current_delivery_attempt_id = None
            if attempt is not None:
                attempt.state = "succeeded"
                attempt.failure_code = None
                attempt.failure_detail = None
                attempt.completed_at = now
        elif failure is None:
            event.state = "completed"
            event.locked_until = None
            event.last_error_code = None
            event.last_error = None
            if attempt is not None:
                attempt.state = "succeeded"
                attempt.failure_code = None
                attempt.failure_detail = None
                attempt.completed_at = now
        else:
            event.state = "dead_letter" if event.attempts >= MAX_ATTEMPTS else "retry_wait"
            event.available_at = now + retry_delay(event.attempts)
            event.locked_until = None
            event.last_error_code = failure.code
            event.last_error = failure.detail
            if attempt is not None:
                attempt.state = "interrupted" if failure.code == "worker_interrupted" else "failed"
                attempt.failure_code = failure.code
                attempt.failure_detail = failure.detail
                attempt.completed_at = now
            if event.state == "dead_letter" and event.topic == "embedding.index":
                await fail_embedding_projection_event(
                    session,
                    event=event,
                    failure_detail=failure.detail,
                )
            if event.state == "dead_letter" and event.topic == "transcription.run":
                try:
                    await fail_transcription_delivery(
                        session,
                        workspace_id=event.workspace_id,
                        job_id=event.aggregate_id,
                    )
                except Exception:
                    # Roll back the dead letter too, so lease recovery can retry
                    # finalization. Never surface database or job details.
                    raise OutboxDeliveryError("transcription_delivery_finalize_failed") from None
            if event.state == "dead_letter" and event.topic == "notification.send":
                channel = await session.scalar(
                    select(NotificationChannel).where(
                        NotificationChannel.id == event.aggregate_id,
                        NotificationChannel.workspace_id == event.workspace_id,
                    )
                )
                if channel is not None:
                    channel.last_error = "Delivery failed after every attempt."
                    channel.last_error_at = now
        await session.commit()


async def execute_outbox_delivery(
    factory: async_sessionmaker[AsyncSession],
    *,
    event_id: uuid.UUID,
    attempt_id: uuid.UUID | None,
    client: httpx.AsyncClient,
    runtime_settings: Settings,
) -> None:
    workspace_id = await _begin_delivery(
        factory,
        event_id=event_id,
        attempt_id=attempt_id,
    )
    if workspace_id is None:
        return

    stopped = asyncio.Event()
    heartbeat = (
        asyncio.create_task(
            _heartbeat_delivery(
                factory,
                event_id=event_id,
                attempt_id=attempt_id,
                stopped=stopped,
            )
        )
        if attempt_id is not None
        else None
    )
    failure: SafeDeliveryFailure | None = None
    defer_until: datetime | None = None
    cancelled = False
    try:
        async with factory() as session:
            event = await session.scalar(
                select(OutboxEvent).where(
                    OutboxEvent.id == event_id,
                    OutboxEvent.workspace_id == workspace_id,
                )
            )
            if event is None:
                raise ValueError("The queued work item no longer exists")
            defer_until = await _handle_event(
                session,
                event,
                client=client,
                runtime_settings=runtime_settings,
                session_factory=factory,
            )
            await session.commit()
    except asyncio.CancelledError as error:
        cancelled = True
        failure = safe_delivery_failure(error, phase="handle")
    except Exception as error:
        failure = safe_delivery_failure(error, phase="handle")
    finally:
        stopped.set()
        if heartbeat is not None:
            await heartbeat

    await _finish_delivery(
        factory,
        event_id=event_id,
        attempt_id=attempt_id,
        failure=failure,
        defer_until=defer_until,
    )
    if cancelled:
        raise asyncio.CancelledError()
    if failure is not None:
        raise OutboxDeliveryError(failure.code) from None


@broker.task(task_name="pandary.process_outbox_event")
async def process_outbox_event(event_id: str, attempt_id: str | None = None) -> None:
    engine = create_engine(settings)
    factory = create_session_factory(engine)
    try:
        async with (
            outgoing_async_client(
                follow_redirects=False,
                headers={"Accept": "application/json", "User-Agent": "Pandary/worker"},
            ) as client,
        ):
            await execute_outbox_delivery(
                factory,
                event_id=uuid.UUID(event_id),
                attempt_id=uuid.UUID(attempt_id) if attempt_id is not None else None,
                client=client,
                runtime_settings=settings,
            )
    finally:
        await engine.dispose()
