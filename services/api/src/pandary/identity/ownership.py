"""Workspace ownership transfer shared by the HTTP and local operator paths."""

from __future__ import annotations

import uuid
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import Account, AuditEvent, Workspace, WorkspaceMember
from pandary.identity.models import (
    IdentityAuthority,
    IdentityManagementError,
    LocalOperator,
    WorkspaceAdministrator,
)
from pandary.identity.sessions import lock_account_advisories


def owner_refusal(account: Account) -> str | None:
    """The single rule shared by the transfer and the deletion preview."""
    if not account.is_active or account.deleted_at is not None:
        return "The new owner's account is not active"
    if account.must_change_password:
        return "The new owner must change their password first"
    return None


def can_become_owner(account: Account) -> bool:
    return owner_refusal(account) is None


class OwnershipVersionConflict(IdentityManagementError):
    """The target membership changed after the caller read it."""

    def __init__(self, *, expected_version: int, current_version: int) -> None:
        super().__init__("conflict", "This membership changed. Reload it and try again.")
        self.expected_version = expected_version
        self.current_version = current_version


@dataclass(frozen=True, slots=True)
class OwnershipTransfer:
    workspace: Workspace
    previous_owner: WorkspaceMember
    new_owner: WorkspaceMember
    previous_owner_account: Account
    new_owner_account: Account


async def _locked_memberships(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    account_ids: set[uuid.UUID],
) -> dict[uuid.UUID, WorkspaceMember]:
    rows = list(
        await session.scalars(
            select(WorkspaceMember)
            .where(
                WorkspaceMember.workspace_id == workspace_id,
                WorkspaceMember.account_id.in_(sorted(account_ids)),
            )
            .order_by(WorkspaceMember.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
    )
    return {membership.account_id: membership for membership in rows}


async def _locked_accounts(
    session: AsyncSession,
    account_ids: set[uuid.UUID],
) -> dict[uuid.UUID, Account]:
    rows = list(
        await session.scalars(
            select(Account)
            .where(Account.id.in_(sorted(account_ids)))
            .order_by(Account.id)
            .with_for_update(key_share=True)
            .execution_options(populate_existing=True)
        )
    )
    return {account.id: account for account in rows}


async def transfer_workspace_ownership(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    membership_id: uuid.UUID,
    expected_membership_version: int,
    authority: IdentityAuthority,
) -> OwnershipTransfer:
    """Make an active administrator the owner and demote the former owner."""
    target_account_id = await session.scalar(
        select(WorkspaceMember.account_id).where(
            WorkspaceMember.id == membership_id,
            WorkspaceMember.workspace_id == workspace_id,
        )
    )
    if target_account_id is None:
        raise IdentityManagementError("not_found", "Member not found")
    owner_account_id: uuid.UUID | None
    if isinstance(authority, WorkspaceAdministrator):
        owner_account_id = authority.account_id
    else:
        owner_account_id = await session.scalar(
            select(Workspace.owner_account_id).where(Workspace.id == workspace_id)
        )
    if owner_account_id is None:
        raise IdentityManagementError("not_found", "Workspace not found")

    await lock_account_advisories(session, {owner_account_id, target_account_id})

    workspace = await session.scalar(
        select(Workspace)
        .where(Workspace.id == workspace_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if workspace is None:
        raise IdentityManagementError("not_found", "Workspace not found")
    if workspace.owner_account_id != owner_account_id:
        raise IdentityManagementError("conflict", "Workspace ownership changed; try again")

    memberships = await _locked_memberships(
        session,
        workspace_id=workspace.id,
        account_ids={owner_account_id, target_account_id},
    )
    accounts = await _locked_accounts(session, {owner_account_id, target_account_id})
    previous_owner = memberships.get(owner_account_id)
    new_owner = memberships.get(target_account_id)
    previous_owner_account = accounts.get(owner_account_id)
    new_owner_account = accounts.get(target_account_id)
    if previous_owner_account is None or new_owner_account is None:
        raise IdentityManagementError("not_found", "Account not found")
    if (
        previous_owner is None
        or previous_owner.revoked_at is not None
        or previous_owner.role != "owner"
    ):
        raise IdentityManagementError("conflict", "The workspace has no active owner")
    if new_owner is None or new_owner.revoked_at is not None:
        raise IdentityManagementError("not_found", "Member not found")
    if new_owner.id == previous_owner.id:
        raise IdentityManagementError("conflict", "This account already owns the workspace")
    if new_owner.role != "admin":
        raise IdentityManagementError(
            "conflict", "Ownership can only be handed to an active administrator"
        )
    refusal = owner_refusal(new_owner_account)
    if refusal is not None:
        raise IdentityManagementError("conflict", refusal)
    if new_owner.version != expected_membership_version:
        raise OwnershipVersionConflict(
            expected_version=expected_membership_version,
            current_version=new_owner.version,
        )

    now = datetime.now(UTC)
    previous_owner.role = "admin"
    previous_owner.version += 1
    previous_owner.updated_at = now
    # The partial unique index allows one active owner per workspace, so the
    # demotion must reach the database before the promotion.
    await session.flush()
    new_owner.role = "owner"
    new_owner.version += 1
    new_owner.updated_at = now
    workspace.owner_account_id = new_owner_account.id
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=workspace.id,
            actor_account_id=(
                authority.account_id if isinstance(authority, WorkspaceAdministrator) else None
            ),
            device_id=(
                authority.device_id if isinstance(authority, WorkspaceAdministrator) else None
            ),
            action="identity.ownership_transferred",
            subject_type="workspace",
            subject_id=workspace.id,
            detail={
                "previous_owner_account_id": str(previous_owner_account.id),
                "new_owner_account_id": str(new_owner_account.id),
                **({"source": "local_cli"} if isinstance(authority, LocalOperator) else {}),
            },
        )
    )
    await session.flush()
    return OwnershipTransfer(
        workspace=workspace,
        previous_owner=previous_owner,
        new_owner=new_owner,
        previous_owner_account=previous_owner_account,
        new_owner_account=new_owner_account,
    )
