"""PostgreSQL concurrency tests for operator account changes and authenticated routes."""

from __future__ import annotations

import asyncio
import contextlib
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

import pandary.api.auth as auth_api
import pandary.api.identity as identity_api
from pandary.config import Settings
from pandary.db.models import Account, AuditEvent, AuthSession, Workspace, WorkspaceMember
from pandary.identity.accounts import reset_operator_password, set_operator_account_active
from pandary.identity.models import LocalOperator
from pandary.main import create_app
from pandary.security import hash_password

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
_GATE_TIMEOUT_SECONDS = 15
_OPERATION_TIMEOUT_SECONDS = 30

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


@dataclass(frozen=True, slots=True)
class _IdentityFixture:
    owner_id: uuid.UUID
    account_id: uuid.UUID
    workspace_ids: tuple[uuid.UUID, uuid.UUID]
    workspace_slugs: tuple[str, str]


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


def _settings(tmp_path: Path) -> Settings:
    assert DATABASE_URL is not None
    return Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("user-admin-concurrency-integration-secret"),
        mobile_access_lifetime_minutes=5,
        mobile_refresh_lifetime_days=7,
        authentication_touch_interval_seconds=30,
        auth_login_attempt_limit=3,
        auth_login_window_seconds=60,
        auth_login_lockout_seconds=60,
    )


def _device(device_id: uuid.UUID, name: str) -> dict[str, str]:
    return {
        "id": str(device_id),
        "display_name": name,
        "platform": "web",
        "app_version": "user-admin-concurrency-integration",
        "api_version": "v1",
    }


