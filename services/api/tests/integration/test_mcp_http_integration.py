"""PostgreSQL acceptance for the authenticated Pandary MCP HTTP route."""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import httpx2
import pytest
from mcp.client import Client
from mcp.client.streamable_http import streamable_http_client
from mcp.shared.exceptions import MCPError
from services.api.tests.integration.test_integration_credentials import (
    _bootstrap_browser,
    _create_member,
    _issue,
    _login_member,
    _reset,
    _settings,
)
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pandary.db.models import AuthSession, IntegrationToken
from pandary.identity.accounts import reset_operator_password
from pandary.identity.models import LocalOperator
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
API_PATH = "/api/v1/mcp"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


@asynccontextmanager
async def _sdk_client(
    app: Any,
    token: str,
    *,
    headers: dict[str, str] | None = None,
) -> AsyncIterator[Client]:
    client_headers = {"Authorization": f"Bearer {token}", **(headers or {})}
    async with httpx2.AsyncClient(
        transport=httpx2.ASGITransport(app=app),
        base_url="http://localhost",
        headers=client_headers,
        follow_redirects=False,
        trust_env=False,
    ) as http:
        transport = streamable_http_client(
            f"http://localhost{API_PATH}",
            http_client=http,
            terminate_on_close=False,
        )
        async with Client(transport, mode="auto") as client:
            yield client


async def _create_node(
    client: httpx.AsyncClient,
    csrf: str,
    *,
    name: str,
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/nodes",
        headers={"X-CSRF-Token": csrf},
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": "item",
            "provisional_name": name,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _catalogue_ids(client: Client, query: str) -> set[str]:
    result = await client.call_tool("catalogue_search", {"q": query, "limit": 50})
    assert not result.is_error, result.content
    return {str(item["id"]) for item in result.structured_content["results"]}


@pytest.mark.asyncio
async def test_http_mcp_reads_are_workspace_isolated_and_read_scope_denies_writes(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _reset()
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://localhost") as owner,
            httpx.AsyncClient(transport=transport, base_url="http://localhost") as second_workspace,
        ):
            owner_csrf = await _bootstrap_browser(owner)
            owner_workspace_id = (await owner.get("/api/v1/auth/me")).json()["workspace_id"]
            node = await _create_node(
                owner,
                owner_csrf,
                name="MCP workspace isolation witness",
            )
            owner_credential = await _issue(owner, owner_csrf, name="HTTP read-only")
            owner_token = str(owner_credential["access_token"])

            created_workspace = await owner.post(
                "/api/v1/identity/workspaces",
                headers={"X-CSRF-Token": owner_csrf},
                json={"name": "MCP isolated home", "slug": "mcp-isolated-home"},
            )
            assert created_workspace.status_code == 201, created_workspace.text
            foreign_workspace_id = created_workspace.json()["id"]
            login = await second_workspace.post(
                "/api/v1/auth/login",
                json={
                    "email": "integration-owner@example.test",
                    "password": "integration owner password",
                    "workspace_slug": "mcp-isolated-home",
                    "client_kind": "web",
                },
            )
            assert login.status_code == 200, login.text
            second_csrf = login.json()["csrf_token"]
            second_credential = await _issue(
                second_workspace, second_csrf, name="Other workspace read-only"
            )

        async with _sdk_client(
            app,
            owner_token,
            headers={"X-Pandary-Workspace-Id": str(owner_workspace_id)},
        ) as owner_mcp:
            assert str(node["id"]) in await _catalogue_ids(
                owner_mcp, "MCP workspace isolation witness"
            )
            processing = await owner_mcp.call_tool(
                "processing_start",
                {
                    "node_id": str(uuid.uuid7()),
                    "observation_id": str(uuid.uuid7()),
                    "idempotency_key": "read-only-http-mcp-processing",
                },
            )
            review = await owner_mcp.call_tool(
                "review_decide",
                {
                    "proposal_id": str(uuid.uuid7()),
                    "subject_type": "field",
                    "decision": "accept",
                    "operation_id": str(uuid.uuid7()),
                },
            )
            assert processing.is_error and "HTTP 403" in str(processing.content)
            assert review.is_error and "HTTP 403" in str(review.content)

        async with _sdk_client(app, str(second_credential["access_token"])) as other_mcp:
            assert str(node["id"]) not in await _catalogue_ids(
                other_mcp, "MCP workspace isolation witness"
            )
            inaccessible = await other_mcp.call_tool(
                "node_get", {"node_id": str(node["id"]), "detail": "full"}
            )
            assert inaccessible.is_error and "HTTP 404" in str(inaccessible.content)

        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as raw:
            mismatch = await raw.post(
                API_PATH,
                headers={
                    "Authorization": f"Bearer {owner_token}",
                    "X-Pandary-Workspace-Id": str(foreign_workspace_id),
                    "Accept": "application/json, text/event-stream",
                },
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "server/discover",
                    "params": {},
                },
            )
        assert mismatch.status_code == 409
        assert mismatch.json()["detail"]["code"] == "workspace_context_mismatch"
        assert mismatch.headers["cache-control"] == "no-store"


