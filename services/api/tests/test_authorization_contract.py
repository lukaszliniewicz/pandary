from collections.abc import Iterator
from typing import Any

from fastapi.dependencies.models import Dependant
from fastapi.routing import APIRoute, RouteContext, iter_route_contexts
from starlette.routing import Route

from pandary.dependencies import (
    require_admin,
    require_admin_csrf,
    require_csrf,
    require_owner_csrf,
    require_principal,
    require_raw_csrf,
)
from pandary.main import create_app

PUBLIC_OPERATIONS = {
    ("POST", "/api/v1/auth/bootstrap"),
    ("POST", "/api/v1/auth/login"),
    ("POST", "/api/v1/auth/login/second-factor"),
    ("POST", "/api/v1/auth/password-reset"),
    ("POST", "/api/v1/auth/password-reset/confirm"),
    ("POST", "/api/v1/auth/refresh"),
    ("POST", "/api/v1/auth/pairing-grants/redeem"),
    ("POST", "/api/v1/integration-authorizations"),
    ("POST", "/api/v1/integration-authorizations/poll"),
    ("GET", "/api/v1/auth/status"),
    ("GET", "/api/v1/auth/verification"),
    ("GET", "/api/v1/health"),
    ("GET", "/api/v1/ready"),
    ("GET", "/api/v1/meta"),
    ("GET", "/api/v1/tools"),
}

READ_ONLY_POSTS = {
    ("POST", "/api/v1/catalogue/image-search"),
    ("POST", "/api/v1/passive-work/batch/status"),
}

# Routes that check their own credential inside the handler, without an account.
# MCPHttpEndpoint validates the integration bearer token before delegating to the SDK.
# The shared page takes the secret of a share link, which opens one record until it expires.
SELF_AUTHENTICATED_OPERATIONS = {
    ("*", "/api/v1/mcp"),
    ("GET", "/api/v1/shared"),
    ("GET", "/api/v1/shared/photos/{number}"),
}

ADMIN_ALL_PREFIXES = (
    "/api/v1/providers",
    "/api/v1/models",
    "/api/v1/capabilities",
    "/api/v1/embedding-models",
    "/api/v1/diagnostics",
    "/api/v1/model-roles",
    "/api/v1/task-contracts",
    "/api/v1/processing-profiles",
    "/api/v1/tool-connections",
    "/api/v1/tool-policies",
    "/api/v1/tool-test-lab",
    "/api/v1/identity/members",
    "/api/v1/identity/audit",
    "/api/v1/export/workspace",
    "/api/v1/import",
)

ADMIN_WRITE_PREFIXES = (
    "/api/v1/printer-media",
    "/api/v1/printer-profiles",
    "/api/v1/label-templates",
    "/api/v1/printing-policy",
)


def _dependency_calls(dependant: Dependant) -> Iterator[Any]:
    if dependant.call is not None:
        yield dependant.call
    for child in dependant.dependencies:
        yield from _dependency_calls(child)


def _operation_methods(context: RouteContext) -> set[str]:
    methods = context.methods
    if methods is None:
        return {"*"}
    return {method for method in methods if method not in {"HEAD", "OPTIONS"}}


def _operations() -> Iterator[tuple[str, str, set[Any]]]:
    for context in iter_route_contexts(create_app().routes):
        path = context.path
        if path is None or not (path == "/api/v1" or path.startswith("/api/v1/")):
            continue
        route = context.original_route
        if isinstance(route, APIRoute):
            assert context.dependant is not None
            calls = set(_dependency_calls(context.dependant))
        elif isinstance(route, Route):
            calls = set()
        else:
            raise AssertionError(
                f"Unhandled route type in authorization contract: {type(route).__name__}"
            )
        for method in _operation_methods(context):
            yield method, path, calls


def test_authorization_inventory_walks_nested_routers() -> None:
    operations = {(method, path) for method, path, _ in _operations()}
    assert len(operations) >= 200
    assert {
        ("GET", "/api/v1/auth/verification"),
        ("GET", "/api/v1/nodes/{node_id}"),
        ("POST", "/api/v1/integration-authorizations"),
        ("POST", "/api/v1/integration-authorizations/poll"),
        ("POST", "/api/v1/passive-work/batch/status"),
        ("*", "/api/v1/mcp"),
    } <= operations
    assert ("*", "/api/v1/mcp") in SELF_AUTHENTICATED_OPERATIONS
    assert ("*", "/api/v1/mcp") not in PUBLIC_OPERATIONS


def test_every_non_public_operation_declares_authentication() -> None:
    missing = [
        f"{method} {path}"
        for method, path, calls in _operations()
        if (method, path) not in PUBLIC_OPERATIONS | SELF_AUTHENTICATED_OPERATIONS
        and require_principal not in calls
    ]
    assert missing == []


def test_every_authenticated_mutation_declares_csrf_or_bearer_boundary() -> None:
    missing = [
        f"{method} {path}"
        for method, path, calls in _operations()
        if method in {"POST", "PUT", "PATCH", "DELETE"}
        and (method, path)
        not in PUBLIC_OPERATIONS | READ_ONLY_POSTS | SELF_AUTHENTICATED_OPERATIONS
        and require_csrf not in calls
        and require_raw_csrf not in calls
    ]
    assert missing == []


def test_administration_and_configuration_routes_declare_admin_role() -> None:
    admin_dependencies = {require_admin, require_admin_csrf, require_owner_csrf}
    missing: list[str] = []
    for method, path, calls in _operations():
        requires_admin = path.startswith(ADMIN_ALL_PREFIXES) or (
            method != "GET" and path.startswith(ADMIN_WRITE_PREFIXES)
        )
        if method == "POST" and path == "/api/v1/taxons":
            requires_admin = True
        if requires_admin and calls.isdisjoint(admin_dependencies):
            missing.append(f"{method} {path}")
    assert missing == []
