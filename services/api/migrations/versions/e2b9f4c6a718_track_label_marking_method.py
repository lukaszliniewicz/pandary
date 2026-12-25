"""Track the physical marking method and version of a label.

A successful print job does not necessarily mean that the label presently
attached to an item is printed: it may instead be handwritten, replaced or
not yet applied. This field is intentionally independent from print jobs and
the immutable label identity.
"""

from __future__ import annotations

import sqlalchemy as sa
from alembic import op

revision = "e2b9f4c6a718"
down_revision = "d8a012b5e437"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column(
        "labels",
        sa.Column(
            "marking_method",
            sa.String(length=16),
            nullable=False,
            server_default="unrecorded",
        ),
    )
    op.add_column(
        "labels",
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
    )
    op.create_check_constraint(
        "label_marking_method",
        "labels",
        "marking_method IN ('unrecorded', 'printed', 'handwritten')",
    )


def downgrade() -> None:
    op.drop_constraint("label_marking_method", "labels", type_="check")
    op.drop_column("labels", "version")
    op.drop_column("labels", "marking_method")
