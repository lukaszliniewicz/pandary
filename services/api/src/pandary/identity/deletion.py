"""Empty an account while keeping the identity row its history references."""

from __future__ import annotations

import asyncio
import secrets
import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal

from sqlalchemy import delete, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import (
    Account,
    AccountRecoveryCode,
    AccountSecondFactor,
    AuditEvent,
    AuthenticationThrottle,
    AuthSession,
    Device,
    IntegrationToken,
    NotificationChannel,
    PairingGrant,
    PasswordResetToken,
    PrintAgent,
    PrintAttempt,
    PrintJob,
    ShareLink,
    Workspace,
    WorkspaceMember,
)
from pandary.domain.pairing import lock_pairing_account
from pandary.identity.models import IdentityManagementError
from pandary.identity.ownership import can_become_owner
from pandary.security import hash_password, token_digest

DELETED_ACCOUNT_LABEL = "Deleted account"
DELETED_ACCOUNT_DOMAIN = "account.invalid"
_TERMINAL_PRINT_STATES = frozenset({"printed", "outcome_unknown", "cancelled"})


@dataclass(frozen=True, slots=True)
class DeletionAuthority:
    account_id: uuid.UUID | None
    device_id: uuid.UUID | None
    source: Literal["api", "local_cli"]


class AccountDeletionBlocked(IdentityManagementError):
    """The account still owns at least one workspace."""

    def __init__(self, workspaces: tuple[tuple[uuid.UUID, str], ...]) -> None:
        names = ", ".join(name for _, name in workspaces)
        super().__init__("conflict", f"This account owns workspaces: {names}")
        self.workspaces = workspaces


@dataclass(frozen=True, slots=True)
class OwnedWorkspaceInfo:
    id: uuid.UUID
    name: str
    # How many others could take the workspace over.
    administrators: int


@dataclass(frozen=True, slots=True)
class AccountDeletionPreview:
    owned_workspaces: tuple[OwnedWorkspaceInfo, ...]
    workspaces: tuple[str, ...]
    app_passwords: int
    devices: int


@dataclass(frozen=True, slots=True)
class AccountDeletionResult:
    account: Account
    workspace_ids: tuple[uuid.UUID, ...]
    sessions: int
    app_passwords: int
    devices: int
    pairing_grants: int
    cancelled_print_jobs: int
    uncertain_print_jobs: int


def account_is_deleted(account: Account) -> bool:
    return account.deleted_at is not None


def account_email_label(account: Account) -> str:
    return DELETED_ACCOUNT_LABEL if account_is_deleted(account) else account.email


def account_name_label(account: Account) -> str | None:
    return None if account_is_deleted(account) else account.display_name


async def account_deletion_preview(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
) -> AccountDeletionPreview:
    now = datetime.now(UTC)
    owned_workspaces: list[OwnedWorkspaceInfo] = []
    for workspace in await session.scalars(
        select(Workspace)
        .where(Workspace.owner_account_id == account_id)
        .order_by(Workspace.name, Workspace.id)
    ):
        administrators = list(
            await session.scalars(
                select(Account)
                .join(WorkspaceMember, WorkspaceMember.account_id == Account.id)
                .where(
                    WorkspaceMember.workspace_id == workspace.id,
                    WorkspaceMember.revoked_at.is_(None),
                    WorkspaceMember.role == "admin",
                )
            )
        )
        owned_workspaces.append(
            OwnedWorkspaceInfo(
                id=workspace.id,
                name=workspace.name,
                administrators=sum(
                    1 for administrator in administrators if can_become_owner(administrator)
                ),
            )
        )
    workspace_names = tuple(
        await session.scalars(
            select(Workspace.name)
            .join(WorkspaceMember, WorkspaceMember.workspace_id == Workspace.id)
            .where(WorkspaceMember.account_id == account_id)
            .order_by(Workspace.name, Workspace.id)
        )
    )
    app_passwords = int(
        await session.scalar(
            select(func.count(IntegrationToken.id))
            .join(AuthSession, AuthSession.id == IntegrationToken.session_id)
            .where(
                AuthSession.account_id == account_id,
                AuthSession.revoked_at.is_(None),
                AuthSession.expires_at > now,
            )
        )
        or 0
    )
    devices = int(
        await session.scalar(
            select(func.count(Device.id)).where(
                Device.account_id == account_id,
                Device.revoked_at.is_(None),
            )
        )
        or 0
    )
    return AccountDeletionPreview(
        owned_workspaces=tuple(owned_workspaces),
        workspaces=workspace_names,
        app_passwords=app_passwords,
        devices=devices,
    )


