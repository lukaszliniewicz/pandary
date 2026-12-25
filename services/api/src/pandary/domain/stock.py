"""Built-in properties for things kept in stock: how many to keep and how many to buy."""

from __future__ import annotations

import uuid

from pandary.domain.due_dates import ReadyMadeProperty

QUANTITY_KEY = "quantity"
MINIMUM_QUANTITY_KEY = "minimum_quantity"
TO_BUY_KEY = "to_buy"
MAX_QUANTITY = 1_000_000

_WHOLE_NUMBER = {"minimum": 1, "maximum": MAX_QUANTITY, "integer": True}

STOCK_PROPERTY_DEFINITIONS = (
    ReadyMadeProperty(
        stable_key=MINIMUM_QUANTITY_KEY,
        display_name="Keep at least",
        value_type="number",
        value_schema=_WHOLE_NUMBER,
        applicable_kind_keys=("item",),
        display_priority=38,
    ),
    ReadyMadeProperty(
        stable_key=TO_BUY_KEY,
        display_name="To buy",
        value_type="number",
        value_schema=_WHOLE_NUMBER,
        applicable_kind_keys=("item",),
        display_priority=37,
    ),
)

STOCK_PROPERTY_KEYS = frozenset(item.stable_key for item in STOCK_PROPERTY_DEFINITIONS)


def stock_property_definition_id(
    workspace_id: uuid.UUID, stable_key: str, revision: int = 1
) -> uuid.UUID:
    """Return a deterministic ID tied to a workspace, stock key, and revision."""
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"pandary:stock-property:{workspace_id}:{stable_key}:revision:{revision}",
    )
