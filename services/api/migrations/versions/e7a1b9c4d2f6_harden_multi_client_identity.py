"""harden multi-client identity and rotating mobile sessions

Revision ID: e7a1b9c4d2f6
Revises: c2d4510c9f42
Create Date: 2026-08-04
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "e7a1b9c4d2f6"
down_revision: str | Sequence[str] | None = "c2d4510c9f42"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "accounts",
        sa.Column(
            "password_changed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
    )

    op.create_table(
        "authentication_throttles",
        sa.Column("scope_key", sa.LargeBinary(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("failure_count", sa.Integer(), nullable=False),
        sa.Column("window_started_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("blocked_until", sa.DateTime(timezone=True), nullable=True),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name="pk_authentication_throttles"),
        sa.UniqueConstraint("scope_key", name="uq_authentication_throttles_scope_key"),
    )
    op.create_index(
        "ix_authentication_throttles_blocked",
        "authentication_throttles",
        ["blocked_until"],
        unique=False,
    )
    op.add_column(
        "accounts",
        sa.Column("must_change_password", sa.Boolean(), server_default="false", nullable=False),
    )

    op.execute(
        "UPDATE workspace_members SET role = 'member' "
        "WHERE role NOT IN ('owner', 'admin', 'member')"
    )
    op.create_check_constraint(
        "ck_workspace_members_workspace_member_role",
        "workspace_members",
        "role IN ('owner', 'admin', 'member')",
    )
    op.add_column("workspace_members", sa.Column("invited_by_account_id", sa.UUID(), nullable=True))
    op.add_column(
        "workspace_members", sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.create_foreign_key(
        "fk_workspace_members_invited_by_account_id_accounts",
        "workspace_members",
        "accounts",
        ["invited_by_account_id"],
        ["id"],
        ondelete="SET NULL",
    )

    op.add_column("devices", sa.Column("api_version", sa.String(length=32), nullable=True))

    op.add_column(
        "auth_sessions",
        sa.Column("client_kind", sa.String(length=16), server_default="web", nullable=False),
    )
    op.add_column(
        "auth_sessions",
        sa.Column("refresh_expires_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.add_column(
        "auth_sessions",
        sa.Column("refresh_rotated_at", sa.DateTime(timezone=True), nullable=True),
    )
    op.create_check_constraint(
        "ck_auth_sessions_auth_session_client_kind",
        "auth_sessions",
        "client_kind IN ('web', 'mobile')",
    )
    op.create_index(
        "ix_auth_sessions_refresh_expires",
        "auth_sessions",
        ["refresh_expires_at"],
        unique=False,
    )

    op.create_table(
        "retired_refresh_tokens",
        sa.Column("session_id", sa.UUID(), nullable=False),
        sa.Column("token_hash", sa.LargeBinary(), nullable=False),
        sa.Column(
            "retired_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("id", sa.UUID(), nullable=False),
        sa.Column("workspace_id", sa.UUID(), nullable=False),
        sa.ForeignKeyConstraint(
            ["session_id"],
            ["auth_sessions.id"],
            name="fk_retired_refresh_tokens_session_id_auth_sessions",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["workspace_id"],
            ["workspaces.id"],
            name="fk_retired_refresh_tokens_workspace_id_workspaces",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name="pk_retired_refresh_tokens"),
        sa.UniqueConstraint("token_hash", name="uq_retired_refresh_tokens_token_hash"),
    )
    op.create_index(
        "ix_retired_refresh_tokens_workspace_id",
        "retired_refresh_tokens",
        ["workspace_id"],
        unique=False,
    )
    op.create_index(
        "ix_retired_refresh_tokens_session",
        "retired_refresh_tokens",
        ["session_id"],
        unique=False,
    )
    op.create_index(
        "ix_retired_refresh_tokens_expires",
        "retired_refresh_tokens",
        ["expires_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_retired_refresh_tokens_expires", table_name="retired_refresh_tokens")
    op.drop_index("ix_retired_refresh_tokens_session", table_name="retired_refresh_tokens")
    op.drop_index("ix_retired_refresh_tokens_workspace_id", table_name="retired_refresh_tokens")
    op.drop_table("retired_refresh_tokens")

    op.drop_index(
        "ix_authentication_throttles_blocked",
        table_name="authentication_throttles",
    )
    op.drop_table("authentication_throttles")

    op.drop_index("ix_auth_sessions_refresh_expires", table_name="auth_sessions")
    op.drop_constraint("ck_auth_sessions_auth_session_client_kind", "auth_sessions", type_="check")
    op.drop_column("auth_sessions", "refresh_rotated_at")
    op.drop_column("auth_sessions", "refresh_expires_at")
    op.drop_column("auth_sessions", "client_kind")

    op.drop_column("devices", "api_version")

    op.drop_constraint(
        "fk_workspace_members_invited_by_account_id_accounts",
        "workspace_members",
        type_="foreignkey",
    )
    op.drop_column("workspace_members", "revoked_at")
    op.drop_column("workspace_members", "invited_by_account_id")
    op.drop_constraint(
        "ck_workspace_members_workspace_member_role", "workspace_members", type_="check"
    )

    op.drop_column("accounts", "must_change_password")
    op.drop_column("accounts", "password_changed_at")
