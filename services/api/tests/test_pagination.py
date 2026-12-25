import base64
import json
import uuid
from datetime import UTC, datetime, timedelta, timezone

import pytest
from fastapi import HTTPException

from pandary.api.pagination import Keyset, decode_cursor, encode_cursor, page_of


def test_a_cursor_round_trips_its_position() -> None:
    at = datetime(2026, 12, 21, 7, 30, 15, 123456, tzinfo=UTC)
    row_id = uuid.uuid7()

    assert decode_cursor(encode_cursor(at, row_id)) == Keyset(at=at, id=row_id)


def test_no_cursor_means_the_first_page() -> None:
    assert decode_cursor(None) is None


@pytest.mark.parametrize(
    "value",
    ["", "not base64!", "e30", encode_cursor(datetime(2026, 1, 1, tzinfo=UTC), uuid.uuid7())[:-6]],
)
def test_a_damaged_cursor_is_a_422(value: str) -> None:
    with pytest.raises(HTTPException) as raised:
        decode_cursor(value)

    assert raised.value.status_code == 422


def test_a_page_keeps_the_limit_and_points_after_its_last_row() -> None:
    start = datetime(2026, 12, 21, tzinfo=UTC)
    rows = [(start - timedelta(minutes=index), uuid.uuid7()) for index in range(4)]

    page = page_of(rows, 3, lambda row: row)

    assert page.rows == rows[:3]
    assert page.has_more is True
    assert decode_cursor(page.next_cursor) == Keyset(at=rows[2][0], id=rows[2][1])


def test_the_last_page_has_no_cursor() -> None:
    rows = [(datetime(2026, 12, 21, tzinfo=UTC), uuid.uuid7())]

    page = page_of(rows, 3, lambda row: row)

    assert page.rows == rows
    assert page.has_more is False
    assert page.next_cursor is None


@pytest.mark.parametrize(
    "payload",
    [
        {"t": "2026-01-01T00:00:00+00:00", "i": 123},
        {"t": 20260101, "i": "019ff900-0000-7000-8000-000000000001"},
        {"t": "0001-01-01T00:00:00+23:00", "i": "019ff900-0000-7000-8000-000000000001"},
    ],
)
def test_a_crafted_cursor_is_a_422_not_a_crash(payload: dict[str, object]) -> None:
    raw = base64.urlsafe_b64encode(json.dumps(payload).encode()).rstrip(b"=").decode()
    with pytest.raises(HTTPException) as caught:
        decode_cursor(raw)
    assert caught.value.status_code == 422


def test_a_cursor_instant_is_normalised_to_utc() -> None:
    keyset = decode_cursor(
        encode_cursor(
            datetime(2026, 1, 1, 13, tzinfo=timezone(timedelta(hours=1))), uuid.UUID(int=1)
        )
    )
    assert keyset is not None
    assert keyset.at.utcoffset() == timedelta(0)
    assert keyset.at.hour == 12
