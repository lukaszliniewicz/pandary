"""Durable records of permanent deletions and the file cleanup they start."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Literal

from sqlalchemy import (
    ARRAY,
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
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
)


class ErasureJob(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    """Progress of one "empty all of the Trash" request.

    ``planned`` is the canonical ``[{"id": ..., "version": ...}]`` list the
    preview was confirmed on.  It holds identifiers and versions only.  An
    automatic job has no plan and selects due tombstones batch by batch.
    """

    __tablename__ = "erasure_jobs"
    __table_args__ = (
        CheckConstraint(
            "state IN ('queued', 'running', 'completed', 'failed')",
            name="erasure_job_state",
        ),
        CheckConstraint(
            "done >= 0 AND total >= 0 AND done <= total",
            name="erasure_job_progress",
        ),
        Index("ix_erasure_jobs_workspace_state", "workspace_id", "state"),
    )

    actor_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL")
    )
    # 'manual' was confirmed by a person against a preview; 'automatic' follows
    # the workspace's trash_auto_empty setting; 'restore' replays a ledger.
    source: Mapped[str] = mapped_column(String(16), nullable=False, default="manual")
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="queued", server_default="queued"
    )
    digest: Mapped[str | None] = mapped_column(String(64))
    planned: Mapped[list[object]] = json_list_column()
    done: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    blocked: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    # How often a lost run event was re-queued before the job was failed.
    run_retries: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    total: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    failure_code: Mapped[str | None] = mapped_column(String(120))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Erasure(UuidPrimaryKeyMixin, WorkspaceScopedMixin, Base):
    """One committed deletion batch and the media files it may still own.

    The row is written in the same transaction as the deletion, before the
    files are touched.  The worker appends its ids to the ledger, removes each
    media key that no row uses any more, then marks it finished and forgets
    the keys.  ``node_ids`` and ``media_keys`` are identifiers, never names.
    """

    __tablename__ = "erasures"
    __table_args__ = (
        CheckConstraint(
            "state IN ('pending', 'finished', 'failed')",
            name="erasure_state",
        ),
        Index("ix_erasures_workspace_state", "workspace_id", "state"),
        Index("ix_erasures_job", "job_id"),
    )

    actor_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL")
    )
    job_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("erasure_jobs.id", ondelete="SET NULL")
    )
    node_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)), nullable=False, default=list
    )
    media_keys: Mapped[list[str]] = mapped_column(ARRAY(String(1024)), nullable=False, default=list)
    # Files kept only because another upload of the same bytes is still on its
    # way in.  Maintenance revisits them after the sessions expire.
    kept_media_keys: Mapped[list[str]] = mapped_column(
        ARRAY(String(1024)), nullable=False, default=list
    )
    state: Mapped[Literal["pending", "finished", "failed"]] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    failure_code: Mapped[str | None] = mapped_column(String(120))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
