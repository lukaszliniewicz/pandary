import ipaddress
import json
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr, ValidationError

from pandary.config import HumanVerificationConfigurationError, Settings
from pandary.db.models import Account
from pandary.identity import human_verification
from pandary.identity.client_address import client_network, resolve_client_address
from pandary.identity.human_verification import (
    TURNSTILE_SITEVERIFY_URL,
    VerificationResult,
    verify_human,
)
from pandary.identity.sign_in_guard import (
    has_known_device_cookie,
    is_known_device,
    issue_known_device_token,
    known_device_cookie_name,
)

NOW = datetime(2026, 12, 20, 12, 0, tzinfo=UTC)
TRUSTED = Settings(environment="test").trusted_proxy_networks


def _settings(**overrides: object) -> Settings:
    values: dict[str, object] = {
        "environment": "test",
        "database_url": SecretStr("postgresql+psycopg://unused"),
        "secret_key": SecretStr("sign-in-protection-test-secret"),
        "media_root": Path("/tmp/pandary-sign-in-protection-test"),
    }
    values.update(overrides)
    return Settings.model_validate(values)


# Client addresses


def test_untrusted_peer_cannot_choose_its_address() -> None:
    address = resolve_client_address("203.0.113.9", ["198.51.100.1"], TRUSTED)
    assert address == ipaddress.ip_address("203.0.113.9")


def test_trusted_proxies_are_skipped_from_the_right() -> None:
    # Client -> edge Caddy (172.18.0.3) -> web Caddy (peer 172.18.0.4) -> API.
    address = resolve_client_address("172.18.0.4", ["203.0.113.9, 172.18.0.3"], TRUSTED)
    assert address == ipaddress.ip_address("203.0.113.9")


def test_a_spoofed_left_entry_is_ignored_when_the_edge_appends() -> None:
    address = resolve_client_address(
        "172.18.0.4",
        ["198.51.100.66, 203.0.113.9, 172.18.0.3"],
        TRUSTED,
    )
    assert address == ipaddress.ip_address("203.0.113.9")


def test_lan_client_behind_the_edge_keeps_its_own_address() -> None:
    address = resolve_client_address("172.18.0.4", ["192.168.1.20, 172.18.0.3"], TRUSTED)
    assert address == ipaddress.ip_address("192.168.1.20")


def test_malformed_hop_is_attributed_to_the_proxy_that_sent_it() -> None:
    address = resolve_client_address("172.18.0.4", ["not-an-address, 172.18.0.3"], TRUSTED)
    assert address == ipaddress.ip_address("172.18.0.3")


def test_ipv4_mapped_and_bracketed_addresses_are_normalised() -> None:
    assert resolve_client_address("::ffff:203.0.113.9", [], TRUSTED) == ipaddress.ip_address(
        "203.0.113.9"
    )
    assert resolve_client_address("127.0.0.1", ["[2001:db8::1]"], TRUSTED) == ipaddress.ip_address(
        "2001:db8::1"
    )


def test_ipv6_clients_are_grouped_by_subscriber_prefix() -> None:
    first = client_network(ipaddress.ip_address("2001:db8:1:2::1"))
    second = client_network(ipaddress.ip_address("2001:db8:1:2:ffff::9"))
    other = client_network(ipaddress.ip_address("2001:db8:1:3::1"))
    assert first == second == "2001:db8:1:2::/64"
    assert other != first
    assert client_network(ipaddress.ip_address("203.0.113.9")) == "203.0.113.9"
    assert client_network(None) == "unknown"


# Configuration


def test_invalid_trusted_proxy_is_rejected_at_startup() -> None:
    with pytest.raises(ValidationError):
        _settings(trusted_proxies="10.0.0.0/8 not-a-range")


def test_network_verification_must_start_before_the_block() -> None:
    with pytest.raises(ValidationError):
        _settings(auth_network_verification_after=30, auth_network_attempt_limit=30)


