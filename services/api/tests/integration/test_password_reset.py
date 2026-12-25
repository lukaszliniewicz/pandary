"""Disposable PostgreSQL acceptance for password-reset mail."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary import mail as mail_module
from pandary.api.password_reset import RESET_MAIL_WINDOW_SECONDS, RESET_TOKEN_LIFETIME
from pandary.config import Settings
from pandary.db.models import (
    Account,
    AuditEvent,
    AuthenticationThrottle,
    OutboxEvent,
    PasswordResetToken,
    WorkspaceMember,
)
from pandary.identity.sign_in_guard import issue_known_device_token, known_device_cookie_name
from pandary.identity.totp import decode_secret, totp
from pandary.mail import MailError, MailFailure
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
EMAIL = "owner@example.test"
PASSWORD = "a long password reset password"
NEW_PASSWORD = "a completely new reset password"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


@pytest.fixture(autouse=True)
def _no_reset_delay(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("pandary.api.password_reset._reset_delay", lambda: 0.0)


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "TRUNCATE TABLE authentication_throttles, spent_verifications, accounts CASCADE"
                )
            )
    finally:
        await engine.dispose()


def _mail_file(tmp_path: Path) -> Path:
    path = tmp_path / "mail.json"
    path.write_text(
        json.dumps(
            {
                "host": "smtp.example.test",
                "port": 2525,
                "security": "none",
                "from": "Pandary <pandary@example.test>",
            }
        ),
        encoding="utf-8",
    )
    return path


def _app(tmp_path: Path, *, mail: bool = True, **overrides: object) -> Any:
    assert DATABASE_URL is not None
    values: dict[str, object] = {
        "environment": "test",
        "database_url": SecretStr(DATABASE_URL),
        "media_root": tmp_path,
        "secret_key": SecretStr("password-reset-integration-secret"),
    }
    if mail:
        values["mail_file"] = _mail_file(tmp_path)
    values.update(overrides)
    return create_app(Settings.model_validate(values))


class Mailbox:
    def __init__(self) -> None:
        self.sent: list[dict[str, str]] = []

    async def __call__(
        self,
        config: object,
        to: str,
        subject: str,
        text: str,
        *,
        message_id: str | None = None,
        slot_held: bool = False,
    ) -> None:
        self.sent.append(
            {
                "to": to,
                "subject": subject,
                "text": text,
                "message_id": message_id or "",
            }
        )

    def token(self, index: int = -1) -> str:
        match = re.search(r"#token=([A-Za-z0-9_-]+)", self.sent[index]["text"])
        assert match is not None
        return match.group(1)


@asynccontextmanager
async def _running(tmp_path: Path, *, mail: bool = True, **overrides: object):
    await _truncate()
    app = _app(tmp_path, mail=mail, **overrides)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, client=("198.51.100.30", 40_000))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield app, client


async def _bootstrap(client: httpx.AsyncClient) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={"email": EMAIL, "password": PASSWORD, "workspace_name": "Reset home"},
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _request(client: httpx.AsyncClient, email: str = EMAIL) -> httpx.Response:
    return await client.post("/api/v1/auth/password-reset", json={"email": email})


async def _confirm(
    client: httpx.AsyncClient, token: str, password: str = NEW_PASSWORD
) -> httpx.Response:
    return await client.post(
        "/api/v1/auth/password-reset/confirm",
        json={"token": token, "new_password": password},
    )


@pytest.mark.asyncio
async def test_reset_ends_sessions_is_single_use_and_is_audited(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mailbox = Mailbox()
    monkeypatch.setattr("pandary.api.password_reset.send_mail", mailbox)
    async with _running(tmp_path) as (app, client):
        body = await _bootstrap(client)
        headers = {"X-CSRF-Token": body["csrf_token"]}
        workspace_id = uuid.UUID(body["workspace"]["id"])
        second = await client.post(
            "/api/v1/identity/workspaces",
            headers=headers,
            json={"name": "Second home", "slug": "second-home"},
        )
        assert second.status_code == 201, second.text
        second_workspace_id = uuid.UUID(second.json()["id"])

        requested = await _request(client)
        assert requested.status_code == 202, requested.text
        assert requested.json() == {
            "detail": "If that address belongs to an account, a reset link is on its way."
        }
        assert len(mailbox.sent) == 1
        assert mailbox.sent[0]["to"] == EMAIL
        assert mailbox.sent[0]["subject"] == "Pandary: reset your password"
        token = mailbox.token()

        confirmed = await _confirm(client, token)
        assert confirmed.status_code == 204, confirmed.text
        assert (await client.get("/api/v1/auth/me")).status_code == 401
        assert mailbox.sent[-1]["subject"] == "Pandary: your password was changed"

        replayed = await _confirm(client, token)
        assert replayed.status_code == 400
        assert replayed.json()["detail"]["code"] == "reset_token_invalid"

        login = await client.post(
            "/api/v1/auth/login", json={"email": EMAIL, "password": NEW_PASSWORD}
        )
        assert login.status_code == 200, login.text

    async with app.state.session_factory() as session:
        audits = list(
            await session.scalars(
                select(AuditEvent).where(AuditEvent.action == "identity.password_reset_by_mail")
            )
        )
        assert {audit.workspace_id for audit in audits} == {
            workspace_id,
            second_workspace_id,
        }
        for audit in audits:
            assert token not in str(audit.detail)
        outbox = list(await session.scalars(select(OutboxEvent)))
        for event in outbox:
            assert token not in str(event.payload)


@pytest.mark.asyncio
async def test_unknown_disabled_and_repeat_addresses_get_the_same_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mailbox = Mailbox()
    monkeypatch.setattr("pandary.api.password_reset.send_mail", mailbox)
    async with _running(tmp_path) as (app, client):
        await _bootstrap(client)
        known = await _request(client)
        unknown = await _request(client, "nobody@example.test")
        assert known.status_code == unknown.status_code == 202
        assert known.json() == unknown.json()
        assert len(mailbox.sent) == 1

        async with app.state.session_factory() as session:
            account = await session.scalar(select(Account).where(Account.normalized_email == EMAIL))
            assert account is not None
            account.is_active = False
            await session.commit()
        disabled = await _request(client)
        assert disabled.status_code == 202
        assert disabled.json() == known.json()
        assert len(mailbox.sent) == 1
        async with app.state.session_factory() as session:
            account = await session.scalar(select(Account).where(Account.normalized_email == EMAIL))
            assert account is not None
            account.is_active = True
            await session.commit()

        for _ in range(3):
            limited = await _request(client)
            assert limited.status_code == 202
            assert limited.json() == known.json()
        assert len(mailbox.sent) == 3


@pytest.mark.asyncio
async def test_a_new_request_replaces_the_older_link(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mailbox = Mailbox()
    monkeypatch.setattr("pandary.api.password_reset.send_mail", mailbox)
    async with _running(tmp_path) as (_, client):
        await _bootstrap(client)
        await _request(client)
        first = mailbox.token()
        await _request(client)
        second = mailbox.token()
        assert first != second
        assert (await _confirm(client, first)).status_code == 400
        assert (await _confirm(client, second)).status_code == 204


@pytest.mark.asyncio
async def test_a_full_mail_queue_leaves_the_token_and_counter(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mailbox = Mailbox()
    monkeypatch.setattr("pandary.api.password_reset.send_mail", mailbox)
    async with _running(tmp_path) as (app, client):
        await _bootstrap(client)
        assert (await _request(client)).status_code == 202
        token = mailbox.token()
        monkeypatch.setattr(mail_module, "MAIL_QUEUE_LIMIT", 0)
        assert (await _request(client)).status_code == 202
        monkeypatch.setattr(mail_module, "MAIL_QUEUE_LIMIT", 8)
        assert len(mailbox.sent) == 1
        async with app.state.session_factory() as session:
            counter = await session.scalar(
                select(AuthenticationThrottle).where(
                    AuthenticationThrottle.kind == "password_reset_mail"
                )
            )
            assert counter is not None
            assert counter.failure_count == 1
        assert (await _confirm(client, token)).status_code == 204


@pytest.mark.asyncio
async def test_expired_token_is_refused(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    mailbox = Mailbox()
    monkeypatch.setattr("pandary.api.password_reset.send_mail", mailbox)
    async with _running(tmp_path) as (app, client):
        await _bootstrap(client)
        await _request(client)
        token = mailbox.token()
        async with app.state.session_factory() as session:
            row = await session.scalar(select(PasswordResetToken))
            assert row is not None
            row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
            await session.commit()
        expired = await _confirm(client, token)
        assert expired.status_code == 400
        assert expired.json()["detail"]["code"] == "reset_token_invalid"


@pytest.mark.asyncio
async def test_a_password_change_deletes_the_open_token(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mailbox = Mailbox()
    monkeypatch.setattr("pandary.api.password_reset.send_mail", mailbox)
    async with _running(tmp_path) as (app, client):
        body = await _bootstrap(client)
        headers = {"X-CSRF-Token": body["csrf_token"]}
        await _request(client)
        token = mailbox.token()
        changed = await client.post(
            "/api/v1/auth/change-password",
            headers=headers,
            json={"current_password": PASSWORD, "new_password": NEW_PASSWORD},
        )
        assert changed.status_code == 204, changed.text
        async with app.state.session_factory() as session:
            assert await session.scalar(select(PasswordResetToken)) is None
        assert (await _confirm(client, token)).status_code == 400


@pytest.mark.asyncio
async def test_password_rules_are_checked_before_the_token_is_consumed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mailbox = Mailbox()
    monkeypatch.setattr("pandary.api.password_reset.send_mail", mailbox)
    async with _running(tmp_path) as (_, client):
        await _bootstrap(client)
        await _request(client)
        token = mailbox.token()
        short = await _confirm(client, token, "short")
        assert short.status_code == 422
        assert (await _confirm(client, token)).status_code == 204


@pytest.mark.asyncio
async def test_second_factor_stays_on_for_the_next_sign_in(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mailbox = Mailbox()
    monkeypatch.setattr("pandary.api.password_reset.send_mail", mailbox)
    async with _running(tmp_path) as (_, client):
        body = await _bootstrap(client)
        headers = {"X-CSRF-Token": body["csrf_token"]}
        setup = await client.post(
            "/api/v1/auth/second-factor/setup",
            headers=headers,
            json={"current_password": PASSWORD},
        )
        assert setup.status_code == 200, setup.text
        secret = decode_secret(setup.json()["secret"])
        confirmed = await client.post(
            "/api/v1/auth/second-factor/confirm",
            headers=headers,
            json={"code": totp(secret, datetime.now(UTC))},
        )
        assert confirmed.status_code == 200, confirmed.text

        await _request(client)
        assert (await _confirm(client, mailbox.token())).status_code == 204
        login = await client.post(
            "/api/v1/auth/login", json={"email": EMAIL, "password": NEW_PASSWORD}
        )
        assert login.status_code == 403
        assert login.json()["detail"]["code"] == "second_factor_required"


@pytest.mark.asyncio
async def test_a_failed_mail_logs_no_token(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    caplog: pytest.LogCaptureFixture,
) -> None:
    sent: list[str] = []

    async def failing(
        config: object,
        to: str,
        subject: str,
        text: str,
        *,
        message_id: str | None = None,
        slot_held: bool = False,
    ) -> None:
        sent.append(text)
        raise MailError(MailFailure.UNREACHABLE, retryable=True)

    monkeypatch.setattr("pandary.api.password_reset.send_mail", failing)
    with caplog.at_level(logging.WARNING):
        async with _running(tmp_path) as (_, client):
            await _bootstrap(client)
            assert (await _request(client)).status_code == 202
    token = re.search(r"#token=([A-Za-z0-9_-]+)", sent[0])
    assert token is not None
    assert "A password reset mail was not sent: unreachable" in caplog.text
    assert token.group(1) not in caplog.text


@pytest.mark.asyncio
async def test_mail_off_refuses_the_request_and_is_reported_in_status(tmp_path: Path) -> None:
    async with _running(tmp_path, mail=False) as (_, client):
        await _bootstrap(client)
        refused = await _request(client)
        assert refused.status_code == 409
        assert refused.json()["detail"]["code"] == "mail_not_configured"
        status_response = await client.get("/api/v1/auth/status")
        assert status_response.json()["password_reset_available"] is False
    async with _running(tmp_path, mail=True) as (_, client):
        await _bootstrap(client)
        assert (await client.get("/api/v1/auth/status")).json()["password_reset_available"] is True


def test_the_address_window_matches_the_link_lifetime() -> None:
    assert RESET_TOKEN_LIFETIME.total_seconds() == RESET_MAIL_WINDOW_SECONDS


@pytest.mark.asyncio
async def test_requests_are_counted_per_network(tmp_path: Path) -> None:
    async with _running(
        tmp_path,
        auth_network_attempt_limit=3,
        auth_network_verification_after=2,
    ) as (_, client):
        answers = [await _request(client, "nobody@example.test") for _ in range(4)]
        assert [answer.status_code for answer in answers] == [202, 202, 202, 429]
        assert answers[-1].headers["Retry-After"]


async def _time_to_response_body(app: Any, *, email: str) -> float:
    payload = json.dumps({"email": email}).encode()
    body_sent = asyncio.Event()
    delivered = False

    async def receive() -> dict[str, object]:
        nonlocal delivered
        if delivered:
            return {"type": "http.disconnect"}
        delivered = True
        return {"type": "http.request", "body": payload, "more_body": False}

    async def send(message: dict[str, object]) -> None:
        if message["type"] == "http.response.body" and not message.get("more_body", False):
            body_sent.set()

    scope = {
        "type": "http",
        "asgi": {"version": "3.0", "spec_version": "2.3"},
        "http_version": "1.1",
        "method": "POST",
        "scheme": "http",
        "path": "/api/v1/auth/password-reset",
        "raw_path": b"/api/v1/auth/password-reset",
        "query_string": b"",
        "root_path": "",
        "headers": [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(payload)).encode()),
        ],
        "client": ("198.51.100.30", 40_000),
        "server": ("test", 80),
    }
    started = asyncio.get_running_loop().time()
    task = asyncio.create_task(app(scope, receive, send))
    await asyncio.wait_for(body_sent.wait(), timeout=5)
    elapsed = asyncio.get_running_loop().time() - started
    await task
    return elapsed


@pytest.mark.asyncio
async def test_the_address_work_waits_for_the_answer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    called = asyncio.Event()

    async def slow_prepare(*args: object, **kwargs: object) -> None:
        called.set()
        await asyncio.sleep(3)

    monkeypatch.setattr("pandary.api.password_reset._prepare_reset", slow_prepare)
    async with _running(tmp_path) as (app, _):
        elapsed = await _time_to_response_body(app, email="nobody@example.test")
        assert called.is_set()
        assert elapsed < 2


@pytest.mark.asyncio
async def test_a_forged_known_device_cookie_does_not_skip_the_human_check(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mailbox = Mailbox()
    monkeypatch.setattr("pandary.api.password_reset.send_mail", mailbox)
    async with _running(
        tmp_path,
        human_verification="turnstile",
        human_verification_policy="always",
        turnstile_site_key="1x00000000000000000000AA",
        turnstile_secret_key="1x0000000000000000000000000000000AA",
    ) as (app, client):
        body = await _bootstrap(client)
        account_id = uuid.UUID(body["account"]["id"])
        cookie_name = known_device_cookie_name(account_id)
        client.cookies.delete(cookie_name)
        without = await _request(client)
        assert without.status_code == 403
        assert without.json()["detail"]["code"] == "verification_required"

        client.cookies.set(cookie_name, "v1.forged.value")
        forged = await _request(client)
        assert forged.status_code == 403
        assert forged.json()["detail"]["code"] == "verification_required"

        async with app.state.session_factory() as session:
            account = await session.get(Account, account_id)
            assert account is not None
        valid = issue_known_device_token(
            account,
            auth_key=app.state.settings.auth_active_key,
            now=datetime.now(UTC),
        )
        client.cookies.set(cookie_name, valid)
        accepted = await _request(client)
        assert accepted.status_code == 202, accepted.text


@pytest.mark.asyncio
async def test_the_reset_audit_skips_workspaces_the_person_left(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mailbox = Mailbox()
    monkeypatch.setattr("pandary.api.password_reset.send_mail", mailbox)
    async with _running(tmp_path) as (app, client):
        body = await _bootstrap(client)
        headers = {"X-CSRF-Token": body["csrf_token"]}
        account_id = uuid.UUID(body["account"]["id"])
        workspace_id = uuid.UUID(body["workspace"]["id"])
        second = await client.post(
            "/api/v1/identity/workspaces",
            headers=headers,
            json={"name": "Left home", "slug": "left-home"},
        )
        assert second.status_code == 201, second.text
        second_workspace_id = uuid.UUID(second.json()["id"])
        async with app.state.session_factory() as session:
            membership = await session.scalar(
                select(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == second_workspace_id,
                    WorkspaceMember.account_id == account_id,
                )
            )
            assert membership is not None
            membership.revoked_at = datetime.now(UTC)
            await session.commit()

        await _request(client)
        assert (await _confirm(client, mailbox.token())).status_code == 204

    async with app.state.session_factory() as session:
        audits = list(
            await session.scalars(
                select(AuditEvent).where(AuditEvent.action == "identity.password_reset_by_mail")
            )
        )
        assert {audit.workspace_id for audit in audits} == {workspace_id}
