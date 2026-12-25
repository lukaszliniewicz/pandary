"""HTTP adapters for integration credentials and browser authorization."""

import uuid
from collections.abc import Callable, Coroutine
from datetime import UTC, datetime
from typing import Any, Literal, cast
from urllib.parse import quote

from fastapi import APIRouter, HTTPException, Request, Response, status
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from pandary.api.integration_models import (
    AuthorizationBrowserView,
    AuthorizationDecisionRequest,
    AuthorizationDecisionView,
    AuthorizationPollRequest,
    AuthorizationPollView,
    AuthorizationRequest,
    CreatedCredentialView,
    CredentialRequest,
    IntegrationCredentialView,
    StartedAuthorizationView,
    credential_view,
)
from pandary.db.models import AuthSession, IntegrationToken, Workspace
from pandary.dependencies import (
    CsrfPrincipal,
    DatabaseSession,
    Principal,
    PrincipalDependency,
    RawPrincipalDependency,
    SettingsDependency,
)
from pandary.identity.client_address import client_network, request_client_address
from pandary.identity.integrations.authorizations import (
    POLL_INTERVAL_SECONDS,
    authorization_status,
    canonical_origin,
    create_authorization,
    decide_authorization,
    find_by_user_code,
    normalize_user_code,
    poll_authorization,
)
from pandary.identity.integrations.tokens import create_token, list_tokens, revoke_token
from pandary.identity.models import IdentityManagementError


class NoStoreRoute(APIRoute):
    """Keep credential and approval replies uncacheable, including client errors."""

    def get_route_handler(self) -> Callable[[Request], Coroutine[Any, Any, Response]]:
        handler = super().get_route_handler()

        async def no_store(request: Request) -> Response:
            try:
                result = await handler(request)
            except RequestValidationError:
                return JSONResponse(
                    status_code=422,
                    content={"detail": "Invalid integration request"},
                    headers={"Cache-Control": "no-store"},
                )
            except HTTPException as error:
                raise HTTPException(
                    status_code=error.status_code,
                    detail=error.detail,
                    headers={**(error.headers or {}), "Cache-Control": "no-store"},
                ) from error
            result.headers["Cache-Control"] = "no-store"
            return result

        return no_store


credentials_router = APIRouter(
    prefix="/integrations", tags=["integrations"], route_class=NoStoreRoute
)
authorizations_router = APIRouter(
    prefix="/integration-authorizations", tags=["integrations"], route_class=NoStoreRoute
)


def _browser(principal: Principal) -> None:
    if principal.client_kind != "web" or principal.authentication_method != "cookie":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Browser session required",
            headers={"Cache-Control": "no-store"},
        )


def _error(error: IdentityManagementError) -> HTTPException:
    code = {
        "invalid": 422,
        "not_found": 404,
        "conflict": 409,
        "forbidden": 403,
        "unauthorized": 401,
    }[error.code]
    return HTTPException(
        status_code=code,
        detail=error.message,
        headers={"Cache-Control": "no-store"},
    )


