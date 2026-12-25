"""add versioned attribute definition management

Revision ID: a2c7e9f4b610
Revises: d1e6c8a7b495
Create Date: 2026-08-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a2c7e9f4b610"
down_revision: str | Sequence[str] | None = "d1e6c8a7b495"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "attribute_definitions",
        sa.Column("is_system", sa.Boolean(), server_default="false", nullable=False),
    )
    op.execute("UPDATE attribute_definitions SET is_system = true")
    op.create_unique_constraint(
        "uq_attribute_definitions_workspace_id_id",
        "attribute_definitions",
        ["workspace_id", "id"],
    )
    op.create_table(
        "node_kind_attributes",
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("node_kind_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("attribute_definition_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("required", sa.Boolean(), server_default="false", nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "attribute_definition_id"],
            ["attribute_definitions.workspace_id", "attribute_definitions.id"],
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "node_kind_id"],
            ["node_kinds.workspace_id", "node_kinds.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("workspace_id", "node_kind_id", "attribute_definition_id"),
    )
    op.create_index(
        "ix_node_kind_attributes_workspace_id",
        "node_kind_attributes",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "ix_node_kind_attributes_definition",
        "node_kind_attributes",
        ["attribute_definition_id"],
        unique=False,
    )
    # Preserve the historical contract: every seeded definition was offered for every
    # active archetype. New definitions must declare their applicability explicitly.
    op.execute(
        """
        INSERT INTO node_kind_attributes (
            workspace_id, node_kind_id, attribute_definition_id, required
        )
        SELECT definition.workspace_id, kind.id, definition.id, false
        FROM attribute_definitions AS definition
        JOIN node_kinds AS kind
          ON kind.workspace_id = definition.workspace_id
        WHERE definition.retired_at IS NULL AND kind.archived_at IS NULL
        """
    )


def downgrade() -> None:
    op.drop_index(
        "ix_node_kind_attributes_workspace_id",
        table_name="node_kind_attributes",
    )
    op.drop_index(
        "ix_node_kind_attributes_definition",
        table_name="node_kind_attributes",
    )
    op.drop_table("node_kind_attributes")
    op.drop_constraint(
        "uq_attribute_definitions_workspace_id_id",
        "attribute_definitions",
        type_="unique",
    )
    op.drop_column("attribute_definitions", "is_system")
