"""Current-password and second-factor checks shared by sensitive account actions."""

from __future__ import annotations

import asyncio
import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, cast

from fastapi import HTTPException, Request, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.config import Settings
from pandary.db.models import Account, AccountRecoveryCode, AccountSecondFactor, AuditEvent
from pandary.dependencies import Principal
from pandary.domain.pairing import lock_pairing_account
from pandary.identity.client_address import (
    IPAddress,
    client_network,
    request_client_address,
)
from pandary.identity.second_factor import (
    SECOND_FACTOR_ATTEMPT_LIMIT,
    SECOND_FACTOR_COUNTER_KIND,
    SECOND_FACTOR_LOCKOUT_SECONDS,
    SECOND_FACTOR_WINDOW_SECONDS,
    matching_second_factor_step,
    normalize_recovery_code,
    normalize_totp_code,
    recovery_code_digest,
)
from pandary.identity.sessions import lock_account_advisories
from pandary.identity.sign_in_guard import (
    NETWORK_COUNTER_KIND,
    FailureCounter,
    add_failure,
    clear_counter,
    lock_counter,
    network_scope_key,
)
from pandary.identity.sign_in_guard import (
    record_network_failure as _record_network_failure,
)
from pandary.security import token_digest, verify_password

DUMMY_PASSWORD_HASH = (
    "scrypt$n=32768,r=8,p=1$MkrwYShZZfreSg68fHURTw$phH-xAETlbfZkfgIi-Ud31gm1HagmiUobvV_KRIK-1Q"
)

PASSWORD_CHANGE_COUNTER_KIND = "password_change"


@dataclass(frozen=True, slots=True)
class ClientScope:
    """The resolved client address and its hashed network counter key."""

    address: IPAddress | None
    network_key: bytes


@dataclass(frozen=True, slots=True)
class ConfirmedCredentials:
    account: Account
    recovery_code_used: bool


def client_scope(http_request: Request, settings: Settings) -> ClientScope:
    address = request_client_address(http_request, settings.trusted_proxy_networks)
    return ClientScope(
        address=address,
        network_key=network_scope_key(client_network(address), settings.auth_active_key),
    )


def too_many_attempts(detail: str, retry_after: int) -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_429_TOO_MANY_REQUESTS,
        detail=detail,
        headers={"Retry-After": str(retry_after)},
    )


async def record_network_failure(
    session: AsyncSession,
    *,
    client: ClientScope,
    settings: Settings,
    now: datetime,
) -> None:
    await _record_network_failure(
        session,
        scope_key=client.network_key,
        window_seconds=settings.auth_network_window_seconds,
        limit=settings.auth_network_attempt_limit,
        hold_seconds=settings.auth_network_lockout_seconds,
        now=now,
    )


def password_change_throttle_digest(account_id: uuid.UUID, settings: Settings) -> bytes:
    return token_digest(f"password-change:{account_id}", settings.auth_active_key)


def second_factor_throttle_digest(account_id: uuid.UUID, settings: Settings) -> bytes:
    return token_digest(f"second-factor:{account_id}", settings.auth_active_key)


def second_factor_error(
    status_code: int,
    code: str,
    message: str,
    *,
    headers: dict[str, str] | None = None,
) -> HTTPException:
    return HTTPException(
        status_code=status_code,
        detail={"code": code, "message": message},
        headers=headers,
    )


def second_factor_blocked_http_error(retry_after: int) -> HTTPException:
    return second_factor_error(
        status.HTTP_429_TOO_MANY_REQUESTS,
        "second_factor_blocked",
        "Too many wrong codes. Try again later, or use a recovery code.",
        headers={"Retry-After": str(retry_after)},
    )


def second_factor_code_kind(
    value: str,
) -> tuple[Literal["totp", "recovery", "invalid"], str | None]:
    totp_code = normalize_totp_code(value)
    if totp_code is not None:
        return "totp", totp_code
    recovery_code = normalize_recovery_code(value)
    if recovery_code is not None:
        return "recovery", recovery_code
    return "invalid", None


