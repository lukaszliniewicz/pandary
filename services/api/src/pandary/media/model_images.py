"""Prepare model inputs without changing the identity of original evidence."""

from __future__ import annotations

import asyncio
import hashlib
from dataclasses import dataclass

from sqlalchemy.ext.asyncio import AsyncSession

from pandary.config import Settings
from pandary.db.models import MediaAsset
from pandary.media.image_derivatives.encoding import (
    MAX_OUTPUT_BYTES,
    ImageDerivativeError,
    async_render_webp,
)
from pandary.media.image_derivatives.service import expected_profile, get_ready_derivative
from pandary.media.storage import read_bounded_media, safe_media_path


@dataclass(frozen=True, slots=True)
class ModelImage:
    content: bytes
    mime_type: str
    width: int | None = None
    height: int | None = None


async def prepare_model_image(
    session: AsyncSession, *, source: MediaAsset, content: bytes, settings: Settings
) -> ModelImage:
    """Reuse a ready WebP or encode off-loop in the processing worker.

    Unsupported images and unavailable encoders keep the verified source usable.
    The caller verifies original bytes first and freezes the returned bytes/hash.
    """
    original = ModelImage(content, source.mime_type, source.width, source.height)
    if not settings.image_derivatives_enabled:
        return original
    try:
        ready = await get_ready_derivative(session, source, "model", settings)
        if ready is not None:
            path = safe_media_path(settings.media_root, ready.storage_key)
            data = await asyncio.to_thread(read_bounded_media, path, MAX_OUTPUT_BYTES)
            if len(data) == ready.byte_size and hashlib.sha256(data).hexdigest() == ready.sha256:
                return ModelImage(data, ready.mime_type, ready.width, ready.height)
        profile = await expected_profile("model", settings)
        encoded = await async_render_webp(
            content, profile=profile, concurrency=settings.image_encoding_concurrency
        )
        return ModelImage(encoded.content, "image/webp", encoded.width, encoded.height)
    except ImageDerivativeError, OSError:
        return original
