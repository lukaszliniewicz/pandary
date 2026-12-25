"""Bounded, source-linked document extraction and correction contracts."""

from __future__ import annotations

import re
import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

_SHA = r"^[0-9a-fA-F]{64}$"
_METADATA_KEYS = frozenset(
    {
        "document_date",
        "issuer",
        "reference",
        "invoice_number",
        "due_date",
        "total",
        "currency",
        "document_type",
    }
)


class SourcePage(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page_id: str = Field(min_length=1, max_length=160)
    observation_id: uuid.UUID
    media_asset_id: uuid.UUID
    original_sha256: str = Field(pattern=_SHA)
    pdf_page_number: int | None = Field(default=None, ge=1)
    position: int = Field(ge=0)
    image_sha256: str | None = Field(default=None, pattern=_SHA)
    render_recipe: str | None = Field(default=None, max_length=160)


class DocumentPageInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    page_id: str = Field(min_length=1, max_length=160)
    status: Literal["readable", "blank", "unreadable"]
    html: str = Field(default="", max_length=200_000)
    uncertainties: list[str] = Field(default_factory=list, max_length=100)

    @field_validator("uncertainties")
    @classmethod
    def bounded_uncertainties(cls, value: list[str]) -> list[str]:
        if any(len(item) > 1000 for item in value):
            raise ValueError("An uncertainty exceeds 1000 characters")
        return value


class MetadataValue(BaseModel):
    model_config = ConfigDict(extra="forbid")
    value: str = Field(strict=True, max_length=2000)
    source_page_ids: list[str] = Field(min_length=1, max_length=32)

    @field_validator("source_page_ids")
    @classmethod
    def unique_source_pages(cls, value: list[str]) -> list[str]:
        if len(set(value)) != len(value):
            raise ValueError("Metadata source page IDs must be unique")
        return value


class DocumentPayload(BaseModel):
    model_config = ConfigDict(extra="forbid")
    schema_: Literal["pandary.document.v1"] = Field(alias="schema")
    pages: list[DocumentPageInput] = Field(min_length=1, max_length=32)
    metadata: dict[str, MetadataValue] = Field(default_factory=dict)

    @model_validator(mode="after")
    def validate_provenance(self) -> DocumentPayload:
        page_ids = [page.page_id for page in self.pages]
        if len(set(page_ids)) != len(page_ids):
            raise ValueError("Page IDs must be unique")
        if set(self.metadata) - _METADATA_KEYS:
            raise ValueError("Unknown document metadata key")
        for key, field in self.metadata.items():
            if any(page_id not in page_ids for page_id in field.source_page_ids):
                raise ValueError(f"{key} refers to an unknown source page")
            if key == "total" and (
                not isinstance(field.value, str)
                or not re.fullmatch(r"-?\d+(?:\.\d+)?", field.value)
            ):
                raise ValueError("total must be an exact decimal string")
        return self


class DocumentRevisionView(BaseModel):
    id: uuid.UUID
    node_id: uuid.UUID
    supersedes_id: uuid.UUID | None
    stage_run_id: uuid.UUID | None
    source_kind: str
    review_state: str
    is_current: bool
    completeness: str
    created_at: datetime
    source_digest: str
    recipe: str
    source_manifest: list[SourcePage]
    metadata: dict[str, MetadataValue]
    page_count: int = 0
    pages: list[dict[str, object]]
    plain_text: str


class DocumentView(BaseModel):
    current: DocumentRevisionView | None
    revisions: list[DocumentRevisionView]
    pending_revisions: list[DocumentRevisionView]


class DocumentCorrection(BaseModel):
    model_config = ConfigDict(extra="forbid")
    operation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    expected_version: int = Field(ge=1)
    source_revision_id: uuid.UUID
    payload: DocumentPayload
