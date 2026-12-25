"""Built-in valuation property schemas used by inventory definitions."""

from __future__ import annotations

import uuid
from copy import deepcopy
from typing import Any

VALUATION_APPLICABLE_KIND_KEYS = ("item", "book", "document")
VALUATION_AMOUNT_PATTERN = r"^(0|[1-9][0-9]{0,11})(\.[0-9]{1,4})?$"
VALUATION_CURRENCY_PATTERN = r"^[A-Z]{3}$"
VALUATION_REQUIRED_FIELDS = ("amount", "currency", "basis")

VALUATION_PROPERTY_DEFINITIONS = (
    ("purchase_price", "Purchase price", ("user_provided", "evidence"), 45),
    ("resale_value", "Resale value", ("user_provided", "evidence", "estimate"), 44),
)

# A plain ISO date beside the money properties. It records when the object was
# bought, whether or not a price is known, and can be filtered by range.
PURCHASE_DATE_PROPERTY = ("purchase_date", "Purchase date", 46)


def valuation_property_value_schema(stable_key: str) -> dict[str, Any]:
    """Return the immutable-by-convention JSON Schema for a built-in money value."""
    basis_values = next(
        (
            values
            for key, _name, values, _priority in VALUATION_PROPERTY_DEFINITIONS
            if key == stable_key
        ),
        None,
    )
    if basis_values is None:
        raise ValueError(f"Unknown valuation property: {stable_key}")
    return {
        "type": "object",
        "properties": {
            "amount": {
                "type": "string",
                "pattern": VALUATION_AMOUNT_PATTERN,
                "maxLength": 17,
            },
            "currency": {
                "type": "string",
                "pattern": VALUATION_CURRENCY_PATTERN,
                "minLength": 3,
                "maxLength": 3,
            },
            "basis": {"type": "string", "enum": list(basis_values)},
            "as_of": {
                "type": "string",
                "pattern": r"^[0-9]{4}-[0-9]{2}-[0-9]{2}$",
                "format": "date",
            },
            "notes": {"type": "string", "maxLength": 1000},
        },
        "required": list(VALUATION_REQUIRED_FIELDS),
        "additionalProperties": False,
    }


def valuation_property_definition_id(
    workspace_id: uuid.UUID, stable_key: str, revision: int = 1
) -> uuid.UUID:
    """Return a deterministic ID tied to a workspace, valuation key, and revision."""
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"pandary:valuation-property:{workspace_id}:{stable_key}:revision:{revision}",
    )


def is_valuation_value_schema(
    stable_key: str, value_type: str, value_schema: dict[str, Any]
) -> bool:
    """Recognize the money object contract without classifying other JSON shapes."""
    if (
        stable_key not in {"purchase_price", "resale_value"}
        or value_type != "json"
        or value_schema.get("type") != "object"
    ):
        return False
    required = value_schema.get("required")
    properties = value_schema.get("properties")
    if (
        not isinstance(required, list)
        or any(not isinstance(field, str) for field in required)
        or not set(VALUATION_REQUIRED_FIELDS).issubset(required)
        or not isinstance(properties, dict)
    ):
        return False
    amount = properties.get("amount")
    currency = properties.get("currency")
    return (
        isinstance(amount, dict)
        and amount.get("type") == "string"
        and isinstance(currency, dict)
        and currency.get("type") == "string"
    )


def copy_valuation_property_value_schema(stable_key: str) -> dict[str, Any]:
    """Return a detached schema when passing defaults into mutable ORM state."""
    return deepcopy(valuation_property_value_schema(stable_key))
