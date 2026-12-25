"""Queue and publish immutable, workspace-scoped image renditions."""

from __future__ import annotations

import asyncio
import hashlib
import os
import tempfile
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.config import Settings
from pandary.db.models import MediaAsset, OutboxEvent
from pandary.media.storage import (
    content_addressed_storage_key,
    promote_temporary_file,
    remove_if_present,
    safe_media_path,
)

from .encoding import (
    MAX_SOURCE_BYTES,
    ImageDerivativeError,
    async_render_webp,
    native_version,
)
from .profiles import ImageProfile, ImageVariant, profile_for


def _eligible(source: MediaAsset, settings: Settings) -> bool:
    return (
        settings.image_derivatives_enabled
        and source.status == "available"
        and source.mime_type.startswith("image/")
        and source.byte_size <= MAX_SOURCE_BYTES
        and not (
            isinstance(source.derivation, dict) and source.derivation.get("schema") == "image_v1"
        )
    )


def image_derivative_eligible(source: MediaAsset, settings: Settings) -> bool:
    """Whether a source can have queued renditions under current settings."""
    return _eligible(source, settings)


async def _version(settings: Settings) -> str:
    return await asyncio.to_thread(native_version, threads=settings.image_encoding_threads)


async def expected_profile(variant: ImageVariant, settings: Settings) -> ImageProfile:
    return profile_for(variant, settings, version=await _version(settings))


def _read_source_bounded(path: Path) -> bytes:
    with path.open("rb") as source:
        return source.read(MAX_SOURCE_BYTES + 1)


async def ensure_image_derivatives(
    session: AsyncSession,
    source: MediaAsset,
    settings: Settings,
    *,
    variants: tuple[ImageVariant, ...] = ("preview", "thumbnail"),
) -> None:
    """Stage deterministic outbox rows in the caller's transaction."""
    if not _eligible(source, settings):
        return
    version = await _version(settings)
    for variant in variants:
        profile = profile_for(variant, settings, version=version)
        key = profile.derivation_key(source.id, source.sha256)
        # PostgreSQL resolves concurrent duplicate upload/GET scheduling safely.
        statement = (
            insert(OutboxEvent)
            .values(
                id=uuid.uuid7(),
                workspace_id=source.workspace_id,
                event_key=f"derive-image:{source.workspace_id}:{key}",
                topic="media.derive_image",
                aggregate_type="media_asset",
                aggregate_id=source.id,
                payload={
                    "source_media_id": str(source.id),
                    "source_sha256": source.sha256,
                    "profile": profile.snapshot(),
                },
                state="pending",
                priority=100,
            )
            .on_conflict_do_nothing(index_elements=[OutboxEvent.event_key])
        )
        await session.execute(statement)


async def get_ready_derivative(
    session: AsyncSession,
    source: MediaAsset,
    variant: ImageVariant,
    settings: Settings,
) -> MediaAsset | None:
    if not _eligible(source, settings):
        return None
    profile = await expected_profile(variant, settings)
    candidate = await session.scalar(
        select(MediaAsset).where(
            MediaAsset.workspace_id == source.workspace_id,
            MediaAsset.original_asset_id == source.id,
            MediaAsset.derivation_key == profile.derivation_key(source.id, source.sha256),
            MediaAsset.status == "available",
        )
    )
    if candidate is None or candidate.derivation != {
        **profile.snapshot(),
        "source_media_id": str(source.id),
        "source_sha256": source.sha256,
    }:
        return None
    if not safe_media_path(settings.media_root, candidate.storage_key).is_file():
        return None
    return candidate


