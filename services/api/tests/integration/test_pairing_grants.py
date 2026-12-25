import asyncio
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import AnyHttpUrl, SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pandary.config import Settings
from pandary.db.models import AuthenticationThrottle, AuthSession, Device, PairingGrant
from pandary.domain.pairing import lock_pairing_account
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


def _device(device_id: uuid.UUID, name: str, platform: str = "web") -> dict[str, str]:
    return {
        "id": str(device_id),
        "display_name": name,
        "platform": platform,
        "app_version": "pairing-integration",
        "api_version": "v1",
    }


async def _truncate_test_data() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("TRUNCATE TABLE authentication_throttles, accounts CASCADE")
            )
    finally:
        await engine.dispose()


async def _set_grant_expiry(grant_id: uuid.UUID, expires_at: datetime) -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory.begin() as session:
            grant = await session.get(PairingGrant, grant_id, with_for_update=True)
            assert grant is not None
            grant.issued_at = datetime.now(UTC) - timedelta(minutes=2)
            grant.expires_at = expires_at
    finally:
        await engine.dispose()


async def _grant_row(grant_id: uuid.UUID) -> PairingGrant:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session:
            grant = await session.scalar(select(PairingGrant).where(PairingGrant.id == grant_id))
            assert grant is not None
            return grant
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_pairing_grant_lifecycle_and_invalidations(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate_test_data()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("pairing-grant-integration-secret"),
        web_origin=AnyHttpUrl("https://pairing.example.test"),
        mobile_access_lifetime_minutes=5,
        mobile_refresh_lifetime_days=7,
    )
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    owner_device = uuid.uuid7()

    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
            bootstrap = await owner.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "pairing-owner@example.test",
                    "password": "pairing owner integration password",
                    "display_name": "Pairing Owner",
                    "workspace_name": "Pairing Home",
                    "client_kind": "web",
                    "device": _device(owner_device, "Pairing browser"),
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            owner_auth = bootstrap.json()
            owner_csrf = owner_auth["csrf_token"]
            workspace_id = uuid.UUID(owner_auth["workspace"]["id"])
            server_installation_id = uuid.UUID(str(app.state.instance_id))
            headers = {"X-CSRF-Token": owner_csrf}

            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as anonymous_client:
                anonymous = await anonymous_client.post(
                    "/api/v1/auth/pairing-grants",
                    headers={"X-CSRF-Token": "missing"},
                )
            assert anonymous.status_code == 401

            # Unknown bearer strings must not create a durable row per string. A
            # per-grant throttle is only meaningful after the indexed digest
            # lookup finds a real, stored capability; until then they count
            # against the client's network, which has exactly one row.
            engine = create_async_engine(DATABASE_URL)
            factory = async_sessionmaker(engine, expire_on_commit=False)
            try:
                async with factory() as database_session:
                    throttles_before = await database_session.scalar(
                        select(func.count(AuthenticationThrottle.id))
                    )
                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=app, client=("203.0.113.40", 40_000)),
                    base_url="http://test",
                ) as unknown_client:
                    unknown_attempts = [
                        await unknown_client.post(
                            "/api/v1/auth/pairing-grants/redeem",
                            json={
                                "grant": uuid.uuid4().hex + "nonexistentpairinggrant",
                                "installation_id": str(server_installation_id),
                                "device": _device(
                                    uuid.uuid7(),
                                    "Unknown grant attacker",
                                    "android",
                                ),
                            },
                        )
                        for _ in range(16)
                    ]
                assert [attempt.status_code for attempt in unknown_attempts] == [401] * 16
                async with factory() as database_session:
                    throttles_after = await database_session.scalar(
                        select(func.count(AuthenticationThrottle.id))
                    )
                assert throttles_before is not None
                assert throttles_after == throttles_before + 1
            finally:
                await engine.dispose()

            issued = await owner.post(
                "/api/v1/auth/pairing-grants",
                headers=headers,
                json={"installation_id": str(server_installation_id)},
            )
            assert issued.status_code == 201, issued.text
            assert issued.headers["cache-control"] == "no-store"
            issued_payload = issued.json()
            grant_id = uuid.UUID(issued_payload["id"])
            assert uuid.UUID(issued_payload["installation_id"]) == server_installation_id
            assert issued_payload["workspace"]["id"] == str(workspace_id)
            assert issued_payload["expires_at"]

            phone_device = uuid.uuid7()
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as phone:
                redeemed = await phone.post(
                    "/api/v1/auth/pairing-grants/redeem",
                    json={
                        "grant": issued_payload["grant"],
                        "installation_id": str(server_installation_id),
                        "device": _device(phone_device, "Field phone", "android"),
                    },
                )
                assert redeemed.status_code == 200, redeemed.text
                assert redeemed.headers["cache-control"] == "no-store"
                mobile_payload = redeemed.json()
                assert mobile_payload["access_token"]
                assert mobile_payload["refresh_token"]
                assert mobile_payload["device_id"]
                assert mobile_payload["workspace"]["id"] == str(workspace_id)

                replayed = await phone.post(
                    "/api/v1/auth/pairing-grants/redeem",
                    json={
                        "grant": issued_payload["grant"],
                        "installation_id": str(server_installation_id),
                        "device": _device(uuid.uuid7(), "Replay phone", "android"),
                    },
                )
                assert replayed.status_code == 401
                assert replayed.json()["detail"] == "Pairing grant unavailable"

            consumed = await _grant_row(grant_id)
            assert consumed.consumed_at is not None
            assert consumed.redeemed_session_id is not None
            assert consumed.redeemed_device_id is not None

            issued = await owner.post("/api/v1/auth/pairing-grants", headers=headers)
            assert issued.status_code == 201, issued.text
            wrong_instance = await owner.post(
                "/api/v1/auth/pairing-grants/redeem",
                json={
                    "grant": issued.json()["grant"],
                    "installation_id": str(uuid.uuid7()),
                    "device": _device(uuid.uuid7(), "Wrong instance", "android"),
                },
            )
            assert wrong_instance.status_code == 401

            throttled_issue = await owner.post("/api/v1/auth/pairing-grants", headers=headers)
            assert throttled_issue.status_code == 201, throttled_issue.text
            throttled_payload = throttled_issue.json()
            throttled_attempts = [
                await owner.post(
                    "/api/v1/auth/pairing-grants/redeem",
                    json={
                        "grant": throttled_payload["grant"],
                        "installation_id": str(uuid.uuid7()),
                        "device": _device(uuid.uuid7(), "Same grant abuse", "android"),
                    },
                )
                for _ in range(8)
            ]
            assert [attempt.status_code for attempt in throttled_attempts] == [401] * 8
            throttled = await owner.post(
                "/api/v1/auth/pairing-grants/redeem",
                json={
                    "grant": throttled_payload["grant"],
                    "installation_id": str(uuid.uuid7()),
                    "device": _device(uuid.uuid7(), "Same grant blocked", "android"),
                },
            )
            assert throttled.status_code == 429
            other_grant = await owner.post("/api/v1/auth/pairing-grants", headers=headers)
            assert other_grant.status_code == 201, other_grant.text
            other_redeem = await owner.post(
                "/api/v1/auth/pairing-grants/redeem",
                json={
                    "grant": other_grant.json()["grant"],
                    "installation_id": str(server_installation_id),
                    "device": _device(uuid.uuid7(), "Other valid phone", "android"),
                },
            )
            assert other_redeem.status_code == 200, other_redeem.text

            issued = await owner.post("/api/v1/auth/pairing-grants", headers=headers)
            assert issued.status_code == 201, issued.text
            expired_id = uuid.UUID(issued.json()["id"])
            await _set_grant_expiry(expired_id, datetime.now(UTC) - timedelta(seconds=1))
            expired = await owner.post(
                "/api/v1/auth/pairing-grants/redeem",
                json={
                    "grant": issued.json()["grant"],
                    "installation_id": str(server_installation_id),
                    "device": _device(uuid.uuid7(), "Expired phone", "android"),
                },
            )
            assert expired.status_code == 401

            issued = await owner.post("/api/v1/auth/pairing-grants", headers=headers)
            assert issued.status_code == 201, issued.text
            revoked_id = uuid.UUID(issued.json()["id"])
            revoked = await owner.post(
                f"/api/v1/auth/pairing-grants/{revoked_id}/revoke",
                headers=headers,
            )
            assert revoked.status_code == 204, revoked.text
            revoked_redeem = await owner.post(
                "/api/v1/auth/pairing-grants/redeem",
                json={
                    "grant": issued.json()["grant"],
                    "installation_id": str(server_installation_id),
                    "device": _device(uuid.uuid7(), "Revoked phone", "android"),
                },
            )
            assert revoked_redeem.status_code == 401

            # The session ID is returned by /me, keeping the test independent of
            # database internals for the revocation request.
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as issuer_client:
                issuer_login = await issuer_client.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "pairing-owner@example.test",
                        "password": "pairing owner integration password",
                        "client_kind": "web",
                        "device": _device(uuid.uuid7(), "Second browser"),
                    },
                )
                assert issuer_login.status_code == 200, issuer_login.text
                issuer_client.headers.update({"X-CSRF-Token": issuer_login.json()["csrf_token"]})
                issuer_me = await issuer_client.get("/api/v1/auth/me")
                assert issuer_me.status_code == 200, issuer_me.text
                issuer_session_id = uuid.UUID(issuer_me.json()["session_id"])
                issued = await issuer_client.post("/api/v1/auth/pairing-grants")
                assert issued.status_code == 201, issued.text
                session_revoked = await owner.post(
                    f"/api/v1/identity/sessions/{issuer_session_id}/revoke",
                    headers=headers,
                )
                assert session_revoked.status_code == 204, session_revoked.text
                session_redeem = await owner.post(
                    "/api/v1/auth/pairing-grants/redeem",
                    json={
                        "grant": issued.json()["grant"],
                        "installation_id": str(server_installation_id),
                        "device": _device(uuid.uuid7(), "Session revoked phone", "android"),
                    },
                )
                assert session_redeem.status_code == 401

            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as device_issuer:
                device_login = await device_issuer.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "pairing-owner@example.test",
                        "password": "pairing owner integration password",
                        "client_kind": "web",
                        "device": _device(uuid.uuid7(), "Device issuer browser"),
                    },
                )
                assert device_login.status_code == 200, device_login.text
                device_issuer.headers.update({"X-CSRF-Token": device_login.json()["csrf_token"]})
                device_id = uuid.UUID(device_login.json()["device_id"])
                device_grant = await device_issuer.post("/api/v1/auth/pairing-grants")
                assert device_grant.status_code == 201, device_grant.text
                device_revoked = await owner.post(
                    f"/api/v1/identity/devices/{device_id}/revoke",
                    headers=headers,
                )
                assert device_revoked.status_code == 204, device_revoked.text
                device_redeem = await owner.post(
                    "/api/v1/auth/pairing-grants/redeem",
                    json={
                        "grant": device_grant.json()["grant"],
                        "installation_id": str(server_installation_id),
                        "device": _device(uuid.uuid7(), "Device revoked phone", "android"),
                    },
                )
                assert device_redeem.status_code == 401

            password_grant = await owner.post("/api/v1/auth/pairing-grants", headers=headers)
            assert password_grant.status_code == 201, password_grant.text
            changed = await owner.post(
                "/api/v1/auth/change-password",
                headers=headers,
                json={
                    "current_password": "pairing owner integration password",
                    "new_password": "pairing owner changed password",
                },
            )
            assert changed.status_code == 204, changed.text
            password_redeem = await owner.post(
                "/api/v1/auth/pairing-grants/redeem",
                json={
                    "grant": password_grant.json()["grant"],
                    "installation_id": str(server_installation_id),
                    "device": _device(uuid.uuid7(), "Password changed phone", "android"),
                },
            )
            assert password_redeem.status_code == 401

            member = await owner.post(
                "/api/v1/identity/members",
                headers=headers,
                json={
                    "email": "pairing-member@example.test",
                    "temporary_password": "pairing member password",
                    "role": "member",
                    "must_change_password": False,
                },
            )
            assert member.status_code == 201, member.text
            member_id = uuid.UUID(member.json()["id"])
            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as member_client:
                member_login = await member_client.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "pairing-member@example.test",
                        "password": "pairing member password",
                        "client_kind": "web",
                        "device": _device(uuid.uuid7(), "Member issuer browser"),
                    },
                )
                assert member_login.status_code == 200, member_login.text
                member_client.headers.update({"X-CSRF-Token": member_login.json()["csrf_token"]})
                member_grant = await member_client.post("/api/v1/auth/pairing-grants")
                assert member_grant.status_code == 201, member_grant.text
                deactivated = await owner.patch(
                    f"/api/v1/identity/members/{member_id}",
                    headers=headers,
                    json={"expected_version": 1, "active": False},
                )
                assert deactivated.status_code == 200, deactivated.text
                membership_redeem = await owner.post(
                    "/api/v1/auth/pairing-grants/redeem",
                    json={
                        "grant": member_grant.json()["grant"],
                        "installation_id": str(server_installation_id),
                        "device": _device(uuid.uuid7(), "Membership revoked phone", "android"),
                    },
                )
                assert membership_redeem.status_code == 401

            # Keep the route's accepted mobile session/device shape grounded in rows.
            assert DATABASE_URL is not None
            engine = create_async_engine(DATABASE_URL)
            factory = async_sessionmaker(engine, expire_on_commit=False)
            try:
                async with factory() as database_session:
                    mobile_session = await database_session.get(
                        AuthSession,
                        consumed.redeemed_session_id,
                    )
                    device = await database_session.get(Device, consumed.redeemed_device_id)
                    assert mobile_session is not None
                    assert mobile_session.client_kind == "mobile"
                    assert device is not None and device.platform == "android"
            finally:
                await engine.dispose()


