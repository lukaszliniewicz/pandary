"""One keyset pagination contract for list endpoints.

A request carries an opaque ``cursor`` and a ``limit``; a response carries
``next_cursor`` and ``has_more``. Lists are ordered newest first by a timestamp with
the row id as a tiebreaker, so a page boundary never skips or repeats a row when
rows with equal timestamps exist. Totals come from separate COUNT queries.
"""

from __future__ import annotations

import base64
import binascii
import json
import uuid
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Any

from fastapi import HTTPException, Query, status
from sqlalchemy import Select, and_, or_
from sqlalchemy.orm import InstrumentedAttribute

DEFAULT_PAGE_SIZE = 50
MAX_PAGE_SIZE = 200
_CURSOR_MAX_LENGTH = 200

CursorQuery = Annotated[
    str | None,
    Query(max_length=_CURSOR_MAX_LENGTH, description="next_cursor from the previous page"),
]
LimitQuery = Annotated[int, Query(ge=1, le=MAX_PAGE_SIZE)]


@dataclass(frozen=True)
class Keyset:
    """The sort position of the last row on a page."""

    at: datetime
    id: uuid.UUID


def encode_cursor(at: datetime, row_id: uuid.UUID) -> str:
    payload = json.dumps({"t": at.isoformat(), "i": str(row_id)}, separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode("utf-8")).rstrip(b"=").decode("ascii")


def decode_cursor(value: str | None) -> Keyset | None:
    """Read a cursor from a previous page; a malformed one is a 422."""

    if value is None:
        return None
    try:
        padded = value + "=" * (-len(value) % 4)
        payload = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))
        at_text, id_text = payload["t"], payload["i"]
    except (binascii.Error, UnicodeError, ValueError, KeyError, TypeError) as error:
        raise invalid_cursor() from error
    if not isinstance(at_text, str) or not isinstance(id_text, str):
        raise invalid_cursor()
    return Keyset(at=cursor_instant(at_text), id=cursor_uuid(id_text))


def cursor_instant(text: str) -> datetime:
    """Parse a cursor timestamp as an aware UTC instant, or answer 422."""

    try:
        parsed = datetime.fromisoformat(text)
        if parsed.tzinfo is None:
            raise ValueError("naive timestamp")
        return parsed.astimezone(UTC)
    except (ValueError, OverflowError) as error:
        raise invalid_cursor() from error


def cursor_uuid(text: str) -> uuid.UUID:
    try:
        return uuid.UUID(text)
    except ValueError as error:
        raise invalid_cursor() from error


def newest_first[T: tuple[Any, ...]](
    query: Select[T],
    at_column: InstrumentedAttribute[datetime],
    id_column: InstrumentedAttribute[uuid.UUID],
    *,
    cursor: Keyset | None,
    limit: int,
) -> Select[T]:
    """Order newest first, continue after ``cursor`` and fetch one extra row."""

    if cursor is not None:
        query = query.where(
            or_(
                at_column < cursor.at,
                and_(at_column == cursor.at, id_column < cursor.id),
            )
        )
    return query.order_by(at_column.desc(), id_column.desc()).limit(limit + 1)


def encode_position(parts: Sequence[str]) -> str:
    """Encode a multi-part sort position for lists not ordered by time and id alone."""

    payload = json.dumps({"p": list(parts)}, separators=(",", ":"))
    return base64.urlsafe_b64encode(payload.encode("utf-8")).rstrip(b"=").decode("ascii")


def decode_position(value: str | None, size: int) -> list[str] | None:
    if value is None:
        return None
    try:
        padded = value + "=" * (-len(value) % 4)
        parts = json.loads(base64.urlsafe_b64decode(padded.encode("ascii")))["p"]
    except (binascii.Error, UnicodeError, ValueError, KeyError, TypeError) as error:
        raise invalid_cursor() from error
    if not isinstance(parts, list) or len(parts) != size:
        raise invalid_cursor()
    if not all(isinstance(part, str) for part in parts):
        raise invalid_cursor()
    return [str(part) for part in parts]


def invalid_cursor() -> HTTPException:
    """The answer to a cursor this server did not issue."""

    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail="Invalid page cursor; start again from the first page",
    )


@dataclass(frozen=True)
class Page[R]:
    rows: list[R]
    next_cursor: str | None
    has_more: bool


def page_of[R](
    rows: Sequence[R],
    limit: int,
    keyset: Callable[[R], tuple[datetime, uuid.UUID]],
) -> Page[R]:
    """Trim the extra row fetched by ``newest_first`` and point at the next page."""

    has_more = len(rows) > limit
    kept = list(rows[:limit])
    next_cursor = encode_cursor(*keyset(kept[-1])) if has_more and kept else None
    return Page(rows=kept, next_cursor=next_cursor, has_more=has_more)
