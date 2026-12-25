from __future__ import annotations

import base64
import binascii
from io import BytesIO

from PIL import Image, ImageOps, UnidentifiedImageError

from .errors import RequestError

DATA_URL_IMAGE_PREFIX = "data:image/"
SUPPORTED_IMAGE_TYPES = frozenset(
    {
        "image/png",
        "image/jpeg",
        "image/webp",
        "image/gif",
        "image/avif",
    }
)
# The decoders for the types above; Pillow must not guess any other format.
IMAGE_FORMATS = ("PNG", "JPEG", "WEBP", "GIF", "AVIF")
HEIF_IMAGE_TYPES = frozenset({"image/heic", "image/heif"})


def is_image_input(value: str) -> bool:
    return value.startswith(DATA_URL_IMAGE_PREFIX)


def decode_data_url(value: str, *, max_bytes: int) -> bytes:
    """Decode a base64 image data URL, rejecting unsupported types and oversize payloads."""
    header, separator, payload = value.partition(",")
    if not separator:
        raise RequestError(400, "Image data URL has no comma-separated payload.", param="input")
    if ";base64" not in header.lower():
        raise RequestError(400, "Image data URL must be base64 encoded.", param="input")
    mime_type = header[len("data:") :].split(";", 1)[0].strip().lower()
    if mime_type in HEIF_IMAGE_TYPES:
        raise RequestError(
            415,
            f"Unsupported image type {mime_type!r}: HEIC/HEIF requires a decoder "
            "whose licence has not been selected; convert the image to PNG, JPEG, "
            "WebP, GIF, or AVIF.",
            param="input",
            code="unsupported_image_type",
        )
    if mime_type not in SUPPORTED_IMAGE_TYPES:
        supported = ", ".join(sorted(SUPPORTED_IMAGE_TYPES))
        raise RequestError(
            415,
            f"Unsupported image type {mime_type!r}; supported types are {supported}.",
            param="input",
            code="unsupported_image_type",
        )
    try:
        data = base64.b64decode(payload, validate=True)
    except (binascii.Error, ValueError) as error:
        raise RequestError(
            400, "Image data URL payload is not valid base64.", param="input"
        ) from error
    if not data:
        raise RequestError(400, "Image data URL payload is empty.", param="input")
    if len(data) > max_bytes:
        raise RequestError(
            413,
            f"Image is {len(data)} bytes; the limit is {max_bytes} bytes.",
            param="input",
            code="image_too_large",
        )
    return data


def decode_image(data: bytes, *, max_pixels: int) -> Image.Image:
    """Decode image bytes into an RGB image with EXIF orientation applied."""
    try:
        with Image.open(BytesIO(data), formats=IMAGE_FORMATS) as probe:
            probe.verify()
        with Image.open(BytesIO(data), formats=IMAGE_FORMATS) as opened:
            width, height = opened.size
            if width < 1 or height < 1:
                raise RequestError(400, "Image has no pixels.", param="input")
            if width * height > max_pixels:
                raise RequestError(
                    413,
                    f"Image is {width}x{height}; the limit is {max_pixels} pixels.",
                    param="input",
                    code="image_too_large",
                )
            oriented = ImageOps.exif_transpose(opened)
            return oriented.convert("RGB")
    except RequestError:
        raise
    except (UnidentifiedImageError, OSError, ValueError, Image.DecompressionBombError) as error:
        raise RequestError(400, "Image could not be decoded.", param="input") from error


def parse_inputs(
    value: object,
    *,
    max_batch: int,
) -> list[str]:
    """Validate the OpenAI ``input`` member into a non-empty list of strings."""
    if isinstance(value, str):
        values = [value]
    elif isinstance(value, list) and all(isinstance(item, str) for item in value):
        values = list(value)
    else:
        raise RequestError(
            400,
            "input must be a string or a list of strings.",
            param="input",
        )
    if not values:
        raise RequestError(400, "input must not be empty.", param="input")
    if len(values) > max_batch:
        raise RequestError(
            400,
            f"input has {len(values)} items; the limit is {max_batch}.",
            param="input",
            code="batch_too_large",
        )
    if any(not item for item in values):
        raise RequestError(400, "input items must not be empty strings.", param="input")
    return values
