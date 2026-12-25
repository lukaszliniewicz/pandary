import httpx
import pytest

from pandary.books.models import (
    BookCandidate,
    BookLookupRequest,
    BookSource,
    SourceEvidence,
)
from pandary.books.service import BookLookupService


class SuccessfulCatalogue:
    source = BookSource.GOOGLE_BOOKS

    async def lookup(self, request: BookLookupRequest) -> list[BookCandidate]:
        del request
        candidate = BookCandidate(
            title="Found book",
            evidence=SourceEvidence(
                source=self.source,
                source_record_id="volume-1",
            ),
            match_score=0.8,
        )
        return [candidate, candidate]


class TimedOutCatalogue:
    source = BookSource.OPEN_LIBRARY

    async def lookup(self, request: BookLookupRequest) -> list[BookCandidate]:
        del request
        raise httpx.ReadTimeout("deadline exceeded")


@pytest.mark.asyncio
async def test_lookup_isolates_provider_failure_and_deduplicates_records() -> None:
    service = BookLookupService([SuccessfulCatalogue(), TimedOutCatalogue()])
    result = await service.lookup(BookLookupRequest(title="Found book"))

    assert [candidate.title for candidate in result.candidates] == ["Found book"]
    assert len(result.issues) == 1
    assert result.issues[0].provider is BookSource.OPEN_LIBRARY
    assert result.issues[0].code == "timeout"
    assert result.issues[0].retryable is True
