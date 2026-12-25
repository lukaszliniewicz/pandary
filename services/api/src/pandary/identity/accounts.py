"""Account lookup, read projections, and account-wide operator changes."""

from __future__ import annotations

import asyncio
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import cast
from uuid import UUID

from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import (
    Account,
    AccountRecoveryCode,
    AccountSecondFactor,
    AuditEvent,
    PasswordResetToken,
    Workspace,
    WorkspaceMember,
)
from pandary.identity.models import (
    AccountInfo,
    IdentityAuthority,
    IdentityManagementError,
    LocalOperator,
    MembershipInfo,
    MembershipRole,
    RevocationCounts,
    normalize_email,
    validate_password,
)
from pandary.identity.sessions import (
    lock_account,
    revoke_account_pairing_grants,
    revoke_account_sessions,
)
from pandary.security import hash_password


@dataclass(frozen=True, slots=True)
class AccountChangeResult:
    account: Account
    counts: RevocationCounts
    changed: bool
    workspace_ids: tuple[UUID, ...]
    had_second_factor: bool | None = None


async def find_account(session: AsyncSession, selector: str) -> Account:
    """Resolve an account UUID or exact normalized email address."""
    try:
        account_id = UUID(selector)
    except ValueError:
        try:
            normalized_email = normalize_email(selector)
        except ValueError as error:
            raise IdentityManagementError("not_found", "Account not found") from error
        accounts = list(
            await session.scalars(
                select(Account).where(Account.normalized_email == normalized_email).limit(2)
            )
        )
    else:
        accounts = list(
            await session.scalars(select(Account).where(Account.id == account_id).limit(2))
        )

    if not accounts:
        raise IdentityManagementError("not_found", "Account not found")
    if len(accounts) != 1:
        raise IdentityManagementError("conflict", "Account selector is ambiguous")
    return accounts[0]


async def resolve_workspace(session: AsyncSession, selector: str) -> Workspace:
    """Resolve a workspace UUID or exact slug without exposing database details."""
    try:
        workspace_id = UUID(selector)
    except ValueError:
        workspace_by_id = None
    else:
        workspace_by_id = await session.scalar(
            select(Workspace).where(Workspace.id == workspace_id)
        )
    workspace_by_slug = await session.scalar(select(Workspace).where(Workspace.slug == selector))
    if (
        workspace_by_id is not None
        and workspace_by_slug is not None
        and workspace_by_id.id != workspace_by_slug.id
    ):
        raise IdentityManagementError("conflict", "Workspace selector is ambiguous")
    workspace = workspace_by_id if workspace_by_id is not None else workspace_by_slug
    if workspace is None:
        raise IdentityManagementError("not_found", "Workspace not found")
    return workspace


async def list_accounts(
    session: AsyncSession,
    *,
    workspace_id: UUID | None = None,
) -> list[AccountInfo]:
    """List accounts in normalized-email order with all membership records."""
    account_query = select(Account).order_by(Account.normalized_email, Account.id)
    if workspace_id is not None:
        account_query = account_query.where(
            Account.id.in_(
                select(WorkspaceMember.account_id).where(
                    WorkspaceMember.workspace_id == workspace_id
                )
            )
        )
    accounts = list(await session.scalars(account_query))
    if not accounts:
        return []

    account_ids = [account.id for account in accounts]
    rows = await session.execute(
        select(Account, WorkspaceMember, Workspace)
        .join(WorkspaceMember, WorkspaceMember.account_id == Account.id)
        .join(Workspace, Workspace.id == WorkspaceMember.workspace_id)
        .where(Account.id.in_(account_ids))
        .order_by(Account.normalized_email, Workspace.slug, Workspace.id)
    )
    memberships_by_account: dict[UUID, list[MembershipInfo]] = {
        account.id: [] for account in accounts
    }
    for account, membership, workspace in rows.all():
        memberships_by_account[account.id].append(
            MembershipInfo(
                id=membership.id,
                workspace_id=workspace.id,
                workspace_slug=workspace.slug,
                workspace_name=workspace.name,
                role=cast(MembershipRole, membership.role),
                active=membership.revoked_at is None and account.is_active,
                version=membership.version,
            )
        )
    return [
        AccountInfo(
            id=account.id,
            email=account.email,
            display_name=account.display_name,
            active=account.is_active,
            system_admin=account.is_system_admin,
            must_change_password=account.must_change_password,
            memberships=tuple(memberships_by_account[account.id]),
            deleted=account.deleted_at is not None,
        )
        for account in accounts
    ]


async def reset_locked_password(
    session: AsyncSession,
    account: Account,
    *,
    temporary_password: str,
    must_change_password: bool,
) -> RevocationCounts:
    """Reset password state and revoke all account sessions and open grants.

    The caller must already own the account advisory lock and row lock.
    """
    validate_password(temporary_password)
    now = datetime.now(UTC)
    account.password_hash = await asyncio.to_thread(hash_password, temporary_password)
    account.password_changed_at = now
    account.must_change_password = must_change_password
    await session.execute(
        delete(PasswordResetToken).where(PasswordResetToken.account_id == account.id)
    )
    revoked_pairing_grants = await revoke_account_pairing_grants(
        session,
        account_id=account.id,
        now=now,
    )
    revoked_sessions = await revoke_account_sessions(
        session,
        workspace_id=None,
        account_id=account.id,
        now=now,
    )
    return RevocationCounts(
        sessions=revoked_sessions,
        pairing_grants=revoked_pairing_grants,
    )


