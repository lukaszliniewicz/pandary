"""Second-factor credentials, challenges and recovery codes."""

from __future__ import annotations

import base64
import hashlib
import hmac
import secrets
import unicodedata
import uuid
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any

from pandary.config import Settings
from pandary.identity.totp import (
    TOTP_DIGITS,
    decode_secret,
    encode_secret,
    verify_totp,
)
from pandary.secret_vault import (
    NIL_WORKSPACE_ID,
    SecretDecryptionError,
    credential_envelope_version,
    decrypt_connection_credentials,
    encrypt_connection_credentials,
)

if TYPE_CHECKING:
    from pandary.db.models import Account, AccountSecondFactor

SECOND_FACTOR_COUNTER_KIND = "second_factor"
SECOND_FACTOR_ATTEMPT_LIMIT = 5
SECOND_FACTOR_WINDOW_SECONDS = 24 * 60 * 60
SECOND_FACTOR_LOCKOUT_SECONDS = 60 * 60
SECOND_FACTOR_SETUP_LIFETIME = timedelta(minutes=30)
SECOND_FACTOR_CHALLENGE_LIFETIME_SECONDS = 5 * 60
RECOVERY_CODE_COUNT = 10
RECOVERY_CODE_ALPHABET = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"
RECOVERY_CODE_LENGTH = 20
RECOVERY_CODE_GROUP = 5
_RECOVERY_DIGEST_DOMAIN = b"pandary/second-factor-recovery-code/v1\x00"
_CHALLENGE_DOMAIN = b"pandary/second-factor-challenge/v1\x00"
_STATE_DOMAIN = b"pandary/second-factor-state/v1\x00"
_EPOCH = datetime(1970, 1, 1, tzinfo=UTC)
_MICROSECOND = timedelta(microseconds=1)


@dataclass(frozen=True, slots=True)
class SecondFactorChallenge:
    account_id: uuid.UUID
    client_kind: str
    issued_at: int
    state_digest: str


