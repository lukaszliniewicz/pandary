"""Exact integration route matrix: omitted operations stay denied."""

import pytest
from pydantic import ValidationError

from pandary.api.integration_models import AuthorizationRequest, CredentialRequest
from pandary.identity.integrations.policy import (
    integration_transport_allowed,
    normalize_template,
    route_allowed,
    validate_scopes,
)

READ = [
    "/catalogue",
    "/catalogue/code-settings",
    "/catalogue/due",
    "/catalogue/loans",
    "/nodes/{node_id}",
    "/nodes/kinds",
    "/locations/tree",
    "/metadata/categories",
    "/collections",
    "/transcription/settings",
    "/transcription/jobs",
    "/media/assets/{media_id}",
    "/review",
    "/processing-runs",
    "/processing-runs/{run_id}",
    "/processing-profiles",
    "/jobs",
    "/jobs/summary",
    "/jobs/{job_id}/attempts",
    "/passive-work",
    "/passive-work/{item_id}",
    "/passive-work/{item_id}/media/{index}",
    "/metadata/attribute-definitions",
    "/metadata/categories/{category_id}/properties",
    "/books/editions/{edition_id}",
    "/nodes/{node_id}/document-revisions",
    "/nodes/{node_id}/document-revisions/{revision_id}",
    "/nodes/{node_id}/document-revisions/{revision_id}/export",
]
WRITE = ["/catalogue/commands"]
PROCESSING = [
    "/transcription/jobs",
    "/transcription/jobs/{job_id}/retry",
    "/nodes/{node_id}/process",
    "/processing-runs/{run_id}/cancel",
    "/processing-runs/{run_id}/retry",
    "/jobs/{job_id}/retry",
    "/passive-work/claim",
    "/passive-work/{item_id}/renew",
    "/passive-work/{item_id}/release",
    "/passive-work/{item_id}/submit",
    "/passive-work/batch/claim",
    "/passive-work/batch/submit",
]
REVIEW = [
    "/review/{proposal_id}/decide",
    "/review/decisions",
    "/nodes/{node_id}/document-revisions",
]
CAPTURE = [
    ("POST", "/media/uploads"),
    ("POST", "/nodes/{node_id}/observations"),
    ("PUT", "/media/uploads/{upload_id}"),
    ("GET", "/media/uploads/{upload_id}"),
    ("POST", "/ingestion-batches"),
    ("GET", "/ingestion-batches/{batch_id}"),
]


@pytest.mark.parametrize("path", READ)
@pytest.mark.parametrize("method", ["GET", "HEAD"])
def test_read_route_matrix(method: str, path: str) -> None:
    assert normalize_template("/api/v1" + path).count("{") == path.count("{")
    assert route_allowed(method, "/api/v1" + path, ["catalogue:read"])
    assert not route_allowed("DELETE", "/api/v1" + path, ["catalogue:read"])


@pytest.mark.parametrize("path", WRITE)
def test_write_route_matrix(path: str) -> None:
    assert route_allowed("POST", "/api/v1" + path, ["catalogue:read", "catalogue:write"])
    assert not route_allowed("POST", "/api/v1" + path, ["catalogue:read"])
    # validate_scopes() refuses to mint a write-only credential; the route matrix
    # itself only answers which scope a request needs.
    for method in ("GET", "HEAD", "PUT", "DELETE"):
        assert not route_allowed(
            method,
            "/api/v1" + path,
            [
                "catalogue:read",
                "catalogue:write",
                "capture:write",
                "processing:run",
                "review:write",
            ],
        )


@pytest.mark.parametrize("path", PROCESSING)
def test_processing_route_matrix(path: str) -> None:
    assert route_allowed("POST", "/api/v1" + path, ["catalogue:read", "processing:run"])
    assert not route_allowed("POST", "/api/v1" + path, ["catalogue:read"])


@pytest.mark.parametrize("path", REVIEW)
def test_review_route_matrix(path: str) -> None:
    assert route_allowed("POST", "/api/v1" + path, ["catalogue:read", "review:write"])
    assert not route_allowed("POST", "/api/v1" + path, ["catalogue:read"])


