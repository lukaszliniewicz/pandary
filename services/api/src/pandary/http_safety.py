"""Shared bounds for JSON returned by external HTTP services."""

from __future__ import annotations

import httpx


def bounded_json(response: httpx.Response, *, maximum_bytes: int) -> object:
    """Decode a fully received JSON response only when it fits the caller's budget."""

    if maximum_bytes <= 0:
        raise ValueError("External response budget must be positive")
    if len(response.content) > maximum_bytes:
        raise ValueError("The external service response exceeded its byte budget")
    try:
        return response.json()
    except ValueError as error:
        raise ValueError("The external service returned invalid JSON") from error
