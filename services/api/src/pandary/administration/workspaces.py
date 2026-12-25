"""CLI orchestration and JSON projection for workspace administration."""

import argparse

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import WorkspaceMember
from pandary.identity.accounts import find_account, resolve_workspace
from pandary.identity.models import IdentityManagementError, LocalOperator
from pandary.identity.ownership import transfer_workspace_ownership


def _membership_json(membership: WorkspaceMember, account_email: str) -> dict[str, object]:
    return {
        "membership_id": str(membership.id),
        "account_id": str(membership.account_id),
        "account_email": account_email,
        "role": membership.role,
        "version": membership.version,
    }


async def execute_workspaces(
    session: AsyncSession, arguments: argparse.Namespace
) -> dict[str, object]:
    assert arguments.workspace_command == "transfer-ownership"
    workspace = await resolve_workspace(session, arguments.workspace)
    account = await find_account(session, arguments.account)
    membership = await session.scalar(
        select(WorkspaceMember).where(
            WorkspaceMember.workspace_id == workspace.id,
            WorkspaceMember.account_id == account.id,
        )
    )
    if membership is None:
        raise IdentityManagementError("not_found", "Member not found")
    transfer = await transfer_workspace_ownership(
        session,
        workspace_id=workspace.id,
        membership_id=membership.id,
        expected_membership_version=membership.version,
        authority=LocalOperator(),
    )
    return {
        "workspace": {
            "id": str(transfer.workspace.id),
            "slug": transfer.workspace.slug,
            "name": transfer.workspace.name,
        },
        "previous_owner": _membership_json(
            transfer.previous_owner, transfer.previous_owner_account.email
        ),
        "new_owner": _membership_json(transfer.new_owner, transfer.new_owner_account.email),
    }
