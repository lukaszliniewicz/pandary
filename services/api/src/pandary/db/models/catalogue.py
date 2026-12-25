import uuid
from datetime import date, datetime
from decimal import Decimal
from typing import Literal

from sqlalchemy import (
    ARRAY,
    BigInteger,
    Boolean,
    CheckConstraint,
    Date,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    Numeric,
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
    json_list_column,
    json_object_column,
)

#: What became of an archived record.
LeftAs = Literal["worn_out", "thrown_away", "sold", "given_away", "lost", "taken_apart"]


class NodeKind(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "node_kinds"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        UniqueConstraint("workspace_id", "stable_key"),
        CheckConstraint("version > 0", name="node_kind_positive_version"),
    )

    stable_key: Mapped[str] = mapped_column(String(80), nullable=False)
    display_name: Mapped[str] = mapped_column(String(120), nullable=False)
    icon: Mapped[str | None] = mapped_column(String(80))
    suggests_children: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    label_by_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    usually_portable: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    is_structural: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # System provenance is deliberately distinct from presentation/semantic flags.  It
    # protects the seeded keys from lifecycle removal without preventing an owner from
    # adapting their labels or containment hints to the workspace.
    is_system: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    settings: Mapped[JsonObject] = json_object_column()
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Node(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "nodes"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        ForeignKeyConstraint(
            ["workspace_id", "parent_id"],
            ["nodes.workspace_id", "nodes.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "kind_id"],
            ["node_kinds.workspace_id", "node_kinds.id"],
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "representative_media_id"],
            ["media_assets.workspace_id", "media_assets.id"],
            ondelete="RESTRICT",
        ),
        CheckConstraint("parent_id IS NULL OR parent_id <> id", name="node_not_own_parent"),
        CheckConstraint("version > 0", name="node_positive_version"),
        CheckConstraint(
            "collection_membership_version > 0",
            name="node_positive_collection_membership_version",
        ),
        CheckConstraint(
            "record_state IN ('captured', 'enriching', 'ready', 'needs_review', 'archived')",
            name="node_record_state",
        ),
        CheckConstraint("NOT is_part OR parent_id IS NOT NULL", name="node_part_has_parent"),
        CheckConstraint(
            "left_as IS NULL OR (archived_at IS NOT NULL AND left_as IN "
            "('worn_out', 'thrown_away', 'sold', 'given_away', 'lost', 'taken_apart'))",
            name="node_left_as",
        ),
        CheckConstraint(
            "representative_media_source IS NULL OR "
            "(representative_media_source IN ('manual', 'automatic', 'unknown') "
            "AND representative_media_id IS NOT NULL)",
            name="node_representative_media_source",
        ),
        Index("ix_nodes_workspace_parent", "workspace_id", "parent_id"),
        Index("ix_nodes_workspace_kind", "workspace_id", "kind_id"),
        Index("ix_nodes_workspace_state", "workspace_id", "record_state"),
    )

    parent_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    kind_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    created_by_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False
    )
    provisional_name: Mapped[str | None] = mapped_column(String(320))
    description: Mapped[str | None] = mapped_column(Text)
    record_state: Mapped[str] = mapped_column(
        String(24), nullable=False, default="captured", server_default="captured"
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    collection_membership_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    properties: Mapped[JsonObject] = json_object_column()
    # A record can hold other records independently of its kind.  The single server
    # predicate lives in ``domain.containment`` and every destination read uses it.
    holds_items: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    # Fitted in the record it is inside, as a board is in a sensor.  What is only
    # kept in a box is inside it without being a part of it.
    is_part: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    photo_order_ids: Mapped[list[uuid.UUID]] = mapped_column(
        ARRAY(UUID(as_uuid=True)),
        nullable=False,
        default=list,
        server_default=text("'{}'::uuid[]"),
    )
    representative_media_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    representative_media_source: Mapped[str | None] = mapped_column(String(16))
    last_confirmed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # What became of an archived record, if somebody said so: worn out, sold, lost.
    left_as: Mapped[LeftAs | None] = mapped_column(String(16))
    deleted_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Set once the record's content has been erased for good. The row stays as
    # an empty shell because containment, lineage and recovery history point at it.
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class NodeTombstone(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    """Durable, reversible deletion cycle metadata for one workspace node.

    The ledger deliberately stores the node UUID as data rather than a foreign key.
    A later physical-purge worker can remove the node row without destroying the
    historical deletion contract; its dependent evidence remains outside that future
    concern and must not be silently discarded by this lifecycle.
    """

    __tablename__ = "node_tombstones"
    __table_args__ = (
        CheckConstraint(
            "state IN ('active', 'restored')",
            name="node_tombstone_state",
        ),
        CheckConstraint("deletion_version > 0", name="node_tombstone_positive_deletion_version"),
        CheckConstraint(
            "restoration_version IS NULL OR restoration_version > deletion_version",
            name="node_tombstone_restoration_version_order",
        ),
        CheckConstraint("purge_after > deleted_at", name="node_tombstone_positive_grace"),
        CheckConstraint(
            "(state = 'active' AND restored_at IS NULL AND restoration_version IS NULL "
            "AND restoration_operation_id IS NULL AND restored_by_account_id IS NULL) OR "
            "(state = 'restored' AND restored_at IS NOT NULL AND restoration_version IS NOT NULL "
            "AND restoration_operation_id IS NOT NULL)",
            name="node_tombstone_state_fields",
        ),
        UniqueConstraint("workspace_id", "deletion_operation_id"),
        UniqueConstraint("workspace_id", "restoration_operation_id"),
        Index("ix_node_tombstones_workspace_node", "workspace_id", "node_id"),
        Index(
            "uq_node_tombstones_active_workspace_node",
            "workspace_id",
            "node_id",
            unique=True,
            postgresql_where=text("state = 'active'"),
        ),
    )

    # Intentionally no foreign key to nodes: this ledger must survive a future hard
    # purge of the node and all of its dependent evidence.
    node_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    state: Mapped[Literal["active", "restored"]] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )
    deleted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deletion_version: Mapped[int] = mapped_column(Integer, nullable=False)
    purge_after: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    deletion_operation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    deleted_by_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL")
    )
    restored_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    restoration_version: Mapped[int | None] = mapped_column(Integer)
    restoration_operation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    restored_by_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL")
    )