async def _lock_operator_target(
    session: AsyncSession,
    *,
    account_id: UUID,
    authority: IdentityAuthority,
) -> tuple[Account, tuple[UUID, ...]]:
    if not isinstance(authority, LocalOperator):
        raise IdentityManagementError("forbidden", "Local operator authority is required")
    account = await lock_account(session, account_id)
    if account.deleted_at is not None:
        raise IdentityManagementError("conflict", "Account is deleted")
    memberships = list(
        await session.scalars(
            select(WorkspaceMember)
            .where(WorkspaceMember.account_id == account.id)
            .order_by(WorkspaceMember.workspace_id, WorkspaceMember.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    workspace_ids = tuple(sorted({membership.workspace_id for membership in memberships}))
    if not workspace_ids:
        raise IdentityManagementError(
            "conflict", "Account has no workspace memberships for operator audit"
        )
    return account, workspace_ids


def _operator_audits(
    session: AsyncSession,
    *,
    account_id: UUID,
    workspace_ids: tuple[UUID, ...],
    action: str,
    detail: dict[str, int | str | bool],
) -> None:
    for workspace_id in workspace_ids:
        session.add(
            AuditEvent(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                actor_account_id=None,
                device_id=None,
                action=action,
                subject_type="account",
                subject_id=account_id,
                detail={"source": "local_cli", **detail},
            )
        )


async def reset_operator_password(
    session: AsyncSession,
    *,
    account_id: UUID,
    temporary_password: str,
    must_change_password: bool = True,
    authority: LocalOperator,
) -> AccountChangeResult:
    account, workspace_ids = await _lock_operator_target(
        session,
        account_id=account_id,
        authority=authority,
    )
    counts = await reset_locked_password(
        session,
        account,
        temporary_password=temporary_password,
        must_change_password=must_change_password,
    )
    active_workspace_ids = tuple(
        sorted(
            set(
                await session.scalars(
                    select(WorkspaceMember.workspace_id).where(
                        WorkspaceMember.account_id == account.id,
                        WorkspaceMember.revoked_at.is_(None),
                    )
                )
            )
        )
    )
    _operator_audits(
        session,
        account_id=account.id,
        workspace_ids=active_workspace_ids or workspace_ids,
        action="identity.password_reset",
        detail={
            "revoked_session_count": counts.sessions,
            "revoked_pairing_grant_count": counts.pairing_grants,
        },
    )
    await session.flush()
    return AccountChangeResult(
        account=account,
        counts=counts,
        changed=True,
        workspace_ids=workspace_ids,
    )


async def reset_operator_second_factor(
    session: AsyncSession,
    *,
    account_id: UUID,
    authority: LocalOperator,
) -> AccountChangeResult:
    account, workspace_ids = await _lock_operator_target(
        session,
        account_id=account_id,
        authority=authority,
    )
    factor = await session.scalar(
        select(AccountSecondFactor)
        .where(AccountSecondFactor.account_id == account.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    deleted_code_ids = list(
        await session.scalars(
            select(AccountRecoveryCode.id).where(AccountRecoveryCode.account_id == account.id)
        )
    )
    if deleted_code_ids:
        await session.execute(
            delete(AccountRecoveryCode).where(AccountRecoveryCode.id.in_(deleted_code_ids))
        )
    had_second_factor = factor is not None and factor.confirmed_at is not None
    removed_code_count = len(deleted_code_ids)
    changed = factor is not None or removed_code_count > 0
    if factor is not None:
        await session.delete(factor)
    if changed:
        _operator_audits(
            session,
            account_id=account.id,
            workspace_ids=workspace_ids,
            action="identity.second_factor_disabled",
            detail={
                "had_second_factor": had_second_factor,
                "removed_recovery_code_count": removed_code_count,
            },
        )
    await session.flush()
    return AccountChangeResult(
        account=account,
        counts=RevocationCounts(sessions=0, pairing_grants=0),
        changed=changed,
        workspace_ids=workspace_ids,
        had_second_factor=had_second_factor,
    )


async def set_operator_account_active(
    session: AsyncSession,
    *,
    account_id: UUID,
    active: bool,
    authority: LocalOperator,
) -> AccountChangeResult:
    account, workspace_ids = await _lock_operator_target(
        session,
        account_id=account_id,
        authority=authority,
    )
    if not active:
        owner_workspace_id = await session.scalar(
            select(Workspace.id).where(Workspace.owner_account_id == account.id).limit(1)
        )
        if owner_workspace_id is not None:
            raise IdentityManagementError("forbidden", "Workspace owners cannot be disabled")

    if account.is_active == active:
        return AccountChangeResult(
            account=account,
            counts=RevocationCounts(sessions=0, pairing_grants=0),
            changed=False,
            workspace_ids=workspace_ids,
        )

    account.is_active = active
    if active:
        counts = RevocationCounts(sessions=0, pairing_grants=0)
        action = "identity.account_enabled"
    else:
        now = datetime.now(UTC)
        await session.execute(
            delete(PasswordResetToken).where(PasswordResetToken.account_id == account.id)
        )
        revoked_pairing_grants = await revoke_account_pairing_grants(
            session,
            account_id=account.id,
            now=now,
        )
        revoked_sessions = await revoke_account_sessions(
            session,
            workspace_id=None,
            account_id=account.id,
            now=now,
        )
        counts = RevocationCounts(
            sessions=revoked_sessions,
            pairing_grants=revoked_pairing_grants,
        )
        action = "identity.account_disabled"

    _operator_audits(
        session,
        account_id=account.id,
        workspace_ids=workspace_ids,
        action=action,
        detail={
            "revoked_session_count": counts.sessions,
            "revoked_pairing_grant_count": counts.pairing_grants,
        },
    )
    await session.flush()
    return AccountChangeResult(
        account=account,
        counts=counts,
        changed=True,
        workspace_ids=workspace_ids,
    )
