from __future__ import annotations

import uuid
from datetime import datetime
from decimal import Decimal

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from pandary.db.base import (
    Base,
    TimestampMixin,
    UuidPrimaryKeyMixin,
    WorkspaceScopedMixin,
    json_list_column,
    json_object_column,
)


class PrinterMediaProfile(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "printer_media_profiles"
    __table_args__ = (
        UniqueConstraint("workspace_id", "stable_key"),
        CheckConstraint("media_type IN ('continuous', 'die_cut')", name="printer_media_type"),
        CheckConstraint("shape IN ('rectangle', 'round')", name="printer_media_shape"),
        CheckConstraint("width_mm > 0", name="printer_media_positive_width"),
        CheckConstraint(
            "height_mm IS NULL OR height_mm > 0",
            name="printer_media_positive_height",
        ),
        CheckConstraint("gap_mm >= 0", name="printer_media_nonnegative_gap"),
    )

    stable_key: Mapped[str] = mapped_column(String(160), nullable=False)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    media_type: Mapped[str] = mapped_column(String(20), nullable=False)
    shape: Mapped[str] = mapped_column(String(20), nullable=False, default="rectangle")
    width_mm: Mapped[Decimal] = mapped_column(Numeric(8, 3), nullable=False)
    height_mm: Mapped[Decimal | None] = mapped_column(Numeric(8, 3))
    gap_mm: Mapped[Decimal] = mapped_column(
        Numeric(8, 3), nullable=False, default=0, server_default="0"
    )
    preferred_rotation: Mapped[str] = mapped_column(
        String(20), nullable=False, default="auto", server_default="auto"
    )
    source_catalog_key: Mapped[str | None] = mapped_column(String(240))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PrintAgent(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "print_agents"
    __table_args__ = (
        UniqueConstraint("device_id"),
        CheckConstraint("status IN ('online', 'offline', 'revoked')", name="print_agent_status"),
    )

    device_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("devices.id", ondelete="CASCADE"), nullable=False
    )
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    catalog_revision: Mapped[str] = mapped_column(String(160), nullable=False)
    supported_driver_keys: Mapped[list[object]] = json_list_column()
    capabilities: Mapped[dict[str, object]] = json_object_column()
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="offline", server_default="offline"
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class LabelTemplateRevision(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "label_template_revisions"
    __table_args__ = (
        UniqueConstraint("workspace_id", "stable_key", "revision"),
        CheckConstraint("revision > 0", name="label_template_positive_revision"),
        CheckConstraint(
            "layout_family IN ('adaptive', 'compact', 'standard', 'large')",
            name="label_template_layout_family",
        ),
        CheckConstraint(
            "lifecycle_state IN ('draft', 'active', 'retired')",
            name="label_template_lifecycle",
        ),
    )

    stable_key: Mapped[str] = mapped_column(String(160), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    layout_family: Mapped[str] = mapped_column(String(20), nullable=False)
    specification: Mapped[dict[str, object]] = json_object_column()
    lifecycle_state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PrinterProfile(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "printer_profiles"
    __table_args__ = (
        CheckConstraint("version > 0", name="printer_profile_positive_version"),
        CheckConstraint(
            "lifecycle_state IN ('active', 'retired')", name="printer_profile_lifecycle"
        ),
        CheckConstraint(
            "last_test_status IN ('untested', 'passed', 'failed')",
            name="printer_profile_test_status",
        ),
    )

    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    catalog_model_key: Mapped[str] = mapped_column(String(240), nullable=False)
    catalog_revision: Mapped[str] = mapped_column(String(160), nullable=False)
    media_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("printer_media_profiles.id", ondelete="SET NULL")
    )
    catalog_media_key: Mapped[str | None] = mapped_column(String(240))
    assigned_agent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("print_agents.id", ondelete="SET NULL")
    )
    default_template_key: Mapped[str] = mapped_column(
        String(160), nullable=False, default="standard", server_default="standard"
    )
    default_template_revision: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    setting_overrides: Mapped[dict[str, object]] = json_object_column()
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    lifecycle_state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )
    last_test_status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="untested", server_default="untested"
    )
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PrintingPolicy(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "printing_policies"
    __table_args__ = (
        UniqueConstraint("workspace_id"),
        CheckConstraint("version > 0", name="printing_policy_positive_version"),
        CheckConstraint(
            "on_label_create IN ('ask', 'queue', 'never')", name="printing_policy_create_mode"
        ),
        CheckConstraint("default_copies BETWEEN 1 AND 100", name="printing_policy_default_copies"),
    )

    default_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("printer_profiles.id", ondelete="SET NULL")
    )
    default_template_key: Mapped[str] = mapped_column(
        String(160), nullable=False, default="standard", server_default="standard"
    )
    default_template_revision: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    on_label_create: Mapped[str] = mapped_column(
        String(16), nullable=False, default="ask", server_default="ask"
    )
    default_copies: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")


