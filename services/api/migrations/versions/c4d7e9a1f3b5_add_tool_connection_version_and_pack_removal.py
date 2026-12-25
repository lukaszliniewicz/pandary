"""add tool connection version and category pack removal provenance

Revision ID: c4d7e9a1f3b5
Revises: b3d4e6f8a1c2
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c4d7e9a1f3b5"
down_revision: str | Sequence[str] | None = "b3d4e6f8a1c2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "tool_connections",
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
    )
    op.add_column(
        "category_pack_installations",
        sa.Column("removed_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "category_pack_installations",
        sa.Column("removed_operation_id", sa.UUID(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("category_pack_installations", "removed_operation_id")
    op.drop_column("category_pack_installations", "removed_at")
    op.drop_column("tool_connections", "version")
