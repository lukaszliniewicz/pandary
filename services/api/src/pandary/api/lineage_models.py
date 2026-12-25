from __future__ import annotations

import uuid
from decimal import Decimal
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from pandary.media.derivatives import CropIntentError, crop_intent_from_request


class CropRectInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    x: Decimal = Field(ge=0, le=1, max_digits=9, decimal_places=8)
    y: Decimal = Field(ge=0, le=1, max_digits=9, decimal_places=8)
    width: Decimal = Field(gt=0, le=1, max_digits=9, decimal_places=8)
    height: Decimal = Field(gt=0, le=1, max_digits=9, decimal_places=8)


class SplitPartCropInput(BaseModel):
    """One optional display crop for one split result, in normalized orientation."""

    model_config = ConfigDict(extra="forbid")

    source_media_id: uuid.UUID
    rect: CropRectInput
    coordinate_space: Literal["normalized_orientation_v1"]


class SplitPartInput(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    proposal_position: int | None = Field(default=None, ge=0, le=49)
    kind_key: str | None = Field(default=None, min_length=1, max_length=80)
    provisional_name: str | None = Field(default=None, max_length=320)
    description: str | None = Field(default=None, max_length=100_000)
    quantity: int | None = Field(default=None, ge=1, le=1_000_000)
    representative_media_id: uuid.UUID | None = None
    media_asset_ids: list[uuid.UUID] | None = Field(default=None, min_length=1, max_length=50)
    crop: SplitPartCropInput | None = None

    @field_validator("media_asset_ids")
    @classmethod
    def validate_media_asset_ids(cls, value: list[uuid.UUID] | None) -> list[uuid.UUID] | None:
        if value is not None and len(set(value)) != len(value):
            raise ValueError("Split result media asset IDs must be unique")
        return value


class NodeSplitRequest(BaseModel):
    operation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    expected_version: int = Field(ge=1)
    proposal_id: uuid.UUID | None = None
    inherit_source_facts: bool = False
    parts: list[SplitPartInput] = Field(min_length=2, max_length=50)
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_parts(self) -> NodeSplitRequest:
        identifiers = [part.id for part in self.parts]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError("Every split result requires a unique node ID")
        positions = [
            part.proposal_position for part in self.parts if part.proposal_position is not None
        ]
        if len(set(positions)) != len(positions):
            raise ValueError("A proposed item group can be used only once")
        if self.proposal_id is None and positions:
            raise ValueError("proposal_position requires proposal_id")
        for part in self.parts:
            # An explicit photo set without a cover or crop makes its first photo the
            # manual cover.  A crop keeps the asynchronous crop as the cover source.
            if (
                part.media_asset_ids is not None
                and part.representative_media_id is None
                and part.crop is None
            ):
                part.representative_media_id = part.media_asset_ids[0]
            if part.crop is None:
                continue
            if part.representative_media_id is not None:
                raise ValueError(
                    "A split result cannot choose a representative and request a crop together"
                )
            try:
                canonical = crop_intent_from_request(part.crop.model_dump(mode="python"))
            except CropIntentError as error:
                raise ValueError(str(error)) from error
            # The idempotency digest and immutable lineage event must not vary with
            # equivalent JSON spellings such as 0.5, 0.50, or 5e-1.
            part.crop = SplitPartCropInput.model_validate(canonical.detail())
        return self


class NodeCropRequest(BaseModel):
    """One display crop for an existing record, in normalized orientation."""

    operation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    expected_version: int = Field(ge=1)
    crop: SplitPartCropInput

    @model_validator(mode="after")
    def validate_crop(self) -> NodeCropRequest:
        try:
            canonical = crop_intent_from_request(self.crop.model_dump(mode="python"))
        except CropIntentError as error:
            raise ValueError(str(error)) from error
        # The idempotency digest and stored lineage intent must not vary with
        # equivalent JSON spellings such as 0.5, 0.50, or 5e-1.
        self.crop = SplitPartCropInput.model_validate(canonical.detail())
        return self


class MergeSourceInput(BaseModel):
    id: uuid.UUID
    expected_version: int = Field(ge=1)


class NodeMergeRequest(BaseModel):
    operation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    expected_version: int = Field(ge=1)
    sources: list[MergeSourceInput] = Field(min_length=1, max_length=49)
    combine_quantity: bool = True
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_sources(self) -> NodeMergeRequest:
        identifiers = [source.id for source in self.sources]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError("Every merge source must be unique")
        return self


class NodeLineageResult(BaseModel):
    event_id: uuid.UUID
    operation_id: uuid.UUID
    event_type: Literal["split", "merge", "crop"]
    source_node_ids: list[uuid.UUID]
    result_node_ids: list[uuid.UUID]
    target_node_id: uuid.UUID | None = None
