"""Add per-person notification channels with encrypted webhook credentials.

Revision ID: d8b1f6a3c920
Revises: c9a4d7e2f618
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d8b1f6a3c920"
down_revision: str | Sequence[str] | None = "c9a4d7e2f618"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "notification_channels",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column(
            "account_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("accounts.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("kind", sa.String(16), nullable=False, server_default="webhook"),
        sa.Column("format", sa.String(16), nullable=False),
        sa.Column("display_name", sa.String(160), nullable=False),
        sa.Column("endpoint", sa.Text(), nullable=False),
        sa.Column("credential_ciphertext", sa.LargeBinary()),
        sa.Column("credential_key_version", sa.Integer()),
        sa.Column("credential_key_id", sa.String(64)),
        sa.Column("credential_envelope_version", sa.Integer()),
        sa.Column(
            "events", postgresql.JSONB(), nullable=False, server_default=sa.text("'[]'::jsonb")
        ),
        sa.Column("enabled", sa.Boolean(), nullable=False, server_default=sa.text("true")),
        sa.Column("send_hour", sa.Integer(), nullable=False, server_default="8"),
        sa.Column("time_zone", sa.String(64), nullable=False, server_default="UTC"),
        sa.Column("version", sa.Integer(), nullable=False, server_default="1"),
        sa.Column(
            "cursor", postgresql.JSONB(), nullable=False, server_default=sa.text("'{}'::jsonb")
        ),
        sa.Column("last_tested_at", sa.DateTime(timezone=True)),
        sa.Column("last_success_at", sa.DateTime(timezone=True)),
        sa.Column("last_error", sa.Text()),
        sa.Column("last_error_at", sa.DateTime(timezone=True)),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("kind IN ('webhook', 'email')", name="notification_channel_kind"),
        sa.CheckConstraint(
            "format IN ('json', 'ntfy', 'gotify')", name="notification_channel_format"
        ),
        sa.CheckConstraint("send_hour BETWEEN 0 AND 23", name="notification_channel_send_hour"),
        sa.CheckConstraint(
            "(credential_ciphertext IS NULL AND credential_key_version IS NULL "
            "AND credential_key_id IS NULL AND credential_envelope_version IS NULL) OR "
            "(credential_ciphertext IS NOT NULL AND credential_key_version IS NOT NULL "
            "AND credential_key_id IS NOT NULL AND credential_envelope_version IN (1, 2) "
            "AND credential_key_version = credential_envelope_version)",
            name="notification_channel_credential_envelope",
        ),
    )
    op.create_index(
        "ix_notification_channels_workspace_id", "notification_channels", ["workspace_id"]
    )
    op.create_index("ix_notification_channels_account_id", "notification_channels", ["account_id"])
    op.create_index(
        "ix_notification_channels_workspace_account",
        "notification_channels",
        ["workspace_id", "account_id"],
    )
    op.create_index("ix_notification_channels_enabled", "notification_channels", ["enabled"])


def downgrade() -> None:
    op.drop_index("ix_notification_channels_enabled", table_name="notification_channels")
    op.drop_index("ix_notification_channels_workspace_account", table_name="notification_channels")
    op.drop_index("ix_notification_channels_account_id", table_name="notification_channels")
    op.drop_index("ix_notification_channels_workspace_id", table_name="notification_channels")
    op.drop_table("notification_channels")
