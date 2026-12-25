"""Attribute definition resolution and value validation shared by every writer.

The REST routes render an exact definition revision before a mutation and pin it;
the catalogue command layer addresses properties by stable key only.  Both take the
same per-key advisory lock so a successor revision or an archetype reassignment
cannot race a value edit.
"""

from __future__ import annotations

import math
import uuid
from datetime import date
from decimal import Decimal
from typing import Any

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import AttributeDefinition, NodeKindAttribute
from pandary.domain.commands import CommandError
from pandary.processing.attribute_contracts import (
    AttributeValueValidationContext,
    attribute_value_valid,
    attribute_value_valid_prepared,
)

MAX_PROPERTY_TEXT_BYTES = 2_600
TEXT_TOO_LONG_MESSAGE = (
    "This text is too long for a property (2,600 bytes at most, about 2,500 letters). "
    "Put long text in the description."
)


def attribute_text_too_long(value: str) -> bool:
    """Whether the raw or normalized text would overflow the property text index."""

    return (
        len(value.encode("utf-8")) > MAX_PROPERTY_TEXT_BYTES
        or len(value.strip().casefold().encode("utf-8")) > MAX_PROPERTY_TEXT_BYTES
    )


async def lock_attribute_definition_key(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    stable_key: str,
) -> None:
    """Serialize value edits against lifecycle changes for one property key."""

    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 14))"),
        {"key": f"attribute-definition:{workspace_id}:{stable_key}"},
    )


async def active_attribute_definition(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    attribute_key: str,
    node_kind_id: uuid.UUID,
    expected_definition_revision: int | None = None,
) -> AttributeDefinition:
    """Return the active definition for a key that applies to this record's archetype."""

    await lock_attribute_definition_key(
        session, workspace_id=workspace_id, stable_key=attribute_key
    )
    definition = await session.scalar(
        select(AttributeDefinition)
        .where(
            AttributeDefinition.workspace_id == workspace_id,
            AttributeDefinition.stable_key == attribute_key,
            AttributeDefinition.retired_at.is_(None),
        )
        .order_by(AttributeDefinition.revision.desc())
        .limit(1)
        .with_for_update()
    )
    if definition is None:
        raise CommandError(404, f"Property not found: {attribute_key}")
    if (
        expected_definition_revision is not None
        and definition.revision != expected_definition_revision
    ):
        raise CommandError(
            409,
            f"Property {attribute_key} revision {definition.revision} differs from "
            f"the expected {expected_definition_revision}",
        )
    applicable = await session.scalar(
        select(NodeKindAttribute.node_kind_id)
        .where(
            NodeKindAttribute.workspace_id == workspace_id,
            NodeKindAttribute.attribute_definition_id == definition.id,
            NodeKindAttribute.node_kind_id == node_kind_id,
        )
        .with_for_update()
    )
    if applicable is None:
        raise CommandError(422, "Property does not apply to this record's archetype")
    return definition


def normalized_attribute_parts(
    value: Any,
) -> tuple[str | None, Decimal | None, bool | None, date | None]:
    normalized_text: str | None = None
    numeric_value: Decimal | None = None
    boolean_value: bool | None = None
    date_value: date | None = None
    if isinstance(value, bool):
        boolean_value = value
        normalized_text = "true" if value else "false"
    elif isinstance(value, int | float | Decimal):
        numeric_value = Decimal(str(value))
        normalized_text = str(value)
    elif isinstance(value, str):
        normalized_text = value.strip().casefold()
        try:
            date_value = date.fromisoformat(value)
        except ValueError:
            date_value = None
    return normalized_text, numeric_value, boolean_value, date_value


def validate_attribute_value(
    definition: AttributeDefinition,
    value: Any,
    unit: str | None = None,
    *,
    prepared: AttributeValueValidationContext | None = None,
) -> None:
    valid_number = True
    if definition.value_type == "number":
        valid_number = isinstance(value, int | float | Decimal) and not isinstance(value, bool)
        if isinstance(value, float):
            valid_number = valid_number and math.isfinite(value)
        if isinstance(value, Decimal):
            valid_number = valid_number and value.is_finite()
    valid = valid_number and (
        attribute_value_valid_prepared(prepared, value, unit)
        if prepared is not None
        else attribute_value_valid(definition, value, unit=unit)
    )
    if (
        definition.value_type in {"text", "identifier", "enum"}
        and isinstance(value, str)
        and attribute_text_too_long(value)
    ):
        raise CommandError(422, TEXT_TOO_LONG_MESSAGE)
    if definition.value_type == "number":
        if definition.value_schema.get("integer") is True:
            valid = valid and isinstance(value, int) and not isinstance(value, bool)
    elif definition.value_type == "date" and isinstance(value, str):
        try:
            valid = valid and date.fromisoformat(value).isoformat() == value
        except ValueError:
            valid = False
    if not valid:
        raise CommandError(422, f"Value does not match attribute type {definition.value_type}")


def default_unit(definition: AttributeDefinition, requested: str | None) -> str | None:
    if requested is not None:
        return requested
    default = definition.value_schema.get("default_unit")
    return default if isinstance(default, str) else None


__all__ = [
    "MAX_PROPERTY_TEXT_BYTES",
    "TEXT_TOO_LONG_MESSAGE",
    "active_attribute_definition",
    "attribute_text_too_long",
    "default_unit",
    "lock_attribute_definition_key",
    "normalized_attribute_parts",
    "validate_attribute_value",
]
