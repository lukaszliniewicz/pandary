import base64
import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest

from pandary.config import (
    BootstrapMaterialConfigurationError,
    KeyringConfigurationError,
    Settings,
    load_bootstrap_capability_material_file,
    load_bootstrap_token_file,
    load_keyring_file,
)

BOOTSTRAP_TOKEN = "bootstrap-descriptor-unit-token-0123456789"
INSTALLATION_ID = uuid.UUID("12345678-1234-5678-9abc-def012345678")
ISSUED_AT = datetime(2026, 8, 10, 12, 0, tzinfo=UTC)


def _timestamp(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _bootstrap_descriptor(**changes: object) -> dict[str, object]:
    descriptor: dict[str, object] = {
        "schemaVersion": 1,
        "token": BOOTSTRAP_TOKEN,
        "issuedAt": _timestamp(ISSUED_AT),
        "expiresAt": _timestamp(ISSUED_AT + timedelta(hours=1)),
        "installationId": str(INSTALLATION_ID),
        "canonicalOrigin": "https://pandary.example.test",
        "revokedAt": None,
    }
    descriptor.update(changes)
    return descriptor


def _write_bootstrap_material(
    path: Path, material: str | dict[str, object], *, mode: int = 0o600
) -> None:
    path.write_text(
        material if isinstance(material, str) else json.dumps(material),
        encoding="utf-8",
    )
    path.chmod(mode)


def _keyring(path, *, key_id: str = "k-2026", key: bytes = b"a" * 32, mode: int = 0o600) -> None:
    path.write_text(
        json.dumps({"keys": {key_id: base64.urlsafe_b64encode(key).decode()}}),
        encoding="utf-8",
    )
    path.chmod(mode)


def test_production_keyring_rejects_group_or_world_readable_file(tmp_path) -> None:
    path = tmp_path / "vault.json"
    _keyring(path, mode=0o644)
    if os.name == "nt":
        assert load_keyring_file(path, environment="production")["k-2026"] == b"a" * 32
    else:
        with pytest.raises(KeyringConfigurationError):
            load_keyring_file(path, environment="production")


def test_production_security_requires_independent_active_keyrings(tmp_path) -> None:
    vault_keyring = tmp_path / "vault.json"
    auth_keyring = tmp_path / "auth.json"
    _keyring(vault_keyring, key_id="vault-2026", key=b"a" * 32)
    _keyring(auth_keyring, key_id="auth-2026", key=b"b" * 32)
    bootstrap_token = tmp_path / "bootstrap.token"
    bootstrap_token.write_text("b" * 32, encoding="utf-8")
    bootstrap_token.chmod(0o600)
    settings = Settings(
        environment="production",
        web_origin="https://pandary.example.test",
        vault_keyring_file=vault_keyring,
        vault_active_key_id="vault-2026",
        auth_keyring_file=auth_keyring,
        auth_active_key_id="auth-2026",
        bootstrap_token_file=bootstrap_token,
        secret_key="not-a-placeholder",
    )
    assert settings.security_configuration_errors() == []


def test_keyring_rejects_duplicate_json_and_unsafe_key_ids(tmp_path) -> None:
    duplicate = tmp_path / "duplicate.json"
    encoded = base64.urlsafe_b64encode(b"a" * 32).decode()
    duplicate.write_text(
        f'{{"keys": {{"safe": "{encoded}", "safe": "{encoded}"}}}}', encoding="utf-8"
    )
    with pytest.raises(KeyringConfigurationError, match="duplicate"):
        load_keyring_file(duplicate, environment="test")

    unsafe = tmp_path / "unsafe.json"
    _keyring(unsafe, key_id="unsafe key")
    with pytest.raises(KeyringConfigurationError, match="invalid key ID"):
        load_keyring_file(unsafe, environment="test")

    malformed = tmp_path / "malformed.json"
    malformed.write_text(
        json.dumps({"keys": {"safe": encoded.rstrip("=") + "!"}}),
        encoding="utf-8",
    )
    with pytest.raises(KeyringConfigurationError, match="valid base64url"):
        load_keyring_file(malformed, environment="test")


def test_keyring_path_must_be_a_bounded_regular_file(tmp_path) -> None:
    with pytest.raises(KeyringConfigurationError, match="bounded regular file"):
        load_keyring_file(tmp_path, environment="test")

    oversized = tmp_path / "oversized.json"
    oversized.write_bytes(b" " * (64 * 1024 + 1))
    with pytest.raises(KeyringConfigurationError, match="bounded regular file"):
        load_keyring_file(oversized, environment="test")


def test_production_rejects_shared_active_key_material(tmp_path) -> None:
    vault_keyring = tmp_path / "vault.json"
    auth_keyring = tmp_path / "auth.json"
    _keyring(vault_keyring, key_id="vault-2026", key=b"x" * 32)
    _keyring(auth_keyring, key_id="auth-2026", key=b"x" * 32)
    bootstrap_token = tmp_path / "bootstrap.token"
    bootstrap_token.write_text("b" * 32, encoding="utf-8")
    bootstrap_token.chmod(0o600)
    settings = Settings(
        environment="production",
        web_origin="https://pandary.example.test",
        vault_keyring_file=vault_keyring,
        vault_active_key_id="vault-2026",
        auth_keyring_file=auth_keyring,
        auth_active_key_id="auth-2026",
        bootstrap_token_file=bootstrap_token,
    )
    assert "production vault and authentication active keys must be independent" in (
        settings.security_configuration_errors()
    )


def test_compose_secret_mount_mode_is_accepted(monkeypatch, tmp_path) -> None:
    # The same permission semantics are used for a Docker /run/secrets 0444 mount.
    path = tmp_path / "vault.json"
    _keyring(path, mode=0o444)
    monkeypatch.setattr(
        path.__class__, "is_relative_to", lambda self, other: str(other) == "/run/secrets"
    )
    assert load_keyring_file(path, environment="production")["k-2026"] == b"a" * 32


def test_bootstrap_capability_lifetime_has_a_safe_default_and_bounds() -> None:
    assert Settings().bootstrap_capability_lifetime_seconds == 24 * 60 * 60
    minimum_lifetime = Settings(bootstrap_capability_lifetime_seconds=5 * 60)
    assert minimum_lifetime.bootstrap_capability_lifetime_seconds == 5 * 60
    with pytest.raises(ValueError):
        Settings(bootstrap_capability_lifetime_seconds=5 * 60 - 1)
    with pytest.raises(ValueError):
        Settings(bootstrap_capability_lifetime_seconds=7 * 24 * 60 * 60 + 1)


def test_mobile_refresh_lifetime_has_an_inactive_default_and_hard_maximum() -> None:
    assert Settings().mobile_refresh_lifetime_days == 90
    assert Settings(mobile_refresh_lifetime_days=365).mobile_refresh_lifetime_days == 365
    with pytest.raises(ValueError):
        Settings(mobile_refresh_lifetime_days=366)


def test_bootstrap_descriptor_material_is_private_structured_and_backward_compatible(
    tmp_path,
) -> None:
    path = tmp_path / "bootstrap.token"
    _write_bootstrap_material(path, _bootstrap_descriptor())

    settings = Settings(bootstrap_token_file=path)
    material = settings.bootstrap_capability_material

    assert material is not None
    assert material.is_legacy is False
    assert material.token == BOOTSTRAP_TOKEN
    assert material.issued_at == ISSUED_AT
    assert material.expires_at == ISSUED_AT + timedelta(hours=1)
    assert material.installation_id == INSTALLATION_ID
    assert material.canonical_origin == "https://pandary.example.test"
    assert material.revoked_at is None
    assert BOOTSTRAP_TOKEN not in repr(material)
    assert settings.bootstrap_token == BOOTSTRAP_TOKEN
    assert load_bootstrap_token_file(path, environment="test") == BOOTSTRAP_TOKEN


def test_bootstrap_plain_token_fallback_retains_the_legacy_contract(tmp_path) -> None:
    path = tmp_path / "bootstrap.token"
    legacy_token = "legacy.token.with.punctuation!and+symbols=0123456789"
    _write_bootstrap_material(path, legacy_token + "\n")

    material = load_bootstrap_capability_material_file(path, environment="test")

    assert material.is_legacy is True
    assert material.token == legacy_token
    assert material.issued_at is None
    assert material.expires_at is None
    assert material.installation_id is None
    assert material.canonical_origin is None
    assert material.revoked_at is None


def test_bootstrap_descriptor_rejects_malformed_duplicate_and_invalid_schema_content(
    tmp_path,
) -> None:
    path = tmp_path / "bootstrap.token"
    invalid_material = (
        "{",
        (
            '{"schemaVersion":1,"schemaVersion":1,"token":"'
            + BOOTSTRAP_TOKEN
            + '","issuedAt":"2026-08-10T12:00:00Z","expiresAt":"2026-08-10T13:00:00Z",'
            + '"installationId":"12345678-1234-5678-9abc-def012345678",'
            + '"canonicalOrigin":"https://pandary.example.test","revokedAt":null}'
        ),
    )
    for material in invalid_material:
        _write_bootstrap_material(path, material)
        with pytest.raises(BootstrapMaterialConfigurationError):
            load_bootstrap_capability_material_file(path, environment="test")

    invalid_descriptors = (
        _bootstrap_descriptor(schemaVersion=1.0),
        _bootstrap_descriptor(schemaVersion=True),
        _bootstrap_descriptor(token=123),
        _bootstrap_descriptor(token="too-short"),
        _bootstrap_descriptor(issuedAt=123),
        _bootstrap_descriptor(issuedAt="2026-08-10T12:00:00"),
        _bootstrap_descriptor(expiresAt=123),
        _bootstrap_descriptor(expiresAt="2026-08-10T13:00:00+00:00"),
        _bootstrap_descriptor(expiresAt=_timestamp(ISSUED_AT)),
        _bootstrap_descriptor(expiresAt=_timestamp(ISSUED_AT + timedelta(minutes=4))),
        _bootstrap_descriptor(expiresAt=_timestamp(ISSUED_AT + timedelta(days=8))),
        _bootstrap_descriptor(revokedAt=False),
        _bootstrap_descriptor(revokedAt=_timestamp(ISSUED_AT - timedelta(seconds=1))),
        _bootstrap_descriptor(installationId=123),
        _bootstrap_descriptor(installationId=str(INSTALLATION_ID).upper()),
        _bootstrap_descriptor(canonicalOrigin=123),
        _bootstrap_descriptor(canonicalOrigin="https://pandary.example.test/setup"),
        _bootstrap_descriptor(canonicalOrigin="https://owner@pandary.example.test"),
        _bootstrap_descriptor(canonicalOrigin="https://pandary.example.test?unexpected=true"),
        _bootstrap_descriptor(canonicalOrigin="https://pandary.example.test/"),
        _bootstrap_descriptor(canonicalOrigin="https://bad_host.example.test"),
        _bootstrap_descriptor(canonicalOrigin="https://pandary.example.test:0"),
        _bootstrap_descriptor(canonicalOrigin="https://pandary%2eexample.test"),
    )
    for descriptor in invalid_descriptors:
        _write_bootstrap_material(path, descriptor)
        with pytest.raises(BootstrapMaterialConfigurationError):
            load_bootstrap_capability_material_file(path, environment="test")

    missing = _bootstrap_descriptor()
    del missing["revokedAt"]
    _write_bootstrap_material(path, missing)
    with pytest.raises(BootstrapMaterialConfigurationError):
        load_bootstrap_capability_material_file(path, environment="test")

    _write_bootstrap_material(path, _bootstrap_descriptor(unexpected="value"))
    with pytest.raises(BootstrapMaterialConfigurationError):
        load_bootstrap_capability_material_file(path, environment="test")


def test_bootstrap_material_rejects_unsafe_file_shapes_and_production_permissions(tmp_path) -> None:
    path = tmp_path / "bootstrap.token"
    _write_bootstrap_material(path, _bootstrap_descriptor(), mode=0o644)
    if os.name == "nt":
        assert load_bootstrap_capability_material_file(path, environment="production").token == (
            BOOTSTRAP_TOKEN
        )
    else:
        with pytest.raises(BootstrapMaterialConfigurationError, match="group/world"):
            load_bootstrap_capability_material_file(path, environment="production")

    oversized = tmp_path / "oversized.token"
    oversized.write_bytes(b"x" * (4 * 1024 + 1))
    with pytest.raises(BootstrapMaterialConfigurationError, match="bounded regular"):
        load_bootstrap_capability_material_file(oversized, environment="test")
    with pytest.raises(BootstrapMaterialConfigurationError, match="bounded regular"):
        load_bootstrap_capability_material_file(tmp_path, environment="test")

    symlink = tmp_path / "bootstrap-link.token"
    symlink.symlink_to(path)
    with pytest.raises(BootstrapMaterialConfigurationError, match="bounded regular"):
        load_bootstrap_capability_material_file(symlink, environment="test")
