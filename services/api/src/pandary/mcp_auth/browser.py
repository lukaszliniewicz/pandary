"""Same-origin browser authorization enrollment and recovery."""

from __future__ import annotations

import asyncio
import re
import sys
import time
import webbrowser
from contextlib import suppress
from pathlib import Path
from typing import Any
from urllib.parse import parse_qs, urlsplit

import httpx

from pandary.mcp_auth.client import (
    _http_failure,
    _safe_response_json,
    _validate_integration_token,
    utcnow,
)
from pandary.mcp_auth.configuration import _api_base, _origin
from pandary.mcp_auth.errors import LoginError, LoginHttpError, LoginResult
from pandary.mcp_auth.models import (
    ALLOWED_SCOPES,
    USER_CODE_RE,
    IntegrationCredentialView,
    PendingAuthorization,
    parse_timestamp,
    validate_integration_token,
)
from pandary.mcp_auth.storage import pending_path, read_pending, remove_pending, write_pending
from pandary.mcp_credentials import CredentialProvisioner

_SLUG_RE = re.compile(r"^[a-z0-9](?:[a-z0-9-]{0,78}[a-z0-9])?$")


def _validate_verification_urls(
    api_url: str, verification_uri: object, complete_uri: object, user_code: str
) -> str:
    if not isinstance(verification_uri, str) or not isinstance(complete_uri, str):
        raise LoginError("Pandary returned an invalid approval link")
    base = urlsplit(_api_base(api_url))
    expected_origin = _origin(api_url)

    def checked_origin(value: str) -> tuple[str, str]:
        parsed = urlsplit(value)
        if (
            parsed.username is not None
            or parsed.password is not None
            or parsed.fragment
            or not parsed.hostname
        ):
            raise LoginError("Pandary returned an unsafe approval link")
        return _origin(f"{parsed.scheme}://{parsed.netloc}"), parsed.path

    try:
        plain_origin, plain_path = checked_origin(verification_uri)
        full_origin, full_path = checked_origin(complete_uri)
    except (ValueError, LoginError) as exc:
        raise LoginError("Pandary returned an unsafe approval link") from exc
    if (
        plain_origin != expected_origin
        or full_origin != expected_origin
        or plain_path != "/account/integrations/approve"
        or full_path != plain_path
        or urlsplit(verification_uri).query
    ):
        raise LoginError("Pandary returned an unsafe approval link")
    query = parse_qs(urlsplit(complete_uri).query, strict_parsing=True)
    if query != {"code": [user_code]} or base.scheme not in {"http", "https"}:
        raise LoginError("Pandary returned an invalid approval link")
    return complete_uri


def _pending_from_create(
    api_url: str,
    value: dict[str, Any],
    *,
    name: str,
    scopes: tuple[str, ...],
    workspace: str | None,
) -> PendingAuthorization:
    expected = {
        "device_code",
        "user_code",
        "verification_uri",
        "verification_uri_complete",
        "expires_at",
        "interval",
    }
    if set(value) != expected:
        raise LoginError("Pandary returned an invalid authorization response")
    try:
        device_code = validate_integration_token(value["device_code"])
        user_code = value["user_code"]
        if not isinstance(user_code, str) or not USER_CODE_RE.fullmatch(user_code):
            raise ValueError("invalid user code")
        verification = _validate_verification_urls(
            api_url,
            value["verification_uri"],
            value["verification_uri_complete"],
            user_code,
        )
        expires_at = value["expires_at"]
        if not isinstance(expires_at, str):
            raise ValueError("invalid expiration")
        expiration = parse_timestamp(expires_at, "expires_at")
        interval = value["interval"]
        if not isinstance(interval, int) or isinstance(interval, bool) or interval != 3:
            raise ValueError("invalid interval")
        remaining = (expiration - utcnow()).total_seconds()
        if remaining <= 0 or remaining > 605:
            raise ValueError("expired authorization")
        return PendingAuthorization.parse(
            {
                "api_url": _api_base(api_url),
                "device_code": device_code,
                "user_code": user_code,
                "verification_uri_complete": verification,
                "expires_at": expires_at,
                "interval": interval,
                "name": name,
                "scopes": list(scopes),
                "workspace_slug": workspace,
            },
            expected_api_url=_api_base(api_url),
        )
    except LoginError:
        raise
    except (ValueError, TypeError) as exc:
        raise LoginError("Pandary returned invalid authorization metadata") from exc


