"""version concurrent shared-record updates

Revision ID: f31c0a9b7d42
Revises: e7a1b9c4d2f6
Create Date: 2026-08-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f31c0a9b7d42"
down_revision: str | Sequence[str] | None = "e7a1b9c4d2f6"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    for table_name in (
        "workspace_members",
        "book_works",
        "book_editions",
        "provider_connections",
        "model_endpoints",
    ):
        op.add_column(
            table_name,
            sa.Column("version", sa.Integer(), server_default=sa.text("1"), nullable=False),
        )


def downgrade() -> None:
    for table_name in (
        "model_endpoints",
        "provider_connections",
        "book_editions",
        "book_works",
        "workspace_members",
    ):
        op.drop_column(table_name, "version")
