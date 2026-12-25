"""Versioned, context-bound encryption for stored provider and tool credentials.

V1 is retained only to read records encrypted before key separation.  V2 uses an
independent, direct AES-256 key selected by a non-secret key ID and binds the
record type to the authenticated associated data (AAD).
"""

import hashlib
import hmac
import json
import secrets
import uuid
from collections.abc import Mapping
from typing import Any, Literal

from cryptography.exceptions import InvalidTag
from cryptography.hazmat.primitives.ciphers.aead import AESGCM

from pandary.config import LEGACY_VAULT_KEY_ID, Settings

LEGACY_KEY_VERSION = 1
KEY_VERSION = 2  # Compatibility name for existing callers; new writes are V2.
NONCE_BYTES = 12
NIL_WORKSPACE_ID = uuid.UUID(int=0)
CredentialRecordType = Literal[
    "provider_connection", "tool_connection", "notification_channel", "account_second_factor"
]


class SecretDecryptionError(ValueError):
    """Raised when encrypted settings cannot be authenticated with their record context."""


def _legacy_key(secret_key: str) -> bytes:
    return hmac.digest(
        secret_key.encode("utf-8"),
        b"pandary/credential-vault/1",
        hashlib.sha256,
    )


def _v1_associated_data(workspace_id: uuid.UUID, record_id: uuid.UUID) -> bytes:
    return f"pandary:{workspace_id}:credential:{record_id}".encode()


def _v2_associated_data(
    workspace_id: uuid.UUID,
    record_id: uuid.UUID,
    *,
    record_type: CredentialRecordType,
    key_id: str,
) -> bytes:
    return (f"pandary:v2:{workspace_id}:credential:{record_type}:{record_id}:key:{key_id}").encode()


def _decode_payload(plaintext: bytes) -> dict[str, Any]:
    try:
        decoded = json.loads(plaintext)
    except (UnicodeDecodeError, json.JSONDecodeError) as error:
        raise SecretDecryptionError("Encrypted credential payload is not valid JSON") from error
    if not isinstance(decoded, dict) or not all(isinstance(key, str) for key in decoded):
        raise SecretDecryptionError("Encrypted credential payload is not an object")
    return decoded


def _validated_key(keyring: Mapping[str, bytes], key_id: str) -> bytes:
    key = keyring.get(key_id)
    if key is None:
        raise SecretDecryptionError("Credential references an unavailable vault key")
    if len(key) != 32:
        raise SecretDecryptionError("Configured vault key has an invalid length")
    return key


def encrypt_credentials(
    value: dict[str, Any],
    *,
    workspace_id: uuid.UUID,
    record_id: uuid.UUID,
    secret_key: str | None = None,
    key_version: int = KEY_VERSION,
    keyring: Mapping[str, bytes] | None = None,
    key_id: str | None = None,
    record_type: CredentialRecordType = "provider_connection",
) -> bytes:
    """Encrypt credentials using V1 only when explicitly requested, otherwise V2."""
    plaintext = json.dumps(value, sort_keys=True, separators=(",", ":")).encode()
    nonce = secrets.token_bytes(NONCE_BYTES)
    if key_version == LEGACY_KEY_VERSION:
        if not secret_key:
            raise ValueError("A legacy secret key is required for V1 encryption")
        ciphertext = AESGCM(_legacy_key(secret_key)).encrypt(
            nonce, plaintext, _v1_associated_data(workspace_id, record_id)
        )
    elif key_version == KEY_VERSION:
        if keyring is None or not key_id:
            raise ValueError("A V2 keyring and key ID are required for credential encryption")
        ciphertext = AESGCM(_validated_key(keyring, key_id)).encrypt(
            nonce,
            plaintext,
            _v2_associated_data(workspace_id, record_id, record_type=record_type, key_id=key_id),
        )
    else:
        raise ValueError(f"Unsupported credential envelope version: {key_version}")
    return nonce + ciphertext


def decrypt_credentials(
    value: bytes,
    *,
    workspace_id: uuid.UUID,
    record_id: uuid.UUID,
    key_version: int,
    secret_key: str | None = None,
    keyring: Mapping[str, bytes] | None = None,
    key_id: str | None = None,
    record_type: CredentialRecordType = "provider_connection",
) -> dict[str, Any]:
    if len(value) <= NONCE_BYTES:
        raise SecretDecryptionError("Encrypted credential payload is invalid")
    try:
        if key_version == LEGACY_KEY_VERSION:
            if not secret_key:
                raise SecretDecryptionError("Legacy credential key is unavailable")
            plaintext = AESGCM(_legacy_key(secret_key)).decrypt(
                value[:NONCE_BYTES],
                value[NONCE_BYTES:],
                _v1_associated_data(workspace_id, record_id),
            )
        elif key_version == KEY_VERSION:
            if keyring is None or not key_id:
                raise SecretDecryptionError("Credential V2 key identity is unavailable")
            plaintext = AESGCM(_validated_key(keyring, key_id)).decrypt(
                value[:NONCE_BYTES],
                value[NONCE_BYTES:],
                _v2_associated_data(
                    workspace_id, record_id, record_type=record_type, key_id=key_id
                ),
            )
        else:
            raise SecretDecryptionError("Credential envelope version is unsupported")
    except InvalidTag as error:
        raise SecretDecryptionError("Encrypted credentials could not be authenticated") from error
    return _decode_payload(plaintext)


def credential_envelope_version(connection: object) -> int:
    """Read an additive-schema record, including rows from before the migration."""
    return int(
        getattr(connection, "credential_envelope_version", None)
        or getattr(connection, "credential_key_version", None)
        or LEGACY_KEY_VERSION
    )


def decrypt_connection_credentials(
    value: bytes,
    *,
    settings: Settings,
    workspace_id: uuid.UUID,
    record_id: uuid.UUID,
    record_type: CredentialRecordType,
    envelope_version: int,
    key_id: str | None,
) -> dict[str, Any]:
    return decrypt_credentials(
        value,
        workspace_id=workspace_id,
        record_id=record_id,
        key_version=envelope_version,
        secret_key=settings.legacy_secret_key,
        keyring=settings.vault_keyring,
        key_id=key_id or (LEGACY_VAULT_KEY_ID if envelope_version == LEGACY_KEY_VERSION else None),
        record_type=record_type,
    )


def encrypt_connection_credentials(
    value: dict[str, Any],
    *,
    settings: Settings,
    workspace_id: uuid.UUID,
    record_id: uuid.UUID,
    record_type: CredentialRecordType,
) -> tuple[bytes, str, int]:
    if settings.effective_vault_active_key_id is None or settings.vault_active_key is None:
        raise SecretDecryptionError("No active V2 vault key is configured")
    return (
        encrypt_credentials(
            value,
            workspace_id=workspace_id,
            record_id=record_id,
            key_version=KEY_VERSION,
            keyring=settings.vault_keyring,
            key_id=settings.effective_vault_active_key_id,
            record_type=record_type,
        ),
        settings.effective_vault_active_key_id,
        KEY_VERSION,
    )
