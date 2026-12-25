"""Built-in properties behind the list of due dates."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

SERVICE_INTERVAL_UNITS = ("days", "weeks", "months", "years")


@dataclass(frozen=True, slots=True)
class ReadyMadeProperty:
    """A property every workspace starts with, for the kinds it makes sense on."""

    stable_key: str
    display_name: str
    value_type: str
    value_schema: dict[str, Any]
    applicable_kind_keys: tuple[str, ...]
    display_priority: int


DUE_DATE_PROPERTY_DEFINITIONS = (
    ReadyMadeProperty(
        stable_key="warranty_until",
        display_name="Warranty until",
        value_type="date",
        value_schema={},
        applicable_kind_keys=("item",),
        display_priority=45,
    ),
    ReadyMadeProperty(
        stable_key="best_before",
        display_name="Expires or best before",
        value_type="date",
        value_schema={},
        applicable_kind_keys=("item", "document"),
        display_priority=44,
    ),
    ReadyMadeProperty(
        stable_key="service_interval",
        display_name="Service every",
        value_type="number",
        value_schema={
            "minimum": 1,
            "maximum": 1000,
            "integer": True,
            "units": list(SERVICE_INTERVAL_UNITS),
            "default_unit": "months",
        },
        applicable_kind_keys=("item",),
        display_priority=43,
    ),
    ReadyMadeProperty(
        stable_key="last_serviced",
        display_name="Last serviced",
        value_type="date",
        value_schema={},
        applicable_kind_keys=("item",),
        display_priority=42,
    ),
)


def due_date_property_definition_id(
    workspace_id: uuid.UUID, stable_key: str, revision: int = 1
) -> uuid.UUID:
    """Return a deterministic ID tied to a workspace, due-date key, and revision."""
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"pandary:due-date-property:{workspace_id}:{stable_key}:revision:{revision}",
    )
