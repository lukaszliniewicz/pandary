"""Add bounded integration credentials and authorization requests.

Revision ID: f4c8d1e7a203
Revises: e3b7c2a4d901
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f4c8d1e7a203"
down_revision: str | Sequence[str] | None = "e3b7c2a4d901"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# The historical e7a1b9c4d2f6 revision supplied a convention-expanded name to
# create_check_constraint, so Alembic prefixed it again. These are physical
# PostgreSQL constraint names; op.f prevents another naming-convention pass.
_OLD_CLIENT_KIND_CHECK = "ck_auth_sessions_ck_auth_sessions_auth_session_client_kind"
_NEW_CLIENT_KIND_CHECK = "ck_auth_sessions_auth_session_client_kind"
_INTEGRATION_NO_REFRESH_CHECK = "ck_auth_sessions_auth_session_integration_no_refresh"


def upgrade() -> None:
    op.drop_constraint(op.f(_OLD_CLIENT_KIND_CHECK), "auth_sessions", type_="check")
    op.create_check_constraint(
        op.f(_NEW_CLIENT_KIND_CHECK),
        "auth_sessions",
        "client_kind IN ('web', 'mobile', 'integration')",
    )
    op.create_check_constraint(
        op.f(_INTEGRATION_NO_REFRESH_CHECK),
        "auth_sessions",
        "client_kind <> 'integration' OR "
        "(device_id IS NULL AND refresh_token_hash IS NULL "
        "AND refresh_expires_at IS NULL AND refresh_rotated_at IS NULL)",
    )
    op.create_table(
        "integration_tokens",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column(
            "session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("auth_sessions.id", ondelete="CASCADE"),
            nullable=False,
            unique=True,
        ),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("scopes", postgresql.JSONB(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.Column(
            "updated_at", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()
        ),
        sa.CheckConstraint("char_length(name) > 0", name="integration_token_name"),
    )
    op.create_table(
        "integration_authorizations",
        sa.Column("id", postgresql.UUID(as_uuid=True), primary_key=True),
        sa.Column("candidate_token_hash", sa.LargeBinary(), nullable=False, unique=True),
        sa.Column("user_code_digest", sa.LargeBinary(), nullable=False, unique=True),
        sa.Column("source_digest", sa.LargeBinary(), nullable=False),
        sa.Column("name", sa.String(160), nullable=False),
        sa.Column("scopes", postgresql.JSONB(), nullable=False),
        sa.Column("expiry_days", sa.Integer(), nullable=False),
        sa.Column("workspace_slug", sa.String(80)),
        sa.Column("canonical_origin", sa.String(2048), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("expires_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("last_polled_at", sa.DateTime(timezone=True)),
        sa.Column("decided_at", sa.DateTime(timezone=True)),
        sa.Column(
            "decided_account_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("accounts.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "decided_workspace_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("workspaces.id", ondelete="SET NULL"),
        ),
        sa.Column(
            "approved_session_id",
            postgresql.UUID(as_uuid=True),
            sa.ForeignKey("auth_sessions.id", ondelete="SET NULL"),
        ),
        sa.Column("denied_at", sa.DateTime(timezone=True)),
    )
    op.create_index(
        "ix_integration_authorizations_expires", "integration_authorizations", ["expires_at"]
    )
    op.create_index(
        "ix_integration_authorizations_source_window",
        "integration_authorizations",
        ["source_digest", "created_at"],
    )


def downgrade() -> None:
    """Invalidate integration credentials; preserve ordinary web/mobile sessions."""
    op.drop_table("integration_authorizations")
    op.drop_table("integration_tokens")
    op.execute("DELETE FROM auth_sessions WHERE client_kind = 'integration'")
    op.drop_constraint(op.f(_INTEGRATION_NO_REFRESH_CHECK), "auth_sessions", type_="check")
    op.drop_constraint(op.f(_NEW_CLIENT_KIND_CHECK), "auth_sessions", type_="check")
    op.create_check_constraint(
        op.f(_OLD_CLIENT_KIND_CHECK), "auth_sessions", "client_kind IN ('web', 'mobile')"
    )
