"""Token import, compatible password login, and CLI orchestration."""

from __future__ import annotations

import shlex
import uuid
from pathlib import Path
from typing import Any

import httpx

from pandary.mcp_auth.browser import browser_login
from pandary.mcp_auth.client import (
    _http_failure,
    _private_prompt,
    _safe_response_json,
    _validate_integration_token,
)
from pandary.mcp_auth.configuration import (
    _api_base,
    _ensure_parent,
    default_credentials_path,
    expand_user_path,
)
from pandary.mcp_auth.errors import LoginError, LoginResult
from pandary.mcp_auth.models import validate_integration_token
from pandary.mcp_credentials import CredentialProvisioner, _validate_tokens

_SCOPE_PRESETS = {
    "read-only": ("catalogue:read",),
    "capture": ("catalogue:read", "capture:write"),
    "processing": ("catalogue:read", "processing:run", "review:write"),
    "organise": ("catalogue:read", "catalogue:write"),
    "full": (
        "catalogue:read",
        "capture:write",
        "processing:run",
        "review:write",
        "catalogue:write",
    ),
}


async def import_token(
    api_url: str,
    path: Path,
    workspace: str | None,
    *,
    token: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> LoginResult:
    base = _api_base(api_url)
    try:
        with CredentialProvisioner(path, base) as writer:
            supplied_token = token
            if supplied_token is None:
                supplied_token = await _private_prompt("Pandary app password: ")
            try:
                validate_integration_token(supplied_token)
            except ValueError as exc:
                raise LoginError("App password has an invalid format") from exc
            owns_client = client is None
            http = client or httpx.AsyncClient(timeout=30.0, follow_redirects=False)
            try:
                (
                    credential,
                    account,
                    _workspace_id,
                    workspace_slug,
                    _session_expiry,
                ) = await _validate_integration_token(
                    http, base, supplied_token, workspace=workspace
                )
            finally:
                if owns_client:
                    await http.aclose()
            writer.save_integration(supplied_token, credential)
            return LoginResult(writer.path, account, workspace_slug, credential.expires_at)
    except httpx.RequestError:
        raise LoginError(
            "Could not validate the app password; check the server connection and retry"
        ) from None
    except (OSError, RuntimeError) as exc:
        if isinstance(exc, LoginError):
            raise
        raise LoginError(str(exc)) from None


async def login(
    api_url: str,
    path: Path,
    email: str,
    workspace: str | None,
    *,
    password: str | None = None,
    client: httpx.AsyncClient | None = None,
) -> LoginResult:
    """Compatibility password login used by the original MCP CLI API."""

    base = _api_base(api_url)
    if not email or email != email.strip():
        raise LoginError("A valid account email is required")
    path = expand_user_path(path)
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with CredentialProvisioner(path, base) as writer:
        entered_password = password
        if entered_password is None:
            entered_password = await _private_prompt("Pandary password: ")
        owns_client = client is None
        http = client or httpx.AsyncClient(timeout=30.0, follow_redirects=False)
        try:
            response = await http.post(
                f"{base}/auth/login",
                json={
                    "email": email,
                    "password": entered_password,
                    "workspace_slug": workspace,
                    "client_kind": "mobile",
                    "device": {
                        "id": str(uuid.uuid4()),
                        "display_name": "MCP harness",
                        "platform": "other",
                    },
                },
                follow_redirects=False,
            )
        except httpx.RequestError as exc:
            raise LoginError("Pandary login could not connect to the server") from exc
        finally:
            if owns_client:
                await http.aclose()
        if response.status_code != 200:
            if response.status_code == 403:
                try:
                    failure = response.json()
                except ValueError:
                    failure = None
                detail = failure.get("detail") if isinstance(failure, dict) else None
                if isinstance(detail, dict) and detail.get("code") == "second_factor_required":
                    raise LoginError(
                        "This account requires a code from an authenticator app. "
                        "Use an app password to connect MCP."
                    )
            raise _http_failure("password login", response.status_code)
        value = _safe_response_json(response)
        account = value.get("account")
        workspace_value = value.get("workspace")
        if isinstance(account, dict) and account.get("must_change_password") is True:
            raise LoginError("Change your password in Pandary before connecting MCP")
        try:
            access, refresh = _validate_tokens(
                value.get("access_token"), value.get("refresh_token")
            )
        except ValueError as exc:
            raise LoginError("Pandary did not return a renewable session") from exc
        writer.save_legacy(access, refresh)
        account_label = account.get("email") if isinstance(account, dict) else email
        workspace_label = (
            workspace_value.get("slug")
            if isinstance(workspace_value, dict)
            else (workspace or "unknown")
        )
        expires_at = value.get("expires_at")
        return LoginResult(
            writer.path,
            account_label if isinstance(account_label, str) else email,
            workspace_label if isinstance(workspace_label, str) else "unknown",
            expires_at if isinstance(expires_at, str) else "unknown",
        )


def _result_message(result: LoginResult, api_url: str) -> str:
    return "\n".join(
        [
            f"Credentials saved: {result.path}",
            f"Account: {result.account}",
            f"Workspace: {result.workspace}",
            f"Expires: {result.expires_at}",
            "Example MCP environment:",
            f"export PANDARY_MCP_API_URL={shlex.quote(api_url)}",
            f"export PANDARY_MCP_CREDENTIALS={shlex.quote(str(result.path))}",
        ]
    )


async def run_cli(args: Any) -> LoginResult:
    use_browser = bool(getattr(args, "browser", False) or args.no_browser)
    email = args.email
    use_password = bool(args.password or email is not None)
    if (args.token and (use_password or use_browser)) or (use_password and use_browser):
        raise LoginError(
            "Choose one login method: app password, account password or browser approval"
        )
    if args.password and email is None:
        raise LoginError("--password requires --email")
    if email is not None and (not isinstance(email, str) or not email):
        raise LoginError("--password requires --email")

    base = _api_base(args.api_url)
    if args.credentials is None:
        path = default_credentials_path(base, args.workspace, args.name)
        _ensure_parent(path, private=True)
    else:
        path = expand_user_path(args.credentials)
        _ensure_parent(path, private=False)
    if email is not None:
        return await login(base, path, email, args.workspace)
    if use_browser:
        return await browser_login(
            base,
            path,
            name=args.name,
            workspace=args.workspace,
            scopes=_SCOPE_PRESETS[args.permissions],
            expires_in_days=args.expires_in_days,
            no_browser=args.no_browser,
        )
    return await import_token(base, path, args.workspace)


def print_result(result: LoginResult, api_url: str) -> None:
    print(_result_message(result, _api_base(api_url)))