def test_turnstile_without_keys_is_reported_as_misconfigured() -> None:
    settings = _settings(human_verification="turnstile", turnstile_site_key="site-key")
    with pytest.raises(HumanVerificationConfigurationError):
        _ = settings.human_verification_config
    assert any("human verification" in error for error in settings.security_configuration_errors())


def test_verification_file_replaces_environment_settings(tmp_path: Path) -> None:
    path = tmp_path / "human_verification.json"
    path.write_text(
        json.dumps(
            {
                "provider": "turnstile",
                "policy": "always",
                "turnstile_site_key": "1x00000000000000000000AA",
                "turnstile_secret_key": "1x0000000000000000000000000000000AA",
            }
        ),
        encoding="utf-8",
    )
    settings = _settings(human_verification="off", human_verification_file=path)
    config = settings.human_verification_config
    assert config.provider == "turnstile"
    assert config.policy == "always"
    assert config.turnstile_secret_key == "1x0000000000000000000000000000000AA"
    assert "turnstile_secret_key" not in repr(config)


def test_empty_or_missing_verification_file_leaves_environment_settings(tmp_path: Path) -> None:
    empty = tmp_path / "empty.json"
    empty.write_text("\n", encoding="utf-8")
    for path in (empty, tmp_path / "missing.json"):
        config = _turnstile_settings(human_verification_file=path)
        assert config.human_verification_config.provider == "turnstile"


def test_unknown_keys_in_the_verification_file_are_rejected(tmp_path: Path) -> None:
    path = tmp_path / "human_verification.json"
    path.write_text('{"provider": "turnstile", "secret": "oops"}', encoding="utf-8")
    with pytest.raises(HumanVerificationConfigurationError):
        _ = _settings(human_verification_file=path).human_verification_config


# Known devices


def _account(password_changed_at: datetime = NOW - timedelta(days=3)) -> Account:
    return Account(
        id=uuid.uuid7(),
        email="pat@example.test",
        normalized_email="pat@example.test",
        password_hash="unused",
        password_changed_at=password_changed_at,
    )


def test_known_device_token_matches_only_its_account_and_password() -> None:
    account = _account()
    key = b"k" * 32
    keys = (key,)
    token = issue_known_device_token(account, auth_key=key, now=NOW)
    assert is_known_device(token, account, auth_keys=keys, now=NOW + timedelta(days=30))
    assert not is_known_device(token, _account(), auth_keys=keys, now=NOW)
    assert not is_known_device(token, account, auth_keys=(b"x" * 32,), now=NOW)
    assert not is_known_device(token[:-2] + "AA", account, auth_keys=keys, now=NOW)
    assert not is_known_device(token, account, auth_keys=keys, now=NOW + timedelta(days=181))
    assert not is_known_device(None, account, auth_keys=keys, now=NOW)
    account.password_changed_at = NOW + timedelta(minutes=1)
    assert not is_known_device(token, account, auth_keys=keys, now=NOW + timedelta(minutes=2))


def test_known_device_token_survives_an_authentication_key_rotation() -> None:
    account = _account()
    retired = b"r" * 32
    token = issue_known_device_token(account, auth_key=retired, now=NOW)
    assert is_known_device(token, account, auth_keys=(b"a" * 32, retired), now=NOW)
    assert not is_known_device(token, account, auth_keys=(b"a" * 32,), now=NOW)


def test_known_device_cookies_are_kept_per_account() -> None:
    first, second = _account(), _account()
    assert known_device_cookie_name(first.id) != known_device_cookie_name(second.id)
    assert has_known_device_cookie({known_device_cookie_name(second.id): "token"})
    assert not has_known_device_cookie({"pandary_session": "token"})


def test_known_device_token_ignores_the_session_time_zone() -> None:
    account = _account()
    key = b"k" * 32
    token = issue_known_device_token(account, auth_key=key, now=NOW)
    account.password_changed_at = account.password_changed_at.astimezone(
        datetime.now().astimezone().tzinfo
    )
    assert is_known_device(token, account, auth_keys=(key,), now=NOW)


