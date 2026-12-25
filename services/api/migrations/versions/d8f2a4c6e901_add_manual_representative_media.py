"""add manual representative media selection

Revision ID: d8f2a4c6e901
Revises: c7e5f1a9d204
Create Date: 2026-08-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d8f2a4c6e901"
down_revision: str | Sequence[str] | None = "c7e5f1a9d204"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("nodes", sa.Column("representative_media_id", sa.UUID(), nullable=True))
    op.create_foreign_key(
        "fk_nodes_workspace_representative_media",
        "nodes",
        "media_assets",
        ["workspace_id", "representative_media_id"],
        ["workspace_id", "id"],
        ondelete="RESTRICT",
    )


def downgrade() -> None:
    op.drop_constraint(
        "fk_nodes_workspace_representative_media",
        "nodes",
        type_="foreignkey",
    )
    op.drop_column("nodes", "representative_media_id")
