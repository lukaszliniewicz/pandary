"""add immutable processing-profile decomposition policy

Revision ID: a8d4f1c6e207
Revises: d9e1b4c7a205
Create Date: 2026-08-14
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a8d4f1c6e207"
down_revision: str | Sequence[str] | None = "d9e1b4c7a205"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "processing_profile_revisions",
        sa.Column(
            "decomposition_policy",
            sa.String(length=16),
            server_default="suggest",
            nullable=False,
        ),
    )
    op.create_check_constraint(
        op.f("ck_processing_profile_revisions_processing_profile_decomposition_policy"),
        "processing_profile_revisions",
        "decomposition_policy IN ('off', 'suggest')",
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("ck_processing_profile_revisions_processing_profile_decomposition_policy"),
        "processing_profile_revisions",
        type_="check",
    )
    op.drop_column("processing_profile_revisions", "decomposition_policy")
