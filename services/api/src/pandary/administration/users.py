"""CLI orchestration and explicit public JSON projections for user administration."""

import argparse
from typing import cast

from sqlalchemy.ext.asyncio import AsyncSession

from pandary.config import Settings
from pandary.identity.accounts import (
    AccountChangeResult,
    find_account,
    list_accounts,
    reset_operator_password,
    reset_operator_second_factor,
    resolve_workspace,
    set_operator_account_active,
)
from pandary.identity.deletion import (
    DELETED_ACCOUNT_LABEL,
    AccountDeletionResult,
    DeletionAuthority,
    account_email_label,
    account_is_deleted,
    delete_account,
)
from pandary.identity.members import create_member
from pandary.identity.models import AccountInfo, AssignableRole, LocalOperator


def _account_json(account: AccountInfo) -> dict[str, object]:
    return {
        "id": str(account.id),
        "email": DELETED_ACCOUNT_LABEL if account.deleted else account.email,
        "display_name": None if account.deleted else account.display_name,
        "active": account.active,
        "deleted": account.deleted,
        "system_admin": account.system_admin,
        "must_change_password": account.must_change_password,
        "memberships": [
            {
                "id": str(membership.id),
                "workspace_id": str(membership.workspace_id),
                "workspace_slug": membership.workspace_slug,
                "workspace_name": membership.workspace_name,
                "role": membership.role,
                "active": membership.active,
                "version": membership.version,
            }
            for membership in account.memberships
        ],
    }


def _change_json(result: AccountChangeResult) -> dict[str, object]:
    value: dict[str, object] = {
        "id": str(result.account.id),
        "email": account_email_label(result.account),
        "active": result.account.is_active,
        "deleted": account_is_deleted(result.account),
        "must_change_password": result.account.must_change_password,
        "changed": result.changed,
        "workspace_ids": [str(value) for value in result.workspace_ids],
        "revoked_sessions": result.counts.sessions,
        "revoked_pairing_grants": result.counts.pairing_grants,
    }
    if result.had_second_factor is not None:
        value["had_second_factor"] = result.had_second_factor
    return value


def _deletion_json(result: AccountDeletionResult) -> dict[str, object]:
    return {
        "id": str(result.account.id),
        "email": DELETED_ACCOUNT_LABEL,
        "deleted": True,
        "workspace_ids": [str(workspace_id) for workspace_id in result.workspace_ids],
        "deleted_sessions": result.sessions,
        "deleted_app_passwords": result.app_passwords,
        "deleted_devices": result.devices,
        "deleted_pairing_grants": result.pairing_grants,
        "cancelled_print_jobs": result.cancelled_print_jobs,
        "uncertain_print_jobs": result.uncertain_print_jobs,
    }


async def execute_users(
    session: AsyncSession,
    arguments: argparse.Namespace,
    *,
    password: str | None,
    settings: Settings,
) -> dict[str, object]:
    if arguments.user_command == "list":
        workspace_id = None
        if arguments.workspace is not None:
            workspace = await resolve_workspace(session, arguments.workspace)
            workspace_id = workspace.id
        accounts = await list_accounts(session, workspace_id=workspace_id)
        return {"users": [_account_json(account) for account in accounts]}
    if arguments.user_command == "create":
        assert password is not None
        workspace = await resolve_workspace(session, arguments.workspace)
        membership, account = await create_member(
            session,
            workspace_id=workspace.id,
            email=arguments.email,
            temporary_password=password,
            display_name=arguments.display_name,
            role=cast(AssignableRole, arguments.role),
            must_change_password=True,
            authority=LocalOperator(),
        )
        return {
            "id": str(account.id),
            "email": account.email,
            "active": account.is_active,
            "must_change_password": account.must_change_password,
            "membership_id": str(membership.id),
            "workspace_id": str(workspace.id),
            "workspace_slug": workspace.slug,
            "role": membership.role,
        }
    account = await find_account(session, arguments.account)
    if arguments.user_command == "delete":
        deletion = await delete_account(
            session,
            account_id=account.id,
            confirm_email=arguments.confirm,
            authority=DeletionAuthority(
                account_id=None,
                device_id=None,
                source="local_cli",
            ),
            auth_active_key=settings.auth_active_key,
        )
        return _deletion_json(deletion)
    if arguments.user_command == "reset-password":
        assert password is not None
        result = await reset_operator_password(
            session,
            account_id=account.id,
            temporary_password=password,
            authority=LocalOperator(),
        )
    elif arguments.user_command == "reset-second-factor":
        result = await reset_operator_second_factor(
            session,
            account_id=account.id,
            authority=LocalOperator(),
        )
    else:
        assert arguments.user_command in {"disable", "enable"}
        result = await set_operator_account_active(
            session,
            account_id=account.id,
            active=arguments.user_command == "enable",
            authority=LocalOperator(),
        )
    return _change_json(result)
