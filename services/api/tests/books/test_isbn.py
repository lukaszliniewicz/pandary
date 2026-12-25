import pytest

from pandary.books.isbn import InvalidIsbnError, parse_isbn


@pytest.mark.parametrize(
    ("raw", "isbn13", "isbn10"),
    [
        ("0-306-40615-2", "9780306406157", "0306406152"),
        ("ISBN-13: 978-0-306-40615-7", "9780306406157", "0306406152"),
        ("979-10-90636-07-1", "9791090636071", None),
    ],
)
def test_parse_isbn_normalizes_and_converts(raw: str, isbn13: str, isbn10: str | None) -> None:
    parsed = parse_isbn(raw)
    assert parsed.isbn13 == isbn13
    assert parsed.isbn10 == isbn10


@pytest.mark.parametrize(
    "raw",
    ["", "9780306406158", "0306406153", "not an isbn", "978-0-306"],
)
def test_parse_isbn_rejects_bad_length_or_checksum(raw: str) -> None:
    with pytest.raises(InvalidIsbnError):
        parse_isbn(raw)
