import uuid
from datetime import datetime

from sqlalchemy import (
    BigInteger,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Identity,
    Index,
    Integer,
    LargeBinary,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from pandary.db.base import (
    Base,
    JsonObject,
    JsonValue,
    TimestampMixin,
    UuidPrimaryKeyMixin,
    WorkspaceScopedMixin,
    json_object_column,
)


class IngestionBatch(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "ingestion_batches"
    __table_args__ = (
        UniqueConstraint("workspace_id", "client_operation_id"),
        CheckConstraint(
            "status IN ('draft', 'accepting', 'accepted', 'processing', 'completed', "
            "'partially_failed', 'cancelled')",
            name="ingestion_batch_status",
        ),
        Index("ix_ingestion_batches_workspace_status", "workspace_id", "status"),
        Index(
            "ix_ingestion_batches_focus_review_deferred",
            "workspace_id",
            "id",
            postgresql_where=text("manifest ->> 'processing_intent' = 'none'"),
        ),
    )

    client_operation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_by_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False
    )
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL")
    )
    destination_node_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nodes.id", ondelete="SET NULL")
    )
    processing_profile_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("processing_profile_revisions.id", ondelete="SET NULL"),
    )
    mode: Mapped[str] = mapped_column(String(32), nullable=False, default="single")
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="draft", server_default="draft"
    )
    title: Mapped[str | None] = mapped_column(String(320))
    manifest: Mapped[JsonObject] = json_object_column()
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CaptureRecoveryReceipt(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    """Durable replay boundary for an explicit cross-workspace capture copy.

    The source identifiers are deliberately provenance claims rather than foreign
    keys.  A recovery request must never gain authority to read the source
    workspace, and the target records always have fresh identities.
    """

    __tablename__ = "capture_recovery_receipts"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        UniqueConstraint(
            "workspace_id",
            "source_workspace_id",
            "source_capture_id",
            name="uq_capture_recovery_source",
        ),
        UniqueConstraint(
            "workspace_id",
            "target_batch_id",
            name="uq_capture_recovery_target_batch",
        ),
        UniqueConstraint(
            "workspace_id",
            "target_entry_id",
            name="uq_capture_recovery_target_entry",
        ),
        CheckConstraint(
            "state IN ('accepted', 'completed')",
            name="capture_recovery_state",
        ),
        CheckConstraint("expected_media_count >= 0", name="capture_recovery_media_count"),
        CheckConstraint(
            "(state = 'accepted' AND completed_at IS NULL) OR "
            "(state = 'completed' AND completed_at IS NOT NULL)",
            name="capture_recovery_completion_fields",
        ),
        Index(
            "ix_capture_recovery_workspace_state",
            "workspace_id",
            "state",
        ),
    )

    # These two IDs are intentionally not foreign keys: they are untrusted
    # device-local provenance claims, not server-side source rows.
    source_workspace_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_capture_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    manifest_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    request_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    target_batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ingestion_batches.id", ondelete="RESTRICT"), nullable=False
    )
    target_client_operation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False
    )
    target_entry_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ingestion_entries.id", ondelete="RESTRICT"), nullable=False
    )
    target_client_entry_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    target_node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nodes.id", ondelete="RESTRICT"), nullable=False
    )
    target_observation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("observations.id", ondelete="RESTRICT"), nullable=False
    )
    actor_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False
    )
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL")
    )
    expected_media_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="accepted", server_default="accepted"
    )
    accepted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CaptureRecoveryMediaExpectation(WorkspaceScopedMixin, Base):
    """One exact original that must be uploaded and attached for recovery."""

    __tablename__ = "capture_recovery_media_expectations"
    __table_args__ = (
        PrimaryKeyConstraint("receipt_id", "position"),
        ForeignKeyConstraint(
            ["workspace_id", "receipt_id"],
            ["capture_recovery_receipts.workspace_id", "capture_recovery_receipts.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("receipt_id", "client_upload_id"),
        CheckConstraint("position >= 0", name="capture_recovery_media_position"),
        CheckConstraint("expected_size >= 0", name="capture_recovery_media_size"),
        CheckConstraint(
            "octet_length(expected_sha256) = 64",
            name="capture_recovery_media_sha256_length",
        ),
        Index(
            "ix_capture_recovery_media_expectations_upload",
            "workspace_id",
            "client_upload_id",
        ),
    )

    receipt_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    client_upload_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    expected_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    expected_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    mime_type: Mapped[str] = mapped_column(String(255), nullable=False)


class IngestionEntry(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "ingestion_entries"
    __table_args__ = (
        UniqueConstraint("batch_id", "client_entry_id"),
        CheckConstraint(
            "status IN ('draft', 'uploading', 'accepted', 'queued', 'processing', 'completed', "
            "'needs_review', 'failed', 'cancelled')",
            name="ingestion_entry_status",
        ),
        Index("ix_ingestion_entries_batch_position", "batch_id", "position"),
        Index(
            "ix_ingestion_entries_focus_review_pair",
            "workspace_id",
            "node_id",
            "observation_id",
            "batch_id",
            postgresql_where=text("node_id IS NOT NULL AND observation_id IS NOT NULL"),
        ),
    )

    batch_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ingestion_batches.id", ondelete="CASCADE"), nullable=False
    )
    client_entry_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    entry_type: Mapped[str] = mapped_column(String(32), nullable=False)
    status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="draft", server_default="draft"
    )
    destination_node_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nodes.id", ondelete="SET NULL")
    )
    node_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nodes.id", ondelete="SET NULL")
    )
    observation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("observations.id", ondelete="SET NULL")
    )
    note: Mapped[str | None] = mapped_column(Text)
    source_manifest: Mapped[JsonObject] = json_object_column()
    error_code: Mapped[str | None] = mapped_column(String(120))
    error_detail: Mapped[str | None] = mapped_column(Text)
    accepted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class UploadSession(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "upload_sessions"
    __table_args__ = (
        UniqueConstraint("workspace_id", "client_upload_id"),
        CheckConstraint("expected_size >= 0", name="upload_expected_size"),
        CheckConstraint("committed_size >= 0", name="upload_committed_size"),
        CheckConstraint("committed_size <= expected_size", name="upload_progress_within_size"),
        CheckConstraint("octet_length(expected_sha256) = 64", name="upload_sha256_hex_length"),
        CheckConstraint(
            "status IN ('pending', 'uploading', 'verifying', 'committed', 'rejected', 'expired')",
            name="upload_status",
        ),
        Index("ix_upload_sessions_expiry", "status", "expires_at"),
    )

    client_upload_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    ingestion_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ingestion_entries.id", ondelete="CASCADE")
    )
    media_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("media_assets.id", ondelete="SET NULL")
    )
    expected_sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    expected_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    committed_size: Mapped[int] = mapped_column(
        BigInteger, nullable=False, default=0, server_default="0"
    )
    mime_type: Mapped[str] = mapped_column(String(255), nullable=False)
    temporary_storage_key: Mapped[str] = mapped_column(String(1024), nullable=False, unique=True)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", server_default="pending"
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    committed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_reason: Mapped[str | None] = mapped_column(Text)


