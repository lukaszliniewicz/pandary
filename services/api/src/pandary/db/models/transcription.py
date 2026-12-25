"""Workspace ASR preferences and durable transcription work."""

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import Mapped, mapped_column

from pandary.db.base import (
    Base,
    JsonObject,
    TimestampMixin,
    UuidPrimaryKeyMixin,
    WorkspaceScopedMixin,
    json_object_column,
)


class TranscriptionSetting(WorkspaceScopedMixin, Base):
    __tablename__ = "transcription_settings"
    __table_args__ = (
        CheckConstraint("mode IN ('off', 'local', 'remote')", name="transcription_setting_mode"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), primary_key=True
    )
    mode: Mapped[str] = mapped_column(
        String(16), nullable=False, default="off", server_default="off"
    )
    model_id: Mapped[str | None] = mapped_column(String(500))
    provider_connection_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("provider_connections.id", ondelete="RESTRICT")
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")


class TranscriptionJob(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "transcription_jobs"
    __table_args__ = (
        UniqueConstraint(
            "observation_id", "media_asset_id", name="uq_transcription_job_observation_asset"
        ),
        CheckConstraint(
            "state IN ('queued', 'running', 'retry_wait', 'succeeded', 'failed')",
            name="transcription_job_state",
        ),
        CheckConstraint("provider_mode IN ('local', 'remote')", name="transcription_job_mode"),
        CheckConstraint("attempts >= 0", name="transcription_job_attempts"),
        Index("ix_transcription_jobs_workspace_recent", "workspace_id", "created_at"),
        Index("ix_transcription_jobs_observation_state", "workspace_id", "observation_id", "state"),
    )

    node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False
    )
    observation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("observations.id", ondelete="CASCADE"), nullable=False
    )
    media_asset_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("media_assets.id", ondelete="RESTRICT"), nullable=False
    )
    provider_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    model_id: Mapped[str] = mapped_column(String(500), nullable=False)
    provider_connection_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("provider_connections.id", ondelete="RESTRICT")
    )
    config_snapshot: Mapped[JsonObject] = json_object_column()
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="queued")
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failure_code: Mapped[str | None] = mapped_column(String(80))
    transcript_text: Mapped[str | None] = mapped_column(Text)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
