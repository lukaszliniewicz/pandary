"""Durable execution ownership, cancellation, concurrency, and retry controls."""

from __future__ import annotations

import asyncio
import logging
import random
import re
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from email.utils import parsedate_to_datetime

import httpx
from sqlalchemy import delete, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from pandary.ai.budgets import ProviderRateLimitExceeded
from pandary.ai.invoke import ModelOutputError, UnsupportedMediaError
from pandary.db.locks import advisory_slot
from pandary.db.models import ProcessingRunCommand, ProcessingRunLease
from pandary.net.guarded import BlockedOutgoingAddress

logger = logging.getLogger(__name__)

LEASE_SECONDS = 90
HEARTBEAT_SECONDS = 20
CANCELLATION_POLL_SECONDS = 0.5
MAX_RETRY_DELAY_SECONDS = 300.0
RETRYABLE_HTTP_STATUSES = frozenset({408, 429, 500, 502, 503, 504})
MAX_PROVIDER_ERROR_BYTES = 64 * 1024
PROTOBUF_DURATION_PATTERN = re.compile(r"^(?P<seconds>\d+)(?:\.(?P<fraction>\d{1,9}))?s$")


class ProcessingCancelled(Exception):
    pass


class ProcessingRunBusy(Exception):
    pass


class ProcessingLeaseLost(Exception):
    pass


@dataclass(frozen=True, slots=True)
class RetryDecision:
    retryable: bool
    delay_seconds: float
    failure_code: str
    detail: str


@dataclass(slots=True)
class LeaseGuard:
    workspace_id: uuid.UUID
    run_id: uuid.UUID
    owner_id: uuid.UUID
    lost: asyncio.Event
    stop: asyncio.Event


async def cancellation_requested(
    factory: async_sessionmaker[AsyncSession],
    *,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
) -> bool:
    async with factory() as session:
        command_id = await session.scalar(
            select(ProcessingRunCommand.id).where(
                ProcessingRunCommand.workspace_id == workspace_id,
                ProcessingRunCommand.processing_run_id == run_id,
                ProcessingRunCommand.command_type == "cancel",
            )
        )
        return command_id is not None


async def _acquire_run_lease(
    factory: async_sessionmaker[AsyncSession],
    *,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    owner_id: uuid.UUID,
) -> bool:
    now = datetime.now(UTC)
    statement = (
        pg_insert(ProcessingRunLease)
        .values(
            processing_run_id=run_id,
            workspace_id=workspace_id,
            owner_id=owner_id,
            acquired_at=now,
            heartbeat_at=now,
            lease_until=now + timedelta(seconds=LEASE_SECONDS),
        )
        .on_conflict_do_update(
            index_elements=[ProcessingRunLease.processing_run_id],
            set_={
                "workspace_id": workspace_id,
                "owner_id": owner_id,
                "acquired_at": now,
                "heartbeat_at": now,
                "lease_until": now + timedelta(seconds=LEASE_SECONDS),
            },
            where=(ProcessingRunLease.lease_until <= now),
        )
        .returning(ProcessingRunLease.owner_id)
    )
    async with factory() as session:
        acquired_owner = await session.scalar(statement)
        await session.commit()
    return acquired_owner == owner_id


async def _heartbeat_loop(
    factory: async_sessionmaker[AsyncSession],
    guard: LeaseGuard,
) -> None:
    while not guard.stop.is_set():
        try:
            await asyncio.wait_for(guard.stop.wait(), timeout=HEARTBEAT_SECONDS)
            return
        except TimeoutError:
            pass
        now = datetime.now(UTC)
        try:
            async with factory() as session:
                refreshed_owner = await session.scalar(
                    update(ProcessingRunLease)
                    .where(
                        ProcessingRunLease.processing_run_id == guard.run_id,
                        ProcessingRunLease.workspace_id == guard.workspace_id,
                        ProcessingRunLease.owner_id == guard.owner_id,
                    )
                    .values(
                        heartbeat_at=now,
                        lease_until=now + timedelta(seconds=LEASE_SECONDS),
                    )
                    .returning(ProcessingRunLease.owner_id)
                )
                await session.commit()
            if refreshed_owner != guard.owner_id:
                guard.lost.set()
                return
        except Exception:
            logger.exception(
                "Processing lease heartbeat failed", extra={"run_id": str(guard.run_id)}
            )
            guard.lost.set()
            return


