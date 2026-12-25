from __future__ import annotations

import uuid
from datetime import UTC, date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Any

import pytest

from pandary.db.models import AttributeDefinition
from pandary.domain.valuations import valuation_property_value_schema
from pandary.exports.records_csv import (
    _all_headings,
    _requested_property_keys,
    build_property_columns,
    format_money_amount,
    format_value,
    guard_formula,
    render_cell,
)


def _definition(
    key: str,
    display_name: str,
    *,
    value_type: str = "text",
    value_schema: dict[str, Any] | None = None,
) -> AttributeDefinition:
    return AttributeDefinition(
        id=uuid.uuid7(),
        workspace_id=uuid.uuid7(),
        stable_key=key,
        revision=1,
        display_name=display_name,
        value_type=value_type,
        value_schema=value_schema or {},
        facetable=False,
        searchable=True,
        display_priority=0,
        is_system=False,
    )


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (True, "yes"),
        (False, "no"),
        (42, "42"),
        (-5, "-5"),
        (Decimal("12.50"), "12.50"),
        (1e20, "100000000000000000000"),
        (1e-7, "0.0000001"),
        (date(2026, 12, 22), "2026-12-22"),
        (datetime(2026, 12, 22, 16, 30, tzinfo=UTC), "2026-12-22T16:30:00Z"),
        (
            datetime(2026, 12, 22, 18, 30, tzinfo=timezone(timedelta(hours=2))),
            "2026-12-22T16:30:00Z",
        ),
        ({"b": 1, "a": [True, None]}, '{"b":1,"a":[true,null]}'),
        (["x", {"y": "ż"}], '["x",{"y":"ż"}]'),
        (None, ""),
        ("Wrench", "Wrench"),
    ],
)
def test_values_are_formatted_for_a_spreadsheet(value: object, expected: str) -> None:
    assert format_value(value).text == expected


def test_money_amounts_keep_their_plain_decimal_form() -> None:
    assert render_cell(format_money_amount("249.99")) == "249.99"
    assert render_cell(format_money_amount("0.00")) == "0.00"
    assert render_cell(format_money_amount(Decimal("1E+3"))) == "1000"
    assert format_money_amount("not-a-number").text == "not-a-number"


@pytest.mark.parametrize(
    "prefix",
    ["=", "+", "-", "@", "\uff1d", "\uff0b", "\uff0d", "\uff20", "\t", "\r", "\n"],
)
def test_dangerous_text_and_headings_get_an_apostrophe(prefix: str) -> None:
    assert guard_formula(f"{prefix}SUM(A1)") == f"'{prefix}SUM(A1)"


def test_a_negative_number_stays_a_number_but_negative_text_is_guarded() -> None:
    assert render_cell(format_value(-5)) == "-5"
    assert render_cell(format_value(Decimal("-2.50"))) == "-2.50"
    assert render_cell(format_money_amount("-5")) == "-5"
    assert render_cell(format_value("-5 screws")) == "'-5 screws"
    assert render_cell(format_value("=1+1")) == "'=1+1"
    assert guard_formula("Name") == "Name"
    assert guard_formula("") == ""


def test_a_property_with_a_long_key_can_be_chosen() -> None:
    key = "k" * 160
    assert _requested_property_keys([key], {key: _definition(key, "Long")}) == [key]


def test_duplicate_property_headings_carry_the_property_key() -> None:
    definitions = {
        "name": _definition("name", "Name"),
        "colour": _definition("colour", "Colour"),
        "colour_2": _definition("colour_2", "Colour"),
        "created": _definition("created", "Created"),
        "size": _definition("size", "Size"),
        "purchase_price": _definition(
            "purchase_price",
            "Purchase price",
            value_type="json",
            value_schema=valuation_property_value_schema("purchase_price"),
        ),
    }
    columns = build_property_columns(
        ["name", "colour", "colour_2", "created", "size", "purchase_price"],
        definitions,
        {"size"},
    )

    assert _all_headings(columns) == [
        "ID",
        "Code",
        "Name",
        "Kind",
        "Description",
        "Place",
        "Category",
        "Tags",
        "Collections",
        "Name (name)",
        "Colour",
        "Colour (colour_2)",
        "Created (created)",
        "Size",
        "Size unit",
        "Purchase price",
        "Purchase price currency",
        "Created",
        "Updated",
        "Archived",
        "Unreviewed",
    ]
