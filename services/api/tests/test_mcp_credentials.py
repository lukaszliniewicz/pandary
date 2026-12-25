"""Local credential ownership and refresh rotation without a live Pandary server."""

from __future__ import annotations

import asyncio
import json
import multiprocessing
import os
import stat
from pathlib import Path

import httpx
import pytest

import pandary.mcp_credentials as credentials
from pandary.mcp_auth.configuration import _api_base
from pandary.mcp_auth.models import IntegrationCredentialView
from pandary.mcp_credentials import CredentialProvisioner, CredentialStore, save_credentials

API_URL = "https://pandary.example/api/v1"
OLD_ACCESS = "access-old-secret"
OLD_REFRESH = "refresh-old-secret"
NEW_ACCESS = "access-new-secret"
NEW_REFRESH = "refresh-new-secret"
INTEGRATION_TOKEN = "pdy_it_" + "a" * 43
INTEGRATION_VIEW = {
    "id": "0199d5e8-318f-7eb8-88d7-78322f1c1852",
    "name": "MCP client",
    "scopes": ["catalogue:read"],
    "workspace_id": "0199d5e8-318f-7eb8-88d7-78322f1c1853",
    "workspace_slug": "example-workspace",
    "created_at": "2026-10-01T00:00:00Z",
    "last_used_at": None,
    "expires_at": "2030-10-01T00:00:00Z",
    "revoked_at": None,
}


def _path(tmp_path: Path) -> Path:
    return tmp_path / "mcp-credentials.json"


def _save(tmp_path: Path) -> Path:
    path = _path(tmp_path)
    save_credentials(path, API_URL, OLD_ACCESS, OLD_REFRESH)
    return path


def _save_integration(tmp_path: Path, token: str = INTEGRATION_TOKEN) -> Path:
    path = _path(tmp_path)
    with CredentialProvisioner(path, API_URL) as writer:
        writer.save_integration(token, INTEGRATION_VIEW)
    return path


def _hold_integration_store(path: str, ready: object, release: object) -> None:
    try:
        with CredentialStore(Path(path), API_URL):
            ready.put("opened")  # type: ignore[attr-defined]
            release.wait(10)  # type: ignore[attr-defined]
    except BaseException as exc:
        ready.put(type(exc).__name__)  # type: ignore[attr-defined]


@pytest.mark.parametrize(
    "api_url",
    [
        "http://pandary.example",
        "https://user:secret@pandary.example",
        "https://pandary.example/?token=secret",
        "https://pandary.example/#token",
        "https://pandary.example/other",
    ],
)
def test_api_origin_rejects_credentials_queries_and_non_tls_remote(api_url: str) -> None:
    with pytest.raises(ValueError) as failure:
        _api_base(api_url)
    assert "secret" not in str(failure.value)


def test_api_origin_normalizes_supported_api_base() -> None:
    assert _api_base("https://Pandary.example") == "https://Pandary.example/api/v1"
    assert _api_base("https://Pandary.example/api/v1/") == "https://Pandary.example/api/v1"


def test_integration_credential_accepts_capture_without_elevating_read_only_scope() -> None:
    assert IntegrationCredentialView.parse(INTEGRATION_VIEW).scopes == ("catalogue:read",)
    capture_view = {**INTEGRATION_VIEW, "scopes": ["catalogue:read", "capture:write"]}
    assert IntegrationCredentialView.parse(capture_view).scopes == (
        "catalogue:read",
        "capture:write",
    )


def test_initial_save_is_exclusive_private_and_bound_to_api_url(tmp_path: Path) -> None:
    path = _save(tmp_path)
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert stat.S_IMODE(Path(f"{path}.lock").stat().st_mode) == 0o600
    with CredentialStore(path, "https://pandary.example") as store:
        assert store.api_url == API_URL
        assert store.access_token == OLD_ACCESS
    with pytest.raises(FileExistsError, match="already exists"):
        save_credentials(path, API_URL, NEW_ACCESS, NEW_REFRESH)
    assert json.loads(path.read_text())["access_token"] == OLD_ACCESS
    with pytest.raises(RuntimeError, match="different API URL"):
        CredentialStore(path, "https://different.example/api/v1")


