"""Disposable PostgreSQL acceptance for the notification-channel routes."""

from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import AuditEvent
from pandary.main import create_app
from pandary.net.guarded import BlockedOutgoingAddress

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


def _app(tmp_path: Path, *, outgoing_private_hosts: str = "") -> Any:
    assert DATABASE_URL is not None
    return create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("notification-routes-secret"),
            outgoing_private_hosts=outgoing_private_hosts,
        )
    )


async def _loopback_server() -> tuple[asyncio.Server, int]:
    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            await reader.readuntil(b"\r\n\r\n")
            writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
            await writer.drain()
        finally:
            writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    sockets = server.sockets or []
    return server, sockets[0].getsockname()[1]


async def _bootstrap(client: httpx.AsyncClient) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "channels@example.test",
            "password": "a long notification channels password",
            "workspace_name": "Channels home",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


def _create_body(**overrides: object) -> dict[str, object]:
    body: dict[str, object] = {
        "format": "json",
        "display_name": "Workshop hook",
        "endpoint": "https://hooks.example.test/pandary",
        "token": "channel-token",
        "events": ["due", "review"],
        "send_hour": 7,
        "time_zone": "Europe/Warsaw",
    }
    body.update(overrides)
    return body


@pytest.mark.asyncio
async def test_channel_lifecycle_validation_and_audit(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await _bootstrap(client)
                headers = {"X-CSRF-Token": bootstrap["csrf_token"]}

                rejected = [
                    await client.post(
                        "/api/v1/notification-channels",
                        headers=headers,
                        json=_create_body(endpoint="http://example.test/hook"),
                    ),
                    await client.post(
                        "/api/v1/notification-channels",
                        headers=headers,
                        json=_create_body(time_zone="Mars/Olympus"),
                    ),
                    await client.post(
                        "/api/v1/notification-channels",
                        headers=headers,
                        json=_create_body(events=["nonsense"]),
                    ),
                    await client.post(
                        "/api/v1/notification-channels",
                        headers=headers,
                        json=_create_body(format="gotify", token=None),
                    ),
                    await client.post(
                        "/api/v1/notification-channels",
                        headers=headers,
                        json=_create_body(format="ntfy", endpoint="https://ntfy.example.test"),
                    ),
                ]
                assert [response.status_code for response in rejected] == [422, 422, 422, 422, 422]

                created = await client.post(
                    "/api/v1/notification-channels", headers=headers, json=_create_body()
                )
                assert created.status_code == 201, created.text
                body = created.json()
                channel_id = body["id"]
                assert body["credential_present"] is True
                assert body["version"] == 1
                assert body["events"] == ["due", "review"]
                assert "channel-token" not in created.text
                assert "token" not in body

                listed = await client.get("/api/v1/notification-channels")
                assert listed.status_code == 200
                assert [item["id"] for item in listed.json()] == [channel_id]

                renamed = await client.patch(
                    f"/api/v1/notification-channels/{channel_id}",
                    headers=headers,
                    json={"expected_version": 1, "display_name": "Renamed hook"},
                )
                assert renamed.status_code == 200, renamed.text
                assert renamed.json()["version"] == 2

                stale = await client.patch(
                    f"/api/v1/notification-channels/{channel_id}",
                    headers=headers,
                    json={"expected_version": 1, "display_name": "Stale"},
                )
                assert stale.status_code == 409

                needs_token = await client.patch(
                    f"/api/v1/notification-channels/{channel_id}",
                    headers=headers,
                    json={
                        "expected_version": 2,
                        "endpoint": "https://hooks.example.test/other",
                    },
                )
                assert needs_token.status_code == 422
                assert needs_token.json()["detail"]["code"] == "credentials_required"

                moved = await client.patch(
                    f"/api/v1/notification-channels/{channel_id}",
                    headers=headers,
                    json={
                        "expected_version": 2,
                        "endpoint": "https://hooks.example.test/other",
                        "token": "replacement-token",
                    },
                )
                assert moved.status_code == 200, moved.text
                assert moved.json()["version"] == 3
                assert "replacement-token" not in moved.text

                async def accept(request: httpx.Request) -> httpx.Response:
                    return httpx.Response(200, json={"ok": True})

                mock = httpx.AsyncClient(transport=httpx.MockTransport(accept))
                original = app.state.notification_http
                app.state.notification_http = mock
                try:
                    tested = await client.post(
                        f"/api/v1/notification-channels/{channel_id}/test", headers=headers
                    )
                    assert tested.status_code == 200, tested.text
                    assert tested.json()["success"] is True
                    again = await client.post(
                        f"/api/v1/notification-channels/{channel_id}/test", headers=headers
                    )
                    assert again.status_code == 429
                finally:
                    app.state.notification_http = original
                    await mock.aclose()

                deleted = await client.delete(
                    f"/api/v1/notification-channels/{channel_id}", headers=headers
                )
                assert deleted.status_code == 204
                assert (await client.get("/api/v1/notification-channels")).json() == []

                for _ in range(5):
                    allowed = await client.post(
                        "/api/v1/notification-channels",
                        headers=headers,
                        json=_create_body(display_name=f"Hook {uuid.uuid7()}"),
                    )
                    assert allowed.status_code == 201, allowed.text
                over_limit = await client.post(
                    "/api/v1/notification-channels",
                    headers=headers,
                    json=_create_body(display_name="One too many"),
                )
                assert over_limit.status_code == 409
                assert over_limit.json()["detail"]["code"] == "notification_channel_limit"

            async with app.state.session_factory() as session:
                events = list(
                    await session.scalars(
                        select(AuditEvent).where(AuditEvent.subject_type == "notification_channel")
                    )
                )
                actions = {event.action for event in events}
                assert {
                    "notification_channel.created",
                    "notification_channel.updated",
                    "notification_channel.tested",
                    "notification_channel.deleted",
                } <= actions
                for event in events:
                    assert "channel-token" not in str(event.detail)
                    assert "replacement-token" not in str(event.detail)
                    assert "hooks.example.test" not in str(event.detail)
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_channels_are_private_to_their_owner_and_workspace(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
                bootstrap = await _bootstrap(owner)
                headers = {"X-CSRF-Token": bootstrap["csrf_token"]}
                workspace_slug = bootstrap["workspace"]["slug"]
                created = await owner.post(
                    "/api/v1/notification-channels", headers=headers, json=_create_body()
                )
                assert created.status_code == 201, created.text
                channel_id = created.json()["id"]
                member = await owner.post(
                    "/api/v1/identity/members",
                    headers=headers,
                    json={
                        "email": "member@example.test",
                        "temporary_password": "a long member password",
                        "must_change_password": False,
                    },
                )
                assert member.status_code == 201, member.text

            async with httpx.AsyncClient(transport=transport, base_url="http://test") as member:
                login = await member.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "member@example.test",
                        "password": "a long member password",
                        "workspace_slug": workspace_slug,
                        "client_kind": "web",
                    },
                )
                assert login.status_code == 200, login.text
                member_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
                assert (await member.get("/api/v1/notification-channels")).json() == []
                own = await member.post(
                    "/api/v1/notification-channels",
                    headers=member_headers,
                    json=_create_body(display_name="Member hook"),
                )
                assert own.status_code == 201, own.text
                assert own.json()["id"] != channel_id
                for response in (
                    await member.patch(
                        f"/api/v1/notification-channels/{channel_id}",
                        headers=member_headers,
                        json={"expected_version": 1, "display_name": "Forbidden"},
                    ),
                    await member.delete(
                        f"/api/v1/notification-channels/{channel_id}", headers=member_headers
                    ),
                    await member.post(
                        f"/api/v1/notification-channels/{channel_id}/test",
                        headers=member_headers,
                    ),
                ):
                    assert response.status_code == 404

            async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
                login = await owner.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "channels@example.test",
                        "password": "a long notification channels password",
                        "workspace_slug": workspace_slug,
                        "client_kind": "web",
                    },
                )
                assert login.status_code == 200, login.text
                owner_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
                second = await owner.post(
                    "/api/v1/identity/workspaces",
                    headers=owner_headers,
                    json={"name": "Second home", "slug": "second-home"},
                )
                assert second.status_code == 201, second.text
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as elsewhere:
                login = await elsewhere.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "channels@example.test",
                        "password": "a long notification channels password",
                        "workspace_slug": "second-home",
                        "client_kind": "web",
                    },
                )
                assert login.status_code == 200, login.text
                assert (await elsewhere.get("/api/v1/notification-channels")).json() == []
                foreign = await elsewhere.patch(
                    f"/api/v1/notification-channels/{channel_id}",
                    headers={"X-CSRF-Token": login.json()["csrf_token"]},
                    json={"expected_version": 1, "display_name": "Forbidden"},
                )
                assert foreign.status_code == 404
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_shared_api_client_refuses_a_private_host_but_the_notification_client_reaches_it(
    tmp_path: Path,
) -> None:
    await _truncate()
    app = _app(tmp_path, outgoing_private_hosts="127.0.0.0/8")
    server, port = await _loopback_server()
    try:
        async with app.router.lifespan_context(app):
            with pytest.raises(BlockedOutgoingAddress):
                await app.state.external_http.get(f"http://127.0.0.1:{port}/")
            response = await app.state.notification_http.get(f"http://127.0.0.1:{port}/")
            assert response.status_code == 200
    finally:
        server.close()
        await server.wait_closed()
        await _truncate()


