import hmac
import uuid
from collections.abc import AsyncIterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Annotated, Literal

from fastapi import Depends, HTTPException, Request, Security, status
from fastapi.security import APIKeyCookie, HTTPAuthorizationCredentials, HTTPBearer
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker
from sqlalchemy.orm.exc import StaleDataError

from pandary.config import Settings
from pandary.db.models import (
    Account,
    AuthSession,
    Device,
    IntegrationToken,
    Workspace,
    WorkspaceMember,
)
from pandary.identity.integrations.policy import (
    integration_transport_allowed,
    route_allowed,
    validate_scopes,
)
from pandary.security import token_digest

browser_session_scheme = APIKeyCookie(
    name="pandary_session",
    scheme_name="BrowserSession",
    auto_error=False,
)
mobile_bearer_scheme = HTTPBearer(scheme_name="MobileBearer", auto_error=False)


@dataclass(frozen=True, slots=True)
class Principal:
    account_id: uuid.UUID
    workspace_id: uuid.UUID
    session_id: uuid.UUID
    device_id: uuid.UUID | None
    role: Literal["owner", "admin", "member"]
    client_kind: Literal["web", "mobile", "integration"]
    must_change_password: bool
    authentication_method: Literal["cookie", "bearer"]


def settings_dependency(request: Request) -> Settings:
    settings: Settings = request.app.state.settings
    return settings


async def database_session(request: Request) -> AsyncIterator[AsyncSession]:
    factory: async_sessionmaker[AsyncSession] = request.app.state.session_factory
    async with factory() as session:
        yield session


DatabaseSession = Annotated[AsyncSession, Depends(database_session)]
SettingsDependency = Annotated[Settings, Depends(settings_dependency)]


async def require_principal(
    request: Request,
    session: DatabaseSession,
    settings: SettingsDependency,
    _documented_cookie: Annotated[str | None, Security(browser_session_scheme)],
    _documented_bearer: Annotated[
        HTTPAuthorizationCredentials | None,
        Security(mobile_bearer_scheme),
    ],
) -> Principal:
    authorization = request.headers.get("authorization")
    authentication_method: Literal["cookie", "bearer"]
    if authorization is not None and authorization.lower().startswith("bearer "):
        raw_token = authorization[7:].strip()
        authentication_method = "bearer"
    else:
        raw_token = request.cookies.get(settings.session_cookie_name, "")
        authentication_method = "cookie"
    if not raw_token:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED, detail="Authentication required"
        )

    digest = token_digest(raw_token, settings.auth_active_key)
    result = await session.execute(
        select(AuthSession, Account, WorkspaceMember, Device, Workspace, IntegrationToken)
        .join(Account, Account.id == AuthSession.account_id)
        .join(
            WorkspaceMember,
            (WorkspaceMember.workspace_id == AuthSession.workspace_id)
            & (WorkspaceMember.account_id == AuthSession.account_id),
        )
        .outerjoin(
            Device,
            (Device.id == AuthSession.device_id)
            & (Device.workspace_id == AuthSession.workspace_id)
            & (Device.account_id == AuthSession.account_id),
        )
        .join(Workspace, Workspace.id == AuthSession.workspace_id)
        .outerjoin(IntegrationToken, IntegrationToken.session_id == AuthSession.id)
        .where(
            AuthSession.token_hash == digest,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > datetime.now(UTC),
            Account.is_active,
            WorkspaceMember.revoked_at.is_(None),
        )
    )
    row = result.one_or_none()
    if row is None:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session")
    auth_session, account, membership, device, workspace, integration_token = row
    if auth_session.device_id is not None and (device is None or device.revoked_at is not None):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Device revoked")
    if auth_session.client_kind == "integration":
        if (
            not integration_transport_allowed(authentication_method)
            or not raw_token.startswith("pdy_it_")
            or not workspace.is_active
            or account.must_change_password
            or auth_session.device_id is not None
            or auth_session.refresh_token_hash is not None
            or integration_token is None
        ):
            raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session")
        route = request.scope.get("route")
        route_path = getattr(route, "path", "")
        try:
            scopes = validate_scopes(integration_token.scopes)
        except TypeError, ValueError:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session"
            ) from None
        if not route_allowed(request.method, route_path, scopes):
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail={
                    "code": "integration_scope_required",
                    "message": "This integration credential cannot access this operation.",
                },
            )

    workspace_context = request.headers.get("X-Pandary-Workspace-Id")
    if workspace_context is not None:
        try:
            requested_workspace_id = uuid.UUID(workspace_context)
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Invalid workspace context",
            ) from error
        if requested_workspace_id != auth_session.workspace_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail={
                    "code": "workspace_context_mismatch",
                    "message": (
                        "The browser workspace changed. Return to the capture workspace "
                        "before syncing."
                    ),
                },
            )

    request.state.operational_workspace_id = auth_session.workspace_id
    now = datetime.now(UTC)
    touch_before = now.timestamp() - settings.authentication_touch_interval_seconds
    if auth_session.last_used_at is None or auth_session.last_used_at.timestamp() < touch_before:
        try:
            # Refresh and deletion also take the session before its device.
            auth_session.last_used_at = now
            await session.flush()
            if device is not None:
                device.last_seen_at = now
            await session.commit()
        except StaleDataError:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid session"
            ) from None
    return Principal(
        account_id=account.id,
        workspace_id=auth_session.workspace_id,
        session_id=auth_session.id,
        device_id=auth_session.device_id,
        role=membership.role,
        client_kind=auth_session.client_kind,
        must_change_password=account.must_change_password,
        authentication_method=authentication_method,
    )


