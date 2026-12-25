"""Shared pre-authentication state: failure counters, known devices, spent tokens.

Counters live in ``authentication_throttles`` under a keyed digest, never the
raw email address, grant or client address. One counter per client network
covers every anonymous credential entry point, so a client that is guessing
pairing grants is also slowed down at the password form.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import math
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta

from sqlalchemy import delete, or_, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import Account, AuthenticationThrottle, SpentVerification
from pandary.security import token_digest

NETWORK_COUNTER_KIND = "network"
# One cookie per account, so a browser shared by a household stays known to each.
KNOWN_DEVICE_COOKIE_PREFIX = "pandary_known_device_"
# Wide enough for /auth/verification to see it, and never sent outside /auth.
KNOWN_DEVICE_COOKIE_PATH = "/api/v1/auth"
KNOWN_DEVICE_LIFETIME = timedelta(days=180)

_KNOWN_DEVICE_DOMAIN = b"pandary/known-device/v1\x00"
_STALE_COUNTER_AGE = timedelta(days=1)
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_STALE_COUNTER_BATCH = 500
_SPENT_VERIFICATION_BATCH = 200


def network_scope_key(network: str, auth_key: str | bytes) -> bytes:
    return token_digest(f"network:{network}", auth_key)


@dataclass(slots=True)
class FailureCounter:
    """One hashed failure window, optionally held under its advisory lock."""

    kind: str
    scope_key: bytes
    row: AuthenticationThrottle | None
    failures: int

    def blocked_seconds(self, now: datetime) -> int | None:
        """Seconds until the counter's block or protection ends, if it is active."""
        blocked_until = self.row.blocked_until if self.row is not None else None
        if blocked_until is None or blocked_until <= now:
            return None
        return max(1, math.ceil((blocked_until - now).total_seconds()))


def _advisory_key(scope_key: bytes) -> int:
    return int.from_bytes(scope_key[:8], byteorder="big", signed=True)


def _window_has_ended(row: AuthenticationThrottle, *, window_seconds: int, now: datetime) -> bool:
    if row.blocked_until is not None and row.blocked_until > now:
        return False
    return row.window_started_at + timedelta(seconds=window_seconds) <= now


async def peek_counter(
    session: AsyncSession,
    *,
    kind: str,
    scope_key: bytes,
    window_seconds: int,
    now: datetime,
) -> FailureCounter:
    """Read a counter without locking it, for a decision taken before the slow path."""
    row = await session.scalar(
        select(AuthenticationThrottle).where(AuthenticationThrottle.scope_key == scope_key)
    )
    if row is None or _window_has_ended(row, window_seconds=window_seconds, now=now):
        return FailureCounter(kind=kind, scope_key=scope_key, row=row, failures=0)
    return FailureCounter(kind=kind, scope_key=scope_key, row=row, failures=row.failure_count)