class NodeCode(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    """One workspace-unique, human-facing reference to a record.

    A code belongs to the record rather than to a printed sticker.  Retired rows
    are retained so a former code keeps resolving to its record and can never be
    allocated to another one.
    """

    __tablename__ = "node_codes"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            ondelete="RESTRICT",
        ),
        UniqueConstraint("workspace_id", "code_key"),
        CheckConstraint("state IN ('current', 'retired')", name="node_code_state"),
        CheckConstraint(
            "strategy IN ('number', 'prefixed', 'custom')",
            name="node_code_strategy",
        ),
        CheckConstraint(
            "(state = 'current' AND retired_at IS NULL) OR "
            "(state = 'retired' AND retired_at IS NOT NULL)",
            name="node_code_retirement",
        ),
        Index(
            "uq_node_codes_current_node",
            "workspace_id",
            "node_id",
            unique=True,
            postgresql_where=text("state = 'current'"),
        ),
        Index("ix_node_codes_workspace_node", "workspace_id", "node_id"),
    )

    node_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    # Display form as the assignee spelled it; comparison always uses ``code_key``.
    code: Mapped[str] = mapped_column(String(40), nullable=False)
    code_key: Mapped[str] = mapped_column(String(160), nullable=False)
    state: Mapped[Literal["current", "retired"]] = mapped_column(
        String(16), nullable=False, default="current", server_default="current"
    )
    strategy: Mapped[Literal["number", "prefixed", "custom"]] = mapped_column(
        String(16), nullable=False
    )
    prefix_key: Mapped[str | None] = mapped_column(String(40))
    number: Mapped[int | None] = mapped_column(Integer)
    assigned_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    assigned_by_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL")
    )
    operation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class RecordCodeSettings(TimestampMixin, Base):
    """The workspace's code style; a missing row means the documented defaults."""

    __tablename__ = "record_code_settings"
    __table_args__ = (
        CheckConstraint(
            "default_style IN ('number', 'prefixed')",
            name="default_style",
        ),
        CheckConstraint("version > 0", name="positive_version"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        primary_key=True,
    )
    default_style: Mapped[Literal["number", "prefixed"]] = mapped_column(
        String(16), nullable=False, default="number", server_default="number"
    )
    auto_assign_containers: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")


class RecordCodeCounter(Base):
    """The next number to try for one workspace prefix ('' means plain numbers)."""

    __tablename__ = "record_code_counters"
    __table_args__ = (
        PrimaryKeyConstraint("workspace_id", "prefix_key"),
        CheckConstraint("next_value > 0", name="positive_next_value"),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("workspaces.id", ondelete="CASCADE"),
        nullable=False,
    )
    prefix_key: Mapped[str] = mapped_column(String(40), nullable=False)
    next_value: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")


class ContainmentEvent(UuidPrimaryKeyMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "containment_events"
    __table_args__ = (
        UniqueConstraint("workspace_id", "operation_id"),
        Index("ix_containment_events_node_occurred", "node_id", "occurred_at"),
        Index(
            "ix_containment_events_fitted",
            "new_parent_id",
            postgresql_where=text("as_part"),
        ),
    )

    node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nodes.id", ondelete="RESTRICT"), nullable=False
    )
    previous_parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nodes.id", ondelete="RESTRICT")
    )
    new_parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nodes.id", ondelete="RESTRICT")
    )
    actor_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False
    )
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL")
    )
    operation_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, default=uuid.uuid7
    )
    node_version: Mapped[int] = mapped_column(Integer, nullable=False)
    occurred_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    as_part: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    reason: Mapped[str | None] = mapped_column(String(320))


