"""Label stock can be renamed, archived and restored, and keeps printing its size."""

import os
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import PrinterProfile
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_label_stock_lifecycle_and_archived_snapshot(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("printer-media-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as web:
                bootstrap = await web.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "printer-media@example.test",
                        "password": "a long printer media password",
                        "workspace_name": "Home",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}

                member = await web.post(
                    "/api/v1/identity/members",
                    headers=headers,
                    json={
                        "email": "media-member@example.test",
                        "temporary_password": "a long media member password",
                        "role": "member",
                        "must_change_password": False,
                    },
                )
                assert member.status_code == 201, member.text

                created = await web.post(
                    "/api/v1/printer-media",
                    headers=headers,
                    json={
                        "stable_key": "workshop-stock",
                        "display_name": "Workshop stock",
                        "media_type": "die_cut",
                        "shape": "rectangle",
                        "width_mm": 50,
                        "height_mm": 30,
                        "gap_mm": 2,
                    },
                )
                assert created.status_code == 201, created.text
                media_id = created.json()["id"]

                patched = await web.patch(
                    f"/api/v1/printer-media/{media_id}",
                    headers=headers,
                    json={
                        "display_name": "Renamed stock",
                        "width_mm": 60,
                        "height_mm": None,
                        "gap_mm": 1.5,
                    },
                )
                assert patched.status_code == 200, patched.text
                assert patched.json()["display_name"] == "Renamed stock"
                assert patched.json()["width_mm"] == 60
                assert patched.json()["height_mm"] is None
                assert patched.json()["gap_mm"] == 1.5

                invalid = await web.patch(
                    f"/api/v1/printer-media/{media_id}",
                    headers=headers,
                    json={"width_mm": 0},
                )
                assert invalid.status_code == 422

                profile = await web.post(
                    "/api/v1/printer-profiles",
                    headers=headers,
                    json={
                        "display_name": "Workshop printer",
                        "catalog_model_key": "niimbot_b1",
                        "media_profile_id": media_id,
                    },
                )
                assert profile.status_code == 201, profile.text
                profile_id = profile.json()["id"]

                refused = await web.post(
                    f"/api/v1/printer-media/{media_id}/archive",
                    headers=headers,
                )
                assert refused.status_code == 409, refused.text
                assert refused.json()["detail"]["code"] == "media_in_use"
                assert "Workshop printer" in refused.json()["detail"]["message"]

                retired = await web.post(
                    f"/api/v1/printer-profiles/{profile_id}/retire",
                    headers=headers,
                )
                assert retired.status_code == 200, retired.text

                archived = await web.post(
                    f"/api/v1/printer-media/{media_id}/archive",
                    headers=headers,
                )
                assert archived.status_code == 200, archived.text
                assert archived.json()["archived_at"] is not None

                hidden = await web.get("/api/v1/printer-media")
                assert hidden.status_code == 200, hidden.text
                assert media_id not in {value["id"] for value in hidden.json()["custom"]}
                shown = await web.get(
                    "/api/v1/printer-media",
                    params={"include_archived": True},
                )
                assert shown.status_code == 200, shown.text
                archived_view = next(
                    value for value in shown.json()["custom"] if value["id"] == media_id
                )
                assert archived_view["archived_at"] is not None

                edit_archived = await web.patch(
                    f"/api/v1/printer-media/{media_id}",
                    headers=headers,
                    json={"display_name": "Too late"},
                )
                assert edit_archived.status_code == 409, edit_archived.text
                assert edit_archived.json()["detail"]["code"] == "media_archived"

                profile_refused = await web.post(
                    f"/api/v1/printer-profiles/{profile_id}/restore",
                    headers=headers,
                )
                assert profile_refused.status_code == 409, profile_refused.text
                assert profile_refused.json()["detail"]["code"] == "media_archived"
                assert (
                    "Restore the label stock first" in (profile_refused.json()["detail"]["message"])
                )

                async with app.state.session_factory() as session:
                    await session.execute(
                        update(PrinterProfile)
                        .where(PrinterProfile.id == uuid.UUID(profile_id))
                        .values(lifecycle_state="active")
                    )
                    await session.commit()

                label = await web.post(
                    "/api/v1/labels",
                    headers=headers,
                    json={"id": str(uuid.uuid7()), "token": str(uuid.uuid4())},
                )
                assert label.status_code == 201, label.text
                job = await web.post(
                    "/api/v1/print-jobs",
                    headers=headers,
                    json={
                        "client_operation_id": str(uuid.uuid7()),
                        "label_id": label.json()[0]["id"],
                        "printer_profile_id": profile_id,
                    },
                )
                assert job.status_code == 201, job.text
                assert job.json()["media_snapshot"]["source"] == "custom"
                assert job.json()["media_snapshot"]["width_mm"] == 60.0

                restored = await web.post(
                    f"/api/v1/printer-media/{media_id}/restore",
                    headers=headers,
                )
                assert restored.status_code == 200, restored.text
                assert restored.json()["archived_at"] is None
                visible = await web.get("/api/v1/printer-media")
                assert visible.status_code == 200, visible.text
                assert media_id in {value["id"] for value in visible.json()["custom"]}

                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as member_client:
                    login = await member_client.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "media-member@example.test",
                            "password": "a long media member password",
                            "client_kind": "web",
                        },
                    )
                    assert login.status_code == 200, login.text
                    member_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
                    forbidden = [
                        await member_client.patch(
                            f"/api/v1/printer-media/{media_id}",
                            headers=member_headers,
                            json={"display_name": "Member edit"},
                        ),
                        await member_client.post(
                            f"/api/v1/printer-media/{media_id}/archive",
                            headers=member_headers,
                        ),
                        await member_client.post(
                            f"/api/v1/printer-media/{media_id}/restore",
                            headers=member_headers,
                        ),
                    ]
                    assert [response.status_code for response in forbidden] == [403, 403, 403]
    finally:
        await _truncate()
