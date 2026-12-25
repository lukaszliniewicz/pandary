"""The erasure ledger and the removal of unreferenced media files.

The ledger is the durable record that a backup restore consults: a restored
database must not bring back a record that was erased since the backup was
taken.  It contains identifiers, workspace and time, never names.

File removal repeats the database check under the same advisory locks that an
upload or a derivative takes before publishing bytes.  A media row can share
its file with another row, and a new upload deduplicates by SHA-256, so the
check and the unlink must happen while those writers are excluded.
"""

from __future__ import annotations

import asyncio
import fcntl
import json
import logging
import os
import stat
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Final

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pandary.db.models import Erasure, MediaAsset
from pandary.media.storage import safe_media_path

LEDGER_RELATIVE_PATH: Final[PurePosixPath] = PurePosixPath(".erasures") / "ledger.jsonl"
LEDGER_VERSION: Final[int] = 1
#: Files removed per transaction, so a large erasure never holds one advisory
#: lock pair per file until the end.
FINISH_GROUP_SIZE: Final[int] = 25

logger = logging.getLogger(__name__)


class LedgerCorruptError(Exception):
    """A ledger line that is neither valid nor a torn last append."""


@dataclass(frozen=True, slots=True)
class LedgerEntry:
    erasure_id: uuid.UUID
    workspace_id: uuid.UUID
    at: datetime
    node_ids: tuple[uuid.UUID, ...]

    def as_json(self) -> dict[str, object]:
        return {
            "v": LEDGER_VERSION,
            "erasure_id": str(self.erasure_id),
            "workspace_id": str(self.workspace_id),
            "at": self.at.astimezone(UTC).isoformat(),
            "node_ids": [str(node_id) for node_id in self.node_ids],
        }

    @classmethod
    def from_json(cls, value: object) -> LedgerEntry:
        if not isinstance(value, dict) or value.get("v") != LEDGER_VERSION:
            raise ValueError("unsupported ledger entry")
        erasure_id = uuid.UUID(str(value["erasure_id"]))
        workspace_id = uuid.UUID(str(value["workspace_id"]))
        at = datetime.fromisoformat(str(value["at"]))
        raw_nodes = value["node_ids"]
        if not isinstance(raw_nodes, list):
            raise ValueError("node_ids must be a list")
        node_ids = tuple(uuid.UUID(str(node_id)) for node_id in raw_nodes)
        return cls(
            erasure_id=erasure_id,
            workspace_id=workspace_id,
            at=at if at.tzinfo is not None else at.replace(tzinfo=UTC),
            node_ids=node_ids,
        )


@dataclass(frozen=True, slots=True)
class LedgerRead:
    entries: tuple[LedgerEntry, ...]
    #: Bytes at the end of the file that are a torn, unreadable append.
    damaged_tail_bytes: int
    warnings: tuple[str, ...]


def ledger_path(media_root: Path) -> Path:
    return media_root / Path(*LEDGER_RELATIVE_PATH.parts)


def _fsync_directory(directory: Path) -> None:
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def read_ledger(path: Path, *, tolerate_damaged_tail: bool = True) -> LedgerRead:
    """Parse a ledger, treating only a damaged final line as a torn append.

    Any other damage raises :class:`LedgerCorruptError`; a caller that is about
    to replace data must stop before doing so.
    """

    try:
        data = path.read_bytes()
    except FileNotFoundError:
        # Only a missing ledger is "no ledger".  A permission error or any
        # other read failure must reach the caller instead of looking empty.
        return LedgerRead(entries=(), damaged_tail_bytes=0, warnings=())
    entries: list[LedgerEntry] = []
    warnings: list[str] = []
    damaged_tail = 0
    offset = 0
    lines = data.splitlines(keepends=True)
    for index, raw in enumerate(lines):
        start = offset
        offset += len(raw)
        stripped = raw.strip()
        if not stripped:
            continue
        is_last = index == len(lines) - 1
        try:
            entry = LedgerEntry.from_json(json.loads(stripped))
        except ValueError, KeyError, TypeError, json.JSONDecodeError:
            if is_last and tolerate_damaged_tail:
                damaged_tail = len(data) - start
                warnings.append("skipped a damaged last ledger line")
                continue
            raise LedgerCorruptError(
                f"ledger line {index + 1} is damaged; remove that line or restore a "
                "known-good ledger before continuing"
            ) from None
        entries.append(entry)
    return LedgerRead(
        entries=tuple(entries),
        damaged_tail_bytes=damaged_tail,
        warnings=tuple(warnings),
    )


def merged_entries(*ledgers: LedgerRead) -> tuple[LedgerEntry, ...]:
    """Union ledgers by erasure id, in a stable chronological order."""

    by_id: dict[uuid.UUID, LedgerEntry] = {}
    for ledger in ledgers:
        for entry in ledger.entries:
            by_id.setdefault(entry.erasure_id, entry)
    return tuple(sorted(by_id.values(), key=lambda item: (item.at, str(item.erasure_id))))


