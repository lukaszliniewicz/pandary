"""PostgreSQL acceptance for workspace ownership transfer."""

from __future__ import annotations

import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import Account, AuditEvent, Workspace, WorkspaceMember
from pandary.identity.models import WorkspaceAdministrator
from pandary.identity.ownership import transfer_workspace_ownership
from pandary.identity.totp import decode_secret, totp
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
SECRET = "ownership-transfer-integration-secret"
OWNER_EMAIL = "owner@ownership.example.test"
OWNER_PASSWORD = "ownership owner integration password"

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
        "display_name": "Ownership browser",
        "platform": platform,
        "app_version": "ownership-integration",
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
    address: str = "198.51.100.90",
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
            "workspace_name": "Ownership home",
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
    role: str = "admin",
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
) -> dict[str, object]:
    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": email,
            "password": password,
            "client_kind": "web",
            "device": _device(),
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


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


def _future_totp(secret: bytes) -> str:
    return totp(secret, datetime.now(UTC) + timedelta(seconds=30))


async def _transfer(
    client: httpx.AsyncClient,
    csrf: str,
    *,
    membership_id: object,
    version: int,
    password: str = OWNER_PASSWORD,
    code: str | None = None,
) -> httpx.Response:
    body: dict[str, object] = {
        "membership_id": str(membership_id),
        "expected_membership_version": version,
        "current_password": password,
    }
    if code is not None:
        body["code"] = code
    return await client.post(
        "/api/v1/identity/workspace/transfer-ownership",
        headers=_csrf(csrf),
        json=body,
    )


async def _owner_memberships(app: FastAPI, workspace_id: uuid.UUID) -> list[WorkspaceMember]:
    async with app.state.session_factory() as session:
        return list(
            await session.scalars(
                select(WorkspaceMember)
                .where(
                    WorkspaceMember.workspace_id == workspace_id,
                    WorkspaceMember.role == "owner",
                    WorkspaceMember.revoked_at.is_(None),
                )
                .order_by(WorkspaceMember.id)
            )
        )


