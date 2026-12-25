import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    Account,
    AuthSession,
    ChangeEvent,
    RetiredRefreshToken,
    Workspace,
    WorkspaceMember,
)
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


async def _truncate_test_data() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("TRUNCATE TABLE authentication_throttles, accounts CASCADE")
            )
    finally:
        await engine.dispose()


async def _add_second_workspace(owner_id: uuid.UUID) -> uuid.UUID:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            workspace = Workspace(
                id=uuid.uuid7(),
                owner_account_id=owner_id,
                name="Second home",
                slug="second-home",
            )
            session.add(workspace)
            await session.flush()
            session.add(
                WorkspaceMember(
                    id=uuid.uuid7(),
                    workspace_id=workspace.id,
                    account_id=owner_id,
                    role="owner",
                )
            )
            await session.commit()
            return workspace.id
    finally:
        await engine.dispose()


async def _add_interleaved_changes(
    first_workspace_id: uuid.UUID,
    second_workspace_id: uuid.UUID,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    event_ids = (uuid.uuid7(), uuid.uuid7(), uuid.uuid7())
    try:
        async with factory() as session:
            for event_id, workspace_id in zip(
                event_ids,
                (first_workspace_id, second_workspace_id, first_workspace_id),
                strict=True,
            ):
                session.add(
                    ChangeEvent(
                        id=event_id,
                        workspace_id=workspace_id,
                        entity_type="identity_test",
                        entity_id=uuid.uuid7(),
                        operation="updated",
                        changed_fields={"test": True},
                    )
                )
                await session.flush()
            await session.commit()
            return event_ids
    finally:
        await engine.dispose()


def _device(device_id: uuid.UUID, name: str, platform: str = "web") -> dict[str, str]:
    return {
        "id": str(device_id),
        "display_name": name,
        "platform": platform,
        "app_version": "identity-integration",
        "api_version": "v1",
    }


@pytest.mark.asyncio
async def test_multi_user_devices_roles_and_rotating_mobile_sessions(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate_test_data()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("identity-integration-secret"),
        mobile_access_lifetime_minutes=5,
        mobile_refresh_lifetime_days=7,
        authentication_touch_interval_seconds=30,
        auth_login_attempt_limit=3,
        auth_login_window_seconds=60,
        auth_login_lockout_seconds=60,
    )
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    owner_device, admin_device = uuid.uuid7(), uuid.uuid7()
    member_browser_one, member_browser_two = uuid.uuid7(), uuid.uuid7()
    member_phone = uuid.uuid7()

    try:
        async with app.router.lifespan_context(app):  # noqa: SIM117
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
                owner_csrf = owner_auth["csrf_token"]
                owner_id = uuid.UUID(owner_auth["account"]["id"])
                home_workspace_id = uuid.UUID(owner_auth["workspace"]["id"])
                assert owner_auth["role"] == "owner"
                assert owner_auth["access_token"] is None
                assert owner_auth["refresh_token"] is None

                for _ in range(3):
                    invalid_login = await owner.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "rate-limit@example.test",
                            "password": "incorrect password",
                            "client_kind": "web",
                            "device": _device(uuid.uuid7(), "Rate-limit browser"),
                        },
                    )
                    assert invalid_login.status_code == 401
                limited_login = await owner.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "rate-limit@example.test",
                        "password": "incorrect password",
                        "client_kind": "web",
                        "device": _device(uuid.uuid7(), "Rate-limit browser"),
                    },
                )
                assert limited_login.status_code == 429
                assert int(limited_login.headers["Retry-After"]) > 0

                me = await owner.get("/api/v1/auth/me")
                assert me.status_code == 200
                assert me.json()["device_id"] == str(owner_device)
                assert me.json()["role"] == "owner"

                admin_created = await owner.post(
                    "/api/v1/identity/members",
                    headers={"X-CSRF-Token": owner_csrf},
                    json={
                        "email": "admin@example.test",
                        "temporary_password": "admin integration password",
                        "display_name": "Admin",
                        "role": "admin",
                        "must_change_password": False,
                    },
                )
                assert admin_created.status_code == 201, admin_created.text
                assert admin_created.json()["role"] == "admin"

                async with httpx.AsyncClient(
                    transport=transport,
                    base_url="http://test",
                ) as admin:
                    admin_login = await admin.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "admin@example.test",
                            "password": "admin integration password",
                            "workspace_slug": "home",
                            "client_kind": "web",
                            "device": _device(admin_device, "Admin browser"),
                        },
                    )
                    assert admin_login.status_code == 200, admin_login.text
                    admin_csrf = admin_login.json()["csrf_token"]
                    assert admin_login.json()["role"] == "admin"

                    forbidden_admin = await admin.post(
                        "/api/v1/identity/members",
                        headers={"X-CSRF-Token": admin_csrf},
                        json={
                            "email": "other-admin@example.test",
                            "temporary_password": "other admin password",
                            "role": "admin",
                        },
                    )
                    assert forbidden_admin.status_code == 403

                    member_created = await admin.post(
                        "/api/v1/identity/members",
                        headers={"X-CSRF-Token": admin_csrf},
                        json={
                            "email": "member@example.test",
                            "temporary_password": "member temporary password",
                            "display_name": "Member",
                            "role": "member",
                        },
                    )
                    assert member_created.status_code == 201, member_created.text
                    member = member_created.json()
                    member_id = member["account_id"]
                    membership_id = member["id"]
                    member_version = member["version"]
                    assert member["must_change_password"] is True

                    members = await admin.get("/api/v1/identity/members")
                    assert members.status_code == 200
                    assert {entry["role"] for entry in members.json()} == {
                        "owner",
                        "admin",
                        "member",
                    }
                    assert (await admin.get("/api/v1/providers")).status_code == 200

                promoted = await owner.patch(
                    f"/api/v1/identity/members/{membership_id}",
                    headers={"X-CSRF-Token": owner_csrf},
                    json={"expected_version": member_version, "role": "admin"},
                )
                assert promoted.status_code == 200, promoted.text
                assert promoted.json()["role"] == "admin"
                assert promoted.json()["version"] == member_version + 1
                stale_member_update = await owner.patch(
                    f"/api/v1/identity/members/{membership_id}",
                    headers={"X-CSRF-Token": owner_csrf},
                    json={"expected_version": member_version, "active": False},
                )
                assert stale_member_update.status_code == 409
                assert stale_member_update.json()["detail"]["code"] == "version_conflict"
                demoted = await owner.patch(
                    f"/api/v1/identity/members/{membership_id}",
                    headers={"X-CSRF-Token": owner_csrf},
                    json={
                        "expected_version": promoted.json()["version"],
                        "role": "member",
                    },
                )
                assert demoted.status_code == 200, demoted.text
                member_version = demoted.json()["version"]

                async with httpx.AsyncClient(
                    transport=transport,
                    base_url="http://test",
                ) as member_browser:
                    member_login = await member_browser.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "member@example.test",
                            "password": "member temporary password",
                            "workspace_slug": "home",
                            "client_kind": "web",
                            "device": _device(member_browser_one, "Member browser one"),
                        },
                    )
                    assert member_login.status_code == 200, member_login.text
                    assert member_login.json()["account"]["must_change_password"] is True
                    blocked_catalogue = await member_browser.get("/api/v1/catalogue")
                    assert blocked_catalogue.status_code == 403
                    assert blocked_catalogue.json()["detail"] == "Password change required"
                    assert (await member_browser.get("/api/v1/auth/me")).status_code == 200
                    initial_password_change = await member_browser.post(
                        "/api/v1/auth/change-password",
                        headers={"X-CSRF-Token": member_login.json()["csrf_token"]},
                        json={
                            "current_password": "member temporary password",
                            "new_password": "member initial permanent password",
                        },
                    )
                    assert initial_password_change.status_code == 204
                    assert (await member_browser.get("/api/v1/identity/members")).status_code == 403
                    for admin_path in (
                        "/api/v1/providers",
                        "/api/v1/embedding-models",
                        "/api/v1/processing-profiles",
                        "/api/v1/tool-connections",
                    ):
                        assert (await member_browser.get(admin_path)).status_code == 403
                    assert (
                        await member_browser.get("/api/v1/printing-configuration")
                    ).status_code == 200

                async with httpx.AsyncClient(
                    transport=transport,
                    base_url="http://test",
                ) as mobile:
                    mobile_login = await mobile.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "member@example.test",
                            "password": "member initial permanent password",
                            "workspace_slug": "home",
                            "client_kind": "mobile",
                            "device": _device(member_phone, "Member phone", "android"),
                        },
                    )
                    assert mobile_login.status_code == 200, mobile_login.text
                    first_tokens = mobile_login.json()
                    first_access = first_tokens["access_token"]
                    first_refresh = first_tokens["refresh_token"]
                    assert first_access and first_refresh
                    access_expiry = datetime.fromisoformat(first_tokens["expires_at"])
                    first_refresh_expiry = datetime.fromisoformat(
                        first_tokens["refresh_expires_at"]
                    )
                    assert (
                        timedelta(minutes=4)
                        < access_expiry - datetime.now(UTC)
                        <= timedelta(minutes=5)
                    )
                    assert (
                        timedelta(days=6)
                        < first_refresh_expiry - datetime.now(UTC)
                        <= timedelta(days=7)
                    )

                    first_headers = {"Authorization": f"Bearer {first_access}"}
                    assert (
                        await mobile.get("/api/v1/auth/me", headers=first_headers)
                    ).status_code == 200
                    rotated = await mobile.post(
                        "/api/v1/auth/refresh",
                        json={"refresh_token": first_refresh},
                    )
                    assert rotated.status_code == 200, rotated.text
                    rotated_tokens = rotated.json()
                    assert rotated_tokens["access_token"] != first_access
                    assert rotated_tokens["refresh_token"] != first_refresh
                    rotated_refresh_expiry = datetime.fromisoformat(
                        rotated_tokens["refresh_expires_at"],
                    )
                    assert rotated_refresh_expiry > first_refresh_expiry
                    assert (
                        timedelta(days=6)
                        < rotated_refresh_expiry - datetime.now(UTC)
                        <= timedelta(days=7)
                    )
                    engine = create_async_engine(DATABASE_URL)
                    try:
                        factory = async_sessionmaker(engine, expire_on_commit=False)
                        async with factory() as database_session:
                            auth_session = await database_session.scalar(
                                select(AuthSession).where(AuthSession.device_id == member_phone),
                            )
                            assert auth_session is not None
                            retired = await database_session.scalar(
                                select(RetiredRefreshToken).where(
                                    RetiredRefreshToken.session_id == auth_session.id,
                                ),
                            )
                            assert retired is not None
                            assert auth_session.refresh_expires_at == rotated_refresh_expiry
                            assert retired.expires_at == first_refresh_expiry
                    finally:
                        await engine.dispose()
                    rotated_headers = {"Authorization": f"Bearer {rotated_tokens['access_token']}"}
                    assert (
                        await mobile.get("/api/v1/auth/me", headers=first_headers)
                    ).status_code == 401
                    assert (
                        await mobile.get("/api/v1/auth/me", headers=rotated_headers)
                    ).status_code == 200

                    replay = await mobile.post(
                        "/api/v1/auth/refresh",
                        json={"refresh_token": first_refresh},
                    )
                    assert replay.status_code == 401
                    assert (
                        await mobile.get("/api/v1/auth/me", headers=rotated_headers)
                    ).status_code == 401

                    replacement_login = await mobile.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "member@example.test",
                            "password": "member initial permanent password",
                            "workspace_slug": "home",
                            "client_kind": "mobile",
                            "device": _device(member_phone, "Member phone", "android"),
                        },
                    )
                    assert replacement_login.status_code == 200
                    replacement_headers = {
                        "Authorization": f"Bearer {replacement_login.json()['access_token']}"
                    }

                    devices = await owner.get(
                        "/api/v1/identity/devices",
                        params={"all_accounts": True},
                    )
                    assert devices.status_code == 200
                    assert str(member_phone) in {item["id"] for item in devices.json()["items"]}
                    revoked_device = await owner.post(
                        f"/api/v1/identity/devices/{member_phone}/revoke",
                        headers={"X-CSRF-Token": owner_csrf},
                    )
                    assert revoked_device.status_code == 204
                    assert (
                        await mobile.get("/api/v1/auth/me", headers=replacement_headers)
                    ).status_code == 401

                second_workspace_id = await _add_second_workspace(owner_id)
                (
                    first_home_change,
                    second_workspace_change,
                    final_home_change,
                ) = await _add_interleaved_changes(home_workspace_id, second_workspace_id)
                async with httpx.AsyncClient(
                    transport=transport,
                    base_url="http://test",
                ) as second_workspace_owner:
                    second_login = await second_workspace_owner.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "owner@example.test",
                            "password": "owner integration password",
                            "workspace_slug": "second-home",
                            "client_kind": "web",
                            "device": _device(uuid.uuid7(), "Second workspace browser"),
                        },
                    )
                    assert second_login.status_code == 200
                    assert second_login.json()["workspace"]["id"] == str(second_workspace_id)
                    second_feed = await second_workspace_owner.get("/api/v1/sync/changes")
                    assert second_feed.status_code == 200
                    assert [change["id"] for change in second_feed.json()["changes"]] == [
                        str(second_workspace_change)
                    ]
                    cross_workspace_update = await second_workspace_owner.patch(
                        f"/api/v1/identity/members/{membership_id}",
                        headers={"X-CSRF-Token": second_login.json()["csrf_token"]},
                        json={"expected_version": member_version, "active": False},
                    )
                    assert cross_workspace_update.status_code == 404

                home_feed = await owner.get("/api/v1/sync/changes")
                assert home_feed.status_code == 200
                assert [change["id"] for change in home_feed.json()["changes"]] == [
                    str(first_home_change),
                    str(final_home_change),
                ]
                cross_workspace_cursor = await owner.get(
                    "/api/v1/sync/changes",
                    # A real cursor issued to the other workspace.
                    params={"after_cursor": second_feed.json()["next_cursor"]},
                )
                assert cross_workspace_cursor.status_code == 400
                assert cross_workspace_cursor.json()["detail"]["code"] == "invalid_sync_cursor"

                reset = await owner.post(
                    f"/api/v1/identity/members/{membership_id}/reset-password",
                    headers={"X-CSRF-Token": owner_csrf},
                    json={"temporary_password": "replacement temporary password"},
                )
                assert reset.status_code == 204

                async with httpx.AsyncClient(
                    transport=transport,
                    base_url="http://test",
                ) as password_client:
                    first_password_login = await password_client.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "member@example.test",
                            "password": "replacement temporary password",
                            "workspace_slug": "home",
                            "client_kind": "web",
                            "device": _device(member_browser_two, "Member browser two"),
                        },
                    )
                    assert first_password_login.status_code == 200
                    assert first_password_login.json()["account"]["must_change_password"] is True
                    password_csrf = first_password_login.json()["csrf_token"]
                    changed = await password_client.post(
                        "/api/v1/auth/change-password",
                        headers={"X-CSRF-Token": password_csrf},
                        json={
                            "current_password": "replacement temporary password",
                            "new_password": "member permanent integration password",
                        },
                    )
                    assert changed.status_code == 204
                    assert (await password_client.get("/api/v1/auth/me")).json()["account"][
                        "must_change_password"
                    ] is False

                audit = await owner.get("/api/v1/identity/audit")
                assert audit.status_code == 200
                actions = {event["action"] for event in audit.json()}
                assert {
                    "identity.member_created",
                    "identity.login",
                    "identity.refresh_rotated",
                    "identity.refresh_reuse_detected",
                    "identity.device_revoked",
                    "identity.password_reset",
                    "identity.password_changed",
                } <= actions

        engine = create_async_engine(DATABASE_URL)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as session:
                account = await session.get(Account, uuid.UUID(member_id))
                assert account is not None
                assert account.must_change_password is False
        finally:
            await engine.dispose()
    finally:
        await _truncate_test_data()


