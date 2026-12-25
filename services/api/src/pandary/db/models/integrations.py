"""Bounded integration credentials and browser-approved authorization requests."""

import uuid
from datetime import datetime

from sqlalchemy import CheckConstraint, DateTime, ForeignKey, Index, Integer, LargeBinary, String
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from pandary.db.base import Base, TimestampMixin, UuidPrimaryKeyMixin


class IntegrationToken(UuidPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "integration_tokens"
    __table_args__ = (CheckConstraint("char_length(name) > 0", name="integration_token_name"),)

    session_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("auth_sessions.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    scopes: Mapped[list[str]] = mapped_column(JSONB, nullable=False)


class IntegrationAuthorization(UuidPrimaryKeyMixin, Base):
    __tablename__ = "integration_authorizations"
    __table_args__ = (
        Index("ix_integration_authorizations_expires", "expires_at"),
        Index("ix_integration_authorizations_source_window", "source_digest", "created_at"),
    )

    candidate_token_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, unique=True)
    user_code_digest: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, unique=True)
    source_digest: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    name: Mapped[str] = mapped_column(String(160), nullable=False)
    scopes: Mapped[list[str]] = mapped_column(JSONB, nullable=False)
    expiry_days: Mapped[int] = mapped_column(Integer, nullable=False)
    workspace_slug: Mapped[str | None] = mapped_column(String(80))
    canonical_origin: Mapped[str] = mapped_column(String(2048), nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    last_polled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    decided_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL")
    )
    decided_workspace_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="SET NULL")
    )
    approved_session_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("auth_sessions.id", ondelete="SET NULL")
    )
    denied_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
