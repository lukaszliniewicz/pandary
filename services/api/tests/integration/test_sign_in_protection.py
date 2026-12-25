"""Sign-in limits per network and account, and optional human verification."""

import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pandary.config import Settings
from pandary.db.models import AuthenticationThrottle, SpentVerification
from pandary.identity.human_verification import TURNSTILE_SITEVERIFY_URL
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
OWNER_EMAIL = "owner@sign-in.example.test"
OWNER_PASSWORD = "sign-in owner integration password"
TURNSTILE_TEST_TOKEN = "XXXX.DUMMY.TOKEN.XXXX"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


async def _truncate_test_data() -> None:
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


async def _count(model: type[AuthenticationThrottle] | type[SpentVerification]) -> int:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with async_sessionmaker(engine)() as session:
            return int(await session.scalar(select(func.count()).select_from(model)) or 0)
    finally:
        await engine.dispose()


def _settings(tmp_path: Path, **overrides: object) -> Settings:
    assert DATABASE_URL is not None
    values: dict[str, object] = {
        "environment": "test",
        "database_url": SecretStr(DATABASE_URL),
        "media_root": tmp_path,
        "secret_key": SecretStr("sign-in-protection-integration-secret"),
    }
    values.update(overrides)
    return Settings.model_validate(values)


def _device(name: str) -> dict[str, str]:
    return {
        "id": str(uuid.uuid7()),
        "display_name": name,
        "platform": "web",
        "app_version": "sign-in-integration",
        "api_version": "v1",
    }


def _login(email: str, password: str, verification: str | None = None) -> dict[str, object]:
    body: dict[str, object] = {
        "email": email,
        "password": password,
        "client_kind": "web",
        "device": _device("Sign-in browser"),
    }
    if verification is not None:
        body["verification"] = verification
    return body


@asynccontextmanager
async def _running(settings: Settings) -> AsyncIterator[FastAPI]:
    await _truncate_test_data()
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        yield app


@asynccontextmanager
async def _client(
    app: FastAPI,
    address: str = "127.0.0.1",
    headers: dict[str, str] | None = None,
) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, client=(address, 40_000))
    async with httpx.AsyncClient(
        transport=transport, base_url="http://test", headers=headers
    ) as client:
        yield client


async def _bootstrap_owner(app: FastAPI) -> None:
    async with _client(app) as owner:
        created = await owner.post(
            "/api/v1/auth/bootstrap",
            json={
                "email": OWNER_EMAIL,
                "password": OWNER_PASSWORD,
                "workspace_name": "Sign-in home",
                "client_kind": "web",
                "device": _device("Owner browser"),
            },
        )
        assert created.status_code == 201, created.text


TURNSTILE_SITE_KEY = "1x00000000000000000000AA"
TURNSTILE_SECRET_KEY = "1x0000000000000000000000000000000AA"


