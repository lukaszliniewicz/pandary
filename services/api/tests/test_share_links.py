"""What a value reads as for an outsider, and which keys are never offered."""

from __future__ import annotations

import pytest

from pandary.domain.loans import LOAN_PROPERTY_KEYS
from pandary.domain.share_links import NEVER_SHARED_KEYS, SUGGESTED_KEYS, _text
from pandary.domain.stock import STOCK_PROPERTY_KEYS
from pandary.domain.valuations import VALUATION_PROPERTY_DEFINITIONS


@pytest.mark.parametrize(
    ("value", "text"),
    [
        ("  Bosch ", "Bosch"),
        ("", None),
        (True, "Yes"),
        (False, "No"),
        (0, "0"),
        (2.0, "2"),
        (1000000, "1000000"),
        (18.5, "18.5"),
        (["Oak", "Brass"], "Oak, Brass"),
        ([], None),
        (["Oak", {"note": "hidden"}], None),
        ([["Oak"]], None),
        ({"amount": "9.50", "currency": "PLN", "notes": "from Anna"}, "9.50 PLN"),
        ({"amount": "9.50"}, None),
        ({"value": 3, "note": "hidden"}, None),
        (None, None),
    ],
)
def test_a_value_is_shown_in_words_or_not_at_all(value: object, text: str | None) -> None:
    assert _text(value) == text


def test_the_sensitive_properties_are_never_offered_or_never_ticked_at_first() -> None:
    assert LOAN_PROPERTY_KEYS | STOCK_PROPERTY_KEYS == NEVER_SHARED_KEYS
    asked_for = {key for key, *_rest in VALUATION_PROPERTY_DEFINITIONS} | {
        "purchase_date",
        "identifiers",
        "serial_number",
        "part_number",
        "invoice_number",
    }
    assert not SUGGESTED_KEYS & (NEVER_SHARED_KEYS | asked_for)