async def _settle_print_jobs(
    session: AsyncSession,
    *,
    device_ids: list[uuid.UUID],
    now: datetime,
) -> tuple[int, int]:
    if not device_ids:
        return 0, 0
    agents = list(
        await session.scalars(
            select(PrintAgent)
            .where(PrintAgent.device_id.in_(device_ids))
            .order_by(PrintAgent.id)
            .with_for_update()
        )
    )
    agent_ids = [agent.id for agent in agents]
    if not agent_ids:
        return 0, 0
    jobs = list(
        await session.scalars(
            select(PrintJob)
            .where(
                PrintJob.target_agent_id.in_(agent_ids),
                PrintJob.state.not_in(_TERMINAL_PRINT_STATES),
            )
            .order_by(PrintJob.id)
            .with_for_update()
        )
    )
    cancelled = 0
    uncertain = 0
    for job in jobs:
        if job.state in {"sending", "awaiting_completion"}:
            job.state = "outcome_unknown"
            job.last_error_code = "print_agent_account_deleted_after_send"
            job.last_error_detail = (
                "The print agent's account was deleted after sending may have begun. "
                "Confirm the physical label before reprinting."
            )
            uncertain += 1
            attempt_state = "outcome_unknown"
        else:
            job.state = "cancelled"
            job.last_error_code = "print_agent_account_deleted"
            job.last_error_detail = (
                "The print agent's account was deleted before label data was sent."
            )
            cancelled += 1
            attempt_state = "failed"
        job.lease_token = None
        job.lease_expires_at = None
        attempt = await session.scalar(
            select(PrintAttempt)
            .where(
                PrintAttempt.job_id == job.id,
                PrintAttempt.finished_at.is_(None),
            )
            .order_by(PrintAttempt.sequence.desc())
            .limit(1)
            .with_for_update()
        )
        if attempt is not None:
            attempt.state = attempt_state
            attempt.finished_at = now
            attempt.error_code = job.last_error_code
            attempt.error_detail = job.last_error_detail
    await session.execute(delete(PrintAgent).where(PrintAgent.id.in_(agent_ids)))
    return cancelled, uncertain


