from __future__ import annotations

import json
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from pandary.api.metadata import _validate_attribute_value, _validate_definition_schema
from pandary.db.models import AttributeDefinition
from pandary.search.property_filters import (
    PropertyFilter,
    ResolvedPropertyFilter,
    resolve_property_filters,
    serialize_resolved_property_filters,
)


@dataclass
class _Definition:
    id: uuid.UUID
    stable_key: str
    value_type: str
    value_schema: dict[str, object] = field(default_factory=dict)
    facetable: bool = True


class _ScalarRows:
    def __init__(self, values: list[_Definition]) -> None:
        self.values = values

    def all(self) -> list[_Definition]:
        return self.values


class _TupleRows:
    def __init__(self, values: list[tuple[uuid.UUID, str]]) -> None:
        self.values = values

    def tuples(self) -> list[tuple[uuid.UUID, str]]:
        return self.values


class _DefinitionSession:
    def __init__(self, definitions: list[_Definition], kinds: list[tuple[uuid.UUID, str]]) -> None:
        self.definitions = definitions
        self.kinds = kinds

    async def scalars(self, _statement: object) -> _ScalarRows:
        return _ScalarRows(self.definitions)

    async def execute(self, _statement: object) -> _TupleRows:
        return _TupleRows(self.kinds)


def _attribute_definition(value_type: str, value_schema: dict[str, object]) -> AttributeDefinition:
    return AttributeDefinition(
        id=uuid.uuid7(),
        workspace_id=uuid.uuid7(),
        stable_key="test_property",
        revision=1,
        display_name="Test property",
        value_type=value_type,
        value_schema=value_schema,
        facetable=True,
        searchable=True,
        display_priority=0,
        search_weight=Decimal("1.0"),
        active_from=datetime.now(UTC),
        is_system=False,
    )


def test_number_schema_accepts_and_normalizes_bounded_units() -> None:
    schema: dict[str, object] = {
        "minimum": 0,
        "maximum": 10,
        "integer": True,
        "units": [" GB ", "TB"],
        "default_unit": " GB ",
    }

    _validate_definition_schema("number", schema)

    assert schema == {
        "minimum": 0,
        "maximum": 10,
        "integer": True,
        "units": ["GB", "TB"],
        "default_unit": "GB",
    }


@pytest.mark.parametrize(
    ("value_type", "schema"),
    [
        ("text", {"units": ["kg"]}),
        ("text", {"default_unit": "kg"}),
        ("number", {"default_unit": "kg"}),
        ("number", {"units": ["kg"], "default_unit": "lb"}),
        ("number", {"units": ["kg", " kg "]}),
        ("number", {"units": [""]}),
        ("number", {"units": ["x" * 41]}),
        ("number", {"units": [f"u{index}" for index in range(21)]}),
        ("number", {"units": "kg"}),
    ],
)
def test_definition_schema_rejects_invalid_unit_declarations(
    value_type: str,
    schema: dict[str, object],
) -> None:
    with pytest.raises(ValueError):
        _validate_definition_schema(value_type, schema)


def test_attribute_values_use_declared_units_finite_numbers_and_exact_dates() -> None:
    number = _attribute_definition(
        "number",
        {"units": ["GB", "TB"], "default_unit": "GB", "minimum": 0},
    )
    _validate_attribute_value(number, 1, unit="TB")

    for value, unit in [
        (float("inf"), "GB"),
        (float("nan"), "GB"),
        (Decimal("NaN"), "GB"),
        (1, "MiB"),
    ]:
        with pytest.raises(HTTPException) as error:
            _validate_attribute_value(number, value, unit=unit)
        assert error.value.status_code == 422

    day = _attribute_definition("date", {})
    _validate_attribute_value(day, "2026-10-09")
    with pytest.raises(HTTPException, match="date"):
        _validate_attribute_value(day, "20261009")

    enum = _attribute_definition("enum", {"enum": ["GB", "TB"]})
    with pytest.raises(HTTPException, match="enum"):
        _validate_attribute_value(enum, "MiB")

    legacy_text = _attribute_definition("text", {})
    _validate_attribute_value(legacy_text, "forged steel", unit="g")
    _validate_attribute_value(
        _attribute_definition("measurement", {}),
        {"width": 2, "height": 3},
    )
    _validate_attribute_value(
        _attribute_definition("interval", {}),
        {"start": "1900", "end": "1950"},
    )


