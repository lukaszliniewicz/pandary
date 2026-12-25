"""Immutable extracted document bodies and their review state."""

from __future__ import annotations

import uuid

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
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
    TimestampMixin,
    UuidPrimaryKeyMixin,
    WorkspaceScopedMixin,
    json_list_column,
)


class DocumentRevision(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "document_revisions"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        ForeignKeyConstraint(
            ["workspace_id", "node_id"], ["nodes.workspace_id", "nodes.id"], ondelete="RESTRICT"
        ),
        ForeignKeyConstraint(
            ["workspace_id", "supersedes_id"],
            ["document_revisions.workspace_id", "document_revisions.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint(
            "workspace_id", "processing_run_id", name="uq_document_revision_processing_run"
        ),
        CheckConstraint("source_kind IN ('model', 'user')", name="document_revision_source_kind"),
        CheckConstraint(
            "review_state IN ('proposed', 'accepted', 'edited', 'rejected', 'superseded')",
            name="document_revision_review_state",
        ),
        CheckConstraint(
            "completeness IN ('complete', 'partial')", name="document_revision_completeness"
        ),
        CheckConstraint("length(source_digest) = 64", name="document_revision_source_digest"),
        CheckConstraint(
            "(source_kind = 'model' AND processing_run_id IS NOT NULL "
            "AND stage_run_id IS NOT NULL AND created_by_account_id IS NULL "
            "AND review_state <> 'edited') OR "
            "(source_kind = 'user' AND processing_run_id IS NULL "
            "AND created_by_account_id IS NOT NULL AND review_state = 'edited')",
            name="document_revision_source_state",
        ),
        CheckConstraint(
            "NOT is_current OR review_state IN ('proposed', 'accepted', 'edited')",
            name="document_revision_current_state",
        ),
        CheckConstraint(
            "jsonb_typeof(source_manifest) = 'array' AND "
            "jsonb_array_length(source_manifest) > 0 AND "
            "jsonb_typeof(pages) = 'array' AND jsonb_array_length(pages) > 0 "
            "AND jsonb_typeof(metadata) = 'object'",
            name="document_revision_json_shape",
        ),
        CheckConstraint(
            "supersedes_id IS NULL OR supersedes_id <> id",
            name="document_revision_not_self_superseding",
        ),
        Index(
            "uq_document_revision_current_node",
            "workspace_id",
            "node_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        Index(
            "ix_document_revisions_node_history", "workspace_id", "node_id", text("created_at DESC")
        ),
        Index(
            "ix_document_revisions_pending",
            "workspace_id",
            "node_id",
            postgresql_where=text("review_state = 'proposed'"),
        ),
    )

    node_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    stage_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("stage_runs.id", ondelete="RESTRICT")
    )
    processing_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("processing_runs.id", ondelete="RESTRICT")
    )
    created_by_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL")
    )
    source_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    review_state: Mapped[str] = mapped_column(String(16), nullable=False)
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    completeness: Mapped[str] = mapped_column(String(16), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    recipe: Mapped[str] = mapped_column(String(160), nullable=False)
    source_manifest: Mapped[list[dict[str, object]]] = json_list_column()
    metadata_: Mapped[JsonObject] = mapped_column(
        "metadata", type_=JSONB, nullable=False, default=dict, server_default="{}"
    )
    pages: Mapped[list[dict[str, object]]] = json_list_column()
    plain_text: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
