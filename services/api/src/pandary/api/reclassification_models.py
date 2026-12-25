import unicodedata
import uuid
from collections.abc import Sequence
from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_MAX_RECLASSIFICATION_ATTRIBUTES = 30
_MAX_RECLASSIFICATION_TAGS = 20
_MAX_RECLASSIFICATION_TAXONOMY_PATHS = 5
_MAX_RECLASSIFICATION_TAXONOMY_DEPTH = 8


class NodeReclassificationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=1, max_length=200)
    observation_id: uuid.UUID
    correction_note: str | None = Field(default=None, max_length=2_000)
    profile_revision_id: uuid.UUID | None = None

    @field_validator("correction_note", mode="before")
    @classmethod
    def normalise_correction_note(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("Correction note must be text")
        normalised = unicodedata.normalize("NFC", value).strip()
        return normalised or None


class ReclassificationEvidenceMediaView(BaseModel):
    media_asset_id: uuid.UUID
    mime_type: str
    role: str
    position: int


class ReclassificationFieldOverrides(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(default=None, max_length=1_000)
    description: str | None = Field(default=None, max_length=20_000)
    search_description: str | None = Field(default=None, max_length=20_000)

    @model_validator(mode="after")
    def validate_nonempty_present_values(self) -> ReclassificationFieldOverrides:
        for field_name in self.model_fields_set:
            value = getattr(self, field_name)
            if value is not None and not value.strip():
                raise ValueError(f"{field_name} must contain text or be null to remove it")
        return self


class ReclassificationAttributeOverride(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=160)
    value: Any
    unit: str | None = Field(default=None, max_length=40)

    @field_validator("key", mode="before")
    @classmethod
    def normalise_key(cls, value: object) -> str:
        if not isinstance(value, str):
            raise ValueError("Attribute keys must be text")
        normalised = value.strip().casefold().replace(" ", "_")
        if not normalised:
            raise ValueError("Attribute keys must be text")
        return normalised

    @field_validator("unit", mode="before")
    @classmethod
    def normalise_unit(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("Attribute units must be text")
        normalised = value.strip()
        return normalised or None


class ReclassificationOverrides(BaseModel):
    model_config = ConfigDict(extra="forbid")

    fields: ReclassificationFieldOverrides | None = None
    attributes: list[ReclassificationAttributeOverride] | None = Field(
        default=None, max_length=_MAX_RECLASSIFICATION_ATTRIBUTES
    )
    taxonomy_paths: list[list[str]] | None = Field(
        default=None, max_length=_MAX_RECLASSIFICATION_TAXONOMY_PATHS
    )
    tags: list[str] | None = Field(default=None, max_length=_MAX_RECLASSIFICATION_TAGS)

    @field_validator("taxonomy_paths", mode="after")
    @classmethod
    def normalise_taxonomy_paths(
        cls, value: Sequence[Sequence[object]] | None
    ) -> list[list[str]] | None:
        if value is None:
            return None
        normalised_paths: list[list[str]] = []
        for path in value:
            if not (1 <= len(path) <= _MAX_RECLASSIFICATION_TAXONOMY_DEPTH):
                raise ValueError("Each taxonomy path must contain between 1 and 8 labels")
            normalised: list[str] = []
            for part in path:
                if not isinstance(part, str) or not (cleaned := part.strip()):
                    raise ValueError("Taxonomy labels must be non-empty text")
                if len(cleaned) > 240:
                    raise ValueError("Taxonomy labels must be at most 240 characters")
                normalised.append(cleaned)
            normalised_paths.append(normalised)
        if len({tuple(path) for path in normalised_paths}) != len(normalised_paths):
            raise ValueError("Taxonomy paths must be unique")
        return normalised_paths

    @field_validator("tags", mode="after")
    @classmethod
    def normalise_tags(cls, value: Sequence[object] | None) -> list[str] | None:
        if value is None:
            return None
        normalised: list[str] = []
        seen: set[str] = set()
        for tag in value:
            if not isinstance(tag, str) or not (cleaned := tag.strip()):
                raise ValueError("Tags must be non-empty text")
            if len(cleaned) > 160:
                raise ValueError("Tags must be at most 160 characters")
            key = cleaned.casefold()
            if key in seen:
                raise ValueError("Tags must be unique")
            seen.add(key)
            normalised.append(cleaned)
        return normalised

    @model_validator(mode="after")
    def validate_unique_attribute_keys(self) -> ReclassificationOverrides:
        if "attributes" in self.model_fields_set and self.attributes is None:
            raise ValueError("attributes must be an array when supplied")
        if self.attributes is None:
            return self
        keys = [attribute.key for attribute in self.attributes]
        if len(keys) != len(set(keys)):
            raise ValueError("Attribute override keys must be unique")
        return self


class NodeReclassificationDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: uuid.UUID
    expected_version: int = Field(ge=1)
    decision: Literal["accept", "reject"]
    overrides: ReclassificationOverrides | None = None
    note: str | None = Field(default=None, max_length=2_000)

    @field_validator("note", mode="before")
    @classmethod
    def normalise_note(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("Decision note must be text")
        normalised = unicodedata.normalize("NFC", value).strip()
        return normalised or None

    @model_validator(mode="after")
    def only_accept_may_override(self) -> NodeReclassificationDecisionRequest:
        if self.decision == "reject" and self.overrides is not None:
            raise ValueError("Overrides are valid only when accepting a reclassification")
        return self


class NodeReclassificationView(BaseModel):
    id: uuid.UUID
    node_id: uuid.UUID
    node_title: str = ""
    node_kind: str = ""
    representative_media_id: uuid.UUID | None = None
    representative_media_url: str | None = None
    source_observation_id: uuid.UUID
    source_processing_run_id: uuid.UUID | None
    processing_run_id: uuid.UUID
    profile_revision_id: uuid.UUID
    state: str
    correction_note: str | None
    evidence_media: list[ReclassificationEvidenceMediaView]
    baseline_node_version: int
    baseline_snapshot: dict[str, object]
    candidate_snapshot: dict[str, object]
    validation_report: dict[str, object]
    failure_code: str | None
    failure_detail: str | None
    resolved_by_account_id: uuid.UUID | None = None
    resolved_at: datetime | None = None
    resolution: dict[str, object] = Field(default_factory=dict)
    version: int
    created_at: datetime
    updated_at: datetime
    reused: bool = False


class NodeReclassificationList(BaseModel):
    reclassifications: list[NodeReclassificationView]
    total: int = 0
    next_cursor: str | None = None
    has_more: bool = False
