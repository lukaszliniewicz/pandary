"""Workspace-scoped member creation and password recovery services."""

from __future__ import annotations

import asyncio
import uuid

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import Account, AuditEvent, Workspace, WorkspaceMember
from pandary.identity.accounts import reset_locked_password
from pandary.identity.models import (
    AssignableRole,
    IdentityAuthority,
    IdentityManagementError,
    LocalOperator,
    RevocationCounts,
    WorkspaceAdministrator,
    normalize_email,
    validate_password,
)
from pandary.identity.sessions import lock_account
from pandary.security import hash_password


def assert_can_manage(
    authority: WorkspaceAdministrator,
    target_role: str,
    requested_role: str | None,
) -> None:
    """Apply the existing workspace owner and administrator restrictions."""
    if target_role == "owner":
        raise IdentityManagementError("forbidden", "Owner is immutable")
    if authority.role == "admin" and (target_role == "admin" or requested_role == "admin"):
        raise IdentityManagementError("forbidden", "Only the owner can manage administrators")


def _is_normalized_email_unique_violation(error: IntegrityError) -> bool:
    original = error.orig
    constraint_name = getattr(original, "constraint_name", None)
    if constraint_name is None:
        constraint_name = getattr(getattr(original, "diag", None), "constraint_name", None)
    return constraint_name in {
        "uq_accounts_normalized_email",
        "accounts_normalized_email_key",
    }


async def create_member(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    email: str,
    temporary_password: str,
    display_name: str | None,
    role: AssignableRole,
    must_change_password: bool,
    authority: IdentityAuthority,
) -> tuple[WorkspaceMember, Account]:
    """Create one account and its first workspace membership atomically."""
    if isinstance(authority, WorkspaceAdministrator):
        if authority.workspace_id != workspace_id:
            raise IdentityManagementError(
                "forbidden", "Workspace authority does not match the requested workspace"
            )
        if role == "admin" and authority.role != "owner":
            raise IdentityManagementError("forbidden", "Only the owner can create administrators")
    else:
        workspace_active = await session.scalar(
            select(Workspace.is_active).where(Workspace.id == workspace_id)
        )
        if workspace_active is None:
            raise IdentityManagementError("not_found", "Workspace not found")
        if not workspace_active:
            raise IdentityManagementError("conflict", "Workspace is inactive")
    try:
        normalized_email = normalize_email(email)
    except ValueError as error:
        raise IdentityManagementError("invalid", str(error)) from error
    validate_password(temporary_password)
    existing_account_id = await session.scalar(
        select(Account.id).where(Account.normalized_email == normalized_email)
    )
    if existing_account_id is not None:
        raise IdentityManagementError("conflict", "Account already exists")

    account = Account(
        id=uuid.uuid7(),
        email=normalized_email,
        normalized_email=normalized_email,
        display_name=display_name,
        password_hash=await asyncio.to_thread(hash_password, temporary_password),
        is_system_admin=False,
        must_change_password=must_change_password,
    )
    session.add(account)
    try:
        await session.flush()
    except IntegrityError as error:
        if _is_normalized_email_unique_violation(error):
            raise IdentityManagementError("conflict", "Account already exists") from error
        raise

    membership = WorkspaceMember(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        account_id=account.id,
        role=role,
        invited_by_account_id=(
            authority.account_id if isinstance(authority, WorkspaceAdministrator) else None
        ),
    )
    session.add(membership)
    await session.flush()
    detail: dict[str, str] = {"account_id": str(account.id), "role": role}
    if isinstance(authority, LocalOperator):
        detail["source"] = "local_cli"
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            actor_account_id=(
                authority.account_id if isinstance(authority, WorkspaceAdministrator) else None
            ),
            device_id=(
                authority.device_id if isinstance(authority, WorkspaceAdministrator) else None
            ),
            action="identity.member_created",
            subject_type="workspace_member",
            subject_id=membership.id,
            detail=detail,
        )
    )
    await session.flush()
    return membership, account


async def reset_member_password(
    session: AsyncSession,
    *,
    membership_id: uuid.UUID,
    temporary_password: str,
    must_change_password: bool,
    authority: WorkspaceAdministrator,
) -> RevocationCounts:
    """Reset a member's password only when their account is workspace-local."""
    target = await session.execute(
        select(WorkspaceMember.account_id).where(
            WorkspaceMember.id == membership_id,
            WorkspaceMember.workspace_id == authority.workspace_id,
        )
    )
    account_id = target.scalar_one_or_none()
    if account_id is None:
        raise IdentityManagementError("not_found", "Member not found")

    try:
        account = await lock_account(session, account_id)
    except IdentityManagementError as error:
        if error.code == "not_found":
            raise IdentityManagementError("not_found", "Member not found") from error
        raise
    memberships = list(
        await session.scalars(
            select(WorkspaceMember)
            .where(WorkspaceMember.account_id == account.id)
            .order_by(WorkspaceMember.workspace_id, WorkspaceMember.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    membership = next(
        (
            item
            for item in memberships
            if item.id == membership_id and item.workspace_id == authority.workspace_id
        ),
        None,
    )
    if membership is None:
        raise IdentityManagementError("not_found", "Member not found")

    assert_can_manage(authority, membership.role, None)
    if any(
        item.workspace_id != authority.workspace_id and item.revoked_at is None
        for item in memberships
    ):
        raise IdentityManagementError(
            "conflict",
            "This account belongs to another workspace and must change its own password",
        )

    counts = await reset_locked_password(
        session,
        account,
        temporary_password=temporary_password,
        must_change_password=must_change_password,
    )
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=authority.workspace_id,
            actor_account_id=authority.account_id,
            device_id=authority.device_id,
            action="identity.password_reset",
            subject_type="account",
            subject_id=account.id,
            detail={
                "revoked_session_count": counts.sessions,
                "revoked_pairing_grant_count": counts.pairing_grants,
            },
        )
    )
    await session.flush()
    return counts
