"""add short-lived passwordless phone pairing grants

Revision ID: f6b7c8d9e012
Revises: e2a4c8d1f603
Create Date: 2026-08-22
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f6b7c8d9e012"
down_revision: str | Sequence[str] | None = "e2a4c8d1f603"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "pairing_grants",
        sa.Column("grant_digest", sa.LargeBinary(), nullable=False),
        sa.Column("account_id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.Column("issuer_session_id", sa.UUID(), nullable=False),
        sa.Column("issuer_device_id", sa.UUID(), nullable=True),
        sa.Column("installation_id", sa.UUID(), nullable=False),
        sa.Column("canonical_origin", sa.String(length=2048), nullable=False),
        sa.Column("issued_password_changed_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("issued_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("consumed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("redeemed_session_id", sa.UUID(), nullable=True),
        sa.Column("redeemed_device_id", sa.UUID(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.CheckConstraint("expires_at > issued_at", name="ck_pairing_grants_expiry_after_issued"),
        sa.CheckConstraint(
            "NOT (consumed_at IS NOT NULL AND revoked_at IS NOT NULL)",
            name="ck_pairing_grants_single_terminal_state",
        ),
        sa.ForeignKeyConstraint(["account_id"], ["accounts.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["workspace_id"], ["workspaces.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["issuer_session_id"], ["auth_sessions.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["issuer_device_id"], ["devices.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["redeemed_session_id"], ["auth_sessions.id"], ondelete="SET NULL"),
        sa.ForeignKeyConstraint(["redeemed_device_id"], ["devices.id"], ondelete="SET NULL"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("grant_digest"),
    )
    op.create_index(
        "ix_pairing_grants_expires_at",
        "pairing_grants",
        ["expires_at"],
        unique=False,
    )
    op.create_index(
        "ix_pairing_grants_workspace_id",
        "pairing_grants",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "ix_pairing_grants_issuer",
        "pairing_grants",
        ["issuer_session_id"],
        unique=False,
    )
    op.create_index(
        "ix_pairing_grants_issuer_scope",
        "pairing_grants",
        ["account_id", "workspace_id", "issuer_session_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_pairing_grants_issuer_scope", table_name="pairing_grants")
    op.drop_index("ix_pairing_grants_issuer", table_name="pairing_grants")
    op.drop_index("ix_pairing_grants_workspace_id", table_name="pairing_grants")
    op.drop_index("ix_pairing_grants_expires_at", table_name="pairing_grants")
    op.drop_table("pairing_grants")
