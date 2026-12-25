"""Private MCP credential storage with shared stable or exclusive rotating locks."""

from __future__ import annotations

import asyncio
import json
import os
import stat
import tempfile
from contextlib import suppress
from pathlib import Path
from typing import Any, Self

import httpx

from pandary.mcp_auth.configuration import _api_base
from pandary.mcp_auth.models import (
    MAX_DOCUMENT_BYTES,
    IntegrationCredentialView,
    validate_integration_token,
)

try:
    import fcntl
except ImportError:  # pragma: no cover - Windows
    fcntl = None  # type: ignore[assignment]

try:
    import msvcrt
except ImportError:  # pragma: no cover - POSIX
    msvcrt = None  # type: ignore[assignment]

MAX_CREDENTIAL_BYTES = MAX_DOCUMENT_BYTES
_REFRESH_ERROR = "Credential refresh failed; re-login is required"
_INTEGRATION_RELOGIN_ERROR = "Integration token expired or revoked; run pandary-mcp-login again"


class CredentialBusyError(RuntimeError):
    """A provisioner could not replace credentials while MCP owns the file."""


def _resolved_path(path: Path) -> Path:
    if not path.name or path.name in {".", ".."}:
        raise ValueError("Credential path must name a file")
    parent = path.parent.resolve(strict=True)
    if not parent.is_dir():
        raise ValueError("Credential parent must be a directory")
    return parent / path.name


def _file_flags(base: int) -> int:
    return base | getattr(os, "O_CLOEXEC", 0) | getattr(os, "O_NOFOLLOW", 0)


def _check_secure_file(path: Path, descriptor: int | None = None) -> None:
    details = os.lstat(path) if descriptor is None else os.fstat(descriptor)
    if not stat.S_ISREG(details.st_mode):
        raise RuntimeError("Credential path must be a regular file, not a symlink")
    if os.name == "posix" and (
        details.st_uid != os.getuid() or stat.S_IMODE(details.st_mode) != 0o600
    ):
        raise RuntimeError("Credential file must belong to the current user with mode 0600")
    if descriptor is not None:
        path_details = os.lstat(path)
        if (
            not stat.S_ISREG(path_details.st_mode)
            or path_details.st_dev != details.st_dev
            or path_details.st_ino != details.st_ino
        ):
            raise RuntimeError("Credential path changed while opening it")


def _open_lock(path: Path, *, shared: bool = False) -> int:
    lock_path = Path(f"{path}.lock")
    with suppress(FileNotFoundError):
        _check_secure_file(lock_path)
    try:
        descriptor = os.open(lock_path, _file_flags(os.O_RDWR | os.O_CREAT | os.O_EXCL), 0o600)
        created = True
    except FileExistsError:
        descriptor = os.open(lock_path, _file_flags(os.O_RDWR))
        created = False
    try:
        if created and os.name == "posix":
            os.fchmod(descriptor, 0o600)
        _check_secure_file(lock_path, descriptor)
        if fcntl is not None:
            try:
                mode = fcntl.LOCK_SH if shared else fcntl.LOCK_EX
                fcntl.flock(descriptor, mode | fcntl.LOCK_NB)
            except BlockingIOError as exc:
                raise RuntimeError("Credential file is already in use by another process") from exc
        elif msvcrt is not None:  # pragma: no cover - Windows
            os.lseek(descriptor, 0, os.SEEK_SET)
            if os.fstat(descriptor).st_size == 0:
                os.write(descriptor, b"\0")
                os.fsync(descriptor)
                os.lseek(descriptor, 0, os.SEEK_SET)
            try:
                # Windows' non-blocking read lock is shared. If an older CRT does
                # not expose it, an exclusive non-blocking lock remains safe.
                mode = getattr(msvcrt, "LK_NBRLCK", msvcrt.LK_NBLCK) if shared else msvcrt.LK_NBLCK
                msvcrt.locking(descriptor, mode, 1)  # pyright: ignore[reportAttributeAccessIssue]
            except OSError as exc:
                raise RuntimeError("Credential file is already in use by another process") from exc
        else:  # pragma: no cover - unsupported OS
            raise RuntimeError("No supported credential file lock is available")
        return descriptor
    except BaseException:
        os.close(descriptor)
        raise