@pytest.mark.asyncio
async def test_pairing_grant_concurrent_redeem_is_single_use(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate_test_data()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("pairing-grant-concurrency-secret"),
        web_origin=AnyHttpUrl("https://pairing.example.test"),
    )
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
            bootstrap = await owner.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "pairing-race-owner@example.test",
                    "password": "pairing race owner password",
                    "workspace_name": "Pairing Race",
                    "client_kind": "web",
                    "device": _device(uuid.uuid7(), "Race browser"),
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            owner_csrf = bootstrap.json()["csrf_token"]
            server_installation_id = uuid.UUID(str(app.state.instance_id))
            issued = await owner.post(
                "/api/v1/auth/pairing-grants",
                headers={"X-CSRF-Token": owner_csrf},
            )
            assert issued.status_code == 201, issued.text
            payload = issued.json()
            grant_id = uuid.UUID(payload["id"])

            async with (
                httpx.AsyncClient(transport=transport, base_url="http://test") as first,
                httpx.AsyncClient(transport=transport, base_url="http://test") as second,
            ):
                responses = await asyncio.gather(
                    first.post(
                        "/api/v1/auth/pairing-grants/redeem",
                        json={
                            "grant": payload["grant"],
                            "installation_id": str(server_installation_id),
                            "device": _device(uuid.uuid7(), "Race phone one", "android"),
                        },
                    ),
                    second.post(
                        "/api/v1/auth/pairing-grants/redeem",
                        json={
                            "grant": payload["grant"],
                            "installation_id": str(server_installation_id),
                            "device": _device(uuid.uuid7(), "Race phone two", "android"),
                        },
                    ),
                )
            assert sorted(response.status_code for response in responses) == [200, 401]
            assert [
                response.json().get("detail")
                for response in responses
                if response.status_code == 401
            ] == ["Pairing grant unavailable"]

            grant = await _grant_row(grant_id)
            assert grant.consumed_at is not None
            assert grant.redeemed_session_id is not None
            assert grant.redeemed_device_id is not None
            engine = create_async_engine(DATABASE_URL)
            factory = async_sessionmaker(engine, expire_on_commit=False)
            try:
                async with factory() as session:
                    count = await session.scalar(
                        select(func.count(AuthSession.id)).where(
                            AuthSession.id == grant.redeemed_session_id
                        )
                    )
                    assert count == 1
            finally:
                await engine.dispose()


