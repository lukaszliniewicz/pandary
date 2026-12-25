import os
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pandary.config import Settings
from pandary.db.models import AuthSession
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


def _device(device_id: uuid.UUID, name: str, platform: str = "web") -> dict[str, str]:
    return {
        "id": str(device_id),
        "display_name": name,
        "platform": platform,
        "app_version": "workspace-integration",
        "api_version": "v1",
    }


@pytest.mark.asyncio
async def test_workspace_creation_attachment_and_session_rotation(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE TABLE authentication_throttles, accounts CASCADE"))
    await engine.dispose()

    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("workspace-integration-secret"),
        mobile_access_lifetime_minutes=5,
        mobile_refresh_lifetime_days=90,
    )
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    owner_device = uuid.uuid7()

    async with app.router.lifespan_context(app):
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
            bootstrap = await owner.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "owner@example.test",
                    "password": "owner integration password",
                    "display_name": "Owner",
                    "workspace_name": "Home",
                    "client_kind": "web",
                    "device": _device(owner_device, "Owner browser"),
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            owner_auth = bootstrap.json()
            home_id = owner_auth["workspace"]["id"]
            home_session = (await owner.get("/api/v1/auth/me")).json()["session_id"]
            csrf = owner_auth["csrf_token"]

            create_helper = await owner.post(
                "/api/v1/identity/members",
                headers={"X-CSRF-Token": csrf},
                json={
                    "email": "helper@example.test",
                    "temporary_password": "helper integration password",
                    "display_name": "Helper",
                    "role": "member",
                    "must_change_password": False,
                },
            )
            assert create_helper.status_code == 201, create_helper.text

            listed = await owner.get("/api/v1/identity/workspaces")
            assert listed.status_code == 200
            assert [(row["slug"], row["current"]) for row in listed.json()] == [("home", True)]

            missing_csrf = await owner.post(
                "/api/v1/identity/workspaces",
                json={"name": "Workshop", "slug": "workshop"},
            )
            assert missing_csrf.status_code == 403
            created = await owner.post(
                "/api/v1/identity/workspaces",
                headers={"X-CSRF-Token": csrf},
                json={"name": "Workshop", "slug": "workshop"},
            )
            assert created.status_code == 201, created.text
            workshop_id = created.json()["id"]
            assert created.json()["role"] == "owner"
            assert created.json()["current"] is False

            duplicate = await owner.post(
                "/api/v1/identity/workspaces",
                headers={"X-CSRF-Token": csrf},
                json={"name": "Other workshop", "slug": "workshop"},
            )
            assert duplicate.status_code == 409

            switched = await owner.post(
                "/api/v1/auth/switch-workspace",
                headers={"X-CSRF-Token": csrf},
                json={"workspace_id": workshop_id},
            )
            assert switched.status_code == 200, switched.text
            switched_auth = switched.json()
            assert switched_auth["workspace"]["id"] == workshop_id
            assert switched_auth["role"] == "owner"
            assert switched_auth["device_id"] != str(owner_device)
            csrf = switched_auth["csrf_token"]
            switched_me = await owner.get("/api/v1/auth/me")
            assert switched_me.status_code == 200
            assert switched_me.json()["workspace_id"] == workshop_id
            workshop_session = switched_me.json()["session_id"]
            assert workshop_session != home_session

            same_workspace = await owner.post(
                "/api/v1/auth/switch-workspace",
                headers={"X-CSRF-Token": csrf},
                json={"workspace_id": workshop_id},
            )
            assert same_workspace.status_code == 409
            unavailable = await owner.post(
                "/api/v1/auth/switch-workspace",
                headers={"X-CSRF-Token": csrf},
                json={"workspace_id": str(uuid.uuid7())},
            )
            assert unavailable.status_code == 404

            definitions = await owner.get("/api/v1/metadata/attribute-definitions")
            kinds = await owner.get("/api/v1/nodes/kinds")
            assert definitions.status_code == 200
            assert kinds.status_code == 200
            assert {row["key"] for row in definitions.json()} >= {"quantity", "material"}
            assert {row["key"] for row in kinds.json()} >= {"item", "room", "box"}

            attached = await owner.post(
                "/api/v1/identity/members/attach",
                headers={"X-CSRF-Token": csrf},
                json={"email": "helper@example.test", "role": "member"},
            )
            assert attached.status_code == 201, attached.text
            assert attached.json()["email"] == "helper@example.test"
            already_attached = await owner.post(
                "/api/v1/identity/members/attach",
                headers={"X-CSRF-Token": csrf},
                json={"email": "helper@example.test", "role": "member"},
            )
            assert already_attached.status_code == 409

        async with httpx.AsyncClient(transport=transport, base_url="http://test") as helper:
            helper_login = await helper.post(
                "/api/v1/auth/login",
                json={
                    "email": "helper@example.test",
                    "password": "helper integration password",
                    "workspace_slug": "workshop",
                    "client_kind": "web",
                    "device": _device(uuid.uuid7(), "Helper browser"),
                },
            )
            assert helper_login.status_code == 200, helper_login.text
            helper_auth = helper_login.json()
            helper_workspaces = await helper.get("/api/v1/identity/workspaces")
            assert helper_workspaces.status_code == 200
            assert {row["id"] for row in helper_workspaces.json()} == {home_id, workshop_id}
            member_create = await helper.post(
                "/api/v1/identity/workspaces",
                headers={"X-CSRF-Token": helper_auth["csrf_token"]},
                json={"name": "Forbidden", "slug": "forbidden"},
            )
            assert member_create.status_code == 403

        async with httpx.AsyncClient(transport=transport, base_url="http://test") as phone:
            phone_id = uuid.uuid7()
            mobile_login = await phone.post(
                "/api/v1/auth/login",
                json={
                    "email": "owner@example.test",
                    "password": "owner integration password",
                    "workspace_slug": "home",
                    "client_kind": "mobile",
                    "device": _device(phone_id, "Owner phone", "android"),
                },
            )
            assert mobile_login.status_code == 200, mobile_login.text
            mobile_auth = mobile_login.json()
            old_mobile_me = await phone.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {mobile_auth['access_token']}"},
            )
            old_mobile_session = old_mobile_me.json()["session_id"]
            mobile_switch = await phone.post(
                "/api/v1/auth/switch-workspace",
                headers={"Authorization": f"Bearer {mobile_auth['access_token']}"},
                json={"workspace_id": workshop_id},
            )
            assert mobile_switch.status_code == 200, mobile_switch.text
            next_mobile = mobile_switch.json()
            assert next_mobile["workspace"]["id"] == workshop_id
            assert next_mobile["access_token"] != mobile_auth["access_token"]
            assert next_mobile["refresh_token"] != mobile_auth["refresh_token"]
            assert next_mobile["device_id"] != str(phone_id)
            old_mobile_rejected = await phone.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {mobile_auth['access_token']}"},
            )
            assert old_mobile_rejected.status_code == 401
            next_mobile_me = await phone.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {next_mobile['access_token']}"},
            )
            assert next_mobile_me.status_code == 200
            assert next_mobile_me.json()["workspace_id"] == workshop_id

    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as session:
        sessions = {
            str(row.id): row
            for row in (
                await session.scalars(
                    select(AuthSession).where(
                        AuthSession.id.in_(
                            [
                                uuid.UUID(home_session),
                                uuid.UUID(workshop_session),
                                uuid.UUID(old_mobile_session),
                            ]
                        )
                    )
                )
            )
        }
    await engine.dispose()
    assert sessions[home_session].revoked_at is not None
    assert sessions[workshop_session].revoked_at is None
    assert sessions[old_mobile_session].revoked_at is not None