@pytest.mark.parametrize(("method", "path"), CAPTURE)
def test_capture_route_matrix(method: str, path: str) -> None:
    assert route_allowed(method, "/api/v1" + path, ["catalogue:read", "capture:write"])
    assert not route_allowed(method, "/api/v1" + path, ["catalogue:read"])


def test_node_observation_append_requires_capture_write_and_denies_other_methods() -> None:
    path = "/api/v1/nodes/{node_id}/observations"
    assert route_allowed("POST", path, ["catalogue:read", "capture:write"])
    assert not route_allowed("POST", path, ["catalogue:read"])
    assert not route_allowed("POST", path, ["catalogue:read", "processing:run"])
    for method in ("GET", "HEAD", "PUT", "DELETE"):
        assert not route_allowed(
            method,
            path,
            ["catalogue:read", "capture:write", "processing:run", "review:write"],
        )


def test_capture_policy_keeps_unlisted_methods_and_paths_denied() -> None:
    scopes = ["catalogue:read", "capture:write", "processing:run", "review:write"]
    for method, path in [
        ("HEAD", "/api/v1/media/uploads/0199d5e8-318f-7eb8-88d7-78322f1c1852"),
        ("DELETE", "/api/v1/media/uploads/0199d5e8-318f-7eb8-88d7-78322f1c1852"),
        ("POST", "/api/v1/media/uploads/0199d5e8-318f-7eb8-88d7-78322f1c1852"),
        ("GET", "/api/v1/media/uploads"),
        ("PUT", "/api/v1/ingestion-batches"),
        ("POST", "/api/v1/ingestion-batches/0199d5e8-318f-7eb8-88d7-78322f1c1852"),
    ]:
        assert not route_allowed(method, path, scopes)


def test_safe_special_reads_and_default_denial() -> None:
    assert route_allowed("GET", "/api/v1/auth/me", [])
    assert route_allowed("GET", "/api/v1/integrations/current", [])
    assert route_allowed("POST", "/api/v1/passive-work/batch/status", ["catalogue:read"])
    assert not route_allowed("POST", "/api/v1/passive-work/batch/status", [])
    for method, path in [
        ("GET", "/api/v1/integrations"),
        ("POST", "/api/v1/integrations"),
        ("POST", "/api/v1/auth/change-password"),
        ("GET", "/api/v1/auth/delete-account"),
        ("POST", "/api/v1/auth/delete-account"),
        ("POST", "/api/v1/identity/workspace/transfer-ownership"),
        ("POST", "/api/v1/media/uploads/0199d5e8-318f-7eb8-88d7-78322f1c1852"),
        ("POST", "/api/v1/integration-authorizations"),
    ]:
        assert not route_allowed(method, path, ["catalogue:read", "processing:run", "review:write"])
    assert not integration_transport_allowed("cookie")
    assert integration_transport_allowed("bearer")


@pytest.mark.parametrize(
    "scopes",
    [
        [],
        ["processing:run"],
        ["catalogue:read", "catalogue:read"],
        ["catalogue:read", "unknown"],
        ["catalogue:write"],
    ],
)
def test_invalid_scope_sets(scopes: list[str]) -> None:
    with pytest.raises(ValueError):
        validate_scopes(scopes)


def test_valid_scope_set_is_canonical() -> None:
    assert validate_scopes(["review:write", "catalogue:read"]) == [
        "catalogue:read",
        "review:write",
    ]


def test_capture_scope_is_additive_and_mintable_without_elevating_old_defaults() -> None:
    assert CredentialRequest(name="MCP capture").scopes == ["catalogue:read"]
    assert AuthorizationRequest(name="MCP capture").scopes == ["catalogue:read"]
    requested = [
        "catalogue:read",
        "catalogue:write",
        "capture:write",
        "processing:run",
        "review:write",
    ]
    assert CredentialRequest(name="MCP capture", scopes=requested).scopes == requested
    assert AuthorizationRequest(name="MCP capture", scopes=requested).scopes == requested
    assert validate_scopes(requested) == sorted(requested)
    with pytest.raises(ValidationError):
        CredentialRequest(scopes=[*requested, "extra:scope"])
