"""Seed a filterable purchase-date property beside the money properties.

Revision ID: 6c4e1a9d7b35
Revises: f2b7c9d4e610

Workspaces that already hold any revision of ``purchase_date`` keep it untouched,
so an administrator's own property of that key is never replaced. The identity
formula is frozen here; historical revisions must not import mutable application
defaults. The downgrade deliberately retains the definition and its links because
values may depend on them after upgrade.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "6c4e1a9d7b35"
down_revision: str | Sequence[str] | None = "f2b7c9d4e610"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

STABLE_KEY = "purchase_date"
DISPLAY_NAME = "Purchase date"
DISPLAY_PRIORITY = 46
APPLICABLE_KIND_KEYS = ("item", "book", "document")


def _definition_id(workspace_id: uuid.UUID) -> uuid.UUID:
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"pandary:valuation-property:{workspace_id}:{STABLE_KEY}:revision:1",
    )


def upgrade() -> None:
    connection = op.get_bind()
    workspace_ids = (
        connection.execute(
            sa.text(
                """
                SELECT w.id
                FROM workspaces w
                WHERE NOT EXISTS (
                    SELECT 1 FROM attribute_definitions d
                    WHERE d.workspace_id = w.id AND d.stable_key = :stable_key
                )
                ORDER BY w.id
                """
            ),
            {"stable_key": STABLE_KEY},
        )
        .scalars()
        .all()
    )
    for workspace_id in workspace_ids:
        definition_id = _definition_id(workspace_id)
        connection.execute(
            sa.text(
                """
                INSERT INTO attribute_definitions (
                    id, workspace_id, stable_key, revision, display_name, value_type,
                    value_schema, facetable, searchable, display_priority, is_system
                ) VALUES (
                    :id, :workspace_id, :stable_key, 1, :display_name, 'date',
                    '{}'::jsonb, true, true, :display_priority, true
                ) ON CONFLICT (workspace_id, stable_key, revision) DO NOTHING
                """
            ),
            {
                "id": definition_id,
                "workspace_id": workspace_id,
                "stable_key": STABLE_KEY,
                "display_name": DISPLAY_NAME,
                "display_priority": DISPLAY_PRIORITY,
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
    # The definition, its links and any values can outlive this release; keeping them is
    # additive-safe.
    pass
