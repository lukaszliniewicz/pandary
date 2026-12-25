"""The default printer profile cannot be retired out from under label printing."""

import os
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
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
async def test_retiring_the_default_printer_profile_is_refused(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("profile-retirement-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as web:
                bootstrap = await web.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "printer-retire@example.test",
                        "password": "a long printer retirement password",
                        "workspace_name": "Home",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}

                profile = await web.post(
                    "/api/v1/printer-profiles",
                    headers=headers,
                    json={
                        "display_name": "Garage NIIMBOT B1",
                        "catalog_model_key": "niimbot_b1",
                        "catalog_media_key": "niimbot_pre_cut_niimbot_b1_b21_50x30mm",
                    },
                )
                assert profile.status_code == 201, profile.text
                profile_id = profile.json()["id"]

                policy = await web.get("/api/v1/printing-policy")
                assert policy.status_code == 200, policy.text
                policy_data = policy.json()
                updated_policy = await web.put(
                    "/api/v1/printing-policy",
                    headers=headers,
                    json={
                        "expected_version": policy_data["version"],
                        "default_profile_id": profile_id,
                        "default_template_key": "standard",
                        "default_template_revision": 1,
                        "on_label_create": "queue",
                        "default_copies": 1,
                    },
                )
                assert updated_policy.status_code == 200, updated_policy.text

                refused = await web.post(
                    f"/api/v1/printer-profiles/{profile_id}/retire",
                    headers=headers,
                )
                assert refused.status_code == 409, refused.text
                detail = refused.json()["detail"]
                assert detail["code"] == "default_profile_in_use"
                assert "Choose another default printer first" in detail["message"]

                profiles = await web.get("/api/v1/printer-profiles")
                assert profiles.status_code == 200, profiles.text
                retained = next(value for value in profiles.json() if value["id"] == profile_id)
                assert retained["lifecycle_state"] == "active"
                assert retained["version"] == 1

                policy = await web.get("/api/v1/printing-policy")
                assert policy.status_code == 200, policy.text
                cleared = await web.put(
                    "/api/v1/printing-policy",
                    headers=headers,
                    json={
                        "expected_version": policy.json()["version"],
                        "default_profile_id": None,
                        "default_template_key": "standard",
                        "default_template_revision": 1,
                        "on_label_create": "queue",
                        "default_copies": 1,
                    },
                )
                assert cleared.status_code == 200, cleared.text

                retired = await web.post(
                    f"/api/v1/printer-profiles/{profile_id}/retire",
                    headers=headers,
                )
                assert retired.status_code == 200, retired.text
                assert retired.json()["lifecycle_state"] == "retired"
                assert retired.json()["version"] == 2
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_restoring_a_profile_needs_live_stock_and_keeps_the_default(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("profile-restore-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as web:
                bootstrap = await web.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "printer-restore@example.test",
                        "password": "a long printer restore password",
                        "workspace_name": "Home",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}

                media = await web.post(
                    "/api/v1/printer-media",
                    headers=headers,
                    json={
                        "stable_key": "restore-stock",
                        "display_name": "Restore stock",
                        "media_type": "continuous",
                        "width_mm": 40,
                        "gap_mm": 3,
                    },
                )
                assert media.status_code == 201, media.text
                media_id = media.json()["id"]

                stock_profile = await web.post(
                    "/api/v1/printer-profiles",
                    headers=headers,
                    json={
                        "display_name": "Stock printer",
                        "catalog_model_key": "niimbot_b1",
                        "media_profile_id": media_id,
                    },
                )
                assert stock_profile.status_code == 201, stock_profile.text
                stock_profile_id = stock_profile.json()["id"]

                default_profile = await web.post(
                    "/api/v1/printer-profiles",
                    headers=headers,
                    json={
                        "display_name": "Default printer",
                        "catalog_model_key": "niimbot_b1",
                        "catalog_media_key": "niimbot_pre_cut_niimbot_b1_b21_50x30mm",
                    },
                )
                assert default_profile.status_code == 201, default_profile.text
                default_profile_id = default_profile.json()["id"]

                policy = await web.get("/api/v1/printing-policy")
                assert policy.status_code == 200, policy.text
                updated_policy = await web.put(
                    "/api/v1/printing-policy",
                    headers=headers,
                    json={
                        "expected_version": policy.json()["version"],
                        "default_profile_id": default_profile_id,
                        "default_template_key": "standard",
                        "default_template_revision": 1,
                        "on_label_create": "ask",
                        "default_copies": 1,
                    },
                )
                assert updated_policy.status_code == 200, updated_policy.text

                retired = await web.post(
                    f"/api/v1/printer-profiles/{stock_profile_id}/retire",
                    headers=headers,
                )
                assert retired.status_code == 200, retired.text

                archived = await web.post(
                    f"/api/v1/printer-media/{media_id}/archive",
                    headers=headers,
                )
                assert archived.status_code == 200, archived.text

                refused = await web.post(
                    f"/api/v1/printer-profiles/{stock_profile_id}/restore",
                    headers=headers,
                )
                assert refused.status_code == 409, refused.text
                assert refused.json()["detail"]["code"] == "media_archived"
                assert "Restore the label stock first" in refused.json()["detail"]["message"]

                restored_media = await web.post(
                    f"/api/v1/printer-media/{media_id}/restore",
                    headers=headers,
                )
                assert restored_media.status_code == 200, restored_media.text

                restored = await web.post(
                    f"/api/v1/printer-profiles/{stock_profile_id}/restore",
                    headers=headers,
                )
                assert restored.status_code == 200, restored.text
                assert restored.json()["lifecycle_state"] == "active"
                assert restored.json()["version"] == 3

                policy = await web.get("/api/v1/printing-policy")
                assert policy.json()["default_profile_id"] == default_profile_id

                template = await web.post(
                    "/api/v1/label-templates",
                    headers=headers,
                    json={
                        "stable_key": "restore-template",
                        "display_name": "Restore template",
                        "specification": {},
                    },
                )
                assert template.status_code == 201, template.text
                template_profile = await web.post(
                    "/api/v1/printer-profiles",
                    headers=headers,
                    json={
                        "display_name": "Template printer",
                        "catalog_model_key": "niimbot_b1",
                        "catalog_media_key": "niimbot_pre_cut_niimbot_b1_b21_50x30mm",
                        "default_template_key": "restore-template",
                        "default_template_revision": 1,
                    },
                )
                assert template_profile.status_code == 201, template_profile.text
                template_profile_id = template_profile.json()["id"]
                retired_template_profile = await web.post(
                    f"/api/v1/printer-profiles/{template_profile_id}/retire",
                    headers=headers,
                )
                assert retired_template_profile.status_code == 200, retired_template_profile.text
                retired_template = await web.post(
                    "/api/v1/label-templates/restore-template/retire",
                    headers=headers,
                )
                assert retired_template.status_code == 200, retired_template.text

                template_refused = await web.post(
                    f"/api/v1/printer-profiles/{template_profile_id}/restore",
                    headers=headers,
                )
                assert template_refused.status_code == 409, template_refused.text
                assert template_refused.json()["detail"]["code"] == "template_retired"

                restored_template = await web.post(
                    "/api/v1/label-templates/restore-template/restore",
                    headers=headers,
                )
                assert restored_template.status_code == 200, restored_template.text
                restored_template_profile = await web.post(
                    f"/api/v1/printer-profiles/{template_profile_id}/restore",
                    headers=headers,
                )
                assert restored_template_profile.status_code == 200, restored_template_profile.text

                pinned_template_key = "pinned-template"
                pinned_first = await web.post(
                    "/api/v1/label-templates",
                    headers=headers,
                    json={
                        "stable_key": pinned_template_key,
                        "display_name": "Pinned template r1",
                        "specification": {},
                    },
                )
                assert pinned_first.status_code == 201, pinned_first.text
                pinned_second = await web.post(
                    "/api/v1/label-templates",
                    headers=headers,
                    json={
                        "stable_key": pinned_template_key,
                        "display_name": "Pinned template r2",
                        "specification": {},
                    },
                )
                assert pinned_second.status_code == 201, pinned_second.text
                assert pinned_second.json()["revision"] == 2
                pinned_profile = await web.post(
                    "/api/v1/printer-profiles",
                    headers=headers,
                    json={
                        "display_name": "Pinned printer",
                        "catalog_model_key": "niimbot_b1",
                        "catalog_media_key": "niimbot_pre_cut_niimbot_b1_b21_50x30mm",
                        "default_template_key": pinned_template_key,
                        "default_template_revision": 1,
                    },
                )
                assert pinned_profile.status_code == 201, pinned_profile.text
                pinned_profile_id = pinned_profile.json()["id"]
                retired_pinned_profile = await web.post(
                    f"/api/v1/printer-profiles/{pinned_profile_id}/retire",
                    headers=headers,
                )
                assert retired_pinned_profile.status_code == 200, retired_pinned_profile.text
                retired_pinned_template = await web.post(
                    f"/api/v1/label-templates/{pinned_template_key}/retire",
                    headers=headers,
                )
                assert retired_pinned_template.status_code == 200, retired_pinned_template.text

                restored_pinned_template = await web.post(
                    f"/api/v1/label-templates/{pinned_template_key}/restore",
                    headers=headers,
                )
                assert restored_pinned_template.status_code == 200, restored_pinned_template.text
                pinned_by_revision = {
                    value["revision"]: value for value in restored_pinned_template.json()
                }
                assert pinned_by_revision[1]["lifecycle_state"] == "active"
                assert pinned_by_revision[2]["lifecycle_state"] == "active"
                restored_pinned_profile = await web.post(
                    f"/api/v1/printer-profiles/{pinned_profile_id}/restore",
                    headers=headers,
                )
                assert restored_pinned_profile.status_code == 200, restored_pinned_profile.text

                unavailable_template_key = "unavailable-template"
                unavailable_first = await web.post(
                    "/api/v1/label-templates",
                    headers=headers,
                    json={
                        "stable_key": unavailable_template_key,
                        "display_name": "Unavailable template r1",
                        "specification": {},
                    },
                )
                assert unavailable_first.status_code == 201, unavailable_first.text
                unavailable_profile = await web.post(
                    "/api/v1/printer-profiles",
                    headers=headers,
                    json={
                        "display_name": "Unavailable printer",
                        "catalog_model_key": "niimbot_b1",
                        "catalog_media_key": "niimbot_pre_cut_niimbot_b1_b21_50x30mm",
                        "default_template_key": unavailable_template_key,
                        "default_template_revision": 1,
                    },
                )
                assert unavailable_profile.status_code == 201, unavailable_profile.text
                unavailable_profile_id = unavailable_profile.json()["id"]
                retired_unavailable_profile = await web.post(
                    f"/api/v1/printer-profiles/{unavailable_profile_id}/retire",
                    headers=headers,
                )
                assert retired_unavailable_profile.status_code == 200, (
                    retired_unavailable_profile.text
                )
                retired_unavailable_template = await web.post(
                    f"/api/v1/label-templates/{unavailable_template_key}/retire",
                    headers=headers,
                )
                assert retired_unavailable_template.status_code == 200, (
                    retired_unavailable_template.text
                )
                unavailable_second = await web.post(
                    "/api/v1/label-templates",
                    headers=headers,
                    json={
                        "stable_key": unavailable_template_key,
                        "display_name": "Unavailable template r2",
                        "specification": {},
                    },
                )
                assert unavailable_second.status_code == 201, unavailable_second.text

                unavailable_refused = await web.post(
                    f"/api/v1/printer-profiles/{unavailable_profile_id}/restore",
                    headers=headers,
                )
                assert unavailable_refused.status_code == 409, unavailable_refused.text
                unavailable_detail = unavailable_refused.json()["detail"]
                assert unavailable_detail["code"] == "template_revision_unavailable"
                assert "revision is no longer available" in unavailable_detail["message"]
                assert "new printer" in unavailable_detail["message"]
                assert "Restore the label template" not in unavailable_detail["message"]

                member = await web.post(
                    "/api/v1/identity/members",
                    headers=headers,
                    json={
                        "email": "restore-member@example.test",
                        "temporary_password": "a long restore member password",
                        "role": "member",
                        "must_change_password": False,
                    },
                )
                assert member.status_code == 201, member.text
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as member_client:
                    login = await member_client.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "restore-member@example.test",
                            "password": "a long restore member password",
                            "client_kind": "web",
                        },
                    )
                    assert login.status_code == 200, login.text
                    forbidden = await member_client.post(
                        f"/api/v1/printer-profiles/{stock_profile_id}/restore",
                        headers={"X-CSRF-Token": login.json()["csrf_token"]},
                    )
                    assert forbidden.status_code == 403
    finally:
        await _truncate()
