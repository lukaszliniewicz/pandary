"""Bounded retention work for media files and automatic Trash emptying.

The sweep only removes files inside ``workspaces/*/originals|derivatives`` that
no row names, that are older than a week, and only after taking the same
advisory locks an upload or derivative takes before publishing bytes.  Keys that
a row already names are skipped without any lock, and locks are held only for
one small batch at a time, so a large media tree neither exhausts the lock table
nor blocks uploads for the length of a whole sweep.  It never follows a link and
never leaves the media root.  A database that claims there is no media while
files exist is treated as broken, not as permission to empty the disk.
"""

from __future__ import annotations

import json
import logging
import os
import stat
import uuid
from collections import Counter
from collections.abc import Iterator
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pandary.db.models import (
    CatalogueDocument,
    Embedding,
    Erasure,
    ErasureJob,
    MediaAsset,
    Node,
    ObservationMedia,
    TranscriptionJob,
    UploadSession,
    Workspace,
)
from pandary.domain.erasure import delete_media_rows
from pandary.domain.erasure_ids import any_id
from pandary.domain.erasure_jobs import create_erasure_job, queue_job_run
from pandary.domain.erasure_plan import expand_derivatives, trash_selection
from pandary.media.erasure import lock_media_writers, remove_unreferenced_media

logger = logging.getLogger(__name__)

SWEEP_MAX_AGE = timedelta(days=7)
SWEEP_LIMIT = 1_000
#: Advisory locks held at once stay far below PostgreSQL's lock table.
SWEEP_BATCH = 25
#: A few files without a row are what a crash leaves behind.  More than that,
#: and more than a tenth of a workspace, looks like a database that does not
#: belong to these files.
SWEEP_ALWAYS_REMOVED = 5
NAMESPACES = ("originals", "derivatives")


@dataclass(frozen=True, slots=True)
class SweepResult:
    scanned: int = 0
    removed: int = 0
    referenced: int = 0
    too_recent: int = 0
    skipped_keys: int = 0
    unlink_failed: int = 0
    held_back: int = 0
    stopped_on_empty_database: bool = False

    def as_dict(self) -> dict[str, int | bool]:
        return {
            "scanned": self.scanned,
            "removed": self.removed,
            "referenced": self.referenced,
            "too_recent": self.too_recent,
            "skipped_keys": self.skipped_keys,
            "unlink_failed": self.unlink_failed,
            "held_back": self.held_back,
            "stopped_on_empty_database": self.stopped_on_empty_database,
        }


def _walk(directory: Path, root: Path) -> Iterator[tuple[str, Path, os.stat_result]]:
    try:
        entries = os.scandir(directory)
    except FileNotFoundError:
        return
    with entries:
        for entry in entries:
            # is_symlink first: a link must never be followed or treated as media.
            if entry.is_symlink():
                continue
            path = Path(entry.path)
            if entry.is_dir(follow_symlinks=False):
                yield from _walk(path, root)
            elif entry.is_file(follow_symlinks=False):
                yield path.relative_to(root).as_posix(), path, entry.stat(follow_symlinks=False)


def candidate_files(media_root: Path) -> Iterator[tuple[str, Path, os.stat_result]]:
    """Every regular file under the two content namespaces, links skipped."""

    root = media_root.resolve()
    workspaces = root / "workspaces"
    try:
        entries = os.scandir(workspaces)
    except FileNotFoundError:
        return
    with entries:
        for workspace_entry in entries:
            if workspace_entry.is_symlink() or not workspace_entry.is_dir(follow_symlinks=False):
                continue
            for namespace in NAMESPACES:
                yield from _walk(Path(workspace_entry.path) / namespace, root)


def _unlink(path: Path) -> None:
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return
    if not stat.S_ISREG(metadata.st_mode):
        raise RuntimeError("sweep candidate is not a regular file")
    path.unlink()


@dataclass(slots=True)
class SweepPlan:
    """What a sweep may remove, worked out without locks or changes."""

    scanned: int = 0
    referenced: int = 0
    too_recent: int = 0
    stopped_on_empty_database: bool = False
    candidates: list[tuple[str, Path]] = field(default_factory=list)
    #: Per workspace that looks wrong: unowned files, and all its files.
    held_back: dict[uuid.UUID, tuple[int, int]] = field(default_factory=dict)


