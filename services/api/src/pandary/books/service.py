import asyncio
from collections.abc import Sequence

import httpx

from pandary.books.models import (
    BookCandidate,
    BookLookupRequest,
    BookLookupResult,
    BookSource,
    ProviderIssue,
)
from pandary.books.ports import BookCatalogue


class BookLookupService:
    def __init__(self, catalogues: Sequence[BookCatalogue]) -> None:
        self._catalogues = tuple(catalogues)

    async def lookup(self, request: BookLookupRequest) -> BookLookupResult:
        outcomes = await asyncio.gather(
            *(catalogue.lookup(request) for catalogue in self._catalogues),
            return_exceptions=True,
        )
        candidates: list[BookCandidate] = []
        issues: list[ProviderIssue] = []
        seen: set[tuple[BookSource, str]] = set()

        for catalogue, outcome in zip(self._catalogues, outcomes, strict=True):
            if isinstance(outcome, BaseException):
                issues.append(_provider_issue(catalogue.source, outcome))
                continue
            for candidate in outcome:
                identity = (candidate.evidence.source, candidate.evidence.source_record_id)
                if identity not in seen:
                    candidates.append(candidate)
                    seen.add(identity)

        candidates.sort(key=lambda candidate: candidate.match_score, reverse=True)
        return BookLookupResult(candidates=candidates[: request.limit], issues=issues)


def _provider_issue(source: BookSource, error: BaseException) -> ProviderIssue:
    if isinstance(error, httpx.TimeoutException):
        return ProviderIssue(
            provider=source,
            code="timeout",
            detail="The catalogue did not respond before the deadline.",
            retryable=True,
        )
    if isinstance(error, httpx.HTTPStatusError):
        status = error.response.status_code
        if status == 429:
            return ProviderIssue(
                provider=source,
                code="rate_limited",
                detail="The catalogue rate limit was reached.",
                retryable=True,
            )
        return ProviderIssue(
            provider=source,
            code="upstream_http_error",
            detail=f"The catalogue returned HTTP {status}.",
            retryable=status >= 500,
        )
    return ProviderIssue(
        provider=source,
        code="provider_error",
        detail="The catalogue response could not be used.",
        retryable=False,
    )
