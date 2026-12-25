"""Bounded, metadata-free images for document processing."""

from __future__ import annotations

import threading
from typing import Any

from pandary.media.image_derivatives.encoding import native_encoder, native_version

MAX_SOURCE_BYTES = 64 * 1024 * 1024
MAX_SOURCE_PIXELS = 25_000_000
MAX_OUTPUT_BYTES = 16 * 1024 * 1024
LIBVIPS_VERSION = "8.18.7"
IMAGE_RECIPE = (
    "pandary.document-image.v1;libvips=8.18.7;autorot=exif;sRGB=srgb;"
    "alpha=white;png=lossless;jpeg=q95;metadata=none"
)

SUPPORTED_IMAGE_MIME_TYPES = frozenset(
    {
        "image/jpeg",
        "image/png",
        "image/webp",
        "image/avif",
        "image/heic",
        "image/heif",
    }
)

# A cancelled asyncio.to_thread caller does not stop its worker. Keep the lock
# inside the synchronous native operation so it remains held until libvips ends.
_NATIVE_RENDER_SEMAPHORE = threading.BoundedSemaphore(1)


class _DocumentImageError(ValueError):
    """A stable, safe error from the document image conversion boundary."""


def render_document_image(raw: bytes, mime_type: str) -> tuple[bytes, str]:
    """Normalize a single supported image to bounded, metadata-free PNG or JPEG."""
    if not isinstance(raw, bytes):
        raise _DocumentImageError("Document image source must be bytes")
    if not raw:
        raise _DocumentImageError("Document image source is empty")
    if len(raw) > MAX_SOURCE_BYTES:
        raise _DocumentImageError("Document image source exceeds byte limit")
    if not isinstance(mime_type, str):
        raise _DocumentImageError("Unsupported document image type")
    normalized_mime = mime_type.strip().casefold()
    if normalized_mime not in SUPPORTED_IMAGE_MIME_TYPES:
        raise _DocumentImageError("Unsupported document image type")

    with _NATIVE_RENDER_SEMAPHORE:
        return _render_native(raw, normalized_mime)


def _render_native(raw: bytes, mime_type: str) -> tuple[bytes, str]:
    try:
        vips = native_encoder()
        if native_version() != LIBVIPS_VERSION:
            raise _DocumentImageError("Image codec version differs from document recipe")

        image = vips.Image.new_from_buffer(raw, "", access="sequential", fail_on="error")
        if image.width <= 0 or image.height <= 0:
            raise _DocumentImageError("Document image dimensions are invalid")
        if image.width * image.height > MAX_SOURCE_PIXELS:
            raise _DocumentImageError("Document image exceeds pixel limit")
        if image.get_n_pages() != 1:
            raise _DocumentImageError("Document image must contain exactly one page")

        image = image.autorot()
        if "icc-profile-data" in image.get_fields():
            image = image.icc_transform("srgb")
        else:
            image = image.colourspace("srgb")
        if image.hasalpha():
            white = _white_level(image.format)
            image = image.flatten(background=[white, white, white])

        if mime_type == "image/png":
            content = _write_bounded(image, vips, format_name="png")
            output_mime = "image/png"
        else:
            image = _to_eight_bit_srgb(image)
            content = _write_bounded(image, vips, format_name="jpeg")
            output_mime = "image/jpeg"
        return content, output_mime
    except _DocumentImageError:
        raise
    except Exception:
        raise _DocumentImageError("Document image could not be rendered") from None


def _white_level(image_format: str) -> float:
    """Return channel white for libvips' integer and normalized float formats."""
    levels = {
        "uchar": 255.0,
        "ushort": 65_535.0,
        "uint": 4_294_967_295.0,
        "char": 127.0,
        "short": 32_767.0,
        "int": 2_147_483_647.0,
        "float": 1.0,
        "double": 1.0,
    }
    try:
        return levels[image_format]
    except KeyError:
        raise _DocumentImageError("Document image pixel format is unsupported") from None


def _to_eight_bit_srgb(image: Any) -> Any:
    if image.format == "uchar":
        return image
    white = _white_level(image.format)
    return image.linear(255.0 / white, 0).cast("uchar")


def _write_bounded(image: Any, vips: Any, *, format_name: str) -> bytes:
    content = bytearray()
    exceeded_limit = False
    target = vips.TargetCustom()

    def write_chunk(chunk: bytes) -> int:
        nonlocal exceeded_limit
        if len(content) + len(chunk) > MAX_OUTPUT_BYTES:
            exceeded_limit = True
            return 0
        content.extend(chunk)
        return len(chunk)

    target.on_write(write_chunk)
    try:
        if format_name == "png":
            image.pngsave_target(target, keep="none")
        else:
            image.jpegsave_target(target, Q=95, keep="none")
    except Exception:
        if exceeded_limit:
            raise _DocumentImageError("Document image output exceeds byte limit") from None
        raise _DocumentImageError("Document image could not be rendered") from None
    if exceeded_limit:
        raise _DocumentImageError("Document image output exceeds byte limit")
    return bytes(content)
