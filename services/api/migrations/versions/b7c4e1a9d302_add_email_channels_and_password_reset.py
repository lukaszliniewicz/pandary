"""Add email notification channels and single-use password-reset mail tokens.

Revision ID: b7c4e1a9d302
Revises: e5b1c7a9d302
Create Date: 2026-12-23
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b7c4e1a9d302"
down_revision: str | Sequence[str] | None = "e5b1c7a9d302"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.alter_column(
        "notification_channels",
        "format",
        existing_type=sa.String(16),
        nullable=True,
    )
    op.alter_column(
        "notification_channels",
        "endpoint",
        existing_type=sa.Text(),
        nullable=True,
    )
    op.execute(
        "ALTER TABLE notification_channels DROP CONSTRAINT IF EXISTS notification_channel_format"
    )
    op.execute(
        "ALTER TABLE notification_channels "
        "DROP CONSTRAINT IF EXISTS ck_notification_channels_notification_channel_format"
    )
    op.create_check_constraint(
        "notification_channel_kind_format",
        "notification_channels",
        "(kind = 'webhook' AND format IN ('json', 'ntfy', 'gotify') "
        "AND endpoint IS NOT NULL) OR "
        "(kind = 'email' AND format IS NULL AND endpoint IS NULL)",
    )
    op.create_index(
        "uq_notification_channels_email_person",
        "notification_channels",
        ["workspace_id", "account_id"],
        unique=True,
        postgresql_where=sa.text("kind = 'email'"),
    )
    op.create_table(
        "password_reset_tokens",
        sa.Column(
            "account_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("accounts.id", ondelete="CASCADE"),
            primary_key=True,
        ),
        sa.Column("digest", sa.LargeBinary(), nullable=False, unique=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            nullable=False,
            server_default=sa.func.now(),
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("password_reset_tokens")
    op.drop_index(
        "uq_notification_channels_email_person",
        table_name="notification_channels",
    )
    op.execute(
        "ALTER TABLE notification_channels "
        "DROP CONSTRAINT IF EXISTS ck_notification_channels_notification_channel_kind_format"
    )
    op.execute(
        "ALTER TABLE notification_channels "
        "DROP CONSTRAINT IF EXISTS notification_channel_kind_format"
    )
    op.execute("DELETE FROM notification_channels WHERE kind = 'email'")
    op.alter_column(
        "notification_channels",
        "endpoint",
        existing_type=sa.Text(),
        nullable=False,
    )
    op.alter_column(
        "notification_channels",
        "format",
        existing_type=sa.String(16),
        nullable=False,
    )
    op.execute(
        "ALTER TABLE notification_channels "
        "DROP CONSTRAINT IF EXISTS ck_notification_channels_notification_channel_format"
    )
    op.execute(
        "ALTER TABLE notification_channels DROP CONSTRAINT IF EXISTS notification_channel_format"
    )
    op.execute(
        "ALTER TABLE notification_channels ADD CONSTRAINT notification_channel_format "
        "CHECK (format IN ('json', 'ntfy', 'gotify'))"
    )
