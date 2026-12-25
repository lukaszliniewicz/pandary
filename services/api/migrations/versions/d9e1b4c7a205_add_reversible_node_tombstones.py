"""add durable reversible node tombstones

Revision ID: d9e1b4c7a205
Revises: c6e2a9f1b704
Create Date: 2026-08-13
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d9e1b4c7a205"
down_revision: str | Sequence[str] | None = "c6e2a9f1b704"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "node_tombstones",
        sa.Column("node_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "state",
            sa.String(length=16),
            server_default="active",
            nullable=False,
        ),
        sa.Column("deleted_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deletion_version", sa.Integer(), nullable=False),
        sa.Column("purge_after", sa.DateTime(timezone=True), nullable=False),
        sa.Column("deletion_operation_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("deleted_by_account_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("restored_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("restoration_version", sa.Integer(), nullable=True),
        sa.Column("restoration_operation_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("restored_by_account_id", postgresql.UUID(as_uuid=True), nullable=True),
        sa.Column("id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column("workspace_id", postgresql.UUID(as_uuid=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "state IN ('active', 'restored')",
            name="node_tombstone_state",
        ),
        sa.CheckConstraint(
            "deletion_version > 0",
            name="node_tombstone_positive_deletion_version",
        ),
        sa.CheckConstraint(
            "restoration_version IS NULL OR restoration_version > deletion_version",
            name="node_tombstone_restoration_version_order",
        ),
        sa.CheckConstraint(
            "purge_after > deleted_at",
            name="node_tombstone_positive_grace",
        ),
        sa.CheckConstraint(
            "(state = 'active' AND restored_at IS NULL AND restoration_version IS NULL "
            "AND restoration_operation_id IS NULL AND restored_by_account_id IS NULL) OR "
            "(state = 'restored' AND restored_at IS NOT NULL AND restoration_version IS NOT NULL "
            "AND restoration_operation_id IS NOT NULL)",
            name="node_tombstone_state_fields",
        ),
        sa.ForeignKeyConstraint(
            ["deleted_by_account_id"],
            ["accounts.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["restored_by_account_id"],
            ["accounts.id"],
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace_id", "deletion_operation_id"),
        sa.UniqueConstraint("workspace_id", "restoration_operation_id"),
    )
    op.create_index(
        "ix_node_tombstones_workspace_id",
        "node_tombstones",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "ix_node_tombstones_workspace_node",
        "node_tombstones",
        ["workspace_id", "node_id"],
        unique=False,
    )
    op.create_index(
        "uq_node_tombstones_active_workspace_node",
        "node_tombstones",
        ["workspace_id", "node_id"],
        unique=True,
        postgresql_where=sa.text("state = 'active'"),
    )


def downgrade() -> None:
    op.drop_index("uq_node_tombstones_active_workspace_node", table_name="node_tombstones")
    op.drop_index("ix_node_tombstones_workspace_node", table_name="node_tombstones")
    op.drop_index("ix_node_tombstones_workspace_id", table_name="node_tombstones")
    op.drop_table("node_tombstones")
