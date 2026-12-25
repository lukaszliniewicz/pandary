"""add flat workspace collections and node memberships

Revision ID: d7c3e1a9b504
Revises: c8a4e2d1b609
Create Date: 2026-08-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d7c3e1a9b504"
down_revision: str | Sequence[str] | None = "c8a4e2d1b609"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "nodes",
        sa.Column(
            "collection_membership_version",
            sa.Integer(),
            nullable=False,
            server_default="1",
        ),
    )
    op.create_check_constraint(
        "node_positive_collection_membership_version",
        "nodes",
        "collection_membership_version > 0",
    )
    op.create_table(
        "collections",
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("display_name", sa.String(length=240), nullable=False),
        sa.Column("normalized_name", sa.String(length=240), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "revision > 0",
            name="ck_collections_collection_positive_revision",
        ),
        sa.CheckConstraint(
            "length(btrim(display_name)) > 0",
            name="ck_collections_collection_nonblank_display_name",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_collections_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_collections"),
        sa.UniqueConstraint(
            "workspace_id",
            "id",
            name="uq_collections_workspace_id_id",
        ),
        sa.UniqueConstraint(
            "workspace_id",
            "normalized_name",
            name="uq_collections_workspace_id_normalized_name",
        ),
    )
    op.create_index(
        "ix_collections_workspace_id",
        "collections",
        ["workspace_id"],
        unique=False,
    )
    op.create_table(
        "node_collection_memberships",
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("node_id", sa.UUID(), nullable=False),
        sa.Column("collection_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_node_collection_memberships_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            name="fk_node_collection_memberships_workspace_node",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id", "collection_id"],
            ["collections.workspace_id", "collections.id"],
            name="fk_node_collection_memberships_workspace_collection",
            ondelete="RESTRICT",
        ),
        sa.PrimaryKeyConstraint(
            "workspace_id",
            "node_id",
            "collection_id",
            name="pk_node_collection_memberships",
        ),
    )
    op.create_index(
        "ix_node_collection_memberships_workspace_id",
        "node_collection_memberships",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "ix_node_collection_memberships_collection_node",
        "node_collection_memberships",
        ["workspace_id", "collection_id", "node_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_node_collection_memberships_collection_node",
        table_name="node_collection_memberships",
    )
    op.drop_index(
        "ix_node_collection_memberships_workspace_id",
        table_name="node_collection_memberships",
    )
    op.drop_table("node_collection_memberships")
    op.drop_index("ix_collections_workspace_id", table_name="collections")
    op.drop_table("collections")
    op.drop_constraint(
        "node_positive_collection_membership_version",
        "nodes",
        type_="check",
    )
    op.drop_column("nodes", "collection_membership_version")