async def plan_media_sweep(
    session: AsyncSession,
    *,
    media_root: Path,
    now: datetime,
    max_age: timedelta = SWEEP_MAX_AGE,
) -> SweepPlan:
    cutoff = now.timestamp() - max_age.total_seconds()
    referenced_keys = set((await session.scalars(select(MediaAsset.storage_key))).all())
    known_workspaces = set((await session.scalars(select(Workspace.id))).all())
    plan = SweepPlan()
    if not referenced_keys:
        plan.stopped_on_empty_database = next(candidate_files(media_root), None) is not None
        return plan
    files: Counter[uuid.UUID] = Counter()
    unowned: dict[uuid.UUID, list[tuple[str, Path]]] = {}
    for storage_key, path, metadata in candidate_files(media_root):
        try:
            workspace_id = uuid.UUID(PurePosixPath(storage_key).parts[1])
        except IndexError, ValueError:
            continue
        if workspace_id not in known_workspaces:
            continue
        plan.scanned += 1
        files[workspace_id] += 1
        if storage_key in referenced_keys:
            plan.referenced += 1
        elif metadata.st_mtime > cutoff:
            plan.too_recent += 1
        else:
            unowned.setdefault(workspace_id, []).append((storage_key, path))
    for workspace_id, found in unowned.items():
        if len(found) > SWEEP_ALWAYS_REMOVED and len(found) * 10 > files[workspace_id]:
            plan.held_back[workspace_id] = (len(found), files[workspace_id])
        else:
            plan.candidates.extend(found)
    return plan


async def sweep_orphaned_media(
    factory: async_sessionmaker[AsyncSession],
    *,
    media_root: Path,
    now: datetime | None = None,
    limit: int = SWEEP_LIMIT,
    max_age: timedelta = SWEEP_MAX_AGE,
) -> SweepResult:
    async with factory() as session:
        plan = await plan_media_sweep(
            session, media_root=media_root, now=now or datetime.now(UTC), max_age=max_age
        )
    if plan.stopped_on_empty_database:
        return SweepResult(stopped_on_empty_database=True)
    for workspace_id, (unowned, files) in plan.held_back.items():
        logger.error(
            "%s",
            json.dumps(
                {
                    "event": "media_sweep",
                    "outcome": "workspace_skipped",
                    "workspace_id": str(workspace_id),
                    "orphans_old_enough": unowned,
                    "files": files,
                },
                sort_keys=True,
                separators=(",", ":"),
            ),
        )
    removed = skipped = failed = 0
    referenced = plan.referenced
    # One stable order for every batch, so two sweeps cannot take the same two
    # locks in opposite orders.
    candidates = sorted(plan.candidates, key=lambda item: item[0])[:limit]
    for start in range(0, len(candidates), SWEEP_BATCH):
        batch = candidates[start : start + SWEEP_BATCH]
        try:
            async with factory() as session, session.begin():
                for storage_key, path in batch:
                    try:
                        await lock_media_writers(session, storage_key=storage_key)
                    except ValueError:
                        skipped += 1
                        continue
                    # The unlocked read above is only a filter.  This check under
                    # the lock is what decides whether the file has an owner.
                    still_used = await session.scalar(
                        select(MediaAsset.id).where(MediaAsset.storage_key == storage_key).limit(1)
                    )
                    if still_used is not None:
                        referenced += 1
                        continue
                    try:
                        _unlink(path)
                    except OSError:
                        failed += 1
                        continue
                    removed += 1
        except Exception:
            # A deadlock or a broken connection ends one batch, not the sweep.
            logger.warning(
                "%s",
                json.dumps(
                    {"event": "media_sweep", "outcome": "batch_failed"},
                    sort_keys=True,
                    separators=(",", ":"),
                ),
            )
            failed += len(batch)
    return SweepResult(
        scanned=plan.scanned,
        removed=removed,
        referenced=referenced,
        too_recent=plan.too_recent,
        skipped_keys=skipped,
        unlink_failed=failed,
        held_back=sum(unowned for unowned, _ in plan.held_back.values()),
    )


async def queue_automatic_erasures(
    session: AsyncSession,
    *,
    now: datetime | None = None,
) -> list[uuid.UUID]:
    """Start one automatic job per workspace with due Trash records it can delete."""

    moment = now or datetime.now(UTC)
    workspace_ids = list(
        (
            await session.scalars(
                select(Workspace.id).where(Workspace.trash_auto_empty).order_by(Workspace.id)
            )
        ).all()
    )
    queued: list[uuid.UUID] = []
    for workspace_id in workspace_ids:
        active = await session.scalar(
            select(ErasureJob.id)
            .where(
                ErasureJob.workspace_id == workspace_id,
                ErasureJob.state.in_(("queued", "running")),
            )
            .limit(1)
        )
        if active is not None:
            continue
        due, blocked = await trash_selection(
            session, workspace_id=workspace_id, automatic_before=moment
        )
        if not due:
            continue
        job = create_erasure_job(
            session,
            workspace_id=workspace_id,
            actor_account_id=None,
            source="automatic",
            total=len(due),
            blocked=blocked,
        )
        queue_job_run(session, job)
        queued.append(job.id)
    return queued


