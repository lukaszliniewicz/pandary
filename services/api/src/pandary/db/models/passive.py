"""Durable, workspace-scoped work handed to a passive external client."""

from __future__ import annotations

import uuid
from datetime import datetime
from typing import Any

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    UniqueConstraint,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from pandary.db.base import Base, TimestampMixin, UuidPrimaryKeyMixin, WorkspaceScopedMixin


class PassiveWorkItem(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "passive_work_items"
    __table_args__ = (
        UniqueConstraint("stage_run_id"),
        CheckConstraint(
            "state IN ('pending', 'claimed', 'submitted', 'consumed')",
            name="passive_work_item_state",
        ),
        CheckConstraint("claim_attempts >= 0", name="passive_work_item_claim_attempts"),
        Index("ix_passive_work_items_claim", "workspace_id", "state", "lease_until", "created_at"),
        Index("ix_passive_work_items_run", "workspace_id", "run_id"),
    )

    run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("processing_runs.id", ondelete="CASCADE"), nullable=False
    )
    stage_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("stage_runs.id", ondelete="CASCADE"), nullable=False
    )
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="pending", server_default="pending"
    )
    packet: Mapped[dict[str, Any]] = mapped_column(JSONB, nullable=False)
    result: Mapped[dict[str, Any] | None] = mapped_column(JSONB)
    result_digest: Mapped[str | None] = mapped_column(String(64))
    claim_token: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    claimed_by_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL")
    )
    client_id: Mapped[str | None] = mapped_column(String(160))
    lease_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    claim_attempts: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
