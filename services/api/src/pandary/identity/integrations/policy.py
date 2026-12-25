"""Explicit, deny-by-default route and scope policy for integration bearers."""

import re
from collections.abc import Collection

VALID_SCOPES = frozenset(
    {"catalogue:read", "catalogue:write", "capture:write", "processing:run", "review:write"}
)
READ_ROUTES = frozenset(
    {
        "/catalogue",
        "/catalogue/code-settings",
        "/catalogue/due",
        "/catalogue/loans",
        "/catalogue/stock",
        "/nodes/{}",
        "/nodes/kinds",
        "/locations/tree",
        "/metadata/categories",
        "/collections",
        "/transcription/settings",
        "/transcription/jobs",
        "/media/assets/{}",
        "/review",
        "/processing-runs",
        "/processing-runs/{}",
        "/processing-profiles",
        "/jobs",
        "/jobs/summary",
        "/jobs/{}/attempts",
        "/passive-work",
        "/requests",
        "/requests/{}",
        "/passive-work/{}",
        "/passive-work/{}/media/{}",
        "/metadata/attribute-definitions",
        "/metadata/categories/{}/properties",
        "/books/editions/{}",
        "/nodes/{}/document-revisions",
        "/nodes/{}/document-revisions/{}",
        "/nodes/{}/document-revisions/{}/export",
    }
)
WRITE_ROUTES = frozenset({"/catalogue/commands"})
CAPTURE_ROUTES = frozenset(
    {
        ("POST", "/media/uploads"),
        ("POST", "/nodes/{}/observations"),
        ("PUT", "/media/uploads/{}"),
        ("GET", "/media/uploads/{}"),
        ("POST", "/ingestion-batches"),
        ("GET", "/ingestion-batches/{}"),
    }
)
PROCESSING_ROUTES = frozenset(
    {
        "/transcription/jobs",
        "/transcription/jobs/{}/retry",
        "/nodes/{}/process",
        "/processing-runs/{}/cancel",
        "/processing-runs/{}/retry",
        "/jobs/{}/retry",
        "/passive-work/claim",
        "/requests/{}/plan",
        "/passive-work/{}/renew",
        "/passive-work/{}/release",
        "/passive-work/{}/submit",
        "/passive-work/batch/claim",
        "/passive-work/batch/submit",
    }
)
REVIEW_ROUTES = frozenset(
    {
        "/review/{}/decide",
        "/review/decisions",
        "/nodes/{}/document-revisions",
    }
)
_PLACEHOLDER = re.compile(r"\{[^{}]+\}")


def validate_scopes(scopes: Collection[str]) -> list[str]:
    """Canonicalize a nonempty unique scope set; read is mandatory."""
    if (
        not scopes
        or len(scopes) != len(set(scopes))
        or not set(scopes) <= VALID_SCOPES
        or "catalogue:read" not in scopes
    ):
        raise ValueError("Invalid integration scopes")
    return sorted(scopes)


def normalize_template(route_path: str) -> str:
    if route_path.startswith("/api/v1"):
        route_path = route_path[7:]
    return _PLACEHOLDER.sub("{}", route_path)


def required_scope(method: str, route_path: str) -> str | None:
    """Return required scope, or deny marker for every unlisted route."""
    path = normalize_template(route_path)
    if method in {"GET", "HEAD"} and path in {"/auth/me", "/integrations/current"}:
        return None
    if method in {"GET", "HEAD"} and path in READ_ROUTES:
        return "catalogue:read"
    if method == "POST" and path in WRITE_ROUTES:
        return "catalogue:write"
    if (method, path) in CAPTURE_ROUTES:
        return "capture:write"
    if method == "POST" and path == "/passive-work/batch/status":
        return "catalogue:read"
    if method == "POST" and path in PROCESSING_ROUTES:
        return "processing:run"
    if method == "POST" and path in REVIEW_ROUTES:
        return "review:write"
    return "__deny__"


def route_allowed(method: str, route_path: str, scopes: Collection[str]) -> bool:
    required = required_scope(method, route_path)
    return required != "__deny__" and (required is None or required in scopes)


def integration_transport_allowed(authentication_method: str) -> bool:
    return authentication_method == "bearer"