# Human verification


@pytest.fixture
def spent(monkeypatch: pytest.MonkeyPatch) -> set[bytes]:
    digests: set[bytes] = set()

    async def fake_spend(_session: object, *, token_digest: bytes, **_: object) -> bool:
        if token_digest in digests:
            return False
        digests.add(token_digest)
        return True

    monkeypatch.setattr(human_verification, "spend_verification", fake_spend)
    return digests


async def _verify(
    token: str,
    settings: Settings,
    *,
    transport: httpx.MockTransport | None = None,
) -> VerificationResult:
    async with httpx.AsyncClient(
        transport=transport or httpx.MockTransport(lambda _: httpx.Response(500))
    ) as client:
        return await verify_human(
            token,
            config=settings.human_verification_config,
            settings=settings,
            client=client,
            client_address=ipaddress.ip_address("203.0.113.9"),
            session=None,  # type: ignore[arg-type]
            now=datetime.now(UTC),
        )


def _turnstile_settings(**overrides: object) -> Settings:
    return _settings(
        human_verification="turnstile",
        turnstile_site_key="1x00000000000000000000AA",
        turnstile_secret_key="1x0000000000000000000000000000000AA",
        **overrides,
    )


def _siteverify(body: dict[str, object], status_code: int = 200) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == TURNSTILE_SITEVERIFY_URL
        form = dict(httpx.QueryParams(request.content.decode()))
        assert form["secret"] == "1x0000000000000000000000000000000AA"
        assert form["remoteip"] == "203.0.113.9"
        return httpx.Response(status_code, json=body)

    return httpx.MockTransport(handler)


async def test_turnstile_success_is_spent_once(spent: set[bytes]) -> None:
    settings = _turnstile_settings()
    transport = _siteverify({"success": True, "hostname": "example.com", "error-codes": []})
    token = "XXXX.DUMMY.TOKEN.XXXX"
    assert await _verify(token, settings, transport=transport) == VerificationResult.VERIFIED
    assert await _verify(token, settings, transport=transport) == VerificationResult.FAILED


@pytest.mark.parametrize(
    ("body", "status_code", "expected"),
    [
        ({"success": False, "error-codes": ["timeout-or-duplicate"]}, 200, "failed"),
        ({"success": False, "error-codes": ["invalid-input-response"]}, 200, "failed"),
        ({"success": False, "error-codes": ["invalid-input-secret"]}, 200, "unavailable"),
        ({"success": False, "error-codes": ["internal-error"]}, 200, "unavailable"),
        ({"success": True, "action": "checkout"}, 200, "failed"),
        ({}, 502, "unavailable"),
    ],
)
async def test_turnstile_outcomes(
    spent: set[bytes],
    body: dict[str, object],
    status_code: int,
    expected: str,
) -> None:
    result = await _verify(
        "token",
        _turnstile_settings(),
        transport=_siteverify(body, status_code),
    )
    assert result == VerificationResult(expected)
    assert not spent


async def test_turnstile_unreachable_is_unavailable(spent: set[bytes]) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectTimeout("timed out", request=request)

    result = await _verify("token", _turnstile_settings(), transport=httpx.MockTransport(handler))
    assert result == VerificationResult.UNAVAILABLE


async def test_production_turnstile_requires_this_sites_hostname(spent: set[bytes]) -> None:
    settings = _turnstile_settings(
        environment="production", web_origin="https://pandary.example.test"
    )
    foreign = _siteverify({"success": True, "hostname": "example.com", "action": "sign-in"})
    assert await _verify("token-a", settings, transport=foreign) == VerificationResult.FAILED
    own = _siteverify({"success": True, "hostname": "pandary.example.test", "action": "sign-in"})
    assert await _verify("token-b", settings, transport=own) == VerificationResult.VERIFIED
