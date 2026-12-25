"""No-service checks for the authenticated stateless MCP HTTP adapter."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar
from typing import Any

import httpx
import httpx2
import pytest
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError
from pydantic import AnyHttpUrl
from starlette.routing import Route

from pandary import main as main_module
from pandary.config import Settings
from pandary.mcp_http import MCPHttpEndpoint
from pandary.mcp_server import AdapterError, create_server

TOKEN_A = "pdy_it_" + "A" * 43
TOKEN_B = "pdy_it_" + "B" * 43
API_PATH = "/api/v1/mcp"


def _settings(web_origin: str = "https://pandary.example.test") -> Settings:
    return Settings(environment="test", web_origin=AnyHttpUrl(web_origin))


def _test_app(
    *, web_origin: str = "https://pandary.example.test"
) -> tuple[FastAPI, MCPHttpEndpoint, dict[str, Any]]:
    app = FastAPI()
    state: dict[str, Any] = {
        "current_requests": [],
        "catalogue_requests": [],
        "rejected_tokens": set(),
        "current_status": None,
        "catalogue_handler": None,
        "workspace_id": "workspace-home",
    }

    @app.get("/api/v1/integrations/current")
    async def current(request: Request) -> Response:
        state["current_requests"].append(dict(request.headers))
        if state["current_status"] is not None:
            return Response(status_code=state["current_status"])
        authorization = request.headers.get("authorization", "")
        token = authorization.removeprefix("Bearer ")
        if token in state["rejected_tokens"] or token not in {TOKEN_A, TOKEN_B}:
            return Response(status_code=401)
        fence = request.headers.get("x-pandary-workspace-id")
        if fence == "malformed":
            return JSONResponse(status_code=422, content={"detail": "invalid"})
        if fence is not None and fence != state["workspace_id"]:
            return JSONResponse(
                status_code=409,
                content={"detail": {"code": "workspace_context_mismatch"}},
            )
        return JSONResponse(content={"id": "credential-id"})

    @app.get("/api/v1/catalogue")
    async def catalogue(request: Request, q: str | None = None) -> Response:
        token = request.headers.get("authorization")
        state["catalogue_requests"].append((q, token))
        handler = state["catalogue_handler"]
        if handler is not None:
            result = handler(q, token)
            if hasattr(result, "__await__"):
                result = await result
            return JSONResponse(content=result)
        return JSONResponse(content={"results": [], "limit": 50, "offset": 0})

    endpoint = MCPHttpEndpoint(app, _settings(web_origin))
    app.router.routes.append(Route(API_PATH, endpoint=endpoint, include_in_schema=False))
    return app, endpoint, state


@asynccontextmanager
async def _sdk_client(
    app: FastAPI,
    token: str,
    *,
    mode: str = "auto",
    response_cache: list[str | None] | None = None,
    base_url: str = "http://localhost",
    headers: dict[str, str] | None = None,
) -> AsyncIterator[Client]:
    async def observe_response(response: httpx2.Response) -> None:
        if response_cache is not None:
            response_cache.append(response.headers.get("cache-control"))

    client_headers = {"Authorization": f"Bearer {token}", **(headers or {})}
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        base_url=base_url,
        headers=client_headers,
        follow_redirects=False,
        trust_env=False,
        event_hooks={"response": [observe_response]},
    ) as http:
        transport = streamable_http_client(
            f"{base_url.rstrip('/')}{API_PATH}",
            http_client=http,
            terminate_on_close=False,
        )
        async with Client(transport, mode=mode) as client:
            yield client


@pytest.mark.parametrize(
    "mode,protocol_version", [("auto", "2026-07-28"), ("legacy", "2025-11-25")]
)
@pytest.mark.asyncio
async def test_sdk_discovery_tool_listing_and_catalogue_call(
    mode: str,
    protocol_version: str,
) -> None:
    app, endpoint, state = _test_app()
    cache_headers: list[str | None] = []
    async with (
        endpoint.lifespan(),
        _sdk_client(app, TOKEN_A, mode=mode, response_cache=cache_headers) as client,
    ):
        assert client.protocol_version == protocol_version
        tools = {tool.name for tool in (await client.list_tools()).tools}
        assert {"catalogue_search", "review_decide", "processing_start"} <= tools
        result = await client.call_tool("catalogue_search", {"q": "shelf", "limit": 10})
        assert not result.is_error
        assert result.structured_content["results"] == []

    assert len(state["current_requests"]) >= 3
    assert all(
        request.get("authorization") == f"Bearer {TOKEN_A}" for request in state["current_requests"]
    )
    assert all("cookie" not in request for request in state["current_requests"])
    assert state["catalogue_requests"] == [("shelf", f"Bearer {TOKEN_A}")]
    assert cache_headers and set(cache_headers) == {"no-store"}
    assert endpoint._request_token.get() is None
    assert endpoint.http_client.is_closed


@pytest.mark.parametrize(
    "origin,host",
    [
        (
            "https://pandary-0123456789abcdef0123456789abcdef.local",
            "pandary-0123456789abcdef0123456789abcdef.local",
        ),
        ("https://192.168.50.10", "192.168.50.10"),
        ("https://192.168.50.10:8443", "192.168.50.10:8443"),
        ("https://[fd00::50]:8443", "[fd00::50]:8443"),
    ],
)
@pytest.mark.asyncio
async def test_sdk_accepts_exact_configured_lan_origins(origin: str, host: str) -> None:
    app, endpoint, state = _test_app(web_origin=origin)
    async with (
        endpoint.lifespan(),
        _sdk_client(
            app,
            TOKEN_A,
            base_url=origin,
            headers={"Host": host, "Origin": origin},
        ) as client,
    ):
        assert client.protocol_version == "2026-07-28"
        tool_names = {tool.name for tool in (await client.list_tools()).tools}
        assert "catalogue_search" in tool_names
        result = await client.call_tool("catalogue_search", {"q": "LAN shelf", "limit": 10})
        assert not result.is_error
        assert result.structured_content["results"] == []

    assert len(state["current_requests"]) >= 3
    assert state["catalogue_requests"] == [("LAN shelf", f"Bearer {TOKEN_A}")]
    assert endpoint.http_client.is_closed


@pytest.mark.parametrize(
    "header,value,expected_status",
    [
        ("Host", "unconfigured-pandary.local", 421),
        ("Origin", "https://unconfigured-pandary.local", 403),
    ],
)
@pytest.mark.asyncio
async def test_unconfigured_lan_aliases_reject_before_internal_auth_lookup(
    header: str,
    value: str,
    expected_status: int,
) -> None:
    configured_origin = "https://pandary-0123456789abcdef0123456789abcdef.local"
    app, endpoint, state = _test_app(web_origin=configured_origin)
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url=configured_origin,
        follow_redirects=False,
    ) as client:
        response = await client.post(
            API_PATH,
            headers={"Authorization": f"Bearer {TOKEN_A}", header: value},
            json={},
        )

    assert response.status_code == expected_status
    assert not response.is_redirect
    assert response.headers["cache-control"] == "no-store"
    assert TOKEN_A not in response.text
    assert state["current_requests"] == []
    await endpoint.http_client.aclose()


@pytest.mark.asyncio
async def test_missing_malformed_cookie_query_and_legacy_auth_are_rejected() -> None:
    app, endpoint, state = _test_app()
    secret = "legacy-token-secret"
    cases = [
        ({}, f"?access_token={TOKEN_A}"),
        ({"Cookie": f"pandary_session={TOKEN_A}"}, ""),
        ({"Authorization": f"Bearer {secret}"}, ""),
        ({"Authorization": f"Basic {secret}"}, ""),
        ({"Authorization": f"Bearer {TOKEN_A} trailing"}, ""),
    ]
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost", follow_redirects=False
    ) as client:
        for headers, suffix in cases:
            response = await client.post(f"{API_PATH}{suffix}", headers=headers, json={})
            assert response.status_code == 401
            assert response.headers["www-authenticate"] == 'Bearer realm="Pandary MCP"'
            assert response.headers["cache-control"] == "no-store"
            assert secret not in response.text
            assert TOKEN_A not in response.text
        duplicate = await client.post(
            API_PATH,
            headers=[
                ("Authorization", f"Bearer {TOKEN_A}"),
                ("Authorization", f"Bearer {TOKEN_A}"),
            ],
            json={},
        )
    assert duplicate.status_code == 401
    assert duplicate.headers["www-authenticate"] == 'Bearer realm="Pandary MCP"'
    assert state["current_requests"] == []
    assert endpoint.http_client.is_closed is False
    await endpoint.http_client.aclose()


@pytest.mark.asyncio
async def test_host_and_origin_are_rejected_before_internal_auth_lookup() -> None:
    app, endpoint, state = _test_app()
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost", follow_redirects=False
    ) as client:
        bad_host = await client.post(
            API_PATH,
            headers={"Host": "evil.example.test", "Authorization": f"Bearer {TOKEN_A}"},
            json={},
        )
        oversized_port = await client.post(
            API_PATH,
            headers={
                "Host": f"localhost:{'9' * 5000}",
                "Authorization": f"Bearer {TOKEN_A}",
            },
            json={},
        )
        bad_origin = await client.post(
            API_PATH,
            headers={
                "Origin": "https://evil.example.test",
                "Authorization": f"Bearer {TOKEN_A}",
            },
            json={},
        )
    assert bad_host.status_code == 421
    assert oversized_port.status_code == 421
    assert bad_origin.status_code == 403
    assert {
        bad_host.headers["cache-control"],
        oversized_port.headers["cache-control"],
        bad_origin.headers["cache-control"],
    } == {"no-store"}
    assert (
        not bad_host.is_redirect and not oversized_port.is_redirect and not bad_origin.is_redirect
    )
    assert state["current_requests"] == []
    await endpoint.http_client.aclose()


@pytest.mark.parametrize(
    "current_status,expected_status",
    [
        (401, 401),
        (404, 401),
        (403, 401),
        (307, 401),
        (409, 409),
        (422, 422),
        (500, 503),
        (503, 503),
    ],
)
@pytest.mark.asyncio
async def test_internal_auth_statuses_are_sanitized(
    current_status: int,
    expected_status: int,
) -> None:
    app, endpoint, state = _test_app()
    state["current_status"] = current_status
    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app), base_url="http://localhost", follow_redirects=False
    ) as client:
        response = await client.post(
            API_PATH,
            headers={
                "Authorization": f"Bearer {TOKEN_A}",
                "Cookie": f"pandary_session={TOKEN_B}",
                "X-User": "untrusted",
            },
            json={},
        )
    assert response.status_code == expected_status
    assert response.headers["cache-control"] == "no-store"
    assert TOKEN_A not in response.text and TOKEN_B not in response.text
    assert "untrusted" not in response.text
    assert ("www-authenticate" in response.headers) is (expected_status == 401)
    if expected_status == 409:
        assert response.json()["detail"]["code"] == "workspace_context_mismatch"
    if expected_status == 422:
        assert response.json() == {"detail": "Invalid integration request"}
    if expected_status == 503:
        assert response.json() == {"detail": "Pandary MCP authentication service unavailable"}
    assert state["current_requests"]
    assert all(
        "cookie" not in request and "x-user" not in request for request in state["current_requests"]
    )
    await endpoint.http_client.aclose()


@pytest.mark.asyncio
async def test_workspace_fence_is_forwarded_and_sanitized() -> None:
    app, endpoint, state = _test_app()
    async with (
        endpoint.lifespan(),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://localhost",
            follow_redirects=False,
        ) as client,
    ):
        accepted = await client.post(
            API_PATH,
            headers={
                "Authorization": f"Bearer {TOKEN_A}",
                "X-Pandary-Workspace-Id": "workspace-home",
                "X-User": "not-forwarded",
                "Accept": "application/json, text/event-stream",
            },
            json={
                "jsonrpc": "2.0",
                "id": 1,
                "method": "server/discover",
                "params": {},
            },
        )
        mismatch = await client.post(
            API_PATH,
            headers={
                "Authorization": f"Bearer {TOKEN_A}",
                "X-Pandary-Workspace-Id": "foreign-workspace",
            },
            json={},
        )
        malformed = await client.post(
            API_PATH,
            headers={
                "Authorization": f"Bearer {TOKEN_A}",
                "X-Pandary-Workspace-Id": "malformed",
            },
            json={},
        )
    assert accepted.status_code == 200
    assert mismatch.status_code == 409
    assert malformed.status_code == 422
    assert "workspace-home" not in mismatch.text
    assert state["current_requests"][0].get("x-pandary-workspace-id") == "workspace-home"
    assert state["current_requests"][0].get("x-user") is None
    await endpoint.http_client.aclose()


@pytest.mark.asyncio
async def test_request_local_tokens_remain_isolated_under_interleaved_rest_calls() -> None:
    app, endpoint, state = _test_app()
    both_arrived = asyncio.Event()
    arrival_count = 0

    async def catalogue_handler(query: str | None, token: str | None) -> dict[str, Any]:
        nonlocal arrival_count
        arrival_count += 1
        if arrival_count == 2:
            both_arrived.set()
        await asyncio.wait_for(both_arrived.wait(), timeout=2)
        assert query is not None
        return {"results": [], "limit": 50, "offset": 0}

    state["catalogue_handler"] = catalogue_handler
    async with endpoint.lifespan():

        async def call(token: str, query: str) -> None:
            async with _sdk_client(app, token) as client:
                result = await client.call_tool("catalogue_search", {"q": query, "limit": 10})
                assert not result.is_error

        await asyncio.gather(call(TOKEN_A, "request-a"), call(TOKEN_B, "request-b"))

    seen = dict(state["catalogue_requests"])
    assert seen == {"request-a": f"Bearer {TOKEN_A}", "request-b": f"Bearer {TOKEN_B}"}
    assert endpoint._request_token.get() is None


@pytest.mark.asyncio
async def test_each_http_request_revalidates_revocation() -> None:
    app, endpoint, state = _test_app()
    async with endpoint.lifespan(), _sdk_client(app, TOKEN_A) as client:
        await client.list_tools()
        requests_before_revocation = len(state["current_requests"])
        state["rejected_tokens"].add(TOKEN_A)
        with pytest.raises(MCPError) as error:
            await client.call_tool("catalogue_search", {"q": "after-revoke"})
        assert TOKEN_A not in str(error.value)
    assert len(state["current_requests"]) > requests_before_revocation
    assert not state["catalogue_requests"]
    assert endpoint._request_token.get() is None


@pytest.mark.asyncio
async def test_sdk_request_body_limit_is_applied(monkeypatch: pytest.MonkeyPatch) -> None:
    import pandary.mcp_http as mcp_http

    monkeypatch.setattr(mcp_http, "MAX_JSON_BYTES", 128)
    app, endpoint, state = _test_app()
    async with (
        endpoint.lifespan(),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app),
            base_url="http://localhost",
            follow_redirects=False,
        ) as client,
    ):
        response = await client.post(
            API_PATH,
            headers={
                "Authorization": f"Bearer {TOKEN_A}",
                "Content-Type": "application/json",
            },
            content=b"x" * 129,
        )
    assert response.status_code == 413
    assert response.headers["cache-control"] == "no-store"
    assert state["current_requests"]


def test_provider_mode_ignores_ambient_credentials_and_fails_closed(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    request_tokens: ContextVar[str | None] = ContextVar("test_mcp_request_token", default=TOKEN_A)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "node-id", "version": 1})

    def should_not_open_credentials(*args: Any, **kwargs: Any) -> Any:
        raise AssertionError("provider mode opened a local credential store")

    def get_request_token() -> str:
        value = request_tokens.get()
        if value is None:
            raise RuntimeError("no request context")
        return value

    monkeypatch.setattr("pandary.mcp_server.CredentialStore", should_not_open_credentials)
    monkeypatch.setenv("PANDARY_MCP_API_URL", "https://attacker.example.test")
    monkeypatch.setenv("PANDARY_MCP_TOKEN", "legacy-session-secret")
    monkeypatch.setenv("PANDARY_MCP_CREDENTIALS", "/tmp/no-such-pandary-credential-file")

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            server = create_server(
                "http://127.0.0.1",
                http_client=http,
                token_provider=get_request_token,
            )
            async with Client(server) as client:
                result = await client.call_tool(
                    "node_get",
                    {"node_id": "0199d5e8-318f-7eb8-88d7-78322f1c1853", "detail": "full"},
                )
                assert not result.is_error
                assert seen[-1].url == httpx.URL(
                    "http://127.0.0.1/api/v1/nodes/0199d5e8-318f-7eb8-88d7-78322f1c1853"
                )
                assert seen[-1].headers["Authorization"] == f"Bearer {TOKEN_A}"
                request_tokens.set("legacy-session-secret")
                invalid = await client.call_tool(
                    "node_get",
                    {"node_id": "0199d5e8-318f-7eb8-88d7-78322f1c1853", "detail": "full"},
                )
                assert invalid.is_error
                assert "legacy-session-secret" not in str(invalid.content)
                assert len(seen) == 1

    asyncio.run(check())

    async def check_conflicting_sources() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            with pytest.raises(AdapterError, match="one Pandary MCP credential source"):
                create_server(
                    "http://127.0.0.1",
                    "explicit-token",
                    http_client=http,
                    token_provider=lambda: TOKEN_A,
                )

    asyncio.run(check_conflicting_sources())


def test_provider_mode_rejects_calls_without_request_context() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": "node-id", "version": 1})

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http:
            server = create_server(
                "http://127.0.0.1",
                http_client=http,
                token_provider=lambda: (_ for _ in ()).throw(RuntimeError("no request context")),
            )
            async with Client(server) as client:
                result = await client.call_tool(
                    "node_get", {"node_id": "0199d5e8-318f-7eb8-88d7-78322f1c1853"}
                )
                assert result.is_error
                assert "no request context" not in str(result.content)

    asyncio.run(check())
    assert seen == []


@pytest.mark.asyncio
async def test_http_client_lifecycle_closes_after_sdk_startup_failure() -> None:
    _, endpoint, _ = _test_app()

    @asynccontextmanager
    async def fail_startup(_app: Any) -> AsyncIterator[None]:
        raise RuntimeError("startup failed")
        yield

    endpoint.app.router.lifespan_context = fail_startup
    with pytest.raises(RuntimeError, match="startup failed"):
        async with endpoint.lifespan():
            pass
    assert endpoint.http_client.is_closed


@pytest.mark.asyncio
async def test_main_route_and_startup_failure_close_owned_resources(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class FakeEngine:
        disposed = False

        async def dispose(self) -> None:
            self.disposed = True

    engine = FakeEngine()
    monkeypatch.setattr(main_module, "create_engine", lambda _settings: engine)
    monkeypatch.setattr(main_module, "create_session_factory", lambda _engine: object())
    monkeypatch.setattr(main_module, "load_instance_id", lambda _settings: uuid.uuid4())

    def fail_discovery(_cls: type[Any], _settings: Settings, _instance_id: uuid.UUID) -> Any:
        raise RuntimeError("discovery startup failed")

    monkeypatch.setattr(
        main_module.DiscoveryConfiguration,
        "from_settings",
        classmethod(fail_discovery),
    )
    app = main_module.create_app(
        Settings(
            environment="test",
            discovery_enabled=True,
            web_origin=AnyHttpUrl("https://pandary.example.test"),
        )
    )
    mcp_routes = [route for route in app.router.routes if getattr(route, "path", None) == API_PATH]
    assert len(mcp_routes) == 1
    assert isinstance(mcp_routes[0], Route)
    assert mcp_routes[0].endpoint is app.state.mcp_http_endpoint
    assert not any(getattr(route, "path", None) == f"{API_PATH}/" for route in app.router.routes)

    with pytest.raises(ExceptionGroup) as startup_error:
        async with app.router.lifespan_context(app):
            pass
    assert len(startup_error.value.exceptions) == 1
    assert str(startup_error.value.exceptions[0]) == "discovery startup failed"

    assert app.state.mcp_http_endpoint.http_client.is_closed
    assert app.state.external_http.is_closed
    assert engine.disposed
    assert app.state.discovery_advertiser is None


@pytest.mark.asyncio
async def test_main_security_preflight_closes_mcp_without_creating_engine(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    settings = Settings(environment="test")
    app = main_module.create_app(settings)
    settings.environment = "production"
    engine_calls = 0

    def synthetic_security_errors(_settings: Settings) -> list[str]:
        return ["synthetic security issue"]

    def unexpected_engine(_settings: Settings) -> Any:
        nonlocal engine_calls
        engine_calls += 1
        raise AssertionError("database engine created before production preflight")

    monkeypatch.setattr(Settings, "security_configuration_errors", synthetic_security_errors)
    monkeypatch.setattr(main_module, "create_engine", unexpected_engine)

    with pytest.raises(RuntimeError, match="Invalid Pandary production security configuration"):
        async with app.router.lifespan_context(app):
            pass

    assert engine_calls == 0
    assert app.state.mcp_http_endpoint.http_client.is_closed


@pytest.mark.asyncio
async def test_main_cancellation_closes_owned_resources(monkeypatch: pytest.MonkeyPatch) -> None:
    class FakeEngine:
        disposed = False

        async def dispose(self) -> None:
            self.disposed = True

    engine = FakeEngine()
    monkeypatch.setattr(main_module, "create_engine", lambda _settings: engine)
    monkeypatch.setattr(main_module, "create_session_factory", lambda _engine: object())
    monkeypatch.setattr(main_module, "load_instance_id", lambda _settings: uuid.uuid4())
    app = main_module.create_app(Settings(environment="test"))
    started = asyncio.Event()

    async def serve_until_cancelled() -> None:
        async with app.router.lifespan_context(app):
            started.set()
            await asyncio.Event().wait()

    task = asyncio.create_task(serve_until_cancelled())
    await asyncio.wait_for(started.wait(), timeout=2)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task

    assert app.state.mcp_http_endpoint.http_client.is_closed
    assert app.state.external_http.is_closed
    assert engine.disposed
