"""Seed strict purchase-price and resale-value properties.

Revision ID: d8a012b5e437
Revises: c7f901e4d326

This migration freezes its property schemas locally; historical revisions must not
import mutable application defaults. The downgrade deliberately retains seeded
definitions and links because values may depend on them after upgrade.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d8a012b5e437"
down_revision: str | Sequence[str] | None = "c7f901e4d326"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

VALUATION_PROPERTIES = (
    ("purchase_price", "Purchase price", ("user_provided", "evidence"), 45),
    ("resale_value", "Resale value", ("user_provided", "evidence", "estimate"), 44),
)
APPLICABLE_KIND_KEYS = ("item", "book", "document")
AMOUNT_PATTERN = r"^(0|[1-9][0-9]{0,11})(\.[0-9]{1,4})?$"
CURRENCY_PATTERN = r"^[A-Z]{3}$"


def _definition_id(workspace_id: uuid.UUID, stable_key: str) -> uuid.UUID:
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"pandary:valuation-property:{workspace_id}:{stable_key}:revision:1",
    )


def _value_schema(basis_values: tuple[str, ...]) -> dict[str, object]:
    return {
        "type": "object",
        "properties": {
            "amount": {
                "type": "string",
                "pattern": AMOUNT_PATTERN,
                "maxLength": 17,
            },
            "currency": {
                "type": "string",
                "pattern": CURRENCY_PATTERN,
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
        "required": ["amount", "currency", "basis"],
        "additionalProperties": False,
    }


def upgrade() -> None:
    connection = op.get_bind()
    workspace_ids = (
        connection.execute(sa.text("SELECT id FROM workspaces ORDER BY id")).scalars().all()
    )
    for workspace_id in workspace_ids:
        existing_keys = set(
            connection.execute(
                sa.text(
                    """
                    SELECT stable_key
                    FROM attribute_definitions
                    WHERE workspace_id = :workspace_id AND stable_key = ANY(:stable_keys)
                    """
                ),
                {
                    "workspace_id": workspace_id,
                    "stable_keys": [item[0] for item in VALUATION_PROPERTIES],
                },
            )
            .scalars()
            .all()
        )
        for stable_key, display_name, basis_values, display_priority in VALUATION_PROPERTIES:
            if stable_key in existing_keys:
                continue
            definition_id = _definition_id(workspace_id, stable_key)
            connection.execute(
                sa.text(
                    """
                    INSERT INTO attribute_definitions (
                        id, workspace_id, stable_key, revision, display_name, value_type,
                        value_schema, facetable, searchable, display_priority, is_system
                    ) VALUES (
                        :id, :workspace_id, :stable_key, 1, :display_name, 'json',
                        CAST(:value_schema AS jsonb), false, true, :display_priority, true
                    ) ON CONFLICT (workspace_id, stable_key, revision) DO NOTHING
                    """
                ),
                {
                    "id": definition_id,
                    "workspace_id": workspace_id,
                    "stable_key": stable_key,
                    "display_name": display_name,
                    "value_schema": json.dumps(_value_schema(basis_values), separators=(",", ":")),
                    "display_priority": display_priority,
                },
            )
            connection.execute(
                sa.text(
                    """
                    INSERT INTO node_kind_attributes (
                        workspace_id, node_kind_id, attribute_definition_id, required
                    )
                    SELECT :workspace_id, id, :definition_id, false
                    FROM node_kinds
                    WHERE workspace_id = :workspace_id
                      AND stable_key = ANY(:kind_keys)
                      AND archived_at IS NULL
                    ON CONFLICT (workspace_id, node_kind_id, attribute_definition_id) DO NOTHING
                    """
                ),
                {
                    "workspace_id": workspace_id,
                    "definition_id": definition_id,
                    "kind_keys": list(APPLICABLE_KIND_KEYS),
                },
            )


def downgrade() -> None:
    # Definitions, links, and values can outlive this release; retaining them is additive-safe.
    pass
