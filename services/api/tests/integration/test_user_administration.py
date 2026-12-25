"""PostgreSQL acceptance tests for identity operator and API service boundaries."""

from __future__ import annotations

import hashlib
import json
import os
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    Account,
    AuditEvent,
    AuthSession,
    PairingGrant,
    Workspace,
    WorkspaceMember,
)
from pandary.identity.accounts import (
    find_account,
    list_accounts,
    reset_operator_password,
    resolve_workspace,
    set_operator_account_active,
)
from pandary.identity.members import create_member
from pandary.identity.models import (
    IdentityManagementError,
    LocalOperator,
    RevocationCounts,
)
from pandary.main import create_app
from pandary.security import hash_password, verify_password

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


@dataclass(frozen=True, slots=True)
class _OperatorCase:
    owner_id: uuid.UUID
    account_id: uuid.UUID
    workspace_ids: tuple[uuid.UUID, uuid.UUID]
    membership_ids: tuple[uuid.UUID, uuid.UUID]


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
        secret_key=SecretStr("user-administration-integration-secret"),
        mobile_access_lifetime_minutes=5,
        mobile_refresh_lifetime_days=7,
        authentication_touch_interval_seconds=30,
        auth_login_attempt_limit=3,
        auth_login_window_seconds=60,
        auth_login_lockout_seconds=60,
    )


async def _seed_operator_case() -> _OperatorCase:
    assert DATABASE_URL is not None
    owner_id, account_id = uuid.uuid7(), uuid.uuid7()
    workspace_ids = (uuid.uuid7(), uuid.uuid7())
    membership_ids = (uuid.uuid7(), uuid.uuid7())
    now = datetime.now(UTC)
    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            owner = Account(
                id=owner_id,
                email="q38-owner@example.test",
                normalized_email="q38-owner@example.test",
                password_hash="q38-seed-owner-hash",
                must_change_password=False,
            )
            account = Account(
                id=account_id,
                email="q38-target@example.test",
                normalized_email="q38-target@example.test",
                password_hash="q38-seed-target-hash",
                must_change_password=False,
            )
            session.add_all([owner, account])
            await session.flush()
            first_workspace = Workspace(
                id=workspace_ids[0],
                owner_account_id=owner_id,
                name="Q38 First",
                slug="q38-first",
            )
            second_workspace = Workspace(
                id=workspace_ids[1],
                owner_account_id=owner_id,
                name="Q38 Inactive",
                slug="q38-inactive",
                is_active=False,
            )
            session.add_all([first_workspace, second_workspace])
            await session.flush()
            session.add_all(
                [
                    WorkspaceMember(
                        id=uuid.uuid7(),
                        workspace_id=workspace_ids[0],
                        account_id=owner_id,
                        role="owner",
                    ),
                    WorkspaceMember(
                        id=uuid.uuid7(),
                        workspace_id=workspace_ids[1],
                        account_id=owner_id,
                        role="owner",
                    ),
                    WorkspaceMember(
                        id=membership_ids[0],
                        workspace_id=workspace_ids[0],
                        account_id=account_id,
                        role="member",
                    ),
                    WorkspaceMember(
                        id=membership_ids[1],
                        workspace_id=workspace_ids[1],
                        account_id=account_id,
                        role="member",
                        revoked_at=now - timedelta(days=1),
                    ),
                ]
            )
            await session.commit()
    finally:
        await engine.dispose()
    return _OperatorCase(owner_id, account_id, workspace_ids, membership_ids)


