"""Safe values shared by identity management service and API adapters."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal
from uuid import UUID

type AssignableRole = Literal["admin", "member"]
type MembershipRole = Literal["owner", "admin", "member"]


@dataclass(frozen=True, slots=True)
class WorkspaceAdministrator:
    account_id: UUID
    workspace_id: UUID
    role: Literal["owner", "admin"]
    device_id: UUID | None = None


@dataclass(frozen=True, slots=True)
class LocalOperator:
    """Trusted local operator authority without an impersonated account."""


type IdentityAuthority = WorkspaceAdministrator | LocalOperator


class IdentityManagementError(Exception):
    """A safe, user-facing identity operation failure."""

    def __init__(
        self,
        code: Literal["invalid", "not_found", "conflict", "forbidden", "unauthorized"],
        message: str,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class MembershipInfo:
    id: UUID
    workspace_id: UUID
    workspace_slug: str
    workspace_name: str
    role: MembershipRole
    active: bool
    version: int


@dataclass(frozen=True, slots=True)
class AccountInfo:
    id: UUID
    email: str
    display_name: str | None
    active: bool
    system_admin: bool
    must_change_password: bool
    memberships: tuple[MembershipInfo, ...]
    deleted: bool = False


@dataclass(frozen=True, slots=True)
class RevocationCounts:
    sessions: int
    pairing_grants: int


def normalize_email(value: str) -> str:
    """Return the same normalized address and validation errors as the API."""
    normalized = value.strip().casefold()
    if len(normalized) > 320 or normalized.count("@") != 1:
        raise ValueError("Enter a valid email address")
    local, domain = normalized.split("@", 1)
    if not local or "." not in domain or domain.startswith(".") or domain.endswith("."):
        raise ValueError("Enter a valid email address")
    return normalized


def validate_password(value: str) -> None:
    """Apply the API password bounds without retaining or echoing the value."""
    if not 10 <= len(value) <= 1024:
        raise IdentityManagementError("invalid", "Password must be between 10 and 1024 characters")