class IdempotencyRecord(UuidPrimaryKeyMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "idempotency_records"
    __table_args__ = (
        UniqueConstraint("workspace_id", "scope_key", "idempotency_key"),
        CheckConstraint("state IN ('processing', 'completed', 'failed')", name="idempotency_state"),
        Index("ix_idempotency_records_expiry", "expires_at"),
    )

    scope_key: Mapped[str] = mapped_column(String(200), nullable=False)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    http_method: Mapped[str] = mapped_column(String(12), nullable=False)
    request_path: Mapped[str] = mapped_column(String(1000), nullable=False)
    request_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    state: Mapped[str] = mapped_column(
        String(20), nullable=False, default="processing", server_default="processing"
    )
    response_status: Mapped[int | None] = mapped_column(Integer)
    response_body: Mapped[JsonValue | None] = mapped_column(JSONB)
    resource_type: Mapped[str | None] = mapped_column(String(80))
    resource_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class AuditEvent(UuidPrimaryKeyMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "audit_events"
    __table_args__ = (
        Index("ix_audit_events_workspace_occurred", "workspace_id", "occurred_at"),
        Index("ix_audit_events_subject", "subject_type", "subject_id"),
    )

    actor_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL")
    )
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL")
    )
    action: Mapped[str] = mapped_column(String(160), nullable=False)
    subject_type: Mapped[str] = mapped_column(String(80), nullable=False)
    subject_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    operation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    detail: Mapped[JsonObject] = json_object_column()
    source_ip_hash: Mapped[bytes | None] = mapped_column(LargeBinary)
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ChangeEvent(Base):
    """Append-only feed with internal ordering and opaque workspace-scoped cursors."""

    __tablename__ = "change_events"
    __table_args__ = (
        UniqueConstraint("id"),
        UniqueConstraint("cursor_id"),
        Index("ix_change_events_workspace_commit_seq", "workspace_id", "commit_seq"),
    )

    sequence: Mapped[int] = mapped_column(BigInteger, Identity(), primary_key=True)
    id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False, default=uuid.uuid7)
    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    entity_type: Mapped[str] = mapped_column(String(80), nullable=False)
    entity_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    operation: Mapped[str] = mapped_column(String(32), nullable=False)
    entity_version: Mapped[int | None] = mapped_column(Integer)
    changed_fields: Mapped[JsonObject] = json_object_column()
    operation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    # Stamped at commit by the deferred trigger trg_change_events_commit_stamp, so
    # it is NULL only while the inserting transaction is open. The sync feed pages
    # on it; see migration b7e4c2a9d815.
    commit_seq: Mapped[int | None] = mapped_column(BigInteger)
    # The opaque sync cursor. Regenerated by migrations and restores that must make
    # every client pull the feed again.
    cursor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, server_default=text("gen_random_uuid()")
    )
