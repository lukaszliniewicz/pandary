"""Frozen, workspace-scoped contracts for model-proposed attributes."""

from __future__ import annotations

import math
import re
from copy import deepcopy
from dataclasses import dataclass
from datetime import date
from typing import Any

from jsonschema import Draft202012Validator

from pandary.db.models import AttributeDefinition
from pandary.domain.valuations import VALUATION_AMOUNT_PATTERN, is_valuation_value_schema


def snapshot_attribute_definitions(
    definitions: list[AttributeDefinition],
) -> list[dict[str, Any]]:
    """Detach the selected active revision of each key from mutable ORM state."""
    snapshots: dict[str, dict[str, Any]] = {}
    for definition in sorted(definitions, key=lambda row: row.revision, reverse=True):
        snapshots.setdefault(
            definition.stable_key,
            {
                "id": str(definition.id),
                "key": definition.stable_key,
                "revision": definition.revision,
                "value_type": definition.value_type,
                "value_schema": deepcopy(definition.value_schema),
            },
        )
    return [snapshots[key] for key in sorted(snapshots)]


def model_attribute_definitions(
    definitions: list[AttributeDefinition],
) -> list[dict[str, Any]]:
    """The snapshots a model works from. A picture shows at least one of a thing."""
    snapshots = snapshot_attribute_definitions(definitions)
    for snapshot in snapshots:
        if snapshot["key"] == "quantity" and snapshot["value_schema"].get("minimum") == 0:
            snapshot["value_schema"]["minimum"] = 1
    return snapshots


def definition_snapshot(definition: AttributeDefinition) -> dict[str, Any]:
    return snapshot_attribute_definitions([definition])[0]


def attribute_value_schema(definition: dict[str, Any]) -> dict[str, Any]:
    value_type = definition["value_type"]
    options = definition.get("value_schema") or {}
    if value_type in {"text", "identifier", "taxon", "enum"}:
        result: dict[str, Any] = {"type": "string", "pattern": r"\S"}
        if value_type == "enum" and isinstance(options.get("enum"), list) and options["enum"]:
            result["enum"] = deepcopy(options["enum"])
        return result
    if value_type == "number":
        result = {"type": "integer" if options.get("integer") is True else "number"}
        for bound in ("minimum", "maximum"):
            if isinstance(options.get(bound), int | float) and not isinstance(options[bound], bool):
                result[bound] = options[bound]
        return result
    if value_type == "boolean":
        return {"type": "boolean"}
    if value_type == "date":
        return {"type": "string", "format": "date"}
    # Historical JSON-like values accept scalar, array, and object shapes. A
    # definition may narrow that contract explicitly with a JSON Schema type.
    if isinstance(options.get("type"), str | list):
        return {
            key: deepcopy(value)
            for key, value in options.items()
            if key not in {"units", "default_unit"}
        }
    return {}


def attribute_proposals_schema(definitions: list[dict[str, Any]]) -> dict[str, Any]:
    entries: list[dict[str, Any]] = []
    for definition in definitions:
        properties: dict[str, Any] = {
            "key": {"const": definition["key"]},
            "value": attribute_value_schema(definition),
            "confidence": {"type": "number", "minimum": 0, "maximum": 1},
        }
        options = definition.get("value_schema") or {}
        if not is_valuation_value_schema(definition["key"], definition["value_type"], options):
            properties["unit"] = {"type": "string"}
            units = options.get("units")
            if isinstance(units, list):
                properties["unit"] = {"type": "string", "enum": deepcopy(units)}
        entries.append(
            {
                "type": "object",
                "properties": properties,
                "required": ["key", "value"],
                "additionalProperties": False,
            }
        )
    return {"type": "array", "maxItems": 30, "items": {"oneOf": entries} if entries else False}


@dataclass(frozen=True, slots=True)
class AttributeValueValidationContext:
    snapshot: dict[str, Any]
    schema: dict[str, Any]
    validator: Draft202012Validator
    valuation_value: bool


def prepare_attribute_value_validation(
    definition: dict[str, Any] | AttributeDefinition,
) -> AttributeValueValidationContext:
    snapshot = (
        definition_snapshot(definition)
        if isinstance(definition, AttributeDefinition)
        else definition
    )
    schema = attribute_value_schema(snapshot)
    return AttributeValueValidationContext(
        snapshot=snapshot,
        schema=schema,
        validator=Draft202012Validator(schema),
        valuation_value=is_valuation_value_schema(
            snapshot["key"], snapshot["value_type"], snapshot.get("value_schema") or {}
        ),
    )


def attribute_value_valid_prepared(
    context: AttributeValueValidationContext,
    value: Any,
    unit: str | None = None,
) -> bool:
    if value is None:
        return False
    snapshot = context.snapshot
    valuation_value = context.valuation_value
    if valuation_value:
        if unit is not None or not isinstance(value, dict):
            return False
        amount = value.get("amount")
        # Provider schemas use portable pattern hints; authoritative validation
        # must reject trailing newlines that a JSON Schema `$` anchor permits.
        if not isinstance(amount, str) or re.fullmatch(VALUATION_AMOUNT_PATTERN, amount) is None:
            return False
    if snapshot["value_type"] == "number" and isinstance(value, float) and not math.isfinite(value):
        return False
    if snapshot["value_type"] == "date":
        if not isinstance(value, str):
            return False
        try:
            if date.fromisoformat(value).isoformat() != value:
                return False
        except ValueError:
            return False
    if valuation_value and isinstance(value, dict) and "as_of" in value:
        as_of = value["as_of"]
        if not isinstance(as_of, str):
            return False
        try:
            if date.fromisoformat(as_of).isoformat() != as_of:
                return False
        except ValueError:
            return False
    if not context.validator.is_valid(value):
        return False
    units = (snapshot.get("value_schema") or {}).get("units")
    return not (unit is not None and isinstance(units, list) and unit not in units)


def attribute_value_valid(
    definition: dict[str, Any] | AttributeDefinition,
    value: Any,
    unit: str | None = None,
) -> bool:
    if value is None:
        return False
    return attribute_value_valid_prepared(
        prepare_attribute_value_validation(definition), value, unit
    )