def second_factor_block_started(counter: FailureCounter, *, now: datetime) -> bool:
    row = counter.row
    return row is not None and row.blocked_until is not None and row.blocked_until > now


def audit_identity(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actor_account_id: uuid.UUID | None,
    device_id: uuid.UUID | None,
    action: str,
    subject_type: str,
    subject_id: uuid.UUID | None,
    detail: dict[str, object] | None = None,
) -> None:
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            actor_account_id=actor_account_id,
            device_id=device_id,
            action=action,
            subject_type=subject_type,
            subject_id=subject_id,
            detail=detail or {},
        )
    )


def ensure_second_factor_access(principal: Principal) -> None:
    if principal.client_kind == "integration":
        raise second_factor_error(
            status.HTTP_403_FORBIDDEN,
            "second_factor_unavailable",
            "App passwords cannot manage a second factor.",
        )


async def lock_management_network(
    session: AsyncSession,
    *,
    client: ClientScope,
    settings: Settings,
    now: datetime,
) -> None:
    await lock_counter(
        session,
        kind=NETWORK_COUNTER_KIND,
        scope_key=client.network_key,
        window_seconds=settings.auth_network_window_seconds,
        now=now,
    )


async def lock_sensitive_action(
    session: AsyncSession,
    *,
    client: ClientScope,
    settings: Settings,
    now: datetime,
    account_ids: Iterable[uuid.UUID],
) -> None:
    """Take the network counter before the sorted account pair, as sign-in does."""
    await lock_management_network(session, client=client, settings=settings, now=now)
    await lock_account_advisories(session, account_ids)


async def locked_second_factor_counter(
    session: AsyncSession,
    *,
    factor: AccountSecondFactor,
    settings: Settings,
    now: datetime,
) -> FailureCounter:
    counter = await lock_counter(
        session,
        kind=SECOND_FACTOR_COUNTER_KIND,
        scope_key=second_factor_throttle_digest(factor.account_id, settings),
        window_seconds=SECOND_FACTOR_WINDOW_SECONDS,
        now=now,
    )
    if counter.row is not None and counter.row.window_started_at < factor.created_at:
        await clear_counter(session, counter)
    return counter


