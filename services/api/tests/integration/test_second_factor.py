"""PostgreSQL acceptance for optional second-factor sign-in and management."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    Account,
    AccountRecoveryCode,
    AccountSecondFactor,
    AuditEvent,
)
from pandary.identity.totp import decode_secret, totp
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
SECRET = "second-factor-integration-secret"
OWNER_EMAIL = "owner@second-factor.example.test"
OWNER_PASSWORD = "second factor owner integration password"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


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


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    assert DATABASE_URL is not None
    values: dict[str, object] = {
        "environment": "test",
        "database_url": SecretStr(DATABASE_URL),
        "media_root": tmp_path,
        "secret_key": SecretStr(SECRET),
    }
    values.update(overrides)
    return Settings.model_validate(values)


def _device(device_id: uuid.UUID | None = None, *, platform: str = "web") -> dict[str, str]:
    return {
        "id": str(device_id or uuid.uuid7()),
        "display_name": "Second factor browser",
        "platform": platform,
        "app_version": "second-factor-integration",
        "api_version": "v1",
    }


def _csrf(value: str) -> dict[str, str]:
    return {"X-CSRF-Token": value}


@asynccontextmanager
async def _running(settings: Settings) -> AsyncIterator[FastAPI]:
    await _truncate()
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        yield app


@asynccontextmanager
async def _client(
    app: FastAPI,
    address: str = "198.51.100.20",
) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, client=(address, 40_000))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def _bootstrap(client: httpx.AsyncClient) -> dict[str, object]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": OWNER_EMAIL,
            "password": OWNER_PASSWORD,
            "workspace_name": "Second factor home",
            "client_kind": "web",
            "device": _device(platform="web"),
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _create_member(
    owner: httpx.AsyncClient,
    owner_csrf: str,
    email: str,
    password: str,
) -> str:
    response = await owner.post(
        "/api/v1/identity/members",
        headers=_csrf(owner_csrf),
        json={
            "email": email,
            "temporary_password": password,
            "display_name": email.split("@", 1)[0],
            "role": "member",
            "must_change_password": False,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()["id"]


async def _login(
    client: httpx.AsyncClient,
    email: str,
    password: str,
    *,
    client_kind: str = "web",
    workspace_slug: str | None = None,
    device: dict[str, str] | None = None,
) -> httpx.Response:
    body: dict[str, object] = {
        "email": email,
        "password": password,
        "client_kind": client_kind,
        "device": device if device is not None else _device(platform="web"),
    }
    if workspace_slug is not None:
        body["workspace_slug"] = workspace_slug
    return await client.post("/api/v1/auth/login", json=body)


async def _challenge(
    client: httpx.AsyncClient,
    email: str,
    password: str,
    *,
    client_kind: str = "web",
    device: dict[str, str] | None = None,
) -> str:
    response = await _login(client, email, password, client_kind=client_kind, device=device)
    assert response.status_code == 403, response.text
    detail = response.json()["detail"]
    assert detail["code"] == "second_factor_required"
    assert detail["expires_in"] == 300
    assert "authenticator app" in detail["message"]
    assert "update the app or pair it from a signed-in browser" in detail["message"].lower()
    assert detail["challenge"]
    assert response.headers.get_list("set-cookie") == []
    return detail["challenge"]


def _future_totp(secret: bytes) -> str:
    return totp(secret, datetime.now(UTC) + timedelta(seconds=30))


async def _enable_factor(
    client: httpx.AsyncClient,
    csrf: str,
    password: str,
) -> tuple[bytes, list[str], str]:
    setup = await client.post(
        "/api/v1/auth/second-factor/setup",
        headers=_csrf(csrf),
        json={"current_password": password},
    )
    assert setup.status_code == 200, setup.text
    assert setup.headers["Cache-Control"] == "no-store"
    secret_text = setup.json()["secret"]
    assert "=" not in secret_text
    assert setup.json()["otpauth_uri"].startswith("otpauth://totp/Pandary:")
    secret = decode_secret(secret_text)
    confirm_code = totp(secret, datetime.now(UTC))
    confirm = await client.post(
        "/api/v1/auth/second-factor/confirm",
        headers=_csrf(csrf),
        json={"code": confirm_code},
    )
    assert confirm.status_code == 200, confirm.text
    assert confirm.headers["Cache-Control"] == "no-store"
    codes = confirm.json()["recovery_codes"]
    assert len(codes) == 10
    return secret, codes, confirm_code


async def _submit(
    client: httpx.AsyncClient,
    challenge: str,
    code: str,
    *,
    client_kind: str = "web",
    workspace_slug: str | None = None,
    device: dict[str, str] | None = None,
) -> httpx.Response:
    body: dict[str, object] = {
        "challenge": challenge,
        "code": code,
        "client_kind": client_kind,
    }
    if workspace_slug is not None:
        body["workspace_slug"] = workspace_slug
    if device is not None:
        body["device"] = device
    return await client.post("/api/v1/auth/login/second-factor", json=body)


async def test_full_flow_web_mobile_recovery_codes_and_disable(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app, "198.51.100.21") as owner:
        bootstrap = await _bootstrap(owner)
        owner_csrf = bootstrap["csrf_token"]
        await _create_member(
            owner,
            owner_csrf,
            "mobile@second-factor.example.test",
            "mobile member integration password",
        )
        owner_id = uuid.UUID(bootstrap["account"]["id"])

        status = await owner.get("/api/v1/auth/second-factor")
        assert status.status_code == 200
        assert status.headers["Cache-Control"] == "no-store"
        assert status.json() == {
            "enabled": False,
            "confirmed_at": None,
            "recovery_codes_left": 0,
        }

        owner_secret, owner_codes, confirm_code = await _enable_factor(
            owner, owner_csrf, OWNER_PASSWORD
        )
        assert (await owner.get("/api/v1/auth/me")).status_code == 200
        status_after = await owner.get("/api/v1/auth/second-factor")
        assert status_after.json()["enabled"] is True
        assert status_after.json()["recovery_codes_left"] == 10
        assert status_after.json()["confirmed_at"] is not None

        enabled_again = await owner.post(
            "/api/v1/auth/second-factor/setup",
            headers=_csrf(owner_csrf),
            json={"current_password": OWNER_PASSWORD},
        )
        assert enabled_again.status_code == 409
        assert enabled_again.json()["detail"]["code"] == "second_factor_enabled"

        async with app.state.session_factory() as session:
            factor = await session.get(AccountSecondFactor, owner_id)
            assert factor is not None and factor.credential_ciphertext is not None
            assert b"owner" not in factor.credential_ciphertext
            account = await session.get(Account, owner_id)
            assert account is not None
            assert account.last_login_at is None
            logins = list(
                await session.scalars(
                    select(AuditEvent).where(AuditEvent.action == "identity.login")
                )
            )
            assert logins == []

        async with _client(app, "198.51.100.22") as web:
            challenge = await _challenge(web, OWNER_EMAIL, OWNER_PASSWORD)
            replay = await _submit(web, challenge, confirm_code)
            assert replay.status_code == 401
            assert replay.json()["detail"]["code"] == "second_factor_wrong"
            signed_in = await _submit(web, challenge, _future_totp(owner_secret))
            assert signed_in.status_code == 200, signed_in.text
            assert signed_in.headers.get_list("set-cookie")
            assert (await web.get("/api/v1/auth/me")).status_code == 200
            assert signed_in.json()["workspace"]["slug"]

        async with app.state.session_factory() as session:
            account = await session.get(Account, owner_id)
            assert account is not None and account.last_login_at is not None
            logins = list(
                await session.scalars(
                    select(AuditEvent).where(AuditEvent.action == "identity.login")
                )
            )
            assert len(logins) == 1

        async with _client(app, "198.51.100.23") as member:
            mobile_device = _device(platform="android")
            member_login = await _login(
                member,
                "mobile@second-factor.example.test",
                "mobile member integration password",
                device=mobile_device,
            )
            assert member_login.status_code == 200, member_login.text
            mobile_secret, _, _ = await _enable_factor(
                member,
                member_login.json()["csrf_token"],
                "mobile member integration password",
            )
        async with _client(app, "198.51.100.24") as phone:
            device = _device(platform="android")
            challenge = await _challenge(
                phone,
                "mobile@second-factor.example.test",
                "mobile member integration password",
                client_kind="mobile",
                device=device,
            )
            mobile_login = await _submit(
                phone,
                challenge,
                _future_totp(mobile_secret),
                client_kind="mobile",
                device=device,
            )
            assert mobile_login.status_code == 200, mobile_login.text
            body = mobile_login.json()
            assert body["access_token"] and body["refresh_token"]
            assert body["token_type"] == "bearer"
            assert body["csrf_token"] is None
            me = await phone.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {body['access_token']}"},
            )
            assert me.status_code == 200

        normalized_code = owner_codes[0].replace("-", "").lower()
        async with _client(app, "198.51.100.25") as recovery_client:
            challenge = await _challenge(recovery_client, OWNER_EMAIL, OWNER_PASSWORD)
            recovered = await _submit(recovery_client, challenge, normalized_code)
            assert recovered.status_code == 200, recovered.text
            recovery_csrf = recovered.json()["csrf_token"]
            status_after_use = await recovery_client.get("/api/v1/auth/second-factor")
            assert status_after_use.json()["recovery_codes_left"] == 9

            async with _client(app, "198.51.100.26") as reuse_client:
                challenge = await _challenge(reuse_client, OWNER_EMAIL, OWNER_PASSWORD)
                reused_response = await _submit(reuse_client, challenge, normalized_code)
                assert reused_response.status_code == 401
                assert reused_response.json()["detail"]["code"] == "second_factor_wrong"

            disabled = await recovery_client.post(
                "/api/v1/auth/second-factor/disable",
                headers=_csrf(recovery_csrf),
                json={
                    "current_password": OWNER_PASSWORD,
                    "code": owner_codes[1].replace("-", " ").lower(),
                },
            )
            assert disabled.status_code == 204, disabled.text
            assert disabled.headers["Cache-Control"] == "no-store"

        async with _client(app, "198.51.100.30") as after_disable:
            plain_login = await _login(after_disable, OWNER_EMAIL, OWNER_PASSWORD)
            assert plain_login.status_code == 200, plain_login.text
            status_disabled = await after_disable.get("/api/v1/auth/second-factor")
            assert status_disabled.json() == {
                "enabled": False,
                "confirmed_at": None,
                "recovery_codes_left": 0,
            }

        async with app.state.session_factory() as session:
            assert await session.get(AccountSecondFactor, owner_id) is None
            remaining_codes = list(
                await session.scalars(
                    select(AccountRecoveryCode).where(AccountRecoveryCode.account_id == owner_id)
                )
            )
            assert remaining_codes == []
            events = list(
                await session.scalars(
                    select(AuditEvent).where(AuditEvent.action.like("identity.second_factor%"))
                )
            )
            actions = {event.action for event in events}
            assert actions >= {
                "identity.second_factor_enabled",
                "identity.second_factor_recovery_code_used",
                "identity.second_factor_disabled",
            }
            serialized = json.dumps([event.detail for event in events])
            assert owner_secret.hex() not in serialized
            for code in owner_codes:
                assert code not in serialized
                assert code.replace("-", "") not in serialized


async def test_simultaneous_use_blocked_codes_and_reset_leaves_factor(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with _client(app, "198.51.100.31") as owner:
            bootstrap = await _bootstrap(owner)
            owner_csrf = bootstrap["csrf_token"]
            sim_membership_id = await _create_member(
                owner,
                owner_csrf,
                "simultaneous@second-factor.example.test",
                "simultaneous member password",
            )
            await _create_member(
                owner,
                owner_csrf,
                "blocked@second-factor.example.test",
                "blocked member password",
            )
            accounts = {
                "sim": (
                    "simultaneous@second-factor.example.test",
                    "simultaneous member password",
                ),
                "blocked": (
                    "blocked@second-factor.example.test",
                    "blocked member password",
                ),
            }
            secrets: dict[str, bytes] = {}
            recovery_codes: dict[str, list[str]] = {}
            for index, (name, (email, password)) in enumerate(accounts.items()):
                async with _client(app, f"198.51.100.{32 + index}") as browser:
                    login = await _login(browser, email, password)
                    assert login.status_code == 200, login.text
                    secret, codes, _ = await _enable_factor(
                        browser, login.json()["csrf_token"], password
                    )
                    secrets[name] = secret
                    recovery_codes[name] = codes

            sim_email, sim_password = accounts["sim"]
            async with _client(app, "198.51.100.34") as sim_client:
                challenge = await _challenge(sim_client, sim_email, sim_password)
            code = _future_totp(secrets["sim"])

            async def submit_from(address: str) -> httpx.Response:
                async with _client(app, address) as client:
                    return await _submit(client, challenge, code)

            results = await asyncio.gather(
                submit_from("198.51.100.35"),
                submit_from("198.51.100.36"),
            )
            assert sorted(result.status_code for result in results) == [200, 401]
            loser = next(result for result in results if result.status_code == 401)
            assert loser.json()["detail"]["code"] == "second_factor_wrong"

            blocked_email, blocked_password = accounts["blocked"]
            async with _client(app, "198.51.100.37") as blocked_client:
                challenge = await _challenge(blocked_client, blocked_email, blocked_password)
                for _ in range(5):
                    wrong = await _submit(blocked_client, challenge, "000000")
                    assert wrong.status_code == 401
                    assert wrong.json()["detail"]["code"] == "second_factor_wrong"
                still_blocked = await _submit(
                    blocked_client, challenge, _future_totp(secrets["blocked"])
                )
                assert still_blocked.status_code == 429
                assert int(still_blocked.headers["Retry-After"]) > 0
                assert still_blocked.json()["detail"]["code"] == "second_factor_blocked"
                recovered = await _submit(
                    blocked_client,
                    challenge,
                    recovery_codes["blocked"][0].replace("-", "").lower(),
                )
                assert recovered.status_code == 200, recovered.text
                after_recovery = await _submit(
                    blocked_client, challenge, _future_totp(secrets["blocked"])
                )
                assert after_recovery.status_code == 200, after_recovery.text

        async with _client(app, "198.51.100.39") as owner:
            plain = await _login(owner, OWNER_EMAIL, OWNER_PASSWORD)
            assert plain.status_code == 200, plain.text
            csrf = plain.json()["csrf_token"]
            reset = await owner.post(
                f"/api/v1/identity/members/{sim_membership_id}/reset-password",
                headers=_csrf(csrf),
                json={
                    "temporary_password": "another simultaneous member password",
                    "must_change_password": False,
                },
            )
            assert reset.status_code == 204, reset.text
        async with _client(app, "198.51.100.40") as after_reset:
            response = await _login(
                after_reset,
                sim_email,
                "another simultaneous member password",
            )
            assert response.status_code == 403
            assert response.json()["detail"]["code"] == "second_factor_required"


async def test_recovery_code_bypasses_blocked_codes_and_invalidations(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app, "203.0.113.10") as owner:
        bootstrap = await _bootstrap(owner)
        owner_csrf = bootstrap["csrf_token"]
        accounts = {
            "blocked": (
                "blocked-recovery@second-factor.example.test",
                "blocked recovery member password",
            ),
            "changed": (
                "changed@second-factor.example.test",
                "password change member password",
            ),
            "disabled": (
                "disabled@second-factor.example.test",
                "disabled factor member password",
            ),
            "other": (
                "other@second-factor.example.test",
                "other account member password",
            ),
        }
        for email, password in accounts.values():
            await _create_member(owner, owner_csrf, email, password)

        secrets: dict[str, bytes] = {}
        codes: dict[str, list[str]] = {}
        sessions: dict[str, tuple[httpx.AsyncClient, str]] = {}
        for index, (name, (email, password)) in enumerate(accounts.items()):
            client = httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app, client=(f"203.0.113.{20 + index}", 40_000)),
                base_url="http://test",
            )
            login = await _login(client, email, password)
            assert login.status_code == 200, login.text
            secret, recovery_codes, _ = await _enable_factor(
                client, login.json()["csrf_token"], password
            )
            secrets[name] = secret
            codes[name] = recovery_codes
            sessions[name] = (client, login.json()["csrf_token"])

        try:
            blocked_email, blocked_password = accounts["blocked"]
            async with _client(app, "203.0.113.40") as blocked:
                challenge = await _challenge(blocked, blocked_email, blocked_password)
                for _ in range(5):
                    wrong = await _submit(blocked, challenge, "000000")
                    assert wrong.status_code == 401
                too_many = await _submit(blocked, challenge, _future_totp(secrets["blocked"]))
                assert too_many.status_code == 429
                assert int(too_many.headers["Retry-After"]) > 0
                recovered = await _submit(
                    blocked,
                    challenge,
                    codes["blocked"][0].replace("-", "").lower(),
                )
                assert recovered.status_code == 200, recovered.text
                cleared = await _submit(blocked, challenge, _future_totp(secrets["blocked"]))
                assert cleared.status_code == 200, cleared.text

            changed_email, changed_password = accounts["changed"]
            changed_session, changed_csrf = sessions["changed"]
            async with _client(app, "203.0.113.41") as changed_login:
                challenge = await _challenge(changed_login, changed_email, changed_password)
                changed = await changed_session.post(
                    "/api/v1/auth/change-password",
                    headers=_csrf(changed_csrf),
                    json={
                        "current_password": changed_password,
                        "new_password": "changed member replacement password",
                    },
                )
                assert changed.status_code == 204, changed.text
                expired = await _submit(
                    changed_login,
                    challenge,
                    _future_totp(secrets["changed"]),
                )
                assert expired.status_code == 401
                assert expired.json()["detail"]["code"] == "second_factor_expired"

            disabled_email, disabled_password = accounts["disabled"]
            disabled_session, disabled_csrf = sessions["disabled"]
            async with _client(app, "203.0.113.42") as disabled_login:
                challenge = await _challenge(disabled_login, disabled_email, disabled_password)
                wrong_kind = await _submit(
                    disabled_login,
                    challenge,
                    _future_totp(secrets["disabled"]),
                    client_kind="mobile",
                    device=_device(platform="android"),
                )
                assert wrong_kind.status_code == 401
                assert wrong_kind.json()["detail"]["code"] == "second_factor_expired"
                tampered = challenge[:-1] + ("A" if challenge[-1] != "A" else "B")
                tampered_response = await _submit(
                    disabled_login, tampered, _future_totp(secrets["disabled"])
                )
                assert tampered_response.status_code == 401
                assert tampered_response.json()["detail"]["code"] == "second_factor_expired"
                disabled = await disabled_session.post(
                    "/api/v1/auth/second-factor/disable",
                    headers=_csrf(disabled_csrf),
                    json={
                        "current_password": disabled_password,
                        "code": _future_totp(secrets["disabled"]),
                    },
                )
                assert disabled.status_code == 204, disabled.text
                after = await _submit(
                    disabled_login,
                    challenge,
                    codes["disabled"][0],
                )
                assert after.status_code == 401
                assert after.json()["detail"]["code"] == "second_factor_expired"

            other_email, other_password = accounts["other"]
            async with _client(app, "203.0.113.43") as other:
                challenge = await _challenge(other, other_email, other_password)
                cross = await _submit(other, challenge, codes["changed"][0])
                assert cross.status_code == 401
                assert cross.json()["detail"]["code"] == "second_factor_wrong"
                other_ok = await _submit(other, challenge, _future_totp(secrets["other"]))
                assert other_ok.status_code == 200, other_ok.text
            async with _client(app, "203.0.113.44") as changed_again:
                challenge = await _challenge(
                    changed_again,
                    changed_email,
                    "changed member replacement password",
                )
                code_still_works = await _submit(changed_again, challenge, codes["changed"][0])
                assert code_still_works.status_code == 200, code_still_works.text
        finally:
            for client, _ in sessions.values():
                await client.aclose()


async def test_setup_expiry_replace_counters_and_recovery_replacement(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path, auth_login_attempt_limit=3)
    async with _running(settings) as app, _client(app, "203.0.113.60") as owner:
        bootstrap = await _bootstrap(owner)
        owner_csrf = bootstrap["csrf_token"]
        await _create_member(
            owner,
            owner_csrf,
            "setup@second-factor.example.test",
            "setup expiry member password",
        )
        await _create_member(
            owner,
            owner_csrf,
            "replace@second-factor.example.test",
            "replace codes member password",
        )
        await _create_member(
            owner,
            owner_csrf,
            "password-counter@second-factor.example.test",
            "password counter member password",
        )

        async with _client(app, "203.0.113.61") as setup_client:
            login = await _login(
                setup_client,
                "setup@second-factor.example.test",
                "setup expiry member password",
            )
            assert login.status_code == 200
            csrf = login.json()["csrf_token"]
            first_setup = await setup_client.post(
                "/api/v1/auth/second-factor/setup",
                headers=_csrf(csrf),
                json={"current_password": "setup expiry member password"},
            )
            assert first_setup.status_code == 200
            first_secret = decode_secret(first_setup.json()["secret"])
            second_setup = await setup_client.post(
                "/api/v1/auth/second-factor/setup",
                headers=_csrf(csrf),
                json={"current_password": "setup expiry member password"},
            )
            assert second_setup.status_code == 200
            assert second_setup.json()["secret"] != first_setup.json()["secret"]
            second_secret = decode_secret(second_setup.json()["secret"])
            old_confirm = await setup_client.post(
                "/api/v1/auth/second-factor/confirm",
                headers=_csrf(csrf),
                json={"code": totp(first_secret, datetime.now(UTC))},
            )
            assert old_confirm.status_code == 401
            async with app.state.session_factory() as session:
                member = await session.scalar(
                    select(Account).where(
                        Account.normalized_email == "setup@second-factor.example.test"
                    )
                )
                assert member is not None
                factor = await session.get(AccountSecondFactor, member.id)
                assert factor is not None
                factor.created_at = datetime.now(UTC) - timedelta(minutes=31)
                await session.commit()
            expired_confirm = await setup_client.post(
                "/api/v1/auth/second-factor/confirm",
                headers=_csrf(csrf),
                json={"code": totp(second_secret, datetime.now(UTC))},
            )
            assert expired_confirm.status_code == 409
            assert expired_confirm.json()["detail"]["code"] == "second_factor_setup_expired"
            fresh = await setup_client.post(
                "/api/v1/auth/second-factor/setup",
                headers=_csrf(csrf),
                json={"current_password": "setup expiry member password"},
            )
            assert fresh.status_code == 200
            fresh_secret = decode_secret(fresh.json()["secret"])
            confirmed = await setup_client.post(
                "/api/v1/auth/second-factor/confirm",
                headers=_csrf(csrf),
                json={"code": totp(fresh_secret, datetime.now(UTC))},
            )
            assert confirmed.status_code == 200, confirmed.text

        replace_email = "replace@second-factor.example.test"
        replace_password = "replace codes member password"
        async with _client(app, "203.0.113.62") as replace_client:
            login = await _login(replace_client, replace_email, replace_password)
            assert login.status_code == 200
            csrf = login.json()["csrf_token"]
            replace_secret, old_codes, _ = await _enable_factor(
                replace_client, csrf, replace_password
            )
            replaced = await replace_client.post(
                "/api/v1/auth/second-factor/recovery-codes",
                headers=_csrf(csrf),
                json={
                    "current_password": replace_password,
                    "code": _future_totp(replace_secret),
                },
            )
            assert replaced.status_code == 200, replaced.text
            assert replaced.headers["Cache-Control"] == "no-store"
            new_codes = replaced.json()["recovery_codes"]
            assert len(new_codes) == 10
            assert set(new_codes) != set(old_codes)
            async with _client(app, "203.0.113.63") as code_client:
                challenge = await _challenge(code_client, replace_email, replace_password)
                old = await _submit(code_client, challenge, old_codes[0])
                assert old.status_code == 401
                new = await _submit(code_client, challenge, new_codes[0])
                assert new.status_code == 200, new.text

            wrong_codes = []
            for _ in range(5):
                wrong = await replace_client.post(
                    "/api/v1/auth/second-factor/recovery-codes",
                    headers=_csrf(csrf),
                    json={
                        "current_password": replace_password,
                        "code": "000000",
                    },
                )
                wrong_codes.append(wrong.status_code)
            assert wrong_codes == [401, 401, 401, 401, 401]
            blocked = await replace_client.post(
                "/api/v1/auth/second-factor/recovery-codes",
                headers=_csrf(csrf),
                json={
                    "current_password": replace_password,
                    "code": _future_totp(replace_secret),
                },
            )
            assert blocked.status_code == 429
            assert int(blocked.headers["Retry-After"]) > 0
            disabled = await replace_client.post(
                "/api/v1/auth/second-factor/disable",
                headers=_csrf(csrf),
                json={
                    "current_password": replace_password,
                    "code": new_codes[1].lower().replace("-", ""),
                },
            )
            assert disabled.status_code == 204, disabled.text

        async with app.state.session_factory() as session:
            events = list(
                await session.scalars(
                    select(AuditEvent).where(AuditEvent.action.like("identity.second_factor%"))
                )
            )
            actions = {event.action for event in events}
            assert "identity.second_factor_recovery_codes_replaced" in actions

        async with _client(app, "203.0.113.64") as password_counter:
            login = await _login(
                password_counter,
                "password-counter@second-factor.example.test",
                "password counter member password",
            )
            assert login.status_code == 200
            csrf = login.json()["csrf_token"]
            statuses = []
            for _ in range(4):
                wrong_password = await password_counter.post(
                    "/api/v1/auth/second-factor/setup",
                    headers=_csrf(csrf),
                    json={"current_password": "not the password"},
                )
                statuses.append(wrong_password.status_code)
            assert statuses == [401, 401, 401, 429]
            assert int(wrong_password.headers["Retry-After"]) > 0


async def _cli(tmp_path: Path, *arguments: str) -> tuple[int, str, str]:
    assert DATABASE_URL is not None
    environment = {
        key: value for key, value in os.environ.items() if not key.startswith("PANDARY_")
    }
    environment.update(
        PANDARY_ENVIRONMENT="test",
        PANDARY_DATABASE_URL=DATABASE_URL,
        PANDARY_MEDIA_ROOT=str(tmp_path),
        PANDARY_SECRET_KEY=SECRET,
    )
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "pandary.admin",
        "users",
        *arguments,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=environment,
        cwd=tmp_path,
    )
    try:
        output, errors = await asyncio.wait_for(process.communicate(b""), timeout=45)
    except TimeoutError:
        process.kill()
        await process.wait()
        raise
    assert process.returncode is not None
    return process.returncode, output.decode(), errors.decode()


async def test_operator_reset_second_factor_command(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app, "203.0.113.70") as owner:
        bootstrap = await _bootstrap(owner)
        owner_id = uuid.UUID(bootstrap["account"]["id"])
        workspace_id = uuid.UUID(bootstrap["workspace"]["id"])
        await _enable_factor(owner, bootstrap["csrf_token"], OWNER_PASSWORD)

        code, output, errors = await _cli(tmp_path, "reset-second-factor", OWNER_EMAIL)
        assert code == 0, errors
        first = json.loads(output)
        assert first["changed"] is True
        assert first["had_second_factor"] is True
        assert first["email"] == OWNER_EMAIL

        async with _client(app, "203.0.113.71") as after:
            login = await _login(after, OWNER_EMAIL, OWNER_PASSWORD)
            assert login.status_code == 200, login.text

        async with app.state.session_factory() as session:
            assert await session.get(AccountSecondFactor, owner_id) is None
            codes = list(
                await session.scalars(
                    select(AccountRecoveryCode).where(AccountRecoveryCode.account_id == owner_id)
                )
            )
            assert codes == []
            events = list(
                await session.scalars(
                    select(AuditEvent).where(AuditEvent.action == "identity.second_factor_disabled")
                )
            )
            assert len(events) == 1
            event = events[0]
            assert event.workspace_id == workspace_id
            assert event.actor_account_id is None
            assert event.device_id is None
            assert event.detail["source"] == "local_cli"
            assert event.detail["had_second_factor"] is True

        code, output, errors = await _cli(tmp_path, "reset-second-factor", str(owner_id))
        assert code == 0, errors
        second = json.loads(output)
        assert second["changed"] is False
        assert second["had_second_factor"] is False


async def test_password_reset_and_change_do_not_clear_second_factor_block(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app, "203.0.113.50") as owner:
        bootstrap = await _bootstrap(owner)
        owner_csrf = bootstrap["csrf_token"]
        reset_email = "reset-block@second-factor.example.test"
        reset_password = "reset block member password"
        change_email = "change-block@second-factor.example.test"
        change_password = "change block member password"
        reset_membership_id = await _create_member(owner, owner_csrf, reset_email, reset_password)
        await _create_member(owner, owner_csrf, change_email, change_password)

        async with _client(app, "203.0.113.51") as reset_browser:
            login = await _login(reset_browser, reset_email, reset_password)
            assert login.status_code == 200
            reset_secret, _, _ = await _enable_factor(
                reset_browser, login.json()["csrf_token"], reset_password
            )

        async with _client(app, "203.0.113.52") as change_browser:
            login = await _login(change_browser, change_email, change_password)
            assert login.status_code == 200
            change_csrf = login.json()["csrf_token"]
            change_secret, _, _ = await _enable_factor(change_browser, change_csrf, change_password)
            for _ in range(5):
                wrong = await change_browser.post(
                    "/api/v1/auth/second-factor/disable",
                    headers=_csrf(change_csrf),
                    json={"current_password": change_password, "code": "000000"},
                )
                assert wrong.status_code == 401
            blocked = await change_browser.post(
                "/api/v1/auth/second-factor/disable",
                headers=_csrf(change_csrf),
                json={
                    "current_password": change_password,
                    "code": _future_totp(change_secret),
                },
            )
            assert blocked.status_code == 429
            assert int(blocked.headers["Retry-After"]) > 0
            assert blocked.json()["detail"]["message"] == (
                "Too many wrong codes. Try again later, or use a recovery code."
            )
            async with app.state.session_factory() as session:
                from pandary.db.models import AuthenticationThrottle
                from pandary.identity.sign_in_guard import network_scope_key

                network_failures = await session.scalar(
                    select(AuthenticationThrottle.failure_count).where(
                        AuthenticationThrottle.scope_key
                        == network_scope_key("203.0.113.52", SECRET)
                    )
                )
                assert network_failures == 5

            changed = await change_browser.post(
                "/api/v1/auth/change-password",
                headers=_csrf(change_csrf),
                json={
                    "current_password": change_password,
                    "new_password": "change block replacement password",
                },
            )
            assert changed.status_code == 204, changed.text
            still_blocked = await change_browser.post(
                "/api/v1/auth/second-factor/disable",
                headers=_csrf(change_csrf),
                json={
                    "current_password": "change block replacement password",
                    "code": _future_totp(change_secret),
                },
            )
            assert still_blocked.status_code == 429
            assert int(still_blocked.headers["Retry-After"]) > 0

        async with _client(app, "203.0.113.53") as attacker:
            challenge = await _challenge(attacker, reset_email, reset_password)
            for _ in range(5):
                wrong = await _submit(attacker, challenge, "000000")
                assert wrong.status_code == 401

        reset = await owner.post(
            f"/api/v1/identity/members/{reset_membership_id}/reset-password",
            headers=_csrf(owner_csrf),
            json={
                "temporary_password": "reset block replacement password",
                "must_change_password": False,
            },
        )
        assert reset.status_code == 204, reset.text

        async with _client(app, "203.0.113.54") as after_reset:
            challenge = await _challenge(
                after_reset, reset_email, "reset block replacement password"
            )
            still_blocked = await _submit(after_reset, challenge, _future_totp(reset_secret))
            assert still_blocked.status_code == 429
            assert int(still_blocked.headers["Retry-After"]) > 0

        async with app.state.session_factory() as session:
            events = list(
                await session.scalars(
                    select(AuditEvent).where(AuditEvent.action == "identity.second_factor_blocked")
                )
            )
            assert len(events) == 2
            details = [event.detail for event in events]
            assert any(detail.get("client_kind") == "web" for detail in details)
            assert any(detail.get("purpose") == "disable" for detail in details)
            serialized = json.dumps(details)
            assert reset_secret.hex() not in serialized
            assert change_secret.hex() not in serialized


async def test_reset_and_disable_start_fresh_factor_without_old_block(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app, "203.0.113.70") as owner:
        bootstrap = await _bootstrap(owner)
        owner_csrf = bootstrap["csrf_token"]
        reset_email = "operator-reset-block@second-factor.example.test"
        reset_password = "operator reset block password"
        disable_email = "endpoint-disable-block@second-factor.example.test"
        disable_password = "endpoint disable block password"
        await _create_member(owner, owner_csrf, reset_email, reset_password)
        await _create_member(owner, owner_csrf, disable_email, disable_password)

        async with _client(app, "203.0.113.71") as reset_browser:
            login = await _login(reset_browser, reset_email, reset_password)
            assert login.status_code == 200
            _, _, _ = await _enable_factor(
                reset_browser, login.json()["csrf_token"], reset_password
            )
        async with _client(app, "203.0.113.72") as attacker:
            challenge = await _challenge(attacker, reset_email, reset_password)
            for _ in range(5):
                wrong = await _submit(attacker, challenge, "000000")
                assert wrong.status_code == 401
            blocked = await _submit(attacker, challenge, "000000")
            assert blocked.status_code == 429

        code, output, errors = await _cli(tmp_path, "reset-second-factor", reset_email)
        assert code == 0, errors
        assert json.loads(output)["had_second_factor"] is True

        async with _client(app, "203.0.113.73") as reset_again:
            login = await _login(reset_again, reset_email, reset_password)
            assert login.status_code == 200
            csrf = login.json()["csrf_token"]
            setup = await reset_again.post(
                "/api/v1/auth/second-factor/setup",
                headers=_csrf(csrf),
                json={"current_password": reset_password},
            )
            assert setup.status_code == 200, setup.text
            new_secret = decode_secret(setup.json()["secret"])
            confirm = await reset_again.post(
                "/api/v1/auth/second-factor/confirm",
                headers=_csrf(csrf),
                json={"code": totp(new_secret, datetime.now(UTC))},
            )
            assert confirm.status_code == 200, confirm.text

        async with _client(app, "203.0.113.74") as disable_browser:
            login = await _login(disable_browser, disable_email, disable_password)
            assert login.status_code == 200
            disable_csrf = login.json()["csrf_token"]
            _, disable_codes, _ = await _enable_factor(
                disable_browser, disable_csrf, disable_password
            )
            async with _client(app, "203.0.113.75") as attacker:
                challenge = await _challenge(attacker, disable_email, disable_password)
                for _ in range(5):
                    wrong = await _submit(attacker, challenge, "000000")
                    assert wrong.status_code == 401
                blocked = await _submit(attacker, challenge, "000000")
                assert blocked.status_code == 429
            disabled = await disable_browser.post(
                "/api/v1/auth/second-factor/disable",
                headers=_csrf(disable_csrf),
                json={"current_password": disable_password, "code": disable_codes[0]},
            )
            assert disabled.status_code == 204, disabled.text
            setup = await disable_browser.post(
                "/api/v1/auth/second-factor/setup",
                headers=_csrf(disable_csrf),
                json={"current_password": disable_password},
            )
            assert setup.status_code == 200, setup.text
            new_secret = decode_secret(setup.json()["secret"])
            confirm = await disable_browser.post(
                "/api/v1/auth/second-factor/confirm",
                headers=_csrf(disable_csrf),
                json={"code": totp(new_secret, datetime.now(UTC))},
            )
            assert confirm.status_code == 200, confirm.text


async def test_wrong_recovery_code_does_not_extend_block_and_window_retention(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    email = "window-block@second-factor.example.test"
    password = "window block member password"
    async with _running(settings) as app:
        async with _client(app, "203.0.113.80") as owner:
            bootstrap = await _bootstrap(owner)
            await _create_member(owner, bootstrap["csrf_token"], email, password)

        async with _client(app, "203.0.113.81") as browser:
            login = await _login(browser, email, password)
            assert login.status_code == 200
            _, codes, _ = await _enable_factor(browser, login.json()["csrf_token"], password)

        async with _client(app, "203.0.113.82") as attacker:
            challenge = await _challenge(attacker, email, password)
            for _ in range(5):
                wrong = await _submit(attacker, challenge, "000000")
                assert wrong.status_code == 401
            async with app.state.session_factory() as session:
                events = list(
                    await session.scalars(
                        select(AuditEvent).where(
                            AuditEvent.action == "identity.second_factor_blocked"
                        )
                    )
                )
                assert len(events) == 1
                assert events[0].detail == {"client_kind": "web"}
                blocked_until = datetime.now(UTC) + timedelta(minutes=1)
                await session.execute(
                    text(
                        "UPDATE authentication_throttles "
                        "SET blocked_until = :blocked_until "
                        "WHERE kind = 'second_factor'"
                    ),
                    {"blocked_until": blocked_until},
                )
                await session.commit()
                row = (
                    await session.execute(
                        text(
                            "SELECT failure_count, blocked_until "
                            "FROM authentication_throttles WHERE kind = 'second_factor'"
                        )
                    )
                ).one()
                original_blocked_until = row.blocked_until
                assert row.failure_count == 5

            async with _client(app, "203.0.113.83") as wrong_recovery:
                recovery = await _submit(wrong_recovery, challenge, "AAAAA-AAAAA-AAAAA-AAAAA")
                assert recovery.status_code == 401
                assert recovery.json()["detail"]["code"] == "second_factor_wrong"

            async with app.state.session_factory() as session:
                from pandary.db.models import AuthenticationThrottle
                from pandary.identity.sign_in_guard import network_scope_key

                row = (
                    await session.execute(
                        text(
                            "SELECT failure_count, blocked_until "
                            "FROM authentication_throttles WHERE kind = 'second_factor'"
                        )
                    )
                ).one()
                assert row.failure_count == 5
                assert row.blocked_until == original_blocked_until
                network_failures = await session.scalar(
                    select(AuthenticationThrottle.failure_count).where(
                        AuthenticationThrottle.scope_key
                        == network_scope_key("203.0.113.83", SECRET)
                    )
                )
                assert network_failures == 1
                events = list(
                    await session.scalars(
                        select(AuditEvent).where(
                            AuditEvent.action == "identity.second_factor_blocked"
                        )
                    )
                )
                assert len(events) == 1

            async with _client(app, "203.0.113.84") as malformed:
                too_many = await _submit(malformed, challenge, "AAAAA")
                assert too_many.status_code == 429
                assert too_many.json()["detail"]["message"] == (
                    "Too many wrong codes. Try again later, or use a recovery code."
                )
                assert int(too_many.headers["Retry-After"]) > 0

            async with _client(app, "203.0.113.85") as recovery_client:
                recovered = await _submit(recovery_client, challenge, codes[0])
                assert recovered.status_code == 200, recovered.text

            async with app.state.session_factory() as session:
                assert (
                    await session.scalar(
                        text(
                            "SELECT count(*) FROM authentication_throttles "
                            "WHERE kind = 'second_factor'"
                        )
                    )
                    == 0
                )

            async with _client(app, "203.0.113.86") as window_client:
                window_challenge = await _challenge(window_client, email, password)
                for _ in range(5):
                    wrong = await _submit(window_client, window_challenge, "000000")
                    assert wrong.status_code == 401

            async with app.state.session_factory() as session:
                await session.execute(
                    text(
                        "UPDATE account_second_factors SET created_at = now() - interval '26 hours'"
                    )
                )
                await session.execute(
                    text(
                        "UPDATE authentication_throttles "
                        "SET blocked_until = now() - interval '1 second', "
                        "window_started_at = now() - interval '23 hours' "
                        "WHERE kind = 'second_factor'"
                    )
                )
                await session.commit()

            async with _client(app, "203.0.113.87") as retained:
                challenge = await _challenge(retained, email, password)
                wrong = await _submit(retained, challenge, "000000")
                assert wrong.status_code == 401
                blocked_again = await _submit(retained, challenge, "000000")
                assert blocked_again.status_code == 429
                assert int(blocked_again.headers["Retry-After"]) > 0
                async with app.state.session_factory() as session:
                    row = (
                        await session.execute(
                            text(
                                "SELECT failure_count, blocked_until "
                                "FROM authentication_throttles WHERE kind = 'second_factor'"
                            )
                        )
                    ).one()
                    assert row.failure_count >= 6
                    assert row.blocked_until > datetime.now(UTC) + timedelta(minutes=50)

            async with app.state.session_factory() as session:
                await session.execute(
                    text(
                        "UPDATE authentication_throttles "
                        "SET blocked_until = now() - interval '1 second', "
                        "window_started_at = now() - interval '25 hours' "
                        "WHERE kind = 'second_factor'"
                    )
                )
                await session.commit()

            async with _client(app, "203.0.113.88") as expired_window:
                challenge = await _challenge(expired_window, email, password)
                wrong = await _submit(expired_window, challenge, "000000")
                assert wrong.status_code == 401
                async with app.state.session_factory() as session:
                    row = (
                        await session.execute(
                            text(
                                "SELECT failure_count, blocked_until "
                                "FROM authentication_throttles WHERE kind = 'second_factor'"
                            )
                        )
                    ).one()
                    assert row.failure_count == 1
                    assert row.blocked_until is None


async def test_code_formats_and_non_ascii_challenge_are_handled(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    email = "formats@second-factor.example.test"
    password = "formats member password"
    async with _running(settings) as app:
        async with _client(app, "203.0.113.90") as owner:
            bootstrap = await _bootstrap(owner)
            await _create_member(owner, bootstrap["csrf_token"], email, password)

        async with _client(app, "203.0.113.91") as browser:
            login = await _login(browser, email, password)
            assert login.status_code == 200
            csrf = login.json()["csrf_token"]
            setup = await browser.post(
                "/api/v1/auth/second-factor/setup",
                headers=_csrf(csrf),
                json={"current_password": password},
            )
            assert setup.status_code == 200
            secret = decode_secret(setup.json()["secret"])
            confirm_code = totp(secret, datetime.now(UTC))
            arabic_digits = "".join(chr(0x0660 + int(ch)) for ch in "0123456789")
            formatted_confirm = (
                confirm_code[:2]
                + "-"
                + confirm_code[2:4].translate(str.maketrans("0123456789", arabic_digits))
                + " "
                + confirm_code[4:]
            )
            confirm = await browser.post(
                "/api/v1/auth/second-factor/confirm",
                headers=_csrf(csrf),
                json={"code": formatted_confirm},
            )
            assert confirm.status_code == 200, confirm.text

        async with _client(app, "203.0.113.92") as attacker:
            challenge = await _challenge(attacker, email, password)
            non_ascii_challenge = await _submit(attacker, challenge[:-1] + "é", "123456")
            assert non_ascii_challenge.status_code == 401
            assert non_ascii_challenge.json()["detail"]["code"] == "second_factor_expired"
            malformed = await _submit(attacker, challenge, "12345é")
            assert malformed.status_code == 401
            assert malformed.json()["detail"]["code"] == "second_factor_wrong"
            future = totp(secret, datetime.now(UTC) + timedelta(seconds=30))
            fullwidth_digits = "".join(chr(0xFF10 + int(ch)) for ch in "0123456789")
            formatted = (
                future[:3]
                + " "
                + future[3:].translate(str.maketrans("0123456789", fullwidth_digits))
            )
            signed_in = await _submit(attacker, challenge, formatted)
            assert signed_in.status_code == 200, signed_in.text
