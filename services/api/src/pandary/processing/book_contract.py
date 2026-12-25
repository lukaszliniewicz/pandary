"""Bounded, evidence-only book edition proposal values."""

from __future__ import annotations

from typing import Any, Self

from pydantic import BaseModel, ConfigDict, Field, ValidationError, field_validator, model_validator

from pandary.books.isbn import InvalidIsbnError, parse_isbn
from pandary.books.models import IdentifierScheme


class BookContributorProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=500)
    role: str = Field(min_length=1, max_length=80)
    credited_as: str | None = Field(default=None, max_length=500)

    @field_validator("name", "role", "credited_as")
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        result = value.strip()
        if not result:
            raise ValueError("must be nonblank")
        return result


class BookIdentifierProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    scheme: IdentifierScheme
    value: str = Field(min_length=1, max_length=256)

    @model_validator(mode="after")
    def normalize(self) -> Self:
        self.value = self.value.strip()
        if not self.value:
            raise ValueError("identifier must be nonblank")
        if self.scheme in {IdentifierScheme.ISBN_10, IdentifierScheme.ISBN_13}:
            try:
                parsed = parse_isbn(self.value)
            except InvalidIsbnError as error:
                raise ValueError(str(error)) from error
            if self.scheme is IdentifierScheme.ISBN_10:
                if parsed.isbn10 is None:
                    raise ValueError("This ISBN-13 has no ISBN-10 representation")
                self.value = parsed.isbn10
            else:
                self.value = parsed.isbn13
        return self


class BookProposal(BaseModel):
    model_config = ConfigDict(extra="forbid")

    title: str = Field(min_length=1, max_length=1000)
    subtitle: str | None = Field(default=None, max_length=1000)
    publisher: str | None = Field(default=None, max_length=500)
    publication_date_text: str | None = Field(default=None, max_length=160)
    languages: list[str] = Field(default_factory=list, max_length=20)
    contributors: list[BookContributorProposal] = Field(default_factory=list, max_length=30)
    identifiers: list[BookIdentifierProposal] = Field(default_factory=list, max_length=30)
    page_count: int | None = Field(default=None, ge=1)
    physical_format: str | None = Field(default=None, max_length=160)
    edition_statement: str | None = Field(default=None, max_length=320)
    series: str | None = Field(default=None, max_length=500)
    confidence: float | None = Field(default=None, ge=0, le=1)

    @field_validator(
        "title",
        "subtitle",
        "publisher",
        "publication_date_text",
        "physical_format",
        "edition_statement",
        "series",
    )
    @classmethod
    def strip_text(cls, value: str | None) -> str | None:
        if value is None:
            return None
        result = value.strip()
        if not result:
            raise ValueError("must be nonblank")
        return result

    @field_validator("languages")
    @classmethod
    def validate_languages(cls, values: list[str]) -> list[str]:
        if any(not value.strip() or len(value) > 32 for value in values):
            raise ValueError(
                "languages must contain nonblank codes or names of at most 32 characters"
            )
        return [value.strip() for value in values]


def normalize_book_proposal(raw: object, issues: list[str]) -> BookProposal | None:
    if not isinstance(raw, dict):
        issues.append("book must be an object")
        return None
    content = dict(raw)
    identifiers = content.get("identifiers", [])
    if isinstance(identifiers, list):
        if len(identifiers) > 30:
            issues.append("book.identifiers was limited to 30 entries")
        valid: list[BookIdentifierProposal] = []
        seen: set[tuple[IdentifierScheme, str]] = set()
        for index, identifier in enumerate(identifiers[:30]):
            try:
                parsed = BookIdentifierProposal.model_validate(identifier)
            except ValidationError as error:
                issues.append(f"book.identifiers[{index}] invalid: {error.errors()[0]['msg']}")
                continue
            identity = (parsed.scheme, parsed.value)
            if identity not in seen:
                valid.append(parsed)
                seen.add(identity)
        content["identifiers"] = valid
    try:
        return BookProposal.model_validate(content)
    except ValidationError as error:
        for detail in error.errors():
            path = ".".join(str(part) for part in detail["loc"])
            issues.append(f"book.{path} invalid: {detail['msg']}")
        return None


BOOK_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "title": {"type": "string", "minLength": 1, "maxLength": 1000, "pattern": r"\S"},
        "subtitle": {"type": "string", "maxLength": 1000},
        "publisher": {"type": "string", "maxLength": 500},
        "publication_date_text": {"type": "string", "maxLength": 160},
        "languages": {
            "type": "array",
            "maxItems": 20,
            "items": {"type": "string", "minLength": 1, "maxLength": 32},
        },
        "contributors": {
            "type": "array",
            "maxItems": 30,
            "items": {
                "type": "object",
                "properties": {
                    "name": {"type": "string", "minLength": 1, "maxLength": 500},
                    "role": {"type": "string", "minLength": 1, "maxLength": 80},
                    "credited_as": {"type": "string", "maxLength": 500},
                },
                "required": ["name", "role"],
                "additionalProperties": False,
            },
        },
        "identifiers": {
            "type": "array",
            "maxItems": 30,
            "items": {
                "type": "object",
                "properties": {
                    "scheme": {
                        "type": "string",
                        "enum": [scheme.value for scheme in IdentifierScheme],
                    },
                    "value": {"type": "string", "minLength": 1, "maxLength": 256},
                },
                "required": ["scheme", "value"],
                "additionalProperties": False,
            },
        },
        "page_count": {"type": "integer", "minimum": 1},
        "physical_format": {"type": "string", "maxLength": 160},
        "edition_statement": {"type": "string", "maxLength": 320},
        "series": {"type": "string", "maxLength": 500},
        "confidence": {"type": "number", "minimum": 0, "maximum": 1},
    },
    "required": ["title"],
    "additionalProperties": False,
}
