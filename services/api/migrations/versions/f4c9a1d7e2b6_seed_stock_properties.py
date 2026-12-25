"""Seed the properties of things kept in stock, and let a quantity be 0.

Revision ID: f4c9a1d7e2b6
Revises: d2a6f8c1b3e7

Workspaces that already hold any revision of a stable key keep it untouched, so
an administrator's own property of that key is never replaced. The definitions
and identity formula are frozen here; historical revisions must not import
mutable application defaults. Only the ready-made Quantity gets the new minimum; one
whose rules somebody changed stays as it is. The downgrade deliberately retains the
definitions, their links and the minimum because values may depend on them after upgrade.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f4c9a1d7e2b6"
down_revision: str | Sequence[str] | None = "d2a6f8c1b3e7"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KIND_KEYS = ("item",)
VALUE_SCHEMA = {"minimum": 1, "maximum": 1_000_000, "integer": True}
PROPERTIES = (
    ("minimum_quantity", "Keep at least", 38),
    ("to_buy", "To buy", 37),
)


def _definition_id(workspace_id: uuid.UUID, stable_key: str) -> uuid.UUID:
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"pandary:stock-property:{workspace_id}:{stable_key}:revision:1",
    )


def upgrade() -> None:
    connection = op.get_bind()
    taken = {
        (row.workspace_id, row.stable_key)
        for row in connection.execute(
            sa.text(
                """
                SELECT DISTINCT workspace_id, stable_key
                FROM attribute_definitions
                WHERE stable_key = ANY(:stable_keys)
                """
            ),
            {"stable_keys": [stable_key for stable_key, *_rest in PROPERTIES]},
        )
    }
    workspace_ids = (
        connection.execute(sa.text("SELECT id FROM workspaces ORDER BY id")).scalars().all()
    )
    for workspace_id in workspace_ids:
        for stable_key, display_name, display_priority in PROPERTIES:
            if (workspace_id, stable_key) in taken:
                continue
            definition_id = _definition_id(workspace_id, stable_key)
            connection.execute(
                sa.text(
                    """
                    INSERT INTO attribute_definitions (
                        id, workspace_id, stable_key, revision, display_name, value_type,
                        value_schema, facetable, searchable, display_priority, is_system
                    ) VALUES (
                        :id, :workspace_id, :stable_key, 1, :display_name, 'number',
                        CAST(:value_schema AS jsonb), true, true, :display_priority, true
                    )
                    """
                ),
                {
                    "id": definition_id,
                    "workspace_id": workspace_id,
                    "stable_key": stable_key,
                    "display_name": display_name,
                    "value_schema": json.dumps(VALUE_SCHEMA),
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
                    """
                ),
                {
                    "workspace_id": workspace_id,
                    "definition_id": definition_id,
                    "kind_keys": list(KIND_KEYS),
                },
            )
    connection.execute(
        sa.text(
            """
            UPDATE attribute_definitions
            SET value_schema = jsonb_set(value_schema, '{minimum}', '0'::jsonb)
            WHERE stable_key = 'quantity'
              AND value_type = 'number'
              -- Saving a definition in the settings drops the marker, whatever was edited.
              AND value_schema - 'pandary_default'
                  = '{"minimum": 1, "maximum": 1000000, "integer": true}'::jsonb
            """
        )
    )


def downgrade() -> None:
    # The definitions, links and any values can outlive this release; keeping them is
    # additive-safe.
    pass