class Label(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "labels"
    __table_args__ = (
        UniqueConstraint("workspace_id", "human_code"),
        CheckConstraint("status IN ('active', 'revoked')", name="label_status"),
        CheckConstraint(
            "marking_method IN ('unrecorded', 'printed', 'handwritten')",
            name="label_marking_method",
        ),
        Index(
            "uq_labels_active_node",
            "node_id",
            unique=True,
            postgresql_where=text("status = 'active'"),
        ),
    )

    node_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nodes.id", ondelete="SET NULL"), index=True
    )
    token: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), nullable=False, unique=True, default=uuid.uuid4
    )
    human_code: Mapped[str] = mapped_column(String(32), nullable=False)
    payload_version: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    template_revision: Mapped[str] = mapped_column(String(80), nullable=False)
    # Describes the physical marking, not a print job or the immutable label token.
    marking_method: Mapped[Literal["unrecorded", "printed", "handwritten"]] = mapped_column(
        String(16), nullable=False, default="unrecorded", server_default="unrecorded"
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    status: Mapped[str] = mapped_column(
        String(16), nullable=False, default="active", server_default="active"
    )
    revoked_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class Observation(UuidPrimaryKeyMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "observations"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        UniqueConstraint("workspace_id", "client_operation_id"),
        CheckConstraint(
            "kind IN ('photo', 'audio', 'note', 'barcode', 'scan', 'import', 'mixed')",
            name="observation_kind",
        ),
        Index("ix_observations_node_received", "node_id", "received_at"),
        Index(
            "ix_observations_focus_review_fifo",
            "workspace_id",
            text("COALESCE(captured_at, received_at)"),
            "node_id",
            "id",
            postgresql_where=text("node_id IS NOT NULL"),
        ),
    )

    node_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nodes.id", ondelete="SET NULL")
    )
    kind: Mapped[str] = mapped_column(String(20), nullable=False)
    raw_user_text: Mapped[str | None] = mapped_column(Text)
    barcode_value: Mapped[str | None] = mapped_column(String(512))
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL")
    )
    actor_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False
    )
    client_operation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    captured_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    received_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    # Immutable full-width insertion transaction identity for durable Focus Review
    # snapshot visibility.  NULL is reserved for rows that predate this column.
    insert_xid: Mapped[str | None] = mapped_column(
        String(20),
        server_default=text("pg_current_xact_id()::text"),
    )
    source_metadata: Mapped[JsonObject] = json_object_column()