async def _add_sessions_and_grants(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
    workspace_ids: tuple[uuid.UUID, ...],
    tag: str,
    include_pre_revoked_session: bool = False,
    include_consumed_grant: bool = False,
) -> tuple[tuple[uuid.UUID, ...], tuple[uuid.UUID, ...], uuid.UUID | None]:
    now = datetime.now(UTC)
    active_session_ids: list[uuid.UUID] = []
    outstanding_grant_ids: list[uuid.UUID] = []
    consumed_grant_id: uuid.UUID | None = None
    for index, workspace_id in enumerate(workspace_ids):
        session_id = uuid.uuid7()
        auth_session = AuthSession(
            id=session_id,
            workspace_id=workspace_id,
            account_id=account_id,
            token_hash=hashlib.sha256(f"{tag}:session:{index}".encode()).digest(),
            expires_at=now + timedelta(days=1),
            client_kind="web",
        )
        session.add(auth_session)
        active_session_ids.append(session_id)
        grant_id = uuid.uuid7()
        session.add(
            PairingGrant(
                id=grant_id,
                workspace_id=workspace_id,
                account_id=account_id,
                issuer_session_id=session_id,
                grant_digest=hashlib.sha256(f"{tag}:grant:{index}".encode()).digest(),
                installation_id=uuid.uuid7(),
                canonical_origin="https://pandary.test",
                issued_password_changed_at=now,
                issued_at=now - timedelta(minutes=1),
                expires_at=now + timedelta(hours=1),
            )
        )
        outstanding_grant_ids.append(grant_id)
        if include_consumed_grant and index == 0:
            consumed_grant_id = uuid.uuid7()
            session.add(
                PairingGrant(
                    id=consumed_grant_id,
                    workspace_id=workspace_id,
                    account_id=account_id,
                    issuer_session_id=session_id,
                    grant_digest=hashlib.sha256(f"{tag}:consumed".encode()).digest(),
                    installation_id=uuid.uuid7(),
                    canonical_origin="https://pandary.test",
                    issued_password_changed_at=now,
                    issued_at=now - timedelta(minutes=1),
                    expires_at=now + timedelta(hours=1),
                    consumed_at=now,
                )
            )
    if include_pre_revoked_session:
        session.add(
            AuthSession(
                id=uuid.uuid7(),
                workspace_id=workspace_ids[0],
                account_id=account_id,
                token_hash=hashlib.sha256(f"{tag}:pre-revoked".encode()).digest(),
                expires_at=now + timedelta(days=1),
                revoked_at=now - timedelta(days=1),
                client_kind="web",
            )
        )
    await session.flush()
    return tuple(active_session_ids), tuple(outstanding_grant_ids), consumed_grant_id


async def _seed_api_owner(owner_password: str) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    assert DATABASE_URL is not None
    owner_id = uuid.uuid7()
    workspace_ids = (uuid.uuid7(), uuid.uuid7())
    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            session.add(
                Account(
                    id=owner_id,
                    email="api-owner@example.test",
                    normalized_email="api-owner@example.test",
                    password_hash=hash_password(owner_password),
                    must_change_password=False,
                )
            )
            await session.flush()
            session.add_all(
                [
                    Workspace(
                        id=workspace_ids[0],
                        owner_account_id=owner_id,
                        name="API Home",
                        slug="api-home",
                    ),
                    Workspace(
                        id=workspace_ids[1],
                        owner_account_id=owner_id,
                        name="API Second",
                        slug="api-second",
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
            )
            await session.commit()
    finally:
        await engine.dispose()
    return owner_id, workspace_ids[0], workspace_ids[1]


def _device(device_id: uuid.UUID, name: str) -> dict[str, str]:
    return {
        "id": str(device_id),
        "display_name": name,
        "platform": "web",
        "app_version": "user-administration-integration",
        "api_version": "v1",
    }


async def _login(
    client: httpx.AsyncClient,
    *,
    email: str,
    password: str,
    workspace_slug: str,
) -> str:
    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": email,
            "password": password,
            "workspace_slug": workspace_slug,
            "client_kind": "web",
            "device": _device(uuid.uuid7(), f"{workspace_slug} browser"),
        },
    )
    assert response.status_code == 200, response.text
    return response.json()["csrf_token"]


