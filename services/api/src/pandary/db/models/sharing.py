"""Links that show one record to somebody without an account."""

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
    LargeBinary,
    String,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import ARRAY, UUID
from sqlalchemy.orm import Mapped, mapped_column

from pandary.db.base import Base, UuidPrimaryKeyMixin, WorkspaceScopedMixin


class ShareLink(UuidPrimaryKeyMixin, WorkspaceScopedMixin, Base):
    """What one link shows, and until when. Stopping a link deletes its row."""

    __tablename__ = "share_links"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            ondelete="CASCADE",
        ),
        CheckConstraint("expires_at > created_at", name="share_link_expires_later"),
        Index("ix_share_links_workspace_node", "workspace_id", "node_id"),
    )

    node_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_by_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="CASCADE"), nullable=False
    )
    # A keyed digest. The secret itself exists only in the link that was handed out.
    token_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False, unique=True)
    include_description: Mapped[bool] = mapped_column(nullable=False)
    include_book: Mapped[bool] = mapped_column(nullable=False)
    photo_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)), nullable=False, server_default=text("'{}'::uuid[]")
    )
    property_keys: Mapped[list[str]] = mapped_column(
        ARRAY(String(160)), nullable=False, server_default=text("'{}'::varchar[]")
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=func.now()
    )
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    opened_count: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    last_opened_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