def _accepting_siteverify(remote_address: str) -> httpx.AsyncClient:
    """Stand in for Cloudflare, which accepts every token it issued once."""

    def handler(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == TURNSTILE_SITEVERIFY_URL
        form = dict(httpx.QueryParams(request.content.decode()))
        assert form["remoteip"] == remote_address
        return httpx.Response(200, json={"success": True, "hostname": "example.com"})

    return httpx.AsyncClient(transport=httpx.MockTransport(handler))


async def test_a_noisy_network_must_verify_and_then_waits_alone(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        human_verification="turnstile",
        turnstile_site_key=TURNSTILE_SITE_KEY,
        turnstile_secret_key=TURNSTILE_SECRET_KEY,
        auth_network_verification_after=2,
        auth_network_attempt_limit=4,
        auth_login_attempt_limit=50,
    )
    async with _running(settings) as app:
        app.state.external_http = _accepting_siteverify("203.0.113.50")
        await _bootstrap_owner(app)
        async with _client(app, "203.0.113.50") as attacker, _client(app, "198.51.100.7") as user:
            quiet = await user.get("/api/v1/auth/verification")
            assert quiet.headers["Cache-Control"] == "no-store"
            assert quiet.json() == {
                "provider": "turnstile",
                "required": False,
                "turnstile_site_key": TURNSTILE_SITE_KEY,
                "turnstile_action": "sign-in",
            }
            for index in range(2):
                failed = await attacker.post(
                    "/api/v1/auth/login",
                    json=_login(f"guess-{index}@example.test", "wrong password"),
                )
                assert failed.status_code == 401, failed.text

            assert (await attacker.get("/api/v1/auth/verification")).json()["required"] is True
            assert (await user.get("/api/v1/auth/verification")).json()["required"] is False

            unverified = await attacker.post(
                "/api/v1/auth/login", json=_login("guess-2@example.test", "wrong password")
            )
            assert unverified.status_code == 403
            assert unverified.json()["detail"]["code"] == "verification_required"
            assert unverified.json()["detail"]["provider"] == "turnstile"

            verified_guess = await attacker.post(
                "/api/v1/auth/login",
                json=_login("guess-2@example.test", "wrong password", "token-one"),
            )
            assert verified_guess.status_code == 401
            assert await _count(SpentVerification) == 1

            # Cloudflare's duplicate check lags; Pandary's own record does not.
            replayed = await attacker.post(
                "/api/v1/auth/login",
                json=_login(OWNER_EMAIL, OWNER_PASSWORD, "token-one"),
            )
            assert replayed.status_code == 403
            assert replayed.json()["detail"]["code"] == "verification_failed"

            blocked = await attacker.post(
                "/api/v1/auth/login",
                json=_login(OWNER_EMAIL, OWNER_PASSWORD, "token-two"),
            )
            assert blocked.status_code == 429
            assert int(blocked.headers["Retry-After"]) > 0

            # Nobody else pays for that network's failures.
            signed_in = await user.post(
                "/api/v1/auth/login", json=_login(OWNER_EMAIL, OWNER_PASSWORD)
            )
            assert signed_in.status_code == 200, signed_in.text


async def test_without_a_provider_only_known_browsers_pass_a_protected_account(
    tmp_path: Path,
) -> None:
    settings = _settings(
        tmp_path,
        auth_login_attempt_limit=3,
        auth_network_verification_after=50,
        auth_network_attempt_limit=100,
    )
    replacement = "sign-in owner replacement password"
    async with _running(settings) as app:
        await _bootstrap_owner(app)
        async with (
            _client(app, "198.51.100.8") as owner,
            _client(app, "198.51.100.10") as tablet,
            _client(app, "203.0.113.60") as attacker,
            _client(app, "198.51.100.9") as new_browser,
        ):
            first = await owner.post("/api/v1/auth/login", json=_login(OWNER_EMAIL, OWNER_PASSWORD))
            assert first.status_code == 200, first.text
            known_cookie = next(
                header
                for header in first.headers.get_list("set-cookie")
                if header.startswith("pandary_known_device_")
            ).lower()
            assert "httponly" in known_cookie
            assert "samesite=strict" in known_cookie
            assert "path=/api/v1/auth;" in known_cookie
            assert (
                await tablet.post("/api/v1/auth/login", json=_login(OWNER_EMAIL, OWNER_PASSWORD))
            ).status_code == 200

            for _ in range(3):
                guess = await attacker.post(
                    "/api/v1/auth/login", json=_login(OWNER_EMAIL, "wrong password")
                )
                assert guess.status_code == 401
            for client in (attacker, new_browser):
                refused = await client.post(
                    "/api/v1/auth/login", json=_login(OWNER_EMAIL, OWNER_PASSWORD)
                )
                assert refused.status_code == 429
                assert int(refused.headers["Retry-After"]) > 0

            # The owner's own browser is not locked out, but a wrong password still counts.
            mistyped = await owner.post(
                "/api/v1/auth/login", json=_login(OWNER_EMAIL, "mistyped password")
            )
            assert mistyped.status_code == 401
            again = await owner.post("/api/v1/auth/login", json=_login(OWNER_EMAIL, OWNER_PASSWORD))
            assert again.status_code == 200, again.text

            changed = await owner.post(
                "/api/v1/auth/change-password",
                headers={"X-CSRF-Token": again.json()["csrf_token"]},
                json={"current_password": OWNER_PASSWORD, "new_password": replacement},
            )
            assert changed.status_code == 204
            assert any(
                header.startswith("pandary_known_device_")
                for header in changed.headers.get_list("set-cookie")
            )
            # Guesses at the old password no longer protect the account.
            fresh = await new_browser.post(
                "/api/v1/auth/login", json=_login(OWNER_EMAIL, replacement)
            )
            assert fresh.status_code == 200, fresh.text

            for _ in range(3):
                guess = await attacker.post(
                    "/api/v1/auth/login", json=_login(OWNER_EMAIL, "wrong password")
                )
                assert guess.status_code == 401
            # The browser that changed the password keeps its mark; the tablet's
            # was bound to the old password, and the attacker never had one.
            kept = await owner.post("/api/v1/auth/login", json=_login(OWNER_EMAIL, replacement))
            assert kept.status_code == 200, kept.text
            for client in (tablet, attacker):
                stale = await client.post(
                    "/api/v1/auth/login", json=_login(OWNER_EMAIL, replacement)
                )
                assert stale.status_code == 429


async def test_the_always_policy_skips_browsers_that_have_signed_in(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        human_verification="turnstile",
        human_verification_policy="always",
        turnstile_site_key=TURNSTILE_SITE_KEY,
        turnstile_secret_key=TURNSTILE_SECRET_KEY,
    )
    async with _running(settings) as app:
        app.state.external_http = _accepting_siteverify("198.51.100.20")
        await _bootstrap_owner(app)
        async with _client(app, "198.51.100.20") as browser:
            assert (await browser.get("/api/v1/auth/verification")).json()["required"] is True
            asked = await browser.post(
                "/api/v1/auth/login", json=_login(OWNER_EMAIL, OWNER_PASSWORD)
            )
            assert asked.status_code == 403
            assert asked.json()["detail"]["code"] == "verification_required"
            verified = await browser.post(
                "/api/v1/auth/login", json=_login(OWNER_EMAIL, OWNER_PASSWORD, "token-a")
            )
            assert verified.status_code == 200, verified.text

            # The mark reaches the verification check as well as the sign-in itself.
            assert (await browser.get("/api/v1/auth/verification")).json()["required"] is False
            again = await browser.post(
                "/api/v1/auth/login", json=_login(OWNER_EMAIL, OWNER_PASSWORD)
            )
            assert again.status_code == 200, again.text


async def test_turnstile_replaces_the_account_lockout(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        human_verification="turnstile",
        turnstile_site_key=TURNSTILE_SITE_KEY,
        turnstile_secret_key=TURNSTILE_SECRET_KEY,
        auth_login_attempt_limit=3,
        auth_network_verification_after=50,
        auth_network_attempt_limit=100,
    )
    verified_tokens: list[str] = []

    def siteverify(request: httpx.Request) -> httpx.Response:
        assert str(request.url) == TURNSTILE_SITEVERIFY_URL
        form = dict(httpx.QueryParams(request.content.decode()))
        verified_tokens.append(form["response"])
        assert form["remoteip"] == "203.0.113.61"
        return httpx.Response(
            200,
            json={
                "success": form["response"] == TURNSTILE_TEST_TOKEN,
                "hostname": "example.com",
                "error-codes": []
                if form["response"] == TURNSTILE_TEST_TOKEN
                else ["invalid-input-response"],
            },
        )

    async with _running(settings) as app:
        app.state.external_http = httpx.AsyncClient(transport=httpx.MockTransport(siteverify))
        await _bootstrap_owner(app)
        async with _client(app, "203.0.113.60") as attacker, _client(app, "203.0.113.61") as user:
            config = (await user.get("/api/v1/auth/verification")).json()
            assert config == {
                "provider": "turnstile",
                "required": False,
                "turnstile_site_key": TURNSTILE_SITE_KEY,
                "turnstile_action": "sign-in",
            }

            for _ in range(3):
                guess = await attacker.post(
                    "/api/v1/auth/login", json=_login(OWNER_EMAIL, "wrong password")
                )
                assert guess.status_code == 401

            challenged = await user.post(
                "/api/v1/auth/login", json=_login(OWNER_EMAIL, OWNER_PASSWORD)
            )
            assert challenged.status_code == 403
            assert challenged.json()["detail"] == {
                "code": "verification_required",
                "message": "Confirm that you are a person to continue signing in.",
                "provider": "turnstile",
            }
            rejected = await user.post(
                "/api/v1/auth/login",
                json=_login(OWNER_EMAIL, OWNER_PASSWORD, "forged-token"),
            )
            assert rejected.status_code == 403
            assert rejected.json()["detail"]["code"] == "verification_failed"

            mistyped = await user.post(
                "/api/v1/auth/login",
                json=_login(OWNER_EMAIL, "mistyped password", TURNSTILE_TEST_TOKEN),
            )
            assert mistyped.status_code == 401
            reused = await user.post(
                "/api/v1/auth/login",
                json=_login(OWNER_EMAIL, OWNER_PASSWORD, TURNSTILE_TEST_TOKEN),
            )
            assert reused.status_code == 403
            assert reused.json()["detail"]["code"] == "verification_failed"
            assert verified_tokens == ["forged-token", TURNSTILE_TEST_TOKEN, TURNSTILE_TEST_TOKEN]

            app.state.external_http = httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda request: httpx.Response(
                        200,
                        json={"success": True, "hostname": "example.com", "error-codes": []},
                    )
                )
            )
            signed_in = await user.post(
                "/api/v1/auth/login",
                json=_login(OWNER_EMAIL, OWNER_PASSWORD, "a-fresh-token"),
            )
            assert signed_in.status_code == 200, signed_in.text


