"""Short browser approval flow for a client-held integration credential."""

import secrets
import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.config import Settings
from pandary.db.models import (
    Account,
    AuditEvent,
    AuthSession,
    IntegrationAuthorization,
    IntegrationToken,
    Workspace,
    WorkspaceMember,
)
from pandary.identity.integrations.policy import validate_scopes
from pandary.identity.integrations.tokens import create_from_hash, new_integration_secret
from pandary.identity.models import IdentityManagementError
from pandary.identity.sessions import lock_active_session
from pandary.security import token_digest

_CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
_GLOBAL_CREATION_LOCK = 673086431825341623
POLL_INTERVAL_SECONDS = 3


def canonical_origin(settings: Settings) -> str:
    return str(settings.web_origin).rstrip("/")


def normalize_user_code(raw: str) -> str:
    if len(raw) > 64:
        raise IdentityManagementError("not_found", "Authorization not found")
    compact = raw.replace("-", "").strip().upper()
    if len(compact) != 12 or any(character not in _CODE_ALPHABET for character in compact):
        raise IdentityManagementError("not_found", "Authorization not found")
    return "-".join((compact[:4], compact[4:8], compact[8:]))


def user_code_digest(code: str, settings: Settings) -> bytes:
    return token_digest(
        "integration-user-code:" + normalize_user_code(code), settings.auth_active_key
    )


async def create_authorization(
    session: AsyncSession,
    settings: Settings,
    *,
    source_host: str,
    name: str,
    scopes: list[str],
    expiry_days: int,
    workspace_slug: str | None,
) -> tuple[IntegrationAuthorization, str, str]:
    if not 1 <= len(name.strip()) <= 160:
        raise IdentityManagementError("invalid", "Invalid integration name")
    try:
        canonical_scopes = validate_scopes(scopes)
    except ValueError as error:
        raise IdentityManagementError("invalid", str(error)) from error
    if not 1 <= expiry_days <= settings.integration_token_max_lifetime_days:
        raise IdentityManagementError("invalid", "Invalid integration lifetime")
    if workspace_slug is not None and (not 1 <= len(workspace_slug) <= 80):
        raise IdentityManagementError("invalid", "Invalid workspace slug")
    now = datetime.now(UTC)
    source_digest = token_digest("integration-source:" + source_host, settings.auth_active_key)
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:key)"), {"key": _GLOBAL_CREATION_LOCK}
    )
    await session.execute(
        delete(IntegrationAuthorization).where(
            IntegrationAuthorization.expires_at < now - timedelta(days=1)
        )
    )
    source_count = await session.scalar(
        select(func.count(IntegrationAuthorization.id)).where(
            IntegrationAuthorization.source_digest == source_digest,
            IntegrationAuthorization.created_at > now - timedelta(minutes=5),
        )
    )
    pending_count = await session.scalar(
        select(func.count(IntegrationAuthorization.id)).where(
            IntegrationAuthorization.decided_at.is_(None),
            IntegrationAuthorization.expires_at > now,
        )
    )
    if (source_count or 0) >= 10 or (pending_count or 0) >= 500:
        raise IdentityManagementError("conflict", "Authorization request limit reached")
    raw_token = new_integration_secret()
    code = "-".join("".join(secrets.choice(_CODE_ALPHABET) for _ in range(4)) for _ in range(3))
    authorization = IntegrationAuthorization(
        id=uuid.uuid7(),
        candidate_token_hash=token_digest(raw_token, settings.auth_active_key),
        user_code_digest=user_code_digest(code, settings),
        source_digest=source_digest,
        name=name.strip(),
        scopes=canonical_scopes,
        expiry_days=expiry_days,
        workspace_slug=workspace_slug,
        canonical_origin=canonical_origin(settings),
        created_at=now,
        expires_at=now + timedelta(minutes=10),
    )
    session.add(authorization)
    await session.flush()
    return authorization, raw_token, code


async def find_by_user_code(
    session: AsyncSession,
    settings: Settings,
    code: str,
    *,
    lock: bool = False,
) -> IntegrationAuthorization:
    digest = user_code_digest(code, settings)
    statement = select(IntegrationAuthorization).where(
        IntegrationAuthorization.user_code_digest == digest,
        IntegrationAuthorization.canonical_origin == canonical_origin(settings),
    )
    if lock:
        statement = statement.with_for_update().execution_options(populate_existing=True)
    authorization = await session.scalar(statement)
    if authorization is None or (
        authorization.decided_at is None and authorization.expires_at <= datetime.now(UTC)
    ):
        raise IdentityManagementError("not_found", "Authorization not found")
    return authorization


def authorization_status(authorization: IntegrationAuthorization, now: datetime) -> str:
    if authorization.denied_at is not None:
        return "denied"
    if authorization.approved_session_id is not None:
        return "approved"
    if authorization.expires_at <= now:
        return "expired"
    return "pending"


