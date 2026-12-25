"""Small, shared filesystem primitives for server-owned media objects.

The database owns the storage keys; these helpers only turn an already-owned key
into a confined path and promote a completed temporary file without overwriting
an existing content-addressed object.
"""

from __future__ import annotations

import asyncio
import os
import uuid
from contextlib import suppress
from pathlib import Path, PurePosixPath


def read_bounded_media(path: Path, maximum_bytes: int) -> bytes:
    """Read at most one byte beyond a caller's bound to detect oversized content."""
    with path.open("rb") as stream:
        return stream.read(maximum_bytes + 1)


def safe_media_path(root: Path, relative_key: str) -> Path:
    """Resolve a server-generated media key without permitting path escape."""

    key = PurePosixPath(relative_key)
    if key.is_absolute() or any(part in {"", ".", ".."} for part in key.parts):
        raise RuntimeError("Media storage key is not a confined relative path")
    resolved_root = root.resolve()
    candidate = (resolved_root / Path(*key.parts)).resolve()
    if candidate == resolved_root or resolved_root not in candidate.parents:
        raise RuntimeError("Media storage key escaped its root")
    return candidate


def content_addressed_storage_key(*, workspace_id: uuid.UUID, namespace: str, sha256: str) -> str:
    """Return the stable per-workspace location for immutable bytes."""

    if namespace not in {"originals", "derivatives"}:
        raise ValueError("Unsupported media storage namespace")
    if len(sha256) != 64 or any(character not in "0123456789abcdef" for character in sha256):
        raise ValueError("Media digest must be a lower-case SHA-256 hex digest")
    return str(PurePosixPath("workspaces", str(workspace_id), namespace, sha256[:2], sha256))


async def remove_if_present(path: Path) -> None:
    """Best-effort cleanup for a file this operation owns."""

    with suppress(FileNotFoundError):
        await asyncio.to_thread(path.unlink)


def _fsync_path(path: Path) -> None:
    descriptor = os.open(path, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _make_directories_durably(directory: Path) -> None:
    """Create missing parents and make each new directory entry durable."""

    missing: list[Path] = []
    current = directory
    while not current.exists():
        missing.append(current)
        current = current.parent
    directory.mkdir(parents=True, exist_ok=True)
    # Each new directory is an entry in its parent, so its parent must reach disk
    # too; the topmost one's parent already existed.
    for created in reversed(missing):
        _fsync_path(created.parent)
    if missing:
        _fsync_path(directory)


def _promote_durably(temporary_path: Path, final_path: Path) -> bool:
    _fsync_path(temporary_path)
    _make_directories_durably(final_path.parent)
    try:
        os.link(temporary_path, final_path)
    except FileExistsError:
        # Another writer linked it first. Its directory entry may not be durable
        # yet, and this caller may now commit a reference to it.
        _fsync_path(final_path.parent)
        return False
    _fsync_path(final_path.parent)
    return True


async def promote_temporary_file(*, temporary_path: Path, final_path: Path) -> bool:
    """Hard-link completed bytes into place; never replace an existing object.

    The bytes and the new directory entries are flushed to disk before this
    returns, so a database commit that follows cannot reference media lost in a
    power failure. The caller retains responsibility for unlinking
    ``temporary_path``. The return value says whether this operation created the
    final path, which lets callers compensate safely if their database
    transaction fails.
    """

    return await asyncio.to_thread(_promote_durably, temporary_path, final_path)