async def lock_counter(
    session: AsyncSession,
    *,
    kind: str,
    scope_key: bytes,
    window_seconds: int,
    now: datetime,
) -> FailureCounter:
    """Serialize on one counter for the rest of the transaction and open a fresh window."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": _advisory_key(scope_key)},
    )
    row = await session.scalar(
        select(AuthenticationThrottle)
        .where(AuthenticationThrottle.scope_key == scope_key)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is not None and _window_has_ended(row, window_seconds=window_seconds, now=now):
        row.failure_count = 0
        row.window_started_at = now
        row.blocked_until = None
    return FailureCounter(
        kind=kind,
        scope_key=scope_key,
        row=row,
        failures=row.failure_count if row is not None else 0,
    )


async def add_failure(
    session: AsyncSession,
    counter: FailureCounter,
    *,
    limit: int,
    hold_seconds: int,
    now: datetime,
) -> None:
    """Count one failure; at the limit, start or extend the hold period."""
    if counter.row is None:
        await _prune_stale_counters(session, now=now)
        counter.row = AuthenticationThrottle(
            id=uuid.uuid7(),
            scope_key=counter.scope_key,
            kind=counter.kind,
            failure_count=0,
            window_started_at=now,
        )
        session.add(counter.row)
    counter.row.failure_count += 1
    counter.failures = counter.row.failure_count
    if counter.row.failure_count >= limit:
        counter.row.blocked_until = now + timedelta(seconds=hold_seconds)


async def record_network_failure(
    session: AsyncSession,
    *,
    scope_key: bytes,
    window_seconds: int,
    limit: int,
    hold_seconds: int,
    now: datetime,
) -> None:
    """Count a failure for a client network, normally already locked by the caller.

    Every anonymous entry point locks its network counter first, so the lock
    order is network, then any account or grant counter, then the account.
    """
    counter = await lock_counter(
        session,
        kind=NETWORK_COUNTER_KIND,
        scope_key=scope_key,
        window_seconds=window_seconds,
        now=now,
    )
    await add_failure(session, counter, limit=limit, hold_seconds=hold_seconds, now=now)


async def clear_counter(session: AsyncSession, counter: FailureCounter) -> None:
    if counter.row is not None:
        await session.delete(counter.row)
        counter.row = None
        counter.failures = 0


async def _prune_stale_counters(session: AsyncSession, *, now: datetime) -> None:
    """Delete a bounded batch of windows nobody has touched for a day.

    New rows are the only way the table grows, so pruning alongside their
    creation keeps it bounded without a separate maintenance job.
    """
    stale = (
        select(AuthenticationThrottle.id)
        .where(
            AuthenticationThrottle.window_started_at < now - _STALE_COUNTER_AGE,
            or_(
                AuthenticationThrottle.blocked_until.is_(None),
                AuthenticationThrottle.blocked_until < now,
            ),
        )
        .limit(_STALE_COUNTER_BATCH)
        .with_for_update(skip_locked=True)
    )
    await session.execute(
        delete(AuthenticationThrottle).where(AuthenticationThrottle.id.in_(stale))
    )


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _known_device_mac(account: Account, issued_at: int, auth_key: str | bytes) -> bytes:
    key = auth_key.encode("utf-8") if isinstance(auth_key, str) else auth_key
    # The password epoch invalidates every known device when the password
    # changes. Whole microseconds keep it independent of the session time zone.
    password_epoch = (account.password_changed_at - _EPOCH) // timedelta(microseconds=1)
    message = b"%b%s:%d:%d" % (
        _KNOWN_DEVICE_DOMAIN,
        account.id.hex.encode("ascii"),
        issued_at,
        password_epoch,
    )
    return hmac.digest(key, message, hashlib.sha256)


def known_device_cookie_name(account_id: uuid.UUID) -> str:
    return f"{KNOWN_DEVICE_COOKIE_PREFIX}{account_id.hex}"


def has_known_device_cookie(cookies: Mapping[str, str]) -> bool:
    """Whether this browser has signed in here before, to any account."""
    return any(name.startswith(KNOWN_DEVICE_COOKIE_PREFIX) for name in cookies)


def issue_known_device_token(account: Account, *, auth_key: str | bytes, now: datetime) -> str:
    """Mark this browser as one that has signed in to the account with its password."""
    issued_at = int(now.timestamp())
    mac = _known_device_mac(account, issued_at, auth_key)
    return f"v1.{account.id.hex}.{issued_at}.{_b64(mac)}"


def is_known_device(
    token: str | None,
    account: Account | None,
    *,
    auth_keys: Iterable[str | bytes],
    now: datetime,
) -> bool:
    """Check a token against every authentication key, so a rotation keeps devices."""
    if token is None or account is None or len(token) > 160:
        return False
    parts = token.split(".")
    if len(parts) != 4 or parts[0] != "v1" or parts[1] != account.id.hex:
        return False
    try:
        issued_at = int(parts[2])
    except ValueError:
        return False
    age = now.timestamp() - issued_at
    if age < -300 or age > KNOWN_DEVICE_LIFETIME.total_seconds():
        return False
    return any(
        hmac.compare_digest(_b64(_known_device_mac(account, issued_at, key)), parts[3])
        for key in auth_keys
    )


async def spend_verification(
    session: AsyncSession,
    *,
    token_digest: bytes,
    expires_at: datetime,
    now: datetime,
) -> bool:
    """Record an accepted verification token; ``False`` means it was already used."""
    # A bounded batch that skips rows another sign-in is already removing, so
    # concurrent verified sign-ins never queue behind one another here.
    expired = (
        select(SpentVerification.token_digest)
        .where(SpentVerification.expires_at < now)
        .limit(_SPENT_VERIFICATION_BATCH)
        .with_for_update(skip_locked=True)
    )
    await session.execute(
        delete(SpentVerification).where(SpentVerification.token_digest.in_(expired))
    )
    inserted = await session.scalar(
        insert(SpentVerification)
        .values(token_digest=token_digest, expires_at=expires_at)
        .on_conflict_do_nothing(index_elements=[SpentVerification.token_digest])
        .returning(SpentVerification.token_digest)
    )
    return inserted is not None
