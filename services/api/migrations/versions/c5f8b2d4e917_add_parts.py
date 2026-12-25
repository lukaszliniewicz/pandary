"""Let a record be a fitted part of the record it is in, and say why one was archived.

Revision ID: c5f8b2d4e917
Revises: a7e3d9b5c410
"""

from __future__ import annotations

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c5f8b2d4e917"
down_revision: str | Sequence[str] | None = "a7e3d9b5c410"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "nodes",
        sa.Column("is_part", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.add_column("nodes", sa.Column("left_as", sa.String(16), nullable=True))
    op.create_check_constraint(
        "node_part_has_parent", "nodes", "NOT is_part OR parent_id IS NOT NULL"
    )
    op.create_check_constraint(
        "node_left_as",
        "nodes",
        "left_as IS NULL OR (archived_at IS NOT NULL AND left_as IN "
        "('worn_out', 'thrown_away', 'sold', 'given_away', 'lost', 'taken_apart'))",
    )
    op.add_column(
        "containment_events",
        sa.Column("as_part", sa.Boolean(), nullable=False, server_default=sa.text("false")),
    )
    op.create_index(
        "ix_containment_events_fitted",
        "containment_events",
        ["new_parent_id"],
        postgresql_where=sa.text("as_part"),
    )


def downgrade() -> None:
    op.drop_index("ix_containment_events_fitted", table_name="containment_events")
    op.drop_column("containment_events", "as_part")
    op.drop_constraint("node_left_as", "nodes", type_="check")
    op.drop_constraint("node_part_has_parent", "nodes", type_="check")
    op.drop_column("nodes", "left_as")
    op.drop_column("nodes", "is_part")