@pytest.mark.asyncio
async def test_explicit_null_removes_a_token_and_allows_an_address_change(
    tmp_path: Path,
) -> None:
    await _truncate()
    app = _app(tmp_path)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await _bootstrap(client)
                headers = {"X-CSRF-Token": bootstrap["csrf_token"]}
                created = await client.post(
                    "/api/v1/notification-channels",
                    headers=headers,
                    json=_create_body(),
                )
                assert created.status_code == 201, created.text
                assert created.json()["credential_present"] is True
                channel_id = created.json()["id"]

                moved = await client.patch(
                    f"/api/v1/notification-channels/{channel_id}",
                    headers=headers,
                    json={
                        "expected_version": 1,
                        "endpoint": "https://hooks.example.test/moved",
                        "token": None,
                    },
                )
                assert moved.status_code == 200, moved.text
                assert moved.json()["credential_present"] is False
                assert moved.json()["version"] == 2
                assert "channel-token" not in moved.text

                gotify = await client.post(
                    "/api/v1/notification-channels",
                    headers=headers,
                    json=_create_body(
                        format="gotify",
                        endpoint="https://gotify.example.test",
                        display_name="Gotify hook",
                    ),
                )
                assert gotify.status_code == 201, gotify.text
                gotify_id = gotify.json()["id"]
                refused = await client.patch(
                    f"/api/v1/notification-channels/{gotify_id}",
                    headers=headers,
                    json={"expected_version": 1, "token": None},
                )
                assert refused.status_code == 422
                kept = await client.patch(
                    f"/api/v1/notification-channels/{gotify_id}",
                    headers=headers,
                    json={"expected_version": 1, "display_name": "Still keyed"},
                )
                assert kept.status_code == 200, kept.text
                assert kept.json()["credential_present"] is True
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_format_change_needs_the_token_again_or_its_removal(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await _bootstrap(client)
                headers = {"X-CSRF-Token": bootstrap["csrf_token"]}
                created = await client.post(
                    "/api/v1/notification-channels",
                    headers=headers,
                    json=_create_body(),
                )
                assert created.status_code == 201, created.text
                channel_id = created.json()["id"]

                refused = await client.patch(
                    f"/api/v1/notification-channels/{channel_id}",
                    headers=headers,
                    json={"expected_version": 1, "format": "ntfy"},
                )
                assert refused.status_code == 422
                assert refused.json()["detail"]["code"] == "credentials_required"

                given = await client.patch(
                    f"/api/v1/notification-channels/{channel_id}",
                    headers=headers,
                    json={"expected_version": 1, "format": "ntfy", "token": "new-token"},
                )
                assert given.status_code == 200, given.text
                assert given.json()["credential_present"] is True
                assert given.json()["version"] == 2

                removed = await client.patch(
                    f"/api/v1/notification-channels/{channel_id}",
                    headers=headers,
                    json={"expected_version": 2, "format": "json", "token": None},
                )
                assert removed.status_code == 200, removed.text
                assert removed.json()["credential_present"] is False
                assert removed.json()["version"] == 3
    finally:
        await _truncate()