async def derive_image(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    source_media_id: uuid.UUID,
    profile_snapshot: object,
    media_root: Path,
    source_sha256: str | None = None,
    encoding_concurrency: int = 1,
    encoding_threads: int = 2,
) -> None:
    """Materialize a frozen profile once, then commit its immutable publication.

    This commits the rendition before the worker acknowledges the outbox item.
    A failed acknowledgement replays against the same key and exits safely.
    """
    profile = ImageProfile.from_snapshot(profile_snapshot)
    if await asyncio.to_thread(native_version, threads=encoding_threads) != profile.libvips_version:
        raise ImageDerivativeError("Image encoder version differs from frozen profile")
    key = profile.derivation_key(source_media_id, source_sha256 or "")
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 25))"),
        {"key": f"derive-image:{workspace_id}:{key}"},
    )
    source = await session.scalar(
        select(MediaAsset).where(
            MediaAsset.workspace_id == workspace_id,
            MediaAsset.id == source_media_id,
            MediaAsset.status == "available",
        )
    )
    if source is None or not source.mime_type.startswith("image/"):
        return
    if isinstance(source.derivation, dict) and source.derivation.get("schema") == "image_v1":
        return
    if source_sha256 is not None and source.sha256 != source_sha256:
        raise ImageDerivativeError("Image source identity changed")
    key = profile.derivation_key(source.id, source.sha256)
    derivation: dict[str, Any] = {
        **profile.snapshot(),
        "source_media_id": str(source.id),
        "source_sha256": source.sha256,
    }
    source_path = safe_media_path(media_root, source.storage_key)
    if source.byte_size > MAX_SOURCE_BYTES:
        raise ImageDerivativeError("Image source exceeds byte limit")
    try:
        source_bytes = await asyncio.to_thread(_read_source_bounded, source_path)
    except OSError as error:
        raise ImageDerivativeError("Image source is unavailable") from error
    if (
        len(source_bytes) != source.byte_size
        or hashlib.sha256(source_bytes).hexdigest() != source.sha256
    ):
        raise ImageDerivativeError("Image source bytes do not match immutable metadata")
    existing = await session.scalar(
        select(MediaAsset)
        .where(
            MediaAsset.workspace_id == workspace_id,
            MediaAsset.derivation_key == key,
        )
        .with_for_update()
    )
    if existing is not None:
        if (
            existing.status != "available"
            or existing.original_asset_id != source.id
            or existing.derivation != derivation
            or not safe_media_path(media_root, existing.storage_key).is_file()
        ):
            raise ImageDerivativeError("An incompatible image derivative already exists")
        return
    encoded = await async_render_webp(
        source_bytes,
        profile=profile,
        concurrency=encoding_concurrency,
    )
    digest = hashlib.sha256(encoded.content).hexdigest()
    storage_key = content_addressed_storage_key(
        workspace_id=workspace_id,
        namespace="derivatives",
        sha256=digest,
    )
    final_path = safe_media_path(media_root, storage_key)
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 24))"),
        {"key": f"derive-output:{workspace_id}:{digest}"},
    )
    await asyncio.to_thread(final_path.parent.mkdir, parents=True, exist_ok=True)
    descriptor, temporary_name = await asyncio.to_thread(
        tempfile.mkstemp,
        prefix=".image-",
        suffix=".tmp",
        dir=final_path.parent,
    )
    temporary_path = Path(temporary_name)
    created = False
    committing = False
    try:
        with os.fdopen(descriptor, "wb") as output:
            output.write(encoded.content)
        created = await promote_temporary_file(
            temporary_path=temporary_path,
            final_path=final_path,
        )
        session.add(
            MediaAsset(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                sha256=digest,
                storage_key=storage_key,
                mime_type="image/webp",
                byte_size=len(encoded.content),
                width=encoded.width,
                height=encoded.height,
                status="available",
                original_asset_id=source.id,
                derivation_key=key,
                derivation=derivation,
                available_at=datetime.now(UTC),
            )
        )
        # Own the publication commit so a later worker acknowledgement failure
        # cannot leave a filesystem object attached to a rolled-back media row.
        await session.flush()
        committing = True
        await session.commit()
    except BaseException:
        # A failed/cancelled commit can already have reached PostgreSQL. Keep
        # the valid content-addressed output in that uncertain case so replay
        # can find either a ready asset or a reusable file, never a missing one.
        if created and not committing:
            await remove_if_present(final_path)
        await session.rollback()
        raise
    finally:
        await remove_if_present(temporary_path)
