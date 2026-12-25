from pathlib import Path

from pydantic import SecretStr

from pandary.api.auth import _pairing_grant_digest, _pairing_redeem_throttle_digest
from pandary.config import Settings
from pandary.db.models import PairingGrant
from pandary.main import create_app


def _test_settings() -> Settings:
    return Settings(
        environment="test",
        database_url=SecretStr("postgresql+psycopg://unused"),
        secret_key=SecretStr("pairing-grants-test-secret"),
        media_root=Path("/tmp/pandary-pairing-grants-test"),
    )


def test_pairing_grant_digest_is_domain_separated_and_model_has_terminal_fields() -> None:
    grant = "A" * 43
    assert _pairing_grant_digest(grant) != _pairing_grant_digest("B" * 43)
    assert _pairing_grant_digest(grant) != grant.encode()
    columns = PairingGrant.__table__.c
    assert {
        "grant_digest",
        "installation_id",
        "canonical_origin",
        "issuer_session_id",
        "issuer_device_id",
        "issued_password_changed_at",
        "consumed_at",
        "revoked_at",
        "redeemed_session_id",
        "redeemed_device_id",
    } <= set(columns.keys())


def test_pairing_redeem_throttle_digest_scopes_same_grant_only() -> None:
    grant_a = "A" * 43
    grant_b = "B" * 43
    settings = _test_settings()
    digest_a = _pairing_redeem_throttle_digest(grant_a, settings)
    assert digest_a == _pairing_redeem_throttle_digest(grant_a, settings)
    assert digest_a != _pairing_redeem_throttle_digest(grant_b, settings)
    assert grant_a.encode() not in digest_a


def test_pairing_grant_openapi_keeps_issue_private_and_redeem_public() -> None:
    app = create_app(_test_settings())
    paths = app.openapi()["paths"]
    assert "/api/v1/auth/pairing-grants" in paths
    assert "/api/v1/auth/pairing-grants/redeem" in paths
    assert "/api/v1/auth/pairing-grants/revoke" in paths
    assert paths["/api/v1/auth/pairing-grants"]["post"]["security"]
    assert "security" not in paths["/api/v1/auth/pairing-grants/redeem"]["post"]
