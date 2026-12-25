import re
import unicodedata
from datetime import datetime
from typing import Any

from pydantic import AnyHttpUrl, TypeAdapter, ValidationError

from pandary.books.isbn import InvalidIsbnError, parse_isbn
from pandary.books.models import (
    BookIdentifier,
    Contributor,
    IdentifierScheme,
    PartialDate,
)

_HTTP_URL_ADAPTER = TypeAdapter(AnyHttpUrl)


def optional_text(value: Any) -> str | None:
    if not isinstance(value, str):
        return None
    stripped = value.strip()
    return stripped or None


def text_list(value: Any) -> list[str]:
    if not isinstance(value, list):
        return []
    return [text for item in value if (text := optional_text(item)) is not None]


def http_url(value: Any) -> AnyHttpUrl | None:
    text = optional_text(value)
    if text is None:
        return None
    try:
        return _HTTP_URL_ADAPTER.validate_python(text)
    except ValidationError:
        return None


def contributors(names: Any) -> list[Contributor]:
    return [Contributor(name=name) for name in text_list(names)]


def partial_date(value: Any, fallback_year: Any = None) -> PartialDate | None:
    raw = optional_text(value)
    if raw:
        parsed = _parse_date_parts(raw)
        return PartialDate(raw=raw, **parsed)
    if isinstance(fallback_year, int) and 1 <= fallback_year <= 9999:
        return PartialDate(raw=str(fallback_year), year=fallback_year)
    return None


def _parse_date_parts(value: str) -> dict[str, int]:
    for date_format in ("%Y-%m-%d", "%Y-%m", "%Y"):
        try:
            parsed = datetime.strptime(value, date_format)
        except ValueError:
            continue
        parts = {"year": parsed.year}
        if date_format in {"%Y-%m", "%Y-%m-%d"}:
            parts["month"] = parsed.month
        if date_format == "%Y-%m-%d":
            parts["day"] = parsed.day
        return parts
    match = re.search(r"\b([12][0-9]{3})\b", value)
    return {"year": int(match.group(1))} if match else {}


def isbn_identifiers(values: Any) -> list[BookIdentifier]:
    identifiers: list[BookIdentifier] = []
    seen: set[tuple[IdentifierScheme, str]] = set()
    raw_values = [values] if isinstance(values, str) else values
    if not isinstance(raw_values, list):
        return identifiers
    for value in raw_values:
        text = optional_text(value)
        if text is None:
            continue
        try:
            normalized = parse_isbn(text)
        except InvalidIsbnError:
            continue
        for scheme, identifier in (
            (IdentifierScheme.ISBN_13, normalized.isbn13),
            (IdentifierScheme.ISBN_10, normalized.isbn10),
        ):
            if identifier is not None and (scheme, identifier) not in seen:
                identifiers.append(BookIdentifier(scheme=scheme, value=identifier))
                seen.add((scheme, identifier))
    return identifiers


def title_match_score(query_title: str | None, candidate_title: str) -> float:
    if not query_title:
        return 0.55
    query_tokens = set(_search_tokens(query_title))
    candidate_tokens = set(_search_tokens(candidate_title))
    if not query_tokens or not candidate_tokens:
        return 0.4
    overlap = len(query_tokens & candidate_tokens) / len(query_tokens | candidate_tokens)
    return round(0.4 + overlap * 0.5, 3)


def _search_tokens(value: str) -> list[str]:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    tokens: list[str] = []
    current: list[str] = []
    for character in normalized:
        if character.isalnum() or unicodedata.category(character).startswith("M"):
            current.append(character)
        elif current:
            tokens.append("".join(current))
            current.clear()
    if current:
        tokens.append("".join(current))
    return tokens
