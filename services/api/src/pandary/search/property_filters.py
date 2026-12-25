"""Typed, workspace-scoped property filters for catalogue candidate queries."""

from __future__ import annotations

import json
import math
import re
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date
from typing import Literal

from fastapi import HTTPException, status
from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    StrictBool,
    StrictFloat,
    StrictInt,
    StrictStr,
    TypeAdapter,
    ValidationError,
    field_validator,
)
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models.catalogue import AttributeDefinition, NodeKind, NodeKindAttribute

PropertyOperator = Literal["eq", "contains", "gte", "lte"]
PropertyValue = StrictStr | StrictInt | StrictFloat | StrictBool
_PROPERTY_KEY_PATTERN = r"^[a-z0-9][a-z0-9_-]*$"


class PropertyFilter(BaseModel):
    """One strict request predicate, before workspace metadata is resolved."""

    model_config = ConfigDict(extra="forbid", strict=True, frozen=True)

    key: StrictStr = Field(min_length=1, max_length=80, pattern=_PROPERTY_KEY_PATTERN)
    operator: PropertyOperator
    value: PropertyValue
    unit: StrictStr | None = Field(default=None, min_length=1, max_length=40)

    @field_validator("value")
    @classmethod
    def validate_value(cls, value: str | int | float | bool) -> str | int | float | bool:
        if isinstance(value, str) and (len(value) > 200 or not value.strip()):
            raise ValueError("Property filter strings must be nonblank and at most 200 characters")
        if type(value) is float and not math.isfinite(value):
            raise ValueError("Property filter numbers must be finite")
        return value

    @field_validator("unit")
    @classmethod
    def validate_unit(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Property filter units must be nonblank")
        return value


_PROPERTY_FILTERS_ADAPTER = TypeAdapter(list[PropertyFilter])


@dataclass(frozen=True, slots=True)
class ResolvedPropertyFilter:
    """A validated predicate plus the current kinds where its definition applies."""

    key: str
    operator: PropertyOperator
    value: str | int | float | bool
    value_type: str
    applicable_kind_keys: tuple[str, ...]
    unit: str | None = None


@dataclass(frozen=True, slots=True)
class ResolvedPropertyDefinition:
    key: str
    value_type: str
    facetable: bool
    applicable_kind_keys: tuple[str, ...]
    units: tuple[str, ...] = ()
    default_unit: str | None = None


def _unprocessable(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=message)


def _reject_json_constant(value: str) -> None:
    raise ValueError(f"Invalid JSON numeric constant: {value}")


def validate_property_filter_items(
    items: Sequence[PropertyFilter],
) -> tuple[PropertyFilter, ...]:
    if len(items) > 12:
        raise _unprocessable("At most 12 property filters are allowed")
    seen: set[tuple[str, str]] = set()
    for item in items:
        identity = (item.key, item.operator)
        if identity in seen:
            raise _unprocessable("Duplicate property filter key and operator")
        seen.add(identity)
    return tuple(items)


def parse_property_filters(raw: str | None) -> tuple[PropertyFilter, ...]:
    """Decode the bounded query-string JSON form without coercing values."""

    if raw is None:
        return ()
    if len(raw) > 8_192:
        raise _unprocessable("property_filters must be at most 8192 characters")
    try:
        payload = json.loads(raw, parse_constant=_reject_json_constant)
        if not isinstance(payload, list):
            raise _unprocessable("property_filters must be a JSON array")
        if len(payload) > 12:
            raise _unprocessable("At most 12 property filters are allowed")
        items = _PROPERTY_FILTERS_ADAPTER.validate_python(payload, strict=True)
    except HTTPException:
        raise
    except (json.JSONDecodeError, ValueError, ValidationError) as error:
        raise _unprocessable("property_filters contains an invalid filter") from error
    return validate_property_filter_items(items)


def normalize_tag_filter(value: str | None) -> str | None:
    if value is None:
        return None
    normalized = value.strip()
    if not normalized or len(normalized) > 200:
        raise _unprocessable("tag must be nonblank and at most 200 characters")
    return normalized


def is_canonical_property_key(value: str) -> bool:
    return len(value) <= 80 and re.fullmatch(_PROPERTY_KEY_PATTERN, value) is not None


async def resolve_current_property_definitions(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    keys: Sequence[str],
) -> dict[str, ResolvedPropertyDefinition]:
    requested_keys = sorted(set(keys))
    if not requested_keys:
        return {}
    definitions = list(
        (
            await session.scalars(
                select(AttributeDefinition)
                .where(
                    AttributeDefinition.workspace_id == workspace_id,
                    AttributeDefinition.retired_at.is_(None),
                    AttributeDefinition.stable_key.in_(requested_keys),
                )
                .order_by(AttributeDefinition.stable_key, AttributeDefinition.revision.desc())
            )
        ).all()
    )
    current_by_key: dict[str, AttributeDefinition] = {}
    for definition in definitions:
        current_by_key.setdefault(definition.stable_key, definition)

    definition_ids = [definition.id for definition in current_by_key.values()]
    kind_rows = (
        await session.execute(
            select(NodeKindAttribute.attribute_definition_id, NodeKind.stable_key)
            .join(
                NodeKind,
                (NodeKind.id == NodeKindAttribute.node_kind_id)
                & (NodeKind.workspace_id == NodeKindAttribute.workspace_id),
            )
            .where(
                NodeKindAttribute.workspace_id == workspace_id,
                NodeKindAttribute.attribute_definition_id.in_(definition_ids),
                NodeKind.archived_at.is_(None),
            )
            .order_by(NodeKind.stable_key)
        )
    ).tuples()
    kinds_by_definition: dict[uuid.UUID, list[str]] = {}
    for definition_id, kind_key in kind_rows:
        kinds_by_definition.setdefault(definition_id, []).append(kind_key)

    resolved: dict[str, ResolvedPropertyDefinition] = {}
    for key, definition in current_by_key.items():
        value_schema = getattr(definition, "value_schema", {})
        declared_units = value_schema.get("units") if isinstance(value_schema, dict) else None
        units = (
            tuple(unit for unit in declared_units if isinstance(unit, str))
            if isinstance(declared_units, list)
            else ()
        )
        default_unit = value_schema.get("default_unit") if isinstance(value_schema, dict) else None
        resolved[key] = ResolvedPropertyDefinition(
            key=key,
            value_type=definition.value_type,
            facetable=definition.facetable,
            applicable_kind_keys=tuple(kinds_by_definition.get(definition.id, ())),
            units=units,
            default_unit=default_unit if isinstance(default_unit, str) else None,
        )
    return resolved


def _validate_definition_operator(item: PropertyFilter, value_type: str) -> None:
    operators = {
        "text": {"eq", "contains"},
        "identifier": {"eq", "contains"},
        "enum": {"eq", "contains"},
        "number": {"eq", "gte", "lte"},
        "boolean": {"eq"},
        "date": {"eq", "gte", "lte"},
    }
    allowed = operators.get(value_type)
    if allowed is None or item.operator not in allowed:
        raise _unprocessable(f"The {item.key!r} property does not support {item.operator!r}")

    value = item.value
    if value_type in {"text", "identifier", "enum", "date"}:
        if not isinstance(value, str):
            raise _unprocessable(f"The {item.key!r} property requires a string value")
    elif value_type == "number":
        if type(value) not in {int, float} or (type(value) is float and not math.isfinite(value)):
            raise _unprocessable(f"The {item.key!r} property requires a finite number")
    elif value_type == "boolean" and type(value) is not bool:
        raise _unprocessable(f"The {item.key!r} property requires a boolean value")

    if value_type == "date" and isinstance(value, str):
        try:
            parsed = date.fromisoformat(value)
        except ValueError as error:
            raise _unprocessable(
                f"The {item.key!r} property requires an ISO date (YYYY-MM-DD)"
            ) from error
        if parsed.isoformat() != value:
            raise _unprocessable(f"The {item.key!r} property requires an ISO date (YYYY-MM-DD)")


def definition_accepts_filter(
    definition: ResolvedPropertyDefinition | None,
    item: PropertyFilter,
) -> bool:
    """Whether current metadata lets the search accept this property filter."""

    if definition is None or not definition.facetable or not definition.applicable_kind_keys:
        return False
    try:
        _validate_definition_operator(item, definition.value_type)
    except HTTPException:
        return False
    if item.unit is not None:
        if definition.value_type != "number" or item.unit not in definition.units:
            return False
    elif (
        definition.value_type == "number"
        and definition.units
        and definition.default_unit is None
        and len(definition.units) != 1
    ):
        return False
    return True


async def resolve_property_filters(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    items: Sequence[PropertyFilter],
) -> tuple[ResolvedPropertyFilter, ...]:
    """Resolve requested stable keys against current facetable workspace definitions."""

    validated_items = validate_property_filter_items(items)
    if not validated_items:
        return ()

    definitions = await resolve_current_property_definitions(
        session,
        workspace_id=workspace_id,
        keys=[item.key for item in validated_items],
    )

    resolved: list[ResolvedPropertyFilter] = []
    for item in validated_items:
        definition = definitions.get(item.key)
        if definition is None or not definition.facetable:
            raise _unprocessable(f"The {item.key!r} property is not available for filtering")
        if not definition.applicable_kind_keys:
            raise _unprocessable(f"The {item.key!r} property is not available for filtering")
        _validate_definition_operator(item, definition.value_type)
        unit: str | None = None
        if item.unit is not None:
            if definition.value_type != "number" or item.unit not in definition.units:
                raise _unprocessable(
                    f"The {item.key!r} property does not declare unit {item.unit!r}"
                )
            unit = item.unit
        elif definition.value_type == "number" and definition.units:
            if definition.default_unit is not None:
                unit = definition.default_unit
            elif len(definition.units) == 1:
                unit = definition.units[0]
            else:
                raise _unprocessable(
                    f"The {item.key!r} property requires a unit; choose one of its declared units"
                )
        resolved.append(
            ResolvedPropertyFilter(
                key=item.key,
                operator=item.operator,
                value=item.value,
                value_type=definition.value_type,
                applicable_kind_keys=definition.applicable_kind_keys,
                unit=unit,
            )
        )
    return tuple(resolved)


def serialize_resolved_property_filters(filters: Sequence[ResolvedPropertyFilter]) -> str:
    serialized_filters = []
    for item in filters:
        serialized_filter: dict[str, object] = {
            "key": item.key,
            "operator": item.operator,
            "value": item.value,
            "value_type": item.value_type,
            "applicable_kind_keys": item.applicable_kind_keys,
        }
        if item.unit is not None:
            serialized_filter["unit"] = item.unit
        serialized_filters.append(serialized_filter)
    return json.dumps(
        serialized_filters,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
    )
