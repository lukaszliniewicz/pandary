"""Long-held session advisory locks on a small, dedicated connection pool.

Provider concurrency slots, the tool-gateway cache slot and the per-upload lock
last as long as a model call, a tool call or a request body stream. Holding one
on a connection from the main pool starves ordinary requests, so these locks live
on a separate *lock engine* with its own small pool, and the code that takes them
never holds a main-pool connection or a transaction while it waits.

Lock connections run in AUTOCOMMIT: a session lock outlives transactions, and a
connection that sits ``idle in transaction`` for minutes is both noise and a target
for ``idle_in_transaction_session_timeout``. When the lock pool is empty a checkout
fails after ``database_lock_pool_timeout_seconds`` and the caller's own busy error is
raised, instead of waiting for the main pool's 30 s.

The lock engine is derived from the main engine, not passed around. ``lock_engine_for``
keeps one lock engine per main engine, builds it on first use from the main engine's
URL and the pool settings recorded by ``configure_lock_engine`` (``create_engine`` calls
it), and disposes it when the main engine is disposed. Every process that creates and
disposes a main engine therefore creates and disposes its lock engine alongside it
without further wiring, and a bare engine built in a test still works. Callers pass
the main engine, which is what they already hold.
"""

from __future__ import annotations

import logging
import time
import uuid
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass
from weakref import WeakKeyDictionary

from sqlalchemy import event, text
from sqlalchemy.engine import Engine
from sqlalchemy.exc import DBAPIError
from sqlalchemy.exc import TimeoutError as PoolTimeoutError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from pandary.config import Settings, get_settings
from pandary.texts import phrase

logger = logging.getLogger(__name__)


@dataclass(frozen=True, slots=True)
class _LockPoolConfig:
    size: int
    timeout_seconds: float


_configs: WeakKeyDictionary[Engine, _LockPoolConfig] = WeakKeyDictionary()
_lock_engines: WeakKeyDictionary[Engine, AsyncEngine] = WeakKeyDictionary()
_watched: WeakKeyDictionary[Engine, bool] = WeakKeyDictionary()


def configure_lock_engine(main: AsyncEngine, settings: Settings) -> None:
    """Record the lock pool size and checkout timeout for ``main``."""
    _configs[main.sync_engine] = _LockPoolConfig(
        size=settings.database_lock_pool_size,
        timeout_seconds=settings.database_lock_pool_timeout_seconds,
    )
    _watch_disposal(main.sync_engine)


def _watch_disposal(main: Engine) -> None:
    if main in _watched:
        return
    _watched[main] = True

    @event.listens_for(main, "engine_disposed")
    def _dispose_lock_engine(_engine: Engine) -> None:
        # Runs inside the greenlet that AsyncEngine.dispose started, so the pool's
        # asynchronous connection closes can be driven from here.
        lock_engine = _lock_engines.pop(main, None)
        if lock_engine is not None:
            lock_engine.sync_engine.dispose()


def lock_engine_for(main: AsyncEngine) -> AsyncEngine:
    """The lock engine that belongs to ``main``, created on first use."""
    sync_main = main.sync_engine
    existing = _lock_engines.get(sync_main)
    if existing is not None:
        return existing
    config = _configs.get(sync_main)
    if config is None:
        resolved = get_settings()
        config = _LockPoolConfig(
            size=resolved.database_lock_pool_size,
            timeout_seconds=resolved.database_lock_pool_timeout_seconds,
        )
    lock_engine = create_async_engine(
        main.url,
        pool_size=config.size,
        max_overflow=0,
        pool_timeout=config.timeout_seconds,
        pool_pre_ping=True,
        isolation_level="AUTOCOMMIT",
    )
    _lock_engines[sync_main] = lock_engine
    _watch_disposal(sync_main)
    return lock_engine


def upload_lock_prefix(workspace_id: uuid.UUID, upload_id: uuid.UUID) -> str:
    """The one-slot key prefix that serialises every request and sweep for one upload."""
    return f"pandary-upload:{workspace_id}:{upload_id}"


def upload_lock_key(workspace_id: uuid.UUID, upload_id: uuid.UUID) -> str:
    """The advisory key itself: slot 0 of ``upload_lock_prefix``."""
    return f"{upload_lock_prefix(workspace_id, upload_id)}:0"


class LockCapacityExhausted(Exception):
    """Every lock-pool connection is in use; callers turn this into a retryable answer."""

    code = "lock_capacity_exhausted"
    message = phrase(
        "The server is holding as many long-running calls as it can. Try again shortly."
    )


class LockLost(Exception):
    """The session advisory lock a request relied on is no longer held."""


_HELD = text(
    "SELECT EXISTS (SELECT 1 FROM pg_locks WHERE locktype = 'advisory' AND granted "
    "AND pid = pg_backend_pid() "
    "AND ((classid::bigint << 32) | objid::bigint) = hashtextextended(:key, 0))"
)
_UNLOCK = text("SELECT pg_advisory_unlock(hashtextextended(:key, 0))")
_TRY_LOCK = text("SELECT pg_try_advisory_lock(hashtextextended(:key, 0))")