@pytest.mark.asyncio
async def test_operator_reset_revokes_all_scopes_and_rolls_back_atomically() -> None:
    assert DATABASE_URL is not None
    await _truncate_test_data()
    try:
        case = await _seed_operator_case()
        engine = create_async_engine(DATABASE_URL)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as session:
                session_ids, grant_ids, consumed_grant_id = await _add_sessions_and_grants(
                    session,
                    account_id=case.account_id,
                    workspace_ids=case.workspace_ids,
                    tag="reset-initial",
                    include_pre_revoked_session=True,
                    include_consumed_grant=True,
                )
                await session.commit()

            sentinel = "q38-reset-sentinel-never-audit"
            async with factory() as session:
                result = await reset_operator_password(
                    session,
                    account_id=case.account_id,
                    temporary_password=sentinel,
                    must_change_password=True,
                    authority=LocalOperator(),
                )
                assert result.changed is True
                assert result.counts == RevocationCounts(sessions=2, pairing_grants=2)
                assert result.workspace_ids == tuple(sorted(case.workspace_ids))
                assert result.account.must_change_password is True
                assert sentinel not in repr(result)
                await session.commit()

            async with factory() as session:
                account = await session.get(Account, case.account_id)
                assert account is not None
                assert account.must_change_password is True
                assert verify_password(sentinel, account.password_hash)
                sessions = list(
                    await session.scalars(
                        select(AuthSession).where(AuthSession.id.in_(session_ids))
                    )
                )
                assert len(sessions) == 2
                assert all(item.revoked_at is not None for item in sessions)
                grants = list(
                    await session.scalars(
                        select(PairingGrant).where(PairingGrant.id.in_(grant_ids))
                    )
                )
                assert len(grants) == 2
                assert all(item.revoked_at is not None for item in grants)
                assert consumed_grant_id is not None
                consumed = await session.get(PairingGrant, consumed_grant_id)
                assert consumed is not None
                assert consumed.consumed_at is not None
                assert consumed.revoked_at is None
                reset_audits = list(
                    await session.scalars(
                        select(AuditEvent).where(
                            AuditEvent.subject_id == case.account_id,
                            AuditEvent.action == "identity.password_reset",
                        )
                    )
                )
                assert {event.workspace_id for event in reset_audits} == {case.workspace_ids[0]}
                assert len(reset_audits) == 1
                assert all(event.actor_account_id is None for event in reset_audits)
                assert all(event.device_id is None for event in reset_audits)
                assert all(event.detail["source"] == "local_cli" for event in reset_audits)
                assert all(event.detail["revoked_session_count"] == 2 for event in reset_audits)
                assert all(
                    event.detail["revoked_pairing_grant_count"] == 2 for event in reset_audits
                )
                audit_output = json.dumps([event.detail for event in reset_audits], sort_keys=True)
                assert sentinel not in audit_output

            async with factory() as session:
                rollback_session_ids, rollback_grant_ids, _ = await _add_sessions_and_grants(
                    session,
                    account_id=case.account_id,
                    workspace_ids=case.workspace_ids,
                    tag="reset-rollback",
                )
                await session.commit()

            async with factory() as session:
                account = await session.get(Account, case.account_id)
                assert account is not None
                before = (
                    account.password_hash,
                    account.password_changed_at,
                    account.must_change_password,
                )
                before_audit_count = len(
                    list(
                        await session.scalars(
                            select(AuditEvent.id).where(AuditEvent.subject_id == case.account_id)
                        )
                    )
                )

            rollback_sentinel = "q38-rollback-secret-never-audit"
            async with factory() as session:
                await reset_operator_password(
                    session,
                    account_id=case.account_id,
                    temporary_password=rollback_sentinel,
                    must_change_password=False,
                    authority=LocalOperator(),
                )
                await session.rollback()

            async with factory() as session:
                account = await session.get(Account, case.account_id)
                assert account is not None
                assert (
                    account.password_hash,
                    account.password_changed_at,
                    account.must_change_password,
                ) == before
                persisted_sessions = list(
                    await session.scalars(
                        select(AuthSession).where(AuthSession.id.in_(rollback_session_ids))
                    )
                )
                persisted_grants = list(
                    await session.scalars(
                        select(PairingGrant).where(PairingGrant.id.in_(rollback_grant_ids))
                    )
                )
                assert all(item.revoked_at is None for item in persisted_sessions)
                assert all(item.revoked_at is None for item in persisted_grants)
                after_audit_count = len(
                    list(
                        await session.scalars(
                            select(AuditEvent.id).where(AuditEvent.subject_id == case.account_id)
                        )
                    )
                )
                assert after_audit_count == before_audit_count
        finally:
            await engine.dispose()
    finally:
        await _truncate_test_data()