async def decide_authorization(
    session: AsyncSession,
    settings: Settings,
    *,
    code: str,
    approve: bool,
    account_id: uuid.UUID,
    workspace_id: uuid.UUID,
    issuer_session_id: uuid.UUID,
) -> tuple[str, IntegrationToken | None, AuthSession | None, Workspace | None]:
    account, issuer, _ = await lock_active_session(
        session,
        account_id=account_id,
        workspace_id=workspace_id,
        session_id=issuer_session_id,
    )
    if issuer.client_kind != "web" or account.must_change_password:
        raise IdentityManagementError("forbidden", "Browser session required")
    authorization = await find_by_user_code(session, settings, code, lock=True)
    now = datetime.now(UTC)
    if authorization.denied_at is not None:
        if (
            not approve
            and authorization.decided_account_id == account_id
            and authorization.decided_workspace_id == workspace_id
        ):
            return "denied", None, None, None
        raise IdentityManagementError("conflict", "Authorization already decided")
    if authorization.approved_session_id is not None:
        if not approve:
            raise IdentityManagementError("conflict", "Authorization already decided")
        if (
            authorization.decided_account_id != account_id
            or authorization.decided_workspace_id != workspace_id
        ):
            raise IdentityManagementError("conflict", "Authorization already decided")
        result = await session.execute(
            select(IntegrationToken, AuthSession, Workspace)
            .join(AuthSession, AuthSession.id == IntegrationToken.session_id)
            .join(Workspace, Workspace.id == AuthSession.workspace_id)
            .where(AuthSession.id == authorization.approved_session_id)
        )
        row = result.one_or_none()
        if row is None or row[1].account_id != account_id or row[1].workspace_id != workspace_id:
            raise IdentityManagementError("conflict", "Authorization already decided")
        if row[1].revoked_at is not None or row[1].expires_at <= now or not row[2].is_active:
            raise IdentityManagementError("conflict", "Authorization already decided")
        return "approved", row[0], row[1], row[2]
    if authorization.expires_at <= now:
        raise IdentityManagementError("not_found", "Authorization not found")
    if not approve:
        authorization.denied_at = now
        authorization.decided_at = now
        authorization.decided_account_id = account_id
        authorization.decided_workspace_id = workspace_id
        return "denied", None, None, None
    workspace = await session.get(Workspace, workspace_id)
    if (
        workspace is None
        or not workspace.is_active
        or (
            authorization.workspace_slug is not None
            and authorization.workspace_slug != workspace.slug
        )
    ):
        raise IdentityManagementError("conflict", "Requested workspace does not match")
    token, auth_session = await create_from_hash(
        session,
        account_id=account_id,
        workspace_id=workspace_id,
        token_hash=authorization.candidate_token_hash,
        name=authorization.name,
        scopes=authorization.scopes,
        expiry_days=authorization.expiry_days,
        now=now,
    )
    authorization.approved_session_id = auth_session.id
    authorization.decided_at = now
    authorization.decided_account_id = account_id
    authorization.decided_workspace_id = workspace_id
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
    return "approved", token, auth_session, workspace


async def poll_authorization(
    session: AsyncSession,
    settings: Settings,
    *,
    device_code: str,
) -> tuple[str, IntegrationToken | None, AuthSession | None, Workspace | None]:
    if not device_code.startswith("pdy_it_") or len(device_code) > 128:
        raise IdentityManagementError("unauthorized", "Invalid authorization request")
    digest = token_digest(device_code, settings.auth_active_key)
    authorization = await session.scalar(
        select(IntegrationAuthorization)
        .where(IntegrationAuthorization.candidate_token_hash == digest)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if authorization is None or authorization.canonical_origin != canonical_origin(settings):
        raise IdentityManagementError("unauthorized", "Invalid authorization request")
    now = datetime.now(UTC)
    state = authorization_status(authorization, now)
    if state == "pending":
        if (
            authorization.last_polled_at is not None
            and authorization.last_polled_at > now - timedelta(seconds=POLL_INTERVAL_SECONDS)
        ):
            raise IdentityManagementError("conflict", "Poll again later")
        authorization.last_polled_at = now
        return state, None, None, None
    if state != "approved":
        return state, None, None, None
    result = await session.execute(
        select(IntegrationToken, AuthSession, Workspace, Account, WorkspaceMember)
        .join(AuthSession, AuthSession.id == IntegrationToken.session_id)
        .join(Workspace, Workspace.id == AuthSession.workspace_id)
        .join(Account, Account.id == AuthSession.account_id)
        .join(
            WorkspaceMember,
            (WorkspaceMember.account_id == Account.id)
            & (WorkspaceMember.workspace_id == Workspace.id),
        )
        .where(AuthSession.id == authorization.approved_session_id)
        .execution_options(populate_existing=True)
    )
    row = result.one_or_none()
    if row is None:
        return "revoked", None, None, None
    token, auth_session, workspace, account, member = row
    if (
        auth_session.revoked_at is not None
        or auth_session.expires_at <= now
        or not account.is_active
        or account.must_change_password
        or not workspace.is_active
        or member.revoked_at is not None
    ):
        return "revoked", None, None, None
    return "approved", token, auth_session, workspace
