"""PostgreSQL acceptance for emptying a deleted account."""

from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI, HTTPException
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine
from starlette.requests import Request

from pandary.api.account_confirmation import confirm_current_credentials
from pandary.api.print_jobs import PrintAgentRegister, register_print_agent
from pandary.config import Settings
from pandary.db.models import (
    Account,
    AccountRecoveryCode,
    AccountSecondFactor,
    AuditEvent,
    AuthenticationThrottle,
    AuthSession,
    Device,
    IntegrationToken,
    Node,
    NodeKind,
    NotificationChannel,
    PairingGrant,
    PasswordResetToken,
    PrintAgent,
    PrintJob,
    ShareLink,
    WorkspaceMember,
)
from pandary.dependencies import Principal
from pandary.identity.deletion import DeletionAuthority, delete_account
from pandary.identity.sign_in_guard import lock_counter
from pandary.identity.totp import decode_secret, totp
from pandary.main import create_app
from pandary.security import token_digest

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
SECRET = "account-deletion-integration-secret"
OWNER_EMAIL = "owner@deletion.example.test"
OWNER_PASSWORD = "deletion owner integration password"
MEMBER_EMAIL = "member@deletion.example.test"
MEMBER_PASSWORD = "deletion member integration password"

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
            await connection.execute(
                text(
                    "TRUNCATE TABLE authentication_throttles, spent_verifications, accounts CASCADE"
                )
            )
    finally:
        await engine.dispose()


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    assert DATABASE_URL is not None
    values: dict[str, object] = {
        "environment": "test",
        "database_url": SecretStr(DATABASE_URL),
        "media_root": tmp_path,
        "secret_key": SecretStr(SECRET),
    }
    values.update(overrides)
    return Settings.model_validate(values)


def _device(platform: str = "web") -> dict[str, str]:
    return {
        "id": str(uuid.uuid7()),
        "display_name": "Deletion browser",
        "platform": platform,
        "app_version": "deletion-integration",
        "api_version": "v1",
    }


def _csrf(value: str) -> dict[str, str]:
    return {"X-CSRF-Token": value}


@asynccontextmanager
async def _running(settings: Settings) -> AsyncIterator[FastAPI]:
    await _truncate()
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        yield app


