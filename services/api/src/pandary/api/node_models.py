import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from pandary.api.patching import reject_explicit_nulls
from pandary.documents.contracts import DocumentView
from pandary.domain.parts import LeftAs


class BreadcrumbPart(BaseModel):
    id: uuid.UUID
    name: str | None
    kind_key: str
    code: str | None = None


class NodeKindView(BaseModel):
    id: uuid.UUID
    key: str
    display_name: str
    icon: str | None
    suggests_children: bool
    label_by_default: bool
    usually_portable: bool
    is_structural: bool
    is_system: bool
    version: int
    archived_at: datetime | None


class NodeKindCreate(BaseModel):
    """The intentionally small editable surface for workspace place types."""

    model_config = ConfigDict(extra="forbid")

    stable_key: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$", min_length=1, max_length=80)
    display_name: str = Field(min_length=1, max_length=120)
    icon: str | None = Field(
        default=None,
        pattern=r"^[a-z0-9][a-z0-9-]*$",
        max_length=80,
    )
    suggests_children: bool = False
    label_by_default: bool = False
    usually_portable: bool = False
    is_structural: bool = False

    @field_validator("display_name")
    @classmethod
    def normalise_display_name(cls, value: str) -> str:
        normalised = value.strip()
        if not normalised:
            raise ValueError("Display name must not be blank")
        return normalised