async def _release_run_lease(factory: async_sessionmaker[AsyncSession], guard: LeaseGuard) -> None:
    async with factory() as session:
        await session.execute(
            delete(ProcessingRunLease).where(
                ProcessingRunLease.processing_run_id == guard.run_id,
                ProcessingRunLease.workspace_id == guard.workspace_id,
                ProcessingRunLease.owner_id == guard.owner_id,
            )
        )
        await session.commit()


@asynccontextmanager
async def processing_run_lease(
    factory: async_sessionmaker[AsyncSession],
    *,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
) -> AsyncIterator[LeaseGuard]:
    owner_id = uuid.uuid7()
    if not await _acquire_run_lease(
        factory,
        workspace_id=workspace_id,
        run_id=run_id,
        owner_id=owner_id,
    ):
        raise ProcessingRunBusy("Another worker holds the processing run lease")
    guard = LeaseGuard(workspace_id, run_id, owner_id, asyncio.Event(), asyncio.Event())
    heartbeat = asyncio.create_task(_heartbeat_loop(factory, guard))
    try:
        yield guard
    finally:
        guard.stop.set()
        with suppress(asyncio.CancelledError):
            await heartbeat
        try:
            await _release_run_lease(factory, guard)
        except Exception:
            # A lease is deliberately self-expiring. A transient database outage while
            # releasing it must not hide the processing result or the original failure.
            logger.exception(
                "Processing lease release failed; the lease will expire",
                extra={"run_id": str(guard.run_id)},
            )


async def raise_if_stopped(factory: async_sessionmaker[AsyncSession], guard: LeaseGuard) -> None:
    if guard.lost.is_set():
        raise ProcessingLeaseLost("The processing execution lease was lost")
    if await cancellation_requested(
        factory,
        workspace_id=guard.workspace_id,
        run_id=guard.run_id,
    ):
        raise ProcessingCancelled("Cancellation was requested")


async def wait_with_controls(
    delay_seconds: float,
    *,
    factory: async_sessionmaker[AsyncSession],
    guard: LeaseGuard,
) -> None:
    deadline = asyncio.get_running_loop().time() + max(delay_seconds, 0)
    while True:
        await raise_if_stopped(factory, guard)
        remaining = deadline - asyncio.get_running_loop().time()
        if remaining <= 0:
            return
        await asyncio.sleep(min(CANCELLATION_POLL_SECONDS, remaining))


async def await_with_controls[ResultT](
    awaitable: Awaitable[ResultT],
    *,
    factory: async_sessionmaker[AsyncSession],
    guard: LeaseGuard,
) -> ResultT:
    task = asyncio.ensure_future(awaitable)
    try:
        while True:
            done, _ = await asyncio.wait({task}, timeout=CANCELLATION_POLL_SECONDS)
            if task in done:
                return await task
            await raise_if_stopped(factory, guard)
    except BaseException:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await task
        raise


@asynccontextmanager
async def provider_execution_slot(
    engine: AsyncEngine,
    factory: async_sessionmaker[AsyncSession],
    guard: LeaseGuard,
    *,
    provider_id: uuid.UUID,
    concurrency_limit: int,
) -> AsyncIterator[int]:
    if concurrency_limit < 1:
        raise ValueError("Provider concurrency limit must be positive")

    async def wait() -> None:
        await wait_with_controls(CANCELLATION_POLL_SECONDS, factory=factory, guard=guard)

    async def check() -> None:
        await raise_if_stopped(factory, guard)

    # A worker that has used up its own lock pool waits for a running call to finish,
    # as it waits for a busy provider; cancellation and lease loss still end the wait.
    async with advisory_slot(
        engine,
        key_prefix=f"pandary-provider:{guard.workspace_id}:{provider_id}",
        slots=concurrency_limit,
        busy=lambda: ProviderRateLimitExceeded(
            "provider_concurrency_full",
            "The provider is currently at its configured concurrency limit.",
        ),
        poll=wait,
        before_attempt=check,
        wait_for_pool=True,
    ) as slot:
        yield slot


