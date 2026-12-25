"""Argument parsing for the stable pandary-admin command tree."""

import argparse

from pandary.identity.models import normalize_email


def _positive_int(value: str) -> int:
    parsed = int(value)
    if parsed < 1:
        raise argparse.ArgumentTypeError("must be positive")
    return parsed


def _non_negative_int(value: str) -> int:
    parsed = int(value)
    if parsed < 0:
        raise argparse.ArgumentTypeError("must not be negative")
    return parsed


def _email(value: str) -> str:
    try:
        return normalize_email(value)
    except ValueError as error:
        raise argparse.ArgumentTypeError(str(error)) from error


def _display_name(value: str) -> str:
    if len(value) > 160:
        raise argparse.ArgumentTypeError("display name must be at most 160 characters")
    return value


def _password_input(parser: argparse.ArgumentParser) -> None:
    parser.add_argument(
        "--password-stdin",
        action="store_true",
        help="Read one password line from stdin instead of a hidden, confirmed terminal prompt",
    )


def create_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="pandary-admin",
        description="Local administration using the configured Pandary database; output is JSON.",
    )
    commands = parser.add_subparsers(dest="command", required=True)
    audit = commands.add_parser("audit")
    audit.add_argument(
        "--json", action="store_true", help="Output JSON (the default output is JSON too)"
    )
    vault = commands.add_parser("rotate-vault")
    vault.add_argument("--from", dest="from_key_id", required=True)
    vault.add_argument("--to", dest="to_key_id", required=True)
    auth = commands.add_parser("rotate-auth")
    auth.add_argument("--to", dest="to_key_id", required=True)
    auth.add_argument("--revoke-all-sessions", action="store_true")
    retire = commands.add_parser("retire-vault-key")
    retire.add_argument("--key-id", required=True)
    expire = commands.add_parser("expire-upload-staging")
    expire.add_argument("--limit", type=_positive_int, default=100)
    users = commands.add_parser("users", help="List and manage server accounts")
    user_commands = users.add_subparsers(dest="user_command", required=True)
    listing = user_commands.add_parser("list", help="List accounts and their workspace memberships")
    listing.add_argument(
        "--workspace", help="Select accounts belonging to this workspace UUID or slug"
    )
    create = user_commands.add_parser("create", help="Create an account in an existing workspace")
    create.add_argument("email", type=_email)
    create.add_argument("--workspace", required=True, help="Existing workspace UUID or slug")
    create.add_argument("--role", choices=("member", "admin"), default="member")
    create.add_argument("--display-name", type=_display_name)
    _password_input(create)
    reset = user_commands.add_parser(
        "reset-password", help="Set a temporary password and revoke all account sessions and grants"
    )
    reset.add_argument("account", metavar="EMAIL_OR_ID")
    _password_input(reset)
    reset_second_factor = user_commands.add_parser(
        "reset-second-factor", help="Turn off an account's second factor and remove recovery codes"
    )
    reset_second_factor.add_argument("account", metavar="EMAIL_OR_ID")
    disable = user_commands.add_parser(
        "disable", help="Disable an account across workspaces; workspace owners are protected"
    )
    disable.add_argument("account", metavar="EMAIL_OR_ID")
    enable = user_commands.add_parser(
        "enable", help="Re-enable an account without restoring revoked memberships or sessions"
    )
    enable.add_argument("account", metavar="EMAIL_OR_ID")
    delete = user_commands.add_parser(
        "delete",
        help="Empty an account across workspaces; its history keeps showing 'Deleted account'",
    )
    delete.add_argument("account", metavar="EMAIL_OR_ID")
    delete.add_argument(
        "--confirm",
        required=True,
        metavar="EMAIL",
        help="Repeat the account's current email address exactly",
    )
    erasures = commands.add_parser(
        "erasures", help="Replay the permanent-deletion ledger after a restore"
    )
    erasure_commands = erasures.add_subparsers(dest="erasure_command", required=True)
    apply_ledger = erasure_commands.add_parser(
        "apply", help="Erase every record named by a ledger, live or tombstoned"
    )
    apply_ledger.add_argument("--ledger", required=True, help="Path to ledger.jsonl")
    apply_ledger.add_argument(
        "--expect-entries",
        type=_non_negative_int,
        help="Fail unless the ledger holds exactly this many valid entries",
    )
    apply_ledger.add_argument(
        "--grace-days",
        type=_non_negative_int,
        help="Move every active Trash purge deadline at least this many days ahead",
    )
    erasure_commands.add_parser(
        "finish-pending",
        help="Finish erasures whose file cleanup has not run yet",
    )
    workspaces = commands.add_parser("workspaces", help="Manage workspace ownership")
    workspace_commands = workspaces.add_subparsers(dest="workspace_command", required=True)
    transfer = workspace_commands.add_parser(
        "transfer-ownership",
        help="Hand a workspace to one of its active administrators",
    )
    transfer.add_argument("workspace", metavar="WORKSPACE_SLUG_OR_ID")
    transfer.add_argument("account", metavar="ACCOUNT_EMAIL_OR_ID")
    return parser
