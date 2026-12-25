"""PostgreSQL acceptance for browser-issued and browser-approved integration credentials."""

import asyncio
import inspect
import os
import re
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from pydantic import SecretStr
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pandary.config import Settings
from pandary.db import Base
from pandary.db.models import AuthSession, IntegrationAuthorization, IntegrationToken
from pandary.db.revision import EXPECTED_DATABASE_REVISION
from pandary.identity.accounts import reset_operator_password, set_operator_account_active
from pandary.identity.models import LocalOperator
from pandary.main import create_app
from pandary.security import token_digest

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


async def _reset() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "TRUNCATE TABLE integration_authorizations, "
                    "authentication_throttles, accounts CASCADE"
                )
            )
    finally:
        await engine.dispose()


async def _bootstrap_browser(browser: httpx.AsyncClient) -> str:
    bootstrap = await browser.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "integration-owner@example.test",
            "password": "integration owner password",
            "workspace_name": "Home",
            "client_kind": "web",
        },
    )
    assert bootstrap.status_code == 201, bootstrap.text
    return bootstrap.json()["csrf_token"]


async def _create_member(
    owner: httpx.AsyncClient, csrf: str, *, email: str = "integration-member@example.test"
) -> dict[str, object]:
    created = await owner.post(
        "/api/v1/identity/members",
        headers={"X-CSRF-Token": csrf},
        json={
            "email": email,
            "temporary_password": "member integration password",
            "role": "member",
            "must_change_password": False,
        },
    )
    assert created.status_code == 201, created.text
    return created.json()


async def _login_member(
    browser: httpx.AsyncClient, *, email: str = "integration-member@example.test"
) -> str:
    login = await browser.post(
        "/api/v1/auth/login",
        json={
            "email": email,
            "password": "member integration password",
            "workspace_slug": "home",
            "client_kind": "web",
        },
    )
    assert login.status_code == 200, login.text
    return login.json()["csrf_token"]


async def _issue(
    browser: httpx.AsyncClient,
    csrf: str,
    *,
    name: str,
    scopes: list[str] | None = None,
) -> dict[str, Any]:
    response = await browser.post(
        "/api/v1/integrations",
        headers={"X-CSRF-Token": csrf},
        json={"name": name, "scopes": scopes or ["catalogue:read"]},
    )
    assert response.status_code == 201, response.text
    return response.json()


def _settings(tmp_path: Path) -> Settings:
    assert DATABASE_URL is not None
    return Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("integration-test-secret"),
    )