def _session(*, units: list[str] | None, default_unit: str | None) -> _DefinitionSession:
    definition_id = uuid.uuid7()
    schema: dict[str, object] = {}
    if units is not None:
        schema["units"] = units
    if default_unit is not None:
        schema["default_unit"] = default_unit
    definition = _Definition(definition_id, "capacity", "number", schema)
    return _DefinitionSession([definition], [(definition_id, "item")])


@pytest.mark.asyncio
async def test_property_filter_uses_default_or_only_unit_and_serializes_it() -> None:
    items = (PropertyFilter(key="capacity", operator="eq", value=1),)

    defaulted = await resolve_property_filters(
        _session(units=["GB", "TB"], default_unit="GB"),  # type: ignore[arg-type]
        workspace_id=uuid.uuid7(),
        items=items,
    )
    assert defaulted[0].unit == "GB"

    explicit = await resolve_property_filters(
        _session(units=["GB", "TB"], default_unit="GB"),  # type: ignore[arg-type]
        workspace_id=uuid.uuid7(),
        items=(PropertyFilter(key="capacity", operator="eq", value=1, unit="TB"),),
    )
    assert explicit[0].unit == "TB"

    sole_unit = await resolve_property_filters(
        _session(units=["GB"], default_unit=None),  # type: ignore[arg-type]
        workspace_id=uuid.uuid7(),
        items=items,
    )
    assert sole_unit[0].unit == "GB"

    encoded = json.loads(serialize_resolved_property_filters(defaulted))
    assert encoded[0]["unit"] == "GB"


@pytest.mark.asyncio
async def test_property_filter_rejects_ambiguous_or_undeclared_units() -> None:
    request = (PropertyFilter(key="capacity", operator="gte", value=1),)
    with pytest.raises(HTTPException, match="requires a unit"):
        await resolve_property_filters(
            _session(units=["GB", "TB"], default_unit=None),  # type: ignore[arg-type]
            workspace_id=uuid.uuid7(),
            items=request,
        )

    with pytest.raises(HTTPException, match="does not declare unit"):
        await resolve_property_filters(
            _session(units=["GB", "TB"], default_unit="GB"),  # type: ignore[arg-type]
            workspace_id=uuid.uuid7(),
            items=(PropertyFilter(key="capacity", operator="eq", value=1, unit="MiB"),),
        )

    with pytest.raises(HTTPException, match="does not declare unit"):
        await resolve_property_filters(
            _session(units=None, default_unit=None),  # type: ignore[arg-type]
            workspace_id=uuid.uuid7(),
            items=(PropertyFilter(key="capacity", operator="eq", value=1, unit="GB"),),
        )


def test_property_filter_unit_is_strict_and_unitless_serialization_stays_unchanged() -> None:
    with pytest.raises(ValidationError):
        PropertyFilter(key="capacity", operator="eq", value=1, unit=5)  # type: ignore[arg-type]
    with pytest.raises(ValidationError):
        PropertyFilter(key="capacity", operator="eq", value=1, unit="  ")
    with pytest.raises(ValidationError):
        PropertyFilter(key="capacity", operator="eq", value=1, unit="u" * 41)

    item = ResolvedPropertyFilter(
        key="label",
        operator="eq",
        value="case",
        value_type="text",
        applicable_kind_keys=("item",),
    )
    assert json.loads(serialize_resolved_property_filters((item,))) == [
        {
            "key": "label",
            "operator": "eq",
            "value": "case",
            "value_type": "text",
            "applicable_kind_keys": ["item"],
        }
    ]