@pytest.mark.asyncio
async def test_pairing_password_change_and_redeem_race_serializes_by_account(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate_test_data()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("pairing-grant-password-race-secret"),
        web_origin=AnyHttpUrl("https://pairing.example.test"),
    )
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
            bootstrap = await owner.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "pairing-password-race@example.test",
                    "password": "pairing password race original",
                    "workspace_name": "Pairing Password Race",
                    "client_kind": "web",
                    "device": _device(uuid.uuid7(), "Race owner browser"),
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            owner_id = uuid.UUID(bootstrap.json()["account"]["id"])
            owner_csrf = bootstrap.json()["csrf_token"]
            headers = {"X-CSRF-Token": owner_csrf}
            server_installation_id = uuid.UUID(str(app.state.instance_id))
            issued = await owner.post("/api/v1/auth/pairing-grants", headers=headers)
            assert issued.status_code == 201, issued.text
            grant_payload = issued.json()

            async with (
                httpx.AsyncClient(transport=transport, base_url="http://test") as redeem_client,
                httpx.AsyncClient(transport=transport, base_url="http://test") as password_client,
            ):
                password_client.cookies.update(owner.cookies)
                password_client.headers.update(headers)
                gate_engine = create_async_engine(DATABASE_URL)
                gate_factory = async_sessionmaker(gate_engine, expire_on_commit=False)
                try:
                    async with gate_factory() as gate:
                        await gate.begin()
                        await lock_pairing_account(gate, owner_id)
                        redeem_task = asyncio.create_task(
                            redeem_client.post(
                                "/api/v1/auth/pairing-grants/redeem",
                                json={
                                    "grant": grant_payload["grant"],
                                    "installation_id": str(server_installation_id),
                                    "device": _device(uuid.uuid7(), "Race phone", "android"),
                                },
                            )
                        )
                        password_task = asyncio.create_task(
                            password_client.post(
                                "/api/v1/auth/change-password",
                                headers=headers,
                                json={
                                    "current_password": "pairing password race original",
                                    "new_password": "pairing password race changed",
                                },
                            )
                        )
                        await asyncio.sleep(0.2)
                        await gate.commit()
                        redeemed, password_changed = await asyncio.gather(
                            redeem_task,
                            password_task,
                        )
                finally:
                    await gate_engine.dispose()

            assert password_changed.status_code == 204, password_changed.text
            assert redeemed.status_code in {200, 401}, redeemed.text
            grant = await _grant_row(uuid.UUID(grant_payload["id"]))
            if redeemed.status_code == 200:
                assert grant.consumed_at is not None
                assert grant.revoked_at is None
                assert grant.redeemed_session_id is not None
                engine = create_async_engine(DATABASE_URL)
                factory = async_sessionmaker(engine, expire_on_commit=False)
                try:
                    async with factory() as session:
                        redeemed_session = await session.get(
                            AuthSession,
                            grant.redeemed_session_id,
                        )
                        assert redeemed_session is not None
                        assert redeemed_session.revoked_at is not None
                finally:
                    await engine.dispose()
            else:
                assert redeemed.json()["detail"] == "Pairing grant unavailable"
                assert grant.consumed_at is None
                assert grant.revoked_at is not None
                assert grant.redeemed_session_id is None


