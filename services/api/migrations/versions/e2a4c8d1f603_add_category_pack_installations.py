"""add explicit category pack installation ledger

Revision ID: e2a4c8d1f603
Revises: d7c3e1a9b504
Create Date: 2026-08-21
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e2a4c8d1f603"
down_revision: str | Sequence[str] | None = "d7c3e1a9b504"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "category_pack_installations",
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
        sa.Column("pack_key", sa.String(length=80), nullable=False),
        sa.Column("manifest_revision", sa.String(length=80), nullable=False),
        sa.Column("manifest_digest", sa.String(length=64), nullable=False),
        sa.Column("ledger_revision", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "installed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("last_account_id", sa.UUID(), nullable=True),
        sa.Column("last_operation_id", sa.UUID(), nullable=True),
        sa.CheckConstraint("ledger_revision > 0", name="category_pack_positive_ledger_revision"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["last_account_id"], ["accounts.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("workspace_id", "pack_key"),
    )
    op.create_index(
        "ix_category_pack_installations_workspace_id",
        "category_pack_installations",
        ["workspace_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(
        "ix_category_pack_installations_workspace_id", table_name="category_pack_installations"
    )
    op.drop_table("category_pack_installations")
