"""Answers to conditional GET requests."""


def etag_matches(if_none_match: str | None, etag: str) -> bool:
    """Whether an If-None-Match header names this entity tag.

    RFC 9110 section 13.1.2: the header is "*" or a comma-separated list, and the
    comparison is weak, so W/"x" and "x" match.
    """

    if not if_none_match:
        return False
    current = _opaque(etag)
    for candidate in if_none_match.split(","):
        value = candidate.strip()
        if value == "*" or _opaque(value) == current:
            return True
    return False


def _opaque(tag: str) -> str:
    return tag.removeprefix("W/")