@pytest.mark.asyncio
async def test_pairing_membership_deactivation_and_redeem_race_serializes_by_account(
    tmp_path: Path,
) -> None:
    """Deactivation and redemption share the account lock without deadlocking."""
    assert DATABASE_URL is not None
    await _truncate_test_data()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("pairing-grant-membership-race-secret"),
        web_origin=AnyHttpUrl("https://pairing.example.test"),
    )
    app = create_app(settings)
    transport = httpx.ASGITransport(app=app)
    async with app.router.lifespan_context(app):  # noqa: SIM117
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
            bootstrap = await owner.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "pairing-membership-race-owner@example.test",
                    "password": "pairing membership owner password",
                    "workspace_name": "Pairing Membership Race",
                    "client_kind": "web",
                    "device": _device(uuid.uuid7(), "Membership race owner browser"),
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            owner_csrf = bootstrap.json()["csrf_token"]
            owner_headers = {"X-CSRF-Token": owner_csrf}
            server_installation_id = uuid.UUID(str(app.state.instance_id))
            member = await owner.post(
                "/api/v1/identity/members",
                headers=owner_headers,
                json={
                    "email": "pairing-membership-race-member@example.test",
                    "temporary_password": "pairing membership member password",
                    "role": "member",
                    "must_change_password": False,
                },
            )
            assert member.status_code == 201, member.text
            member_payload = member.json()
            member_id = uuid.UUID(member_payload["id"])
            member_account_id = uuid.UUID(member_payload["account_id"])

            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as member_client:
                member_login = await member_client.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "pairing-membership-race-member@example.test",
                        "password": "pairing membership member password",
                        "client_kind": "web",
                        "device": _device(uuid.uuid7(), "Membership race issuer"),
                    },
                )
                assert member_login.status_code == 200, member_login.text
                member_client.headers.update({"X-CSRF-Token": member_login.json()["csrf_token"]})
                issued = await member_client.post("/api/v1/auth/pairing-grants")
                assert issued.status_code == 201, issued.text
                grant_payload = issued.json()

                gate_engine = create_async_engine(DATABASE_URL)
                gate_factory = async_sessionmaker(gate_engine, expire_on_commit=False)
                try:
                    async with gate_factory() as gate:
                        await gate.begin()
                        await lock_pairing_account(gate, member_account_id)
                        redeem_task = asyncio.create_task(
                            member_client.post(
                                "/api/v1/auth/pairing-grants/redeem",
                                json={
                                    "grant": grant_payload["grant"],
                                    "installation_id": str(server_installation_id),
                                    "device": _device(
                                        uuid.uuid7(),
                                        "Membership race phone",
                                        "android",
                                    ),
                                },
                            )
                        )
                        deactivate_task = asyncio.create_task(
                            owner.patch(
                                f"/api/v1/identity/members/{member_id}",
                                headers=owner_headers,
                                json={"expected_version": 1, "active": False},
                            )
                        )
                        await asyncio.sleep(0.2)
                        await gate.commit()
                        redeemed, deactivated = await asyncio.gather(
                            redeem_task,
                            deactivate_task,
                        )
                finally:
                    await gate_engine.dispose()

            assert deactivated.status_code == 200, deactivated.text
            assert deactivated.json()["active"] is False
            assert redeemed.status_code in {200, 401}, redeemed.text
            grant = await _grant_row(uuid.UUID(grant_payload["id"]))
            if redeemed.status_code == 200:
                assert grant.consumed_at is not None
                assert grant.redeemed_session_id is not None
                engine = create_async_engine(DATABASE_URL)
                factory = async_sessionmaker(engine, expire_on_commit=False)
                try:
                    async with factory() as session:
                        redeemed_session = await session.get(
                            AuthSession,
                            grant.redeemed_session_id,
                        )
                        assert redeemed_session is not None
                        assert redeemed_session.revoked_at is not None
                finally:
                    await engine.dispose()
            else:
                assert redeemed.json()["detail"] == "Pairing grant unavailable"
                assert grant.consumed_at is None
                assert grant.redeemed_session_id is None
