import httpx
import pytest

from pandary.books.google_books import GoogleBooksCatalogue
from pandary.books.models import BookLookupRequest, BookSource, IdentifierScheme


@pytest.mark.asyncio
async def test_google_books_normalizes_volume_and_evidence() -> None:
    async def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/custom/books"
        assert request.url.params["q"] == "isbn:9780306406157"
        assert request.url.params["key"] == "test-key"
        return httpx.Response(
            200,
            json={
                "items": [
                    {
                        "id": "volume-1",
                        "volumeInfo": {
                            "title": "A Physical Book",
                            "subtitle": "The actual edition",
                            "authors": ["Ada Author"],
                            "publisher": "Sample Press",
                            "publishedDate": "2024-04-03",
                            "industryIdentifiers": [
                                {"type": "ISBN_13", "identifier": "9780306406157"}
                            ],
                            "pageCount": 321,
                            "categories": ["Reference"],
                            "language": "en",
                            "description": "Edition description",
                            "imageLinks": {"thumbnail": "http://images.example/cover.jpg"},
                            "infoLink": "https://books.google.example/volume-1",
                        },
                    }
                ]
            },
        )

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        catalogue = GoogleBooksCatalogue(
            client,
            api_key="test-key",
            endpoint="https://www.googleapis.com/custom/books",
        )
        results = await catalogue.lookup(BookLookupRequest(isbn="9780306406157"))

    assert len(results) == 1
    candidate = results[0]
    assert candidate.title == "A Physical Book"
    assert candidate.publication_date is not None
    assert candidate.publication_date.year == 2024
    assert candidate.cover_url is not None
    assert str(candidate.cover_url).startswith("https://")
    assert candidate.evidence.source is BookSource.GOOGLE_BOOKS
    assert candidate.match_score == 0.99
    assert any(
        item.scheme is IdentifierScheme.GOOGLE_VOLUME and item.value == "volume-1"
        for item in candidate.identifiers
    )
