"""Mocked integration-token import and browser enrollment for the MCP CLI."""

from __future__ import annotations

import asyncio
import getpass
import json
import os
import stat
import sys
import warnings
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest

import pandary.mcp_auth.browser as auth_browser
import pandary.mcp_auth.client as auth_client
import pandary.mcp_auth.configuration as auth_configuration
import pandary.mcp_auth.login as auth_login
import pandary.mcp_login as cli
from pandary.mcp_auth.login import LoginError, LoginResult, browser_login, import_token, login
from pandary.mcp_auth.models import PendingAuthorization
from pandary.mcp_auth.storage import pending_path, write_pending
from pandary.mcp_credentials import (
    CredentialBusyError,
    CredentialProvisioner,
    CredentialStore,
    save_credentials,
)

API_URL = "https://pandary.example/api/v1"
TOKEN = "pdy_it_" + "a" * 43
OTHER_TOKEN = "pdy_it_" + "b" * 43
ACCOUNT_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1852"
WORKSPACE_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1853"
SESSION_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1854"
TOKEN_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1855"
USER_CODE = "A1B2-C3D4-E5F6"


def _expires(minutes: int = 10) -> str:
    return (datetime.now(UTC) + timedelta(minutes=minutes)).isoformat().replace("+00:00", "Z")


def _view(token_id: str = TOKEN_ID) -> dict[str, object]:
    return {
        "id": token_id,
        "name": "MCP client",
        "scopes": ["catalogue:read"],
        "workspace_id": WORKSPACE_ID,
        "workspace_slug": "example-workspace",
        "created_at": "2026-10-01T00:00:00Z",
        "last_used_at": None,
        "expires_at": "2030-10-01T00:00:00Z",
        "revoked_at": None,
    }


def _session() -> dict[str, object]:
    return {
        "account_id": ACCOUNT_ID,
        "workspace_id": WORKSPACE_ID,
        "session_id": SESSION_ID,
        "device_id": None,
        "role": "owner",
        "client_kind": "integration",
        "expires_at": "2030-10-01T00:00:00Z",
        "account": {
            "id": ACCOUNT_ID,
            "email": "owner@example.test",
            "display_name": "Owner",
            "must_change_password": False,
        },
        "workspace": {"id": WORKSPACE_ID, "name": "Example", "slug": "example-workspace"},
    }


def _authorization() -> dict[str, object]:
    verification_uri = "https://pandary.example/account/integrations/approve"
    return {
        "device_code": TOKEN,
        "user_code": USER_CODE,
        "verification_uri": verification_uri,
        "verification_uri_complete": f"{verification_uri}?code={USER_CODE}",
        "expires_at": _expires(8),
        "interval": 3,
    }


def _browser_options(*, no_browser: bool = True) -> dict[str, Any]:
    return {
        "name": "MCP client",
        "workspace": None,
        "scopes": ("catalogue:read",),
        "expires_in_days": 365,
        "no_browser": no_browser,
    }


def _api_response(request: httpx.Request) -> httpx.Response:
    if request.url.path == "/api/v1/auth/me":
        return httpx.Response(200, json=_session())
    if request.url.path == "/api/v1/integrations/current":
        return httpx.Response(200, json=_view())
    raise AssertionError(f"Unexpected mocked route: {request.url.path}")


def test_default_path_is_stable_and_bound_to_origin_workspace_and_name(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "config"))
    base = auth_configuration.default_credentials_path
    first = base("https://PANDARY.example", "example-workspace", "MCP client")
    assert first == base("https://pandary.example/api/v1", "example-workspace", "MCP client")
    assert first != base("https://pandary.example", "another-workspace", "MCP client")
    assert first != base("https://pandary.example", "example-workspace", "Other client")
    assert first.parent == tmp_path / "config" / "pandary"


def test_import_validates_server_workspace_and_replaces_same_path(tmp_path: Path) -> None:
    path = tmp_path / "mcp.json"
    with CredentialProvisioner(path, API_URL) as writer:
        writer.save_integration(TOKEN, _view())
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return _api_response(request)

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await import_token(
                API_URL, path, "example-workspace", token=OTHER_TOKEN, client=client
            )
        assert result.path == path
        assert result.account == "owner@example.test"
        assert result.workspace == "example-workspace"

    asyncio.run(check())
    assert [request.url.path for request in seen] == [
        "/api/v1/auth/me",
        "/api/v1/integrations/current",
    ]
    assert all(request.headers["Authorization"] == f"Bearer {OTHER_TOKEN}" for request in seen)
    assert all(OTHER_TOKEN not in str(request.url) for request in seen)
    with CredentialStore(path, API_URL) as store:
        assert store.access_token == OTHER_TOKEN
        assert store.credential is not None and store.credential.id == TOKEN_ID


