"""Forgotten-password mail: one link per account, never a sign-in by itself."""

from __future__ import annotations

import asyncio
import hmac
import logging
import random
import secrets
import uuid
from datetime import UTC, datetime, timedelta

from fastapi import APIRouter, BackgroundTasks, HTTPException, Request, Response, status
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import delete, select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pandary.api.account_confirmation import (
    audit_identity,
    client_scope,
    record_network_failure,
    too_many_attempts,
)
from pandary.api.auth import (
    _authentication_keys,
    _normalize_email,
    _open_network_counter,
    _require_human_verification,
)
from pandary.config import Settings
from pandary.db.models import Account, PasswordResetToken, WorkspaceMember
from pandary.dependencies import DatabaseSession, SettingsDependency
from pandary.identity.accounts import reset_locked_password
from pandary.identity.models import IdentityManagementError, validate_password
from pandary.identity.sessions import lock_account
from pandary.identity.sign_in_guard import (
    KNOWN_DEVICE_COOKIE_PREFIX,
    add_failure,
    is_known_device,
    lock_counter,
)
from pandary.mail import (
    MAIL_SLOT_WAIT_SECONDS,
    MailConfig,
    MailError,
    mail_slot,
    send_mail,
)
from pandary.security import token_digest

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/auth", tags=["authentication"])

RESET_TOKEN_LIFETIME = timedelta(minutes=30)
RESET_MAIL_LIMIT = 3
RESET_MAIL_WINDOW_SECONDS = int(RESET_TOKEN_LIFETIME.total_seconds())
_RESET_COUNTER_KIND = "password_reset_mail"
_REQUEST_COUNTER_KIND = "password_reset_request"
_ACCEPTED = "If that address belongs to an account, a reset link is on its way."
KNOWN_DEVICE_COOKIE_LIMIT = 10
RESET_DELAY_MIN_SECONDS = 0.5
RESET_DELAY_MAX_SECONDS = 2.0
_HEX_DIGITS = frozenset("0123456789abcdef")


class PasswordResetRequest(BaseModel):
    email: str
    verification: str | None = Field(
        default=None,
        min_length=1,
        max_length=2048,
        description="A human-verification token, such as a Turnstile response, when asked for.",
    )

    _validate_email = field_validator("email")(_normalize_email)


class PasswordResetAccepted(BaseModel):
    detail: str = _ACCEPTED


class PasswordResetConfirm(BaseModel):
    token: str = Field(min_length=1, max_length=512)
    new_password: str = Field(min_length=10, max_length=1024)


def _mail_not_configured() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "mail_not_configured",
            "message": "This Pandary installation cannot send mail yet.",
        },
    )


def _invalid_token() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_400_BAD_REQUEST,
        detail={
            "code": "reset_token_invalid",
            "message": "This reset link is invalid or has expired.",
        },
    )


def _reset_text(link: str) -> str:
    return (
        "Someone asked to reset the password of your Pandary account.\n\n"
        f"Open this link within 30 minutes: {link}\n\n"
        "If this was not you, ignore this message. Your password stays unchanged."
    )


async def _send_reset_mail(
    config: MailConfig,
    to: str,
    link: str,
    *,
    slot_held: bool,
) -> None:
    try:
        await send_mail(
            config,
            to,
            "Pandary: reset your password",
            _reset_text(link),
            slot_held=slot_held,
        )
    except MailError as error:
        logger.warning("A password reset mail was not sent: %s", error.failure)


async def _send_changed_mail(config: MailConfig, to: str) -> None:
    try:
        async with mail_slot(wait_seconds=MAIL_SLOT_WAIT_SECONDS):
            await send_mail(
                config,
                to,
                "Pandary: your password was changed",
                (
                    "Your Pandary password was changed by a reset link, and every "
                    "signed-in session has ended.\n\n"
                    "If this was not you, ask the server operator for help."
                ),
                slot_held=True,
            )
    except MailError as error:
        logger.warning("A password changed mail was not sent: %s", error.failure)


