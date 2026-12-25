"""add workspace node-kind provenance and optimistic lifecycle controls

Revision ID: c5e3f2a9b618
Revises: b4c9e7f1a204
Create Date: 2026-08-12
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c5e3f2a9b618"
down_revision: str | Sequence[str] | None = "b4c9e7f1a204"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


# These are a migration boundary, not an import from bootstrap: upgrades must classify
# historic records according to the exact seed catalogue they were created with.
_BOOTSTRAP_KEYS = (
    "place",
    "room",
    "shelf",
    "cabinet",
    "drawer",
    "box",
    "item",
    "book",
)


def upgrade() -> None:
    op.add_column(
        "node_kinds",
        sa.Column("is_system", sa.Boolean(), server_default="false", nullable=False),
    )
    op.add_column(
        "node_kinds",
        sa.Column("version", sa.Integer(), server_default="1", nullable=False),
    )
    canonical_keys = ", ".join(f"'{key}'" for key in _BOOTSTRAP_KEYS)
    op.execute(f"UPDATE node_kinds SET is_system = true WHERE stable_key IN ({canonical_keys})")
    op.create_check_constraint("node_kind_positive_version", "node_kinds", "version > 0")


def downgrade() -> None:
    op.drop_constraint("node_kind_positive_version", "node_kinds", type_="check")
    op.drop_column("node_kinds", "version")
    op.drop_column("node_kinds", "is_system")
