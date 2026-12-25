"""Authenticated, stateless Streamable HTTP transport for Pandary MCP."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from contextvars import ContextVar, Token
from typing import Any
from urllib.parse import urlsplit

import httpx
from mcp.server.transport_security import TransportSecuritySettings
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from pandary.config import Settings
from pandary.mcp_auth.models import validate_integration_token
from pandary.mcp_server import MAX_JSON_BYTES, AdapterError, create_server

_INTERNAL_API_URL = "http://127.0.0.1"
_CURRENT_CREDENTIAL_PATH = "/api/v1/integrations/current"
_WORKSPACE_HEADER = b"x-pandary-workspace-id"
_AUTH_CHALLENGE = b'Bearer realm="Pandary MCP"'
_LOOPBACK_HOSTS = ("localhost", "127.0.0.1", "[::1]")


def _origin(value: str) -> str:
    parsed = urlsplit(value)
    return f"{parsed.scheme}://{parsed.netloc}"


def _security_settings(settings: Settings) -> TransportSecuritySettings:
    configured_origin = _origin(str(settings.web_origin))
    configured_host = urlsplit(configured_origin).netloc
    return TransportSecuritySettings(
        enable_dns_rebinding_protection=True,
        allowed_hosts=list(
            dict.fromkeys(
                [
                    configured_host,
                    *_LOOPBACK_HOSTS,
                    *(f"{host}:*" for host in _LOOPBACK_HOSTS),
                ]
            )
        ),
        allowed_origins=list(
            dict.fromkeys(
                [
                    configured_origin,
                    *(
                        f"http://{host}{port_suffix}"
                        for host in _LOOPBACK_HOSTS
                        for port_suffix in ("", ":*")
                    ),
                ]
            )
        ),
    )


def _header_values(scope: Scope, name: bytes) -> list[bytes]:
    return [value for key, value in scope.get("headers", []) if key.lower() == name]


def _valid_port(value: str) -> bool:
    if len(value) > 5 or not value.isascii() or not value.isdecimal():
        return False
    port = int(value)
    return 1 <= port <= 65535


def _host_allowed(value: bytes, settings: Settings) -> bool:
    try:
        host = value.decode("ascii")
    except UnicodeDecodeError:
        return False
    if not host or host != host.strip() or any(char in host for char in "/\\@?#"):
        return False
    folded = host.casefold()
    configured_host = urlsplit(_origin(str(settings.web_origin))).netloc.casefold()
    if folded == configured_host or folded in _LOOPBACK_HOSTS:
        return True
    for loopback in _LOOPBACK_HOSTS:
        prefix = f"{loopback}:"
        if folded.startswith(prefix) and _valid_port(folded[len(prefix) :]):
            return True
    return False


def _origin_allowed(value: bytes, settings: Settings) -> bool:
    try:
        origin = value.decode("ascii")
    except UnicodeDecodeError:
        return False
    try:
        parsed = urlsplit(origin)
        if (
            not parsed.scheme
            or not parsed.netloc
            or parsed.path
            or parsed.query
            or parsed.fragment
            or parsed.username is not None
            or parsed.password is not None
        ):
            return False
    except ValueError:
        return False
    configured_origin = _origin(str(settings.web_origin)).casefold()
    if origin.casefold() == configured_origin:
        return True
    if parsed.scheme.casefold() != "http":
        return False
    netloc = parsed.netloc.casefold()
    if netloc in _LOOPBACK_HOSTS:
        return True
    for loopback in _LOOPBACK_HOSTS:
        prefix = f"{loopback}:"
        if netloc.startswith(prefix) and _valid_port(netloc[len(prefix) :]):
            return True
    return False


def _authorization_token(scope: Scope) -> str | None:
    values = _header_values(scope, b"authorization")
    if len(values) != 1:
        return None
    try:
        authorization = values[0].decode("ascii")
    except UnicodeDecodeError:
        return None
    if authorization.count(" ") != 1:
        return None
    scheme, value = authorization.split(" ", 1)
    if scheme.casefold() != "bearer":
        return None
    try:
        return validate_integration_token(value)
    except ValueError:
        return None


async def _send_json(
    send: Send,
    status_code: int,
    body: dict[str, Any],
    *,
    headers: list[tuple[bytes, bytes]] | None = None,
) -> None:
    encoded = json.dumps(body, separators=(",", ":")).encode("utf-8")
    response_headers = [
        (b"content-type", b"application/json; charset=utf-8"),
        (b"content-length", str(len(encoded)).encode("ascii")),
        (b"cache-control", b"no-store"),
    ]
    if headers:
        response_headers.extend(headers)
    await send({"type": "http.response.start", "status": status_code, "headers": response_headers})
    await send({"type": "http.response.body", "body": encoded})


class MCPHttpEndpoint:
    """ASGI guard in front of the SDK's stateless Streamable HTTP app."""

    def __init__(self, api_app: ASGIApp, settings: Settings) -> None:
        self._api_app = api_app
        self._settings = settings
        self._request_token: ContextVar[str | None] = ContextVar(
            f"pandary_mcp_request_token_{id(self)}", default=None
        )
        self.http_client = httpx.AsyncClient(
            transport=httpx.ASGITransport(app=api_app),
            base_url=_INTERNAL_API_URL,
            follow_redirects=False,
        )
        self.http_client.headers.clear()

        def token_provider() -> str:
            token = self._request_token.get()
            if token is None:
                raise AdapterError("Pandary MCP integration credential is unavailable")
            return token

        server = create_server(
            _INTERNAL_API_URL,
            http_client=self.http_client,
            token_provider=token_provider,
        )
        self.app = server.streamable_http_app(
            streamable_http_path="/api/v1/mcp",
            stateless_http=True,
            json_response=True,
            max_request_body_size=MAX_JSON_BYTES,
            transport_security=_security_settings(settings),
        )

    @asynccontextmanager
    async def lifespan(self) -> AsyncIterator[None]:
        """Own the shared client and enter the SDK session/server lifespan once."""
        try:
            async with self.http_client, self.app.router.lifespan_context(self.app):
                yield
        finally:
            if not self.http_client.is_closed:
                await self.http_client.aclose()

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        async def no_store_send(message: Message) -> None:
            if message["type"] == "http.response.start":
                headers = [
                    (key, value)
                    for key, value in message.get("headers", [])
                    if key.lower() != b"cache-control"
                ]
                headers.append((b"cache-control", b"no-store"))
                message = {**message, "headers": headers}
            await send(message)

        host_values = _header_values(scope, b"host")
        if len(host_values) != 1 or not _host_allowed(host_values[0], self._settings):
            await _send_json(no_store_send, 421, {"detail": "Invalid MCP Host header"})
            return

        origin_values = _header_values(scope, b"origin")
        if len(origin_values) > 1 or (
            origin_values and not _origin_allowed(origin_values[0], self._settings)
        ):
            await _send_json(no_store_send, 403, {"detail": "Invalid MCP Origin header"})
            return

        integration_token = _authorization_token(scope)
        if integration_token is None:
            await self._send_unauthorized(no_store_send)
            return

        workspace_values = _header_values(scope, _WORKSPACE_HEADER)
        if len(workspace_values) > 1:
            await _send_json(no_store_send, 422, {"detail": "Invalid integration request"})
            return
        auth_headers = {"Authorization": f"Bearer {integration_token}"}
        if workspace_values:
            try:
                auth_headers["X-Pandary-Workspace-Id"] = workspace_values[0].decode("ascii")
            except UnicodeDecodeError:
                await _send_json(no_store_send, 422, {"detail": "Invalid integration request"})
                return

        try:
            current = await self.http_client.get(_CURRENT_CREDENTIAL_PATH, headers=auth_headers)
        except Exception:
            await _send_json(
                no_store_send,
                503,
                {"detail": "Pandary MCP authentication service unavailable"},
            )
            return

        if current.status_code == 409:
            await _send_json(
                no_store_send,
                409,
                {
                    "detail": {
                        "code": "workspace_context_mismatch",
                        "message": "Workspace context does not match the integration credential.",
                    }
                },
            )
            return
        if current.status_code == 422:
            await _send_json(no_store_send, 422, {"detail": "Invalid integration request"})
            return
        if current.status_code >= 500:
            await _send_json(
                no_store_send,
                503,
                {"detail": "Pandary MCP authentication service unavailable"},
            )
            return
        if current.status_code != 200:
            await self._send_unauthorized(no_store_send)
            return

        token_context: Token[str | None] = self._request_token.set(integration_token)
        try:
            await self.app(scope, receive, no_store_send)
        finally:
            self._request_token.reset(token_context)

    @staticmethod
    async def _send_unauthorized(send: Send) -> None:
        await _send_json(
            send,
            401,
            {"detail": "Integration bearer authentication required"},
            headers=[(b"www-authenticate", _AUTH_CHALLENGE)],
        )
