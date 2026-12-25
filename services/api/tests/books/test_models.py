import pytest
from pydantic import ValidationError

from pandary.books.models import BookLookupRequest


def test_lookup_request_canonicalizes_isbn_and_whitespace() -> None:
    request = BookLookupRequest(
        isbn="ISBN 0-306-40615-2",
        title="  Theoretical Physics  ",
        author="  Author Name ",
    )
    assert request.isbn == "9780306406157"
    assert request.title == "Theoretical Physics"
    assert request.author == "Author Name"


def test_lookup_request_requires_a_usable_query() -> None:
    with pytest.raises(ValidationError, match="Provide an ISBN or a title"):
        BookLookupRequest(title="  ")