@pytest.mark.asyncio
async def test_browser_issued_token_is_scoped_and_revocable(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _reset()
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as browser:
            csrf = await _bootstrap_browser(browser)
            for bad_headers in ({}, {"X-CSRF-Token": "wrong"}):
                forbidden_issue = await browser.post(
                    "/api/v1/integrations",
                    headers=bad_headers,
                    json={"name": "Rejected", "scopes": ["catalogue:read"]},
                )
                assert forbidden_issue.status_code == 403
            operation_id = uuid.uuid7()
            created = await browser.post(
                "/api/v1/integrations",
                headers={"X-CSRF-Token": csrf},
                json={"id": str(operation_id), "name": "Read client", "scopes": ["catalogue:read"]},
            )
            assert created.status_code == 201, created.text
            token = created.json()["access_token"]
            assert token.startswith("pdy_it_")
            assert created.json()["credential"]["id"] == str(operation_id)
            assert created.headers["cache-control"] == "no-store"
            repeat = await browser.post(
                "/api/v1/integrations",
                headers={"X-CSRF-Token": csrf},
                json={"id": str(operation_id), "name": "Read client", "scopes": ["catalogue:read"]},
            )
            assert repeat.status_code == 409
            assert token not in repeat.text
            listed = await browser.get("/api/v1/integrations")
            assert listed.status_code == 200
            assert len(listed.json()) == 1
            assert token not in listed.text
            default_sessions = await browser.get("/api/v1/identity/sessions")
            assert default_sessions.status_code == 200
            assert [item["client_kind"] for item in default_sessions.json()["items"]] == ["web"]
            all_sessions = await browser.get(
                "/api/v1/identity/sessions", params={"include_integrations": "true"}
            )
            assert all_sessions.status_code == 200
            assert sorted(item["client_kind"] for item in all_sessions.json()["items"]) == [
                "integration",
                "web",
            ]
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bearer = {"Authorization": f"Bearer {token}"}
                assert (await client.get("/api/v1/auth/me", headers=bearer)).status_code == 200
                current = await client.get("/api/v1/integrations/current", headers=bearer)
                assert current.status_code == 200
                assert current.json()["id"] == str(operation_id)
                assert (await client.get("/api/v1/catalogue", headers=bearer)).status_code == 200
                denied = await client.post("/api/v1/transcription/jobs", headers=bearer, json={})
                assert denied.status_code == 403
                assert denied.json()["detail"]["code"] == "integration_scope_required"
                assert (await client.get("/api/v1/integrations", headers=bearer)).status_code == 403
                assert (
                    await client.post(
                        "/api/v1/integrations",
                        headers=bearer,
                        json={"name": "Nested", "scopes": ["catalogue:read"]},
                    )
                ).status_code == 403
                assert (
                    await client.post(
                        "/api/v1/auth/change-password",
                        headers=bearer,
                        json={"current_password": "guess", "new_password": "a new secure password"},
                    )
                ).status_code == 403
                assert (
                    await client.post(
                        "/api/v1/auth/switch-workspace",
                        headers=bearer,
                        json={"workspace_id": str(uuid.uuid7())},
                    )
                ).status_code == 403
                client.cookies.set(app.state.settings.session_cookie_name, token)
                cookie_attempt = await client.get("/api/v1/auth/me")
                assert cookie_attempt.status_code == 401
                engine = create_async_engine(DATABASE_URL)
                try:
                    async with engine.connect() as connection:
                        row = (
                            await connection.execute(
                                select(AuthSession.token_hash)
                                .join(
                                    IntegrationToken, IntegrationToken.session_id == AuthSession.id
                                )
                                .where(IntegrationToken.id == operation_id)
                            )
                        ).scalar_one()
                        assert token.encode() not in row
                finally:
                    await engine.dispose()
                revoked = await browser.post(
                    f"/api/v1/integrations/{operation_id}/revoke",
                    headers={"X-CSRF-Token": csrf},
                )
                assert revoked.status_code == 204
                assert (await client.get("/api/v1/auth/me", headers=bearer)).status_code == 401


@pytest.mark.asyncio
async def test_parallel_reads_and_independent_revoke_or_expiry(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _reset()
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://test") as browser,
            httpx.AsyncClient(transport=transport, base_url="http://test") as client,
        ):
            csrf = await _bootstrap_browser(browser)
            first, retained, expiring = [
                await _issue(browser, csrf, name=name)
                for name in ("Revocable", "Retained", "Expiring")
            ]
            first_token = str(first["access_token"])
            retained_token = str(retained["access_token"])
            expiring_token = str(expiring["access_token"])
            bearer = {"Authorization": f"Bearer {first_token}"}
            parallel = await asyncio.gather(
                *[
                    client.get(path, headers=bearer)
                    for _ in range(4)
                    for path in ("/api/v1/auth/me", "/api/v1/catalogue")
                ]
            )
            assert all(response.status_code == 200 for response in parallel)
            first_id = first["credential"]["id"]
            revoked = await browser.post(
                f"/api/v1/integrations/{first_id}/revoke",
                headers={"X-CSRF-Token": csrf},
            )
            assert revoked.status_code == 204
            assert (await client.get("/api/v1/auth/me", headers=bearer)).status_code == 401
            retained_bearer = {"Authorization": f"Bearer {retained_token}"}
            assert (await client.get("/api/v1/auth/me", headers=retained_bearer)).status_code == 200
            engine = create_async_engine(DATABASE_URL)
            try:
                async with engine.begin() as connection:
                    await connection.execute(
                        update(AuthSession)
                        .where(
                            AuthSession.id
                            == select(IntegrationToken.session_id)
                            .where(
                                IntegrationToken.id == uuid.UUID(str(expiring["credential"]["id"]))
                            )
                            .scalar_subquery()
                        )
                        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
                    )
            finally:
                await engine.dispose()
            assert (
                await client.get(
                    "/api/v1/auth/me", headers={"Authorization": f"Bearer {expiring_token}"}
                )
            ).status_code == 401
            assert (await client.get("/api/v1/auth/me", headers=retained_bearer)).status_code == 200
            listed = await browser.get("/api/v1/integrations")
            assert listed.status_code == 200
            assert len(listed.json()) == 3
            assert listed.json()[0]["id"] == retained["credential"]["id"]


@pytest.mark.asyncio
async def test_account_workspace_isolation_and_existing_role_authority(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _reset()
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://test") as owner,
            httpx.AsyncClient(transport=transport, base_url="http://test") as member,
            httpx.AsyncClient(transport=transport, base_url="http://test") as second_workspace,
            httpx.AsyncClient(transport=transport, base_url="http://test") as client,
        ):
            owner_csrf = await _bootstrap_browser(owner)
            home = (await owner.get("/api/v1/auth/me")).json()["workspace_id"]
            owner_token = await _issue(owner, owner_csrf, name="Home owner")
            owner_token_id = owner_token["credential"]["id"]
            await _create_member(owner, owner_csrf)
            member_csrf = await _login_member(member)
            assert (await member.get("/api/v1/integrations")).json() == []
            assert (
                await member.post(
                    f"/api/v1/integrations/{owner_token_id}/revoke",
                    headers={"X-CSRF-Token": member_csrf},
                )
            ).status_code == 404
            member_token = await _issue(
                member,
                member_csrf,
                name="Member processor",
                scopes=["catalogue:read", "processing:run", "review:write"],
            )
            member_bearer = {"Authorization": f"Bearer {member_token['access_token']}"}
            missing_node = await client.post(
                f"/api/v1/nodes/{uuid.uuid7()}/process",
                headers=member_bearer,
                json={"idempotency_key": "missing-node", "observation_id": str(uuid.uuid7())},
            )
            assert missing_node.status_code == 404
            admin_settings = await client.get(
                "/api/v1/transcription/settings",
                headers=member_bearer,
            )
            assert admin_settings.status_code == 403
            assert admin_settings.json()["detail"] == "Administrator required"
            created_workspace = await owner.post(
                "/api/v1/identity/workspaces",
                headers={"X-CSRF-Token": owner_csrf},
                json={"name": "Integration second", "slug": "integration-second"},
            )
            assert created_workspace.status_code == 201, created_workspace.text
            foreign_workspace_id = created_workspace.json()["id"]
            login = await second_workspace.post(
                "/api/v1/auth/login",
                json={
                    "email": "integration-owner@example.test",
                    "password": "integration owner password",
                    "workspace_slug": "integration-second",
                    "client_kind": "web",
                },
            )
            assert login.status_code == 200, login.text
            second_csrf = login.json()["csrf_token"]
            assert (await second_workspace.get("/api/v1/integrations")).json() == []
            assert (
                await second_workspace.post(
                    f"/api/v1/integrations/{owner_token_id}/revoke",
                    headers={"X-CSRF-Token": second_csrf},
                )
            ).status_code == 404
            foreign_header = await client.get(
                "/api/v1/auth/me",
                headers={
                    "Authorization": f"Bearer {owner_token['access_token']}",
                    "X-Pandary-Workspace-Id": foreign_workspace_id,
                },
            )
            assert foreign_header.status_code == 409
            assert foreign_header.json()["detail"]["code"] == "workspace_context_mismatch"
            assert (
                await client.get(
                    "/api/v1/auth/me",
                    headers={
                        "Authorization": f"Bearer {owner_token['access_token']}",
                        "X-Pandary-Workspace-Id": home,
                    },
                )
            ).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("transition", ["reset", "disable", "deactivate"])
async def test_account_and_membership_transitions_revoke_existing_token(
    tmp_path: Path,
    transition: str,
) -> None:
    assert DATABASE_URL is not None
    await _reset()
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://test") as owner,
            httpx.AsyncClient(transport=transport, base_url="http://test") as member,
            httpx.AsyncClient(transport=transport, base_url="http://test") as client,
        ):
            owner_csrf = await _bootstrap_browser(owner)
            member_info = await _create_member(owner, owner_csrf)
            member_csrf = await _login_member(member)
            token = await _issue(member, member_csrf, name=f"Before {transition}")
            bearer = {"Authorization": f"Bearer {token['access_token']}"}
            assert (await client.get("/api/v1/auth/me", headers=bearer)).status_code == 200
            if transition == "deactivate":
                changed = await owner.patch(
                    f"/api/v1/identity/members/{member_info['id']}",
                    headers={"X-CSRF-Token": owner_csrf},
                    json={"expected_version": member_info["version"], "active": False},
                )
                assert changed.status_code == 200, changed.text
                assert changed.json()["active"] is False
            else:
                engine = create_async_engine(DATABASE_URL)
                factory = async_sessionmaker(engine, expire_on_commit=False)
                try:
                    async with factory() as session:
                        if transition == "reset":
                            result = await reset_operator_password(
                                session,
                                account_id=uuid.UUID(str(member_info["account_id"])),
                                temporary_password="new member password",
                                must_change_password=True,
                                authority=LocalOperator(),
                            )
                        else:
                            result = await set_operator_account_active(
                                session,
                                account_id=uuid.UUID(str(member_info["account_id"])),
                                active=False,
                                authority=LocalOperator(),
                            )
                        assert result.counts.sessions >= 2
                        await session.commit()
                finally:
                    await engine.dispose()
            assert (await client.get("/api/v1/auth/me", headers=bearer)).status_code == 401
            assert (await client.get("/api/v1/catalogue", headers=bearer)).status_code == 401


