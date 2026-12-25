"""Typed public responses for integration credentials and approvals."""

import uuid
from datetime import datetime
from typing import Literal

from pydantic import BaseModel, ConfigDict, Field

from pandary.db.models import AuthSession, IntegrationToken, Workspace


class CredentialRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=160)
    # One distinct entry per valid integration scope.
    scopes: list[str] = Field(
        default_factory=lambda: ["catalogue:read"], min_length=1, max_length=5
    )
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)


class AuthorizationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    name: str = Field(min_length=1, max_length=160)
    # One distinct entry per valid integration scope.
    scopes: list[str] = Field(
        default_factory=lambda: ["catalogue:read"], min_length=1, max_length=5
    )
    expires_in_days: int | None = Field(default=None, ge=1, le=3650)
    workspace_slug: str | None = Field(default=None, min_length=1, max_length=80)


class AuthorizationPollRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    device_code: str = Field(min_length=1, max_length=128)


class AuthorizationDecisionRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")
    approve: bool


class IntegrationCredentialView(BaseModel):
    id: uuid.UUID
    name: str
    scopes: list[str]
    workspace_id: uuid.UUID
    workspace_slug: str
    created_at: datetime
    last_used_at: datetime | None
    expires_at: datetime
    revoked_at: datetime | None


def credential_view(
    token: IntegrationToken,
    auth_session: AuthSession,
    workspace: Workspace,
) -> IntegrationCredentialView:
    return IntegrationCredentialView(
        id=token.id,
        name=token.name,
        scopes=token.scopes,
        workspace_id=workspace.id,
        workspace_slug=workspace.slug,
        created_at=token.created_at,
        last_used_at=auth_session.last_used_at,
        expires_at=auth_session.expires_at,
        revoked_at=auth_session.revoked_at,
    )


class CreatedCredentialView(BaseModel):
    credential: IntegrationCredentialView
    access_token: str


class StartedAuthorizationView(BaseModel):
    device_code: str
    user_code: str
    verification_uri: str
    verification_uri_complete: str
    expires_at: datetime
    interval: int


class AuthorizationPollView(BaseModel):
    status: Literal["pending", "approved", "denied", "expired", "revoked"]
    credential: IntegrationCredentialView | None


class AuthorizationBrowserView(BaseModel):
    user_code: str
    name: str
    scopes: list[str]
    expires_in_days: int
    workspace_slug: str | None
    expires_at: datetime
    status: Literal["pending", "approved", "denied", "expired", "revoked"]


class AuthorizationDecisionView(BaseModel):
    status: Literal["approved", "denied"]
    credential: IntegrationCredentialView | None