@pytest.mark.asyncio
async def test_operator_reset_audits_all_workspaces_when_none_is_active() -> None:
    assert DATABASE_URL is not None
    await _truncate_test_data()
    try:
        case = await _seed_operator_case()
        engine = create_async_engine(DATABASE_URL)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as session:
                memberships = list(
                    await session.scalars(
                        select(WorkspaceMember).where(WorkspaceMember.account_id == case.account_id)
                    )
                )
                assert len(memberships) == 2
                for membership in memberships:
                    membership.revoked_at = datetime.now(UTC)
                await session.commit()
            async with factory() as session:
                await reset_operator_password(
                    session,
                    account_id=case.account_id,
                    temporary_password="a temporary operator password",
                    must_change_password=True,
                    authority=LocalOperator(),
                )
                await session.commit()
            async with factory() as session:
                audits = list(
                    await session.scalars(
                        select(AuditEvent).where(
                            AuditEvent.subject_id == case.account_id,
                            AuditEvent.action == "identity.password_reset",
                        )
                    )
                )
                assert {event.workspace_id for event in audits} == set(case.workspace_ids)
                assert len(audits) == 2
        finally:
            await engine.dispose()
    finally:
        await _truncate_test_data()


@pytest.mark.asyncio
async def test_operator_disable_enable_is_global_and_does_not_restore_memberships() -> None:
    assert DATABASE_URL is not None
    await _truncate_test_data()
    try:
        case = await _seed_operator_case()
        engine = create_async_engine(DATABASE_URL)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as session:
                session_ids, grant_ids, _ = await _add_sessions_and_grants(
                    session,
                    account_id=case.account_id,
                    workspace_ids=case.workspace_ids,
                    tag="disable-enable",
                )
                await session.commit()

            async with factory() as session:
                disabled = await set_operator_account_active(
                    session,
                    account_id=case.account_id,
                    active=False,
                    authority=LocalOperator(),
                )
                assert disabled.changed is True
                assert disabled.counts == RevocationCounts(sessions=2, pairing_grants=2)
                await session.commit()

            async with factory() as session:
                enabled = await set_operator_account_active(
                    session,
                    account_id=case.account_id,
                    active=True,
                    authority=LocalOperator(),
                )
                assert enabled.changed is True
                assert enabled.counts == RevocationCounts(sessions=0, pairing_grants=0)
                await session.commit()

            async with factory() as session:
                no_op = await set_operator_account_active(
                    session,
                    account_id=case.account_id,
                    active=True,
                    authority=LocalOperator(),
                )
                assert no_op.changed is False
                await session.commit()

            async with factory() as session:
                account = await session.get(Account, case.account_id)
                assert account is not None and account.is_active is True
                memberships = list(
                    await session.scalars(
                        select(WorkspaceMember).where(WorkspaceMember.id.in_(case.membership_ids))
                    )
                )
                assert len(memberships) == 2
                memberships_by_id = {item.id: item for item in memberships}
                assert memberships_by_id[case.membership_ids[0]].revoked_at is None
                assert memberships_by_id[case.membership_ids[1]].revoked_at is not None
                persisted_sessions = list(
                    await session.scalars(
                        select(AuthSession).where(AuthSession.id.in_(session_ids))
                    )
                )
                persisted_grants = list(
                    await session.scalars(
                        select(PairingGrant).where(PairingGrant.id.in_(grant_ids))
                    )
                )
                assert all(item.revoked_at is not None for item in persisted_sessions)
                assert all(item.revoked_at is not None for item in persisted_grants)
                disable_audits = list(
                    await session.scalars(
                        select(AuditEvent).where(
                            AuditEvent.subject_id == case.account_id,
                            AuditEvent.action == "identity.account_disabled",
                        )
                    )
                )
                enable_audits = list(
                    await session.scalars(
                        select(AuditEvent).where(
                            AuditEvent.subject_id == case.account_id,
                            AuditEvent.action == "identity.account_enabled",
                        )
                    )
                )
                assert {event.workspace_id for event in disable_audits} == set(case.workspace_ids)
                assert {event.workspace_id for event in enable_audits} == set(case.workspace_ids)
                assert len(disable_audits) == len(enable_audits) == 2
                assert all(
                    event.actor_account_id is None and event.device_id is None
                    for event in disable_audits + enable_audits
                )
                assert all(
                    event.detail["source"] == "local_cli"
                    for event in disable_audits + enable_audits
                )
        finally:
            await engine.dispose()
    finally:
        await _truncate_test_data()


