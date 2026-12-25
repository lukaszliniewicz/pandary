"""Label templates retire and restore as a whole stable key."""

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
async def test_label_template_lifecycle_guards_and_listing(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("label-template-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as web:
                bootstrap = await web.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "label-template@example.test",
                        "password": "a long label template password",
                        "workspace_name": "Home",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}

                member = await web.post(
                    "/api/v1/identity/members",
                    headers=headers,
                    json={
                        "email": "template-member@example.test",
                        "temporary_password": "a long template member password",
                        "role": "member",
                        "must_change_password": False,
                    },
                )
                assert member.status_code == 201, member.text

                first = await web.post(
                    "/api/v1/label-templates",
                    headers=headers,
                    json={
                        "stable_key": "workshop-template",
                        "display_name": "Workshop template",
                        "specification": {"layout": "compact"},
                    },
                )
                assert first.status_code == 201, first.text
                second = await web.post(
                    "/api/v1/label-templates",
                    headers=headers,
                    json={
                        "stable_key": "workshop-template",
                        "display_name": "Workshop template v2",
                        "specification": {"layout": "standard"},
                    },
                )
                assert second.status_code == 201, second.text
                assert second.json()["revision"] == 2

                listed = await web.get("/api/v1/label-templates")
                assert listed.status_code == 200, listed.text
                assert {
                    value["revision"]
                    for value in listed.json()
                    if value["stable_key"] == "workshop-template"
                } == {1, 2}

                retired = await web.post(
                    "/api/v1/label-templates/workshop-template/retire",
                    headers=headers,
                )
                assert retired.status_code == 200, retired.text
                assert {value["lifecycle_state"] for value in retired.json()} == {"retired"}

                hidden = await web.get("/api/v1/label-templates")
                assert hidden.status_code == 200, hidden.text
                assert not any(
                    value["stable_key"] == "workshop-template" for value in hidden.json()
                )
                history = await web.get(
                    "/api/v1/label-templates",
                    params={"include_retired": True},
                )
                assert history.status_code == 200, history.text
                assert {
                    value["revision"]
                    for value in history.json()
                    if value["stable_key"] == "workshop-template"
                } == {1, 2}

                retired_again = await web.post(
                    "/api/v1/label-templates/workshop-template/retire",
                    headers=headers,
                )
                assert retired_again.status_code == 409, retired_again.text
                assert retired_again.json()["detail"]["code"] == "template_not_active"

                restored = await web.post(
                    "/api/v1/label-templates/workshop-template/restore",
                    headers=headers,
                )
                assert restored.status_code == 200, restored.text
                by_revision = {value["revision"]: value for value in restored.json()}
                assert by_revision[2]["lifecycle_state"] == "active"
                assert by_revision[1]["lifecycle_state"] == "active"

                restored_again = await web.post(
                    "/api/v1/label-templates/workshop-template/restore",
                    headers=headers,
                )
                assert restored_again.status_code == 409, restored_again.text
                assert restored_again.json()["detail"]["code"] == "template_not_retired"

                unknown = await web.post(
                    "/api/v1/label-templates/missing-template/retire",
                    headers=headers,
                )
                assert unknown.status_code == 404

                profile = await web.post(
                    "/api/v1/printer-profiles",
                    headers=headers,
                    json={
                        "display_name": "Template printer",
                        "catalog_model_key": "niimbot_b1",
                        "catalog_media_key": "niimbot_pre_cut_niimbot_b1_b21_50x30mm",
                        "default_template_key": "workshop-template",
                        "default_template_revision": 2,
                    },
                )
                assert profile.status_code == 201, profile.text
                profile_id = profile.json()["id"]

                in_use = await web.post(
                    "/api/v1/label-templates/workshop-template/retire",
                    headers=headers,
                )
                assert in_use.status_code == 409, in_use.text
                assert in_use.json()["detail"]["code"] == "template_in_use"
                assert "Template printer" in in_use.json()["detail"]["message"]

                retired_profile = await web.post(
                    f"/api/v1/printer-profiles/{profile_id}/retire",
                    headers=headers,
                )
                assert retired_profile.status_code == 200, retired_profile.text

                policy = await web.get("/api/v1/printing-policy")
                assert policy.status_code == 200, policy.text
                policy_data = policy.json()
                updated_policy = await web.put(
                    "/api/v1/printing-policy",
                    headers=headers,
                    json={
                        "expected_version": policy_data["version"],
                        "default_profile_id": None,
                        "default_template_key": "workshop-template",
                        "default_template_revision": 2,
                        "on_label_create": "ask",
                        "default_copies": 1,
                    },
                )
                assert updated_policy.status_code == 200, updated_policy.text

                default_in_use = await web.post(
                    "/api/v1/label-templates/workshop-template/retire",
                    headers=headers,
                )
                assert default_in_use.status_code == 409, default_in_use.text
                assert default_in_use.json()["detail"]["code"] == "default_template_in_use"

                retired_standard = await web.post(
                    "/api/v1/label-templates/standard/retire",
                    headers=headers,
                )
                assert retired_standard.status_code == 200, retired_standard.text

                last_active = await web.post(
                    "/api/v1/label-templates/workshop-template/retire",
                    headers=headers,
                )
                assert last_active.status_code == 409, last_active.text
                assert last_active.json()["detail"]["code"] == "last_active_template"

                restored_standard = await web.post(
                    "/api/v1/label-templates/standard/restore",
                    headers=headers,
                )
                assert restored_standard.status_code == 200, restored_standard.text
                assert restored_standard.json()[0]["lifecycle_state"] == "active"

                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as member_client:
                    login = await member_client.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "template-member@example.test",
                            "password": "a long template member password",
                            "client_kind": "web",
                        },
                    )
                    assert login.status_code == 200, login.text
                    member_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
                    forbidden = [
                        await member_client.post(
                            "/api/v1/label-templates/workshop-template/retire",
                            headers=member_headers,
                        ),
                        await member_client.post(
                            "/api/v1/label-templates/workshop-template/restore",
                            headers=member_headers,
                        ),
                    ]
                    assert [response.status_code for response in forbidden] == [403, 403]
    finally:
        await _truncate()