@pytest.mark.asyncio
async def test_authorization_denial_expiry_workspace_and_source_limit(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _reset()
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://test") as browser,
            httpx.AsyncClient(transport=transport, base_url="http://test") as client,
        ):
            csrf = await _bootstrap_browser(browser)

            async def start(workspace_slug: str | None = None) -> httpx.Response:
                payload: dict[str, object] = {
                    "name": "Pending client",
                    "scopes": ["catalogue:read"],
                }
                if workspace_slug is not None:
                    payload["workspace_slug"] = workspace_slug
                return await client.post("/api/v1/integration-authorizations", json=payload)

            denied_request = await start()
            assert denied_request.status_code == 201
            denied_code = denied_request.json()["user_code"]
            assert (
                await client.get(f"/api/v1/integration-authorizations/{denied_code}")
            ).status_code == 401
            for _ in range(2):
                denied = await browser.post(
                    f"/api/v1/integration-authorizations/{denied_code}/decide",
                    headers={"X-CSRF-Token": csrf},
                    json={"approve": False},
                )
                assert denied.status_code == 200
                assert denied.json() == {"status": "denied", "credential": None}
            denied_poll = await client.post(
                "/api/v1/integration-authorizations/poll",
                json={"device_code": denied_request.json()["device_code"]},
            )
            assert denied_poll.json() == {"status": "denied", "credential": None}

            mismatch = await start("another-workspace")
            assert mismatch.status_code == 201
            mismatch_code = mismatch.json()["user_code"]
            mismatch_decision = await browser.post(
                f"/api/v1/integration-authorizations/{mismatch_code}/decide",
                headers={"X-CSRF-Token": csrf},
                json={"approve": True},
            )
            assert mismatch_decision.status_code == 409
            pending = await client.post(
                "/api/v1/integration-authorizations/poll",
                json={"device_code": mismatch.json()["device_code"]},
            )
            assert pending.json() == {"status": "pending", "credential": None}

            expired = await start()
            assert expired.status_code == 201
            engine = create_async_engine(DATABASE_URL)
            try:
                async with engine.begin() as connection:
                    await connection.execute(
                        update(IntegrationAuthorization)
                        .where(
                            IntegrationAuthorization.candidate_token_hash
                            == token_digest(
                                expired.json()["device_code"], app.state.settings.auth_active_key
                            )
                        )
                        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
                    )
            finally:
                await engine.dispose()
            expired_poll = await client.post(
                "/api/v1/integration-authorizations/poll",
                json={"device_code": expired.json()["device_code"]},
            )
            assert expired_poll.json() == {"status": "expired", "credential": None}
            for _ in range(7):
                assert (await start()).status_code == 201
            limited = await start()
            assert limited.status_code == 429
            engine = create_async_engine(DATABASE_URL)
            factory = async_sessionmaker(engine, expire_on_commit=False)
            try:
                async with factory() as session:
                    now = datetime.now(UTC)
                    pending_count = await session.scalar(
                        select(func.count(IntegrationAuthorization.id)).where(
                            IntegrationAuthorization.decided_at.is_(None),
                            IntegrationAuthorization.expires_at > now,
                        )
                    )
                    assert pending_count is not None
                    session.add_all(
                        [
                            IntegrationAuthorization(
                                id=uuid.uuid7(),
                                candidate_token_hash=os.urandom(32),
                                user_code_digest=os.urandom(32),
                                source_digest=os.urandom(32),
                                name="Cap fixture",
                                scopes=["catalogue:read"],
                                expiry_days=365,
                                workspace_slug=None,
                                canonical_origin=str(app.state.settings.web_origin).rstrip("/"),
                                created_at=now,
                                expires_at=now + timedelta(minutes=10),
                            )
                            for _ in range(500 - pending_count)
                        ]
                    )
                    await session.commit()
            finally:
                await engine.dispose()
            other_source = httpx.ASGITransport(app=app, client=("198.51.100.42", 9000))
            async with httpx.AsyncClient(transport=other_source, base_url="http://test") as other:
                global_limited = await other.post(
                    "/api/v1/integration-authorizations",
                    json={"name": "Cap witness", "scopes": ["catalogue:read"]},
                )
                assert global_limited.status_code == 429
                assert global_limited.headers["retry-after"] == "300"