@pytest.mark.asyncio
async def test_login_selects_an_active_membership_when_the_oldest_is_revoked(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate_test_data()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("revoked-membership-login-secret"),
        )
    )
    transport = httpx.ASGITransport(app=app)
    email = "revoked-oldest@example.test"
    password = "revoked oldest workspace password"
    try:
        async with app.router.lifespan_context(app):  # noqa: SIM117
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": email,
                        "password": password,
                        "workspace_name": "Oldest",
                        "client_kind": "web",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                account_id = uuid.UUID(bootstrap.json()["account"]["id"])
                oldest_workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
                created = await client.post(
                    "/api/v1/identity/workspaces",
                    headers={"X-CSRF-Token": bootstrap.json()["csrf_token"]},
                    json={"name": "Newer", "slug": "newer"},
                )
                assert created.status_code == 201, created.text
                newer_workspace_id = uuid.UUID(created.json()["id"])

                async def set_revoked(workspace_id: uuid.UUID, revoked: bool) -> None:
                    engine = create_async_engine(DATABASE_URL)
                    try:
                        async with engine.begin() as connection:
                            await connection.execute(
                                update(WorkspaceMember)
                                .where(
                                    WorkspaceMember.account_id == account_id,
                                    WorkspaceMember.workspace_id == workspace_id,
                                )
                                .values(revoked_at=datetime.now(UTC) if revoked else None)
                            )
                    finally:
                        await engine.dispose()

                await set_revoked(oldest_workspace_id, True)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as login:
                    selected = await login.post(
                        "/api/v1/auth/login",
                        json={
                            "email": email,
                            "password": password,
                            "client_kind": "web",
                            "device": _device(uuid.uuid7(), "Active membership browser"),
                        },
                    )
                    assert selected.status_code == 200, selected.text
                    assert selected.json()["workspace"]["id"] == str(newer_workspace_id)
                    assert selected.json()["role"] == "owner"

                await set_revoked(newer_workspace_id, True)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as login:
                    unavailable = await login.post(
                        "/api/v1/auth/login",
                        json={
                            "email": email,
                            "password": password,
                            "client_kind": "web",
                            "device": _device(uuid.uuid7(), "No membership browser"),
                        },
                    )
                    assert unavailable.status_code == 403
                    assert unavailable.json()["detail"] == "Workspace unavailable"
    finally:
        await _truncate_test_data()
