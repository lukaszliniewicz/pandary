"""Account locking and session or pairing capability revocation."""

from __future__ import annotations

from collections.abc import Iterable
from datetime import UTC, datetime
from uuid import UUID

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import Account, AuthSession, Device, PairingGrant, WorkspaceMember
from pandary.domain.pairing import lock_pairing_account
from pandary.identity.models import IdentityManagementError


async def lock_account_advisories(
    session: AsyncSession,
    account_ids: Iterable[UUID],
) -> None:
    """Take the shared account locks in id order so multi-account actions cannot cycle."""
    for account_id in sorted(set(account_ids)):
        await lock_pairing_account(session, account_id)


async def lock_account(session: AsyncSession, account_id: UUID) -> Account:
    """Take the shared pairing advisory lock, then refresh and lock the account."""
    await lock_pairing_account(session, account_id)
    account = await session.scalar(
        select(Account)
        .where(Account.id == account_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if account is None:
        raise IdentityManagementError("not_found", "Account not found")
    return account


async def lock_active_session(
    session: AsyncSession,
    *,
    account_id: UUID,
    workspace_id: UUID,
    session_id: UUID,
) -> tuple[Account, AuthSession, WorkspaceMember]:
    """Revalidate an authenticated session after serializing account transitions.

    Use before creating another session or workspace from an earlier principal.
    Authentication dependencies may have completed before an operator change.
    """
    try:
        account = await lock_account(session, account_id)
    except IdentityManagementError as error:
        raise IdentityManagementError("unauthorized", "Invalid session") from error
    membership = await session.scalar(
        select(WorkspaceMember)
        .where(
            WorkspaceMember.account_id == account_id,
            WorkspaceMember.workspace_id == workspace_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    auth_session = await session.scalar(
        select(AuthSession)
        .where(
            AuthSession.id == session_id,
            AuthSession.account_id == account_id,
            AuthSession.workspace_id == workspace_id,
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if (
        not account.is_active
        or membership is None
        or membership.revoked_at is not None
        or auth_session is None
        or auth_session.revoked_at is not None
        or auth_session.expires_at <= datetime.now(UTC)
    ):
        raise IdentityManagementError("unauthorized", "Invalid session")
    if auth_session.device_id is not None:
        device = await session.scalar(
            select(Device)
            .where(
                Device.id == auth_session.device_id,
                Device.account_id == account_id,
                Device.workspace_id == workspace_id,
            )
            .execution_options(populate_existing=True)
        )
        if device is None or device.revoked_at is not None:
            raise IdentityManagementError("unauthorized", "Invalid session")
    return account, auth_session, membership


async def revoke_account_sessions(
    session: AsyncSession,
    *,
    workspace_id: UUID | None,
    account_id: UUID,
    now: datetime,
    device_id: UUID | None = None,
) -> int:
    """Revoke active sessions, preserving the former API helper semantics."""
    statement = select(AuthSession).where(
        AuthSession.account_id == account_id,
        AuthSession.revoked_at.is_(None),
    )
    if workspace_id is not None:
        statement = statement.where(AuthSession.workspace_id == workspace_id)
    if device_id is not None:
        statement = statement.where(AuthSession.device_id == device_id)
    sessions = list(await session.scalars(statement))
    for auth_session in sessions:
        auth_session.revoked_at = now
    return len(sessions)


async def revoke_account_pairing_grants(
    session: AsyncSession,
    *,
    account_id: UUID,
    now: datetime,
) -> int:
    """Lock and revoke all unconsumed, unrevoked pairing grants for an account."""
    grants = list(
        await session.scalars(
            select(PairingGrant)
            .where(
                PairingGrant.account_id == account_id,
                PairingGrant.consumed_at.is_(None),
                PairingGrant.revoked_at.is_(None),
            )
            .with_for_update()
        )
    )
    for grant in grants:
        grant.revoked_at = now
    return len(grants)