def _close_lock(descriptor: int) -> None:
    try:
        if fcntl is not None:
            fcntl.flock(descriptor, fcntl.LOCK_UN)
        elif msvcrt is not None:  # pragma: no cover - Windows
            os.lseek(descriptor, 0, os.SEEK_SET)
            msvcrt.locking(descriptor, msvcrt.LK_UNLCK, 1)  # pyright: ignore[reportAttributeAccessIssue]
    finally:
        os.close(descriptor)


def _validate_tokens(access_token: object, refresh_token: object) -> tuple[str, str]:
    if not isinstance(access_token, str) or not isinstance(refresh_token, str):
        raise ValueError("Credential response must contain two bearer token strings")
    if any(
        not value or value != value.strip() or any(char.isspace() for char in value)
        for value in (access_token, refresh_token)
    ):
        raise ValueError("Credential response must contain two bearer token strings")
    return access_token, refresh_token


def _document(api_url: str, access_token: str, refresh_token: str) -> bytes:
    _validate_tokens(access_token, refresh_token)
    payload = json.dumps(
        {"api_url": api_url, "access_token": access_token, "refresh_token": refresh_token},
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    if len(payload) > MAX_CREDENTIAL_BYTES:
        raise ValueError("Credential file exceeds the 16 KiB limit")
    return payload


def _read_secure_json(path: Path) -> object:
    _check_secure_file(path)
    descriptor = os.open(path, _file_flags(os.O_RDONLY))
    try:
        _check_secure_file(path, descriptor)
        with os.fdopen(descriptor, "rb", closefd=False) as stream:
            raw = stream.read(MAX_CREDENTIAL_BYTES + 1)
    finally:
        os.close(descriptor)
    if len(raw) > MAX_CREDENTIAL_BYTES:
        raise RuntimeError("Credential file exceeds the 16 KiB limit")
    try:
        return json.loads(raw)
    except (UnicodeDecodeError, ValueError) as exc:
        raise RuntimeError("Credential file contains invalid JSON") from exc


def _read_credentials(path: Path, expected_api_url: str) -> tuple[str, str]:
    value = _read_secure_json(path)
    if not isinstance(value, dict) or set(value) != {"api_url", "access_token", "refresh_token"}:
        raise RuntimeError("Credential file has an invalid schema")
    if value["api_url"] != expected_api_url:
        raise RuntimeError("Credential file belongs to a different API URL")
    try:
        return _validate_tokens(value["access_token"], value["refresh_token"])
    except ValueError as exc:
        raise RuntimeError("Credential file has invalid bearer tokens") from exc


def _integration_document(
    api_url: str, access_token: str, credential: IntegrationCredentialView | dict[str, Any]
) -> bytes:
    validate_integration_token(access_token)
    view = (
        credential
        if isinstance(credential, IntegrationCredentialView)
        else IntegrationCredentialView.parse(credential)
    )
    payload = json.dumps(
        {
            "credential_kind": "integration",
            "api_url": api_url,
            "access_token": access_token,
            "credential": view.to_dict(),
        },
        separators=(",", ":"),
        ensure_ascii=False,
    ).encode("utf-8")
    if len(payload) > MAX_CREDENTIAL_BYTES:
        raise ValueError("Credential file exceeds the 16 KiB limit")
    return payload


def _read_integration_credentials(
    path: Path, expected_api_url: str
) -> tuple[str, IntegrationCredentialView]:
    value = _read_secure_json(path)
    expected = {"credential_kind", "api_url", "access_token", "credential"}
    if not isinstance(value, dict) or set(value) != expected:
        raise RuntimeError("Credential file has an invalid schema")
    if value["credential_kind"] != "integration":
        raise RuntimeError("Credential file has an invalid credential kind")
    if value["api_url"] != expected_api_url:
        raise RuntimeError("Credential file belongs to a different API URL")
    try:
        token = validate_integration_token(value["access_token"])
        credential = IntegrationCredentialView.parse(value["credential"])
        return token, credential
    except ValueError as exc:
        raise RuntimeError("Credential file has invalid integration metadata") from exc


def _credential_kind(path: Path, expected_api_url: str) -> str:
    value = _read_secure_json(path)
    if not isinstance(value, dict):
        raise RuntimeError("Credential file has an invalid schema")
    if set(value) == {"api_url", "access_token", "refresh_token"}:
        if value["api_url"] != expected_api_url:
            raise RuntimeError("Credential file belongs to a different API URL")
        return "legacy"
    if set(value) == {"credential_kind", "api_url", "access_token", "credential"}:
        if value["credential_kind"] != "integration":
            raise RuntimeError("Credential file has an invalid credential kind")
        if value["api_url"] != expected_api_url:
            raise RuntimeError("Credential file belongs to a different API URL")
        return "integration"
    raise RuntimeError("Credential file has an invalid schema")


def _sync_directory(parent: Path) -> None:
    if os.name != "posix":  # pragma: no cover - Windows
        return
    descriptor = os.open(parent, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _tempfile(path: Path, payload: bytes) -> Path:
    descriptor, name = tempfile.mkstemp(prefix=f".{path.name}.", dir=path.parent)
    temp_path = Path(name)
    try:
        if os.name == "posix":
            os.fchmod(descriptor, 0o600)
        with os.fdopen(descriptor, "wb") as stream:
            stream.write(payload)
            stream.flush()
            os.fsync(stream.fileno())
        return temp_path
    except BaseException:
        with suppress(OSError):
            os.close(descriptor)
        temp_path.unlink(missing_ok=True)
        raise


def _replace_credentials(path: Path, payload: bytes) -> None:
    _check_secure_file(path)
    temp_path = _tempfile(path, payload)
    try:
        _check_secure_file(path)
        os.replace(temp_path, path)
        _sync_directory(path.parent)
    finally:
        temp_path.unlink(missing_ok=True)


def _check_replace_target(path: Path) -> None:
    try:
        _check_secure_file(path)
    except FileNotFoundError:
        if path.is_symlink():
            raise RuntimeError("Credential path must be a regular file, not a symlink") from None


def _replace_provisioned(path: Path, payload: bytes) -> None:
    _check_replace_target(path)
    temp_path = _tempfile(path, payload)
    try:
        _check_replace_target(path)
        os.replace(temp_path, path)
        _sync_directory(path.parent)
    finally:
        temp_path.unlink(missing_ok=True)


def _write_private_json_file(path: Path, value: dict[str, Any]) -> None:
    resolved = _resolved_path(path)
    payload = json.dumps(value, separators=(",", ":"), ensure_ascii=False).encode("utf-8")
    if len(payload) > MAX_CREDENTIAL_BYTES:
        raise ValueError("Credential file exceeds the 16 KiB limit")
    _replace_provisioned(resolved, payload)


def _unlink_private_file(path: Path) -> None:
    _check_secure_file(path)
    path.unlink()
    _sync_directory(path.parent)


def save_credentials(path: Path, api_url: str, access_token: str, refresh_token: str) -> None:
    """Create an exclusive credential file; an existing login is never overwritten."""

    resolved = _resolved_path(path)
    base = _api_base(api_url)
    payload = _document(base, access_token, refresh_token)
    descriptor = _open_lock(resolved)
    try:
        if resolved.exists() or resolved.is_symlink():
            raise FileExistsError("Credential file already exists; remove it before logging in")
        temp_path = _tempfile(resolved, payload)
        try:
            # Hard-linking a complete fsynced temp file is an atomic exclusive
            # create: unlike os.replace it cannot clobber a concurrent login.
            os.link(temp_path, resolved, follow_symlinks=False)
            temp_path.unlink()
            _sync_directory(resolved.parent)
        finally:
            temp_path.unlink(missing_ok=True)
    finally:
        _close_lock(descriptor)


class CredentialProvisioner:
    """Hold the exclusive credential lock while writing a provisioned session."""

    def __init__(self, path: Path, api_url: str) -> None:
        self.path = _resolved_path(path)
        self.api_url = _api_base(api_url)
        self._lock_descriptor: int | None = None

    def __enter__(self) -> Self:
        if self._lock_descriptor is not None:
            raise RuntimeError("Credential provisioner is already open")
        try:
            self._lock_descriptor = _open_lock(self.path)
            _check_replace_target(self.path)
        except BaseException as exc:
            if self._lock_descriptor is not None:
                _close_lock(self._lock_descriptor)
                self._lock_descriptor = None
            if isinstance(exc, RuntimeError) and "already in use" in str(exc):
                raise CredentialBusyError(
                    "Credential file is in use; stop MCP and run pandary-mcp-login again"
                ) from None
            raise
        return self

    def _require_open(self) -> None:
        if self._lock_descriptor is None:
            raise RuntimeError("Credential provisioner is closed")

    def save_integration(
        self, access_token: str, credential: IntegrationCredentialView | dict[str, Any]
    ) -> None:
        self._require_open()
        payload = _integration_document(self.api_url, access_token, credential)
        _replace_provisioned(self.path, payload)

    def save_legacy(self, access_token: str, refresh_token: str) -> None:
        self._require_open()
        payload = _document(self.api_url, access_token, refresh_token)
        _replace_provisioned(self.path, payload)

    def close(self) -> None:
        if self._lock_descriptor is not None:
            _close_lock(self._lock_descriptor)
            self._lock_descriptor = None

    def __exit__(self, *_exc: object) -> None:
        self.close()


class CredentialStore:
    """Hold a shared integration or exclusive rotating-token lock for one session."""

    def __init__(self, path: Path, api_url: str) -> None:
        self.path = _resolved_path(path)
        self.api_url = _api_base(api_url)
        self._lock_descriptor: int | None = None
        self._closed = False
        self._poisoned = False
        self._refresh_lock = asyncio.Lock()
        self.kind = ""
        self.credential: IntegrationCredentialView | None = None
        for _attempt in range(3):
            kind = _credential_kind(self.path, self.api_url)
            descriptor = _open_lock(self.path, shared=kind == "integration")
            try:
                locked_kind = _credential_kind(self.path, self.api_url)
                if locked_kind != kind:
                    _close_lock(descriptor)
                    continue
                self._lock_descriptor = descriptor
                self.kind = kind
                if kind == "integration":
                    self._access_token, self.credential = _read_integration_credentials(
                        self.path, self.api_url
                    )
                    self._refresh_token: str | None = None
                else:
                    self._access_token, self._refresh_token = _read_credentials(
                        self.path, self.api_url
                    )
                break
            except BaseException:
                _close_lock(descriptor)
                self._lock_descriptor = None
                raise
        else:
            raise RuntimeError("Credential file changed while opening; retry MCP startup")

    def _require_usable(self) -> None:
        if self._closed:
            raise RuntimeError("Credential store is closed")
        if self._poisoned:
            raise RuntimeError(_REFRESH_ERROR)

    @property
    def access_token(self) -> str:
        self._require_usable()
        return self._access_token

    async def refresh(self, client: httpx.AsyncClient, *, rejected_access_token: str) -> bool:
        """Refresh once for a rejected token, sharing one rotation among awaiters."""

        async with self._refresh_lock:
            self._require_usable()
            if self.kind == "integration":
                raise RuntimeError(_INTEGRATION_RELOGIN_ERROR)
            if rejected_access_token != self._access_token:
                return True
            try:
                response = await client.post(
                    f"{self.api_url}/auth/refresh",
                    json={"refresh_token": self._refresh_token},
                    follow_redirects=False,
                )
                if response.status_code != 200:
                    raise RuntimeError("Refresh request was rejected")
                value: Any = response.json()
                if not isinstance(value, dict):
                    raise ValueError("Refresh response must be an object")
                access_token, refresh_token = _validate_tokens(
                    value.get("access_token"), value.get("refresh_token")
                )
                payload = _document(self.api_url, access_token, refresh_token)
                _replace_credentials(self.path, payload)
            except BaseException as exc:
                # Once the refresh was attempted, a reply or disk failure leaves
                # one-time token use uncertain. Re-login is the only safe recovery.
                self._poisoned = True
                if isinstance(exc, (asyncio.CancelledError, KeyboardInterrupt, SystemExit)):
                    raise
                raise RuntimeError(_REFRESH_ERROR) from None
            self._access_token = access_token
            self._refresh_token = refresh_token
            return True

    def close(self) -> None:
        if not self._closed and self._lock_descriptor is not None:
            _close_lock(self._lock_descriptor)
            self._lock_descriptor = None
            self._closed = True

    def __enter__(self) -> Self:
        self._require_usable()
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()