@pytest.mark.asyncio
async def test_http_mcp_rechecks_token_revocation_and_expiry(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _reset()
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with httpx.AsyncClient(transport=transport, base_url="http://localhost") as browser:
            csrf = await _bootstrap_browser(browser)
            revoked = await _issue(browser, csrf, name="HTTP revoked")
            expiring = await _issue(browser, csrf, name="HTTP expiring")
            revoked_id = uuid.UUID(str(revoked["credential"]["id"]))
            expiring_id = uuid.UUID(str(expiring["credential"]["id"]))

            async with _sdk_client(app, str(revoked["access_token"])) as client:
                assert await _catalogue_ids(client, "before revoke") == set()
                revoked_response = await browser.post(
                    f"/api/v1/integrations/{revoked_id}/revoke",
                    headers={"X-CSRF-Token": csrf},
                )
                assert revoked_response.status_code == 204
                with pytest.raises(MCPError):
                    await client.call_tool("catalogue_search", {"q": "after revoke"})

            async with _sdk_client(app, str(expiring["access_token"])) as client:
                assert await _catalogue_ids(client, "before expiry") == set()
                engine = create_async_engine(DATABASE_URL)
                try:
                    async with engine.begin() as connection:
                        await connection.execute(
                            update(AuthSession)
                            .where(
                                AuthSession.id
                                == select(IntegrationToken.session_id)
                                .where(IntegrationToken.id == expiring_id)
                                .scalar_subquery()
                            )
                            .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
                        )
                finally:
                    await engine.dispose()
                with pytest.raises(MCPError):
                    await client.call_tool("catalogue_search", {"q": "after expiry"})


@pytest.mark.parametrize("transition", ["deactivate", "reset"])
@pytest.mark.asyncio
async def test_http_mcp_rejects_member_token_after_account_or_membership_invalidation(
    tmp_path: Path,
    transition: str,
) -> None:
    assert DATABASE_URL is not None
    await _reset()
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://localhost") as owner,
            httpx.AsyncClient(transport=transport, base_url="http://localhost") as member,
        ):
            owner_csrf = await _bootstrap_browser(owner)
            member_info = await _create_member(owner, owner_csrf)
            member_csrf = await _login_member(member)
            credential = await _issue(member, member_csrf, name=f"HTTP member {transition}")
            token = str(credential["access_token"])

            async with _sdk_client(app, token) as client:
                assert await _catalogue_ids(client, "before invalidation") == set()
                if transition == "deactivate":
                    changed = await owner.patch(
                        f"/api/v1/identity/members/{member_info['id']}",
                        headers={"X-CSRF-Token": owner_csrf},
                        json={"expected_version": member_info["version"], "active": False},
                    )
                    assert changed.status_code == 200, changed.text
                else:
                    assert DATABASE_URL is not None
                    engine = create_async_engine(DATABASE_URL)
                    sessions = async_sessionmaker(engine, expire_on_commit=False)
                    try:
                        async with sessions() as session:
                            reset = await reset_operator_password(
                                session,
                                account_id=uuid.UUID(str(member_info["account_id"])),
                                temporary_password="new member password",
                                must_change_password=True,
                                authority=LocalOperator(),
                            )
                            assert reset.counts.sessions >= 2
                            await session.commit()
                    finally:
                        await engine.dispose()
                with pytest.raises(MCPError):
                    await client.call_tool("catalogue_search", {"q": "after invalidation"})
