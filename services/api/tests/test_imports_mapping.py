from __future__ import annotations

import uuid

import pytest

from pandary.domain.valuations import valuation_property_value_schema
from pandary.imports.mapping import parse_target, suggest_targets
from pandary.imports.workspace import PropertyInfo


def _property(
    display_name: str,
    stable_key: str,
    value_type: str = "text",
    value_schema: dict[str, object] | None = None,
) -> PropertyInfo:
    return PropertyInfo(
        id=uuid.uuid7(),
        stable_key=stable_key,
        revision=1,
        display_name=display_name,
        value_type=value_type,
        value_schema=dict(value_schema or {}),
    )


def test_suggestions_recognise_export_headers_and_synonyms() -> None:
    properties = [
        _property(
            "Purchase price",
            "purchase_price",
            "json",
            valuation_property_value_schema("purchase_price"),
        ),
        _property("Capacity", "storage_capacity", "number"),
        _property("Name", "name_prop"),
    ]
    headings = [
        "ID",
        "Code",
        "Name",
        "Kind",
        "Description",
        "Place",
        "Category",
        "Tags",
        "Collections",
        "Purchase price",
        "purchase_price",
        "Purchase price currency",
        "Capacity unit",
        "Name (name_prop)",
        "Created",
        "Updated",
        "Archived",
        "Unreviewed",
        "Title",
        "Location",
        "Notes",
        "Type",
    ]
    assert suggest_targets(headings, properties) == [
        "id",
        "code",
        "name",
        "kind",
        "description",
        "place",
        "category",
        "tags",
        "collections",
        "property:purchase_price",
        None,
        "unit:purchase_price",
        "unit:storage_capacity",
        "property:name_prop",
        None,
        None,
        None,
        None,
        None,
        None,
        None,
        None,
    ]


def test_suggestions_ignore_case_spaces_and_punctuation_and_never_repeat() -> None:
    properties = [
        _property(
            "Purchase Price",
            "purchase_price",
            "json",
            valuation_property_value_schema("purchase_price"),
        )
    ]
    headings = [
        "  C O D E! ",
        "Purchase-Price",
        "Purchase price",
        "Name",
        "Name",
        "Title",
        "Created",
    ]
    assert suggest_targets(headings, properties) == [
        "code",
        "property:purchase_price",
        None,
        "name",
        None,
        None,
        None,
    ]


def test_parenthetical_property_heading_wins_over_core_lookalike() -> None:
    properties = [_property("Name", "name_key")]
    assert suggest_targets(["Name (name_key)", "Name"], properties) == [
        "property:name_key",
        "name",
    ]


def test_parse_target_accepts_core_property_and_unit_targets() -> None:
    assert parse_target("name").canonical == "name"
    assert parse_target("property:storage_capacity").canonical == "property:storage_capacity"
    assert parse_target("unit:purchase_price").canonical == "unit:purchase_price"
    for bad in ("", "unknown", "property:", "property:Upper", "unit:has space"):
        with pytest.raises(ValueError):
            parse_target(bad)


def test_suggestions_skip_unsupported_properties_and_units_text_cannot_take() -> None:
    properties = [
        _property("Dimensions", "dimensions", "measurement"),
        _property("Summary", "summary", "text"),
        _property("Quantity", "quantity", "number"),
    ]
    headings = [
        "Dimensions",
        "Dimensions unit",
        "Summary",
        "Summary unit",
        "Quantity",
        "Quantity unit",
    ]
    assert suggest_targets(headings, properties) == [
        None,
        None,
        "property:summary",
        None,
        "property:quantity",
        "unit:quantity",
    ]