def _known_device_cookie_account(name: str, value: str) -> uuid.UUID | None:
    """Check the cookie's own format before it can cause any database work."""
    suffix = name[len(KNOWN_DEVICE_COOKIE_PREFIX) :]
    if len(suffix) != 32 or any(character not in _HEX_DIGITS for character in suffix):
        return None
    parts = value.split(".")
    if len(parts) != 4 or parts[0] != "v1" or len(value) > 160:
        return None
    if parts[1] != suffix or not parts[2].isdigit() or not parts[3]:
        return None
    return uuid.UUID(hex=suffix)


async def _known_device(
    session: AsyncSession,
    http_request: Request,
    *,
    settings: Settings,
    now: datetime,
) -> bool:
    """Check the signed value against the account each known-browser cookie names."""
    candidates: list[tuple[uuid.UUID, str]] = []
    seen = 0
    for name, value in http_request.cookies.items():
        if not name.startswith(KNOWN_DEVICE_COOKIE_PREFIX):
            continue
        if seen >= KNOWN_DEVICE_COOKIE_LIMIT:
            break
        seen += 1
        account_id = _known_device_cookie_account(name, value)
        if account_id is not None:
            candidates.append((account_id, value))
    if not candidates:
        return False
    accounts = {
        account.id: account
        for account in await session.scalars(
            select(Account).where(Account.id.in_({identifier for identifier, _ in candidates}))
        )
    }
    auth_keys = _authentication_keys(settings)
    return any(
        is_known_device(value, accounts.get(identifier), auth_keys=auth_keys, now=now)
        for identifier, value in candidates
    )


def _reset_delay() -> float:
    return random.uniform(RESET_DELAY_MIN_SECONDS, RESET_DELAY_MAX_SECONDS)


async def _prepare_reset_after_delay(
    factory: async_sessionmaker[AsyncSession],
    *,
    normalized: str,
    settings: Settings,
) -> None:
    await asyncio.sleep(_reset_delay())
    await _prepare_reset(factory, normalized=normalized, settings=settings)


async def _prepare_reset(
    factory: async_sessionmaker[AsyncSession],
    *,
    normalized: str,
    settings: Settings,
) -> None:
    """Find the account, replace its token and mail it, after the answer was sent."""
    config = settings.mail_config
    if config is None:
        return
    raw_token = secrets.token_urlsafe(32)
    try:
        async with mail_slot():
            should_send = False
            recipient = ""
            async with factory() as session:
                now = datetime.now(UTC)
                address_counter = await lock_counter(
                    session,
                    kind=_RESET_COUNTER_KIND,
                    scope_key=token_digest(
                        f"password-reset:{normalized}",
                        settings.auth_active_key,
                    ),
                    window_seconds=RESET_MAIL_WINDOW_SECONDS,
                    now=now,
                )
                digest = token_digest(raw_token, settings.auth_active_key)
                account = await session.scalar(
                    select(Account).where(Account.normalized_email == normalized)
                )
                if account is not None:
                    try:
                        account = await lock_account(session, account.id)
                    except IdentityManagementError:
                        account = None
                should_send = (
                    account is not None
                    and account.is_active
                    and address_counter.failures < RESET_MAIL_LIMIT
                )
                if should_send and account is not None:
                    await session.execute(
                        delete(PasswordResetToken).where(
                            PasswordResetToken.account_id == account.id
                        )
                    )
                    session.add(
                        PasswordResetToken(
                            account_id=account.id,
                            digest=digest,
                            created_at=now,
                            expires_at=now + RESET_TOKEN_LIFETIME,
                        )
                    )
                    recipient = account.email
                    await add_failure(
                        session,
                        address_counter,
                        limit=RESET_MAIL_LIMIT,
                        hold_seconds=RESET_MAIL_WINDOW_SECONDS,
                        now=now,
                    )
                await session.commit()
            if should_send:
                origin = str(settings.web_origin).rstrip("/")
                await _send_reset_mail(
                    config,
                    recipient,
                    f"{origin}/reset-password#token={raw_token}",
                    slot_held=True,
                )
    except MailError as error:
        logger.warning("A password reset mail was not prepared: %s", error.failure)
    except Exception as error:
        logger.warning(
            "A password reset request could not be completed: %s",
            type(error).__name__,
        )