def test_import_workspace_mismatch_keeps_existing_credential(tmp_path: Path) -> None:
    path = tmp_path / "mcp.json"
    with CredentialProvisioner(path, API_URL) as writer:
        writer.save_integration(TOKEN, _view())

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(_api_response)) as client:
            with pytest.raises(LoginError, match="different workspace"):
                await import_token(
                    API_URL, path, "wrong-workspace", token=OTHER_TOKEN, client=client
                )

    asyncio.run(check())
    with CredentialStore(path, API_URL) as store:
        assert store.access_token == TOKEN


def test_browser_enrollment_prints_only_approval_data_and_saves_integration(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "mcp.json"
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/api/v1/integration-authorizations":
            assert "Authorization" not in request.headers
            assert json.loads(request.content) == {
                "name": "MCP client",
                "scopes": ["catalogue:read"],
                "expires_in_days": 365,
                "workspace_slug": None,
            }
            return httpx.Response(200, json=_authorization())
        if request.url.path == "/api/v1/integration-authorizations/poll":
            assert request.url.query == b""
            assert "Authorization" not in request.headers
            assert json.loads(request.content) == {"device_code": TOKEN}
            return httpx.Response(200, json={"status": "approved", "credential": _view()})
        return _api_response(request)

    opened: list[str] = []

    def open_browser(url: str) -> bool:
        assert Path(f"{path}.pending").exists()
        if os.name == "posix":
            assert stat.S_IMODE(Path(f"{path}.pending").stat().st_mode) == 0o600
        opened.append(url)
        return True

    monkeypatch.setattr(auth_browser.webbrowser, "open", open_browser)

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await browser_login(
                API_URL, path, **_browser_options(no_browser=False), client=client
            )
        assert result.path == path
        assert result.account == "owner@example.test"
        assert result.workspace == "example-workspace"

    asyncio.run(check())
    assert opened == [_authorization()["verification_uri_complete"]]
    assert len([r for r in requests if r.url.path.endswith("/poll")]) == 1
    assert not Path(f"{path}.pending").exists()
    stderr = capsys.readouterr().err
    assert "https://pandary.example/account/integrations/approve?code=" + USER_CODE in stderr
    assert f"User code: {USER_CODE}" in stderr
    assert TOKEN not in stderr
    with CredentialStore(path, API_URL) as store:
        assert store.kind == "integration"
        assert store.access_token == TOKEN


@pytest.mark.parametrize("terminal", ["denied", "expired"])
def test_denied_or_expired_poll_removes_only_pending_and_preserves_old_file(
    tmp_path: Path, terminal: str
) -> None:
    path = tmp_path / "mcp.json"
    with CredentialProvisioner(path, API_URL) as writer:
        writer.save_integration(OTHER_TOKEN, _view())

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/integration-authorizations"):
            return httpx.Response(200, json=_authorization())
        if request.url.path.endswith("/poll"):
            return httpx.Response(200, json={"status": terminal, "credential": None})
        raise AssertionError(f"Unexpected route: {request.url.path}")

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(LoginError, match=f"was {terminal}"):
                await browser_login(API_URL, path, **_browser_options(), client=client)

    asyncio.run(check())
    assert not pending_path(path).exists()
    with CredentialStore(path, API_URL) as store:
        assert store.access_token == OTHER_TOKEN


def test_expired_pending_is_verified_then_deleted_for_next_invocation(tmp_path: Path) -> None:
    path = tmp_path / "mcp.json"
    pending = PendingAuthorization.parse(
        {
            "api_url": API_URL,
            "device_code": TOKEN,
            "user_code": USER_CODE,
            "verification_uri_complete": (
                "https://pandary.example/account/integrations/approve?code=" + USER_CODE
            ),
            "expires_at": "2020-01-01T00:00:00Z",
            "interval": 3,
            "name": "MCP client",
            "scopes": ["catalogue:read"],
            "workspace_slug": None,
        },
        expected_api_url=API_URL,
    )
    assert TOKEN not in repr(pending)
    write_pending(pending_path(path), pending)

    requests: list[str] = []

    def inactive(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        if request.url.path == "/api/v1/auth/me":
            return httpx.Response(401, json={"detail": "expired"})
        raise AssertionError(f"Unexpected mocked route: {request.url.path}")

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(inactive)) as client:
            with pytest.raises(LoginError, match="Pending integration authorization expired"):
                await browser_login(API_URL, path, **_browser_options(), client=client)

    asyncio.run(check())
    assert requests == ["/api/v1/auth/me"]
    assert not pending_path(path).exists()


def test_expired_pending_recovers_credential_approved_before_crash(tmp_path: Path) -> None:
    path = tmp_path / "mcp.json"
    pending = PendingAuthorization.parse(
        {
            "api_url": API_URL,
            "device_code": TOKEN,
            "user_code": USER_CODE,
            "verification_uri_complete": (
                "https://pandary.example/account/integrations/approve?code=" + USER_CODE
            ),
            "expires_at": "2020-01-01T00:00:00Z",
            "interval": 3,
            "name": "MCP client",
            "scopes": ["catalogue:read"],
            "workspace_slug": None,
        },
        expected_api_url=API_URL,
    )
    write_pending(pending_path(path), pending)
    requests: list[str] = []

    def active(request: httpx.Request) -> httpx.Response:
        requests.append(request.url.path)
        return _api_response(request)

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(active)) as client:
            result = await browser_login(API_URL, path, **_browser_options(), client=client)
        assert result.account == "owner@example.test"
        assert result.workspace == "example-workspace"

    asyncio.run(check())
    assert requests == ["/api/v1/auth/me", "/api/v1/integrations/current"]
    assert not pending_path(path).exists()
    with CredentialStore(path, API_URL) as store:
        assert store.kind == "integration"
        assert store.access_token == TOKEN
        assert store.credential is not None and store.credential.id == TOKEN_ID


