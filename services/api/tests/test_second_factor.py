from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import parse_qs, unquote, urlsplit

import pytest
from pydantic import SecretStr

from pandary.config import Settings
from pandary.identity.second_factor import (
    RECOVERY_CODE_ALPHABET,
    RECOVERY_CODE_COUNT,
    RECOVERY_CODE_LENGTH,
    encrypt_second_factor_secret,
    generate_recovery_codes,
    issue_second_factor_challenge,
    matching_second_factor_step,
    normalize_recovery_code,
    normalize_totp_code,
    parse_second_factor_challenge,
    recovery_code_digest,
    second_factor_challenge_matches,
)
from pandary.identity.totp import (
    authenticator_uri,
    decode_secret,
    encode_secret,
    generate_secret,
    totp,
    verify_totp,
)
from pandary.secret_vault import NIL_WORKSPACE_ID

RFC_SECRET = b"12345678901234567890"
NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def _settings(tmp_path: Path) -> Settings:
    return Settings(
        _env_file=None,
        environment="test",
        database_url=SecretStr("postgresql+psycopg://unused"),
        secret_key=SecretStr("second-factor-unit-secret"),
        media_root=tmp_path,
    )


def _account(password_changed_at: datetime = NOW - timedelta(days=2)) -> SimpleNamespace:
    return SimpleNamespace(
        id=uuid.uuid7(),
        email="Alice+Tag@Example.Test",
        password_changed_at=password_changed_at,
    )


def _factor(
    account_id: uuid.UUID, created_at: datetime = NOW - timedelta(minutes=5)
) -> SimpleNamespace:
    return SimpleNamespace(
        account_id=account_id,
        created_at=created_at,
        confirmed_at=NOW - timedelta(minutes=4),
        last_used_step=None,
    )


@pytest.mark.parametrize(
    ("timestamp", "expected"),
    [
        (59, "94287082"),
        (1111111109, "07081804"),
        (1111111111, "14050471"),
        (1234567890, "89005924"),
        (2000000000, "69279037"),
        (20000000000, "65353130"),
    ],
)
def test_rfc_6238_sha1_test_vectors(timestamp: int, expected: str) -> None:
    assert totp(RFC_SECRET, timestamp, digits=8) == expected


def test_default_six_digit_code_matches_rfc_sha1_vector() -> None:
    assert totp(RFC_SECRET, 59) == "287082"


def test_tolerance_accepts_one_step_each_way_and_rejects_further_steps() -> None:
    now = 1_234_567_890
    current_step = now // 30
    for delta in (-1, 0, 1):
        code = totp(RFC_SECRET, (current_step + delta) * 30)
        assert verify_totp(RFC_SECRET, code, now) == current_step + delta
    for delta in (-2, 2):
        code = totp(RFC_SECRET, (current_step + delta) * 30)
        assert verify_totp(RFC_SECRET, code, now) is None