def _retry_after_seconds(response: httpx.Response, now: datetime | None = None) -> float | None:
    value = response.headers.get("Retry-After")
    if value is None:
        return None
    try:
        seconds = float(value)
    except ValueError:
        try:
            target = parsedate_to_datetime(value)
        except TypeError, ValueError, OverflowError:
            return None
        if target.tzinfo is None:
            target = target.replace(tzinfo=UTC)
        seconds = (target - (now or datetime.now(UTC))).total_seconds()
    return min(max(seconds, 0.0), MAX_RETRY_DELAY_SECONDS)


def _protobuf_duration_seconds(value: object) -> float | None:
    if not isinstance(value, str):
        return None
    match = PROTOBUF_DURATION_PATTERN.fullmatch(value)
    if match is None:
        return None
    seconds = float(match.group("seconds"))
    fraction = match.group("fraction")
    if fraction is not None:
        seconds += int(fraction) / (10 ** len(fraction))
    return min(max(seconds, 0.0), MAX_RETRY_DELAY_SECONDS)


def _typed_retry_after_seconds(response: httpx.Response) -> float | None:
    if len(response.content) > MAX_PROVIDER_ERROR_BYTES:
        return None
    try:
        payload = response.json()
    except ValueError:
        return None
    if not isinstance(payload, dict):
        return None
    error = payload.get("error")
    if not isinstance(error, dict):
        return None
    details = error.get("details")
    if not isinstance(details, list):
        return None
    for detail in details:
        if not isinstance(detail, dict):
            continue
        type_name = detail.get("@type")
        if type_name != "type.googleapis.com/google.rpc.RetryInfo":
            continue
        if (delay := _protobuf_duration_seconds(detail.get("retryDelay"))) is not None:
            return delay
    return None


def _jittered_exponential_delay(
    attempt_offset: int,
    jitter: Callable[[float, float], float] | None,
) -> float:
    base = min(MAX_RETRY_DELAY_SECONDS, float(2 ** min(attempt_offset, 8)))
    lower = base * 0.75
    upper = min(MAX_RETRY_DELAY_SECONDS, base * 1.25)
    selected = (jitter or random.uniform)(lower, upper)
    return min(max(float(selected), lower), upper)


def retry_decision(
    error: BaseException,
    *,
    attempt_offset: int,
    jitter: Callable[[float, float], float] | None = None,
) -> RetryDecision:
    exponential = _jittered_exponential_delay(attempt_offset, jitter)
    if isinstance(error, httpx.HTTPStatusError):
        status_code = error.response.status_code
        retryable = status_code in RETRYABLE_HTTP_STATUSES
        retry_after = _retry_after_seconds(error.response) if retryable else None
        if retryable and retry_after is None:
            retry_after = _typed_retry_after_seconds(error.response)
        return RetryDecision(
            retryable=retryable,
            delay_seconds=retry_after if retry_after is not None else exponential,
            failure_code=f"provider_http_{status_code}",
            detail=f"The provider returned HTTP {status_code}.",
        )
    if isinstance(error, BlockedOutgoingAddress):
        return RetryDecision(False, 0, error.code, error.detail)
    if isinstance(error, (httpx.TransportError, TimeoutError)):
        return RetryDecision(True, exponential, type(error).__name__, "Provider transport failed.")
    if isinstance(error, UnsupportedMediaError):
        return RetryDecision(False, 0, error.code, str(error)[:500])
    if isinstance(error, ModelOutputError):
        return RetryDecision(True, exponential, type(error).__name__, str(error)[:500])
    if isinstance(error, ValueError):
        return RetryDecision(False, 0, type(error).__name__, str(error)[:500])
    return RetryDecision(
        False,
        0,
        type(error).__name__,
        "The processing stage failed unexpectedly.",
    )