def test_browser_resumes_pending_after_interruption_and_converges_after_lost_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "mcp.json"
    create_count = 0
    poll_count = 0
    poll_codes: list[str] = []

    def interrupted(request: httpx.Request) -> httpx.Response:
        nonlocal create_count, poll_count
        if request.url.path.endswith("/integration-authorizations"):
            create_count += 1
            return httpx.Response(200, json=_authorization())
        if request.url.path.endswith("/poll"):
            poll_count += 1
            if poll_count == 1:
                return httpx.Response(200, json={"status": "pending", "credential": None})
        return _api_response(request)

    async def cancel_wait(_seconds: float, _deadline: float) -> None:
        raise asyncio.CancelledError

    monkeypatch.setattr(auth_browser, "_sleep_for", cancel_wait)

    async def first_attempt() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(interrupted)) as client:
            with pytest.raises(asyncio.CancelledError):
                await browser_login(API_URL, path, **_browser_options(), client=client)

    asyncio.run(first_attempt())
    assert create_count == 1
    assert pending_path(path).exists()

    def resumed(request: httpx.Request) -> httpx.Response:
        nonlocal create_count, poll_count
        if request.url.path.endswith("/integration-authorizations"):
            create_count += 1
            raise AssertionError("resume must not create a second authorization")
        if request.url.path.endswith("/poll"):
            poll_count += 1
            poll_codes.append(json.loads(request.content)["device_code"])
            if poll_count == 2:
                raise httpx.ReadTimeout("lost approval response", request=request)
            if poll_count == 3:
                return httpx.Response(200, json={"status": "approved", "credential": _view()})
        return _api_response(request)

    async def no_wait(_seconds: float, _deadline: float) -> None:
        return None

    monkeypatch.setattr(auth_browser, "_sleep_for", no_wait)

    async def second_attempt() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(resumed)) as client:
            await browser_login(API_URL, path, **_browser_options(), client=client)

    asyncio.run(second_attempt())
    assert create_count == 1
    assert poll_codes == [TOKEN, TOKEN]
    assert not pending_path(path).exists()
    with CredentialStore(path, API_URL) as store:
        assert store.access_token == TOKEN


