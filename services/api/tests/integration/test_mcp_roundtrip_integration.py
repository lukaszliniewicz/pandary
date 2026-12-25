"""Real MCP SDK, ASGI REST, and PostgreSQL mobile refresh round trip."""

from __future__ import annotations

import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from mcp.client import Client
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import AuthSession
from pandary.main import create_app
from pandary.mcp_credentials import CredentialStore, save_credentials
from pandary.mcp_server import create_server

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
API_URL = "http://127.0.0.1/api/v1"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


async def _truncate_accounts() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_expired_mobile_token_refreshes_through_sdk_and_real_api(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert DATABASE_URL is not None
    await _truncate_accounts()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("mcp-roundtrip-integration-secret"),
    )
    app = create_app(settings)
    credentials_path = tmp_path / "mcp-credentials.json"
    exchanges: list[tuple[str, str, int]] = []

    async def record_response(response: httpx.Response) -> None:
        exchanges.append((response.request.method, response.request.url.path, response.status_code))

    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as browser:
                bootstrap = await browser.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "mcp-roundtrip@example.test",
                        "password": "mcp roundtrip integration password",
                        "workspace_name": "MCP roundtrip home",
                    },
                )
                assert bootstrap.status_code == 201
                workspace_slug = bootstrap.json()["workspace"]["slug"]

            device_id = uuid.uuid7()
            async with httpx.AsyncClient(
                transport=transport, base_url="http://127.0.0.1"
            ) as mobile:
                login = await mobile.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "mcp-roundtrip@example.test",
                        "password": "mcp roundtrip integration password",
                        "workspace_slug": workspace_slug,
                        "client_kind": "mobile",
                        "device": {
                            "id": str(device_id),
                            "display_name": "MCP integration client",
                            "platform": "other",
                        },
                    },
                )
                assert login.status_code == 200
                old_access = login.json()["access_token"]
                old_refresh = login.json()["refresh_token"]
                assert isinstance(old_access, str) and isinstance(old_refresh, str)

            save_credentials(credentials_path, API_URL, old_access, old_refresh)
            async with app.state.session_factory() as session:
                auth_session = await session.scalar(
                    select(AuthSession).where(AuthSession.device_id == device_id)
                )
                assert auth_session is not None
                auth_session.expires_at = datetime.now(UTC) - timedelta(seconds=1)
                await session.commit()

            monkeypatch.setenv("PANDARY_MCP_CREDENTIALS", str(credentials_path))
            monkeypatch.delenv("PANDARY_MCP_TOKEN", raising=False)
            async with (
                httpx.AsyncClient(
                    transport=transport,
                    base_url="http://127.0.0.1",
                    follow_redirects=False,
                    event_hooks={"response": [record_response]},
                ) as api_client,
                Client(create_server(API_URL, http_client=api_client)) as sdk,
            ):
                discovered = {tool.name for tool in (await sdk.list_tools()).tools}
                assert {"catalogue_search", "review_list", "profiles_list"} <= discovered

                catalogue = await sdk.call_tool("catalogue_search", {"limit": 5})
                assert catalogue.is_error is False
                assert isinstance(catalogue.structured_content["results"], list)
                assert exchanges[:3] == [
                    ("GET", "/api/v1/catalogue", 401),
                    ("POST", "/api/v1/auth/refresh", 200),
                    ("GET", "/api/v1/catalogue", 200),
                ]

                review = await sdk.call_tool(
                    "review_list", {"node_id": str(uuid.uuid7()), "limit": 5}
                )
                assert review.is_error is False
                assert review.structured_content["proposals"] == []
                assert ("GET", "/api/v1/review", 200) in exchanges

                profiles = await sdk.call_tool("profiles_list", {})
                assert profiles.is_error is False
                assert ("GET", "/api/v1/processing-profiles", 200) in exchanges
                assert (
                    sum(
                        1
                        for method, path, _ in exchanges
                        if method == "POST" and path == "/api/v1/auth/refresh"
                    )
                    == 1
                )

            persisted = json.loads(credentials_path.read_text())
            assert persisted["api_url"] == API_URL
            assert bool(persisted["access_token"] != old_access)
            assert bool(persisted["refresh_token"] != old_refresh)
            with CredentialStore(credentials_path, API_URL) as reopened:
                assert bool(reopened.access_token == persisted["access_token"])
    finally:
        await _truncate_accounts()