def write_ledger_atomically(path: Path, entries: tuple[LedgerEntry, ...]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = b"".join(
        json.dumps(entry.as_json(), sort_keys=True, separators=(",", ":")).encode("utf-8") + b"\n"
        for entry in entries
    )
    temporary = path.with_name(f".{path.name}.{uuid.uuid4().hex}.tmp")
    with temporary.open("wb") as stream:
        stream.write(payload)
        stream.flush()
        os.fsync(stream.fileno())
    os.replace(temporary, path)
    _fsync_directory(path.parent)


def _append_entry(path: Path, entry: LedgerEntry) -> bool:
    """Append one line unless its erasure id is already there.

    The read, optional truncation of a torn tail and the append are one critical
    section: a second worker finishing another erasure at the same moment must
    not interleave with them.  ``flock`` is taken on a lock file beside the
    ledger, so the ledger itself can still be replaced by a restore.
    """

    path.parent.mkdir(parents=True, exist_ok=True)
    lock_path = path.with_name(f"{path.name}.lock")
    with lock_path.open("a+b") as lock:
        fcntl.flock(lock.fileno(), fcntl.LOCK_EX)
        try:
            return _append_entry_locked(path, entry)
        finally:
            fcntl.flock(lock.fileno(), fcntl.LOCK_UN)


def _append_entry_locked(path: Path, entry: LedgerEntry) -> bool:
    existing = read_ledger(path)
    if any(item.erasure_id == entry.erasure_id for item in existing.entries):
        return False
    if existing.damaged_tail_bytes:
        with path.open("r+b") as stream:
            stream.truncate(path.stat().st_size - existing.damaged_tail_bytes)
            stream.flush()
            os.fsync(stream.fileno())
    needs_newline = False
    if path.exists() and path.stat().st_size > 0:
        with path.open("rb") as tail:
            tail.seek(-1, os.SEEK_END)
            needs_newline = tail.read(1) != b"\n"
    line = json.dumps(entry.as_json(), sort_keys=True, separators=(",", ":")).encode("utf-8")
    with path.open("ab") as stream:
        if needs_newline:
            stream.write(b"\n")
        stream.write(line + b"\n")
        stream.flush()
        os.fsync(stream.fileno())
    _fsync_directory(path.parent)
    return True


async def append_ledger_entry(path: Path, entry: LedgerEntry) -> bool:
    return await asyncio.to_thread(_append_entry, path, entry)


def _storage_identity(storage_key: str) -> tuple[uuid.UUID, str]:
    parts = PurePosixPath(storage_key).parts
    if (
        len(parts) != 5
        or parts[0] != "workspaces"
        or parts[2] not in {"originals", "derivatives"}
        or len(parts[4]) != 64
    ):
        raise ValueError("media storage key is not a content-addressed workspace path")
    return uuid.UUID(parts[1]), parts[4]


def _unlink_regular_file(path: Path) -> bool:
    """Remove one regular file without ever following a link out of the root."""

    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return False
    if not stat.S_ISREG(metadata.st_mode):
        raise RuntimeError("media path is not a regular file")
    path.unlink()
    _fsync_directory(path.parent)
    return True


async def lock_media_writers(session: AsyncSession, *, storage_key: str) -> None:
    """Take the locks uploads and derivatives hold while publishing these bytes."""

    workspace_id, sha256 = _storage_identity(storage_key)
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 16))"),
        {"key": f"media-final:{workspace_id}:{sha256}"},
    )
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 24))"),
        {"key": f"derive-output:{workspace_id}:{sha256}"},
    )


async def remove_unreferenced_media(
    session: AsyncSession,
    *,
    media_root: Path,
    storage_key: str,
) -> bool:
    """Remove a file only if no media row still names it.

    The two advisory locks are the ones uploads and derivatives already hold
    while they publish bytes for this workspace and digest.  Taking both here
    means neither can add a row between the check and the unlink.
    """

    await lock_media_writers(session, storage_key=storage_key)
    still_used = await session.scalar(
        select(MediaAsset.id).where(MediaAsset.storage_key == storage_key).limit(1)
    )
    if still_used is not None:
        return False
    path = safe_media_path(media_root, storage_key)
    return await asyncio.to_thread(_unlink_regular_file, path)


