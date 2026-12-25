"""Bounded API errors without echoing request input or credentials."""

from __future__ import annotations

import json
import re

_SAFE_DETAILS = (
    "Command ",
    "Passive result violates schema rule ",
    "Passive work claim expired or was superseded",
    "Passive result was already submitted with a different claim or result",
    "Passive work item not found",
    "Passive media ",
    "Processing run is no longer waiting for passive work",
    "Processing stage is no longer waiting for passive work",
    "Processing run cancellation was requested",
    "The idempotency key was already used for a different request",
    "The matching request is still being processed",
    "Property revision changed",
    "Category revision changed",
    "Node version changed",
    "Proposal not found",
    "Result exceeds the 1 MiB limit",
    "Result must be a JSON object with finite JSON values",
)

_UNSAFE_TEXT = re.compile(r"bearer|password|token|secret|<|>", re.IGNORECASE)
_SAFE_LOCATION = re.compile(r"[a-zA-Z0-9_.-]{1,160}")


def _safe_detail(detail: str) -> bool:
    return len(detail) <= 500 and not _UNSAFE_TEXT.search(detail)


def _version_conflict(detail: object) -> str | None:
    if not isinstance(detail, dict) or detail.get("code") != "version_conflict":
        return None
    expected = detail.get("expected_version")
    current = detail.get("current_version")
    if (
        isinstance(expected, bool)
        or not isinstance(expected, int)
        or isinstance(current, bool)
        or not isinstance(current, int)
    ):
        return None
    return f"version conflict (expected {expected}, current {current})"


def _validation_detail(detail: list[object]) -> str | None:
    issues: list[str] = []
    for issue in detail[:5]:
        if not isinstance(issue, dict):
            continue
        location = issue.get("loc")
        message = issue.get("msg")
        if not isinstance(location, list) or not isinstance(message, str):
            continue
        path = ".".join(str(part) for part in location[:8])
        if not _SAFE_LOCATION.fullmatch(path):
            continue
        issues.append(f"{path}: {message[:120]}")
    if not issues:
        return None
    rendered = "invalid request: " + "; ".join(issues)
    if _UNSAFE_TEXT.search(rendered):
        return None
    return rendered if len(rendered) <= 500 else f"{rendered[:497]}..."


def safe_api_error(status_code: int, body: bytes) -> str:
    prefix = f"Pandary API returned HTTP {status_code}"
    if status_code == 401:
        return f"{prefix}: login expired or was revoked; reconnect Pandary MCP."
    if len(body) > 4096:
        return prefix
    try:
        parsed = json.loads(body)
    except ValueError, UnicodeError:
        return prefix
    if not isinstance(parsed, dict):
        return prefix
    detail = parsed.get("detail")
    if isinstance(detail, str) and detail.startswith(_SAFE_DETAILS) and _safe_detail(detail):
        return f"{prefix}: {detail}"
    conflict = _version_conflict(detail)
    if conflict is not None:
        return f"{prefix}: {conflict}"
    if isinstance(detail, list):
        validation = _validation_detail(detail)
        if validation is not None:
            return f"{prefix}: {validation}"
    return prefix