@pytest.mark.asyncio
async def test_operator_cannot_disable_an_owner_of_an_inactive_workspace() -> None:
    assert DATABASE_URL is not None
    await _truncate_test_data()
    try:
        case = await _seed_operator_case()
        engine = create_async_engine(DATABASE_URL)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        try:
            async with factory() as session:
                first_workspace = await session.get(Workspace, case.workspace_ids[0])
                assert first_workspace is not None
                first_workspace.is_active = False
                session_ids, grant_ids, _ = await _add_sessions_and_grants(
                    session,
                    account_id=case.owner_id,
                    workspace_ids=case.workspace_ids,
                    tag="owner-protection",
                )
                await session.commit()

            async with factory() as session:
                with pytest.raises(IdentityManagementError) as error:
                    await set_operator_account_active(
                        session,
                        account_id=case.owner_id,
                        active=False,
                        authority=LocalOperator(),
                    )
                assert error.value.code == "forbidden"
                await session.rollback()

            async with factory() as session:
                owner = await session.get(Account, case.owner_id)
                assert owner is not None and owner.is_active is True
                sessions = list(
                    await session.scalars(
                        select(AuthSession).where(AuthSession.id.in_(session_ids))
                    )
                )
                grants = list(
                    await session.scalars(
                        select(PairingGrant).where(PairingGrant.id.in_(grant_ids))
                    )
                )
                assert all(item.revoked_at is None for item in sessions)
                assert all(item.revoked_at is None for item in grants)
                assert (
                    await session.scalar(
                        select(AuditEvent.id).where(AuditEvent.subject_id == case.owner_id)
                    )
                    is None
                )
        finally:
            await engine.dispose()
    finally:
        await _truncate_test_data()


