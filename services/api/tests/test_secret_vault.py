import base64
import json
import uuid

import pytest

from pandary.config import Settings
from pandary.secret_vault import (
    LEGACY_KEY_VERSION,
    SecretDecryptionError,
    decrypt_connection_credentials,
    decrypt_credentials,
    encrypt_connection_credentials,
    encrypt_credentials,
)


def test_credentials_are_authenticated_to_workspace_and_record() -> None:
    workspace_id, record_id = uuid.uuid7(), uuid.uuid7()
    encrypted = encrypt_credentials(
        {"api_key": "very-secret"},
        secret_key="application-secret",
        workspace_id=workspace_id,
        record_id=record_id,
        key_version=LEGACY_KEY_VERSION,
    )

    assert b"very-secret" not in encrypted
    assert decrypt_credentials(
        encrypted,
        secret_key="application-secret",
        workspace_id=workspace_id,
        record_id=record_id,
        key_version=1,
    ) == {"api_key": "very-secret"}
    with pytest.raises(SecretDecryptionError):
        decrypt_credentials(
            encrypted,
            secret_key="application-secret",
            workspace_id=workspace_id,
            record_id=uuid.uuid7(),
            key_version=1,
        )


def test_v2_credentials_are_bound_to_key_and_record_type(tmp_path) -> None:
    workspace_id, record_id = uuid.uuid7(), uuid.uuid7()
    key = b"a" * 32
    keyring = tmp_path / "vault.json"
    keyring.write_text(
        json.dumps({"keys": {"vault-2026-08": base64.urlsafe_b64encode(key).decode()}}),
        encoding="utf-8",
    )
    settings = Settings(
        environment="test",
        vault_keyring_file=keyring,
        vault_active_key_id="vault-2026-08",
    )
    encrypted, key_id, version = encrypt_connection_credentials(
        {"api_key": "very-secret"},
        settings=settings,
        workspace_id=workspace_id,
        record_id=record_id,
        record_type="provider_connection",
    )
    assert b"very-secret" not in encrypted
    assert decrypt_connection_credentials(
        encrypted,
        settings=settings,
        workspace_id=workspace_id,
        record_id=record_id,
        record_type="provider_connection",
        envelope_version=version,
        key_id=key_id,
    ) == {"api_key": "very-secret"}
    with pytest.raises(SecretDecryptionError):
        decrypt_connection_credentials(
            encrypted,
            settings=settings,
            workspace_id=workspace_id,
            record_id=record_id,
            record_type="tool_connection",
            envelope_version=version,
            key_id=key_id,
        )


def test_v2_unknown_key_id_fails_closed() -> None:
    workspace_id, record_id = uuid.uuid7(), uuid.uuid7()
    encrypted = encrypt_credentials(
        {"token": "value"},
        workspace_id=workspace_id,
        record_id=record_id,
        keyring={"a": b"a" * 32},
        key_id="a",
        record_type="provider_connection",
    )
    with pytest.raises(SecretDecryptionError):
        decrypt_credentials(
            encrypted,
            workspace_id=workspace_id,
            record_id=record_id,
            key_version=2,
            keyring={},
            key_id="a",
            record_type="provider_connection",
        )