async def consume_recovery_code(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
    compact_code: str,
    now: datetime,
) -> bool:
    digest = recovery_code_digest(account_id, compact_code)
    row = await session.scalar(
        select(AccountRecoveryCode)
        .where(
            AccountRecoveryCode.account_id == account_id,
            AccountRecoveryCode.code_digest == digest,
            AccountRecoveryCode.used_at.is_(None),
        )
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        return False
    row.used_at = now
    return True


async def authenticate_current_password(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
    current_password: str,
    settings: Settings,
    now: datetime,
) -> Account:
    await lock_pairing_account(session, account_id)
    attempts = await lock_counter(
        session,
        kind=PASSWORD_CHANGE_COUNTER_KIND,
        scope_key=password_change_throttle_digest(account_id, settings),
        window_seconds=settings.auth_login_window_seconds,
        now=now,
    )
    retry_after = attempts.blocked_seconds(now)
    if retry_after is not None:
        raise second_factor_error(
            status.HTTP_429_TOO_MANY_REQUESTS,
            "password_attempts_blocked",
            "Too many wrong passwords. Try again later.",
            headers={"Retry-After": str(retry_after)},
        )
    account = await session.scalar(
        select(Account)
        .where(Account.id == account_id)
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    valid_password = await asyncio.to_thread(
        verify_password,
        current_password,
        account.password_hash if account is not None else DUMMY_PASSWORD_HASH,
    )
    if account is None or not account.is_active or not valid_password:
        await add_failure(
            session,
            attempts,
            limit=settings.auth_login_attempt_limit,
            hold_seconds=settings.auth_login_lockout_seconds,
            now=now,
        )
        await session.commit()
        raise second_factor_error(
            status.HTTP_401_UNAUTHORIZED, "invalid_password", "Invalid password"
        )
    await clear_counter(session, attempts)
    return account


async def locked_second_factor(
    session: AsyncSession,
    *,
    account_id: uuid.UUID,
    confirmed_only: bool = False,
) -> AccountSecondFactor | None:
    statement = select(AccountSecondFactor).where(AccountSecondFactor.account_id == account_id)
    if confirmed_only:
        statement = statement.where(AccountSecondFactor.confirmed_at.is_not(None))
    return cast(
        AccountSecondFactor | None,
        await session.scalar(statement.with_for_update().execution_options(populate_existing=True)),
    )


async def verify_management_code(
    session: AsyncSession,
    *,
    principal: Principal,
    client: ClientScope,
    account: Account,
    factor: AccountSecondFactor,
    code: str,
    settings: Settings,
    now: datetime,
    allow_recovery: bool,
    purpose: str,
) -> bool:
    attempts = await locked_second_factor_counter(
        session, factor=factor, settings=settings, now=now
    )
    kind, normalized = second_factor_code_kind(code)
    if kind != "recovery":
        retry_after = attempts.blocked_seconds(now)
        if retry_after is not None:
            raise second_factor_blocked_http_error(retry_after)
        step = (
            matching_second_factor_step(factor, normalized, settings=settings, now=now)
            if kind == "totp" and normalized is not None
            else None
        )
        if step is None:
            await add_failure(
                session,
                attempts,
                limit=SECOND_FACTOR_ATTEMPT_LIMIT,
                hold_seconds=SECOND_FACTOR_LOCKOUT_SECONDS,
                now=now,
            )
            if second_factor_block_started(attempts, now=now):
                audit_identity(
                    session,
                    workspace_id=principal.workspace_id,
                    actor_account_id=principal.account_id,
                    device_id=principal.device_id,
                    action="identity.second_factor_blocked",
                    subject_type="account",
                    subject_id=account.id,
                    detail={"purpose": purpose},
                )
            await record_network_failure(session, client=client, settings=settings, now=now)
            await session.commit()
            raise second_factor_error(
                status.HTTP_401_UNAUTHORIZED, "second_factor_wrong", "The code is not valid."
            )
        factor.last_used_step = step
        await clear_counter(session, attempts)
        return False
    used = (
        await consume_recovery_code(
            session,
            account_id=account.id,
            compact_code=normalized,
            now=now,
        )
        if allow_recovery and normalized is not None
        else False
    )
    if not used:
        await record_network_failure(session, client=client, settings=settings, now=now)
        await session.commit()
        raise second_factor_error(
            status.HTTP_401_UNAUTHORIZED, "second_factor_wrong", "The code is not valid."
        )
    await clear_counter(session, attempts)
    return True


async def confirm_current_credentials(
    session: AsyncSession,
    *,
    http_request: Request,
    principal: Principal,
    current_password: str,
    code: str | None,
    settings: Settings,
    purpose: str,
    allow_recovery: bool,
) -> ConfirmedCredentials:
    """Verify the current password, then a code when a confirmed factor exists."""
    ensure_second_factor_access(principal)
    now = datetime.now(UTC)
    client = client_scope(http_request, settings)
    await lock_management_network(session, client=client, settings=settings, now=now)
    account = await authenticate_current_password(
        session,
        account_id=principal.account_id,
        current_password=current_password,
        settings=settings,
        now=now,
    )
    factor = await locked_second_factor(session, account_id=account.id, confirmed_only=True)
    if factor is None:
        return ConfirmedCredentials(account=account, recovery_code_used=False)
    if code is None or not code.strip():
        raise second_factor_error(
            status.HTTP_403_FORBIDDEN,
            "second_factor_code_required",
            "Enter a code from your authenticator app or a recovery code.",
        )
    recovery_used = await verify_management_code(
        session,
        principal=principal,
        client=client,
        account=account,
        factor=factor,
        code=code,
        settings=settings,
        now=now,
        allow_recovery=allow_recovery,
        purpose=purpose,
    )
    if recovery_used:
        audit_identity(
            session,
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action="identity.second_factor_recovery_code_used",
            subject_type="account",
            subject_id=account.id,
            detail={"purpose": purpose},
        )
    return ConfirmedCredentials(account=account, recovery_code_used=recovery_used)