@pytest.mark.asyncio
async def test_authorization_start_limit_uses_the_resolved_client_address(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _reset()
    app = create_app(_settings(tmp_path))
    async with app.router.lifespan_context(app):

        async def start(peer: str, forwarded_for: str | None) -> httpx.Response:
            transport = httpx.ASGITransport(app=app, client=(peer, 9000))
            headers = {"X-Forwarded-For": forwarded_for} if forwarded_for is not None else {}
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                return await client.post(
                    "/api/v1/integration-authorizations",
                    headers=headers,
                    json={"name": "Proxy client", "scopes": ["catalogue:read"]},
                )

        for _ in range(10):
            assert (await start("172.18.0.4", "203.0.113.10, 172.18.0.3")).status_code == 201
        assert (await start("172.18.0.4", "203.0.113.10, 172.18.0.3")).status_code == 429
        assert (await start("172.18.0.4", "203.0.113.11, 172.18.0.3")).status_code == 201

        for index in range(10):
            assert (await start("203.0.113.80", f"198.51.100.{index + 20}")).status_code == 201
        ignored = await start("203.0.113.80", "198.51.100.99")
        assert ignored.status_code == 429


@pytest.mark.asyncio
async def test_authorization_approval_repeats_without_new_secret(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _reset()
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://test") as browser,
            httpx.AsyncClient(transport=transport, base_url="http://test") as client,
        ):
            csrf = await _bootstrap_browser(browser)
            started = await client.post(
                "/api/v1/integration-authorizations",
                json={"name": "Approval client", "scopes": ["catalogue:read"]},
            )
            assert started.status_code == 201, started.text
            raw = started.json()["device_code"]
            code = started.json()["user_code"]
            assert raw not in started.json()["verification_uri_complete"]
            pending = await client.post(
                "/api/v1/integration-authorizations/poll", json={"device_code": raw}
            )
            assert pending.json() == {"status": "pending", "credential": None}
            fast_poll = await client.post(
                "/api/v1/integration-authorizations/poll", json={"device_code": raw}
            )
            assert fast_poll.status_code == 429
            assert fast_poll.headers["retry-after"] == "3"
            without_csrf = await browser.post(
                f"/api/v1/integration-authorizations/{code}/decide",
                json={"approve": True},
            )
            assert without_csrf.status_code == 403
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as sibling:
                sibling.cookies.update(browser.cookies)
                approved, again = await asyncio.gather(
                    browser.post(
                        f"/api/v1/integration-authorizations/{code}/decide",
                        headers={"X-CSRF-Token": csrf},
                        json={"approve": True},
                    ),
                    sibling.post(
                        f"/api/v1/integration-authorizations/{code}/decide",
                        headers={"X-CSRF-Token": csrf},
                        json={"approve": True},
                    ),
                )
            assert approved.status_code == again.status_code == 200
            credential_id = approved.json()["credential"]["id"]
            assert again.json()["credential"]["id"] == credential_id
            await _create_member(browser, csrf)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as stranger:
                stranger_csrf = await _login_member(stranger)
                stranger_decision = await stranger.post(
                    f"/api/v1/integration-authorizations/{code}/decide",
                    headers={"X-CSRF-Token": stranger_csrf},
                    json={"approve": True},
                )
                assert stranger_decision.status_code in {404, 409}
            polled = await client.post(
                "/api/v1/integration-authorizations/poll", json={"device_code": raw}
            )
            assert polled.status_code == 200
            assert polled.json()["credential"]["id"] == credential_id
            assert raw not in polled.text
            assert (
                await client.get(
                    "/api/v1/integrations/current", headers={"Authorization": f"Bearer {raw}"}
                )
            ).status_code == 200
            engine = create_async_engine(DATABASE_URL)
            try:
                factory = async_sessionmaker(engine, expire_on_commit=False)
                async with factory() as session:
                    rows = list(await session.scalars(select(IntegrationAuthorization)))
                    assert len(rows) == 1
                    assert rows[0].approved_session_id is not None
                    assert raw.encode() not in rows[0].candidate_token_hash
                    tokens = list(await session.scalars(select(IntegrationToken)))
                    assert len(tokens) == 1
                    assert str(tokens[0].id) == credential_id
                    assert (
                        await session.scalar(
                            select(func.count(AuthSession.id)).where(
                                AuthSession.client_kind == "integration"
                            )
                        )
                    ) == 1
                    linked_session = await session.get(AuthSession, rows[0].approved_session_id)
                    assert linked_session is not None
                    assert linked_session.client_kind == "integration"
            finally:
                await engine.dispose()
            revoked = await browser.post(
                f"/api/v1/integrations/{credential_id}/revoke",
                headers={"X-CSRF-Token": csrf},
            )
            assert revoked.status_code == 204
            repeat_after_revoke = await browser.post(
                f"/api/v1/integration-authorizations/{code}/decide",
                headers={"X-CSRF-Token": csrf},
                json={"approve": True},
            )
            assert repeat_after_revoke.status_code == 409


@pytest.mark.asyncio
@pytest.mark.parametrize("transition", ["logout", "reset"])
async def test_loaded_authorization_cannot_activate_after_issuer_transition(
    tmp_path: Path,
    transition: str,
) -> None:
    assert DATABASE_URL is not None
    await _reset()
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://test") as owner,
            httpx.AsyncClient(transport=transport, base_url="http://test") as stale_browser,
            httpx.AsyncClient(transport=transport, base_url="http://test") as client,
        ):
            csrf = await _bootstrap_browser(owner)
            started = await client.post(
                "/api/v1/integration-authorizations",
                json={"name": "Pre-transition", "scopes": ["catalogue:read"]},
            )
            assert started.status_code == 201, started.text
            code = started.json()["user_code"]
            candidate = started.json()["device_code"]
            loaded = await owner.get(f"/api/v1/integration-authorizations/{code}")
            assert loaded.status_code == 200
            assert loaded.json()["status"] == "pending"
            stale_browser.cookies.update(owner.cookies)
            owner_account_id = uuid.UUID((await owner.get("/api/v1/auth/me")).json()["account_id"])
            if transition == "logout":
                ended = await owner.post("/api/v1/auth/logout", headers={"X-CSRF-Token": csrf})
                assert ended.status_code == 204
            else:
                engine = create_async_engine(DATABASE_URL)
                factory = async_sessionmaker(engine, expire_on_commit=False)
                try:
                    async with factory() as session:
                        result = await reset_operator_password(
                            session,
                            account_id=owner_account_id,
                            temporary_password="owner reset password",
                            must_change_password=True,
                            authority=LocalOperator(),
                        )
                        assert result.counts.sessions >= 1
                        await session.commit()
                finally:
                    await engine.dispose()
            late = await stale_browser.post(
                f"/api/v1/integration-authorizations/{code}/decide",
                headers={"X-CSRF-Token": csrf},
                json={"approve": True},
            )
            assert late.status_code == 401
            assert (
                await client.get(
                    "/api/v1/auth/me", headers={"Authorization": f"Bearer {candidate}"}
                )
            ).status_code == 401
            pending = await client.post(
                "/api/v1/integration-authorizations/poll", json={"device_code": candidate}
            )
            assert pending.json() == {"status": "pending", "credential": None}