@pytest.mark.asyncio
async def test_operator_create_duplicate_and_account_projections() -> None:
    assert DATABASE_URL is not None
    await _truncate_test_data()
    try:
        case = await _seed_operator_case()
        engine = create_async_engine(DATABASE_URL)
        factory = async_sessionmaker(engine, expire_on_commit=False)
        created_email = "q38-operator-created@example.test"
        sentinel = "q38-create-sentinel-never-audit"
        try:
            async with factory() as session:
                second_workspace = await session.get(Workspace, case.workspace_ids[1])
                assert second_workspace is not None
                second_workspace.is_active = True
                uuid_selector = uuid.uuid7()
                session.add_all(
                    [
                        Workspace(
                            id=uuid.uuid7(),
                            owner_account_id=case.owner_id,
                            name="UUID-shaped slug",
                            slug=str(uuid_selector),
                        ),
                        Workspace(
                            id=uuid_selector,
                            owner_account_id=case.owner_id,
                            name="UUID selector target",
                            slug="q38-uuid-selector-target",
                        ),
                    ]
                )
                await session.flush()
                await session.commit()

            async with factory() as session:
                membership, account = await create_member(
                    session,
                    workspace_id=case.workspace_ids[1],
                    email=created_email,
                    temporary_password=sentinel,
                    display_name="Operator-created administrator",
                    role="admin",
                    must_change_password=True,
                    authority=LocalOperator(),
                )
                created_account_id = account.id
                assert account.is_system_admin is False
                assert account.must_change_password is True
                assert membership.invited_by_account_id is None
                await session.commit()

            async with factory() as session:
                created_audit = await session.scalar(
                    select(AuditEvent).where(AuditEvent.subject_id == membership.id)
                )
                assert created_audit is not None
                assert created_audit.action == "identity.member_created"
                assert created_audit.actor_account_id is None
                assert created_audit.device_id is None
                assert created_audit.detail["source"] == "local_cli"
                assert sentinel not in json.dumps(created_audit.detail)
                existing = await find_account(session, " Q38-OPERATOR-CREATED@example.test ")
                assert existing.id == created_account_id
                assert (
                    await find_account(session, str(created_account_id))
                ).id == created_account_id
                assert (await resolve_workspace(session, "q38-inactive")).id == case.workspace_ids[
                    1
                ]
                assert (
                    await resolve_workspace(session, str(case.workspace_ids[1]))
                ).id == case.workspace_ids[1]
                with pytest.raises(IdentityManagementError) as ambiguous:
                    await resolve_workspace(session, str(uuid_selector))
                assert ambiguous.value.code == "conflict"
                assert str(ambiguous.value) == "Workspace selector is ambiguous"
                all_accounts = await list_accounts(session)
                assert [info.email.casefold() for info in all_accounts] == sorted(
                    info.email.casefold() for info in all_accounts
                )
                filtered = await list_accounts(session, workspace_id=case.workspace_ids[1])
                target_projection = next(info for info in filtered if info.id == case.account_id)
                assert {item.workspace_id for item in target_projection.memberships} == set(
                    case.workspace_ids
                )
                assert any(not item.active for item in target_projection.memberships)
                assert sentinel not in repr(all_accounts)

            async with factory() as session:
                with pytest.raises(IdentityManagementError) as error:
                    await create_member(
                        session,
                        workspace_id=case.workspace_ids[0],
                        email=created_email,
                        temporary_password="q38-duplicate-password",
                        display_name=None,
                        role="member",
                        must_change_password=True,
                        authority=LocalOperator(),
                    )
                assert error.value.code == "conflict"
                assert str(error.value) == "Account already exists"
                assert (
                    await session.scalar(
                        select(WorkspaceMember.id).where(
                            WorkspaceMember.account_id == created_account_id,
                            WorkspaceMember.workspace_id == case.workspace_ids[0],
                        )
                    )
                    is None
                )
        finally:
            await engine.dispose()
    finally:
        await _truncate_test_data()


