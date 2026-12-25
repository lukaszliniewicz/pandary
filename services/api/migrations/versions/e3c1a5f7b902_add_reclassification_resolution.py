"""add durable node reclassification resolution

Revision ID: e3c1a5f7b902
Revises: f4a7c6d9e812
Create Date: 2026-08-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e3c1a5f7b902"
down_revision: str | Sequence[str] | None = "f4a7c6d9e812"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "node_reclassification_sets",
        sa.Column(
            "resolution",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default="{}",
            nullable=False,
        ),
    )


def downgrade() -> None:
    op.drop_column("node_reclassification_sets", "resolution")
