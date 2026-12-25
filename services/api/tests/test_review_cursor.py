from __future__ import annotations

import pytest
from fastapi import HTTPException

from pandary.api.pagination import encode_position
from pandary.api.review import _decode_review_position

GOOD_TIME = "2026-01-01T00:00:00+00:00"
GOOD_ID = "019ff900-0000-7000-8000-000000000001"


@pytest.mark.parametrize(
    "parts",
    [
        ["1E+999999", GOOD_TIME, GOOD_ID, GOOD_ID],
        ["NaN", GOOD_TIME, GOOD_ID, GOOD_ID],
        ["1.5", GOOD_TIME, GOOD_ID, GOOD_ID],
        ["0.5", "0001-01-01T00:00:00+23:00", GOOD_ID, GOOD_ID],
        ["0.5", "2026-01-01T00:00:00", GOOD_ID, GOOD_ID],
        ["0.5", GOOD_TIME, "not-a-uuid", GOOD_ID],
    ],
)
def test_a_crafted_review_cursor_is_a_422(parts: list[str]) -> None:
    with pytest.raises(HTTPException) as caught:
        _decode_review_position(encode_position(parts))
    assert caught.value.status_code == 422


def test_a_review_cursor_round_trips() -> None:
    key = _decode_review_position(encode_position(["-1", GOOD_TIME, GOOD_ID, GOOD_ID]))
    assert key is not None
    assert str(key[0]) == "-1"
