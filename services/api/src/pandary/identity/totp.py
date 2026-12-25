"""Time-based one-time passwords according to RFC 6238, using only the standard library."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import struct
from datetime import UTC, datetime
from typing import Any
from urllib.parse import quote, urlencode

TOTP_STEP_SECONDS = 30
TOTP_DIGITS = 6
TOTP_TOLERANCE_STEPS = 1
TOTP_SECRET_BYTES = 20
TOTP_ISSUER = "Pandary"


def generate_secret() -> bytes:
    return secrets.token_bytes(TOTP_SECRET_BYTES)


def encode_secret(secret: bytes) -> str:
    return base64.b32encode(secret).decode("ascii").rstrip("=")


def decode_secret(encoded: str) -> bytes:
    normalized = encoded.strip().upper()
    normalized += "=" * (-len(normalized) % 8)
    return base64.b32decode(normalized, casefold=False)


def _timestamp_seconds(timestamp: datetime | int | float) -> float:
    if isinstance(timestamp, datetime):
        if timestamp.tzinfo is None:
            timestamp = timestamp.replace(tzinfo=UTC)
        return timestamp.timestamp()
    return float(timestamp)


def totp(
    secret: bytes,
    timestamp: datetime | int | float,
    *,
    step_seconds: int = TOTP_STEP_SECONDS,
    digits: int = TOTP_DIGITS,
    algorithm: Any = hashlib.sha1,
) -> str:
    if not 6 <= digits <= 10:
        raise ValueError("TOTP digits must be between 6 and 10")
    counter = int(_timestamp_seconds(timestamp) // step_seconds)
    digest = hmac.digest(secret, struct.pack(">Q", counter), algorithm)
    offset = digest[-1] & 0x0F
    binary = struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF
    return str(binary % (10**digits)).zfill(digits)


def verify_totp(
    secret: bytes,
    code: str,
    timestamp: datetime | int | float,
    *,
    step_seconds: int = TOTP_STEP_SECONDS,
    digits: int = TOTP_DIGITS,
    tolerance: int = TOTP_TOLERANCE_STEPS,
    algorithm: Any = hashlib.sha1,
) -> int | None:
    """Return the matching time step, checking every acceptable step in constant time."""
    current_step = int(_timestamp_seconds(timestamp) // step_seconds)
    matched: int | None = None
    for delta in range(-tolerance, tolerance + 1):
        step = current_step + delta
        candidate = totp(
            secret,
            step * step_seconds,
            step_seconds=step_seconds,
            digits=digits,
            algorithm=algorithm,
        )
        if hmac.compare_digest(candidate, code) and (matched is None or step > matched):
            matched = step
    return matched


def authenticator_uri(
    secret: bytes,
    account_email: str,
    *,
    issuer: str = TOTP_ISSUER,
    digits: int = TOTP_DIGITS,
    step_seconds: int = TOTP_STEP_SECONDS,
) -> str:
    label = quote(f"{issuer}:{account_email}", safe=":")
    query = urlencode(
        {
            "secret": encode_secret(secret),
            "issuer": issuer,
            "algorithm": "SHA1",
            "digits": str(digits),
            "period": str(step_seconds),
        },
        quote_via=quote,
    )
    return f"otpauth://totp/{label}?{query}"