class NodeReclassificationSet(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    """A review-gated correction candidate for one already classified record.

    The envelope deliberately owns the immutable before-state and model candidate.  It
    is not another flavour of ordinary proposal: until a later explicit acceptance
    operation materialises its delta, it must have no effect on current metadata,
    catalogue projection, or embeddings.
    """

    __tablename__ = "node_reclassification_sets"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            name="fk_nrs_workspace_node",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "source_observation_id"],
            ["observations.workspace_id", "observations.id"],
            name="fk_nrs_workspace_observation",
            ondelete="RESTRICT",
        ),
        UniqueConstraint("workspace_id", "idempotency_key"),
        UniqueConstraint("processing_run_id"),
        CheckConstraint(
            "state IN ('generating', 'proposed', 'accepted', 'rejected', 'stale', 'failed')",
            name="node_reclassification_state",
        ),
        CheckConstraint("baseline_node_version > 0", name="node_reclassification_baseline_version"),
        CheckConstraint("version > 0", name="node_reclassification_positive_version"),
        CheckConstraint(
            "correction_note IS NULL OR char_length(correction_note) <= 2000",
            name="node_reclassification_note_length",
        ),
        CheckConstraint(
            "octet_length(baseline_digest) = 64",
            name="node_reclassification_baseline_digest_length",
        ),
        Index("ix_node_reclassification_sets_workspace_node", "workspace_id", "node_id"),
        Index(
            "uq_node_reclassification_generating",
            "workspace_id",
            "node_id",
            unique=True,
            postgresql_where=text("state = 'generating'"),
        ),
    )

    node_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_observation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_processing_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("processing_runs.id", ondelete="SET NULL")
    )
    processing_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("processing_runs.id", ondelete="RESTRICT"), nullable=False
    )
    profile_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("processing_profile_revisions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    requested_by_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="generating", server_default="generating"
    )
    correction_note: Mapped[str | None] = mapped_column(Text)
    evidence_manifest: Mapped[JsonObject] = json_object_column()
    baseline_node_version: Mapped[int] = mapped_column(Integer, nullable=False)
    baseline_snapshot: Mapped[JsonObject] = json_object_column()
    baseline_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    candidate_snapshot: Mapped[JsonObject] = json_object_column()
    validation_report: Mapped[JsonObject] = json_object_column()
    failure_code: Mapped[str | None] = mapped_column(String(120))
    failure_detail: Mapped[str | None] = mapped_column(Text)
    resolved_by_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL")
    )
    resolved_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    resolution: Mapped[JsonObject] = json_object_column()
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")


class NodeLineageEvent(UuidPrimaryKeyMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "node_lineage_events"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        UniqueConstraint("workspace_id", "operation_id"),
        CheckConstraint(
            "event_type IN ('split', 'merge', 'crop')",
            name="node_lineage_event_type",
        ),
        Index("ix_node_lineage_events_workspace_occurred", "workspace_id", "occurred_at"),
    )

    operation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    event_type: Mapped[str] = mapped_column(String(16), nullable=False)
    actor_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False
    )
    device_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("devices.id", ondelete="SET NULL")
    )
    occurred_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    detail: Mapped[JsonObject] = json_object_column()


class NodeLineageMember(WorkspaceScopedMixin, Base):
    __tablename__ = "node_lineage_members"
    __table_args__ = (
        PrimaryKeyConstraint("event_id", "node_id", "role"),
        ForeignKeyConstraint(
            ["workspace_id", "event_id"],
            ["node_lineage_events.workspace_id", "node_lineage_events.id"],
            name="fk_nlm_workspace_event",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            name="fk_nlm_workspace_node",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "role IN ('source', 'target', 'result')",
            name="role",
        ),
        CheckConstraint("position >= 0", name="position"),
        UniqueConstraint("event_id", "role", "position"),
        Index("ix_node_lineage_members_node", "workspace_id", "node_id"),
    )

    event_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    node_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    snapshot: Mapped[JsonObject] = json_object_column()


