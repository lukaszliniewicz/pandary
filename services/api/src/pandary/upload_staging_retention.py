"""Bounded cleanup of expired, uncommitted upload staging files.

This module intentionally manages only server-generated files in ``staging/``.
It never selects committed uploads or media assets, and is not a general media
garbage collector.
"""

from __future__ import annotations

import asyncio
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

from sqlalchemy import and_, case, or_, select, text
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement

from pandary.api.media import _temporary_storage_key
from pandary.db.locks import upload_lock_key
from pandary.db.models import UploadSession

_STAGING_RETENTION_ADVISORY_LOCK = 0x50414E4441525955  # "PANDARYU", stable and non-secret.
_OPEN_UPLOAD_STATUSES = ("pending", "uploading", "verifying")
_CLEANUP_COMPLETE = "staging_cleanup_complete"
_CLEANUP_INVALID_KEY = "staging_cleanup_invalid_key"
_CLEANUP_PENDING_PREFIX = "staging_cleanup_pending:"


@dataclass(frozen=True, slots=True)
class UploadStagingRetentionResult:
    """Aggregate-only operational result; it deliberately contains no storage paths."""

    claimed: int = 0
    newly_expired: int = 0
    files_removed: int = 0
    files_missing: int = 0
    invalid_staging_key: int = 0
    unlink_failed: int = 0
    lock_unavailable: int = 0

    def as_dict(self) -> dict[str, int]:
        return asdict(self)


def _expected_staging_keys(upload: UploadSession) -> frozenset[str]:
    """Return the only staging keys the server can have persisted for an upload."""

    return frozenset(
        _temporary_storage_key(
            workspace_id=upload.workspace_id,
            upload_id=upload.id,
            require_focus_later=require_focus_later,
        )
        for require_focus_later in (False, True)
    )


def _validated_staging_path(media_root: Path, upload: UploadSession) -> Path | None:
    """Validate parents, but retain the lexical final child for safe unlinking."""

    if upload.temporary_storage_key not in _expected_staging_keys(upload):
        return None
    root = media_root.resolve()
    parts = Path(upload.temporary_storage_key).parts
    candidate = root.joinpath(*parts)
    parent = root
    for part in parts[:-1]:
        parent = parent / part
        if parent.is_symlink() or (parent.exists() and not parent.is_dir()):
            return None
    # Do not resolve ``candidate``: unlinking a symlink must remove the link,
    # not whatever its target resolves to.
    return candidate


async def _unlink_staging_path(path: Path) -> Literal["removed", "missing", "unlink_failed"]:
    try:
        await asyncio.to_thread(path.unlink)
    except FileNotFoundError:
        return "missing"
    except OSError:
        return "unlink_failed"
    return "removed"


async def _remove_staging_files(
    path: Path,
) -> Literal["removed", "missing", "unlink_failed"]:
    """Remove the persisted staging path and every per-attempt file beside it.

    Each upload attempt writes ``{upload_id}.{token}.part``; ``{upload_id}.part`` is the
    path older versions used.
    """
    outcomes = [await _unlink_staging_path(path)]
    try:
        attempts = await asyncio.to_thread(
            lambda: sorted(path.parent.glob(f"{path.stem}.*.part")) if path.parent.is_dir() else []
        )
    except OSError:
        return "unlink_failed"
    outcomes.extend([await _unlink_staging_path(attempt) for attempt in attempts])
    if "unlink_failed" in outcomes:
        return "unlink_failed"
    return "removed" if "removed" in outcomes else "missing"


def _eligible_uploads(now: datetime) -> ColumnElement[bool]:
    return and_(
        UploadSession.expires_at <= now,
        UploadSession.media_asset_id.is_(None),
        UploadSession.status.in_((*_OPEN_UPLOAD_STATUSES, "expired")),
        or_(
            UploadSession.failure_reason.is_(None),
            UploadSession.failure_reason.not_in((_CLEANUP_COMPLETE, _CLEANUP_INVALID_KEY)),
        ),
    )


async def expire_upload_staging(
    session: AsyncSession,
    *,
    media_root: Path,
    limit: int,
    now: datetime | None = None,
) -> UploadStagingRetentionResult:
    """Expire and clean a bounded group of stale upload staging files.

    Call inside a transaction.  A transaction-scoped advisory lock serializes
    filesystem cleanup and the terminal marker so a parallel janitor never
    races a later retry.  If the process dies after unlinking but before the
    commit, the next run observes a missing file and completes the same row.
    """

    if limit < 1:
        raise ValueError("limit must be positive")
    effective_now = now or datetime.now(UTC)
    # A missing or replaced media root (an unmounted volume, say) is a transient
    # fault, not evidence that every staging file is gone: claim nothing, so the
    # next pass retries instead of marking each row's cleanup complete or invalid.
    if not await asyncio.to_thread(media_root.is_dir):
        raise OSError("Media root is not an available directory")
    locked = await session.scalar(
        text("SELECT pg_try_advisory_xact_lock(:key)"),
        {"key": _STAGING_RETENTION_ADVISORY_LOCK},
    )
    if locked is not True:
        return UploadStagingRetentionResult(lock_unavailable=1)

    uploads = list(
        (
            await session.scalars(
                select(UploadSession)
                .where(_eligible_uploads(effective_now))
                .order_by(
                    case(
                        (
                            UploadSession.failure_reason.like(f"{_CLEANUP_PENDING_PREFIX}%"),
                            1,
                        ),
                        else_=0,
                    ),
                    case(
                        (
                            UploadSession.failure_reason.like(f"{_CLEANUP_PENDING_PREFIX}%"),
                            UploadSession.updated_at,
                        ),
                        else_=UploadSession.expires_at,
                    ),
                    UploadSession.expires_at,
                    UploadSession.id,
                )
                .limit(limit)
                .with_for_update(skip_locked=True)
            )
        ).all()
    )
    # A request that is streaming an upload holds this advisory lock for the whole
    # request, with no row lock or transaction, so SKIP LOCKED alone cannot see it.
    # Leave such an upload untouched; a later pass takes it once the request ends.
    idle: list[UploadSession] = []
    for upload in uploads:
        free = await session.scalar(
            text("SELECT pg_try_advisory_xact_lock(hashtextextended(:key, 0))"),
            {"key": upload_lock_key(upload.workspace_id, upload.id)},
        )
        if free is True:
            idle.append(upload)
    uploads = idle
    result = UploadStagingRetentionResult(claimed=len(uploads))
    newly_expired = 0
    files_removed = 0
    files_missing = 0
    invalid_staging_key = 0
    unlink_failed = 0
    for upload in uploads:
        if upload.status in _OPEN_UPLOAD_STATUSES:
            newly_expired += 1
        upload.status = "expired"
        staging_path = _validated_staging_path(media_root, upload)
        if staging_path is None:
            upload.failure_reason = _CLEANUP_INVALID_KEY
            invalid_staging_key += 1
            continue
        cleanup = await _remove_staging_files(staging_path)
        if cleanup == "removed":
            upload.failure_reason = _CLEANUP_COMPLETE
            files_removed += 1
        elif cleanup == "missing":
            upload.failure_reason = _CLEANUP_COMPLETE
            files_missing += 1
        else:
            upload.failure_reason = f"{_CLEANUP_PENDING_PREFIX}unlink_failed"
            upload.updated_at = effective_now
            unlink_failed += 1
    return UploadStagingRetentionResult(
        claimed=result.claimed,
        newly_expired=newly_expired,
        files_removed=files_removed,
        files_missing=files_missing,
        invalid_staging_key=invalid_staging_key,
        unlink_failed=unlink_failed,
    )
