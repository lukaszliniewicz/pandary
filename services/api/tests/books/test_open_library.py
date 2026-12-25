import httpx
import pytest

from pandary.books.models import BookLookupRequest, BookSource, IdentifierScheme
from pandary.books.open_library import OpenLibraryCatalogue


def test_open_library_requires_contact_identity() -> None:
    with pytest.raises(ValueError, match="requires a contact"):
        OpenLibraryCatalogue(httpx.AsyncClient(), contact=" ")


@pytest.mark.asyncio
async def test_open_library_maps_marc_languages_to_iso_639_1_and_keeps_unmapped_codes() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/search.json"
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL321W",
                        "title": "Languages",
                        "language": ["eng", "fre", "ger", "wel", "ale"],
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        catalogue = OpenLibraryCatalogue(client, contact="dev@example.test")
        results = await catalogue.lookup(BookLookupRequest(title="Languages"))

    assert [candidate.languages for candidate in results] == [["en", "fr", "de", "cy", "ale"]]


@pytest.mark.asyncio
async def test_open_library_normalizes_work_and_edition_candidates() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/custom/search.json"
        assert request.headers["User-Agent"] == "Pandary/0.1 (+dev@example.test)"
        assert request.url.params["isbn"] == "9780306406157"
        return httpx.Response(
            200,
            json={
                "docs": [
                    {
                        "key": "/works/OL123W",
                        "title": "A Physical Book",
                        "author_name": ["Ada Author"],
                        "first_publish_year": 2024,
                        "publish_date": ["2024"],
                        "publisher": ["Sample Press"],
                        "isbn": ["9780306406157", "0306406152"],
                        "language": ["eng"],
                        "edition_key": ["OL456M"],
                        "cover_i": 1234,
                        "number_of_pages_median": 320,
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        catalogue = OpenLibraryCatalogue(
            client,
            contact="dev@example.test",
            endpoint="https://openlibrary.org/custom/search.json",
        )
        results = await catalogue.lookup(BookLookupRequest(isbn="9780306406157"))

    assert len(results) == 1
    candidate = results[0]
    assert candidate.evidence.source is BookSource.OPEN_LIBRARY
    assert str(candidate.evidence.source_url) == "https://openlibrary.org/works/OL123W"
    assert candidate.page_count == 320
    assert any(
        item.scheme is IdentifierScheme.OPEN_LIBRARY_EDITION and item.value == "OL456M"
        for item in candidate.identifiers
    )
