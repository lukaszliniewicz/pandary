import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from pandary.db.base import (
    Base,
    JsonObject,
    TimestampMixin,
    UuidPrimaryKeyMixin,
    WorkspaceScopedMixin,
    json_list_column,
    json_object_column,
)


class NotificationChannel(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    """One person's notification destination for the workspace's background notices."""

    __tablename__ = "notification_channels"
    __table_args__ = (
        CheckConstraint("kind IN ('webhook', 'email')", name="notification_channel_kind"),
        CheckConstraint(
            "(kind = 'webhook' AND format IN ('json', 'ntfy', 'gotify') "
            "AND endpoint IS NOT NULL) OR "
            "(kind = 'email' AND format IS NULL AND endpoint IS NULL)",
            name="notification_channel_kind_format",
        ),
        CheckConstraint("send_hour BETWEEN 0 AND 23", name="notification_channel_send_hour"),
        CheckConstraint(
            "(credential_ciphertext IS NULL AND credential_key_version IS NULL "
            "AND credential_key_id IS NULL AND credential_envelope_version IS NULL) OR "
            "(credential_ciphertext IS NOT NULL AND credential_key_version IS NOT NULL "
            "AND credential_key_id IS NOT NULL AND credential_envelope_version IN (1, 2) "
            "AND credential_key_version = credential_envelope_version)",
            name="notification_channel_credential_envelope",
        ),
        Index("ix_notification_channels_workspace_account", "workspace_id", "account_id"),
        Index("ix_notification_channels_enabled", "enabled"),
        Index(
            "uq_notification_channels_email_person",
            "workspace_id",
            "account_id",
            unique=True,
            postgresql_where=text("kind = 'email'"),
        ),
    )

    account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("accounts.id", ondelete="CASCADE"),
        nullable=False,
        index=True,
    )
    kind: Mapped[str] = mapped_column(
        String(16), nullable=False, default="webhook", server_default="webhook"
    )
    format: Mapped[str | None] = mapped_column(String(16))
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    endpoint: Mapped[str | None] = mapped_column(Text)
    credential_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    credential_key_version: Mapped[int | None] = mapped_column(Integer)
    credential_key_id: Mapped[str | None] = mapped_column(String(64))
    credential_envelope_version: Mapped[int | None] = mapped_column(Integer)
    events: Mapped[list[object]] = json_list_column()
    enabled: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    send_hour: Mapped[int] = mapped_column(Integer, nullable=False, default=8, server_default="8")
    time_zone: Mapped[str] = mapped_column(
        String(64), nullable=False, default="UTC", server_default="UTC"
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    cursor: Mapped[JsonObject] = json_object_column()
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_success_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error: Mapped[str | None] = mapped_column(Text)
    last_error_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