@router.post(
    "/password-reset",
    response_model=PasswordResetAccepted,
    status_code=status.HTTP_202_ACCEPTED,
)
async def request_password_reset(
    request: PasswordResetRequest,
    http_request: Request,
    background_tasks: BackgroundTasks,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> PasswordResetAccepted:
    """Answer the same way for every address; address work runs afterwards."""
    if settings.mail_config is None:
        raise _mail_not_configured()
    now = datetime.now(UTC)
    normalized = _normalize_email(request.email)
    client = client_scope(http_request, settings)
    await _open_network_counter(session, client=client, settings=settings, now=now)
    request_counter = await lock_counter(
        session,
        kind=_REQUEST_COUNTER_KIND,
        scope_key=token_digest(
            f"password-reset-request:{client.network_key.hex()}",
            settings.auth_active_key,
        ),
        window_seconds=settings.auth_network_window_seconds,
        now=now,
    )
    retry_after = request_counter.blocked_seconds(now)
    if retry_after is not None:
        raise too_many_attempts(
            "Too many password reset requests from this network. Try again later.",
            retry_after,
        )
    verification = settings.human_verification_config
    if (
        verification.provider is not None
        and not await _known_device(session, http_request, settings=settings, now=now)
        and (
            verification.policy == "always"
            or request_counter.failures >= settings.auth_network_verification_after
        )
    ):
        await _require_human_verification(
            session,
            token=request.verification,
            config=verification,
            client=client,
            http_request=http_request,
            settings=settings,
            now=now,
        )
    await add_failure(
        session,
        request_counter,
        limit=settings.auth_network_attempt_limit,
        hold_seconds=settings.auth_network_lockout_seconds,
        now=now,
    )
    await session.commit()
    background_tasks.add_task(
        _prepare_reset_after_delay,
        http_request.app.state.session_factory,
        normalized=normalized,
        settings=settings,
    )
    return PasswordResetAccepted()


@router.post("/password-reset/confirm", status_code=status.HTTP_204_NO_CONTENT)
async def confirm_password_reset(
    request: PasswordResetConfirm,
    http_request: Request,
    background_tasks: BackgroundTasks,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> Response:
    """Consume one token under the account lock and end every existing session."""
    now = datetime.now(UTC)
    client = client_scope(http_request, settings)
    await _open_network_counter(session, client=client, settings=settings, now=now)
    digest = token_digest(request.token, settings.auth_active_key)
    account_id = await session.scalar(
        select(PasswordResetToken.account_id).where(PasswordResetToken.digest == digest)
    )
    account = None
    if account_id is not None:
        try:
            account = await lock_account(session, account_id)
        except IdentityManagementError:
            account = None
    token_row = None
    if account is not None:
        token_row = await session.scalar(
            select(PasswordResetToken)
            .where(PasswordResetToken.account_id == account.id)
            .with_for_update()
        )
    valid = (
        account is not None
        and token_row is not None
        and hmac.compare_digest(token_row.digest, digest)
        and token_row.expires_at > now
        and account.is_active
    )
    if not valid:
        if token_row is not None:
            await session.delete(token_row)
        await record_network_failure(session, client=client, settings=settings, now=now)
        await session.commit()
        raise _invalid_token()
    try:
        validate_password(request.new_password)
    except IdentityManagementError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=error.message,
        ) from error
    assert account is not None
    counts = await reset_locked_password(
        session,
        account,
        temporary_password=request.new_password,
        must_change_password=False,
    )
    workspace_ids = list(
        await session.scalars(
            select(WorkspaceMember.workspace_id)
            .where(
                WorkspaceMember.account_id == account.id,
                WorkspaceMember.revoked_at.is_(None),
            )
            .order_by(WorkspaceMember.workspace_id)
        )
    )
    for workspace_id in workspace_ids:
        audit_identity(
            session,
            workspace_id=workspace_id,
            actor_account_id=account.id,
            device_id=None,
            action="identity.password_reset_by_mail",
            subject_type="account",
            subject_id=account.id,
            detail={
                "revoked_session_count": counts.sessions,
                "revoked_pairing_grant_count": counts.pairing_grants,
            },
        )
    recipient = account.email
    config = settings.mail_config
    await session.commit()
    if config is not None:
        background_tasks.add_task(_send_changed_mail, config, recipient)
    return Response(status_code=status.HTTP_204_NO_CONTENT)
