import asyncio
import uuid
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from typing import Any

import pytest
from pydantic import SecretStr

from pandary import mail as mail_module
from pandary.api import password_reset
from pandary.config import Settings
from pandary.db.models import Account
from pandary.identity.sign_in_guard import issue_known_device_token, known_device_cookie_name
from pandary.mail import MailConfig

NOW = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)


def _settings() -> Settings:
    return Settings(environment="test", secret_key=SecretStr("known-device-test-secret"))


def _account() -> Account:
    return Account(
        id=uuid.uuid7(),
        email="pat@example.test",
        normalized_email="pat@example.test",
        password_hash="unused",
        password_changed_at=NOW - timedelta(days=1),
    )


def _valid_cookie(account: Account, settings: Settings) -> tuple[str, str]:
    return (
        known_device_cookie_name(account.id),
        issue_known_device_token(account, auth_key=settings.auth_active_key, now=NOW),
    )


class _RecordingSession:
    def __init__(self, accounts: list[Account]) -> None:
        self.accounts = accounts
        self.queries: list[Any] = []

    async def scalars(self, statement: Any) -> Any:
        self.queries.append(statement)
        return iter(self.accounts)


async def test_malformed_cookies_do_no_database_work() -> None:
    settings = _settings()
    session = _RecordingSession([])
    cookies = {
        "pandary_known_device_nothex": "v1.value.1.AAAA",
        known_device_cookie_name(uuid.uuid7()): "not-a-token",
    }
    result = await password_reset._known_device(
        session,
        SimpleNamespace(cookies=cookies),
        settings=settings,
        now=NOW,
    )
    assert result is False
    assert session.queries == []


async def test_only_ten_cookies_are_considered_and_accounts_load_once() -> None:
    settings = _settings()
    accounts = [_account() for _ in range(11)]
    cookies: dict[str, str] = {}
    for account in accounts[:10]:
        cookies[known_device_cookie_name(account.id)] = f"v1.{account.id.hex}.1.AAAA"
    valid_name, valid_value = _valid_cookie(accounts[10], settings)
    cookies[valid_name] = valid_value
    session = _RecordingSession(accounts)

    result = await password_reset._known_device(
        session,
        SimpleNamespace(cookies=cookies),
        settings=settings,
        now=NOW,
    )
    assert result is False
    assert len(session.queries) == 1

    first_cookies = dict(list(cookies.items())[:9])
    valid_name, valid_value = _valid_cookie(accounts[9], settings)
    first_cookies[valid_name] = valid_value
    session = _RecordingSession(accounts)
    result = await password_reset._known_device(
        session,
        SimpleNamespace(cookies=first_cookies),
        settings=settings,
        now=NOW,
    )
    assert result is True
    assert len(session.queries) == 1


def _config() -> MailConfig:
    return MailConfig(
        host="smtp.example.test",
        port=25,
        security="none",
        username=None,
        password=None,
        from_address="pandary@example.test",
        from_name=None,
    )


async def test_a_changed_password_mail_waits_for_a_slot(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    delivered: list[object] = []
    monkeypatch.setattr(
        mail_module,
        "_deliver",
        lambda config, message: delivered.append(message),
    )
    monkeypatch.setattr(mail_module, "MAIL_QUEUE_LIMIT", 1)
    monkeypatch.setattr(mail_module, "_pending_mail", 1)

    async def release() -> None:
        await asyncio.sleep(0.2)
        mail_module._pending_mail = 0

    releasing = asyncio.create_task(release())
    await password_reset._send_changed_mail(_config(), "pat@example.test")
    assert len(delivered) == 1
    assert mail_module._pending_mail == 0
    await releasing


async def test_the_reset_work_waits_for_the_injected_delay(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    recorded: list[float] = []

    async def prepare(*args: object, **kwargs: object) -> None:
        recorded.append(asyncio.get_running_loop().time())

    monkeypatch.setattr(password_reset, "_prepare_reset", prepare)
    monkeypatch.setattr(password_reset, "_reset_delay", lambda: 0.3)
    started = asyncio.get_running_loop().time()
    await password_reset._prepare_reset_after_delay(
        None,  # type: ignore[arg-type]
        normalized="pat@example.test",
        settings=_settings(),
    )
    assert recorded
    assert recorded[0] - started >= 0.3


def test_the_reset_delay_stays_between_half_and_two_seconds() -> None:
    values = [password_reset._reset_delay() for _ in range(100)]
    assert all(0.5 <= value <= 2.0 for value in values)