def _revision_before_credentials_tables(migrations: ScriptDirectory) -> str:
    """The revision the round trip downgrades to: just before integration tables.

    Found from the migration graph (the revision whose module creates
    ``integration_tokens``) rather than from the current head, so later migrations
    cannot silently make this assertion meaningless again.
    """

    pattern = re.compile(r'create_table\(\s*"integration_tokens"')
    for revision in migrations.walk_revisions():
        module = revision.module
        assert module is not None
        if pattern.search(inspect.getsource(module)) is None:
            continue
        previous = revision.down_revision
        assert isinstance(previous, str)
        return previous
    raise AssertionError("No migration creates integration_tokens")


@pytest.mark.asyncio
async def test_populated_migration_round_trip_preserves_ordinary_sessions(
    tmp_path: Path,
) -> None:
    # Alembic reads PANDARY_DATABASE_URL, while API tests use the test URL.
    # Require an explicit disposable witness before this test mutates schema.
    if os.environ.get("PANDARY_DISPOSABLE_DATABASE") != "yes":
        pytest.fail("Disposable database flag is required for migration round trip")
    if DATABASE_URL is None or os.environ.get("PANDARY_DATABASE_URL") != DATABASE_URL:
        pytest.fail("API and Alembic disposable database URLs must match")
    await _reset()
    settings = _settings(tmp_path)
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with (
            httpx.AsyncClient(transport=transport, base_url="http://test") as browser,
            httpx.AsyncClient(transport=transport, base_url="http://test") as mobile,
        ):
            csrf = await _bootstrap_browser(browser)
            browser_me = await browser.get("/api/v1/auth/me")
            assert browser_me.status_code == 200
            browser_session_id = uuid.UUID(browser_me.json()["session_id"])
            browser_token = browser.cookies.get(settings.session_cookie_name)
            assert browser_token is not None
            issued = await _issue(browser, csrf, name="Migration witness")
            integration_token = str(issued["access_token"])
            mobile_login = await mobile.post(
                "/api/v1/auth/login",
                json={
                    "email": "integration-owner@example.test",
                    "password": "integration owner password",
                    "workspace_slug": "home",
                    "client_kind": "mobile",
                    "device": {
                        "id": str(uuid.uuid7()),
                        "display_name": "Migration phone",
                        "platform": "android",
                    },
                },
            )
            assert mobile_login.status_code == 200
            mobile_token = mobile_login.json()["access_token"]
            mobile_refresh = mobile_login.json()["refresh_token"]
            assert isinstance(mobile_token, str)
            assert isinstance(mobile_refresh, str) and len(mobile_refresh) > 0
            mobile_me = await mobile.get(
                "/api/v1/auth/me", headers={"Authorization": f"Bearer {mobile_token}"}
            )
            assert mobile_me.status_code == 200
            mobile_session_id = uuid.UUID(mobile_me.json()["session_id"])

    repo_root = await asyncio.to_thread(lambda: Path(__file__).resolve().parents[4])
    config_path = repo_root / "services/api/alembic.ini"
    migrations = ScriptDirectory.from_config(Config(str(config_path)))
    assert migrations.get_current_head() == EXPECTED_DATABASE_REVISION
    old_head = _revision_before_credentials_tables(migrations)

    async def run_alembic(action: str, target: str) -> None:
        import re
        from urllib.parse import unquote, urlsplit

        process = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "alembic",
            "-c",
            "services/api/alembic.ini",
            action,
            target,
            cwd=repo_root,
            env=os.environ.copy(),
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        stdout, stderr = await process.communicate()
        if process.returncode != 0:
            diagnostics = (stdout + b"\n" + stderr).decode("utf-8", errors="replace")
            known_urls = {DATABASE_URL, os.environ.get("PANDARY_DATABASE_URL")}
            sensitive: set[str] = set()
            for known_url in known_urls:
                if known_url is None:
                    continue
                sensitive.add(known_url)
                password = urlsplit(known_url).password
                if password:
                    sensitive.update((password, unquote(password)))
            for value in sorted(sensitive, key=len, reverse=True):
                diagnostics = diagnostics.replace(value, "[REDACTED]")
            diagnostics = re.sub(
                r"(?i)\b(?:postgres(?:ql)?(?:\+[a-z0-9_.-]+)?)://\S+",
                "[REDACTED DATABASE URL]",
                diagnostics,
            )
            diagnostics = re.sub(
                r"(?i)\bpassword\s*=\s*(?:'[^']*'|\"[^\"]*\"|\S+)",
                "password=[REDACTED]",
                diagnostics,
            )
            pytest.fail(
                f"Alembic {action} exited {process.returncode}; "
                f"captured {len(stdout)} stdout and {len(stderr)} stderr bytes\n"
                f"{diagnostics[-6000:]}"
            )

    try:
        await run_alembic("downgrade", old_head)
        engine = create_async_engine(DATABASE_URL)
        try:
            async with engine.connect() as connection:
                old_revision = await connection.scalar(
                    text("SELECT version_num FROM alembic_version")
                )
                assert old_revision == old_head
                rows = (
                    await connection.execute(text("SELECT id, client_kind FROM auth_sessions"))
                ).all()
                assert {(row.id, row.client_kind) for row in rows} == {
                    (browser_session_id, "web"),
                    (mobile_session_id, "mobile"),
                }
                assert (
                    await connection.scalar(text("SELECT to_regclass('integration_tokens')"))
                    is None
                )
                assert (
                    await connection.scalar(
                        text("SELECT to_regclass('integration_authorizations')")
                    )
                    is None
                )
        finally:
            await engine.dispose()
    finally:
        # Even a failed assertion must restore the disposable schema for later tests.
        await run_alembic("upgrade", EXPECTED_DATABASE_REVISION)

    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version"))
                == EXPECTED_DATABASE_REVISION
            )
            for model in (IntegrationToken, IntegrationAuthorization):
                columns = await connection.execute(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = current_schema() AND table_name = :table_name"
                    ),
                    {"table_name": model.__tablename__},
                )
                assert set(columns.scalars()) == set(
                    Base.metadata.tables[model.__tablename__].columns.keys()
                )
    finally:
        await engine.dispose()

    restored_app = create_app(settings)
    restored_transport = httpx.ASGITransport(app=restored_app)
    async with restored_app.router.lifespan_context(restored_app):  # noqa: SIM117
        async with httpx.AsyncClient(
            transport=restored_transport, base_url="http://test"
        ) as client:
            client.cookies.set(settings.session_cookie_name, browser_token)
            browser_after = await client.get("/api/v1/auth/me")
            assert browser_after.status_code == 200
            assert browser_after.json()["session_id"] == str(browser_session_id)
            mobile_after = await client.get(
                "/api/v1/auth/me", headers={"Authorization": f"Bearer {mobile_token}"}
            )
            assert mobile_after.status_code == 200
            assert mobile_after.json()["session_id"] == str(mobile_session_id)
            integration_after = await client.get(
                "/api/v1/auth/me", headers={"Authorization": f"Bearer {integration_token}"}
            )
            assert integration_after.status_code == 401
