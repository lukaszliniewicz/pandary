"""Safe HTTP response parsing and integration-token validation."""

from __future__ import annotations

import asyncio
import uuid
from datetime import UTC, datetime
from typing import Any

import httpx

from pandary.mcp_auth.errors import LoginError, LoginHttpError
from pandary.mcp_auth.models import (
    IntegrationCredentialView,
    parse_timestamp,
)


async def _private_prompt(prompt: str) -> str:
    import getpass
    import warnings

    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", getpass.GetPassWarning)
            return await asyncio.to_thread(getpass.getpass, prompt)
    except getpass.GetPassWarning:
        raise LoginError("Credential entry needs a secure interactive terminal") from None
    except EOFError as exc:
        raise LoginError("Credential entry needs an interactive terminal") from exc


def utcnow() -> datetime:
    return datetime.now(UTC)


def _safe_label(value: object, field: str, maximum: int) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or len(value) > maximum
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise LoginError(f"Pandary returned invalid {field} metadata")
    return value


def _safe_response_json(response: httpx.Response) -> dict[str, Any]:
    try:
        value: object = response.json()
    except ValueError as exc:
        raise LoginError("Pandary returned an invalid response") from exc
    if not isinstance(value, dict) or not all(isinstance(key, str) for key in value):
        raise LoginError("Pandary returned an invalid response")
    return value


def _http_failure(action: str, status: int) -> LoginHttpError:
    return LoginHttpError(action, status)


def _session_metadata(
    value: dict[str, Any], requested_workspace: str | None
) -> tuple[str, str, str, str]:
    required = {
        "account_id",
        "workspace_id",
        "session_id",
        "device_id",
        "role",
        "client_kind",
        "expires_at",
        "account",
        "workspace",
    }
    if not required <= set(value):
        raise LoginError("Pandary returned invalid session metadata")
    account = value["account"]
    workspace = value["workspace"]
    if not isinstance(account, dict) or not isinstance(workspace, dict):
        raise LoginError("Pandary returned invalid session metadata")
    email_value = account.get("email")
    workspace_id = workspace.get("id")
    workspace_slug_value = workspace.get("slug")
    workspace_name_value = workspace.get("name")
    account_id = account.get("id")
    email = _safe_label(email_value, "account", 320)
    workspace_slug = _safe_label(workspace_slug_value, "workspace", 80)
    _safe_label(workspace_name_value, "workspace", 200)
    if (
        value.get("client_kind") != "integration"
        or account.get("must_change_password") is not False
        or not isinstance(workspace_id, str)
        or not isinstance(account_id, str)
        or value.get("account_id") != account_id
        or value.get("workspace_id") != workspace_id
        or value.get("role") not in {"owner", "admin", "member"}
    ):
        raise LoginError("Token is not a ready integration credential")
    try:
        identifiers = (value.get("account_id"), value.get("workspace_id"), value.get("session_id"))
        for identifier in identifiers:
            if not isinstance(identifier, str):
                raise ValueError
            uuid.UUID(identifier)
        expires_at = value.get("expires_at")
        if not isinstance(expires_at, str) or parse_timestamp(expires_at, "expires_at") <= utcnow():
            raise ValueError
    except ValueError as exc:
        raise LoginError("Token is expired or has invalid session metadata") from exc
    if requested_workspace is not None and requested_workspace != workspace_slug:
        raise LoginError("Token belongs to a different workspace")
    return email, workspace_id, workspace_slug, expires_at


async def _validate_integration_token(
    client: httpx.AsyncClient,
    api_url: str,
    token: str,
    *,
    workspace: str | None,
    expected_credential: IntegrationCredentialView | None = None,
) -> tuple[IntegrationCredentialView, str, str, str, str]:
    headers = {"Authorization": f"Bearer {token}"}
    response = await client.get(f"{api_url}/auth/me", headers=headers, follow_redirects=False)
    if response.status_code != 200:
        raise _http_failure("integration token validation", response.status_code)
    account, workspace_id, workspace_slug, session_expiry = _session_metadata(
        _safe_response_json(response), workspace
    )
    current = await client.get(
        f"{api_url}/integrations/current", headers=headers, follow_redirects=False
    )
    if current.status_code != 200:
        raise _http_failure("integration credential lookup", current.status_code)
    try:
        credential = IntegrationCredentialView.parse(_safe_response_json(current))
    except ValueError as exc:
        raise LoginError("Pandary returned invalid integration credential metadata") from exc
    if (
        credential.revoked_at is not None
        or parse_timestamp(credential.expires_at, "expires_at") <= utcnow()
    ):
        raise LoginError("Integration credential is revoked or expired")
    if credential.workspace_id != workspace_id or credential.workspace_slug != workspace_slug:
        raise LoginError("Token and integration credential belong to different workspaces")
    if expected_credential is not None and credential.id != expected_credential.id:
        raise LoginError("Approved credential metadata did not match the active credential")
    if expected_credential is not None and (
        credential.name != expected_credential.name
        or set(credential.scopes) != set(expected_credential.scopes)
        or credential.workspace_id != expected_credential.workspace_id
    ):
        raise LoginError("Approved credential metadata did not match the active credential")
    return credential, account, workspace_id, workspace_slug, session_expiry
