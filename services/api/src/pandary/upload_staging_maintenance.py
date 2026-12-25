"""Run bounded, periodic cleanup of expired upload staging files.

This is a deliberately small maintenance process rather than a Taskiq task.  It
has access only to PostgreSQL and the media root, so it can keep abandoned
upload staging files in check even when the broker is unavailable.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import signal
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, date, datetime
from pathlib import Path

from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pandary.config import Settings, get_settings
from pandary.db.session import create_engine, create_session_factory
from pandary.domain.erasure_jobs import recover_stuck_erasure_jobs
from pandary.media.erasure import finish_stale_erasures
from pandary.media.sweep import (
    SweepResult,
    queue_automatic_erasures,
    release_deferred_media,
    sweep_orphaned_media,
)
from pandary.upload_staging_retention import UploadStagingRetentionResult, expire_upload_staging

DEFAULT_INTERVAL_SECONDS = 60 * 60
DEFAULT_LIMIT = 100
MAX_INTERVAL_SECONDS = 24 * 60 * 60
MAX_LIMIT = 1_000

logger = logging.getLogger(__name__)

# The sweep is bounded and idempotent, but a once-a-day cadence keeps a long
# maintenance process from re-walking media on every hourly pass.
_last_sweep_date: date | None = None

CleanupPass = Callable[
    [async_sessionmaker[AsyncSession], Path, int], Awaitable[UploadStagingRetentionResult]
]


@dataclass(frozen=True, slots=True)
class MaintenanceConfiguration:
    """Validated process-local controls; no persistent scheduler state is needed."""

    interval_seconds: int = DEFAULT_INTERVAL_SECONDS
    limit: int = DEFAULT_LIMIT

    def __post_init__(self) -> None:
        if not 1 <= self.interval_seconds <= MAX_INTERVAL_SECONDS:
            raise ValueError(
                f"interval_seconds must be between 1 and {MAX_INTERVAL_SECONDS} seconds"
            )
        if not 1 <= self.limit <= MAX_LIMIT:
            raise ValueError(f"limit must be between 1 and {MAX_LIMIT}")


def _sweep_is_due(now: datetime) -> bool:
    global _last_sweep_date
    today = now.date()
    if _last_sweep_date == today:
        return False
    _last_sweep_date = today
    return True


def _log_sweep(result: SweepResult) -> None:
    logger.info(
        "%s",
        json.dumps(
            {"event": "media_sweep", "outcome": "completed", **result.as_dict()},
            sort_keys=True,
            separators=(",", ":"),
        ),
    )
    if result.stopped_on_empty_database:
        logger.error(
            "%s",
            json.dumps(
                {
                    "event": "media_sweep",
                    "outcome": "stopped",
                    "reason": "database has no media rows while files exist",
                },
                sort_keys=True,
                separators=(",", ":"),
            ),
        )


async def cleanup_once(
    factory: async_sessionmaker[AsyncSession],
    media_root: Path,
    limit: int,
) -> UploadStagingRetentionResult:
    """Run one committed, bounded janitor transaction."""

    now = datetime.now(UTC)
    async with factory.begin() as session:
        result = await expire_upload_staging(session, media_root=media_root, limit=limit)
        queued = await queue_automatic_erasures(session, now=now)
        recovered = await recover_stuck_erasure_jobs(session, now=now)
    if recovered:
        logger.info(
            "%s",
            json.dumps(
                {"event": "erasure_jobs_recovered", "jobs": len(recovered)},
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    if queued:
        logger.info(
            "%s",
            json.dumps(
                {"event": "trash_auto_empty", "queued_jobs": len(queued)},
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    # The sweep owns its own short transactions so it holds a handful of
    # advisory locks at a time and never blocks uploads for a whole pass.
    if _sweep_is_due(now):
        sweep = await sweep_orphaned_media(factory, media_root=media_root, now=now)
        _log_sweep(sweep)
    released = await release_deferred_media(factory, media_root=media_root, now=now)
    if released:
        logger.info(
            "%s",
            json.dumps(
                {"event": "deferred_media_released", "files": released},
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    finished = await finish_stale_erasures(factory, media_root=media_root, now=now)
    if finished:
        logger.info(
            "%s",
            json.dumps(
                {"event": "erasure_maintenance", "finished": finished},
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    return result


def _log_pass_result(result: UploadStagingRetentionResult) -> None:
    """Emit only aggregate counters, never a key, path, or caught exception."""

    logger.info(
        "%s",
        json.dumps(
            {
                "event": "upload_staging_maintenance_pass",
                "outcome": "completed",
                **result.as_dict(),
            },
            sort_keys=True,
            separators=(",", ":"),
        ),
    )


def _log_transient_pass_failure(category: str) -> None:
    """Log a non-secret failure class and let the next scheduled pass retry."""

    logger.warning(
        "%s",
        json.dumps(
            {
                "event": "upload_staging_maintenance_pass",
                "outcome": "failed",
                "category": category,
            },
            sort_keys=True,
            separators=(",", ":"),
        ),
    )


async def _run_logged_pass(
    factory: async_sessionmaker[AsyncSession],
    media_root: Path,
    limit: int,
    *,
    cleanup_pass: CleanupPass,
) -> None:
    try:
        result = await cleanup_pass(factory, media_root, limit)
    except SQLAlchemyError:
        _log_transient_pass_failure("database")
    except OSError:
        _log_transient_pass_failure("filesystem")
    else:
        _log_pass_result(result)


async def run_forever(
    *,
    settings: Settings | None = None,
    interval_seconds: int = DEFAULT_INTERVAL_SECONDS,
    limit: int = DEFAULT_LIMIT,
    stop_requested: asyncio.Event | None = None,
    cleanup_pass: CleanupPass = cleanup_once,
) -> None:
    """Clean immediately, then wait interruptibly between bounded passes.

    A signal only wakes the interval wait.  If it arrives during a pass, that
    transaction is allowed to finish, then no further pass is started.
    """

    configuration = MaintenanceConfiguration(
        interval_seconds=interval_seconds,
        limit=limit,
    )
    runtime_settings = settings or get_settings()
    engine = create_engine(runtime_settings)
    factory = create_session_factory(engine)
    loop = asyncio.get_running_loop()
    installed_handlers: list[signal.Signals] = []
    if stop_requested is None:
        stop_requested = asyncio.Event()
        for shutdown_signal in (signal.SIGTERM, signal.SIGINT):
            try:
                loop.add_signal_handler(shutdown_signal, stop_requested.set)
            except NotImplementedError, RuntimeError:
                # Windows test/development loops may not support POSIX handlers.
                continue
            installed_handlers.append(shutdown_signal)

    try:
        while True:
            await _run_logged_pass(
                factory,
                runtime_settings.media_root,
                configuration.limit,
                cleanup_pass=cleanup_pass,
            )
            if stop_requested.is_set():
                return
            try:
                await asyncio.wait_for(
                    stop_requested.wait(),
                    timeout=configuration.interval_seconds,
                )
            except TimeoutError:
                continue
    finally:
        for shutdown_signal in installed_handlers:
            loop.remove_signal_handler(shutdown_signal)
        await engine.dispose()


def _positive_bounded_argument(*, name: str, maximum: int) -> Callable[[str], int]:
    def parse(value: str) -> int:
        try:
            parsed = int(value)
        except ValueError as error:
            raise argparse.ArgumentTypeError(f"{name} must be an integer") from error
        if not 1 <= parsed <= maximum:
            raise argparse.ArgumentTypeError(f"{name} must be between 1 and {maximum}")
        return parsed

    return parse


def argument_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Periodically clean expired, uncommitted upload staging files."
    )
    parser.add_argument(
        "--interval-seconds",
        default=DEFAULT_INTERVAL_SECONDS,
        type=_positive_bounded_argument(name="interval seconds", maximum=MAX_INTERVAL_SECONDS),
        help=f"Seconds between cleanup passes (default: {DEFAULT_INTERVAL_SECONDS}).",
    )
    parser.add_argument(
        "--limit",
        default=DEFAULT_LIMIT,
        type=_positive_bounded_argument(name="limit", maximum=MAX_LIMIT),
        help=f"Maximum upload sessions per pass (default: {DEFAULT_LIMIT}).",
    )
    return parser


def main(arguments: Sequence[str] | None = None) -> None:
    parsed = argument_parser().parse_args(arguments)
    settings = Settings()
    logging.basicConfig(
        level=getattr(logging, settings.log_level.upper(), logging.INFO),
        format="%(message)s",
    )
    try:
        asyncio.run(
            run_forever(
                settings=settings,
                interval_seconds=parsed.interval_seconds,
                limit=parsed.limit,
            )
        )
    except KeyboardInterrupt:
        # POSIX signal handlers normally cover this. Keep local CLI use quiet too.
        return


if __name__ == "__main__":
    main()