def _validate_approval_options(
    pending: PendingAuthorization, *, name: str, scopes: tuple[str, ...], workspace: str | None
) -> None:
    if (pending.name, pending.scopes, pending.workspace_slug) != (name, scopes, workspace):
        raise LoginError(
            "A pending authorization at this path uses different name, permissions, or workspace; "
            "resume it with the original options"
        )


async def _sleep_for(seconds: float, deadline: float) -> None:
    remaining = deadline - time.monotonic()
    if remaining > 0:
        await asyncio.sleep(min(seconds, remaining))


def _poll_wait(response: httpx.Response, interval: int) -> float:
    retry_after = response.headers.get("Retry-After", "")
    try:
        parsed = int(retry_after)
    except ValueError:
        parsed = 0
    return float(max(interval, parsed, 1))


async def _poll_approval(
    client: httpx.AsyncClient,
    api_url: str,
    pending: PendingAuthorization,
    pending_file: Path,
) -> IntegrationCredentialView:
    expires = parse_timestamp(pending.expires_at, "expires_at")
    remaining = min(600.0, max(0.0, (expires - utcnow()).total_seconds()))
    deadline = time.monotonic() + remaining
    while time.monotonic() < deadline:
        try:
            async with asyncio.timeout(max(0.0, deadline - time.monotonic())):
                response = await client.post(
                    f"{api_url}/integration-authorizations/poll",
                    json={"device_code": pending.device_code},
                    follow_redirects=False,
                )
        except httpx.RequestError, TimeoutError:
            await _sleep_for(float(pending.interval), deadline)
            continue
        if time.monotonic() >= deadline:
            break
        if response.status_code == 429:
            await _sleep_for(_poll_wait(response, pending.interval), deadline)
            continue
        if response.status_code == 408 or response.status_code >= 500:
            await _sleep_for(_poll_wait(response, pending.interval), deadline)
            continue
        if not 200 <= response.status_code < 300:
            raise _http_failure("authorization poll", response.status_code)
        value = _safe_response_json(response)
        if set(value) != {"status", "credential"}:
            raise LoginError("Pandary returned an invalid authorization status")
        status = value["status"]
        credential_value = value["credential"]
        if status == "pending" and credential_value is None:
            await _sleep_for(float(pending.interval), deadline)
            continue
        if status in {"denied", "expired", "revoked"} and credential_value is None:
            remove_pending(pending_file)
            raise LoginError(
                f"Integration authorization was {status}; run pandary-mcp-login to start again"
            )
        if status == "approved" and credential_value is not None:
            try:
                credential = IntegrationCredentialView.parse(credential_value)
            except ValueError as exc:
                raise LoginError(
                    "Pandary returned invalid integration credential metadata"
                ) from exc
            if (
                credential.name != pending.name
                or set(credential.scopes) != set(pending.scopes)
                or (
                    credential.workspace_slug != pending.workspace_slug
                    and pending.workspace_slug is not None
                )
            ):
                raise LoginError("Approved credential metadata did not match the request")
            if (
                credential.revoked_at is not None
                or parse_timestamp(credential.expires_at, "expires_at") <= utcnow()
            ):
                raise LoginError("Approved integration credential is unavailable or expired")
            return credential
        raise LoginError("Pandary returned an invalid authorization status")
    raise LoginError(
        "Integration authorization window expired; rerun pandary-mcp-login to recover an approval "
        "or start again"
    )


async def _recover_expired_pending(
    client: httpx.AsyncClient,
    writer: CredentialProvisioner,
    api_url: str,
    pending_file: Path,
    pending: PendingAuthorization,
    workspace: str | None,
) -> LoginResult:
    try:
        (
            credential,
            account,
            _workspace_id,
            workspace_slug,
            _session_expiry,
        ) = await _validate_integration_token(
            client,
            api_url,
            pending.device_code,
            workspace=workspace,
        )
    except LoginHttpError as exc:
        if exc.status_code == 401:
            remove_pending(pending_file)
            raise LoginError(
                "Pending integration authorization expired; run pandary-mcp-login again"
            ) from None
        raise LoginError(
            "Could not verify the expired authorization; retry pandary-mcp-login"
        ) from None
    except httpx.RequestError:
        raise LoginError(
            "Could not verify the expired authorization; retry pandary-mcp-login"
        ) from None
    except LoginError:
        raise LoginError(
            "Could not verify the expired authorization; retry pandary-mcp-login"
        ) from None

    if (
        credential.name != pending.name
        or set(credential.scopes) != set(pending.scopes)
        or (
            pending.workspace_slug is not None
            and credential.workspace_slug != pending.workspace_slug
        )
    ):
        raise LoginError(
            "Active integration credential did not match the pending request; "
            "the private pending file was retained"
        )
    writer.save_integration(pending.device_code, credential)
    remove_pending(pending_file)
    return LoginResult(writer.path, account, workspace_slug, credential.expires_at)