def test_browser_retry_honors_interval_for_network_failure_and_429(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "mcp.json"
    polls = 0
    waits: list[float] = []

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal polls
        if request.url.path.endswith("/integration-authorizations"):
            return httpx.Response(200, json=_authorization())
        if request.url.path.endswith("/poll"):
            polls += 1
            if polls == 1:
                raise httpx.ConnectError("offline", request=request)
            if polls == 2:
                return httpx.Response(429, headers={"Retry-After": "3"})
            if polls == 3:
                return httpx.Response(503, headers={"Retry-After": "6"})
            if polls == 4:
                return httpx.Response(200, json={"status": "approved", "credential": _view()})
        return _api_response(request)

    async def record_wait(seconds: float, _deadline: float) -> None:
        waits.append(seconds)

    monkeypatch.setattr(auth_browser, "_sleep_for", record_wait)

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            await browser_login(API_URL, path, **_browser_options(), client=client)

    asyncio.run(check())
    assert polls == 4
    assert waits == [3.0, 3.0, 6.0]


def test_browser_pending_poll_stops_at_absolute_deadline(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "mcp.json"
    clock = [0.0]
    auth = _authorization()
    auth["expires_at"] = (
        (datetime.now(UTC) + timedelta(seconds=5)).isoformat().replace("+00:00", "Z")
    )
    polls = 0

    def monotonic() -> float:
        return clock[0]

    async def advance_to_deadline(_seconds: float, deadline: float) -> None:
        clock[0] = deadline

    monkeypatch.setattr(auth_browser.time, "monotonic", monotonic)
    monkeypatch.setattr(auth_browser, "_sleep_for", advance_to_deadline)

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal polls
        if request.url.path.endswith("/integration-authorizations"):
            return httpx.Response(200, json=auth)
        if request.url.path.endswith("/poll"):
            polls += 1
            return httpx.Response(200, json={"status": "pending", "credential": None})
        raise AssertionError(f"Unexpected route: {request.url.path}")

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(LoginError, match="window expired"):
                await browser_login(API_URL, path, **_browser_options(), client=client)

    asyncio.run(check())
    assert polls == 1
    assert pending_path(path).exists()


def test_external_verification_origin_is_rejected_before_browser_or_pending_write(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    path = tmp_path / "mcp.json"
    opened: list[str] = []
    monkeypatch.setattr(auth_browser.webbrowser, "open", lambda url: opened.append(url))

    def handler(request: httpx.Request) -> httpx.Response:
        value = _authorization()
        value["verification_uri"] = "https://evil.example/account/integrations/approve"
        value["verification_uri_complete"] = (
            "https://evil.example/account/integrations/approve?code=" + USER_CODE
        )
        return httpx.Response(200, json=value)

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(LoginError, match="unsafe approval link"):
                await browser_login(
                    API_URL,
                    path,
                    **_browser_options(no_browser=False),
                    client=client,
                )

    asyncio.run(check())
    assert opened == []
    assert not pending_path(path).exists()


def test_legacy_async_login_signature_still_saves_rotating_credentials(tmp_path: Path) -> None:
    path = tmp_path / "nested" / "mcp.json"
    path.parent.mkdir(mode=0o700, parents=True)
    save_credentials(path, API_URL, "legacy-old-access", "legacy-old-refresh")
    password = "correct horse battery staple"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/auth/login"
        body = json.loads(request.content)
        assert body["email"] == "owner@example.test"
        assert body["password"] == password
        return httpx.Response(
            200,
            json={
                "account": {
                    "email": "owner@example.test",
                    "must_change_password": False,
                },
                "workspace": {"slug": "example-workspace"},
                "expires_at": "2030-10-01T00:00:00Z",
                "access_token": "legacy-access",
                "refresh_token": "legacy-refresh",
            },
        )

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            result = await login(
                API_URL,
                path,
                "owner@example.test",
                "example-workspace",
                password=password,
                client=client,
            )
        assert result.workspace == "example-workspace"

    asyncio.run(check())
    assert json.loads(path.read_text()) == {
        "api_url": API_URL,
        "access_token": "legacy-access",
        "refresh_token": "legacy-refresh",
    }
    assert password not in path.read_text()


def test_cli_reports_safe_stop_mcp_instruction_when_writer_is_blocked(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "mcp.json"
    message = "Credential file is in use; stop MCP and run pandary-mcp-login again"
    monkeypatch.setattr(
        sys,
        "argv",
        ["pandary-mcp-login", "--api-url", API_URL, "--credentials", str(path)],
    )

    def fail_run(coroutine: Any) -> None:
        coroutine.close()
        raise CredentialBusyError(message)

    monkeypatch.setattr(cli.asyncio, "run", fail_run)
    with pytest.raises(SystemExit) as failure:
        cli.main()
    output = capsys.readouterr().err
    assert failure.value.code == 1
    assert message in output
    assert TOKEN not in output


def test_cli_success_output_contains_configuration_but_no_token(
    tmp_path: Path, capsys: pytest.CaptureFixture[str]
) -> None:
    path = tmp_path / "mcp.json"
    from pandary.mcp_auth.login import LoginResult

    cli.print_result(
        LoginResult(path, "owner@example.test", "example-workspace", "2030-10-01T00:00:00Z"),
        API_URL,
    )
    output = capsys.readouterr().out
    assert "Credentials saved:" in output
    assert "Account: owner@example.test" in output
    assert "Workspace: example-workspace" in output
    assert f"export PANDARY_MCP_CREDENTIALS={path}" in output
    assert TOKEN not in output
    assert OTHER_TOKEN not in output


def test_cli_parser_keeps_credentials_optional_and_accepts_server_alias() -> None:
    args = cli._parser().parse_args(["--server", "https://pandary.example"])
    assert args.api_url == "https://pandary.example"
    assert args.credentials is None
    assert args.permissions == "read-only"
    assert args.expires_in_days == 365
    assert args.browser is False


def test_capture_permissions_preset_is_available_without_changing_the_default() -> None:
    parser = cli._parser()
    assert parser.parse_args(["--server", API_URL]).permissions == "read-only"
    assert (
        parser.parse_args(["--server", API_URL, "--permissions", "capture"]).permissions
        == "capture"
    )
    assert auth_login._SCOPE_PRESETS["capture"] == ("catalogue:read", "capture:write")


def test_organise_and_full_permissions_presets_add_catalogue_write() -> None:
    parser = cli._parser()
    assert parser.parse_args(["--server", API_URL]).permissions == "read-only"
    assert (
        parser.parse_args(["--server", API_URL, "--permissions", "organise"]).permissions
        == "organise"
    )
    assert parser.parse_args(["--server", API_URL, "--permissions", "full"]).permissions == "full"
    assert auth_login._SCOPE_PRESETS["organise"] == ("catalogue:read", "catalogue:write")
    assert auth_login._SCOPE_PRESETS["full"] == (
        "catalogue:read",
        "capture:write",
        "processing:run",
        "review:write",
        "catalogue:write",
    )
    with pytest.raises(SystemExit):
        parser.parse_args(["--server", API_URL, "--permissions", "everything"])


@pytest.mark.parametrize("mode_flags", [[], ["--token"]])
def test_cli_app_password_entry_validates_and_stores_without_browser_enrollment(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode_flags: list[str]
) -> None:
    path = tmp_path / "mcp.json"
    args = cli._parser().parse_args(
        [
            "--server",
            API_URL,
            "--workspace",
            "example-workspace",
            "--credentials",
            str(path),
            *mode_flags,
        ]
    )
    prompts: list[str] = []
    requests: list[httpx.Request] = []

    async def private_password(prompt: str) -> str:
        prompts.append(prompt)
        return TOKEN

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return _api_response(request)

    client_class = httpx.AsyncClient
    monkeypatch.setattr(auth_login, "_private_prompt", private_password)
    monkeypatch.setattr(
        auth_login.httpx,
        "AsyncClient",
        lambda **kwargs: client_class(transport=httpx.MockTransport(handler), **kwargs),
    )
    result = asyncio.run(auth_login.run_cli(args))
    assert result.path == path
    assert prompts == ["Pandary app password: "]
    assert [request.url.path for request in requests] == [
        "/api/v1/auth/me",
        "/api/v1/integrations/current",
    ]
    assert all(request.method == "GET" for request in requests)
    assert not pending_path(path).exists()
    with CredentialStore(path, API_URL) as store:
        assert store.access_token == TOKEN
        assert store.credential is not None and store.credential.id == TOKEN_ID


@pytest.mark.parametrize(
    "mode_flags", [["--browser"], ["--no-browser"], ["--browser", "--no-browser"]]
)
def test_cli_explicit_browser_setup_preserves_permissions_and_headless_mode(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode_flags: list[str]
) -> None:
    path = tmp_path / "mcp.json"
    args = cli._parser().parse_args(
        [
            "--server",
            API_URL,
            "--workspace",
            "example-workspace",
            "--credentials",
            str(path),
            "--permissions",
            "processing",
            "--expires-in-days",
            "90",
            *mode_flags,
        ]
    )
    calls: list[tuple[str, Path, dict[str, object]]] = []

    async def browser_setup(base: str, selected: Path, **options: object) -> LoginResult:
        calls.append((base, selected, options))
        return LoginResult(selected, "owner@example.test", "example-workspace", "2030-10-01")

    monkeypatch.setattr(auth_login, "browser_login", browser_setup)
    result = asyncio.run(auth_login.run_cli(args))
    assert result.path == path
    assert calls == [
        (
            API_URL,
            path,
            {
                "name": "MCP client",
                "workspace": "example-workspace",
                "scopes": ("catalogue:read", "processing:run", "review:write"),
                "expires_in_days": 90,
                "no_browser": "--no-browser" in mode_flags,
            },
        )
    ]


@pytest.mark.parametrize(
    "mode_flags",
    [["--email", "owner@example.test"], ["--password", "--email", "owner@example.test"]],
)
def test_cli_explicit_account_password_login_remains_available(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, mode_flags: list[str]
) -> None:
    path = tmp_path / "mcp.json"
    args = cli._parser().parse_args(["--server", API_URL, "--credentials", str(path), *mode_flags])
    calls: list[tuple[str, Path, str, str | None]] = []

    async def password_login(
        base: str, selected: Path, email: str, workspace: str | None
    ) -> LoginResult:
        calls.append((base, selected, email, workspace))
        return LoginResult(selected, email, "example-workspace", "2030-10-01")

    monkeypatch.setattr(auth_login, "login", password_login)
    asyncio.run(auth_login.run_cli(args))
    assert calls == [(API_URL, path, "owner@example.test", None)]


@pytest.mark.parametrize(
    "mode_flags",
    [
        ["--token", "--browser"],
        ["--token", "--no-browser"],
        ["--token", "--email", "owner@example.test"],
        ["--browser", "--email", "owner@example.test"],
        ["--password"],
    ],
)
def test_cli_invalid_modes_fail_before_creating_credential_directory(
    tmp_path: Path, mode_flags: list[str]
) -> None:
    path = tmp_path / "untouched" / "mcp.json"
    args = cli._parser().parse_args(["--server", API_URL, "--credentials", str(path), *mode_flags])
    with pytest.raises(LoginError, match=r"Choose one login method|--password requires --email"):
        asyncio.run(auth_login.run_cli(args))
    assert not path.parent.exists()


def test_private_prompt_rejects_getpass_echo_fallback(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    consumed: list[str] = []

    def insecure_prompt(_prompt: str) -> str:
        warnings.warn("input will be echoed", getpass.GetPassWarning, stacklevel=2)
        consumed.append(TOKEN)
        return TOKEN

    monkeypatch.setattr(getpass, "getpass", insecure_prompt)

    async def check() -> None:
        with pytest.raises(LoginError, match="secure interactive terminal") as failure:
            await auth_client._private_prompt("Pandary integration token: ")
        assert TOKEN not in str(failure.value)

    asyncio.run(check())
    assert consumed == []


def test_password_login_reports_second_factor_account_use_app_password(tmp_path: Path) -> None:
    path = tmp_path / "mcp.json"
    password = "correct horse battery staple"

    def handler(request: httpx.Request) -> httpx.Response:
        assert request.url.path == "/api/v1/auth/login"
        return httpx.Response(
            403,
            json={
                "detail": {
                    "code": "second_factor_required",
                    "message": "This account asks for a code from an authenticator app.",
                    "challenge": "opaque-challenge",
                    "expires_in": 300,
                }
            },
        )

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with pytest.raises(LoginError, match="app password"):
                await login(
                    API_URL,
                    path,
                    "owner@example.test",
                    "example-workspace",
                    password=password,
                    client=client,
                )

    asyncio.run(check())
    assert not path.exists()