async def delete_account(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
    confirm_email: str,
    authority: DeletionAuthority,
    auth_active_key: str | bytes,
) -> AccountDeletionResult:
    """Empty one account and its private credentials, keeping historical rows."""
    await lock_pairing_account(session, account_id)
    account = await session.scalar(
        select(Account)
        .where(Account.id == account_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if account is None:
        raise IdentityManagementError("not_found", "Account not found")
    if account.deleted_at is not None:
        raise IdentityManagementError("conflict", "Account is already deleted")
    if confirm_email.strip().casefold() != account.email.strip().casefold():
        raise IdentityManagementError("invalid", "Confirmation email does not match")

    now = datetime.now(UTC)
    memberships = list(
        await session.scalars(
            select(WorkspaceMember)
            .where(WorkspaceMember.account_id == account.id)
            .order_by(WorkspaceMember.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    workspace_ids = tuple(sorted({membership.workspace_id for membership in memberships}))
    owned = tuple(
        (workspace.id, workspace.name)
        for workspace in await session.scalars(
            select(Workspace)
            .where(Workspace.owner_account_id == account.id)
            .order_by(Workspace.name, Workspace.id)
        )
    )
    if owned:
        raise AccountDeletionBlocked(owned)

    old_normalized_email = account.normalized_email
    unusable_password = await asyncio.to_thread(hash_password, secrets.token_urlsafe(48))
    placeholder = f"deleted-{account.id}@{DELETED_ACCOUNT_DOMAIN}"
    if (
        await session.scalar(select(Account.id).where(Account.normalized_email == placeholder))
        is not None
    ):
        placeholder = f"deleted-{account.id}-{uuid.uuid4().hex[:8]}@{DELETED_ACCOUNT_DOMAIN}"

    # Refresh locks a session before its device, and a print claim locks an
    # agent before its job, so deletion follows the same order.
    sessions = list(
        await session.scalars(
            select(AuthSession)
            .where(AuthSession.account_id == account.id)
            .order_by(AuthSession.id)
            .with_for_update()
        )
    )
    session_ids = [auth_session.id for auth_session in sessions]
    app_passwords = (
        int(
            await session.scalar(
                select(func.count(IntegrationToken.id)).where(
                    IntegrationToken.session_id.in_(session_ids)
                )
            )
            or 0
        )
        if session_ids
        else 0
    )
    pairing_grants = int(
        await session.scalar(
            select(func.count(PairingGrant.id)).where(PairingGrant.account_id == account.id)
        )
        or 0
    )
    devices = list(
        await session.scalars(
            select(Device)
            .where(Device.account_id == account.id)
            .order_by(Device.id)
            .with_for_update(key_share=True)
        )
    )
    device_ids = [device.id for device in devices]
    cancelled_jobs, uncertain_jobs = await _settle_print_jobs(
        session, device_ids=device_ids, now=now
    )

    # The address and the installation hint are in unique indexes, so changing them
    # takes the full row lock. Audited writes reach the account before the device.
    account.email = placeholder
    account.normalized_email = placeholder
    await session.flush()

    await session.execute(delete(PairingGrant).where(PairingGrant.account_id == account.id))
    await session.execute(
        delete(NotificationChannel).where(NotificationChannel.account_id == account.id)
    )
    await session.execute(
        delete(PasswordResetToken).where(PasswordResetToken.account_id == account.id)
    )
    await session.execute(delete(ShareLink).where(ShareLink.created_by_account_id == account.id))
    if session_ids:
        await session.execute(delete(AuthSession).where(AuthSession.id.in_(session_ids)))
    await session.execute(
        delete(AccountRecoveryCode).where(AccountRecoveryCode.account_id == account.id)
    )
    await session.execute(
        delete(AccountSecondFactor).where(AccountSecondFactor.account_id == account.id)
    )
    if device_ids:
        for device in devices:
            device.revoked_at = device.revoked_at or now
            device.display_name = "Deleted device"
            device.installation_hint = uuid.uuid4()
            device.app_version = None
            device.api_version = None
            device.last_seen_at = None
    if memberships:
        await session.execute(
            delete(WorkspaceMember).where(
                WorkspaceMember.id.in_([membership.id for membership in memberships])
            )
        )

    counter_scopes = [
        token_digest(f"login:{old_normalized_email}", auth_active_key),
        token_digest(f"second-factor:{account.id}", auth_active_key),
        token_digest(f"password-change:{account.id}", auth_active_key),
        token_digest(f"password-reset:{old_normalized_email}", auth_active_key),
    ]
    # Sign-in and reset requests take a counter before the account, so one that is in
    # use now is left to expire instead of being waited for.
    idle_counters = list(
        await session.scalars(
            select(AuthenticationThrottle.id)
            .where(AuthenticationThrottle.scope_key.in_(counter_scopes))
            .with_for_update(skip_locked=True)
        )
    )
    await session.execute(
        delete(AuthenticationThrottle).where(AuthenticationThrottle.id.in_(idle_counters))
    )

    for workspace_id in workspace_ids:
        session.add(
            AuditEvent(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                actor_account_id=authority.account_id,
                device_id=authority.device_id,
                action="identity.account_deleted",
                subject_type="account",
                subject_id=account.id,
                detail={"source": authority.source} if authority.source == "local_cli" else {},
            )
        )

    account.display_name = None
    account.password_hash = unusable_password
    account.is_active = False
    account.is_system_admin = False
    account.must_change_password = False
    account.last_login_at = None
    account.password_changed_at = now
    account.deleted_at = now
    await session.flush()
    return AccountDeletionResult(
        account=account,
        workspace_ids=workspace_ids,
        sessions=len(sessions),
        app_passwords=app_passwords,
        devices=len(devices),
        pairing_grants=pairing_grants,
        cancelled_print_jobs=cancelled_jobs,
        uncertain_print_jobs=uncertain_jobs,
    )
