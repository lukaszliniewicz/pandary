"""Seed due-date properties for warranty, expiry and service intervals.

Revision ID: b3d4e6f8a1c2
Revises: a7c3e1f9b204

Workspaces that already hold any revision of a stable key keep it untouched, so
an administrator's own property of that key is never replaced. The definitions,
schemas and identity formula are frozen here; historical revisions must not
import mutable application defaults. The downgrade deliberately retains the
definitions and their links because values may depend on them after upgrade.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b3d4e6f8a1c2"
down_revision: str | Sequence[str] | None = "a7c3e1f9b204"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

PROPERTIES = (
    {
        "stable_key": "warranty_until",
        "display_name": "Warranty until",
        "value_type": "date",
        "value_schema": {},
        "applicable_kind_keys": ("item",),
        "display_priority": 45,
    },
    {
        "stable_key": "best_before",
        "display_name": "Expires or best before",
        "value_type": "date",
        "value_schema": {},
        "applicable_kind_keys": ("item", "document"),
        "display_priority": 44,
    },
    {
        "stable_key": "service_interval",
        "display_name": "Service every",
        "value_type": "number",
        "value_schema": {
            "minimum": 1,
            "maximum": 1000,
            "integer": True,
            "units": ["days", "weeks", "months", "years"],
            "default_unit": "months",
        },
        "applicable_kind_keys": ("item",),
        "display_priority": 43,
    },
    {
        "stable_key": "last_serviced",
        "display_name": "Last serviced",
        "value_type": "date",
        "value_schema": {},
        "applicable_kind_keys": ("item",),
        "display_priority": 42,
    },
)


def _definition_id(workspace_id: uuid.UUID, stable_key: str) -> uuid.UUID:
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"pandary:due-date-property:{workspace_id}:{stable_key}:revision:1",
    )


def upgrade() -> None:
    connection = op.get_bind()
    workspace_ids = (
        connection.execute(sa.text("SELECT id FROM workspaces ORDER BY id")).scalars().all()
    )
    stable_keys = [property_row["stable_key"] for property_row in PROPERTIES]
    for workspace_id in workspace_ids:
        existing_keys = set(
            connection.execute(
                sa.text(
                    """
                    SELECT stable_key
                    FROM attribute_definitions
                    WHERE workspace_id = :workspace_id
                      AND stable_key = ANY(:stable_keys)
                    """
                ),
                {"workspace_id": workspace_id, "stable_keys": stable_keys},
            )
            .scalars()
            .all()
        )
        for property_row in PROPERTIES:
            stable_key = property_row["stable_key"]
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
                        :id, :workspace_id, :stable_key, 1, :display_name, :value_type,
                        CAST(:value_schema AS jsonb), true, true, :display_priority, true
                    ) ON CONFLICT (workspace_id, stable_key, revision) DO NOTHING
                    """
                ),
                {
                    "id": definition_id,
                    "workspace_id": workspace_id,
                    "stable_key": stable_key,
                    "display_name": property_row["display_name"],
                    "value_type": property_row["value_type"],
                    "value_schema": json.dumps(property_row["value_schema"]),
                    "display_priority": property_row["display_priority"],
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
                    "kind_keys": list(property_row["applicable_kind_keys"]),
                },
            )


def downgrade() -> None:
    # The definitions, links and any values can outlive this release; keeping them is
    # additive-safe.
    pass