async def _seed_login_fixture(
    factory: async_sessionmaker[AsyncSession],
) -> _IdentityFixture:
    owner_id, account_id = uuid.uuid7(), uuid.uuid7()
    workspace_ids = (uuid.uuid7(), uuid.uuid7())
    workspace_slugs = ("q38-login-home", "q38-login-second")
    async with factory() as session:
        session.add_all(
            [
                Account(
                    id=owner_id,
                    email="q38-login-owner@example.test",
                    normalized_email="q38-login-owner@example.test",
                    password_hash="unused-owner-password-hash",
                ),
                Account(
                    id=account_id,
                    email="q38-login-target@example.test",
                    normalized_email="q38-login-target@example.test",
                    password_hash=hash_password("q38 old password sentinel"),
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                Workspace(
                    id=workspace_ids[0],
                    owner_account_id=owner_id,
                    name="Q38 Login Home",
                    slug=workspace_slugs[0],
                ),
                Workspace(
                    id=workspace_ids[1],
                    owner_account_id=owner_id,
                    name="Q38 Login Second",
                    slug=workspace_slugs[1],
                ),
            ]
        )
        await session.flush()
        session.add_all(
            [
                WorkspaceMember(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    account_id=owner_id,
                    role="owner",
                )
                for workspace_id in workspace_ids
            ]
            + [
                WorkspaceMember(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    account_id=account_id,
                    role="member",
                )
                for workspace_id in workspace_ids
            ]
        )
        await session.commit()
    return _IdentityFixture(owner_id, account_id, workspace_ids, workspace_slugs)


async def _account_session_ids(
    session: AsyncSession,
    account_id: uuid.UUID,
) -> tuple[uuid.UUID, ...]:
    return tuple(
        await session.scalars(
            select(AuthSession.id)
            .where(AuthSession.account_id == account_id)
            .order_by(AuthSession.id)
        )
    )


async def _resume_and_settle(
    task: asyncio.Task[httpx.Response] | None,
    resume: asyncio.Event,
) -> None:
    if task is None:
        resume.set()
        return
    resume.set()
    try:
        await asyncio.wait_for(task, timeout=_OPERATION_TIMEOUT_SECONDS)
    except BaseException:
        if not task.done():
            task.cancel()
        with contextlib.suppress(BaseException):
            await asyncio.wait_for(task, timeout=5)


@pytest.mark.asyncio
@pytest.mark.parametrize("operator_action", ["reset", "disable"])
async def test_login_rechecks_account_after_operator_change(
    operator_action: Literal["reset", "disable"],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate_test_data()
    operator_engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(operator_engine, expire_on_commit=False)
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)
    resume = asyncio.Event()
    entered_lock = asyncio.Event()
    request_task: asyncio.Task[httpx.Response] | None = None

    try:
        fixture = await _seed_login_fixture(factory)
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(transport=transport, base_url="http://test") as established,
            httpx.AsyncClient(transport=transport, base_url="http://test") as racing,
        ):
            first_login = await established.post(
                "/api/v1/auth/login",
                json={
                    "email": "q38-login-target@example.test",
                    "password": "q38 old password sentinel",
                    "workspace_slug": fixture.workspace_slugs[0],
                    "client_kind": "web",
                    "device": _device(uuid.uuid7(), "Existing browser"),
                },
            )
            assert first_login.status_code == 200, first_login.text

            async with factory() as session:
                existing_session_ids = await _account_session_ids(session, fixture.account_id)
            assert len(existing_session_ids) == 1

            original_lock_account = auth_api.lock_account

            async def paused_lock_account(
                session: AsyncSession,
                account_id: uuid.UUID,
            ) -> Account:
                entered_lock.set()
                await asyncio.wait_for(resume.wait(), timeout=_GATE_TIMEOUT_SECONDS)
                return await original_lock_account(session, account_id)

            monkeypatch.setattr(auth_api, "lock_account", paused_lock_account)
            request_task = asyncio.create_task(
                racing.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "q38-login-target@example.test",
                        "password": "q38 old password sentinel",
                        "workspace_slug": fixture.workspace_slugs[0],
                        "client_kind": "web",
                        "device": _device(uuid.uuid7(), "Racing browser"),
                    },
                )
            )
            await asyncio.wait_for(entered_lock.wait(), timeout=_GATE_TIMEOUT_SECONDS)

            async with factory() as operator_session:
                if operator_action == "reset":
                    await asyncio.wait_for(
                        reset_operator_password(
                            operator_session,
                            account_id=fixture.account_id,
                            temporary_password="q38 new password sentinel",
                            must_change_password=True,
                            authority=LocalOperator(),
                        ),
                        timeout=_OPERATION_TIMEOUT_SECONDS,
                    )
                else:
                    await asyncio.wait_for(
                        set_operator_account_active(
                            operator_session,
                            account_id=fixture.account_id,
                            active=False,
                            authority=LocalOperator(),
                        ),
                        timeout=_OPERATION_TIMEOUT_SECONDS,
                    )
                await asyncio.wait_for(
                    operator_session.commit(), timeout=_OPERATION_TIMEOUT_SECONDS
                )

            resume.set()
            assert request_task is not None
            response = await asyncio.wait_for(request_task, timeout=_OPERATION_TIMEOUT_SECONDS)
            assert response.status_code == 401, response.text
            assert response.json()["detail"] == "Invalid credentials"
            request_task = None

        async with factory() as session:
            account_sessions = list(
                await session.scalars(
                    select(AuthSession).where(AuthSession.account_id == fixture.account_id)
                )
            )
            assert tuple(sorted(item.id for item in account_sessions)) == existing_session_ids
            assert account_sessions
            assert all(item.revoked_at is not None for item in account_sessions)

        if operator_action == "disable":
            async with factory() as operator_session:
                result = await asyncio.wait_for(
                    set_operator_account_active(
                        operator_session,
                        account_id=fixture.account_id,
                        active=True,
                        authority=LocalOperator(),
                    ),
                    timeout=_OPERATION_TIMEOUT_SECONDS,
                )
                assert result.changed is True
                await asyncio.wait_for(
                    operator_session.commit(), timeout=_OPERATION_TIMEOUT_SECONDS
                )
            async with factory() as session:
                account = await session.get(Account, fixture.account_id)
                assert account is not None and account.is_active
                account_sessions = list(
                    await session.scalars(
                        select(AuthSession).where(AuthSession.account_id == fixture.account_id)
                    )
                )
                assert all(item.revoked_at is not None for item in account_sessions)
    finally:
        await _resume_and_settle(request_task, resume)
        await operator_engine.dispose()
        await _truncate_test_data()


