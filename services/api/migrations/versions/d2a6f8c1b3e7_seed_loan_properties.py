"""Seed the properties a loan is recorded in: lent to, lent on and due back.

Revision ID: d2a6f8c1b3e7
Revises: b1e4d7a2c905

Workspaces that already hold any revision of a stable key keep it untouched, so
an administrator's own property of that key is never replaced. The definitions
and identity formula are frozen here; historical revisions must not import
mutable application defaults. The downgrade deliberately retains the definitions
and their links because values may depend on them after upgrade.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d2a6f8c1b3e7"
down_revision: str | Sequence[str] | None = "b1e4d7a2c905"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

KIND_KEYS = ("item", "book", "document", "box")
PROPERTIES = (
    ("lent_to", "Lent to", "text", 41),
    ("lent_on", "Lent on", "date", 40),
    ("due_back", "Due back", "date", 39),
)


def _definition_id(workspace_id: uuid.UUID, stable_key: str) -> uuid.UUID:
    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"pandary:loan-property:{workspace_id}:{stable_key}:revision:1",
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
        for stable_key, display_name, value_type, display_priority in PROPERTIES:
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
                        :id, :workspace_id, :stable_key, 1, :display_name, :value_type,
                        '{}'::jsonb, true, true, :display_priority, true
                    )
                    """
                ),
                {
                    "id": definition_id,
                    "workspace_id": workspace_id,
                    "stable_key": stable_key,
                    "display_name": display_name,
                    "value_type": value_type,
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


def downgrade() -> None:
    # The definitions, links and any values can outlive this release; keeping them is
    # additive-safe.
    pass