async def browser_login(
    api_url: str,
    path: Path,
    *,
    name: str,
    workspace: str | None,
    scopes: tuple[str, ...],
    expires_in_days: int,
    no_browser: bool = False,
    client: httpx.AsyncClient | None = None,
) -> LoginResult:
    base = _api_base(api_url)
    if not 1 <= expires_in_days <= 3650:
        raise LoginError("Token lifetime must be between 1 and 3650 days")
    if (
        not name
        or name != name.strip()
        or len(name) > 160
        or any(ord(char) < 32 or ord(char) == 127 for char in name)
    ):
        raise LoginError("Client name must be a non-empty string of at most 160 characters")
    if not scopes or any(scope not in ALLOWED_SCOPES for scope in scopes):
        raise LoginError("Invalid integration permissions")
    if workspace is not None and not _SLUG_RE.fullmatch(workspace):
        raise LoginError("Workspace must be a valid workspace slug")
    try:
        with CredentialProvisioner(path, base) as writer:
            pending_file = pending_path(writer.path)
            owns_client = client is None
            http = client or httpx.AsyncClient(timeout=30.0, follow_redirects=False)
            try:
                if pending_file.exists() or pending_file.is_symlink():
                    pending = read_pending(pending_file, expected_api_url=base)
                    complete = urlsplit(pending.verification_uri_complete)
                    verification_uri = complete._replace(query="").geturl()
                    _validate_verification_urls(
                        base,
                        verification_uri,
                        pending.verification_uri_complete,
                        pending.user_code,
                    )
                    if parse_timestamp(pending.expires_at, "expires_at") <= utcnow():
                        return await _recover_expired_pending(
                            http,
                            writer,
                            base,
                            pending_file,
                            pending,
                            pending.workspace_slug,
                        )
                    _validate_approval_options(
                        pending, name=name, scopes=scopes, workspace=workspace
                    )
                else:
                    try:
                        created = await http.post(
                            f"{base}/integration-authorizations",
                            json={
                                "name": name,
                                "scopes": list(scopes),
                                "expires_in_days": expires_in_days,
                                "workspace_slug": workspace,
                            },
                            follow_redirects=False,
                        )
                    except httpx.RequestError:
                        raise LoginError(
                            "Could not start integration authorization; check the server "
                            "connection and retry"
                        ) from None
                    if not 200 <= created.status_code < 300:
                        raise _http_failure("authorization request", created.status_code)
                    pending = _pending_from_create(
                        base,
                        _safe_response_json(created),
                        name=name,
                        scopes=scopes,
                        workspace=workspace,
                    )
                    write_pending(pending_file, pending)

                print(pending.verification_uri_complete, file=sys.stderr)
                print(f"User code: {pending.user_code}", file=sys.stderr)
                if not no_browser:
                    with suppress(Exception):
                        webbrowser.open(pending.verification_uri_complete)
                credential = await _poll_approval(http, base, pending, pending_file)
                token = pending.device_code
                try:
                    (
                        active_credential,
                        account,
                        _workspace_id,
                        workspace_slug,
                        _session_expiry,
                    ) = await _validate_integration_token(
                        http,
                        base,
                        token,
                        workspace=workspace,
                        expected_credential=credential,
                    )
                except httpx.RequestError:
                    raise LoginError(
                        "Approval was received but could not be verified; rerun "
                        "pandary-mcp-login to resume safely"
                    ) from None
                writer.save_integration(token, active_credential)
                remove_pending(pending_file)
                return LoginResult(
                    writer.path, account, workspace_slug, active_credential.expires_at
                )
            finally:
                if owns_client:
                    await http.aclose()
    except (OSError, RuntimeError) as exc:
        if isinstance(exc, LoginError):
            raise
        raise LoginError(str(exc)) from None
