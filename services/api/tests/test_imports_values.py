from __future__ import annotations

import uuid

from pandary.domain.valuations import valuation_property_value_schema
from pandary.imports.values import (
    TEXT_TOO_LONG_MESSAGE,
    convert_property_cell,
    normalize_cell,
    quote_cell,
    validate_collection_name,
    validate_tag_name,
)
from pandary.imports.workspace import PropertyInfo


def _definition(
    value_type: str,
    *,
    key: str = "property",
    display_name: str = "Property",
    schema: dict[str, object] | None = None,
) -> PropertyInfo:
    return PropertyInfo(
        id=uuid.uuid7(),
        stable_key=key,
        revision=1,
        display_name=display_name,
        value_type=value_type,
        value_schema=dict(schema or {}),
    )


def _price(key: str = "purchase_price") -> PropertyInfo:
    return _definition(
        "json",
        key=key,
        display_name="Purchase price",
        schema=valuation_property_value_schema(key),
    )


def _messages(result: object) -> list[str]:
    return [issue.message for issue in result.issues]  # type: ignore[attr-defined]


def test_normalize_cell_removes_only_the_formula_guard() -> None:
    assert normalize_cell("  Lamp  ") == "Lamp"
    for prefix in ("=1+1", "+12", "-5 screws", "@name", "\uff1d1", "\uff0b1", "\uff0d1", "\uff201"):
        assert normalize_cell(f"'{prefix}") == prefix
    assert normalize_cell("'hello") == "'hello"
    assert normalize_cell("-5") == "-5"


def test_number_conversion_decimal_comma_and_grouped_thousands() -> None:
    definition = _definition("number")
    point = convert_property_cell(definition, "12.5", "", decimal_comma=False)
    assert point.value == 12.5
    assert point.unit is None
    whole = convert_property_cell(definition, "12", "", decimal_comma=False)
    assert whole.value == 12
    comma = convert_property_cell(definition, "12,5", "", decimal_comma=True)
    assert comma.value == 12.5
    grouped_point = convert_property_cell(definition, "1,000", "", decimal_comma=False)
    assert grouped_point.value is None
    assert "not a number" in _messages(grouped_point)[0]
    grouped_comma = convert_property_cell(definition, "1.000", "", decimal_comma=True)
    assert grouped_comma.value is None
    spaced = convert_property_cell(definition, "1 000", "", decimal_comma=False)
    assert spaced.value is None
    assert "not a number" in _messages(spaced)[0]


def test_number_units_defaults_integer_and_range_messages() -> None:
    definition = _definition(
        "number",
        display_name="Capacity",
        schema={"units": ["GB", "TB"], "default_unit": "GB", "minimum": 0, "integer": True},
    )
    defaulted = convert_property_cell(definition, "2", "", decimal_comma=False)
    assert defaulted.value == 2 and defaulted.unit == "GB"
    explicit = convert_property_cell(definition, "2", "TB", decimal_comma=False)
    assert explicit.unit == "TB"
    bad_unit = convert_property_cell(definition, "2", "MiB", decimal_comma=False)
    assert bad_unit.value is None
    assert "GB" in _messages(bad_unit)[0]
    fractional = convert_property_cell(definition, "2.5", "", decimal_comma=False)
    assert fractional.value is None
    assert "whole number" in _messages(fractional)[0]
    for cell, decimal_comma in (("3.00", False), ("3,0", True)):
        integral = convert_property_cell(definition, cell, "", decimal_comma=decimal_comma)
        assert integral.value == 3
        assert isinstance(integral.value, int)
    negative = convert_property_cell(definition, "-1", "", decimal_comma=False)
    assert negative.value is None
    assert "at least 0" in _messages(negative)[0]


def test_boolean_values_and_message() -> None:
    definition = _definition("boolean")
    for raw in ("yes", "YES", "true", "True", "1"):
        assert convert_property_cell(definition, raw, "", decimal_comma=False).value is True
    for raw in ("no", "NO", "false", "False", "0"):
        assert convert_property_cell(definition, raw, "", decimal_comma=False).value is False
    bad = convert_property_cell(definition, "maybe", "", decimal_comma=False)
    assert bad.value is None
    assert _messages(bad) == ["“maybe” is not a yes or no value. Use yes/no, true/false or 1/0."]


def test_date_values_and_slash_message() -> None:
    definition = _definition("date")
    assert convert_property_cell(definition, "2026-12-22", "", decimal_comma=False).value == (
        "2026-12-22"
    )
    assert convert_property_cell(definition, "22.12.2026", "", decimal_comma=False).value == (
        "2026-12-22"
    )
    bad = convert_property_cell(definition, "22/12/2026", "", decimal_comma=False)
    assert bad.value is None
    assert _messages(bad) == ["“22/12/2026” is not a date. Use 2026-12-22 or 22.12.2026."]
    impossible = convert_property_cell(definition, "31.02.2026", "", decimal_comma=False)
    assert impossible.value is None
    assert _messages(impossible) == ["“31.02.2026” is not a date. Use 2026-12-22 or 22.12.2026."]


def test_text_identifier_and_enum_conversion() -> None:
    text = _definition("text")
    assert convert_property_cell(text, "forged steel", "", decimal_comma=False).value == (
        "forged steel"
    )
    identifier = _definition("identifier")
    assert convert_property_cell(identifier, "ABC-123", "", decimal_comma=False).value == (
        "ABC-123"
    )
    enum = _definition("enum", display_name="Condition", schema={"enum": ["good", "poor"]})
    assert convert_property_cell(enum, "good", "", decimal_comma=False).value == "good"
    bad = convert_property_cell(enum, "broken", "", decimal_comma=False)
    assert bad.value is None
    assert _messages(bad) == [
        "“broken” is not an allowed value for “Condition”. Use one of: good, poor."
    ]