async def _media_still_used(
    session: AsyncSession,
    media_ids: set[uuid.UUID],
    *,
    now: datetime,
) -> bool:
    checks = (
        select(ObservationMedia.media_asset_id).where(
            ObservationMedia.media_asset_id.in_(media_ids)
        ),
        select(Node.representative_media_id).where(Node.representative_media_id.in_(media_ids)),
        select(TranscriptionJob.media_asset_id).where(
            TranscriptionJob.media_asset_id.in_(media_ids)
        ),
        select(CatalogueDocument.representative_media_id).where(
            CatalogueDocument.representative_media_id.in_(media_ids)
        ),
        select(UploadSession.media_asset_id).where(
            UploadSession.media_asset_id.in_(media_ids),
            UploadSession.status != "expired",
            UploadSession.expires_at > now,
        ),
        select(Embedding.media_asset_id).where(
            Embedding.media_asset_id.in_(media_ids),
            Embedding.node_id.is_not(None),
        ),
    )
    for statement in checks:
        if await session.scalar(statement.limit(1)) is not None:
            return True
    return False


async def _release_rows(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    storage_key: str,
    now: datetime,
) -> tuple[str, list[str]]:
    """Return wait, kept or released, and the files that go, for one key.

    The renditions of a photo are part of it: one that was made meanwhile must
    not keep the photo.
    """

    await lock_media_writers(session, storage_key=storage_key)
    originals = set(
        (
            await session.scalars(
                select(MediaAsset.id).where(MediaAsset.storage_key == storage_key)
            )
        ).all()
    )
    media_ids = await expand_derivatives(session, workspace_id=workspace_id, media_ids=originals)
    keys = list(
        (
            await session.scalars(
                select(MediaAsset.storage_key)
                .where(any_id(MediaAsset.id, media_ids))
                .order_by(MediaAsset.id)
                .with_for_update()
            )
        ).all()
    )
    waiting = await session.scalar(
        select(UploadSession.id)
        .where(
            any_id(UploadSession.media_asset_id, media_ids),
            UploadSession.status == "committed",
            UploadSession.expires_at > now,
        )
        .limit(1)
    )
    if waiting is not None:
        return "wait", []
    if await _media_still_used(session, media_ids, now=now):
        return "kept", []
    await session.execute(delete(Embedding).where(any_id(Embedding.media_asset_id, media_ids)))
    await delete_media_rows(session, media_ids)
    return "released", [storage_key, *(key for key in keys if key != storage_key)]


async def release_deferred_media(
    factory: async_sessionmaker[AsyncSession],
    *,
    media_root: Path,
    now: datetime | None = None,
    limit: int = 100,
) -> int:
    """Revisit media that an erasure kept only for a still-in-flight upload.

    Only keys named by an ``erasures`` row are considered, so this can never
    start a general clean-up of somebody's photos.
    """

    moment = now or datetime.now(UTC)
    async with factory() as session:
        pending = list(
            (
                await session.scalars(
                    select(Erasure.id)
                    .where(Erasure.kept_media_keys != [])
                    .order_by(Erasure.created_at, Erasure.id)
                    .limit(limit)
                )
            ).all()
        )
    released = 0
    for erasure_id in pending:
        keys: list[str] = []
        async with factory() as session, session.begin():
            erasure = await session.scalar(
                select(Erasure).where(Erasure.id == erasure_id).with_for_update()
            )
            if erasure is None:
                continue
            waiting: list[str] = []
            for storage_key in sorted(erasure.kept_media_keys):
                outcome, files = await _release_rows(
                    session,
                    workspace_id=erasure.workspace_id,
                    storage_key=storage_key,
                    now=moment,
                )
                if outcome == "wait":
                    waiting.append(storage_key)
                keys.extend(files)
            erasure.kept_media_keys = waiting
        # The files go only after the rows are committed.  A crash in between
        # leaves files that no row names, which the daily sweep removes.
        async with factory() as session, session.begin():
            for storage_key in sorted(keys):
                if await remove_unreferenced_media(
                    session, media_root=media_root, storage_key=storage_key
                ):
                    released += 1
    return released


__all__ = [
    "SWEEP_BATCH",
    "SWEEP_LIMIT",
    "SWEEP_MAX_AGE",
    "SweepPlan",
    "SweepResult",
    "candidate_files",
    "plan_media_sweep",
    "queue_automatic_erasures",
    "release_deferred_media",
    "sweep_orphaned_media",
]