class LockConnection:
    """One lock-pool connection and the session advisory locks taken on it."""

    def __init__(self, connection: AsyncConnection) -> None:
        self._connection = connection
        self._held: list[str] = []

    async def try_lock(self, key: str) -> bool:
        acquired = await self._connection.scalar(_TRY_LOCK, {"key": key})
        if acquired is True:
            self._held.append(key)
            return True
        return False

    async def ensure_held(self, key: str) -> None:
        """Raise ``LockLost`` unless this session still holds the lock on ``key``."""
        try:
            held = await self._connection.scalar(_HELD, {"key": key})
        except DBAPIError as error:
            raise LockLost(key) from error
        if held is not True:
            raise LockLost(key)

    async def try_slots(self, key_prefix: str, slots: int) -> int | None:
        """Take the first free of ``slots`` slots, or return ``None`` if all are held."""
        for slot in range(slots):
            if await self.try_lock(f"{key_prefix}:{slot}"):
                return slot
        return None

    async def acquire_slot(
        self,
        key_prefix: str,
        slots: int,
        *,
        busy: Callable[[], BaseException],
        deadline: float | None = None,
        poll: Callable[[], Awaitable[None]] | None = None,
        before_attempt: Callable[[], Awaitable[None]] | None = None,
    ) -> int:
        """Take one of ``slots`` slots on this connection, polling while none is free.

        Without ``poll`` the slots are tried once and ``busy()`` is raised if all are
        held. With it, ``poll`` is awaited between rounds until a slot is free or the
        monotonic ``deadline`` has passed.
        """
        while True:
            if before_attempt is not None:
                await before_attempt()
            slot = await self.try_slots(key_prefix, slots)
            if slot is not None:
                return slot
            if poll is None or (deadline is not None and time.monotonic() >= deadline):
                raise busy()
            await poll()

    async def unlock_slot(self, key_prefix: str, slot: int) -> None:
        """Release one slot early while keeping the connection and its other locks."""
        key = f"{key_prefix}:{slot}"
        try:
            await self._connection.scalar(_UNLOCK, {"key": key})
        except Exception:
            # As in ``release``: a dead connection has dropped its locks, and the work
            # the lock guarded must not fail because the unlock could not be sent.
            logger.warning("Advisory unlock failed; discarding the lock connection", exc_info=True)
            self._held.clear()
            with suppress(Exception):
                await self._connection.invalidate()
            return
        self._held.remove(key)

    async def release(self) -> None:
        """Unlock everything taken here and return the connection to the pool.

        If an unlock fails the connection is invalidated, so a connection that may
        still hold a lock never goes back into the pool. Closing the session frees its
        locks, so the failure is logged and not raised: the outcome of the work the
        lock guarded must stand.
        """
        try:
            while self._held:
                await self._connection.scalar(_UNLOCK, {"key": self._held[-1]})
                self._held.pop()
        except Exception:
            logger.warning("Advisory unlock failed; discarding the lock connection", exc_info=True)
            with suppress(Exception):
                await self._connection.invalidate()
        finally:
            with suppress(Exception):
                await self._connection.close()


async def _checkout(main: AsyncEngine) -> LockConnection:
    try:
        return LockConnection(await lock_engine_for(main).connect())
    except PoolTimeoutError:
        raise LockCapacityExhausted from None


@asynccontextmanager
async def lock_connection(
    main: AsyncEngine,
) -> AsyncIterator[LockConnection]:
    """Check out a lock connection and release its locks on exit.

    ``LockCapacityExhausted`` is raised when the lock pool is exhausted.
    """
    locks = await _checkout(main)
    try:
        yield locks
    finally:
        await locks.release()


@dataclass(frozen=True, slots=True)
class HeldSlot:
    slot: int
    locks: LockConnection


@asynccontextmanager
async def hold_slot(
    main: AsyncEngine,
    *,
    key_prefix: str,
    slots: int,
    busy: Callable[[], BaseException],
    deadline: float | None = None,
    poll: Callable[[], Awaitable[None]] | None = None,
    before_attempt: Callable[[], Awaitable[None]] | None = None,
    wait_for_pool: bool = False,
) -> AsyncIterator[HeldSlot]:
    """Hold one of ``slots`` session advisory locks for the body of the ``with``.

    Keys are ``{key_prefix}:{slot}``. Without ``poll`` the slots are tried once and
    ``busy()`` is raised if all are held. With ``poll``, rounds repeat until a slot is
    free or the monotonic ``deadline`` passes; the connection is released between rounds
    so a waiter holds none. An exhausted lock pool raises ``LockCapacityExhausted`` at once, unless
    ``wait_for_pool`` makes it count as one more round without a free slot.
    """
    if slots < 1:
        raise ValueError("At least one slot is required")
    while True:
        if before_attempt is not None:
            await before_attempt()
        locks: LockConnection | None = None
        try:
            locks = LockConnection(await lock_engine_for(main).connect())
        except PoolTimeoutError:
            if not wait_for_pool:
                raise LockCapacityExhausted from None
        if locks is not None:
            try:
                slot = await locks.try_slots(key_prefix, slots)
            except BaseException:
                await locks.release()
                raise
            if slot is not None:
                break
            await locks.release()
        if poll is None or (deadline is not None and time.monotonic() >= deadline):
            raise busy()
        await poll()
    try:
        yield HeldSlot(slot, locks)
    finally:
        await locks.release()


@asynccontextmanager
async def advisory_slot(
    main: AsyncEngine,
    *,
    key_prefix: str,
    slots: int,
    busy: Callable[[], BaseException],
    deadline: float | None = None,
    poll: Callable[[], Awaitable[None]] | None = None,
    before_attempt: Callable[[], Awaitable[None]] | None = None,
    wait_for_pool: bool = False,
) -> AsyncIterator[int]:
    """``hold_slot`` for callers that only need the slot number."""
    async with hold_slot(
        main,
        key_prefix=key_prefix,
        slots=slots,
        busy=busy,
        deadline=deadline,
        poll=poll,
        before_attempt=before_attempt,
        wait_for_pool=wait_for_pool,
    ) as held:
        yield held.slot