def _b64(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode("ascii")


def _key_bytes(key: str | bytes) -> bytes:
    return key.encode("utf-8") if isinstance(key, str) else key


def _epoch_microseconds(value: datetime) -> int:
    if value.tzinfo is None:
        value = value.replace(tzinfo=UTC)
    return (value.astimezone(UTC) - _EPOCH) // _MICROSECOND


def generate_recovery_codes() -> list[str]:
    codes: list[str] = []
    for _ in range(RECOVERY_CODE_COUNT):
        compact = "".join(
            secrets.choice(RECOVERY_CODE_ALPHABET) for _ in range(RECOVERY_CODE_LENGTH)
        )
        codes.append(format_recovery_code(compact))
    return codes


def format_recovery_code(compact: str) -> str:
    return "-".join(
        compact[index : index + RECOVERY_CODE_GROUP]
        for index in range(0, len(compact), RECOVERY_CODE_GROUP)
    )


def _remove_code_separators(value: str) -> str:
    return "".join(
        character
        for character in value
        if not character.isspace() and unicodedata.category(character) != "Pd"
    )


def normalize_totp_code(value: str) -> str | None:
    compact = _remove_code_separators(value)
    digits: list[str] = []
    for character in compact:
        digit = unicodedata.decimal(character, None)
        if digit is None:
            return None
        digits.append(str(digit))
    if len(digits) != TOTP_DIGITS:
        return None
    return "".join(digits)


def normalize_recovery_code(value: str) -> str | None:
    compact = _remove_code_separators(value).upper()
    if len(compact) != RECOVERY_CODE_LENGTH:
        return None
    if any(character not in RECOVERY_CODE_ALPHABET for character in compact):
        return None
    return compact


def recovery_code_digest(account_id: uuid.UUID, compact_code: str) -> bytes:
    message = b"%b%s:%s" % (
        _RECOVERY_DIGEST_DOMAIN,
        account_id.hex.encode("ascii"),
        compact_code.encode("ascii"),
    )
    return hashlib.sha256(message).digest()


def second_factor_state_digest(account: Account, factor: AccountSecondFactor) -> str:
    message = b"%b%s:%d:%d" % (
        _STATE_DOMAIN,
        account.id.hex.encode("ascii"),
        _epoch_microseconds(account.password_changed_at),
        _epoch_microseconds(factor.created_at),
    )
    return _b64(hashlib.sha256(message).digest())


def _challenge_message(
    account_id: uuid.UUID,
    client_kind: str,
    issued_at: int,
    state_digest: str,
) -> bytes:
    return b"%b%s:%s:%d:%s" % (
        _CHALLENGE_DOMAIN,
        account_id.hex.encode("ascii"),
        client_kind.encode("ascii"),
        issued_at,
        state_digest.encode("ascii"),
    )


def issue_second_factor_challenge(
    account: Account,
    factor: AccountSecondFactor,
    *,
    client_kind: str,
    auth_key: str | bytes,
    now: datetime,
) -> str:
    issued_at = int(now.timestamp())
    state_digest = second_factor_state_digest(account, factor)
    message = _challenge_message(account.id, client_kind, issued_at, state_digest)
    mac = hmac.digest(_key_bytes(auth_key), message, hashlib.sha256)
    return ".".join(("v1", account.id.hex, client_kind, str(issued_at), state_digest, _b64(mac)))


def parse_second_factor_challenge(
    token: str,
    *,
    auth_keys: Iterable[str | bytes],
    now: datetime,
    lifetime_seconds: int = SECOND_FACTOR_CHALLENGE_LIFETIME_SECONDS,
) -> SecondFactorChallenge | None:
    if not token or not token.isascii() or len(token) > 1024:
        return None
    parts = token.split(".")
    if len(parts) != 6 or parts[0] != "v1":
        return None
    account_hex, client_kind, issued_text, state_digest, supplied_mac = parts[1:]
    if client_kind not in {"web", "mobile"}:
        return None
    if len(account_hex) != 32:
        return None
    try:
        account_id = uuid.UUID(hex=account_hex)
        issued_at = int(issued_text)
    except ValueError:
        return None
    message = _challenge_message(account_id, client_kind, issued_at, state_digest)
    if not any(
        hmac.compare_digest(
            _b64(hmac.digest(_key_bytes(key), message, hashlib.sha256)), supplied_mac
        )
        for key in auth_keys
    ):
        return None
    now_ts = now.timestamp()
    if issued_at > now_ts + 60 or now_ts - issued_at > lifetime_seconds:
        return None
    return SecondFactorChallenge(
        account_id=account_id,
        client_kind=client_kind,
        issued_at=issued_at,
        state_digest=state_digest,
    )


def second_factor_challenge_matches(
    challenge: SecondFactorChallenge,
    *,
    client_kind: str,
    account: Account,
    factor: AccountSecondFactor,
) -> bool:
    if challenge.client_kind != client_kind:
        return False
    return hmac.compare_digest(challenge.state_digest, second_factor_state_digest(account, factor))


def encrypt_second_factor_secret(
    secret: bytes,
    *,
    settings: Settings,
    account_id: uuid.UUID,
) -> tuple[bytes, str, int]:
    return encrypt_connection_credentials(
        {"secret": encode_secret(secret)},
        settings=settings,
        workspace_id=NIL_WORKSPACE_ID,
        record_id=account_id,
        record_type="account_second_factor",
    )


def decrypt_second_factor_secret(
    factor: AccountSecondFactor,
    *,
    settings: Settings,
) -> bytes:
    if factor.credential_ciphertext is None:
        raise SecretDecryptionError("Second factor key is missing")
    value: Mapping[str, Any] = decrypt_connection_credentials(
        factor.credential_ciphertext,
        settings=settings,
        workspace_id=NIL_WORKSPACE_ID,
        record_id=factor.account_id,
        record_type="account_second_factor",
        envelope_version=credential_envelope_version(factor),
        key_id=factor.credential_key_id,
    )
    encoded = value.get("secret")
    if not isinstance(encoded, str):
        raise SecretDecryptionError("Second factor key payload is invalid")
    try:
        secret = decode_secret(encoded)
    except (ValueError, TypeError) as error:
        raise SecretDecryptionError("Second factor key payload is invalid") from error
    if len(secret) != 20:
        raise SecretDecryptionError("Second factor key has an invalid length")
    return secret


def matching_second_factor_step(
    factor: AccountSecondFactor,
    code: str,
    *,
    settings: Settings,
    now: datetime,
) -> int | None:
    secret = decrypt_second_factor_secret(factor, settings=settings)
    matched = verify_totp(secret, code, now)
    if matched is None:
        return None
    if factor.last_used_step is not None and matched <= factor.last_used_step:
        return None
    return matched
