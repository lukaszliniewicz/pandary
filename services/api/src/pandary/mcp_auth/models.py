"""Strict local models for non-refreshable integration credentials."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any
from uuid import UUID

MAX_DOCUMENT_BYTES = 16 * 1024
INTEGRATION_TOKEN_RE = re.compile(r"^pdy_it_[A-Za-z0-9_-]{43}$")
USER_CODE_RE = re.compile(r"^[A-Z0-9]{4}(?:-[A-Z0-9]{4}){2}$")
ALLOWED_SCOPES = frozenset(
    {"catalogue:read", "catalogue:write", "capture:write", "processing:run", "review:write"}
)
VIEW_FIELDS = frozenset(
    {
        "id",
        "name",
        "scopes",
        "workspace_id",
        "workspace_slug",
        "created_at",
        "last_used_at",
        "expires_at",
        "revoked_at",
    }
)
PENDING_FIELDS = frozenset(
    {
        "api_url",
        "device_code",
        "user_code",
        "verification_uri_complete",
        "expires_at",
        "interval",
        "name",
        "scopes",
        "workspace_slug",
    }
)


def parse_timestamp(value: object, field: str) -> datetime:
    if not isinstance(value, str) or not value or value != value.strip():
        raise ValueError(f"{field} must be an ISO timestamp")
    try:
        parsed = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError as exc:
        raise ValueError(f"{field} must be an ISO timestamp") from exc
    if parsed.tzinfo is None or parsed.utcoffset() is None:
        raise ValueError(f"{field} must include a timezone")
    return parsed.astimezone(UTC)


def validate_integration_token(value: object) -> str:
    if not isinstance(value, str) or not INTEGRATION_TOKEN_RE.fullmatch(value):
        raise ValueError("Integration token has an invalid format")
    return value


def _uuid(value: object, field: str) -> str:
    if not isinstance(value, str) or value != value.strip():
        raise ValueError(f"{field} must be a UUID")
    try:
        UUID(value)
    except ValueError as exc:
        raise ValueError(f"{field} must be a UUID") from exc
    return value


def _bounded_text(value: object, field: str, *, maximum: int) -> str:
    if (
        not isinstance(value, str)
        or not value
        or value != value.strip()
        or len(value) > maximum
        or any(ord(char) < 32 or ord(char) == 127 for char in value)
    ):
        raise ValueError(f"{field} must be a bounded non-empty string")
    return value


def validate_scopes(value: object) -> tuple[str, ...]:
    if not isinstance(value, list) or not value:
        raise ValueError("Credential scopes must be a non-empty array")
    scopes: list[str] = []
    for scope in value:
        if not isinstance(scope, str) or scope not in ALLOWED_SCOPES or scope in scopes:
            raise ValueError("Credential scopes contain an invalid value")
        scopes.append(scope)
    if "catalogue:read" not in scopes:
        raise ValueError("Credential scopes must include catalogue:read")
    return tuple(scopes)


@dataclass(frozen=True, slots=True)
class IntegrationCredentialView:
    id: str
    name: str
    scopes: tuple[str, ...]
    workspace_id: str
    workspace_slug: str
    created_at: str
    last_used_at: str | None
    expires_at: str
    revoked_at: str | None

    @classmethod
    def parse(cls, value: object) -> IntegrationCredentialView:
        if not isinstance(value, dict) or set(value) != VIEW_FIELDS:
            raise ValueError("Integration credential has an invalid schema")
        created_at = _bounded_text(value["created_at"], "created_at", maximum=80)
        expires_at = _bounded_text(value["expires_at"], "expires_at", maximum=80)
        parse_timestamp(created_at, "created_at")
        parse_timestamp(expires_at, "expires_at")
        last_used = value["last_used_at"]
        revoked = value["revoked_at"]
        if last_used is not None:
            last_used = _bounded_text(last_used, "last_used_at", maximum=80)
            parse_timestamp(last_used, "last_used_at")
        if revoked is not None:
            revoked = _bounded_text(revoked, "revoked_at", maximum=80)
            parse_timestamp(revoked, "revoked_at")
        return cls(
            id=_uuid(value["id"], "id"),
            name=_bounded_text(value["name"], "name", maximum=160),
            scopes=validate_scopes(value["scopes"]),
            workspace_id=_uuid(value["workspace_id"], "workspace_id"),
            workspace_slug=_bounded_text(value["workspace_slug"], "workspace_slug", maximum=80),
            created_at=created_at,
            last_used_at=last_used,
            expires_at=expires_at,
            revoked_at=revoked,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "name": self.name,
            "scopes": list(self.scopes),
            "workspace_id": self.workspace_id,
            "workspace_slug": self.workspace_slug,
            "created_at": self.created_at,
            "last_used_at": self.last_used_at,
            "expires_at": self.expires_at,
            "revoked_at": self.revoked_at,
        }


@dataclass(frozen=True, slots=True)
class PendingAuthorization:
    api_url: str
    device_code: str = field(repr=False)
    user_code: str
    verification_uri_complete: str
    expires_at: str
    interval: int
    name: str
    scopes: tuple[str, ...]
    workspace_slug: str | None

    @classmethod
    def parse(cls, value: object, *, expected_api_url: str) -> PendingAuthorization:
        if not isinstance(value, dict) or set(value) != PENDING_FIELDS:
            raise ValueError("Pending authorization has an invalid schema")
        api_url = _bounded_text(value["api_url"], "api_url", maximum=2048)
        if api_url != expected_api_url:
            raise ValueError("Pending authorization belongs to a different API URL")
        device_code = validate_integration_token(value["device_code"])
        user_code = value["user_code"]
        if not isinstance(user_code, str) or not USER_CODE_RE.fullmatch(user_code):
            raise ValueError("Pending authorization has an invalid user code")
        verification = _bounded_text(
            value["verification_uri_complete"], "verification_uri_complete", maximum=4096
        )
        expires_at = _bounded_text(value["expires_at"], "expires_at", maximum=80)
        parse_timestamp(expires_at, "expires_at")
        interval = value["interval"]
        if not isinstance(interval, int) or isinstance(interval, bool) or interval != 3:
            raise ValueError("Pending authorization has an invalid poll interval")
        name = _bounded_text(value["name"], "name", maximum=160)
        scopes = validate_scopes(value["scopes"])
        workspace = value["workspace_slug"]
        if workspace is not None:
            workspace = _bounded_text(workspace, "workspace_slug", maximum=80)
        return cls(
            api_url=api_url,
            device_code=device_code,
            user_code=user_code,
            verification_uri_complete=verification,
            expires_at=expires_at,
            interval=interval,
            name=name,
            scopes=scopes,
            workspace_slug=workspace,
        )

    def to_dict(self) -> dict[str, Any]:
        return {
            "api_url": self.api_url,
            "device_code": self.device_code,
            "user_code": self.user_code,
            "verification_uri_complete": self.verification_uri_complete,
            "expires_at": self.expires_at,
            "interval": self.interval,
            "name": self.name,
            "scopes": list(self.scopes),
            "workspace_slug": self.workspace_slug,
        }
