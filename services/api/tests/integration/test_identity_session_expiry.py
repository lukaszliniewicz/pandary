from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import AuthSession
from pandary.main import create_app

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
            await connection.execute(
                text("TRUNCATE TABLE authentication_throttles, accounts CASCADE")
            )
    finally:
        await engine.dispose()


def _device(device_id: uuid.UUID, name: str, platform: str) -> dict[str, str]:
    return {
        "id": str(device_id),
        "display_name": name,
        "platform": platform,
        "app_version": "test",
        "api_version": "v1",
    }


@pytest.mark.asyncio
async def test_sessions_register_marks_expired_sessions_inactive_and_filters_them(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("identity-session-expiry-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
                owner_device = uuid.uuid7()
                bootstrap = await owner.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "session-expiry@example.test",
                        "password": "a long session expiry password",
                        "workspace_name": "Session expiry",
                        "device": _device(owner_device, "Owner browser", "web"),
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                body = bootstrap.json()
                workspace_slug = body["workspace"]["slug"]

                expired_web_device = uuid.uuid7()
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as web:
                    login = await web.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "session-expiry@example.test",
                            "password": "a long session expiry password",
                            "workspace_slug": workspace_slug,
                            "client_kind": "web",
                            "device": _device(expired_web_device, "Old browser", "web"),
                        },
                    )
                    assert login.status_code == 200, login.text

                expired_mobile_device = uuid.uuid7()
                refreshed_only_device = uuid.uuid7()
                for device_id, name in (
                    (expired_mobile_device, "Old phone"),
                    (refreshed_only_device, "Refreshable phone"),
                ):
                    async with httpx.AsyncClient(
                        transport=transport, base_url="http://test"
                    ) as mobile:
                        login = await mobile.post(
                            "/api/v1/auth/login",
                            json={
                                "email": "session-expiry@example.test",
                                "password": "a long session expiry password",
                                "workspace_slug": workspace_slug,
                                "client_kind": "mobile",
                                "device": _device(device_id, name, "android"),
                            },
                        )
                        assert login.status_code == 200, login.text

                now = datetime.now(UTC)
                past = now - timedelta(hours=1)
                future = now + timedelta(days=1)
                async with app.state.session_factory() as session:
                    await session.execute(
                        update(AuthSession)
                        .where(AuthSession.device_id == expired_web_device)
                        .values(expires_at=past)
                    )
                    await session.execute(
                        update(AuthSession)
                        .where(AuthSession.device_id == expired_mobile_device)
                        .values(expires_at=past, refresh_expires_at=past)
                    )
                    await session.execute(
                        update(AuthSession)
                        .where(AuthSession.device_id == refreshed_only_device)
                        .values(expires_at=past, refresh_expires_at=future)
                    )
                    await session.commit()

                listed = await owner.get("/api/v1/identity/sessions", params={"limit": 50})
                assert listed.status_code == 200, listed.text
                items = {item["device_id"]: item for item in listed.json()["items"]}
                assert items[str(owner_device)]["active"] is True
                assert items[str(expired_web_device)]["active"] is False
                assert items[str(expired_mobile_device)]["active"] is False
                assert items[str(refreshed_only_device)]["active"] is True
                assert listed.json()["total"] == 4

                active = await owner.get(
                    "/api/v1/identity/sessions",
                    params={"active_only": "true", "limit": 50},
                )
                assert active.status_code == 200, active.text
                active_items = {item["device_id"] for item in active.json()["items"]}
                assert active_items == {str(owner_device), str(refreshed_only_device)}
                assert active.json()["total"] == 2
                assert all(item["active"] for item in active.json()["items"])

                # The register is already paged (M2b); an administrator count with
                # limit=1 still reports the filtered total.
                count = await owner.get(
                    "/api/v1/identity/sessions",
                    params={"active_only": "true", "limit": 1},
                )
                assert count.status_code == 200, count.text
                assert count.json()["total"] == 2
                assert count.json()["has_more"] is True
                assert count.json()["next_cursor"] is not None
    finally:
        await _truncate()
