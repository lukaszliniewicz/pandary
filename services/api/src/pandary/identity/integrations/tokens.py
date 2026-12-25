"""Account-owned integration credential issuance, listing, and revocation."""

import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import and_, case, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.config import Settings
from pandary.db.models import AuditEvent, AuthSession, IntegrationToken, Workspace
from pandary.identity.integrations.policy import validate_scopes
from pandary.identity.models import IdentityManagementError
from pandary.identity.sessions import lock_active_session
from pandary.security import token_digest

ACTIVE_TOKEN_LIMIT = 100


def new_integration_secret() -> str:
    return "pdy_it_" + secrets.token_urlsafe(32)


async def create_from_hash(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
    workspace_id: uuid.UUID,
    token_hash: bytes,
    name: str,
    scopes: list[str],
    expiry_days: int,
    now: datetime,
    token_id: uuid.UUID | None = None,
) -> tuple[IntegrationToken, AuthSession]:
    if not 1 <= len(name.strip()) <= 160:
        raise IdentityManagementError("invalid", "Invalid integration name")
    try:
        canonical_scopes = validate_scopes(scopes)
    except ValueError as error:
        raise IdentityManagementError("invalid", str(error)) from error
    if not 1 <= expiry_days <= 3650:
        raise IdentityManagementError("invalid", "Invalid integration lifetime")
    active_count = await session.scalar(
        select(func.count(IntegrationToken.id))
        .join(AuthSession, AuthSession.id == IntegrationToken.session_id)
        .where(
            AuthSession.account_id == account_id,
            AuthSession.workspace_id == workspace_id,
            AuthSession.revoked_at.is_(None),
            AuthSession.expires_at > now,
        )
    )
    if active_count is not None and active_count >= ACTIVE_TOKEN_LIMIT:
        raise IdentityManagementError("conflict", "Integration credential limit reached")
    auth_session = AuthSession(
        id=uuid.uuid7(),
        account_id=account_id,
        workspace_id=workspace_id,
        device_id=None,
        token_hash=token_hash,
        refresh_token_hash=None,
        client_kind="integration",
        expires_at=now + timedelta(days=expiry_days),
        refresh_expires_at=None,
    )
    token = IntegrationToken(
        id=token_id or uuid.uuid7(),
        session_id=auth_session.id,
        name=name.strip(),
        scopes=canonical_scopes,
    )
    session.add_all((auth_session, token))
    await session.flush()
    await session.refresh(token)
    return token, auth_session


async def create_token(
    session: AsyncSession,
    settings: Settings,
    *,
    account_id: uuid.UUID,
    workspace_id: uuid.UUID,
    issuer_session_id: uuid.UUID,
    name: str,
    scopes: list[str],
    expiry_days: int,
    token_id: uuid.UUID | None = None,
) -> tuple[IntegrationToken, AuthSession, Workspace, str]:
    account, issuer, _ = await lock_active_session(
        session,
        account_id=account_id,
        workspace_id=workspace_id,
        session_id=issuer_session_id,
    )
    if issuer.client_kind != "web" or account.must_change_password:
        raise IdentityManagementError("forbidden", "Browser session required")
    if expiry_days > settings.integration_token_max_lifetime_days:
        raise IdentityManagementError("invalid", "Invalid integration lifetime")
    workspace = await session.get(Workspace, workspace_id)
    if workspace is None or not workspace.is_active:
        raise IdentityManagementError("forbidden", "Workspace unavailable")
    if token_id is not None and await session.get(IntegrationToken, token_id) is not None:
        raise IdentityManagementError("conflict", "Integration operation already exists")
    raw = new_integration_secret()
    now = datetime.now(UTC)
    token, auth_session = await create_from_hash(
        session,
        account_id=account_id,
        workspace_id=workspace_id,
        token_hash=token_digest(raw, settings.auth_active_key),
        name=name,
        scopes=scopes,
        expiry_days=expiry_days,
        now=now,
        token_id=token_id,
    )
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            actor_account_id=account_id,
            device_id=issuer.device_id,
            action="integration.issued",
            subject_type="integration_token",
            subject_id=token.id,
            detail={
                "name": token.name,
                "scopes": token.scopes,
                "expires_at": auth_session.expires_at.isoformat(),
            },
        )
    )
    return token, auth_session, workspace, raw


async def list_tokens(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
    workspace_id: uuid.UUID,
) -> list[tuple[IntegrationToken, AuthSession, Workspace]]:
    now = datetime.now(UTC)
    result = await session.execute(
        select(IntegrationToken, AuthSession, Workspace)
        .join(AuthSession, AuthSession.id == IntegrationToken.session_id)
        .join(Workspace, Workspace.id == AuthSession.workspace_id)
        .where(AuthSession.account_id == account_id, AuthSession.workspace_id == workspace_id)
        .order_by(
            case(
                (
                    and_(AuthSession.revoked_at.is_(None), AuthSession.expires_at > now),
                    0,
                ),
                else_=1,
            ),
            IntegrationToken.created_at.desc(),
            IntegrationToken.id.desc(),
        )
        .limit(1000)
    )
    return [(token, auth_session, workspace) for token, auth_session, workspace in result.all()]


async def revoke_token(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
    workspace_id: uuid.UUID,
    issuer_session_id: uuid.UUID,
    token_id: uuid.UUID,
) -> None:
    account, issuer, _ = await lock_active_session(
        session,
        account_id=account_id,
        workspace_id=workspace_id,
        session_id=issuer_session_id,
    )
    if issuer.client_kind != "web" or account.must_change_password:
        raise IdentityManagementError("forbidden", "Browser session required")
    result = await session.execute(
        select(IntegrationToken, AuthSession)
        .join(AuthSession, AuthSession.id == IntegrationToken.session_id)
        .where(
            IntegrationToken.id == token_id,
            AuthSession.account_id == account_id,
            AuthSession.workspace_id == workspace_id,
        )
        .with_for_update(of=AuthSession)
        .execution_options(populate_existing=True)
    )
    row = result.one_or_none()
    if row is None:
        raise IdentityManagementError("not_found", "Integration credential not found")
    token, auth_session = row
    if auth_session.revoked_at is None:
        auth_session.revoked_at = datetime.now(UTC)
        session.add(
            AuditEvent(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                actor_account_id=account_id,
                device_id=issuer.device_id,
                action="integration.revoked",
                subject_type="integration_token",
                subject_id=token.id,
                detail={"name": token.name, "scopes": token.scopes},
            )
        )
