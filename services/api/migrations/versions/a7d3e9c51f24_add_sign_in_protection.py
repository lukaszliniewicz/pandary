"""add sign-in protection state

Revision ID: a7d3e9c51f24
Revises: 6c4e1a9d7b35
Create Date: 2026-12-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a7d3e9c51f24"
down_revision: str | Sequence[str] | None = "6c4e1a9d7b35"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Stale failure windows are pruned by age, so the start time needs an index.
    op.create_index(
        op.f("ix_authentication_throttles_window_started_at"),
        "authentication_throttles",
        ["window_started_at"],
    )
    op.create_table(
        "spent_verifications",
        sa.Column("token_digest", sa.LargeBinary(), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("token_digest"),
    )
    op.create_index(
        op.f("ix_spent_verifications_expires_at"),
        "spent_verifications",
        ["expires_at"],
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_spent_verifications_expires_at"), table_name="spent_verifications")
    op.drop_table("spent_verifications")
    op.drop_index(
        op.f("ix_authentication_throttles_window_started_at"),
        table_name="authentication_throttles",
    )