async def test_owner_transfer_requires_confirmation_and_moves_rights(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with _client(app) as owner:
            bootstrap = await _bootstrap(owner)
            owner_csrf = str(bootstrap["csrf_token"])
            workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
            target = await _create_member(
                owner,
                owner_csrf,
                "target@ownership.example.test",
                "target administrator integration password",
            )
            bystander = await _create_member(
                owner,
                owner_csrf,
                "member@ownership.example.test",
                "ordinary member integration password",
                role="member",
            )
            secret, recovery_codes = await _enable_factor(owner, owner_csrf, OWNER_PASSWORD)

            missing_code = await _transfer(
                owner,
                owner_csrf,
                membership_id=target["id"],
                version=target["version"],
            )
            assert missing_code.status_code == 403
            assert missing_code.json()["detail"]["code"] == "second_factor_code_required"

            wrong_password = await _transfer(
                owner,
                owner_csrf,
                membership_id=target["id"],
                version=target["version"],
                password="not the owner password",
                code=_future_totp(secret),
            )
            assert wrong_password.status_code == 401
            assert wrong_password.json()["detail"]["code"] == "invalid_password"

            wrong_code = await _transfer(
                owner,
                owner_csrf,
                membership_id=target["id"],
                version=target["version"],
                code="000000",
            )
            assert wrong_code.status_code == 401
            assert wrong_code.json()["detail"]["code"] == "second_factor_wrong"

            stale = await _transfer(
                owner,
                owner_csrf,
                membership_id=target["id"],
                version=int(target["version"]) + 10,
                code=_future_totp(secret),
            )
            assert stale.status_code == 409
            assert stale.json()["detail"]["code"] == "version_conflict"

            not_admin = await _transfer(
                owner,
                owner_csrf,
                membership_id=bystander["id"],
                version=bystander["version"],
                code=_future_totp(secret),
            )
            assert not_admin.status_code == 409

            success = await _transfer(
                owner,
                owner_csrf,
                membership_id=target["id"],
                version=target["version"],
                code=recovery_codes[0],
            )
            assert success.status_code == 200, success.text
            body = success.json()
            assert body["previous_owner"]["role"] == "admin"
            assert body["new_owner"]["role"] == "owner"
            assert body["previous_owner"]["version"] == 2
            assert body["new_owner"]["version"] == int(target["version"]) + 1

            owners = await _owner_memberships(app, workspace_id)
            assert [membership.account_id for membership in owners] == [
                uuid.UUID(str(target["account_id"]))
            ]
            async with app.state.session_factory() as session:
                recovery_events = list(
                    await session.scalars(
                        select(AuditEvent).where(
                            AuditEvent.action == "identity.second_factor_recovery_code_used"
                        )
                    )
                )
                assert any(
                    event.detail.get("purpose") == "transfer_ownership" for event in recovery_events
                )
            async with app.state.session_factory() as session:
                workspace = await session.get(Workspace, workspace_id)
                assert workspace is not None
                assert workspace.owner_account_id == owners[0].account_id
                previous = await session.scalar(
                    select(WorkspaceMember).where(
                        WorkspaceMember.workspace_id == workspace_id,
                        WorkspaceMember.role == "admin",
                    )
                )
                assert previous is not None
                previous_id, previous_version = previous.id, previous.version

            after_transfer = await _transfer(
                owner,
                owner_csrf,
                membership_id=target["id"],
                version=body["new_owner"]["version"],
                code=_future_totp(secret),
            )
            assert after_transfer.status_code == 403

        async with _client(app, "198.51.100.91") as target_client:
            target_auth = await _login(
                target_client,
                "target@ownership.example.test",
                "target administrator integration password",
            )
            hand_back = await _transfer(
                target_client,
                str(target_auth["csrf_token"]),
                membership_id=previous_id,
                version=previous_version,
                password="target administrator integration password",
            )
            assert hand_back.status_code == 200, hand_back.text
            assert hand_back.json()["previous_owner"]["role"] == "admin"
            assert hand_back.json()["new_owner"]["role"] == "owner"


async def test_transfer_refusals_leave_exactly_one_owner(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with _client(app) as owner:
            bootstrap = await _bootstrap(owner)
            owner_csrf = str(bootstrap["csrf_token"])
            workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
            pending = await _create_member(
                owner,
                owner_csrf,
                "pending@ownership.example.test",
                "pending administrator password",
                must_change_password=True,
            )
            target = await _create_member(
                owner,
                owner_csrf,
                "second@ownership.example.test",
                "second administrator password",
            )
            member = await _create_member(
                owner,
                owner_csrf,
                "plain@ownership.example.test",
                "plain member password",
                role="member",
            )
            first_transfer = await _transfer(
                owner,
                owner_csrf,
                membership_id=target["id"],
                version=target["version"],
                password=OWNER_PASSWORD,
            )
            assert first_transfer.status_code == 200

        async with _client(app, "198.51.100.92") as former_owner:
            login = await _login(former_owner, OWNER_EMAIL, OWNER_PASSWORD)
            forbidden = await _transfer(
                former_owner,
                str(login["csrf_token"]),
                membership_id=member["id"],
                version=member["version"],
            )
            assert forbidden.status_code == 403

        async with _client(app, "198.51.100.93") as new_owner:
            login = await _login(
                new_owner,
                "second@ownership.example.test",
                "second administrator password",
            )
            csrf = str(login["csrf_token"])
            must_change = await _transfer(
                new_owner,
                csrf,
                membership_id=pending["id"],
                version=pending["version"],
                password="second administrator password",
            )
            assert must_change.status_code == 409
            plain_member = await _transfer(
                new_owner,
                csrf,
                membership_id=member["id"],
                version=member["version"],
                password="second administrator password",
            )
            assert plain_member.status_code == 409
            owners = await _owner_memberships(app, workspace_id)
            assert len(owners) == 1


async def test_two_transfers_at_once_leave_one_owner(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as owner:
        bootstrap = await _bootstrap(owner)
        owner_csrf = str(bootstrap["csrf_token"])
        workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
        first = await _create_member(
            owner,
            owner_csrf,
            "first@ownership.example.test",
            "first administrator password",
        )
        second = await _create_member(
            owner,
            owner_csrf,
            "second@ownership.example.test",
            "second administrator password",
        )

        async def attempt(membership: dict[str, object]) -> httpx.Response:
            return await _transfer(
                owner,
                owner_csrf,
                membership_id=membership["id"],
                version=membership["version"],
            )

        results = await asyncio.gather(attempt(first), attempt(second))
        assert sorted(result.status_code for result in results) == [200, 409]
        owners = await _owner_memberships(app, workspace_id)
        assert len(owners) == 1
        async with app.state.session_factory() as session:
            workspace = await session.get(Workspace, workspace_id)
            member_owners = list(
                await session.scalars(
                    select(WorkspaceMember.account_id).where(
                        WorkspaceMember.workspace_id == workspace_id,
                        WorkspaceMember.role == "owner",
                        WorkspaceMember.revoked_at.is_(None),
                    )
                )
            )
            assert workspace is not None
            assert workspace.owner_account_id == member_owners[0]


async def test_partial_index_rejects_a_second_active_owner(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as owner:
        bootstrap = await _bootstrap(owner)
        workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
        async with app.state.session_factory() as session:
            account = Account(
                id=uuid.uuid7(),
                email="extra-owner@ownership.example.test",
                normalized_email="extra-owner@ownership.example.test",
                password_hash="fixture-only",
            )
            session.add(account)
            await session.flush()
            session.add(
                WorkspaceMember(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    account_id=account.id,
                    role="owner",
                )
            )
            with pytest.raises(Exception, match="uq_workspace_members_active_owner"):
                await session.commit()


async def test_transfer_refuses_self_revoked_and_inactive_targets(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as owner:
        bootstrap = await _bootstrap(owner)
        csrf = str(bootstrap["csrf_token"])
        workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
        workspaces = (await owner.get("/api/v1/identity/workspaces")).json()
        own_membership = workspaces[0]
        inactive = await _create_member(
            owner,
            csrf,
            "inactive@ownership.example.test",
            "inactive administrator password",
        )
        revoked = await _create_member(
            owner,
            csrf,
            "revoked@ownership.example.test",
            "revoked administrator password",
        )

        to_self = await _transfer(
            owner,
            csrf,
            membership_id=own_membership["membership_id"],
            version=own_membership["membership_version"],
        )
        assert to_self.status_code == 409

        patched = await owner.patch(
            f"/api/v1/identity/members/{revoked['id']}",
            headers=_csrf(csrf),
            json={"expected_version": revoked["version"], "active": False},
        )
        assert patched.status_code == 200, patched.text
        to_revoked = await _transfer(
            owner,
            csrf,
            membership_id=revoked["id"],
            version=patched.json()["version"],
        )
        assert to_revoked.status_code == 404

        async with app.state.session_factory() as session:
            account = await session.get(Account, uuid.UUID(str(inactive["account_id"])))
            assert account is not None
            account.is_active = False
            await session.commit()
        to_inactive = await _transfer(
            owner,
            csrf,
            membership_id=inactive["id"],
            version=inactive["version"],
        )
        assert to_inactive.status_code == 409

        owners = await _owner_memberships(app, workspace_id)
        assert len(owners) == 1


async def test_transfer_locks_do_not_block_foreign_key_checks(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with _client(app) as owner:
            bootstrap = await _bootstrap(owner)
            csrf = str(bootstrap["csrf_token"])
            workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
            owner_id = uuid.UUID(str(bootstrap["account"]["id"]))
            target = await _create_member(
                owner,
                csrf,
                "blocking@ownership.example.test",
                "blocking administrator password",
            )

        async with app.state.session_factory() as holding:
            await transfer_workspace_ownership(
                holding,
                workspace_id=workspace_id,
                membership_id=uuid.UUID(str(target["id"])),
                expected_membership_version=int(target["version"]),
                authority=WorkspaceAdministrator(
                    account_id=owner_id,
                    workspace_id=workspace_id,
                    role="owner",
                ),
            )

            async def insert_event() -> None:
                async with app.state.session_factory() as other:
                    other.add(
                        AuditEvent(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            actor_account_id=owner_id,
                            device_id=None,
                            action="test.concurrent_insert",
                            subject_type="account",
                            subject_id=owner_id,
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
                pytest.fail("a foreign key check waited behind the ownership locks")
            await holding.rollback()


async def test_transfer_requires_a_settled_caller_password(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as owner:
        bootstrap = await _bootstrap(owner)
        csrf = str(bootstrap["csrf_token"])
        target = await _create_member(
            owner,
            csrf,
            "target@ownership.example.test",
            "target administrator password",
        )
        async with app.state.session_factory() as session:
            account = await session.get(Account, uuid.UUID(str(bootstrap["account"]["id"])))
            assert account is not None
            account.must_change_password = True
            await session.commit()
        refused = await _transfer(
            owner,
            csrf,
            membership_id=target["id"],
            version=target["version"],
        )
        assert refused.status_code == 403
        assert refused.json()["detail"] == "Password change required"