async def test_unknown_pairing_grants_and_setup_codes_count_against_the_network(
    tmp_path: Path,
) -> None:
    settings = _settings(
        tmp_path,
        auth_network_verification_after=2,
        auth_network_attempt_limit=4,
    )
    async with _running(settings) as app:
        await _bootstrap_owner(app)
        throttles_before = await _count(AuthenticationThrottle)
        async with _client(app, "203.0.113.70") as attacker:
            statuses = []
            for _ in range(5):
                attempt = await attacker.post(
                    "/api/v1/auth/pairing-grants/redeem",
                    json={
                        "grant": uuid.uuid4().hex + "nonexistentpairinggrant",
                        "installation_id": str(uuid.uuid4()),
                        "device": {**_device("Grant guesser"), "platform": "android"},
                    },
                )
                statuses.append(attempt.status_code)
            assert statuses == [401, 401, 401, 401, 429]
            # However many grants are guessed, the network keeps a single row.
            assert await _count(AuthenticationThrottle) == throttles_before + 1

            login = await attacker.post(
                "/api/v1/auth/login", json=_login(OWNER_EMAIL, OWNER_PASSWORD)
            )
            assert login.status_code == 429
            setup = await attacker.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "second-owner@example.test",
                    "password": "second owner password",
                    "workspace_name": "Second",
                    "client_kind": "web",
                },
            )
            assert setup.status_code == 429


