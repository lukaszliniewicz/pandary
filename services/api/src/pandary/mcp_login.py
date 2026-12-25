"""Argument parser for secure local MCP credential provisioning."""

from __future__ import annotations

import argparse
import asyncio
from pathlib import Path

import httpx

from pandary.mcp_auth.errors import LoginError
from pandary.mcp_auth.login import login, print_result, run_cli
from pandary.mcp_credentials import CredentialBusyError

__all__ = ["login"]


def _expires_in_days(value: str) -> int:
    try:
        days = int(value)
    except ValueError as exc:
        raise argparse.ArgumentTypeError("must be an integer between 1 and 3650") from exc
    if not 1 <= days <= 3650:
        raise argparse.ArgumentTypeError("must be an integer between 1 and 3650")
    return days


def _parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        description="Connect an MCP client using a generated Pandary app password"
    )
    parser.add_argument("--api-url", "--server", dest="api_url", required=True)
    parser.add_argument("--credentials", type=Path)
    parser.add_argument(
        "--token", action="store_true", help="enter an app password privately (the default)"
    )
    parser.add_argument(
        "--browser", action="store_true", help="create a credential through browser approval"
    )
    parser.add_argument(
        "--password", action="store_true", help="use the legacy account password login"
    )
    parser.add_argument("--email", help="account email for legacy password login")
    parser.add_argument("--workspace", help="workspace slug to use or validate")
    parser.add_argument("--name", default="MCP client", help="integration credential name")
    parser.add_argument(
        "--permissions",
        choices=("read-only", "capture", "processing", "organise", "full"),
        default="read-only",
        help=(
            "browser approval scope preset: read-only, capture, processing, "
            "organise (read and catalogue edits) or full (default: read-only)"
        ),
    )
    parser.add_argument(
        "--expires-in-days",
        type=_expires_in_days,
        default=365,
        help="browser approval lifetime (1-3650 days)",
    )
    parser.add_argument(
        "--no-browser",
        action="store_true",
        help="use browser approval with a printed link for SSH/headless use",
    )
    return parser


def main() -> None:
    parser = _parser()
    args = parser.parse_args()
    try:
        result = asyncio.run(run_cli(args))
    except (LoginError, ValueError, RuntimeError, OSError, httpx.HTTPError) as exc:
        message = (
            str(exc)
            if isinstance(exc, (LoginError, CredentialBusyError))
            else "Login could not be completed safely"
        )
        parser.exit(1, f"{message}\n")
    print_result(result, args.api_url)


if __name__ == "__main__":
    main()