async def _seed_workspace_admin_via_api(
    owner: httpx.AsyncClient,
    *,
    owner_id: uuid.UUID,
    owner_csrf: str,
) -> _IdentityFixture:
    home_response = await owner.get("/api/v1/auth/me")
    assert home_response.status_code == 200, home_response.text
    home_workspace = home_response.json()["workspace"]

    created_admin = await owner.post(
        "/api/v1/identity/members",
        headers={"X-CSRF-Token": owner_csrf},
        json={
            "email": "q38-racing-admin@example.test",
            "temporary_password": "q38 admin password sentinel",
            "display_name": "Racing administrator",
            "role": "admin",
            "must_change_password": False,
        },
    )
    assert created_admin.status_code == 201, created_admin.text
    assert created_admin.json()["role"] == "admin"

    second_workspace = await owner.post(
        "/api/v1/identity/workspaces",
        headers={"X-CSRF-Token": owner_csrf},
        json={"name": "Q38 Admin Second", "slug": "q38-admin-second"},
    )
    assert second_workspace.status_code == 201, second_workspace.text

    switched = await owner.post(
        "/api/v1/auth/switch-workspace",
        headers={"X-CSRF-Token": owner_csrf},
        json={"workspace_id": second_workspace.json()["id"]},
    )
    assert switched.status_code == 200, switched.text

    attached_admin = await owner.post(
        "/api/v1/identity/members/attach",
        headers={"X-CSRF-Token": switched.json()["csrf_token"]},
        json={"email": "q38-racing-admin@example.test", "role": "admin"},
    )
    assert attached_admin.status_code == 201, attached_admin.text
    assert attached_admin.json()["role"] == "admin"
    return _IdentityFixture(
        owner_id=owner_id,
        account_id=uuid.UUID(created_admin.json()["account_id"]),
        workspace_ids=(
            uuid.UUID(home_workspace["id"]),
            uuid.UUID(second_workspace.json()["id"]),
        ),
        workspace_slugs=(
            home_workspace["slug"],
            second_workspace.json()["slug"],
        ),
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("route_name", ["create_workspace", "switch_workspace"])
async def test_disabled_admin_cannot_finish_authenticated_workspace_route(
    route_name: Literal["create_workspace", "switch_workspace"],
    monkeypatch: pytest.MonkeyPatch,
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate_test_data()
    operator_engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(operator_engine, expire_on_commit=False)
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)
    resume = asyncio.Event()
    entered_lock = asyncio.Event()
    request_task: asyncio.Task[httpx.Response] | None = None

    try:
        async with app.router.lifespan_context(app):
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
                bootstrap = await owner.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "q38-racing-owner@example.test",
                        "password": "q38 owner password sentinel",
                        "display_name": "Q38 owner",
                        "workspace_name": "Q38 Admin Home",
                        "client_kind": "web",
                        "device": _device(uuid.uuid7(), "Owner browser"),
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                owner_csrf = bootstrap.json()["csrf_token"]
                fixture = await _seed_workspace_admin_via_api(
                    owner,
                    owner_id=uuid.UUID(bootstrap.json()["account"]["id"]),
                    owner_csrf=owner_csrf,
                )

            async with httpx.AsyncClient(transport=transport, base_url="http://test") as admin:
                login = await admin.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "q38-racing-admin@example.test",
                        "password": "q38 admin password sentinel",
                        "workspace_slug": fixture.workspace_slugs[0],
                        "client_kind": "web",
                        "device": _device(uuid.uuid7(), "Fresh admin device"),
                    },
                )
                assert login.status_code == 200, login.text
                assert login.json()["role"] == "admin"
                csrf = login.json()["csrf_token"]

                async with factory() as session:
                    original_session_ids = await _account_session_ids(session, fixture.account_id)
                    original_workspace_ids = tuple(
                        await session.scalars(select(Workspace.id).order_by(Workspace.id))
                    )
                    original_membership_ids = tuple(
                        await session.scalars(
                            select(WorkspaceMember.id)
                            .where(WorkspaceMember.account_id == fixture.account_id)
                            .order_by(WorkspaceMember.id)
                        )
                    )
                assert len(original_session_ids) == 1
                assert len(original_membership_ids) == 2

                route_module = identity_api if route_name == "create_workspace" else auth_api
                original_lock_active_session = route_module.lock_active_session

                async def paused_lock_active_session(
                    session: AsyncSession,
                    *,
                    account_id: uuid.UUID,
                    workspace_id: uuid.UUID,
                    session_id: uuid.UUID,
                ) -> tuple[Account, AuthSession, WorkspaceMember]:
                    entered_lock.set()
                    await asyncio.wait_for(resume.wait(), timeout=_GATE_TIMEOUT_SECONDS)
                    return await original_lock_active_session(
                        session,
                        account_id=account_id,
                        workspace_id=workspace_id,
                        session_id=session_id,
                    )

                monkeypatch.setattr(route_module, "lock_active_session", paused_lock_active_session)
                if route_name == "create_workspace":
                    request_task = asyncio.create_task(
                        admin.post(
                            "/api/v1/identity/workspaces",
                            headers={"X-CSRF-Token": csrf},
                            json={"name": "Must Not Exist", "slug": "q38-must-not-exist"},
                        )
                    )
                else:
                    request_task = asyncio.create_task(
                        admin.post(
                            "/api/v1/auth/switch-workspace",
                            headers={"X-CSRF-Token": csrf},
                            json={"workspace_id": str(fixture.workspace_ids[1])},
                        )
                    )

                await asyncio.wait_for(entered_lock.wait(), timeout=_GATE_TIMEOUT_SECONDS)
                async with factory() as operator_session:
                    disabled = await asyncio.wait_for(
                        set_operator_account_active(
                            operator_session,
                            account_id=fixture.account_id,
                            active=False,
                            authority=LocalOperator(),
                        ),
                        timeout=_OPERATION_TIMEOUT_SECONDS,
                    )
                    assert disabled.changed is True
                    await asyncio.wait_for(
                        operator_session.commit(), timeout=_OPERATION_TIMEOUT_SECONDS
                    )

                resume.set()
                assert request_task is not None
                response = await asyncio.wait_for(request_task, timeout=_OPERATION_TIMEOUT_SECONDS)
                assert response.status_code == 401, response.text
                assert response.json()["detail"] == "Invalid session"
                request_task = None

            async with factory() as session:
                current_session_ids = await _account_session_ids(session, fixture.account_id)
                current_workspace_ids = tuple(
                    await session.scalars(select(Workspace.id).order_by(Workspace.id))
                )
                current_memberships = list(
                    await session.scalars(
                        select(WorkspaceMember).where(
                            WorkspaceMember.account_id == fixture.account_id
                        )
                    )
                )
                assert current_session_ids == original_session_ids
                assert current_workspace_ids == original_workspace_ids
                assert (
                    tuple(sorted(item.id for item in current_memberships))
                    == original_membership_ids
                )
                assert all(item.role != "owner" for item in current_memberships)
                account_sessions = list(
                    await session.scalars(
                        select(AuthSession).where(AuthSession.account_id == fixture.account_id)
                    )
                )
                assert account_sessions and all(
                    item.revoked_at is not None for item in account_sessions
                )
                disable_audits = list(
                    await session.scalars(
                        select(AuditEvent).where(
                            AuditEvent.subject_id == fixture.account_id,
                            AuditEvent.action == "identity.account_disabled",
                        )
                    )
                )
                assert {event.workspace_id for event in disable_audits} == set(
                    fixture.workspace_ids
                )
                assert len(disable_audits) == 2
                assert all(event.actor_account_id is None for event in disable_audits)
                assert all(event.device_id is None for event in disable_audits)
                assert all(event.detail["source"] == "local_cli" for event in disable_audits)

            async with factory() as operator_session:
                enabled = await asyncio.wait_for(
                    set_operator_account_active(
                        operator_session,
                        account_id=fixture.account_id,
                        active=True,
                        authority=LocalOperator(),
                    ),
                    timeout=_OPERATION_TIMEOUT_SECONDS,
                )
                assert enabled.changed is True
                await asyncio.wait_for(
                    operator_session.commit(), timeout=_OPERATION_TIMEOUT_SECONDS
                )
            async with factory() as session:
                account = await session.get(Account, fixture.account_id)
                assert account is not None and account.is_active
                assert (
                    await _account_session_ids(session, fixture.account_id) == original_session_ids
                )
                account_sessions = list(
                    await session.scalars(
                        select(AuthSession).where(AuthSession.account_id == fixture.account_id)
                    )
                )
                assert all(item.revoked_at is not None for item in account_sessions)
    finally:
        await _resume_and_settle(request_task, resume)
        await operator_engine.dispose()
        await _truncate_test_data()