async def test_wrong_current_passwords_are_limited_per_account(tmp_path: Path) -> None:
    settings = _settings(tmp_path, auth_login_attempt_limit=3)
    async with _running(settings) as app:
        await _bootstrap_owner(app)
        async with _client(app, "198.51.100.10") as owner:
            signed_in = await owner.post(
                "/api/v1/auth/login", json=_login(OWNER_EMAIL, OWNER_PASSWORD)
            )
            assert signed_in.status_code == 200, signed_in.text
            headers = {"X-CSRF-Token": signed_in.json()["csrf_token"]}
            body = {"current_password": "not my password", "new_password": "a brand new password"}
            statuses = [
                (
                    await owner.post("/api/v1/auth/change-password", headers=headers, json=body)
                ).status_code
                for _ in range(4)
            ]
            assert statuses == [401, 401, 401, 429]
            correct = await owner.post(
                "/api/v1/auth/change-password",
                headers=headers,
                json={"current_password": OWNER_PASSWORD, "new_password": "a brand new password"},
            )
            assert correct.status_code == 429


async def test_forwarded_addresses_are_believed_only_from_trusted_proxies(tmp_path: Path) -> None:
    settings = _settings(
        tmp_path,
        trusted_proxies="172.18.0.0/16",
        auth_network_verification_after=1,
        auth_network_attempt_limit=2,
        auth_login_attempt_limit=50,
    )
    async with _running(settings) as app:
        await _bootstrap_owner(app)
        # A direct client cannot rotate its identity through the header.
        for index in range(2):
            async with _client(
                app, "203.0.113.80", headers={"X-Forwarded-For": f"198.51.100.{index + 20}"}
            ) as direct:
                failed = await direct.post(
                    "/api/v1/auth/login", json=_login(OWNER_EMAIL, "wrong password")
                )
                assert failed.status_code == 401
        async with _client(
            app, "203.0.113.80", headers={"X-Forwarded-For": "198.51.100.99"}
        ) as direct:
            assert (
                await direct.post("/api/v1/auth/login", json=_login(OWNER_EMAIL, OWNER_PASSWORD))
            ).status_code == 429

        # Behind Pandary's proxies, each client is counted separately.
        proxied = {"X-Forwarded-For": "203.0.113.81, 172.18.0.3"}
        async with _client(app, "172.18.0.4", headers=proxied) as first:
            for _ in range(2):
                failed = await first.post(
                    "/api/v1/auth/login", json=_login(OWNER_EMAIL, "wrong password")
                )
                assert failed.status_code == 401
            assert (
                await first.post("/api/v1/auth/login", json=_login(OWNER_EMAIL, OWNER_PASSWORD))
            ).status_code == 429
        other = {"X-Forwarded-For": "203.0.113.82, 172.18.0.3"}
        async with _client(app, "172.18.0.4", headers=other) as second:
            signed_in = await second.post(
                "/api/v1/auth/login", json=_login(OWNER_EMAIL, OWNER_PASSWORD)
            )
            assert signed_in.status_code == 200, signed_in.text