@credentials_router.get("", response_model=list[IntegrationCredentialView])
async def get_credentials(
    response: Response,
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> list[IntegrationCredentialView]:
    response.headers["Cache-Control"] = "no-store"
    _browser(principal)
    rows = await list_tokens(
        session, account_id=principal.account_id, workspace_id=principal.workspace_id
    )
    return [
        credential_view(token, auth_session, workspace) for token, auth_session, workspace in rows
    ]


@credentials_router.get("/current", response_model=IntegrationCredentialView)
async def current_credential(
    response: Response,
    principal: RawPrincipalDependency,
    session: DatabaseSession,
) -> IntegrationCredentialView:
    response.headers["Cache-Control"] = "no-store"
    if principal.client_kind != "integration" or principal.authentication_method != "bearer":
        raise HTTPException(
            status_code=404,
            detail="Integration credential not found",
            headers={"Cache-Control": "no-store"},
        )
    row = (
        await session.execute(
            select(IntegrationToken, AuthSession, Workspace)
            .join(AuthSession, AuthSession.id == IntegrationToken.session_id)
            .join(Workspace, Workspace.id == AuthSession.workspace_id)
            .where(AuthSession.id == principal.session_id)
        )
    ).one_or_none()
    if row is None:
        raise HTTPException(status_code=404, detail="Integration credential not found")
    return credential_view(*row)


@credentials_router.post(
    "", response_model=CreatedCredentialView, status_code=status.HTTP_201_CREATED
)
async def issue_credential(
    payload: CredentialRequest,
    response: Response,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> CreatedCredentialView:
    response.headers["Cache-Control"] = "no-store"
    _browser(principal)
    try:
        token, auth_session, workspace, raw = await create_token(
            session,
            settings,
            account_id=principal.account_id,
            workspace_id=principal.workspace_id,
            issuer_session_id=principal.session_id,
            name=payload.name,
            scopes=payload.scopes,
            expiry_days=payload.expires_in_days or settings.integration_token_default_lifetime_days,
            token_id=payload.id,
        )
        await session.commit()
    except IdentityManagementError as error:
        raise _error(error) from error
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=409,
            detail="Integration operation already exists",
            headers={"Cache-Control": "no-store"},
        ) from error
    return CreatedCredentialView(
        credential=credential_view(token, auth_session, workspace), access_token=raw
    )


@credentials_router.post("/{token_id}/revoke", status_code=status.HTTP_204_NO_CONTENT)
async def revoke_credential(
    token_id: uuid.UUID,
    response: Response,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> None:
    response.headers["Cache-Control"] = "no-store"
    _browser(principal)
    try:
        await revoke_token(
            session,
            account_id=principal.account_id,
            workspace_id=principal.workspace_id,
            issuer_session_id=principal.session_id,
            token_id=token_id,
        )
    except IdentityManagementError as error:
        raise _error(error) from error
    await session.commit()


@authorizations_router.post(
    "", response_model=StartedAuthorizationView, status_code=status.HTTP_201_CREATED
)
async def start_authorization(
    payload: AuthorizationRequest,
    request: Request,
    response: Response,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> StartedAuthorizationView:
    response.headers["Cache-Control"] = "no-store"
    source_host = client_network(request_client_address(request, settings.trusted_proxy_networks))
    try:
        authorization, raw, code = await create_authorization(
            session,
            settings,
            source_host=source_host,
            name=payload.name,
            scopes=payload.scopes,
            expiry_days=payload.expires_in_days or settings.integration_token_default_lifetime_days,
            workspace_slug=payload.workspace_slug,
        )
    except IdentityManagementError as error:
        if error.code == "conflict":
            raise HTTPException(
                status_code=429,
                detail=error.message,
                headers={"Cache-Control": "no-store", "Retry-After": "300"},
            ) from error
        raise _error(error) from error
    await session.commit()
    verification_uri = canonical_origin(settings) + "/account/integrations/approve"
    return StartedAuthorizationView(
        device_code=raw,
        user_code=code,
        verification_uri=verification_uri,
        verification_uri_complete=verification_uri + "?code=" + quote(code),
        expires_at=authorization.expires_at,
        interval=POLL_INTERVAL_SECONDS,
    )


@authorizations_router.post("/poll", response_model=AuthorizationPollView)
async def poll(
    payload: AuthorizationPollRequest,
    response: Response,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> AuthorizationPollView:
    response.headers["Cache-Control"] = "no-store"
    try:
        state, token, auth_session, workspace = await poll_authorization(
            session,
            settings,
            device_code=payload.device_code,
        )
    except IdentityManagementError as error:
        if error.code == "conflict":
            raise HTTPException(
                status_code=429,
                detail=error.message,
                headers={"Cache-Control": "no-store", "Retry-After": "3"},
            ) from error
        raise _error(error) from error
    await session.commit()
    view = (
        credential_view(token, auth_session, workspace)
        if token is not None and auth_session is not None and workspace is not None
        else None
    )
    return AuthorizationPollView(
        status=cast(Literal["pending", "approved", "denied", "expired", "revoked"], state),
        credential=view,
    )


@authorizations_router.get("/{user_code}", response_model=AuthorizationBrowserView)
async def get_authorization(
    user_code: str,
    response: Response,
    principal: PrincipalDependency,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> AuthorizationBrowserView:
    response.headers["Cache-Control"] = "no-store"
    _browser(principal)
    try:
        normalized = normalize_user_code(user_code)
        authorization = await find_by_user_code(session, settings, normalized)
    except IdentityManagementError as error:
        raise _error(error) from error
    state = authorization_status(authorization, datetime.now(UTC))
    return AuthorizationBrowserView(
        user_code=normalized,
        name=authorization.name,
        scopes=authorization.scopes,
        expires_in_days=authorization.expiry_days,
        workspace_slug=authorization.workspace_slug,
        expires_at=authorization.expires_at,
        status=cast(Literal["pending", "approved", "denied", "expired", "revoked"], state),
    )


@authorizations_router.post("/{user_code}/decide", response_model=AuthorizationDecisionView)
async def decide(
    user_code: str,
    payload: AuthorizationDecisionRequest,
    response: Response,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> AuthorizationDecisionView:
    response.headers["Cache-Control"] = "no-store"
    _browser(principal)
    try:
        state, token, auth_session, workspace = await decide_authorization(
            session,
            settings,
            code=user_code,
            approve=payload.approve,
            account_id=principal.account_id,
            workspace_id=principal.workspace_id,
            issuer_session_id=principal.session_id,
        )
    except IdentityManagementError as error:
        raise _error(error) from error
    await session.commit()
    view = (
        credential_view(token, auth_session, workspace)
        if token is not None and auth_session is not None and workspace is not None
        else None
    )
    return AuthorizationDecisionView(
        status=cast(Literal["approved", "denied"], state), credential=view
    )
