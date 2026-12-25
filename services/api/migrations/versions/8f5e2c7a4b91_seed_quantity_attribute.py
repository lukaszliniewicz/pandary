"""seed the first-class inventory quantity attribute

Revision ID: 8f5e2c7a4b91
Revises: d4a6b8297c1f
Create Date: 2026-08-03
"""

import json
import uuid
from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "8f5e2c7a4b91"
down_revision: str | Sequence[str] | None = "d4a6b8297c1f"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

QUANTITY_SCHEMA = {
    "minimum": 1,
    "maximum": 1_000_000,
    "integer": True,
    "pandary_default": "quantity_v1",
}


def upgrade() -> None:
    connection = op.get_bind()
    workspace_ids = connection.execute(sa.text("SELECT id FROM workspaces")).scalars().all()
    for workspace_id in workspace_ids:
        connection.execute(
            sa.text(
                """
                INSERT INTO attribute_definitions (
                    id, workspace_id, stable_key, revision, display_name, value_type,
                    value_schema, facetable, searchable, display_priority
                ) VALUES (
                    :id, :workspace_id, 'quantity', 1, 'Quantity', 'number',
                    CAST(:value_schema AS jsonb), true, true, 95
                )
                ON CONFLICT (workspace_id, stable_key, revision) DO NOTHING
                """
            ),
            {
                "id": uuid.uuid7(),
                "workspace_id": workspace_id,
                "value_schema": json.dumps(QUANTITY_SCHEMA, separators=(",", ":")),
            },
        )


def downgrade() -> None:
    # The definition and any recorded quantities can outlive this release; keeping
    # them is additive-safe, and deleting them would destroy user-entered values.
    pass
