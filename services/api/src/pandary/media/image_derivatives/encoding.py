"""Bounded libvips WebP encoding. The native library is loaded only on demand."""

from __future__ import annotations

import asyncio
import importlib
import os
import threading
import weakref
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from .profiles import ImageProfile

MAX_SOURCE_BYTES = 64 * 1024 * 1024
MAX_SOURCE_PIXELS = 50_000_000
MAX_OUTPUT_BYTES = 10 * 1024 * 1024


class ImageDerivativeError(ValueError):
    """An image cannot be rendered within the supported bounded contract."""


class ImageEncoderUnavailable(ImageDerivativeError):
    """The configured native codec cannot currently be loaded."""


@dataclass(frozen=True, slots=True)
class EncodedImage:
    content: bytes
    width: int
    height: int


_native_lock = threading.Lock()
_vips: Any = None
_native_threads: int | None = None
_async_semaphores: weakref.WeakKeyDictionary[
    asyncio.AbstractEventLoop, dict[int, asyncio.Semaphore]
] = weakref.WeakKeyDictionary()
_thread_semaphores: dict[int, threading.BoundedSemaphore] = {}
_thread_semaphore_lock = threading.Lock()


def native_encoder(*, threads: int = 2) -> Any:
    """Configure native threading before first import; bound the process cache."""
    global _vips, _native_threads
    with _native_lock:
        if _vips is None:
            os.environ["VIPS_CONCURRENCY"] = str(threads)
            try:
                # pyvips exposes a dynamic, untyped native API. Keep that boundary
                # here; callers receive the typed profile/result contract.
                pyvips = importlib.import_module("pyvips")
            except (ImportError, OSError) as error:
                raise ImageEncoderUnavailable("The image encoder is unavailable") from error
            pyvips.cache_set_max(32)
            pyvips.cache_set_max_mem(64 * 1024 * 1024)
            pyvips.cache_set_max_files(16)
            _vips = pyvips
            _native_threads = threads
        elif threads != _native_threads:
            # Native concurrency is process global; do not silently use a
            # different request-local setting after first initialization.
            raise ImageEncoderUnavailable("Image encoder thread setting changed")
        return _vips


def native_version(*, threads: int = 2) -> str:
    vips = native_encoder(threads=threads)
    return ".".join(str(vips.version(part)) for part in range(3))


def render_webp(source: Path | bytes, *, profile: ImageProfile) -> EncodedImage:
    configured_threads = _native_threads or 2
    vips = native_encoder(threads=configured_threads)
    if native_version(threads=configured_threads) != profile.libvips_version:
        raise ImageEncoderUnavailable("Image encoder version differs from frozen profile")
    try:
        if isinstance(source, Path):
            if source.stat().st_size > MAX_SOURCE_BYTES:
                raise ImageDerivativeError("Image source exceeds byte limit")
            header = vips.Image.new_from_file(str(source), access="sequential", fail_on="error")
        else:
            if len(source) > MAX_SOURCE_BYTES:
                raise ImageDerivativeError("Image source exceeds byte limit")
            header = vips.Image.new_from_buffer(source, "", access="sequential", fail_on="error")
        if (
            header.width <= 0
            or header.height <= 0
            or header.width * header.height > MAX_SOURCE_PIXELS
        ):
            raise ImageDerivativeError("Image source exceeds pixel limit")
        if header.get_n_pages() > 1:
            raise ImageDerivativeError("Animated or multipage images are unsupported")
        if isinstance(source, Path):
            image = vips.Image.thumbnail(
                str(source),
                profile.long_edge,
                height=profile.long_edge,
                size="down",
                output_profile="srgb",
                fail_on="error",
            )
        else:
            image = vips.Image.thumbnail_buffer(
                source,
                profile.long_edge,
                height=profile.long_edge,
                size="down",
                output_profile="srgb",
                option_string="fail_on=error",
            )
        # `keep=none` strips EXIF/GPS/XMP and the now-redundant sRGB ICC.
        content = image.webpsave_buffer(Q=profile.quality, effort=profile.effort, keep="none")
        if len(content) > MAX_OUTPUT_BYTES:
            raise ImageDerivativeError("Image rendition exceeds byte limit")
        return EncodedImage(bytes(content), image.width, image.height)
    except ImageDerivativeError:
        raise
    except (OSError, vips.Error) as error:
        raise ImageDerivativeError("Image rendition could not be encoded") from error


async def async_render_webp(
    source: Path | bytes,
    *,
    profile: ImageProfile,
    concurrency: int = 1,
) -> EncodedImage:
    loop_semaphores = _async_semaphores.setdefault(asyncio.get_running_loop(), {})
    semaphore = loop_semaphores.setdefault(concurrency, asyncio.Semaphore(concurrency))
    async with semaphore:
        return await asyncio.to_thread(_bounded_render, source, profile, concurrency)


def _bounded_render(source: Path | bytes, profile: ImageProfile, concurrency: int) -> EncodedImage:
    # Cancelling an asyncio caller does not stop its native thread. Keep this
    # second bound until the actual encode ends, including cancelled attempts.
    with _thread_semaphore_lock:
        semaphore = _thread_semaphores.setdefault(
            concurrency, threading.BoundedSemaphore(concurrency)
        )
    with semaphore:
        return render_webp(source, profile=profile)