async def finish_stale_erasures(
    factory: async_sessionmaker[AsyncSession],
    *,
    media_root: Path,
    now: datetime | None = None,
    older_than: timedelta = timedelta(hours=1),
    limit: int = 100,
) -> int:
    """Finish pending erasures whose outbox delivery never completed.

    The database deletion is already committed, so finishing later is always
    right.  Each row is handled in its own transaction, and the row lock makes
    this safe beside a worker that is still trying.
    """

    moment = now or datetime.now(UTC)
    async with factory() as session:
        ids = list(
            (
                await session.scalars(
                    select(Erasure.id)
                    .where(
                        Erasure.state == "pending",
                        Erasure.created_at <= moment - older_than,
                    )
                    .order_by(Erasure.created_at, Erasure.id)
                    .limit(limit)
                )
            ).all()
        )
    finished = 0
    for erasure_id in ids:
        try:
            if await finish_erasure(
                None,
                media_root=media_root,
                erasure_id=erasure_id,
                now=moment,
                session_factory=factory,
            ):
                finished += 1
        except Exception as error:
            # One damaged ledger or one unwritable file must not end the whole
            # maintenance pass.  Log the row and the error class, never a path
            # or a name of somebody's file.
            logger.warning(
                "Could not finish erasure %s (%s); it stays pending for the next pass",
                erasure_id,
                type(error).__name__,
            )
    return finished


async def finish_erasure(
    session: AsyncSession | None,
    *,
    media_root: Path,
    erasure_id: uuid.UUID,
    now: datetime | None = None,
    session_factory: async_sessionmaker[AsyncSession] | None = None,
) -> bool:
    """Ledger once, remove every owned file, then forget the keys.

    With a ``session_factory`` the ledger line is written first and the files
    are then removed in small transactions of their own, so an erasure with
    thousands of files holds only one group of locks at a time.  Repeating it
    after a crash at any point is safe, and so are two workers doing the same
    erasure.  Without one, the caller's single transaction is used.
    """

    moment = now or datetime.now(UTC)
    if session_factory is not None:
        return await _finish_erasure_in_groups(
            session_factory,
            media_root=media_root,
            erasure_id=erasure_id,
            moment=moment,
        )
    if session is None:
        raise TypeError("finish_erasure needs a session or a session factory")
    erasure = await session.scalar(
        select(Erasure).where(Erasure.id == erasure_id).with_for_update()
    )
    if erasure is None or erasure.state == "finished":
        return False
    entry = LedgerEntry(
        erasure_id=erasure.id,
        workspace_id=erasure.workspace_id,
        at=moment,
        node_ids=tuple(erasure.node_ids),
    )
    await append_ledger_entry(ledger_path(media_root), entry)
    for storage_key in sorted(set(erasure.media_keys)):
        await remove_unreferenced_media(
            session,
            media_root=media_root,
            storage_key=storage_key,
        )
    erasure.state = "finished"
    erasure.media_keys = []
    erasure.finished_at = moment
    return True


async def _finish_erasure_in_groups(
    factory: async_sessionmaker[AsyncSession],
    *,
    media_root: Path,
    erasure_id: uuid.UUID,
    moment: datetime,
) -> bool:
    # The ledger line comes first: a crash afterwards leaves the row pending,
    # and the next pass can repeat the already-valid ledger entry and removals.
    async with factory() as session, session.begin():
        erasure = await session.scalar(
            select(Erasure).where(Erasure.id == erasure_id).with_for_update()
        )
        if erasure is None or erasure.state == "finished":
            return False
        entry = LedgerEntry(
            erasure_id=erasure.id,
            workspace_id=erasure.workspace_id,
            at=moment,
            node_ids=tuple(erasure.node_ids),
        )
        await append_ledger_entry(ledger_path(media_root), entry)
        storage_keys = sorted(set(erasure.media_keys))
    failures = 0
    failure_class = ""
    for offset in range(0, len(storage_keys), FINISH_GROUP_SIZE):
        group = storage_keys[offset : offset + FINISH_GROUP_SIZE]
        try:
            async with factory() as session, session.begin():
                for storage_key in group:
                    try:
                        await remove_unreferenced_media(
                            session,
                            media_root=media_root,
                            storage_key=storage_key,
                        )
                    except Exception as error:
                        # One undeletable file must not stop the later ones.
                        failures += 1
                        failure_class = type(error).__name__
        except Exception as error:
            failures += 1
            failure_class = type(error).__name__
    if failures:
        logger.warning(
            "Erasure %s stays pending: %s media removal(s) failed (%s)",
            erasure_id,
            failures,
            failure_class,
        )
        return False
    async with factory() as session, session.begin():
        erasure = await session.scalar(
            select(Erasure).where(Erasure.id == erasure_id).with_for_update()
        )
        if erasure is None or erasure.state == "finished":
            return False
        erasure.state = "finished"
        erasure.media_keys = []
        erasure.finished_at = moment
    return True


__all__ = [
    "LEDGER_RELATIVE_PATH",
    "LedgerCorruptError",
    "LedgerEntry",
    "LedgerRead",
    "append_ledger_entry",
    "finish_erasure",
    "finish_stale_erasures",
    "ledger_path",
    "lock_media_writers",
    "merged_entries",
    "read_ledger",
    "remove_unreferenced_media",
    "write_ledger_atomically",
]
