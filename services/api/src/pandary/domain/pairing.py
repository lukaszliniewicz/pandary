"""Shared primitives for authenticated phone-pairing capabilities."""

from __future__ import annotations

import hashlib
import hmac
import uuid

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

PAIRING_GRANT_DIGEST_DOMAIN = b"pandary/pairing-grant/v1\x00"
PAIRING_REDEEM_THROTTLE_DOMAIN = b"pandary/pairing-redeem-grant/v1\x00"
PAIRING_ACCOUNT_LOCK_DOMAIN = "pandary:pairing-account:"


def pairing_grant_digest(grant: str) -> bytes:
    """Hash only the one-time pairing material; never persist the bearer secret."""
    return hashlib.sha256(PAIRING_GRANT_DIGEST_DOMAIN + grant.encode("utf-8")).digest()


def pairing_redeem_throttle_digest(grant: str, auth_active_key: str | bytes) -> bytes:
    """Scope anonymous abuse to the presented grant, not a shared proxy address."""
    key = auth_active_key.encode("utf-8") if isinstance(auth_active_key, str) else auth_active_key
    return hmac.digest(
        key,
        PAIRING_REDEEM_THROTTLE_DOMAIN + grant.encode("utf-8"),
        hashlib.sha256,
    )


def pairing_account_lock_key(account_id: uuid.UUID) -> int:
    digest = hashlib.sha256(f"{PAIRING_ACCOUNT_LOCK_DOMAIN}{account_id}".encode("ascii")).digest()
    return int.from_bytes(digest[:8], byteorder="big", signed=True)


async def lock_pairing_account(session: AsyncSession, account_id: uuid.UUID) -> None:
    """Serialize all pairing/password state transitions for one account."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(:key)"),
        {"key": pairing_account_lock_key(account_id)},
    )
