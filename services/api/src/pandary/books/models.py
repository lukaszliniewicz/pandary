from datetime import UTC, datetime
from enum import StrEnum
from typing import Self

from pydantic import AnyHttpUrl, BaseModel, Field, model_validator

from pandary.books.isbn import InvalidIsbnError, parse_isbn


class BookSource(StrEnum):
    GOOGLE_BOOKS = "google_books"
    OPEN_LIBRARY = "open_library"
    MANUAL = "manual"
    WEB_RESEARCH = "web_research"


class IdentifierScheme(StrEnum):
    ISBN_10 = "isbn_10"
    ISBN_13 = "isbn_13"
    OCLC = "oclc"
    LCCN = "lccn"
    GOOGLE_VOLUME = "google_volume"
    OPEN_LIBRARY_WORK = "open_library_work"
    OPEN_LIBRARY_EDITION = "open_library_edition"
    OTHER = "other"


class BookIdentifier(BaseModel):
    scheme: IdentifierScheme
    value: str = Field(min_length=1, max_length=256)


class Contributor(BaseModel):
    name: str = Field(min_length=1, max_length=512)
    role: str = Field(default="author", min_length=1, max_length=64)


class PartialDate(BaseModel):
    raw: str = Field(min_length=1, max_length=128)
    year: int | None = Field(default=None, ge=1, le=9999)
    month: int | None = Field(default=None, ge=1, le=12)
    day: int | None = Field(default=None, ge=1, le=31)


class SourceEvidence(BaseModel):
    source: BookSource
    source_record_id: str = Field(min_length=1, max_length=512)
    source_url: AnyHttpUrl | None = None
    retrieved_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    raw_title: str | None = None


class BookCandidate(BaseModel):
    title: str = Field(min_length=1, max_length=2048)
    subtitle: str | None = Field(default=None, max_length=2048)
    contributors: list[Contributor] = Field(default_factory=list)
    publisher: str | None = Field(default=None, max_length=1024)
    publication_date: PartialDate | None = None
    identifiers: list[BookIdentifier] = Field(default_factory=list)
    languages: list[str] = Field(default_factory=list)
    page_count: int | None = Field(default=None, ge=1)
    description: str | None = None
    subjects: list[str] = Field(default_factory=list)
    cover_url: AnyHttpUrl | None = None
    evidence: SourceEvidence
    match_score: float = Field(default=0, ge=0, le=1)


class BookLookupRequest(BaseModel):
    isbn: str | None = Field(default=None, max_length=64)
    title: str | None = Field(default=None, max_length=2048)
    author: str | None = Field(default=None, max_length=512)
    limit: int = Field(default=8, ge=1, le=20)

    @model_validator(mode="after")
    def require_query(self) -> Self:
        if not self.isbn and not (self.title and self.title.strip()):
            raise ValueError("Provide an ISBN or a title.")
        if self.isbn:
            try:
                normalized = parse_isbn(self.isbn)
            except InvalidIsbnError as error:
                raise ValueError(str(error)) from error
            self.isbn = normalized.isbn13
        if self.title:
            self.title = self.title.strip()
        if self.author:
            self.author = self.author.strip() or None
        return self


class ProviderIssue(BaseModel):
    provider: BookSource
    code: str
    detail: str
    retryable: bool = False


class BookLookupResult(BaseModel):
    candidates: list[BookCandidate] = Field(default_factory=list)
    issues: list[ProviderIssue] = Field(default_factory=list)
