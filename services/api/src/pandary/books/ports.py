from typing import Protocol

from pandary.books.models import BookCandidate, BookLookupRequest, BookSource


class BookCatalogue(Protocol):
    source: BookSource

    async def lookup(self, request: BookLookupRequest) -> list[BookCandidate]:
        """Return normalized candidates without mutating catalogue state."""
        ...