class ObservationNodeLink(WorkspaceScopedMixin, Base):
    __tablename__ = "observation_node_links"
    __table_args__ = (
        PrimaryKeyConstraint("observation_id", "node_id"),
        ForeignKeyConstraint(
            ["workspace_id", "observation_id"],
            ["observations.workspace_id", "observations.id"],
            name="fk_onl_workspace_observation",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            name="fk_onl_workspace_node",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "lineage_event_id"],
            ["node_lineage_events.workspace_id", "node_lineage_events.id"],
            name="fk_onl_workspace_event",
            ondelete="RESTRICT",
        ),
        CheckConstraint(
            "role IN ('origin', 'split', 'merged', 'later')",
            name="role",
        ),
        CheckConstraint(
            "source_kind IN ('capture', 'model', 'user', 'lineage')",
            name="source_kind",
        ),
        Index("ix_observation_node_links_node", "workspace_id", "node_id"),
    )

    observation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    node_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    role: Mapped[str] = mapped_column(String(16), nullable=False)
    source_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    lineage_event_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    # See Observation.insert_xid.  Linked evidence joins must be visible in the
    # durable snapshot independently of the observation they reference.
    insert_xid: Mapped[str | None] = mapped_column(
        String(20),
        server_default=text("pg_current_xact_id()::text"),
    )


class MediaAsset(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "media_assets"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        Index(
            "uq_media_assets_workspace_original_sha256",
            "workspace_id",
            "sha256",
            unique=True,
            postgresql_where=text("original_asset_id IS NULL"),
        ),
        Index(
            "uq_media_assets_workspace_derivation_key",
            "workspace_id",
            "derivation_key",
            unique=True,
            postgresql_where=text("derivation_key IS NOT NULL"),
        ),
        CheckConstraint("octet_length(sha256) = 64", name="media_sha256_hex_length"),
        CheckConstraint("byte_size >= 0", name="media_nonnegative_size"),
        CheckConstraint(
            "status IN ('pending', 'available', 'quarantined', 'failed', 'deleted')",
            name="media_status",
        ),
    )

    sha256: Mapped[str] = mapped_column(String(64), nullable=False)
    storage_key: Mapped[str] = mapped_column(String(1024), nullable=False)
    mime_type: Mapped[str] = mapped_column(String(255), nullable=False)
    byte_size: Mapped[int] = mapped_column(BigInteger, nullable=False)
    width: Mapped[int | None] = mapped_column(Integer)
    height: Mapped[int | None] = mapped_column(Integer)
    duration_ms: Mapped[int | None] = mapped_column(BigInteger)
    status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", server_default="pending"
    )
    original_asset_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("media_assets.id", ondelete="RESTRICT")
    )
    # A transform identity, never an operation identity. Multiple retry attempts
    # of one approved split crop therefore converge on this one immutable asset.
    derivation_key: Mapped[str | None] = mapped_column(String(240))
    derivation: Mapped[JsonObject] = json_object_column()
    available_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ObservationMedia(WorkspaceScopedMixin, Base):
    __tablename__ = "observation_media"
    __table_args__ = (
        PrimaryKeyConstraint("observation_id", "media_asset_id"),
        ForeignKeyConstraint(
            ["workspace_id", "observation_id"],
            ["observations.workspace_id", "observations.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "media_asset_id"],
            ["media_assets.workspace_id", "media_assets.id"],
            ondelete="CASCADE",
        ),
        UniqueConstraint("observation_id", "position"),
    )

    observation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    media_asset_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    role: Mapped[str] = mapped_column(String(32), nullable=False, default="original")
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class Collection(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    """A flat, user-managed workspace grouping for catalogue nodes."""

    __tablename__ = "collections"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        UniqueConstraint("workspace_id", "normalized_name"),
        CheckConstraint("revision > 0", name="collection_positive_revision"),
        CheckConstraint("length(btrim(display_name)) > 0", name="collection_nonblank_display_name"),
    )

    display_name: Mapped[str] = mapped_column(String(240), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(240), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class SavedView(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    """A named workspace search, storing filters rather than results."""

    __tablename__ = "saved_views"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        UniqueConstraint("workspace_id", "normalized_name"),
        CheckConstraint("revision > 0", name="saved_view_positive_revision"),
        CheckConstraint("length(btrim(name)) > 0", name="saved_view_nonblank_name"),
    )

    name: Mapped[str] = mapped_column(String(80), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(240), nullable=False)
    query: Mapped[JsonObject] = json_object_column()
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")


class NodeCollectionMembership(WorkspaceScopedMixin, Base):
    """Workspace-safe many-to-many membership between one node and one collection."""

    __tablename__ = "node_collection_memberships"
    __table_args__ = (
        PrimaryKeyConstraint("workspace_id", "node_id", "collection_id"),
        ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "collection_id"],
            ["collections.workspace_id", "collections.id"],
            ondelete="RESTRICT",
        ),
        Index(
            "ix_node_collection_memberships_collection_node",
            "workspace_id",
            "collection_id",
            "node_id",
        ),
    )

    node_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    collection_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)