def test_missing_parent_invalid_permissions_and_symlinks_are_refused(tmp_path: Path) -> None:
    with pytest.raises(FileNotFoundError):
        save_credentials(tmp_path / "missing" / "tokens.json", API_URL, OLD_ACCESS, OLD_REFRESH)
    path = _save(tmp_path)
    if os.name == "posix":
        path.chmod(0o644)
        with pytest.raises(RuntimeError, match="mode 0600"):
            CredentialStore(path, API_URL)
        path.chmod(0o600)
        lock_path = Path(f"{path}.lock")
        lock_path.chmod(0o644)
        with pytest.raises(RuntimeError, match="mode 0600"):
            CredentialStore(path, API_URL)
        lock_path.chmod(0o600)
    path.unlink()
    path.symlink_to(tmp_path / "target")
    with pytest.raises((RuntimeError, OSError)):
        CredentialStore(path, API_URL)
    path.unlink()
    lock_path = Path(f"{path}.lock")
    lock_path.unlink()
    lock_path.symlink_to(tmp_path / "target")
    with pytest.raises((RuntimeError, OSError)):
        save_credentials(path, API_URL, OLD_ACCESS, OLD_REFRESH)


def test_lifetime_lock_refuses_second_store_until_first_closes(tmp_path: Path) -> None:
    path = _save(tmp_path)
    first = CredentialStore(path, API_URL)
    try:
        with pytest.raises(RuntimeError, match="already in use"):
            CredentialStore(path, API_URL)
    finally:
        first.close()
        first.close()
    with CredentialStore(path, API_URL) as reopened:
        assert reopened.access_token == OLD_ACCESS
    with pytest.raises(RuntimeError, match="closed"):
        _ = first.access_token


@pytest.mark.asyncio
async def test_concurrent_refresh_rotates_once_and_persists_for_reopen(tmp_path: Path) -> None:
    path = _save(tmp_path)
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        await asyncio.sleep(0.02)
        return httpx.Response(200, json={"access_token": NEW_ACCESS, "refresh_token": NEW_REFRESH})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with CredentialStore(path, API_URL) as store:
            results = await asyncio.gather(
                store.refresh(client, rejected_access_token=OLD_ACCESS),
                store.refresh(client, rejected_access_token=OLD_ACCESS),
            )
            assert results == [True, True]
            assert store.access_token == NEW_ACCESS
    assert len(requests) == 1
    assert requests[0].url == f"{API_URL}/auth/refresh"
    assert json.loads(requests[0].content)["refresh_token"] == OLD_REFRESH
    assert json.loads(path.read_text()) == {
        "api_url": API_URL,
        "access_token": NEW_ACCESS,
        "refresh_token": NEW_REFRESH,
    }
    with CredentialStore(path, API_URL) as reopened:
        assert reopened.access_token == NEW_ACCESS


@pytest.mark.asyncio
@pytest.mark.parametrize("failure", ["http", "network", "write", "invalid", "redirect"])
async def test_failed_refresh_poison_store_without_exposing_tokens(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, failure: str
) -> None:
    path = _save(tmp_path)
    count = 0

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal count
        count += 1
        if failure == "network":
            raise httpx.ConnectError("connection unavailable", request=request)
        if failure == "http":
            return httpx.Response(401, json={"secret": OLD_REFRESH})
        if failure == "redirect":
            return httpx.Response(302, headers={"location": "https://elsewhere.example/"})
        if failure == "invalid":
            return httpx.Response(200, json={"access_token": NEW_ACCESS})
        return httpx.Response(200, json={"access_token": NEW_ACCESS, "refresh_token": NEW_REFRESH})

    if failure == "write":

        def fail_write(_path: Path, _payload: bytes) -> None:
            raise OSError("storage unavailable")

        monkeypatch.setattr(credentials, "_replace_credentials", fail_write)
    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with CredentialStore(path, API_URL) as store:
            with pytest.raises(RuntimeError, match="re-login") as failed:
                await store.refresh(client, rejected_access_token=OLD_ACCESS)
            assert all(
                token not in str(failed.value)
                for token in (OLD_ACCESS, OLD_REFRESH, NEW_ACCESS, NEW_REFRESH)
            )
            with pytest.raises(RuntimeError, match="re-login"):
                await store.refresh(client, rejected_access_token=OLD_ACCESS)
            with pytest.raises(RuntimeError, match="re-login"):
                _ = store.access_token
    assert count == 1


@pytest.mark.asyncio
async def test_cancelled_refresh_poison_store_after_request_begins(tmp_path: Path) -> None:
    path = _save(tmp_path)
    request_started = asyncio.Event()

    async def handler(_request: httpx.Request) -> httpx.Response:
        request_started.set()
        await asyncio.sleep(10)
        return httpx.Response(200, json={"access_token": NEW_ACCESS, "refresh_token": NEW_REFRESH})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        with CredentialStore(path, API_URL) as store:
            task = asyncio.create_task(store.refresh(client, rejected_access_token=OLD_ACCESS))
            await asyncio.wait_for(request_started.wait(), timeout=1)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
            with pytest.raises(RuntimeError, match="re-login"):
                _ = store.access_token


