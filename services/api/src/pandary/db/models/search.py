import uuid
from datetime import datetime

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import TSVECTOR, UUID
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


class CatalogueDocument(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    """Rebuildable read model for catalogue browsing and lexical retrieval."""

    __tablename__ = "catalogue_documents"
    __table_args__ = (
        UniqueConstraint("workspace_id", "node_id"),
        Index("ix_catalogue_documents_search_vector", "search_vector", postgresql_using="gin"),
        Index(
            "ix_catalogue_documents_title_trgm",
            "title",
            postgresql_using="gin",
            postgresql_ops={"title": "gin_trgm_ops"},
        ),
        Index("ix_catalogue_documents_parent", "workspace_id", "parent_id"),
    )

    node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False
    )
    source_version: Mapped[int] = mapped_column(Integer, nullable=False)
    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nodes.id", ondelete="SET NULL")
    )
    kind_key: Mapped[str] = mapped_column(String(80), nullable=False)
    title: Mapped[str | None] = mapped_column(Text)
    description: Mapped[str | None] = mapped_column(Text)
    breadcrumb: Mapped[list[object]] = json_list_column()
    taxonomy_paths: Mapped[list[object]] = json_list_column()
    attributes: Mapped[JsonObject] = json_object_column()
    tags: Mapped[list[object]] = json_list_column()
    bibliographic: Mapped[JsonObject] = json_object_column()
    evidence_text: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default="")
    representative_media_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("media_assets.id", ondelete="SET NULL")
    )
    review_state: Mapped[str] = mapped_column(String(24), nullable=False)
    search_vector: Mapped[str | None] = mapped_column(TSVECTOR)
    search_vector_truncated: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default=text("false")
    )
    projected_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