class PrintJob(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "print_jobs"
    __table_args__ = (
        UniqueConstraint("workspace_id", "client_operation_id"),
        CheckConstraint("kind IN ('label', 'test')", name="print_job_kind"),
        CheckConstraint("copies BETWEEN 1 AND 100", name="print_job_copies"),
        CheckConstraint("attempt_count >= 0", name="print_job_nonnegative_attempts"),
        CheckConstraint(
            "state IN ("
            "'queued', 'waiting_for_printer', 'claimed', 'preparing', 'connecting', "
            "'sending', 'awaiting_completion', 'printed', 'needs_attention', "
            "'outcome_unknown', 'cancelled'"
            ")",
            name="print_job_state",
        ),
        Index("ix_print_jobs_queue", "workspace_id", "state", "created_at"),
    )

    label_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("labels.id", ondelete="SET NULL"), index=True
    )
    printer_profile_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("printer_profiles.id", ondelete="SET NULL"), index=True
    )
    target_agent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("print_agents.id", ondelete="SET NULL"), index=True
    )
    created_by_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False
    )
    created_by_device_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL")
    )
    client_operation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    copies: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    state: Mapped[str] = mapped_column(
        String(32), nullable=False, default="queued", server_default="queued"
    )
    document_snapshot: Mapped[dict[str, object]] = json_object_column()
    template_snapshot: Mapped[dict[str, object]] = json_object_column()
    media_snapshot: Mapped[dict[str, object]] = json_object_column()
    profile_snapshot: Mapped[dict[str, object]] = json_object_column()
    content_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    lease_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    attempt_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    printed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(120))
    last_error_detail: Mapped[str | None] = mapped_column(Text)


class PrintAttempt(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "print_attempts"
    __table_args__ = (
        UniqueConstraint("job_id", "sequence"),
        CheckConstraint("sequence > 0", name="print_attempt_positive_sequence"),
        CheckConstraint("bytes_sent >= 0", name="print_attempt_nonnegative_bytes"),
        CheckConstraint(
            "state IN ('started', 'printed', 'failed', 'outcome_unknown')",
            name="print_attempt_state",
        ),
        CheckConstraint(
            "completion_confidence IN ('none', 'transport_ack', 'printer_ack', 'assumed')",
            name="print_attempt_completion_confidence",
        ),
        Index("ix_print_attempts_job_created", "job_id", "created_at"),
    )

    job_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("print_jobs.id", ondelete="CASCADE"), nullable=False
    )
    agent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("print_agents.id", ondelete="SET NULL")
    )
    sequence: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    driver_key: Mapped[str] = mapped_column(String(160), nullable=False)
    driver_version: Mapped[str] = mapped_column(String(80), nullable=False)
    started_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    bytes_sent: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    completion_confidence: Mapped[str] = mapped_column(
        String(24), nullable=False, default="none", server_default="none"
    )
    error_code: Mapped[str | None] = mapped_column(String(120))
    error_detail: Mapped[str | None] = mapped_column(Text)
    diagnostics: Mapped[dict[str, object]] = json_object_column()