RawPrincipalDependency = Annotated[Principal, Depends(require_principal)]


async def require_password_ready(principal: RawPrincipalDependency) -> Principal:
    if principal.must_change_password:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Password change required",
        )
    return principal


PrincipalDependency = Annotated[Principal, Depends(require_password_ready)]


async def require_csrf(
    request: Request,
    principal: PrincipalDependency,
    settings: SettingsDependency,
) -> Principal:
    if principal.authentication_method == "bearer":
        return principal
    cookie_token = request.cookies.get(settings.csrf_cookie_name, "")
    header_token = request.headers.get("x-csrf-token", "")
    if not cookie_token or not header_token or not hmac.compare_digest(cookie_token, header_token):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF token required")
    return principal


CsrfPrincipal = Annotated[Principal, Depends(require_csrf)]


async def require_raw_csrf(
    request: Request,
    principal: RawPrincipalDependency,
    settings: SettingsDependency,
) -> Principal:
    if principal.authentication_method == "bearer":
        return principal
    cookie_token = request.cookies.get(settings.csrf_cookie_name, "")
    header_token = request.headers.get("x-csrf-token", "")
    if not cookie_token or not header_token or not hmac.compare_digest(cookie_token, header_token):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="CSRF token required")
    return principal


RawCsrfPrincipal = Annotated[Principal, Depends(require_raw_csrf)]


def role_allows(actual: str, minimum: str) -> bool:
    rank = {"member": 1, "admin": 2, "owner": 3}
    return rank.get(actual, 0) >= rank[minimum]


async def require_admin(principal: PrincipalDependency) -> Principal:
    if not role_allows(principal.role, "admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator required")
    return principal


async def require_admin_csrf(principal: CsrfPrincipal) -> Principal:
    if not role_allows(principal.role, "admin"):
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Administrator required")
    return principal


async def require_owner_csrf(principal: CsrfPrincipal) -> Principal:
    if principal.role != "owner":
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail="Owner required")
    return principal


AdminPrincipal = Annotated[Principal, Depends(require_admin)]
AdminCsrfPrincipal = Annotated[Principal, Depends(require_admin_csrf)]
OwnerCsrfPrincipal = Annotated[Principal, Depends(require_owner_csrf)]
