"""Value formatting shared by the workspace export readers and writers."""

from __future__ import annotations

import json
import tempfile
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import IO

SPOOL_MAX_BYTES = 1024 * 1024

_MIME_EXTENSIONS = {
    "image/jpeg": "jpg",
    "image/jpg": "jpg",
    "image/png": "png",
    "image/webp": "webp",
    "image/heic": "heic",
    "image/heif": "heif",
    "image/gif": "gif",
    "application/pdf": "pdf",
    "audio/mp4": "m4a",
    "audio/x-m4a": "m4a",
    "audio/m4a": "m4a",
    "audio/mpeg": "mp3",
    "audio/mp3": "mp3",
    "audio/ogg": "ogg",
    "audio/webm": "webm",
    "video/webm": "webm",
    "audio/wav": "wav",
    "audio/x-wav": "wav",
    "audio/wave": "wav",
    "video/mp4": "mp4",
}


def format_utc(value: datetime | None) -> str | None:
    if value is None:
        return None
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return value.astimezone(UTC).isoformat().replace("+00:00", "Z")


def format_date(value: date | None) -> str | None:
    return value.isoformat() if value is not None else None


def json_number(value: Decimal | int | float | None) -> float | int | None:
    if value is None:
        return None
    if isinstance(value, Decimal):
        return float(value)
    return value


def media_extension(mime_type: str) -> str:
    normalized = mime_type.split(";", 1)[0].strip().casefold()
    return _MIME_EXTENSIONS.get(normalized, "bin")


def json_default(value: object) -> object:
    if isinstance(value, Decimal):
        return float(value)
    if isinstance(value, datetime):
        return format_utc(value)
    if isinstance(value, date):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    raise TypeError(f"Object of type {type(value).__name__} is not JSON serialisable")


def json_bytes(value: object) -> bytes:
    return json.dumps(value, ensure_ascii=False, default=json_default).encode("utf-8")


def new_text_spool() -> IO[bytes]:
    return tempfile.SpooledTemporaryFile(max_size=SPOOL_MAX_BYTES, mode="w+b")


def write_json_line(stream: IO[bytes], value: object) -> None:
    stream.write(json_bytes(value))
    stream.write(b"\n")


def write_json_document(stream: IO[bytes], value: object) -> None:
    stream.write(json_bytes(value))
    stream.write(b"\n")