def test_price_takes_amount_and_currency_with_user_provided_basis() -> None:
    definition = _price()
    converted = convert_property_cell(definition, "12,5", "USD", decimal_comma=True)
    assert converted.value == {
        "amount": "12.5",
        "currency": "USD",
        "basis": "user_provided",
    }
    assert converted.unit is None
    lower = convert_property_cell(definition, "12.50", "pln", decimal_comma=False)
    assert lower.value == {
        "amount": "12.50",
        "currency": "PLN",
        "basis": "user_provided",
    }
    missing = convert_property_cell(definition, "12", "", decimal_comma=False)
    assert missing.value is None
    assert "needs a currency" in _messages(missing)[0]
    short = convert_property_cell(definition, "12", "US", decimal_comma=False)
    assert short.value is None
    assert "three-letter currency" in _messages(short)[0]
    negative = convert_property_cell(definition, "-1", "USD", decimal_comma=False)
    assert negative.value is None
    assert "price amount" in _messages(negative)[0]
    too_precise = convert_property_cell(definition, "1.23456", "USD", decimal_comma=False)
    assert too_precise.value is None
    assert "price amount" in _messages(too_precise)[0]


def test_unsupported_json_property_is_reported_and_not_converted() -> None:
    definition = _definition("json", key="dimensions", display_name="Dimensions")
    result = convert_property_cell(definition, "1x2", "", decimal_comma=False)
    assert result.value is None
    assert "cannot be imported" in _messages(result)[0]
    measurement = _definition("measurement")
    assert convert_property_cell(measurement, "2 kg", "", decimal_comma=False).value is None


def test_tag_and_collection_name_validation() -> None:
    assert validate_tag_name("  Red  ") == "red"
    assert validate_tag_name("x" * 161) is None
    assert validate_collection_name("  My   Shelf ") == ("My Shelf", "my shelf")
    assert validate_collection_name("x" * 241) is None


def test_long_text_values_are_rejected_with_the_exact_message() -> None:
    for value_type in ("text", "identifier", "enum"):
        definition = _definition(
            value_type, schema={"enum": ["ok"]} if value_type == "enum" else None
        )
        allowed = "a" * 2600
        if value_type == "enum":
            allowed = "ok"
        assert convert_property_cell(definition, allowed, "", decimal_comma=False).value is not None
        too_long = "a" * 2601
        result = convert_property_cell(definition, too_long, "", decimal_comma=False)
        assert result.value is None
        assert _messages(result) == [TEXT_TOO_LONG_MESSAGE]
    definition = _definition("text")
    multibyte = "ą" * 1301
    assert _messages(convert_property_cell(definition, multibyte, "", decimal_comma=False)) == [
        TEXT_TOO_LONG_MESSAGE
    ]
    expanding = "İ" * 1299
    assert len(expanding.encode("utf-8")) <= 2_600
    assert len(expanding.strip().casefold().encode("utf-8")) > 2_600
    assert _messages(convert_property_cell(definition, expanding, "", decimal_comma=False)) == [
        TEXT_TOO_LONG_MESSAGE
    ]


def test_numbers_require_exact_representable_digits() -> None:
    definition = _definition("number")
    whole = "9" * 30
    assert convert_property_cell(definition, whole, "", decimal_comma=False).value == int(whole)
    too_long = "9" * 31
    result = convert_property_cell(definition, too_long, "", decimal_comma=False)
    assert result.value is None
    assert _messages(result) == [f"“{too_long}” has more digits than Pandary can store exactly."]
    too_long_decimal = f"{too_long}.0"
    decimal_result = convert_property_cell(definition, too_long_decimal, "", decimal_comma=False)
    assert decimal_result.value is None
    assert _messages(decimal_result) == [
        f"“{too_long_decimal}” has more digits than Pandary can store exactly."
    ]
    ordinary_integral = convert_property_cell(definition, "3.00", "", decimal_comma=False)
    assert ordinary_integral.value == 3
    assert isinstance(ordinary_integral.value, int)
    exact_decimal = convert_property_cell(definition, "0.1", "", decimal_comma=False)
    assert exact_decimal.value == 0.1
    inexact_decimal = convert_property_cell(
        definition, "0.10000000000000001", "", decimal_comma=False
    )
    assert inexact_decimal.value is None
    assert _messages(inexact_decimal) == [
        "“0.10000000000000001” has more digits than Pandary can store exactly."
    ]
    huge = "1" * 5000
    huge_result = convert_property_cell(definition, huge, "", decimal_comma=False)
    assert huge_result.value is None
    message = _messages(huge_result)[0]
    assert message.startswith("“" + "1" * 80 + "…”")
    assert "has more digits than Pandary can store exactly." in message


def test_quote_cell_truncates_after_eighty_characters() -> None:
    assert quote_cell("x" * 80) == f"“{'x' * 80}”"
    assert quote_cell("x" * 81) == f"“{'x' * 80}…”"
    definition = _definition("boolean")
    result = convert_property_cell(definition, "y" * 100, "", decimal_comma=False)
    message = _messages(result)[0]
    assert "“" + "y" * 80 + "…”" in message
    assert "y" * 81 not in message
