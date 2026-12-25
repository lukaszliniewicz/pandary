"""add installation-bound bootstrap capability history

Revision ID: b4c9e7f1a204
Revises: a91e2c7b4d06
Create Date: 2026-08-10
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b4c9e7f1a204"
down_revision: str | Sequence[str] | None = "a91e2c7b4d06"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "bootstrap_capabilities",
        sa.Column("token_digest", sa.LargeBinary(), nullable=False),
        sa.Column("token_required", sa.Boolean(), server_default="true", nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("installation_id", sa.UUID(), nullable=False),
        sa.Column("canonical_origin", sa.String(length=2048), nullable=False),
        sa.Column("consumed_by_account_id", sa.UUID(), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.CheckConstraint(
            "expires_at > issued_at",
            name="ck_bootstrap_capabilities_bootstrap_capability_expiry_after_issued",
        ),
        sa.CheckConstraint(
            "NOT (consumed_at IS NOT NULL AND revoked_at IS NOT NULL)",
            name="ck_bootstrap_capabilities_bootstrap_capability_single_terminal_state",
        ),
        sa.ForeignKeyConstraint(
            ["consumed_by_account_id"],
            ["accounts.id"],
            name="fk_bootstrap_capabilities_consumed_by_account_id_accounts",
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_bootstrap_capabilities"),
        sa.UniqueConstraint("token_digest", name="uq_bootstrap_capabilities_token_digest"),
    )
    op.create_index(
        "ix_bootstrap_capabilities_installation_origin",
        "bootstrap_capabilities",
        ["installation_id", "canonical_origin"],
        unique=False,
    )
    op.create_index(
        "ix_bootstrap_capabilities_expires_at",
        "bootstrap_capabilities",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_bootstrap_capabilities_expires_at", table_name="bootstrap_capabilities")
    op.drop_index(
        "ix_bootstrap_capabilities_installation_origin",
        table_name="bootstrap_capabilities",
    )
    op.drop_table("bootstrap_capabilities")