def test_invalid_file_schema_and_size_are_refused(tmp_path: Path) -> None:
    path = _save(tmp_path)
    path.write_text("not JSON")
    with pytest.raises(RuntimeError, match="invalid JSON"):
        CredentialStore(path, API_URL)
    path.write_text(json.dumps({"api_url": API_URL, "access_token": OLD_ACCESS}))
    with pytest.raises(RuntimeError, match="invalid schema"):
        CredentialStore(path, API_URL)
    path.write_bytes(b"x" * (credentials.MAX_CREDENTIAL_BYTES + 1))
    with pytest.raises(RuntimeError, match="16 KiB"):
        CredentialStore(path, API_URL)
    with pytest.raises(ValueError, match="16 KiB"):
        save_credentials(tmp_path / "large.json", API_URL, "x" * 17_000, OLD_REFRESH)


def test_integration_document_schema_shared_lifetime_and_same_path_replacement(
    tmp_path: Path,
) -> None:
    path = _save_integration(tmp_path)
    raw = json.loads(path.read_text())
    assert set(raw) == {"credential_kind", "api_url", "access_token", "credential"}
    assert raw["credential_kind"] == "integration"
    assert set(raw["credential"]) == set(INTEGRATION_VIEW)
    if os.name == "posix":
        assert stat.S_IMODE(path.stat().st_mode) == 0o600

    first = CredentialStore(path, API_URL)
    second = CredentialStore(path, API_URL)
    try:
        assert first.kind == second.kind == "integration"
        assert first.access_token == second.access_token == INTEGRATION_TOKEN
        assert first.credential == IntegrationCredentialView.parse(INTEGRATION_VIEW)
        with pytest.raises(RuntimeError, match="stop MCP"):
            CredentialProvisioner(path, API_URL).__enter__()
    finally:
        first.close()
        second.close()

    new_token = "pdy_it_" + "b" * 43
    with CredentialProvisioner(path, API_URL) as writer:
        writer.save_integration(new_token, INTEGRATION_VIEW)
    assert path == _path(tmp_path)
    with CredentialStore(path, API_URL) as reopened:
        assert reopened.access_token == new_token


def test_integration_refresh_never_posts_or_poison_store(tmp_path: Path) -> None:
    path = _save_integration(tmp_path)
    calls: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        calls.append(request)
        return httpx.Response(500)

    async def check() -> None:
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            with CredentialStore(path, API_URL) as store:
                with pytest.raises(RuntimeError, match="Integration token expired or revoked"):
                    await store.refresh(client, rejected_access_token=INTEGRATION_TOKEN)
                assert store.access_token == INTEGRATION_TOKEN

    asyncio.run(check())
    assert calls == []


@pytest.mark.skipif(os.name != "posix", reason="cross-process shared flock is POSIX-specific")
def test_integration_store_lock_is_shared_between_processes_and_blocks_writer(
    tmp_path: Path,
) -> None:
    path = _save_integration(tmp_path)
    context = multiprocessing.get_context("fork")
    ready = context.Queue()
    release = context.Event()
    process = context.Process(target=_hold_integration_store, args=(str(path), ready, release))
    process.start()
    try:
        assert ready.get(timeout=5) == "opened"
        with CredentialStore(path, API_URL) as local_store:
            assert local_store.access_token == INTEGRATION_TOKEN
            with pytest.raises(RuntimeError, match="stop MCP"):
                CredentialProvisioner(path, API_URL).__enter__()
    finally:
        release.set()
        process.join(timeout=10)
        if process.is_alive():
            process.terminate()
            process.join(timeout=5)
    assert process.exitcode == 0


@pytest.mark.parametrize(
    "change",
    [
        {"id": "not-a-uuid"},
        {"scopes": ["unknown:scope"]},
        {"scopes": ["processing:run"]},
        {"created_at": "yesterday"},
        {"name": "x" * 161},
        {"workspace_slug": "x" * 81},
        {"credential_kind": "mobile"},
    ],
)
def test_integration_metadata_rejects_invalid_schema_fields(
    tmp_path: Path, change: dict[str, object]
) -> None:
    value = dict(INTEGRATION_VIEW)
    value.update(change)
    with pytest.raises(ValueError):
        IntegrationCredentialView.parse(value)


def test_integration_provisioner_refuses_symlink_target(tmp_path: Path) -> None:
    target = tmp_path / "target.json"
    target.write_text("not credentials")
    path = _path(tmp_path)
    path.symlink_to(target)
    with pytest.raises(RuntimeError, match="regular file"):
        CredentialProvisioner(path, API_URL).__enter__()
    assert target.read_text() == "not credentials"
