"""Things somebody asked to be done with a photo, a recording or a note."""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy import (
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    String,
    Text,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from pandary.db.base import (
    Base,
    JsonObject,
    TimestampMixin,
    UuidPrimaryKeyMixin,
    WorkspaceScopedMixin,
)


class CatalogueRequest(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    """One request, an assistant's plan for it and what the person answered.

    The words stay in the observation it came with.
    """

    __tablename__ = "catalogue_requests"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("state IN ('waiting', 'ready', 'done')", name="catalogue_request_state"),
        CheckConstraint(
            "(state = 'waiting') = (plan IS NULL)", name="catalogue_request_plan_once_prepared"
        ),
        Index("ix_catalogue_requests_node", "workspace_id", "node_id"),
        Index(
            "ix_catalogue_requests_open",
            "workspace_id",
            "created_at",
            postgresql_where=text("state <> 'done'"),
        ),
    )

    node_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    observation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("observations.id", ondelete="CASCADE"),
        nullable=False,
        unique=True,
    )
    asked_by_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id"), nullable=False
    )
    state: Mapped[str] = mapped_column(String(16), nullable=False, default="waiting")
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    plan: Mapped[JsonObject | None] = mapped_column(JSONB(none_as_null=True))
    #: Every other record the plan names, so that deleting one of them deletes the plan.
    plan_node_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)), nullable=False, server_default=text("'{}'::uuid[]")
    )
    prepared_by: Mapped[str | None] = mapped_column(String(160))
    prepared_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: What was wrong with the last plan, in the person's own words.
    feedback: Mapped[str | None] = mapped_column(Text)
    answered_by_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id")
    )
    answered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    #: The commands that take it back, where every step has an opposite.
    undo: Mapped[JsonObject | None] = mapped_column(JSONB(none_as_null=True))
