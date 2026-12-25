"""API origin and local credential path configuration."""

from __future__ import annotations

import hashlib
import ipaddress
import json
import os
from pathlib import Path
from urllib.parse import urlsplit

from pandary.mcp_auth.errors import LoginError


def _api_base(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme not in {"http", "https"} or not parsed.hostname:
        raise ValueError("API URL must be an HTTP(S) origin or /api/v1 base")
    if parsed.username is not None or parsed.password is not None or "?" in value or "#" in value:
        raise ValueError("API URL must not contain credentials, query, or fragment")
    if parsed.path.rstrip("/") not in {"", "/api/v1"}:
        raise ValueError("API URL must end at the origin or /api/v1")
    if parsed.scheme == "http":
        try:
            loopback = ipaddress.ip_address(parsed.hostname).is_loopback
        except ValueError:
            loopback = parsed.hostname == "localhost"
        if not loopback:
            raise ValueError("API URL requires HTTPS outside loopback")
    return f"{parsed.scheme}://{parsed.netloc}/api/v1"


def _origin(api_url: str) -> str:
    parsed = urlsplit(_api_base(api_url))
    host = parsed.hostname
    if host is None:
        raise ValueError("API URL must have a host")
    host = f"[{host.lower()}]" if ":" in host else host.lower()
    port = parsed.port
    default_port = 443 if parsed.scheme == "https" else 80
    suffix = f":{port}" if port is not None and port != default_port else ""
    return f"{parsed.scheme.lower()}://{host}{suffix}"


def default_credentials_path(api_url: str, workspace: str | None, name: str) -> Path:
    xdg = os.environ.get("XDG_CONFIG_HOME")
    root = Path(xdg).expanduser() if xdg else Path.home() / ".config"
    if not root.is_absolute():
        root = Path.home() / ".config"
    identity = json.dumps(
        [_origin(api_url), workspace, name], ensure_ascii=False, separators=(",", ":")
    ).encode("utf-8")
    digest = hashlib.sha256(identity).hexdigest()[:32]
    return root / "pandary" / f"mcp-{digest}.json"


def expand_user_path(value: str | Path) -> Path:
    return Path(value).expanduser()


def _ensure_parent(path: Path, *, private: bool) -> None:
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    if not private:
        return
    details = os.lstat(path.parent)
    if not os.path.isdir(path.parent) or os.path.islink(path.parent):
        raise LoginError("Credential directory must be a real directory")
    if os.name == "posix":
        if details.st_uid != os.getuid():
            raise LoginError("Credential directory must belong to the current user")
        if details.st_mode & 0o777 != 0o700:
            os.chmod(path.parent, 0o700)