class Taxon(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "taxons"
    __table_args__ = (
        UniqueConstraint("workspace_id", "stable_key"),
        CheckConstraint("parent_id IS NULL OR parent_id <> id", name="taxon_not_own_parent"),
        CheckConstraint("revision > 0", name="taxon_positive_revision"),
        CheckConstraint("sort_order >= 0", name="taxon_nonnegative_sort_order"),
        CheckConstraint("origin IN ('seed', 'user', 'legacy')", name="taxon_category_origin"),
        CheckConstraint(
            "governance_state IN ('governed', 'legacy')", name="taxon_category_governance"
        ),
        Index(
            "uq_taxon_root_normalized_name",
            "workspace_id",
            "normalized_name",
            unique=True,
            postgresql_where=text("parent_id IS NULL AND governance_state = 'governed'"),
        ),
        Index(
            "uq_taxon_child_normalized_name",
            "workspace_id",
            "parent_id",
            "normalized_name",
            unique=True,
            postgresql_where=text("parent_id IS NOT NULL AND governance_state = 'governed'"),
        ),
    )

    parent_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("taxons.id", ondelete="RESTRICT"), index=True
    )
    stable_key: Mapped[str] = mapped_column(String(160), nullable=False)
    display_name: Mapped[str] = mapped_column(String(240), nullable=False)
    # Legacy ORM callers still construct Taxon directly.  Governed category
    # writes always supply the normalized identity; this neutral default keeps
    # old historical fixtures readable until they have been migrated.
    normalized_name: Mapped[str] = mapped_column(
        String(240), nullable=False, default="", server_default=""
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    sort_order: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    origin: Mapped[str] = mapped_column(
        String(16), nullable=False, default="legacy", server_default="legacy"
    )
    governance_state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="legacy", server_default="legacy"
    )
    localized_labels: Mapped[JsonObject] = json_object_column()
    synonyms: Mapped[list[object]] = json_list_column()
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    archive_operation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class CategoryPackInstallation(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    """The immutable manifest revision a workspace explicitly imported.

    Category packs intentionally do not make bundled data into migrations.  This
    small ledger is the durable record of the exact declarative catalogue that
    was accepted, without claiming ownership of ordinary user Categories.
    """

    __tablename__ = "category_pack_installations"
    __table_args__ = (
        UniqueConstraint("workspace_id", "pack_key"),
        CheckConstraint("ledger_revision > 0", name="category_pack_positive_ledger_revision"),
    )

    pack_key: Mapped[str] = mapped_column(String(80), nullable=False)
    manifest_revision: Mapped[str] = mapped_column(String(80), nullable=False)
    manifest_digest: Mapped[str] = mapped_column(String(64), nullable=False)
    ledger_revision: Mapped[int] = mapped_column(
        Integer, nullable=False, default=1, server_default="1"
    )
    installed_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    removed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    removed_operation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    last_account_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="SET NULL")
    )
    last_operation_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))


class AttributeDefinition(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "attribute_definitions"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        UniqueConstraint("workspace_id", "stable_key", "revision"),
        CheckConstraint("revision > 0", name="attribute_positive_revision"),
        CheckConstraint(
            "value_type IN ('text', 'number', 'boolean', 'enum', 'taxon', 'date', "
            "'interval', 'measurement', 'identifier', 'json')",
            name="attribute_value_type",
        ),
    )

    stable_key: Mapped[str] = mapped_column(String(160), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    display_name: Mapped[str] = mapped_column(String(240), nullable=False)
    value_type: Mapped[str] = mapped_column(String(24), nullable=False)
    value_schema: Mapped[JsonObject] = json_object_column()
    facetable: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    searchable: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    display_priority: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    search_weight: Mapped[Decimal] = mapped_column(
        Numeric(6, 3), nullable=False, default=Decimal("1.0"), server_default="1.0"
    )
    active_from: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    is_system: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )


