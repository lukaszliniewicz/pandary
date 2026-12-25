"""Safe CLI authentication errors and result metadata."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path


class LoginError(ValueError):
    """A safe, user-facing provisioning error without response payloads."""


class LoginHttpError(LoginError):
    def __init__(self, action: str, status: int) -> None:
        super().__init__(
            f"Pandary {action} redirected the request; check the configured server"
            if 300 <= status < 400
            else f"Pandary {action} failed (HTTP {status})"
        )
        self.status_code = status


@dataclass(frozen=True, slots=True)
class LoginResult:
    path: Path
    account: str
    workspace: str
    expires_at: str