class NodeKindPatch(BaseModel):
    """A type keeps its canonical key and provenance for its whole lifecycle."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    display_name: str | None = Field(default=None, min_length=1, max_length=120)
    icon: str | None = Field(
        default=None,
        pattern=r"^[a-z0-9][a-z0-9-]*$",
        max_length=80,
    )
    suggests_children: bool | None = None
    label_by_default: bool | None = None
    usually_portable: bool | None = None
    is_structural: bool | None = None

    @field_validator("display_name")
    @classmethod
    def normalise_optional_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalised = value.strip()
        if not normalised:
            raise ValueError("Display name must not be blank")
        return normalised

    @model_validator(mode="after")
    def requires_a_change(self) -> NodeKindPatch:
        if not (
            set(self.model_fields_set)
            - {
                "expected_version",
            }
        ):
            raise ValueError("At least one editable place-type field is required")
        return self

    @model_validator(mode="after")
    def _no_null_for_required_columns(self) -> NodeKindPatch:
        reject_explicit_nulls(
            self,
            "display_name",
            "is_structural",
            "label_by_default",
            "suggests_children",
            "usually_portable",
        )
        return self


class NodeKindLifecycleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)


class NodeListItem(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    kind: NodeKindView
    title: str | None
    title_suggested: bool = False
    record_state: str
    version: int
    representative_media_id: uuid.UUID | None = None
    code: str | None = None
    is_container: bool = False
    created_at: datetime
    updated_at: datetime


class ObservationMediaView(BaseModel):
    id: uuid.UUID
    mime_type: str
    byte_size: int
    width: int | None = Field(ge=1)
    height: int | None = Field(ge=1)
    role: str
    position: int
    url: str


class ObservationView(BaseModel):
    id: uuid.UUID
    kind: str
    raw_user_text: str | None
    barcode_value: str | None
    captured_at: datetime | None
    received_at: datetime
    media: list[ObservationMediaView]
    processing_eligible: bool = False


class AttributeValueView(BaseModel):
    id: uuid.UUID
    key: str
    display_name: str
    value: object
    unit: str | None = None
    source_kind: str
    confidence: float | None
    review_state: str


class TaxonValueView(BaseModel):
    id: uuid.UUID
    taxon_id: uuid.UUID
    display_name: str
    full_path: list[str]
    stable_key: str
    archived_at: datetime | None
    governance_state: str
    origin: str
    source_kind: str
    confidence: float | None
    review_state: str


class NodeCollectionView(BaseModel):
    id: uuid.UUID
    display_name: str
    normalized_name: str
    revision: int
    archived_at: datetime | None


class NodeCollectionsView(BaseModel):
    node_id: uuid.UUID
    collection_membership_version: int
    collections: list[NodeCollectionView]


class TagValueView(BaseModel):
    id: uuid.UUID
    name: str
    source_kind: str
    review_state: str
    # Identifier accepted by POST /review/decisions for this tag assignment.
    proposal_id: uuid.UUID | None = None


class FieldValueView(BaseModel):
    id: uuid.UUID
    field_key: str
    value: object
    source_kind: str
    confidence: float | None
    review_state: str
    evidence_observation_id: uuid.UUID | None
    stage_run_id: uuid.UUID | None
    supersedes_id: uuid.UUID | None


class TranscriptHistoryEntryView(BaseModel):
    id: uuid.UUID
    observation_id: uuid.UUID | None
    value: str
    source_kind: str
    confidence: float | None
    review_state: str
    stage_run_id: uuid.UUID | None
    supersedes_id: uuid.UUID | None
    is_current: bool
    created_at: datetime
    transcript_kind: Literal["generated", "user_correction", "other"]


class LabelView(BaseModel):
    # Preserve the published schema name when other routes also define LabelView.
    __module__ = "pandary.api.nodes"

    id: uuid.UUID
    token: uuid.UUID
    human_code: str
    payload: str
    template_revision: str
    marking_method: Literal["unrecorded", "printed", "handwritten"]
    version: int
    status: str


class NodeBookView(BaseModel):
    binding_id: uuid.UUID
    edition_id: uuid.UUID
    work_id: uuid.UUID | None
    title: str | None
    subtitle: str | None
    work_title: str | None
    source_kind: str
    review_state: str


class NodeLineageMemberView(BaseModel):
    node_id: uuid.UUID
    role: Literal["source", "target", "result"]
    position: int
    snapshot: dict[str, object]


class NodeLineageEventView(BaseModel):
    id: uuid.UUID
    event_type: Literal["split", "merge", "crop"]
    occurred_at: datetime
    detail: dict[str, object]
    members: list[NodeLineageMemberView]


class CropDerivativeStatusView(BaseModel):
    """Safe delivery state for a crop accepted as part of a split result."""

    state: Literal["pending", "ready", "fallback", "superseded"]
    lineage_event_id: uuid.UUID | None
    source_media_id: uuid.UUID | None
    derivative_media_id: uuid.UUID | None
    active_representative: bool
    outbox_event_id: uuid.UUID | None
    outbox_state: (
        Literal["pending", "publishing", "published", "completed", "retry_wait", "dead_letter"]
        | None
    )
    attempts: int = Field(ge=0)
    retry_generation: int = Field(ge=0)
    next_attempt_at: datetime | None
    failure_code: str | None = Field(max_length=120)
    retryable: bool


class NodeProcessingRunView(BaseModel):
    """Server-owned processing state for one ordinary node run."""

    id: uuid.UUID
    observation_id: uuid.UUID | None
    state: str
    source: Literal["ingestion", "node_process", "rerun"]
    origin: Literal["automatic", "manual"]
    requested_at: datetime
    started_at: datetime | None
    completed_at: datetime | None
    updated_at: datetime
    retry_allowed: bool


class NodeProcessingSummary(BaseModel):
    """Latest server processing run, plus any still-active run."""

    active_run: NodeProcessingRunView | None = None
    latest_run: NodeProcessingRunView | None = None
    has_unrepresented_active_run: bool = False


class NodeDetail(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    kind: NodeKindView
    provisional_name: str | None
    display_title: str | None
    display_title_suggested: bool = False
    description: str | None
    display_description: str | None = None
    display_description_suggested: bool = False
    record_state: str
    holds_items: bool = False
    is_container: bool = False
    is_part: bool = False
    # Where a part goes when it is taken out: the place it was kept in before.
    kept_before_id: uuid.UUID | None = None
    part_count: int = 0
    # Something is or was a part of it, so there is a list to ask for.
    had_parts: bool = False
    left_as: LeftAs | None = None
    code: str | None = None
    former_codes: list[str] = Field(default_factory=list)
    processing_summary: NodeProcessingSummary = Field(default_factory=NodeProcessingSummary)
    version: int
    collection_membership_version: int
    collections: list[NodeCollectionView] = Field(default_factory=list)
    properties: dict[str, object]
    representative_media_id: uuid.UUID | None
    representative_media_source: Literal["manual", "automatic", "unknown"] | None
    crop_derivative_status: CropDerivativeStatusView | None = None
    breadcrumb: list[BreadcrumbPart]
    direct_child_count: int
    observations: list[ObservationView]
    photo_order: list[uuid.UUID] = Field(default_factory=list)
    attributes: list[AttributeValueView]
    taxons: list[TaxonValueView]
    tags: list[TagValueView] = Field(default_factory=list)
    field_values: list[FieldValueView]
    transcript_history: list[TranscriptHistoryEntryView] = Field(default_factory=list)
    transcript_history_count: int = 0
    transcript_history_truncated: bool = False
    labels: list[LabelView]
    book: NodeBookView | None
    document: DocumentView | None = None
    lineage_events: list[NodeLineageEventView] = Field(default_factory=list)
    created_at: datetime
    updated_at: datetime
    archived_at: datetime | None


class NodeCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    operation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    parent_id: uuid.UUID | None = None
    kind_key: str = Field(default="item", min_length=1, max_length=80)
    provisional_name: str | None = Field(default=None, max_length=320)
    description: str | None = Field(default=None, max_length=100_000)
    properties: dict[str, object] = Field(default_factory=dict)
    holds_items: bool = False


class NodeUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    expected_version: int = Field(ge=1)
    kind_key: str | None = Field(default=None, min_length=1, max_length=80)
    provisional_name: str | None = Field(default=None, max_length=320)
    description: str | None = Field(default=None, max_length=100_000)
    properties: dict[str, object] | None = None


class NodeMove(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    expected_version: int = Field(ge=1)
    new_parent_id: uuid.UUID | None = None
    as_part: bool = False
    reason: str | None = Field(default=None, max_length=320)
    occurred_at: datetime | None = None


class NodeRepresentativeMediaUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    expected_version: int = Field(ge=1)
    media_asset_id: uuid.UUID | None = None


class NodePhotoOrderUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    expected_version: int = Field(ge=1)
    photo_order: list[uuid.UUID]

    @field_validator("photo_order")
    @classmethod
    def reject_duplicate_photo_ids(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(value) != len(set(value)):
            raise ValueError("photo_order must not contain duplicate IDs")
        return value


class NodeEvidenceAttach(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    media_asset_id: uuid.UUID
    client_operation_id: uuid.UUID
    raw_user_text: str | None = Field(default=None, max_length=100_000)


class NodeObservationAppend(BaseModel):
    model_config = ConfigDict(extra="forbid")

    observation_id: uuid.UUID
    client_operation_id: uuid.UUID
    raw_user_text: str | None = Field(default=None, max_length=100_000)
    media_asset_ids: list[uuid.UUID] = Field(default_factory=list, max_length=33)
    captured_at: datetime | None = None
    #: It asks for something to be done, instead of describing the thing.
    is_request: bool = False

    @field_validator("media_asset_ids")
    @classmethod
    def reject_duplicate_media_ids(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        if len(value) != len(set(value)):
            raise ValueError("media_asset_ids must not contain duplicate IDs")
        return value

    @field_validator("captured_at")
    @classmethod
    def require_aware_captured_at(cls, value: datetime | None) -> datetime | None:
        if value is not None and value.utcoffset() is None:
            raise ValueError("captured_at must include a timezone")
        return value

    @model_validator(mode="after")
    def require_evidence(self) -> NodeObservationAppend:
        if not self.media_asset_ids and not (self.raw_user_text and self.raw_user_text.strip()):
            raise ValueError("At least one media asset or nonblank raw_user_text is required")
        return self


class DeletedNodeView(BaseModel):
    node_id: uuid.UUID
    display_name: str | None
    version: int
    deleted_at: datetime
    purge_after: datetime


class DeletedNodePage(BaseModel):
    items: list[DeletedNodeView]
    total: int
    next_cursor: str | None
    has_more: bool


class NodeList(BaseModel):
    nodes: list[NodeListItem]
    total: int
    limit: int
    offset: int
    has_more: bool


class TombstoneReceipt(BaseModel):
    """A bounded deletion-cycle receipt that never exposes a deleted node's content."""

    tombstone_id: uuid.UUID
    node_id: uuid.UUID
    state: Literal["active", "restored"]
    deleted_at: datetime
    deletion_version: int
    purge_after: datetime
    restored_at: datetime | None
    restoration_version: int | None
