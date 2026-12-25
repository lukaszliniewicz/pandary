import uuid
from datetime import date, datetime
from decimal import Decimal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    Index,
    Integer,
    Numeric,
    PrimaryKeyConstraint,
    String,
    Text,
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
    json_list_column,
    json_object_column,
)


class BookWork(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "book_works"
    __table_args__ = (Index("ix_book_works_workspace_title", "workspace_id", "canonical_title"),)

    canonical_title: Mapped[str | None] = mapped_column(String(1000))
    sort_title: Mapped[str | None] = mapped_column(String(1000))
    description: Mapped[str | None] = mapped_column(Text)
    original_language: Mapped[str | None] = mapped_column(String(32))
    first_publication_date: Mapped[date | None] = mapped_column(Date)
    external_identifiers: Mapped[JsonObject] = json_object_column()
    subjects: Mapped[list[object]] = json_list_column()
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BookEdition(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "book_editions"
    __table_args__ = (
        Index("ix_book_editions_workspace_title", "workspace_id", "title"),
        CheckConstraint("page_count IS NULL OR page_count >= 0", name="book_edition_page_count"),
    )

    work_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("book_works.id", ondelete="SET NULL"), index=True
    )
    title: Mapped[str | None] = mapped_column(String(1000))
    subtitle: Mapped[str | None] = mapped_column(String(1000))
    edition_statement: Mapped[str | None] = mapped_column(String(320))
    languages: Mapped[list[object]] = json_list_column()
    publisher: Mapped[str | None] = mapped_column(String(500))
    imprint: Mapped[str | None] = mapped_column(String(500))
    publication_date_text: Mapped[str | None] = mapped_column(String(160))
    publication_date: Mapped[date | None] = mapped_column(Date)
    page_count: Mapped[int | None] = mapped_column(Integer)
    physical_format: Mapped[str | None] = mapped_column(String(160))
    dimensions: Mapped[JsonObject] = json_object_column()
    series: Mapped[str | None] = mapped_column(String(500))
    series_volume: Mapped[str | None] = mapped_column(String(80))
    description: Mapped[str | None] = mapped_column(Text)
    subjects: Mapped[list[object]] = json_list_column()
    classifications: Mapped[JsonObject] = json_object_column()
    cover_references: Mapped[list[object]] = json_list_column()
    metadata_state: Mapped[str] = mapped_column(
        String(24), nullable=False, default="minimal", server_default="minimal"
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class BookContributor(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "book_contributors"
    __table_args__ = (
        Index(
            "uq_book_contributors_workspace_lower_display_name",
            "workspace_id",
            text("lower(display_name)"),
            unique=True,
        ),
    )

    display_name: Mapped[str] = mapped_column(String(500), nullable=False)
    sort_name: Mapped[str | None] = mapped_column(String(500))
    external_identifiers: Mapped[JsonObject] = json_object_column()


class BookEditionContributor(WorkspaceScopedMixin, Base):
    __tablename__ = "book_edition_contributors"
    __table_args__ = (
        PrimaryKeyConstraint("edition_id", "contributor_id", "role", "position"),
        CheckConstraint("position >= 0", name="book_contributor_position"),
    )

    edition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("book_editions.id", ondelete="CASCADE"), nullable=False
    )
    contributor_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("book_contributors.id", ondelete="RESTRICT"), nullable=False
    )
    role: Mapped[str] = mapped_column(String(80), nullable=False, default="author")
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    credited_as: Mapped[str | None] = mapped_column(String(500))


class BookIdentifier(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "book_identifiers"
    __table_args__ = (
        CheckConstraint(
            "num_nonnulls(work_id, edition_id) = 1", name="book_identifier_one_subject"
        ),
        CheckConstraint(
            "review_state IN ('proposed', 'accepted', 'edited', 'rejected', 'superseded')",
            name="book_identifier_review_state",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="book_identifier_confidence",
        ),
        Index(
            "ix_book_identifiers_lookup",
            "workspace_id",
            "identifier_type",
            "normalized_value",
        ),
    )

    work_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("book_works.id", ondelete="CASCADE")
    )
    edition_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("book_editions.id", ondelete="CASCADE")
    )
    identifier_type: Mapped[str] = mapped_column(String(80), nullable=False)
    normalized_value: Mapped[str] = mapped_column(String(500), nullable=False)
    observed_value: Mapped[str | None] = mapped_column(String(500))
    checksum_valid: Mapped[bool | None] = mapped_column(Boolean)
    source_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    review_state: Mapped[str] = mapped_column(String(20), nullable=False)
    conflict_state: Mapped[str] = mapped_column(
        String(24), nullable=False, default="clear", server_default="clear"
    )
    evidence_artifact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("external_evidence_artifacts.id", ondelete="SET NULL")
    )


class NodeBookBinding(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "node_book_bindings"
    __table_args__ = (
        CheckConstraint(
            "review_state IN ('proposed', 'accepted', 'edited', 'rejected', 'superseded')",
            name="book_binding_review_state",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="book_binding_confidence",
        ),
        Index(
            "uq_node_book_binding_current",
            "node_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        Index("ix_node_book_bindings_edition", "edition_id"),
        Index(
            "ix_node_book_binding_pending_review_nodes",
            "workspace_id",
            "node_id",
            postgresql_where=text("is_current AND review_state = 'proposed'"),
        ),
    )

    node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False
    )
    edition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("book_editions.id", ondelete="RESTRICT"), nullable=False
    )
    source_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    review_state: Mapped[str] = mapped_column(String(20), nullable=False)
    evidence_observation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("observations.id", ondelete="SET NULL")
    )
    stage_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("stage_runs.id", ondelete="SET NULL")
    )
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("node_book_bindings.id", ondelete="SET NULL")
    )
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )


class ExternalMetadataAssertion(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "external_metadata_assertions"
    __table_args__ = (
        CheckConstraint(
            "review_state IN ('proposed', 'accepted', 'edited', 'rejected', 'superseded')",
            name="external_assertion_review_state",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="external_assertion_confidence",
        ),
        Index("ix_external_assertions_subject", "subject_type", "subject_id"),
        Index(
            "ix_external_assertions_source",
            "source_adapter",
            "source_record_id",
        ),
    )

    subject_type: Mapped[str] = mapped_column(String(80), nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    field_path: Mapped[str] = mapped_column(String(500), nullable=False)
    value: Mapped[JsonValue] = mapped_column(JSONB, nullable=False)
    normalized_value: Mapped[str | None] = mapped_column(Text)
    source_adapter: Mapped[str] = mapped_column(String(120), nullable=False)
    source_record_id: Mapped[str] = mapped_column(String(1000), nullable=False)
    source_url: Mapped[str | None] = mapped_column(Text)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    adapter_revision: Mapped[str] = mapped_column(String(80), nullable=False)
    raw_artifact_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    license_notes: Mapped[str | None] = mapped_column(Text)
    attribution: Mapped[str | None] = mapped_column(Text)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    review_state: Mapped[str] = mapped_column(String(20), nullable=False)
    evidence_artifact_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("external_evidence_artifacts.id", ondelete="SET NULL")
    )