@asynccontextmanager
async def _client(
    app: FastAPI,
    address: str = "198.51.100.100",
) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, client=(address, 40_000))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def _bootstrap(client: httpx.AsyncClient) -> dict[str, object]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": OWNER_EMAIL,
            "password": OWNER_PASSWORD,
            "workspace_name": "Deletion home",
            "client_kind": "web",
            "device": _device(),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_member(
    owner: httpx.AsyncClient,
    owner_csrf: str,
    email: str,
    password: str,
    *,
    role: str = "member",
    must_change_password: bool = False,
) -> dict[str, object]:
    response = await owner.post(
        "/api/v1/identity/members",
        headers=_csrf(owner_csrf),
        json={
            "email": email,
            "temporary_password": password,
            "display_name": email.split("@", 1)[0],
            "role": role,
            "must_change_password": must_change_password,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _login(
    client: httpx.AsyncClient,
    email: str,
    password: str,
    *,
    client_kind: str = "web",
    workspace_slug: str | None = None,
) -> httpx.Response:
    body: dict[str, object] = {
        "email": email,
        "password": password,
        "client_kind": client_kind,
        "device": _device("android" if client_kind == "mobile" else "web"),
    }
    if workspace_slug is not None:
        body["workspace_slug"] = workspace_slug
    return await client.post("/api/v1/auth/login", json=body)


async def _enable_factor(
    client: httpx.AsyncClient,
    csrf: str,
    password: str,
) -> tuple[bytes, list[str]]:
    setup = await client.post(
        "/api/v1/auth/second-factor/setup",
        headers=_csrf(csrf),
        json={"current_password": password},
    )
    assert setup.status_code == 200, setup.text
    secret = decode_secret(setup.json()["secret"])
    confirm = await client.post(
        "/api/v1/auth/second-factor/confirm",
        headers=_csrf(csrf),
        json={"code": totp(secret, datetime.now(UTC))},
    )
    assert confirm.status_code == 200, confirm.text
    return secret, confirm.json()["recovery_codes"]


async def _delete(
    client: httpx.AsyncClient,
    csrf: str,
    *,
    password: str,
    confirm_email: str,
    code: str | None = None,
) -> httpx.Response:
    body: dict[str, object] = {
        "current_password": password,
        "confirm_email": confirm_email,
    }
    if code is not None:
        body["code"] = code
    return await client.post(
        "/api/v1/auth/delete-account",
        headers=_csrf(csrf),
        json=body,
    )


async def test_preview_reports_blockers_and_owner_cannot_delete(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as owner:
        bootstrap = await _bootstrap(owner)
        csrf = str(bootstrap["csrf_token"])
        preview = await owner.get("/api/v1/auth/delete-account")
        assert preview.status_code == 200
        assert preview.headers["Cache-Control"] == "no-store"
        body = preview.json()
        assert [workspace["name"] for workspace in body["owned_workspaces"]] == ["Deletion home"]
        assert body["workspaces"] == ["Deletion home"]
        assert body["app_passwords"] == 0
        assert body["devices"] == 1

        mismatch = await _delete(
            owner,
            csrf,
            password=OWNER_PASSWORD,
            confirm_email="someone@else.example.test",
        )
        assert mismatch.status_code == 422

        blocked = await _delete(
            owner,
            csrf,
            password=OWNER_PASSWORD,
            confirm_email=OWNER_EMAIL.upper(),
        )
        assert blocked.status_code == 409
        detail = blocked.json()["detail"]
        assert detail["code"] == "account_owns_workspace"
        assert detail["workspaces"] == ["Deletion home"]
        assert (await owner.get("/api/v1/auth/me")).status_code == 200


async def test_delete_account_empties_credentials_and_reuses_the_address(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with _client(app) as owner:
            bootstrap = await _bootstrap(owner)
            owner_csrf = str(bootstrap["csrf_token"])
            member = await _create_member(owner, owner_csrf, MEMBER_EMAIL, MEMBER_PASSWORD)
            member_id = uuid.UUID(str(member["account_id"]))
            second_workspace = await owner.post(
                "/api/v1/identity/workspaces",
                headers=_csrf(owner_csrf),
                json={"name": "Second home", "slug": "second-home"},
            )
            assert second_workspace.status_code == 201, second_workspace.text
            switched = await owner.post(
                "/api/v1/auth/switch-workspace",
                headers=_csrf(owner_csrf),
                json={"workspace_id": second_workspace.json()["id"]},
            )
            assert switched.status_code == 200, switched.text
            attached = await owner.post(
                "/api/v1/identity/members/attach",
                headers=_csrf(switched.json()["csrf_token"]),
                json={"email": MEMBER_EMAIL, "role": "member"},
            )
            assert attached.status_code == 201, attached.text

        async with _client(app, "198.51.100.101") as member_client:
            login = await _login(member_client, MEMBER_EMAIL, MEMBER_PASSWORD)
            assert login.status_code == 200, login.text
            member_csrf = str(login.json()["csrf_token"])
            mobile = await _login(
                member_client,
                MEMBER_EMAIL,
                MEMBER_PASSWORD,
                client_kind="mobile",
            )
            assert mobile.status_code == 200, mobile.text
            refresh_token = mobile.json()["refresh_token"]

            _, recovery_codes = await _enable_factor(member_client, member_csrf, MEMBER_PASSWORD)

            credential = await member_client.post(
                "/api/v1/integrations",
                headers=_csrf(member_csrf),
                json={"name": "Deletion app password", "scopes": ["catalogue:read"]},
            )
            assert credential.status_code == 201, credential.text
            app_password = credential.json()["access_token"]

            pairing = await member_client.post(
                "/api/v1/auth/pairing-grants",
                headers=_csrf(member_csrf),
            )
            assert pairing.status_code == 201, pairing.text

            channel = await member_client.post(
                "/api/v1/notification-channels",
                headers=_csrf(member_csrf),
                json={
                    "format": "ntfy",
                    "display_name": "My phone",
                    "endpoint": "https://93.184.216.34/topic",
                    "events": ["due"],
                    "send_hour": 8,
                    "time_zone": "Europe/Warsaw",
                },
            )
            assert channel.status_code == 201, channel.text

            async with app.state.session_factory() as session:
                session.add(
                    PasswordResetToken(
                        account_id=member_id,
                        digest=b"f" * 32,
                        created_at=datetime.now(UTC),
                        expires_at=datetime.now(UTC) + timedelta(minutes=30),
                    )
                )
                workspace_id = await session.scalar(
                    select(WorkspaceMember.workspace_id).where(
                        WorkspaceMember.account_id == member_id
                    )
                )
                kind_id = await session.scalar(
                    select(NodeKind.id).where(NodeKind.workspace_id == workspace_id).limit(1)
                )
                node_id = uuid.uuid7()
                session.add(
                    Node(
                        id=node_id,
                        workspace_id=workspace_id,
                        created_by_account_id=member_id,
                        kind_id=kind_id,
                    )
                )
                await session.flush()
                session.add(
                    ShareLink(
                        workspace_id=workspace_id,
                        node_id=node_id,
                        created_by_account_id=member_id,
                        token_hash=b"s" * 32,
                        include_description=False,
                        include_book=False,
                        expires_at=datetime.now(UTC) + timedelta(days=7),
                    )
                )
                await session.commit()

            async with _client(app, "198.51.100.102") as app_password_client:
                denied = await app_password_client.get(
                    "/api/v1/auth/delete-account",
                    headers={"Authorization": f"Bearer {app_password}"},
                )
                assert denied.status_code == 403
                denied_post = await app_password_client.post(
                    "/api/v1/auth/delete-account",
                    headers={"Authorization": f"Bearer {app_password}"},
                    json={
                        "current_password": MEMBER_PASSWORD,
                        "confirm_email": MEMBER_EMAIL,
                    },
                )
                assert denied_post.status_code == 403

            preview = await member_client.get("/api/v1/auth/delete-account")
            assert preview.status_code == 200
            assert preview.json()["owned_workspaces"] == []
            assert preview.json()["workspaces"] == ["Deletion home", "Second home"]
            assert preview.json()["app_passwords"] == 1
            assert preview.json()["devices"] == 2

            wrong_password = await _delete(
                member_client,
                member_csrf,
                password="not the member password",
                confirm_email=MEMBER_EMAIL,
                code=recovery_codes[0],
            )
            assert wrong_password.status_code == 401
            assert wrong_password.json()["detail"]["code"] == "invalid_password"

            wrong_code = await _delete(
                member_client,
                member_csrf,
                password=MEMBER_PASSWORD,
                confirm_email=MEMBER_EMAIL,
                code="000000",
            )
            assert wrong_code.status_code == 401
            assert wrong_code.json()["detail"]["code"] == "second_factor_wrong"

            async with app.state.session_factory() as session:
                original_hints = {
                    device.id: device.installation_hint
                    for device in await session.scalars(
                        select(Device).where(Device.account_id == member_id)
                    )
                }
            deleted = await _delete(
                member_client,
                member_csrf,
                password=MEMBER_PASSWORD,
                confirm_email=MEMBER_EMAIL.upper(),
                code=recovery_codes[1],
            )
            assert deleted.status_code == 204, deleted.text
            cookies = " ".join(deleted.headers.get_list("set-cookie"))
            assert "pandary_session=" in cookies and "Max-Age=0" in cookies

            async with app.state.session_factory() as session:
                account = await session.get(Account, member_id)
                assert account is not None
                assert account.deleted_at is not None
                assert account.display_name is None
                assert account.email.endswith("@account.invalid")
                assert account.normalized_email == account.email
                assert account.is_active is False
                assert account.is_system_admin is False
                for model in (
                    AuthSession,
                    WorkspaceMember,
                    AccountSecondFactor,
                    AccountRecoveryCode,
                    PairingGrant,
                    NotificationChannel,
                    PasswordResetToken,
                ):
                    count = await session.scalar(
                        select(func.count()).select_from(model).where(model.account_id == member_id)
                    )
                    assert count == 0, model.__name__
                assert await session.scalar(select(func.count(ShareLink.id))) == 0
                app_password_count = await session.scalar(
                    select(func.count(IntegrationToken.id))
                    .join(AuthSession, AuthSession.id == IntegrationToken.session_id)
                    .where(AuthSession.account_id == member_id)
                )
                assert app_password_count == 0
                stored_devices = list(
                    await session.scalars(select(Device).where(Device.account_id == member_id))
                )
                assert len(stored_devices) == 2
                assert all(device.revoked_at is not None for device in stored_devices)
                assert {device.display_name for device in stored_devices} == {"Deleted device"}
                assert all(
                    device.installation_hint != original_hints[device.id]
                    for device in stored_devices
                )
                audit = list(
                    await session.scalars(
                        select(AuditEvent).where(AuditEvent.action == "identity.account_deleted")
                    )
                )
                assert len(audit) == 2
                assert {event.workspace_id for event in audit} == {
                    uuid.UUID(str(bootstrap["workspace"]["id"])),
                    uuid.UUID(second_workspace.json()["id"]),
                }
                assert all(event.subject_id == member_id for event in audit)
                assert all(event.actor_account_id == member_id for event in audit)
                assert all(event.detail == {} for event in audit)
                serialized = json.dumps([event.detail for event in audit])
                assert MEMBER_EMAIL not in serialized
                recovery_events = list(
                    await session.scalars(
                        select(AuditEvent).where(
                            AuditEvent.action == "identity.second_factor_recovery_code_used"
                        )
                    )
                )
                assert any(
                    event.detail.get("purpose") == "delete_account" for event in recovery_events
                )

            async with _client(app, "198.51.100.103") as old_password:
                failed = await _login(old_password, MEMBER_EMAIL, MEMBER_PASSWORD)
                assert failed.status_code == 401
                refreshed = await old_password.post(
                    "/api/v1/auth/refresh", json={"refresh_token": refresh_token}
                )
                assert refreshed.status_code == 401
                old_app_password = await old_password.get(
                    "/api/v1/auth/delete-account",
                    headers={"Authorization": f"Bearer {app_password}"},
                )
                assert old_app_password.status_code == 401

        async with _client(app, "198.51.100.104") as owner:
            login = await _login(owner, OWNER_EMAIL, OWNER_PASSWORD, workspace_slug="deletion-home")
            assert login.status_code == 200, login.text
            csrf = str(login.json()["csrf_token"])
            replacement = await owner.post(
                "/api/v1/identity/members",
                headers=_csrf(csrf),
                json={
                    "email": MEMBER_EMAIL,
                    "temporary_password": "replacement member password",
                    "role": "member",
                    "must_change_password": False,
                },
            )
            assert replacement.status_code == 201, replacement.text
            members = await owner.get("/api/v1/identity/members")
            assert members.status_code == 200
            assert MEMBER_EMAIL in {row["email"] for row in members.json()}
            devices = await owner.get("/api/v1/identity/devices?all_accounts=true")
            assert devices.status_code == 200
            assert "Deleted account" in {row["account_email"] for row in devices.json()["items"]}


async def test_wrong_codes_block_but_a_recovery_code_still_deletes(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with _client(app) as owner:
            bootstrap = await _bootstrap(owner)
            await _create_member(owner, str(bootstrap["csrf_token"]), MEMBER_EMAIL, MEMBER_PASSWORD)

        async with _client(app, "198.51.100.105") as member_client:
            login = await _login(member_client, MEMBER_EMAIL, MEMBER_PASSWORD)
            assert login.status_code == 200
            csrf = str(login.json()["csrf_token"])
            _, recovery_codes = await _enable_factor(member_client, csrf, MEMBER_PASSWORD)
            for _ in range(5):
                wrong = await _delete(
                    member_client,
                    csrf,
                    password=MEMBER_PASSWORD,
                    confirm_email=MEMBER_EMAIL,
                    code="000000",
                )
                assert wrong.status_code == 401
            blocked = await _delete(
                member_client,
                csrf,
                password=MEMBER_PASSWORD,
                confirm_email=MEMBER_EMAIL,
                code="000000",
            )
            assert blocked.status_code == 429
            assert int(blocked.headers["Retry-After"]) > 0
            recovered = await _delete(
                member_client,
                csrf,
                password=MEMBER_PASSWORD,
                confirm_email=MEMBER_EMAIL,
                code=recovery_codes[0],
            )
            assert recovered.status_code == 204, recovered.text


async def test_print_agent_jobs_are_settled_before_devices_go(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with _client(app) as owner:
            bootstrap = await _bootstrap(owner)
            member = await _create_member(
                owner, str(bootstrap["csrf_token"]), MEMBER_EMAIL, MEMBER_PASSWORD
            )
            member_id = uuid.UUID(str(member["account_id"]))

        async with _client(app, "198.51.100.106") as member_client:
            login = await _login(member_client, MEMBER_EMAIL, MEMBER_PASSWORD)
            assert login.status_code == 200
            csrf = str(login.json()["csrf_token"])
            async with app.state.session_factory() as session:
                device = await session.scalar(select(Device).where(Device.account_id == member_id))
                assert device is not None
                agent = PrintAgent(
                    id=uuid.uuid7(),
                    workspace_id=device.workspace_id,
                    device_id=device.id,
                    display_name="Deletion printer",
                    catalog_revision="test",
                    supported_driver_keys=[],
                    capabilities={},
                )
                session.add(agent)
                queued = PrintJob(
                    id=uuid.uuid7(),
                    workspace_id=device.workspace_id,
                    created_by_account_id=member_id,
                    client_operation_id=uuid.uuid7(),
                    kind="label",
                    copies=1,
                    target_agent_id=agent.id,
                    state="queued",
                    document_snapshot={},
                    template_snapshot={},
                    media_snapshot={},
                    profile_snapshot={},
                    content_sha256="0" * 64,
                )
                sending = PrintJob(
                    id=uuid.uuid7(),
                    workspace_id=device.workspace_id,
                    created_by_account_id=member_id,
                    client_operation_id=uuid.uuid7(),
                    kind="label",
                    copies=1,
                    target_agent_id=agent.id,
                    state="sending",
                    document_snapshot={},
                    template_snapshot={},
                    media_snapshot={},
                    profile_snapshot={},
                    content_sha256="1" * 64,
                )
                session.add_all([queued, sending])
                queued_id, sending_id = queued.id, sending.id
                agent_id = agent.id
                await session.commit()

            deleted = await _delete(
                member_client,
                csrf,
                password=MEMBER_PASSWORD,
                confirm_email=MEMBER_EMAIL,
            )
            assert deleted.status_code == 204, deleted.text

            async with app.state.session_factory() as session:
                assert await session.get(PrintAgent, agent_id) is None
                first = await session.get(PrintJob, queued_id)
                second = await session.get(PrintJob, sending_id)
                assert first is not None and first.state == "cancelled"
                assert first.last_error_code == "print_agent_account_deleted"
                assert second is not None and second.state == "outcome_unknown"
                assert second.last_error_code == "print_agent_account_deleted_after_send"
                active = await session.scalar(
                    select(func.count(PrintJob.id)).where(
                        PrintJob.state.not_in({"printed", "outcome_unknown", "cancelled"})
                    )
                )
                assert active == 0


async def _assert_audit_insert_does_not_block(
    app: FastAPI,
    holding,
    *,
    account_id: uuid.UUID,
    workspace_id: uuid.UUID,
) -> None:
    async def insert_event() -> None:
        async with app.state.session_factory() as other:
            other.add(
                AuditEvent(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    actor_account_id=account_id,
                    device_id=None,
                    action="test.concurrent_insert",
                    subject_type="account",
                    subject_id=account_id,
                    detail={},
                )
            )
            await other.commit()

    task = asyncio.create_task(insert_event())
    try:
        await asyncio.wait_for(asyncio.shield(task), timeout=3)
    except TimeoutError:
        await holding.rollback()
        await task
        pytest.fail("a foreign key check waited behind the account lock")


async def _principal_for_member(app: FastAPI, email: str) -> Principal:
    async with app.state.session_factory() as session:
        account = await session.scalar(select(Account).where(Account.normalized_email == email))
        assert account is not None
        membership = await session.scalar(
            select(WorkspaceMember).where(WorkspaceMember.account_id == account.id)
        )
        assert membership is not None
        auth_session = await session.scalar(
            select(AuthSession)
            .where(AuthSession.account_id == account.id, AuthSession.client_kind == "web")
            .order_by(AuthSession.created_at.desc())
        )
        assert auth_session is not None
        return Principal(
            account_id=account.id,
            workspace_id=membership.workspace_id,
            session_id=auth_session.id,
            device_id=auth_session.device_id,
            role="member",
            client_kind="web",
            must_change_password=False,
            authentication_method="cookie",
        )


async def test_locks_do_not_block_foreign_key_checks(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with _client(app) as owner:
            bootstrap = await _bootstrap(owner)
            await _create_member(owner, str(bootstrap["csrf_token"]), MEMBER_EMAIL, MEMBER_PASSWORD)
            member = await _member_account(app)

        async with _client(app, "198.51.100.108") as member_client:
            login = await _login(member_client, MEMBER_EMAIL, MEMBER_PASSWORD)
            assert login.status_code == 200
        principal = await _principal_for_member(app, MEMBER_EMAIL)

        async with app.state.session_factory() as holding:
            await confirm_current_credentials(
                holding,
                http_request=Request(
                    {
                        "type": "http",
                        "headers": [],
                        "client": ("198.51.100.108", 40_000),
                    }
                ),
                principal=principal,
                current_password=MEMBER_PASSWORD,
                code=None,
                settings=settings,
                purpose="test",
                allow_recovery=True,
            )
            await _assert_audit_insert_does_not_block(
                app,
                holding,
                account_id=member.id,
                workspace_id=principal.workspace_id,
            )


async def _member_account(app: FastAPI) -> Account:
    async with app.state.session_factory() as session:
        account = await session.scalar(
            select(Account).where(Account.normalized_email == MEMBER_EMAIL)
        )
        assert account is not None
        return account


async def test_deletion_takes_sessions_before_devices(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with _client(app) as owner:
            bootstrap = await _bootstrap(owner)
            await _create_member(owner, str(bootstrap["csrf_token"]), MEMBER_EMAIL, MEMBER_PASSWORD)
            member = await _member_account(app)
        async with _client(app, "198.51.100.109") as member_client:
            login = await _login(member_client, MEMBER_EMAIL, MEMBER_PASSWORD)
            assert login.status_code == 200
        async with app.state.session_factory() as session:
            auth_session = await session.scalar(
                select(AuthSession).where(AuthSession.account_id == member.id)
            )
            assert auth_session is not None
            session_id, device_id = auth_session.id, auth_session.device_id

        async with app.state.session_factory() as refresh_like:
            locked = await refresh_like.scalar(
                select(AuthSession).where(AuthSession.id == session_id).with_for_update()
            )
            assert locked is not None

            async def run_deletion() -> None:
                async with app.state.session_factory() as deleting:
                    await delete_account(
                        deleting,
                        account_id=member.id,
                        confirm_email=MEMBER_EMAIL,
                        authority=DeletionAuthority(
                            account_id=None, device_id=None, source="local_cli"
                        ),
                        auth_active_key=settings.auth_active_key,
                    )
                    await deleting.commit()

            task = asyncio.create_task(run_deletion())
            await asyncio.sleep(0.3)
            device = await asyncio.wait_for(
                refresh_like.scalar(select(Device).where(Device.id == device_id).with_for_update()),
                timeout=3,
            )
            assert device is not None
            await refresh_like.commit()
        await asyncio.wait_for(task, timeout=10)


async def test_deletion_sees_a_job_inserted_under_the_agent_lock(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with _client(app) as owner:
            bootstrap = await _bootstrap(owner)
            await _create_member(owner, str(bootstrap["csrf_token"]), MEMBER_EMAIL, MEMBER_PASSWORD)
            member = await _member_account(app)
        async with _client(app, "198.51.100.110") as member_client:
            login = await _login(member_client, MEMBER_EMAIL, MEMBER_PASSWORD)
            assert login.status_code == 200
        async with app.state.session_factory() as session:
            device = await session.scalar(select(Device).where(Device.account_id == member.id))
            assert device is not None
            agent = PrintAgent(
                id=uuid.uuid7(),
                workspace_id=device.workspace_id,
                device_id=device.id,
                display_name="Leaving printer",
                catalog_revision="test",
                supported_driver_keys=[],
                capabilities={},
            )
            session.add(agent)
            await session.commit()
            agent_id, workspace_id = agent.id, device.workspace_id

        async with app.state.session_factory() as inserter:
            job = PrintJob(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                created_by_account_id=member.id,
                client_operation_id=uuid.uuid7(),
                kind="label",
                copies=1,
                target_agent_id=agent_id,
                state="queued",
                document_snapshot={},
                template_snapshot={},
                media_snapshot={},
                profile_snapshot={},
                content_sha256="2" * 64,
            )
            inserter.add(job)
            await inserter.flush()
            job_id = job.id

            async def run_deletion() -> None:
                async with app.state.session_factory() as deleting:
                    await delete_account(
                        deleting,
                        account_id=member.id,
                        confirm_email=MEMBER_EMAIL,
                        authority=DeletionAuthority(
                            account_id=None, device_id=None, source="local_cli"
                        ),
                        auth_active_key=settings.auth_active_key,
                    )
                    await deleting.commit()

            task = asyncio.create_task(run_deletion())
            await asyncio.sleep(0.3)
            await inserter.commit()
        await asyncio.wait_for(task, timeout=10)
        async with app.state.session_factory() as session:
            stored = await session.get(PrintJob, job_id)
            assert stored is not None
            assert stored.state == "cancelled"
            assert stored.last_error_code == "print_agent_account_deleted"


async def _member_with_agent(app: FastAPI) -> tuple[Account, Device, uuid.UUID]:
    member = await _member_account(app)
    async with app.state.session_factory() as session:
        device = await session.scalar(select(Device).where(Device.account_id == member.id))
        assert device is not None
        agent = PrintAgent(
            id=uuid.uuid7(),
            workspace_id=device.workspace_id,
            device_id=device.id,
            display_name="Phone printer",
            catalog_revision="test",
            supported_driver_keys=[],
            capabilities={},
        )
        session.add(agent)
        await session.commit()
        return member, device, agent.id


def _phone_event(member: Account, device: Device) -> AuditEvent:
    return AuditEvent(
        id=uuid.uuid7(),
        workspace_id=device.workspace_id,
        actor_account_id=member.id,
        device_id=device.id,
        action="test.phone_write",
        subject_type="device",
        subject_id=device.id,
        detail={},
    )


async def _delete_member(app: FastAPI, settings: Settings, member_id: uuid.UUID) -> None:
    async with app.state.session_factory() as deleting:
        await delete_account(
            deleting,
            account_id=member_id,
            confirm_email=MEMBER_EMAIL,
            authority=DeletionAuthority(account_id=None, device_id=None, source="local_cli"),
            auth_active_key=settings.auth_active_key,
        )
        await deleting.commit()


@pytest.mark.parametrize("held", ["agent", "account"])
@pytest.mark.parametrize("other", ["register", "delete"])
async def test_a_phone_write_never_deadlocks_with_registering_or_deleting(
    tmp_path: Path, held: str, other: str
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with _client(app) as owner:
            bootstrap = await _bootstrap(owner)
            await _create_member(owner, str(bootstrap["csrf_token"]), MEMBER_EMAIL, MEMBER_PASSWORD)
        async with _client(app, "198.51.100.112") as member_client:
            login = await _login(member_client, MEMBER_EMAIL, MEMBER_PASSWORD)
            assert login.status_code == 200
        principal = await _principal_for_member(app, MEMBER_EMAIL)
        member, device, agent_id = await _member_with_agent(app)

        async def register() -> None:
            async with app.state.session_factory() as session:
                await register_print_agent(
                    PrintAgentRegister(display_name="Phone printer", catalog_revision="next"),
                    principal,
                    session,
                )

        async with app.state.session_factory() as phone:
            # A print report holds its agent; any audited write holds its account.
            if held == "agent":
                await phone.scalar(
                    select(PrintAgent.id).where(PrintAgent.id == agent_id).with_for_update()
                )
            else:
                await phone.scalar(
                    select(Account.id)
                    .where(Account.id == member.id)
                    .with_for_update(read=True, key_share=True)
                )
            task = asyncio.create_task(
                register() if other == "register" else _delete_member(app, settings, member.id)
            )
            await asyncio.sleep(0.6)
            phone.add(_phone_event(member, device))
            await asyncio.wait_for(phone.commit(), timeout=5)
        await asyncio.wait_for(task, timeout=10)


async def test_deletion_does_not_wait_for_a_counter_in_use(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with _client(app) as owner:
            bootstrap = await _bootstrap(owner)
            await _create_member(owner, str(bootstrap["csrf_token"]), MEMBER_EMAIL, MEMBER_PASSWORD)
        member = await _member_account(app)
        async with app.state.session_factory() as resetting:
            # A reset request holds the counter of the address, then asks for the account.
            await lock_counter(
                resetting,
                kind="password_reset_mail",
                scope_key=token_digest(f"password-reset:{MEMBER_EMAIL}", settings.auth_active_key),
                window_seconds=1800,
                now=datetime.now(UTC),
            )
            await resetting.commit()
            await resetting.scalar(select(AuthenticationThrottle.id).with_for_update())
            await asyncio.wait_for(_delete_member(app, settings, member.id), timeout=5)
            await resetting.commit()


async def test_revoking_a_device_waits_for_its_sessions_first(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as owner:
        bootstrap = await _bootstrap(owner)
        csrf = str(bootstrap["csrf_token"])
        await _create_member(owner, csrf, MEMBER_EMAIL, MEMBER_PASSWORD)
        async with _client(app, "198.51.100.113") as member_client:
            login = await _login(member_client, MEMBER_EMAIL, MEMBER_PASSWORD)
            assert login.status_code == 200
        principal = await _principal_for_member(app, MEMBER_EMAIL)
        async with app.state.session_factory() as refresh_like:
            await refresh_like.scalar(
                select(AuthSession.id)
                .where(AuthSession.id == principal.session_id)
                .with_for_update()
            )
            task = asyncio.create_task(
                owner.post(
                    f"/api/v1/identity/devices/{principal.device_id}/revoke",
                    headers=_csrf(csrf),
                )
            )
            await asyncio.sleep(0.3)
            await asyncio.wait_for(
                refresh_like.scalar(
                    select(Device.id).where(Device.id == principal.device_id).with_for_update()
                ),
                timeout=5,
            )
            await refresh_like.commit()
        response = await asyncio.wait_for(task, timeout=10)
        assert response.status_code == 204, response.text


async def test_a_request_whose_session_goes_away_is_refused(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with _client(app) as owner:
            bootstrap = await _bootstrap(owner)
            await _create_member(owner, str(bootstrap["csrf_token"]), MEMBER_EMAIL, MEMBER_PASSWORD)
        async with _client(app, "198.51.100.114") as member_client:
            login = await _login(member_client, MEMBER_EMAIL, MEMBER_PASSWORD)
            assert login.status_code == 200
            principal = await _principal_for_member(app, MEMBER_EMAIL)
            async with app.state.session_factory() as session:
                stored = await session.get(AuthSession, principal.session_id)
                assert stored is not None
                stored.last_used_at = datetime.now(UTC) - timedelta(days=1)
                await session.commit()
            async with app.state.session_factory() as deleting:
                stored = await deleting.get(AuthSession, principal.session_id)
                await deleting.delete(stored)
                await deleting.flush()
                task = asyncio.create_task(member_client.get("/api/v1/auth/me"))
                await asyncio.sleep(0.3)
                await deleting.commit()
            response = await asyncio.wait_for(task, timeout=10)
            assert response.status_code == 401, response.text


async def test_register_print_agent_rechecks_a_revoked_device(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with _client(app) as owner:
            bootstrap = await _bootstrap(owner)
            await _create_member(owner, str(bootstrap["csrf_token"]), MEMBER_EMAIL, MEMBER_PASSWORD)
        async with _client(app, "198.51.100.111") as member_client:
            login = await _login(member_client, MEMBER_EMAIL, MEMBER_PASSWORD)
            assert login.status_code == 200
        principal = await _principal_for_member(app, MEMBER_EMAIL)
        async with app.state.session_factory() as session:
            device = await session.get(Device, principal.device_id)
            assert device is not None
            device.revoked_at = datetime.now(UTC)
            await session.commit()
            with pytest.raises(HTTPException) as error:
                await register_print_agent(
                    PrintAgentRegister(
                        display_name="Late printer",
                        catalog_revision="test",
                    ),
                    principal,
                    session,
                )
            assert error.value.status_code == 401
            assert (
                await session.scalar(select(PrintAgent.id).where(PrintAgent.device_id == device.id))
                is None
            )


async def test_preview_counts_only_usable_records(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as owner:
        bootstrap = await _bootstrap(owner)
        csrf = str(bootstrap["csrf_token"])
        normal = await _create_member(
            owner, csrf, "normal-admin@deletion.example.test", "normal admin password", role="admin"
        )
        pending = await _create_member(
            owner,
            csrf,
            "pending-admin@deletion.example.test",
            "pending admin password",
            role="admin",
            must_change_password=True,
        )
        credential = await owner.post(
            "/api/v1/integrations",
            headers=_csrf(csrf),
            json={"name": "Preview app password", "scopes": ["catalogue:read"]},
        )
        assert credential.status_code == 201, credential.text
        relogin = await _login(owner, OWNER_EMAIL, OWNER_PASSWORD)
        assert relogin.status_code == 200, relogin.text
        csrf = str(relogin.json()["csrf_token"])

        async with app.state.session_factory() as session:
            owner_account = await session.scalar(
                select(Account).where(Account.normalized_email == OWNER_EMAIL)
            )
            assert owner_account is not None
            first_device = await session.scalar(
                select(Device)
                .where(Device.account_id == owner_account.id)
                .order_by(Device.created_at)
                .limit(1)
            )
            assert first_device is not None
            first_device.revoked_at = datetime.now(UTC)
            app_session = await session.scalar(
                select(AuthSession).where(
                    AuthSession.account_id == owner_account.id,
                    AuthSession.client_kind == "integration",
                )
            )
            assert app_session is not None
            app_session.expires_at = datetime.now(UTC) - timedelta(minutes=1)
            await session.commit()

        preview = await owner.get("/api/v1/auth/delete-account")
        assert preview.status_code == 200
        body = preview.json()
        assert body["owned_workspaces"][0]["administrators"] == 1
        assert body["app_passwords"] == 0
        assert body["devices"] == 1

        refused = await owner.post(
            "/api/v1/identity/workspace/transfer-ownership",
            headers=_csrf(csrf),
            json={
                "membership_id": pending["id"],
                "expected_membership_version": pending["version"],
                "current_password": OWNER_PASSWORD,
            },
        )
        assert refused.status_code == 409
        assert "must change" in refused.json()["detail"]

        hand_over = await owner.post(
            "/api/v1/identity/workspace/transfer-ownership",
            headers=_csrf(csrf),
            json={
                "membership_id": normal["id"],
                "expected_membership_version": normal["version"],
                "current_password": OWNER_PASSWORD,
            },
        )
        assert hand_over.status_code == 200, hand_over.text
