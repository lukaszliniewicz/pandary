import re
from dataclasses import dataclass


class InvalidIsbnError(ValueError):
    """Raised when text is not a checksum-valid ISBN-10 or ISBN-13."""


@dataclass(frozen=True, slots=True)
class Isbn:
    isbn13: str
    isbn10: str | None


def _clean(value: str) -> str:
    without_prefix = re.sub(r"^\s*ISBN(?:-1[03])?\s*:?\s*", "", value, flags=re.IGNORECASE)
    return re.sub(r"[^0-9Xx]", "", without_prefix).upper()


def _valid_isbn10(value: str) -> bool:
    if len(value) != 10 or not value[:9].isdigit():
        return False
    if not (value[-1].isdigit() or value[-1] == "X"):
        return False
    digits = [int(character) for character in value[:9]]
    check = 10 if value[-1] == "X" else int(value[-1])
    return (sum((10 - index) * digit for index, digit in enumerate(digits)) + check) % 11 == 0


def _valid_isbn13(value: str) -> bool:
    if len(value) != 13 or not value.isdigit():
        return False
    expected = (
        10
        - sum(
            int(character) * (1 if index % 2 == 0 else 3)
            for index, character in enumerate(value[:12])
        )
        % 10
    ) % 10
    return expected == int(value[-1])


def _isbn10_to_13(value: str) -> str:
    stem = "978" + value[:9]
    check = (
        10
        - sum(int(character) * (1 if index % 2 == 0 else 3) for index, character in enumerate(stem))
        % 10
    ) % 10
    return stem + str(check)


def _isbn13_to_10(value: str) -> str | None:
    if not value.startswith("978"):
        return None
    stem = value[3:12]
    remainder = sum((10 - index) * int(character) for index, character in enumerate(stem)) % 11
    check = (11 - remainder) % 11
    check_character = "X" if check == 10 else str(check)
    return stem + check_character


def parse_isbn(value: str) -> Isbn:
    """Normalize an ISBN and verify its checksum."""

    cleaned = _clean(value)
    if _valid_isbn10(cleaned):
        return Isbn(isbn13=_isbn10_to_13(cleaned), isbn10=cleaned)
    if _valid_isbn13(cleaned):
        return Isbn(isbn13=cleaned, isbn10=_isbn13_to_10(cleaned))
    raise InvalidIsbnError(f"Invalid ISBN: {value!r}")