class NodeKindAttribute(WorkspaceScopedMixin, Base):
    """Pins one definition revision to the archetypes where it can be used."""

    __tablename__ = "node_kind_attributes"
    __table_args__ = (
        PrimaryKeyConstraint("workspace_id", "node_kind_id", "attribute_definition_id"),
        ForeignKeyConstraint(
            ["workspace_id", "node_kind_id"],
            ["node_kinds.workspace_id", "node_kinds.id"],
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "attribute_definition_id"],
            ["attribute_definitions.workspace_id", "attribute_definitions.id"],
            ondelete="CASCADE",
        ),
        Index("ix_node_kind_attributes_definition", "attribute_definition_id"),
    )

    node_kind_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    attribute_definition_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )


class TaxonAttribute(WorkspaceScopedMixin, Base):
    __tablename__ = "taxon_attributes"
    __table_args__ = (PrimaryKeyConstraint("taxon_id", "attribute_definition_id"),)

    taxon_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("taxons.id", ondelete="CASCADE"), nullable=False
    )
    attribute_definition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("attribute_definitions.id", ondelete="CASCADE"),
        nullable=False,
    )
    importance: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    inherited: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    required: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )


class NodeTaxonValue(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "node_taxon_values"
    __table_args__ = (
        CheckConstraint(
            "review_state IN ('proposed', 'accepted', 'edited', 'rejected', 'superseded')",
            name="node_taxon_review_state",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="node_taxon_confidence",
        ),
        Index(
            "uq_node_taxon_current",
            "node_id",
            "taxon_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        Index(
            "ix_node_taxon_pending_review_nodes",
            "workspace_id",
            "node_id",
            postgresql_where=text("is_current AND review_state = 'proposed'"),
        ),
        Index(
            "ix_node_taxon_current_reverse",
            "workspace_id",
            "taxon_id",
            "node_id",
            postgresql_where=text("is_current"),
        ),
    )

    node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False
    )
    taxon_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("taxons.id", ondelete="RESTRICT"), nullable=False
    )
    source_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    review_state: Mapped[str] = mapped_column(
        String(20), nullable=False, default="proposed", server_default="proposed"
    )
    evidence_observation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("observations.id", ondelete="SET NULL")
    )
    stage_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("stage_runs.id", ondelete="SET NULL")
    )
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("node_taxon_values.id", ondelete="SET NULL")
    )
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )


class NodeAttributeValue(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "node_attribute_values"
    __table_args__ = (
        CheckConstraint(
            "review_state IN ('proposed', 'accepted', 'edited', 'rejected', 'superseded')",
            name="node_attribute_review_state",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="node_attribute_confidence",
        ),
        Index(
            "uq_node_attribute_current",
            "node_id",
            "attribute_definition_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        Index("ix_node_attribute_normalized_text", "normalized_text"),
        Index("ix_node_attribute_number", "numeric_value"),
        Index(
            "ix_node_attribute_pending_review_nodes",
            "workspace_id",
            "node_id",
            postgresql_where=text("is_current AND review_state = 'proposed'"),
        ),
    )

    node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False
    )
    attribute_definition_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("attribute_definitions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    value: Mapped[JsonValue] = mapped_column(JSONB, nullable=False)
    normalized_text: Mapped[str | None] = mapped_column(Text)
    numeric_value: Mapped[Decimal | None] = mapped_column(Numeric)
    boolean_value: Mapped[bool | None] = mapped_column(Boolean)
    date_value: Mapped[date | None] = mapped_column(Date)
    unit: Mapped[str | None] = mapped_column(String(40))
    source_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    review_state: Mapped[str] = mapped_column(
        String(20), nullable=False, default="proposed", server_default="proposed"
    )
    evidence_observation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("observations.id", ondelete="SET NULL")
    )
    stage_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("stage_runs.id", ondelete="SET NULL")
    )
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("node_attribute_values.id", ondelete="SET NULL")
    )
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )


