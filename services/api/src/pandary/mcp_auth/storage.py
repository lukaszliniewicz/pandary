"""Private pending-authorization storage adjacent to an MCP credential file."""

from __future__ import annotations

from pathlib import Path

from pandary.mcp_auth.models import PendingAuthorization
from pandary.mcp_credentials import (
    _read_secure_json,
    _unlink_private_file,
    _write_private_json_file,
)


def pending_path(credentials_path: Path) -> Path:
    return Path(f"{credentials_path}.pending")


def read_pending(path: Path, *, expected_api_url: str) -> PendingAuthorization:
    value = _read_secure_json(path)
    try:
        return PendingAuthorization.parse(value, expected_api_url=expected_api_url)
    except ValueError as exc:
        raise RuntimeError("Pending authorization has invalid local metadata") from exc


def write_pending(path: Path, pending: PendingAuthorization) -> None:
    _write_private_json_file(path, pending.to_dict())


def remove_pending(path: Path) -> None:
    if path.exists() or path.is_symlink():
        _unlink_private_file(path)