def test_totp_replay_is_rejected_once_a_step_has_been_used(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    account = _account()
    secret = generate_secret()
    ciphertext, key_id, envelope_version = encrypt_second_factor_secret(
        secret, settings=settings, account_id=account.id
    )
    factor = SimpleNamespace(
        account_id=account.id,
        credential_ciphertext=ciphertext,
        credential_key_id=key_id,
        credential_envelope_version=envelope_version,
        credential_key_version=envelope_version,
        created_at=NOW - timedelta(minutes=1),
        last_used_step=None,
    )
    code = totp(secret, NOW)
    step = matching_second_factor_step(factor, code, settings=settings, now=NOW)
    assert step is not None
    factor.last_used_step = step
    assert matching_second_factor_step(factor, code, settings=settings, now=NOW) is None
    next_code = totp(secret, NOW + timedelta(seconds=30))
    assert matching_second_factor_step(factor, next_code, settings=settings, now=NOW) == step + 1


def test_secret_encoding_and_authenticator_uri_are_correctly_encoded() -> None:
    secret = generate_secret()
    assert len(secret) == 20
    encoded = encode_secret(secret)
    assert len(encoded) == 32
    assert "=" not in encoded
    assert decode_secret(encoded) == secret

    uri = authenticator_uri(secret, "Alice+Tag@Example.Test")
    parsed = urlsplit(uri)
    assert parsed.scheme == "otpauth"
    assert parsed.netloc == "totp"
    assert unquote(parsed.path) == "/Pandary:Alice+Tag@Example.Test"
    assert "%40" in parsed.path
    query = parse_qs(parsed.query)
    assert query["secret"] == [encoded]
    assert query["issuer"] == ["Pandary"]
    assert query["algorithm"] == ["SHA1"]
    assert query["digits"] == ["6"]
    assert query["period"] == ["30"]


def test_challenge_tampering_expiry_client_kind_and_state_invalidation() -> None:
    account = _account()
    factor = _factor(account.id)
    key = b"a" * 32
    rotated = b"b" * 32
    token = issue_second_factor_challenge(account, factor, client_kind="web", auth_key=key, now=NOW)
    parsed = parse_second_factor_challenge(token, auth_keys=(rotated, key), now=NOW)
    assert parsed is not None
    assert parsed.account_id == account.id
    assert second_factor_challenge_matches(
        parsed, client_kind="web", account=account, factor=factor
    )
    assert not second_factor_challenge_matches(
        parsed, client_kind="mobile", account=account, factor=factor
    )
    assert parse_second_factor_challenge(token, auth_keys=(rotated,), now=NOW) is None
    assert (
        parse_second_factor_challenge(token, auth_keys=(key,), now=NOW + timedelta(seconds=301))
        is None
    )
    parts = token.split(".")
    tampered = ".".join((*parts[:-1], parts[-1][:-1] + ("A" if parts[-1][-1] != "A" else "B")))
    assert parse_second_factor_challenge(tampered, auth_keys=(key,), now=NOW) is None
    non_ascii = token[:-1] + "é"
    assert parse_second_factor_challenge(non_ascii, auth_keys=(key,), now=NOW) is None
    assert (
        parse_second_factor_challenge(token.replace(".", ".é", 1), auth_keys=(key,), now=NOW)
        is None
    )
    changed_account = _account(password_changed_at=NOW)
    assert not second_factor_challenge_matches(
        parsed, client_kind="web", account=changed_account, factor=factor
    )
    replaced = _factor(account.id, created_at=NOW)
    assert not second_factor_challenge_matches(
        parsed, client_kind="web", account=account, factor=replaced
    )


def test_recovery_codes_are_unambiguous_grouped_and_normalised() -> None:
    codes = generate_recovery_codes()
    assert len(codes) == RECOVERY_CODE_COUNT
    assert len(set(codes)) == RECOVERY_CODE_COUNT
    assert set(RECOVERY_CODE_ALPHABET) == set("0123456789ABCDEFGHJKMNPQRSTVWXYZ")
    assert len(RECOVERY_CODE_ALPHABET) == 32
    for displayed in codes:
        groups = displayed.split("-")
        assert all(len(group) == 5 for group in groups)
        compact = displayed.replace("-", "")
        assert len(compact) == RECOVERY_CODE_LENGTH == 20
        assert set(compact) <= set(RECOVERY_CODE_ALPHABET)
        assert normalize_recovery_code(displayed) == compact
        assert normalize_recovery_code(compact.lower()) == compact
        assert normalize_recovery_code(" ".join(compact.lower())) == compact
        assert normalize_recovery_code(displayed.lower().replace("-", " ")) == compact
    assert normalize_recovery_code("I" * 20) is None
    assert normalize_recovery_code("A" * 19) is None
    assert normalize_recovery_code("wrong") is None


def test_recovery_code_digest_is_bound_to_account_and_code_not_key_ring() -> None:
    compact = normalize_recovery_code(generate_recovery_codes()[0])
    assert compact is not None
    account_id = uuid.uuid7()
    digest = recovery_code_digest(account_id, compact)
    assert digest == recovery_code_digest(account_id, compact)
    assert digest != recovery_code_digest(uuid.uuid7(), compact)
    other = normalize_recovery_code(generate_recovery_codes()[1])
    assert other is not None
    assert digest != recovery_code_digest(account_id, other)
    assert NIL_WORKSPACE_ID.int == 0


def test_totp_code_normalisation_strips_spaces_dashes_and_unicode_digits() -> None:
    arabic = "".join(chr(0x0660 + int(character)) for character in "123456")
    fullwidth = "".join(chr(0xFF10 + int(character)) for character in "123456")
    assert normalize_totp_code("123456") == "123456"
    assert normalize_totp_code("123 456") == "123456"
    assert normalize_totp_code("12-34-56") == "123456"
    assert normalize_totp_code("12 " + chr(0x2013) + " 34 - 56") == "123456"
    assert normalize_totp_code(arabic) == "123456"
    assert normalize_totp_code(fullwidth) == "123456"
    assert normalize_totp_code(arabic[0] + " " + arabic[1:3] + "-" + arabic[3:]) == "123456"
    assert normalize_totp_code("12345") is None
    assert normalize_totp_code("1234567") is None
    assert normalize_totp_code("12345a") is None
    assert normalize_totp_code("") is None
    assert normalize_totp_code(arabic[:5]) is None
    assert normalize_totp_code("12345" + chr(0x00B2)) is None
    assert normalize_recovery_code(chr(0x0131) * 20) is None
