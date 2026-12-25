import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path

from redis.asyncio import Redis
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncSession, create_async_engine

from pandary import __version__
from pandary.config import get_settings
from pandary.media.sweep import plan_media_sweep


async def pending_erasure_report(connection: AsyncConnection) -> dict[str, int]:
    """Pending erasures, including those old enough to mean a lost delivery.

    A pending erasure's database deletion is already committed, so a row older
    than a day means its file cleanup has not completed and its ledger line may
    be missing.  Doctor reports it instead of staying silent.
    """

    row = (
        await connection.execute(
            text(
                "SELECT "
                "COUNT(*) FILTER (WHERE state = 'pending') AS pending, "
                "COUNT(*) FILTER ( "
                "WHERE state = 'pending' AND created_at < now() - interval '1 day' "
                ") AS pending_older_than_a_day "
                "FROM erasures"
            )
        )
    ).one()
    return {
        "pending": int(row.pending),
        "pending_older_than_a_day": int(row.pending_older_than_a_day),
    }


async def run() -> dict[str, str | int]:
    settings = get_settings()
    results: dict[str, str | int] = {
        "service": "pandary-api",
        "version": __version__,
        "python": "3.14",
    }

    engine = create_async_engine(settings.database_url.get_secret_value())
    try:
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
            queue_row = (
                await connection.execute(
                    text(
                        "SELECT "
                        "COUNT(*) FILTER (WHERE state IN "
                        "('pending', 'publishing', 'published', 'retry_wait')) AS unfinished, "
                        "COUNT(*) FILTER (WHERE state = 'dead_letter') AS dead_letters "
                        "FROM outbox_events"
                    )
                )
            ).one()
            erasure_report = await pending_erasure_report(connection)
        results["postgres"] = "ok"
        results["outbox_unfinished"] = int(queue_row.unfinished)
        results["outbox_dead_letters"] = int(queue_row.dead_letters)
        results["erasure_pending"] = erasure_report["pending"]
        results["erasure_pending_older_than_a_day"] = erasure_report["pending_older_than_a_day"]
        # Files without a row that the daily sweep refuses to remove, because
        # there are too many of them for this database to be the right one.
        async with AsyncSession(engine) as session:
            sweep = await plan_media_sweep(
                session, media_root=Path(settings.media_root), now=datetime.now(UTC)
            )
        held_back = sum(unowned for unowned, _ in sweep.held_back.values())
    finally:
        await engine.dispose()

    redis = Redis.from_url(settings.broker_url.get_secret_value())
    try:
        if not await redis.ping():
            raise RuntimeError("Valkey ping returned false.")
        results["valkey"] = "ok"
        stream_length = await redis.xlen("pandary")
        groups = await redis.xinfo_groups("pandary")
        worker_group = next(
            (
                group
                for group in groups
                if group.get("name") in {b"pandary-workers", "pandary-workers"}
            ),
            None,
        )
        if worker_group is None:
            raise RuntimeError("Pandary worker queue consumer group is unavailable.")
        pending = worker_group.get("pending")
        lag = worker_group.get("lag")
        consumers = worker_group.get("consumers")
        if not isinstance(pending, int) or not isinstance(consumers, int):
            raise RuntimeError("Pandary worker queue metrics are malformed.")
        results["queue_stream_length"] = int(stream_length)
        results["queue_pending"] = pending
        results["queue_lag"] = int(lag) if isinstance(lag, int) else -1
        results["queue_consumers"] = consumers
    finally:
        await redis.aclose()

    media_root = Path(settings.media_root)
    if not await asyncio.to_thread(_media_root_is_accessible, media_root):
        raise RuntimeError(f"Media root is not readable and writable: {media_root}")
    results["media"] = "ok"
    results["media_files_held_back"] = held_back
    return results


def _media_root_is_accessible(media_root: Path) -> bool:
    return media_root.is_dir() and os.access(media_root, os.R_OK | os.W_OK)


def main() -> None:
    print(json.dumps(asyncio.run(run()), sort_keys=True))


if __name__ == "__main__":
    main()