@pytest.mark.asyncio
async def test_api_create_and_reset_guards_preserve_state_and_audit(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate_test_data()
    owner_password = "q38 API owner password"
    try:
        owner_id, home_workspace_id, second_workspace_id = await _seed_api_owner(owner_password)
        app = create_app(_settings(tmp_path))
        transport = httpx.ASGITransport(app=app)
        async with app.router.lifespan_context(app):  # noqa: SIM117
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
                owner_csrf = await _login(
                    owner,
                    email="api-owner@example.test",
                    password=owner_password,
                    workspace_slug="api-home",
                )
                target_password = "q38 target initial password"
                target = await owner.post(
                    "/api/v1/identity/members",
                    headers={"X-CSRF-Token": owner_csrf},
                    json={
                        "email": "api-target@example.test",
                        "temporary_password": target_password,
                        "display_name": "API target",
                        "role": "member",
                        "must_change_password": False,
                    },
                )
                assert target.status_code == 201, target.text
                target_member_id = target.json()["id"]
                target_account_id = target.json()["account_id"]

                admin_password = "q38 admin initial password"
                admin = await owner.post(
                    "/api/v1/identity/members",
                    headers={"X-CSRF-Token": owner_csrf},
                    json={
                        "email": "api-admin@example.test",
                        "temporary_password": admin_password,
                        "display_name": "API administrator",
                        "role": "admin",
                        "must_change_password": False,
                    },
                )
                assert admin.status_code == 201, admin.text

                async with httpx.AsyncClient(
                    transport=transport,
                    base_url="http://test",
                ) as second_owner:
                    second_csrf = await _login(
                        second_owner,
                        email="api-owner@example.test",
                        password=owner_password,
                        workspace_slug="api-second",
                    )
                    async with app.state.session_factory() as session:
                        second_audit_before = list(
                            await session.scalars(
                                select(AuditEvent.id).where(
                                    AuditEvent.workspace_id == second_workspace_id,
                                    AuditEvent.action.like("identity.%"),
                                )
                            )
                        )
                    duplicate_password = "q38 duplicate password sentinel"
                    duplicate = await second_owner.post(
                        "/api/v1/identity/members",
                        headers={"X-CSRF-Token": second_csrf},
                        json={
                            "email": "API-TARGET@example.test",
                            "temporary_password": duplicate_password,
                            "display_name": "Must not attach",
                            "role": "member",
                            "must_change_password": True,
                        },
                    )
                    assert duplicate.status_code == 409
                    assert duplicate.json()["detail"] == "Account already exists"
                    assert duplicate_password not in duplicate.text
                    second_members_before_attach = await second_owner.get(
                        "/api/v1/identity/members"
                    )
                    assert second_members_before_attach.status_code == 200
                    assert all(
                        item["account_id"] != target_account_id
                        for item in second_members_before_attach.json()
                    )
                    async with app.state.session_factory() as session:
                        unchanged = await session.get(Account, uuid.UUID(target_account_id))
                        assert unchanged is not None
                        assert unchanged.must_change_password is False
                        target_hash = unchanged.password_hash
                        assert (
                            await session.scalar(
                                select(WorkspaceMember.id).where(
                                    WorkspaceMember.account_id == uuid.UUID(target_account_id),
                                    WorkspaceMember.workspace_id == second_workspace_id,
                                )
                            )
                            is None
                        )
                        second_audit_after = list(
                            await session.scalars(
                                select(AuditEvent.id).where(
                                    AuditEvent.workspace_id == second_workspace_id,
                                    AuditEvent.action.like("identity.%"),
                                )
                            )
                        )
                        assert set(second_audit_after) == set(second_audit_before)

                    attached = await second_owner.post(
                        "/api/v1/identity/members/attach",
                        headers={"X-CSRF-Token": second_csrf},
                        json={"email": "api-target@example.test", "role": "member"},
                    )
                    assert attached.status_code == 201, attached.text

                    async with app.state.session_factory() as session:
                        target_session_ids, target_grant_ids, _ = await _add_sessions_and_grants(
                            session,
                            account_id=uuid.UUID(target_account_id),
                            workspace_ids=(home_workspace_id,),
                            tag="api-guarded-reset",
                        )
                        await session.commit()

                async with httpx.AsyncClient(
                    transport=transport,
                    base_url="http://test",
                ) as administrator:
                    admin_csrf = await _login(
                        administrator,
                        email="api-admin@example.test",
                        password=admin_password,
                        workspace_slug="api-home",
                    )
                    before_audit = await administrator.get("/api/v1/identity/audit")
                    assert before_audit.status_code == 200
                    before_audit_json = before_audit.json()
                    async with app.state.session_factory() as session:
                        before_all_audit_ids = set(
                            await session.scalars(
                                select(AuditEvent.id).where(
                                    AuditEvent.workspace_id.in_(
                                        [home_workspace_id, second_workspace_id]
                                    ),
                                    AuditEvent.action.like("identity.%"),
                                )
                            )
                        )
                        owner_record = await session.get(Account, owner_id)
                        target_record = await session.get(Account, uuid.UUID(target_account_id))
                        assert owner_record is not None and target_record is not None
                        owner_hash = owner_record.password_hash
                        target_hash = target_record.password_hash

                    denied_admin_create = await administrator.post(
                        "/api/v1/identity/members",
                        headers={"X-CSRF-Token": admin_csrf},
                        json={
                            "email": "api-admin-two@example.test",
                            "temporary_password": "q38 denied admin password",
                            "role": "admin",
                            "must_change_password": False,
                        },
                    )
                    assert denied_admin_create.status_code == 403
                    assert (
                        denied_admin_create.json()["detail"]
                        == "Only the owner can create administrators"
                    )

                    member_list = await administrator.get("/api/v1/identity/members")
                    assert member_list.status_code == 200
                    owner_membership = next(
                        item for item in member_list.json() if item["role"] == "owner"
                    )
                    target_membership = next(
                        item for item in member_list.json() if item["id"] == target_member_id
                    )
                    owner_reset = await administrator.post(
                        f"/api/v1/identity/members/{owner_membership['id']}/reset-password",
                        headers={"X-CSRF-Token": admin_csrf},
                        json={"temporary_password": "q38 denied owner password"},
                    )
                    assert owner_reset.status_code == 403
                    assert owner_reset.json()["detail"] == "Owner is immutable"

                    cross_workspace_reset = await administrator.post(
                        f"/api/v1/identity/members/{target_membership['id']}/reset-password",
                        headers={"X-CSRF-Token": admin_csrf},
                        json={"temporary_password": "q38 denied cross workspace"},
                    )
                    assert cross_workspace_reset.status_code == 409
                    assert cross_workspace_reset.json()["detail"] == (
                        "This account belongs to another workspace and must change its own password"
                    )

                    after_audit = await administrator.get("/api/v1/identity/audit")
                    assert after_audit.status_code == 200
                    assert after_audit.json() == before_audit_json
                    assert duplicate_password not in json.dumps(after_audit.json())

                    async with app.state.session_factory() as session:
                        target_account = await session.get(Account, uuid.UUID(target_account_id))
                        owner_account = await session.get(Account, owner_id)
                        assert target_account is not None
                        assert owner_account is not None
                        assert target_account.password_hash == target_hash
                        assert target_account.must_change_password is False
                        assert owner_account.password_hash == owner_hash
                        workspace_memberships = list(
                            await session.scalars(
                                select(WorkspaceMember).where(
                                    WorkspaceMember.account_id == uuid.UUID(target_account_id)
                                )
                            )
                        )
                        assert len(workspace_memberships) == 2
                        target_sessions = list(
                            await session.scalars(
                                select(AuthSession).where(AuthSession.id.in_(target_session_ids))
                            )
                        )
                        target_grants = list(
                            await session.scalars(
                                select(PairingGrant).where(PairingGrant.id.in_(target_grant_ids))
                            )
                        )
                        assert all(item.revoked_at is None for item in target_sessions)
                        assert all(item.revoked_at is None for item in target_grants)
                        audit_rows = list(
                            await session.scalars(
                                select(AuditEvent.id).where(
                                    AuditEvent.workspace_id == home_workspace_id,
                                    AuditEvent.action.like("identity.%"),
                                )
                            )
                        )
                        assert len(audit_rows) == len(before_audit_json)
                        after_all_audit_ids = set(
                            await session.scalars(
                                select(AuditEvent.id).where(
                                    AuditEvent.workspace_id.in_(
                                        [home_workspace_id, second_workspace_id]
                                    ),
                                    AuditEvent.action.like("identity.%"),
                                )
                            )
                        )
                        assert after_all_audit_ids == before_all_audit_ids
                        assert (
                            await session.scalar(
                                select(Account.id).where(
                                    Account.normalized_email == "api-admin-two@example.test"
                                )
                            )
                            is None
                        )
    finally:
        await _truncate_test_data()
