from __future__ import annotations

from pandary.identity.integrations.policy import required_scope, route_allowed

ALL_SCOPES = [
    "catalogue:read",
    "catalogue:write",
    "capture:write",
    "processing:run",
    "review:write",
]


def test_import_routes_are_denied_to_integration_bearers() -> None:
    for method, path in (
        ("POST", "/api/v1/import/records/inspect"),
        ("POST", "/api/v1/import/records"),
    ):
        assert required_scope(method, path) == "__deny__"
        assert not route_allowed(method, path, ALL_SCOPES)
