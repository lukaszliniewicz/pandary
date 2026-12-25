import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from pandary.db.base import Base, TimestampMixin, UuidPrimaryKeyMixin, WorkspaceScopedMixin


class Account(UuidPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "accounts"

    email: Mapped[str] = mapped_column(String(320), nullable=False)
    normalized_email: Mapped[str] = mapped_column(String(320), nullable=False, unique=True)
    display_name: Mapped[str | None] = mapped_column(String(160))
    password_hash: Mapped[str] = mapped_column(String(512), nullable=False)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    is_system_admin: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    last_login_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    password_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    must_change_password: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BootstrapCapability(UuidPrimaryKeyMixin, Base):
    """One installation-bound authorization capability for first-owner setup."""

    __tablename__ = "bootstrap_capabilities"
    __table_args__ = (
        CheckConstraint(
            "expires_at > issued_at",
            name="bootstrap_capability_expiry_after_issued",
        ),
        CheckConstraint(
            "NOT (consumed_at IS NOT NULL AND revoked_at IS NOT NULL)",
            name="bootstrap_capability_single_terminal_state",
        ),
        Index(
            "ix_bootstrap_capabilities_installation_origin",
            "installation_id",
            "canonical_origin",
        ),
        Index("ix_bootstrap_capabilities_expires_at", "expires_at"),
    )

    token_digest: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, unique=True)
    token_required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    installation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    canonical_origin: Mapped[str] = mapped_column(String(2048), nullable=False)
    consumed_by_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL")
    )


class Workspace(UuidPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "workspaces"

    owner_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    slug: Mapped[str] = mapped_column(String(80), nullable=False, unique=True)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    # When the maintenance process may permanently empty Trash records whose
    # purge deadline has passed. Off unless the owner or an administrator opts in.
    trash_auto_empty: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )


class WorkspaceMember(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "workspace_members"
    __table_args__ = (
        CheckConstraint("role IN ('owner', 'admin', 'member')", name="workspace_member_role"),
        UniqueConstraint("workspace_id", "account_id"),
        Index("ix_workspace_members_account_id", "account_id"),
        Index(
            "uq_workspace_members_active_owner",
            "workspace_id",
            unique=True,
            postgresql_where=text("role = 'owner' AND revoked_at IS NULL"),
        ),
    )

    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="member")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    invited_by_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL")
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Device(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "devices"
    __table_args__ = (UniqueConstraint("workspace_id", "account_id", "installation_hint"),)

    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    installation_hint: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    platform: Mapped[str] = mapped_column(String(32), nullable=False)
    app_version: Mapped[str | None] = mapped_column(String(64))
    api_version: Mapped[str | None] = mapped_column(String(32))
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AuthSession(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "auth_sessions"
    __table_args__ = (
        CheckConstraint(
            "client_kind IN ('web', 'mobile', 'integration')", name="auth_session_client_kind"
        ),
        CheckConstraint(
            "client_kind <> 'integration' OR "
            "(device_id IS NULL AND refresh_token_hash IS NULL "
            "AND refresh_expires_at IS NULL AND refresh_rotated_at IS NULL)",
            name="auth_session_integration_no_refresh",
        ),
        Index("ix_auth_sessions_account_expires", "account_id", "expires_at"),
        Index("ix_auth_sessions_refresh_expires", "refresh_expires_at"),
    )

    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL")
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, unique=True)
    refresh_token_hash: Mapped[bytes | None] = mapped_column(LargeBinary, unique=True)
    client_kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default="web", server_default="web"
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    refresh_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    refresh_rotated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PairingGrant(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    """A short-lived, single-use capability issued by an authenticated browser."""

    __tablename__ = "pairing_grants"
    __table_args__ = (
        CheckConstraint(
            "expires_at > issued_at",
            name="pairing_grant_expiry_after_issued",
        ),
        CheckConstraint(
            "NOT (consumed_at IS NOT NULL AND revoked_at IS NOT NULL)",
            name="pairing_grant_single_terminal_state",
        ),
        Index("ix_pairing_grants_expires_at", "expires_at"),
        Index("ix_pairing_grants_issuer", "issuer_session_id"),
        Index(
            "ix_pairing_grants_issuer_scope",
            "account_id",
            "workspace_id",
            "issuer_session_id",
        ),
    )

    grant_digest: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, unique=True)
    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    issuer_session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("auth_sessions.id", ondelete="CASCADE"), nullable=False
    )
    issuer_device_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL")
    )
    installation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    canonical_origin: Mapped[str] = mapped_column(String(2048), nullable=False)
    issued_password_changed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False
    )
    issued_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    consumed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    redeemed_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("auth_sessions.id", ondelete="SET NULL")
    )
    redeemed_device_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL")
    )


class RetiredRefreshToken(UuidPrimaryKeyMixin, WorkspaceScopedMixin, Base):
    """A consumed mobile refresh token retained to detect replay of a token family."""

    __tablename__ = "retired_refresh_tokens"
    __table_args__ = (
        Index("ix_retired_refresh_tokens_session", "session_id"),
        Index("ix_retired_refresh_tokens_expires", "expires_at"),
    )

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("auth_sessions.id", ondelete="CASCADE"), nullable=False
    )
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, unique=True)
    retired_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AuthenticationThrottle(UuidPrimaryKeyMixin, TimestampMixin, Base):
    """Hashed pre-authentication failure state shared by every API process."""

    __tablename__ = "authentication_throttles"
    __table_args__ = (Index("ix_authentication_throttles_blocked", "blocked_until"),)

    scope_key: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, unique=True)
    kind: Mapped[str] = mapped_column(String(32), nullable=False)
    failure_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    window_started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
    blocked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class AccountSecondFactor(TimestampMixin, Base):
    """An account's encrypted TOTP key and replay watermark."""

    __tablename__ = "account_second_factors"
    __table_args__ = (
        CheckConstraint(
            "(credential_ciphertext IS NULL AND credential_key_version IS NULL "
            "AND credential_key_id IS NULL AND credential_envelope_version IS NULL) OR "
            "(credential_ciphertext IS NOT NULL AND credential_key_version IS NOT NULL "
            "AND credential_key_id IS NOT NULL AND credential_envelope_version IN (1, 2) "
            "AND credential_key_version = credential_envelope_version)",
            name="account_second_factor_credential_envelope",
        ),
    )

    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), primary_key=True
    )
    credential_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    credential_key_version: Mapped[int | None] = mapped_column(Integer)
    credential_key_id: Mapped[str | None] = mapped_column(String(64))
    credential_envelope_version: Mapped[int | None] = mapped_column(Integer)
    confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_used_step: Mapped[int | None] = mapped_column(BigInteger)


class AccountRecoveryCode(UuidPrimaryKeyMixin, Base):
    """A single-use second-factor recovery code stored as a keyed digest."""

    __tablename__ = "account_recovery_codes"
    __table_args__ = (UniqueConstraint("account_id", "code_digest"),)

    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    code_digest: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    used_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )


class PasswordResetToken(Base):
    """The one open password-reset mail token for an account, stored as a digest."""

    __tablename__ = "password_reset_tokens"

    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="CASCADE"),
        primary_key=True,
    )
    digest: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, unique=True)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class SpentVerification(Base):
    """A human-verification token that has already been accepted once."""

    __tablename__ = "spent_verifications"

    token_digest: Mapped[bytes] = mapped_column(LargeBinary, primary_key=True)
    expires_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, index=True
    )
