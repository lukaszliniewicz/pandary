from typing import Any

import httpx

from pandary.books.models import (
    BookCandidate,
    BookIdentifier,
    BookLookupRequest,
    BookSource,
    IdentifierScheme,
    SourceEvidence,
)
from pandary.books.normalization import (
    contributors,
    http_url,
    isbn_identifiers,
    optional_text,
    partial_date,
    text_list,
    title_match_score,
)
from pandary.http_safety import bounded_json


class GoogleBooksCatalogue:
    source = BookSource.GOOGLE_BOOKS
    endpoint = "https://www.googleapis.com/books/v1/volumes"

    def __init__(
        self,
        client: httpx.AsyncClient,
        api_key: str | None = None,
        endpoint: str | None = None,
    ) -> None:
        self._client = client
        self._api_key = api_key
        self._endpoint = endpoint or self.endpoint

    async def lookup(self, request: BookLookupRequest) -> list[BookCandidate]:
        params: dict[str, str | int] = {
            "q": self._query(request),
            "maxResults": min(request.limit, 40),
            "printType": "books",
            "projection": "full",
        }
        if self._api_key:
            params["key"] = self._api_key
        response = await self._client.get(self._endpoint, params=params)
        response.raise_for_status()
        payload = bounded_json(response, maximum_bytes=4_000_000)
        items = payload.get("items", []) if isinstance(payload, dict) else []
        if not isinstance(items, list):
            return []
        candidates = [candidate for item in items if (candidate := self._candidate(item, request))]
        return candidates[: request.limit]

    @staticmethod
    def _query(request: BookLookupRequest) -> str:
        if request.isbn:
            return f"isbn:{request.isbn}"
        parts = [f'intitle:"{request.title}"']
        if request.author:
            parts.append(f'inauthor:"{request.author}"')
        return " ".join(parts)

    def _candidate(
        self,
        item: Any,
        request: BookLookupRequest,
    ) -> BookCandidate | None:
        if not isinstance(item, dict):
            return None
        volume = item.get("volumeInfo")
        if not isinstance(volume, dict):
            return None
        title = optional_text(volume.get("title"))
        record_id = optional_text(item.get("id"))
        if title is None or record_id is None:
            return None

        identifiers = self._identifiers(record_id, volume.get("industryIdentifiers"))
        image_links = volume.get("imageLinks")
        cover_url = None
        if isinstance(image_links, dict):
            cover_url = optional_text(
                image_links.get("extraLarge")
                or image_links.get("large")
                or image_links.get("thumbnail")
            )
            if cover_url and cover_url.startswith("http://"):
                cover_url = "https://" + cover_url.removeprefix("http://")

        score = (
            0.99
            if request.isbn and _has_isbn(identifiers, request.isbn)
            else title_match_score(request.title, title)
        )
        return BookCandidate(
            title=title,
            subtitle=optional_text(volume.get("subtitle")),
            contributors=contributors(volume.get("authors")),
            publisher=optional_text(volume.get("publisher")),
            publication_date=partial_date(volume.get("publishedDate")),
            identifiers=identifiers,
            languages=[language] if (language := optional_text(volume.get("language"))) else [],
            page_count=_positive_int(volume.get("pageCount")),
            description=optional_text(volume.get("description")),
            subjects=text_list(volume.get("categories")),
            cover_url=http_url(cover_url),
            evidence=SourceEvidence(
                source=self.source,
                source_record_id=record_id,
                source_url=http_url(volume.get("infoLink")),
                raw_title=title,
            ),
            match_score=score,
        )

    @staticmethod
    def _identifiers(record_id: str, raw_identifiers: Any) -> list[BookIdentifier]:
        values: list[str] = []
        if isinstance(raw_identifiers, list):
            for raw_identifier in raw_identifiers:
                if isinstance(raw_identifier, dict):
                    value = optional_text(raw_identifier.get("identifier"))
                    if value:
                        values.append(value)
        return [
            BookIdentifier(scheme=IdentifierScheme.GOOGLE_VOLUME, value=record_id),
            *isbn_identifiers(values),
        ]


def _positive_int(value: Any) -> int | None:
    return value if isinstance(value, int) and value > 0 else None


def _has_isbn(identifiers: list[BookIdentifier], isbn13: str) -> bool:
    return any(
        identifier.scheme is IdentifierScheme.ISBN_13 and identifier.value == isbn13
        for identifier in identifiers
    )