class NodeFieldValue(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    """Versioned values for core fields such as title, description, and search text."""

    __tablename__ = "node_field_values"
    __table_args__ = (
        CheckConstraint(
            "review_state IN ('proposed', 'accepted', 'edited', 'rejected', 'superseded')",
            name="node_field_review_state",
        ),
        Index(
            "uq_node_field_current",
            "node_id",
            "field_key",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        Index(
            "ix_node_field_pending_review_nodes",
            "workspace_id",
            "node_id",
            postgresql_where=text("is_current AND review_state = 'proposed'"),
        ),
        Index(
            "ix_node_field_transcript_history",
            "workspace_id",
            "node_id",
            "field_key",
            text("created_at DESC"),
            text("id DESC"),
            postgresql_where=text("field_key = 'transcription' AND jsonb_typeof(value) = 'string'"),
        ),
    )

    node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False
    )
    field_key: Mapped[str] = mapped_column(String(80), nullable=False)
    value: Mapped[JsonValue] = mapped_column(JSONB, nullable=False)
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
        UUID(as_uuid=True), ForeignKey("node_field_values.id", ondelete="SET NULL")
    )
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )


class NodeDecompositionProposal(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "node_decomposition_proposals"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            name="fk_ndp_workspace_node",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "evidence_observation_id"],
            ["observations.workspace_id", "observations.id"],
            name="fk_ndp_workspace_observation",
            ondelete="CASCADE",
        ),
        CheckConstraint(
            "review_state IN ('proposed', 'accepted', 'edited', 'rejected', 'superseded')",
            name="review_state",
        ),
        CheckConstraint(
            "confidence IS NULL OR (confidence >= 0 AND confidence <= 1)",
            name="confidence",
        ),
        CheckConstraint(
            "jsonb_typeof(items) = 'array' AND jsonb_array_length(items) BETWEEN 2 AND 50",
            name="item_count",
        ),
        Index(
            "uq_node_decomposition_current",
            "node_id",
            "evidence_observation_id",
            unique=True,
            postgresql_where=text("is_current"),
        ),
        Index(
            "ix_node_decomposition_pending_review_nodes",
            "workspace_id",
            "node_id",
            postgresql_where=text("is_current AND review_state = 'proposed'"),
        ),
    )

    node_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    evidence_observation_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    stage_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("stage_runs.id", name="fk_ndp_stage_run", ondelete="SET NULL"),
    )
    items: Mapped[list[object]] = mapped_column(JSONB, nullable=False)
    confidence: Mapped[Decimal | None] = mapped_column(Numeric(5, 4))
    source_kind: Mapped[str] = mapped_column(String(32), nullable=False)
    review_state: Mapped[str] = mapped_column(String(20), nullable=False)
    validation_report: Mapped[JsonObject] = json_object_column()
    supersedes_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey(
            "node_decomposition_proposals.id",
            name="fk_ndp_supersedes",
            ondelete="SET NULL",
        ),
    )
    is_current: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )


class Tag(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "tags"
    __table_args__ = (UniqueConstraint("workspace_id", "normalized_name"),)

    name: Mapped[str] = mapped_column(String(160), nullable=False)
    normalized_name: Mapped[str] = mapped_column(String(160), nullable=False)
    colour: Mapped[str | None] = mapped_column(String(32))


class NodeTag(WorkspaceScopedMixin, Base):
    __tablename__ = "node_tags"
    __table_args__ = (
        PrimaryKeyConstraint("node_id", "tag_id"),
        Index(
            "ix_node_tag_pending_review_nodes",
            "workspace_id",
            "node_id",
            postgresql_where=text("review_state = 'proposed'"),
        ),
    )

    node_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("nodes.id", ondelete="CASCADE"), nullable=False
    )
    tag_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tags.id", ondelete="CASCADE"), nullable=False
    )
    source_kind: Mapped[str] = mapped_column(String(32), nullable=False, default="user")
    review_state: Mapped[str] = mapped_column(String(20), nullable=False, default="accepted")


class ReviewDecision(UuidPrimaryKeyMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "review_decisions"
    __table_args__ = (
        CheckConstraint(
            "decision IN ('accept', 'edit', 'reject', 'supersede', 'good_enough')",
            name="review_decision",
        ),
        Index("ix_review_decisions_subject", "subject_type", "subject_id", "decided_at"),
    )

    subject_type: Mapped[str] = mapped_column(String(80), nullable=False)
    subject_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    decision: Mapped[str] = mapped_column(String(20), nullable=False)
    reviewer_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False
    )
    before_value: Mapped[JsonValue | None] = mapped_column(JSONB)
    after_value: Mapped[JsonValue | None] = mapped_column(JSONB)
    note: Mapped[str | None] = mapped_column(Text)
    decided_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
