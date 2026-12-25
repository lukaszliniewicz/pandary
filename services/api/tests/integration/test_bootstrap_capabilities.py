import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Literal

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

import pandary.api.auth as auth_api
from pandary.config import Settings
from pandary.db.models import Account, BootstrapCapability, Device
from pandary.discovery import load_instance_id
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
BOOTSTRAP_TOKEN = "bootstrap-capability-integration-token-0123456789"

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
                    "TRUNCATE TABLE bootstrap_capabilities, authentication_throttles, "
                    "accounts CASCADE"
                )
            )
    finally:
        await engine.dispose()


def _settings(
    tmp_path: Path,
    *,
    token: str | None = BOOTSTRAP_TOKEN,
    web_origin: str = "https://pandary.example.test",
    media_root: Path | None = None,
    environment: Literal["development", "test"] = "test",
) -> Settings:
    assert DATABASE_URL is not None
    token_file = None
    if token is not None:
        token_file = tmp_path / "bootstrap.token"
        token_file.parent.mkdir(parents=True, exist_ok=True)
        token_file.write_text(token, encoding="utf-8")
        token_file.chmod(0o600)
    return Settings(
        environment=environment,
        database_url=SecretStr(DATABASE_URL),
        media_root=media_root or tmp_path / "media",
        secret_key=SecretStr("bootstrap-capability-integration-secret"),
        web_origin=web_origin,
        bootstrap_token_file=token_file,
    )


def _timestamp(value: datetime) -> str:
    return value.isoformat().replace("+00:00", "Z")


def _replace_with_descriptor(
    settings: Settings,
    *,
    issued_at: datetime,
    expires_at: datetime,
    installation_id: uuid.UUID,
    origin: str,
    revoked_at: datetime | None = None,
    token: str = BOOTSTRAP_TOKEN,
) -> None:
    assert settings.bootstrap_token_file is not None
    settings.bootstrap_token_file.write_text(
        json.dumps(
            {
                "schemaVersion": 1,
                "token": token,
                "issuedAt": _timestamp(issued_at),
                "expiresAt": _timestamp(expires_at),
                "installationId": str(installation_id),
                "canonicalOrigin": origin,
                "revokedAt": _timestamp(revoked_at) if revoked_at is not None else None,
            }
        ),
        encoding="utf-8",
    )
    settings.bootstrap_token_file.chmod(0o600)


@asynccontextmanager
async def _client(
    settings: Settings,
    *,
    raise_app_exceptions: bool = True,
) -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, raise_app_exceptions=raise_app_exceptions)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client


def _bootstrap_payload(
    *,
    email: str = "owner@example.test",
    client_kind: str = "web",
    device_id: uuid.UUID | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "email": email,
        "password": "bootstrap capability integration password",
        "display_name": "Owner",
        "workspace_name": "Home",
        "client_kind": client_kind,
    }
    if device_id is not None:
        payload["device"] = {
            "id": str(device_id),
            "display_name": "Bootstrap integration phone",
            "platform": "android",
            "app_version": "test",
            "api_version": "v1",
        }
    return payload


async def _capabilities() -> list[BootstrapCapability]:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        factory = async_sessionmaker(engine, expire_on_commit=False)
        async with factory() as session:
            return list(
                await session.scalars(
                    select(BootstrapCapability).order_by(BootstrapCapability.issued_at)
                )
            )
    finally:
        await engine.dispose()


async def _count(model: type[Account] | type[Device]) -> int:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.connect() as connection:
            return (await connection.scalar(select(func.count(model.id)))) or 0
    finally:
        await engine.dispose()


async def _set_capability_terminal_state(*, expires: bool = False, revoked: bool = False) -> None:
    assert expires or revoked
    assert DATABASE_URL is not None
    now = datetime.now(UTC)
    values: dict[str, datetime] = {}
    if expires:
        values["issued_at"] = now - timedelta(minutes=10)
        values["expires_at"] = now - timedelta(minutes=5)
    if revoked:
        values["revoked_at"] = now
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(update(BootstrapCapability).values(**values))
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_status_persists_non_secret_configured_capability_and_rejects_missing_or_wrong_token(
    tmp_path: Path,
) -> None:
    await _truncate_test_data()
    try:
        settings = _settings(tmp_path)
        assert settings.bootstrap_capability_material is not None
        assert settings.bootstrap_capability_material.is_legacy is True
        async with _client(settings) as client:
            status_response = await client.get("/api/v1/auth/status")
            assert status_response.status_code == 200
            payload = status_response.json()
            assert payload["bootstrapped"] is False
            assert payload["bootstrap_token_required"] is True
            assert payload["bootstrap_available"] is True
            assert payload["bootstrap_state"] == "available"
            assert payload["expires_at"]
            assert payload["installation_id"]
            assert payload["canonical_origin"] == "https://pandary.example.test"
            assert BOOTSTRAP_TOKEN not in status_response.text
            assert "token_digest" not in payload

            missing = await client.post(
                "/api/v1/auth/bootstrap",
                json=_bootstrap_payload(),
            )
            wrong = await client.post(
                "/api/v1/auth/bootstrap",
                headers={"X-Pandary-Bootstrap-Token": "wrong-token"},
                json=_bootstrap_payload(),
            )
            assert missing.status_code == 403
            assert wrong.status_code == 403

        capabilities = await _capabilities()
        assert len(capabilities) == 1
        assert capabilities[0].token_required is True
        assert capabilities[0].token_digest != BOOTSTRAP_TOKEN.encode()
        assert capabilities[0].consumed_at is None
        assert await _count(Account) == 0
    finally:
        await _truncate_test_data()


@pytest.mark.asyncio
async def test_descriptor_timestamps_are_stored_and_reported_exactly(tmp_path: Path) -> None:
    await _truncate_test_data()
    try:
        settings = _settings(tmp_path, environment="development")
        installation_id = load_instance_id(settings)
        issued_at = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=1)
        expires_at = issued_at + timedelta(hours=1)
        _replace_with_descriptor(
            settings,
            issued_at=issued_at,
            expires_at=expires_at,
            installation_id=installation_id,
            origin="https://pandary.example.test",
        )
        async with _client(settings) as client:
            response = await client.get("/api/v1/auth/status")
            assert response.status_code == 200
            payload = response.json()
            assert payload["bootstrap_state"] == "available"
            assert payload["installation_id"] == str(installation_id)
            assert (
                datetime.fromisoformat(payload["expires_at"].replace("Z", "+00:00")) == expires_at
            )

        capabilities = await _capabilities()
        assert len(capabilities) == 1
        assert capabilities[0].issued_at == issued_at
        assert capabilities[0].expires_at == expires_at
        assert capabilities[0].installation_id == installation_id
        assert capabilities[0].canonical_origin == "https://pandary.example.test"
    finally:
        await _truncate_test_data()


@pytest.mark.asyncio
async def test_pre_revoked_descriptor_is_unavailable_and_persists_its_terminal_state(
    tmp_path: Path,
) -> None:
    await _truncate_test_data()
    try:
        settings = _settings(tmp_path, environment="development")
        installation_id = load_instance_id(settings)
        issued_at = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=2)
        revoked_at = issued_at + timedelta(minutes=1)
        _replace_with_descriptor(
            settings,
            issued_at=issued_at,
            expires_at=issued_at + timedelta(hours=1),
            installation_id=installation_id,
            origin="https://pandary.example.test",
            revoked_at=revoked_at,
        )
        async with _client(settings) as client:
            status_response = await client.get("/api/v1/auth/status")
            assert status_response.status_code == 200
            assert status_response.json()["bootstrap_state"] == "revoked"
            assert status_response.json()["bootstrap_available"] is False
            rejected = await client.post(
                "/api/v1/auth/bootstrap",
                headers={"X-Pandary-Bootstrap-Token": BOOTSTRAP_TOKEN},
                json=_bootstrap_payload(),
            )
            assert rejected.status_code == 410

        capabilities = await _capabilities()
        assert len(capabilities) == 1
        assert capabilities[0].revoked_at == revoked_at
        assert capabilities[0].consumed_at is None
    finally:
        await _truncate_test_data()


@pytest.mark.asyncio
async def test_active_descriptor_replaced_by_its_revocation_updates_without_reopening(
    tmp_path: Path,
) -> None:
    await _truncate_test_data()
    media_root = tmp_path / "shared-media"
    try:
        initial_settings = _settings(
            tmp_path / "initial",
            media_root=media_root,
            environment="development",
        )
        installation_id = load_instance_id(initial_settings)
        issued_at = datetime.now(UTC).replace(microsecond=0) - timedelta(minutes=1)
        expires_at = issued_at + timedelta(hours=1)
        _replace_with_descriptor(
            initial_settings,
            issued_at=issued_at,
            expires_at=expires_at,
            installation_id=installation_id,
            origin="https://pandary.example.test",
        )
        async with _client(initial_settings) as client:
            assert (await client.get("/api/v1/auth/status")).json()[
                "bootstrap_state"
            ] == "available"

        revoked_at = issued_at + timedelta(minutes=1)
        restarted_settings = _settings(
            tmp_path / "restarted",
            media_root=media_root,
            environment="development",
        )
        assert load_instance_id(restarted_settings) == installation_id
        _replace_with_descriptor(
            restarted_settings,
            issued_at=issued_at,
            expires_at=expires_at,
            installation_id=installation_id,
            origin="https://pandary.example.test",
            revoked_at=revoked_at,
        )
        async with _client(restarted_settings) as client:
            status_response = await client.get("/api/v1/auth/status")
            assert status_response.status_code == 200
            assert status_response.json()["bootstrap_state"] == "revoked"
            rejected = await client.post(
                "/api/v1/auth/bootstrap",
                headers={"X-Pandary-Bootstrap-Token": BOOTSTRAP_TOKEN},
                json=_bootstrap_payload(),
            )
            assert rejected.status_code == 410

        capabilities = await _capabilities()
        assert len(capabilities) == 1
        assert capabilities[0].issued_at == issued_at
        assert capabilities[0].expires_at == expires_at
        assert capabilities[0].revoked_at == revoked_at
        assert capabilities[0].consumed_at is None
    finally:
        await _truncate_test_data()


@pytest.mark.asyncio
async def test_descriptor_binding_mismatch_creates_no_capability(tmp_path: Path) -> None:
    await _truncate_test_data()
    try:
        settings = _settings(tmp_path, environment="development")
        _replace_with_descriptor(
            settings,
            issued_at=datetime.now(UTC).replace(microsecond=0),
            expires_at=datetime.now(UTC).replace(microsecond=0) + timedelta(hours=1),
            installation_id=uuid.uuid7(),
            origin="https://pandary.example.test",
        )
        async with _client(settings) as client:
            status_response = await client.get("/api/v1/auth/status")
            assert status_response.status_code == 200
            assert status_response.json()["bootstrap_state"] == "unavailable"
            assert status_response.json()["bootstrap_available"] is False
            rejected = await client.post(
                "/api/v1/auth/bootstrap",
                headers={"X-Pandary-Bootstrap-Token": BOOTSTRAP_TOKEN},
                json=_bootstrap_payload(),
            )
            assert rejected.status_code == 410
        assert await _capabilities() == []
    finally:
        await _truncate_test_data()


@pytest.mark.asyncio
async def test_development_without_configured_token_keeps_bootstrap_convenience(
    tmp_path: Path,
) -> None:
    await _truncate_test_data()
    try:
        async with _client(_settings(tmp_path, token=None)) as client:
            initial = await client.get("/api/v1/auth/status")
            assert initial.status_code == 200
            assert initial.json()["bootstrap_token_required"] is False
            assert initial.json()["bootstrap_state"] == "available"

            bootstrap = await client.post(
                "/api/v1/auth/bootstrap",
                json=_bootstrap_payload(),
            )
            assert bootstrap.status_code == 201, bootstrap.text

        capabilities = await _capabilities()
        assert len(capabilities) == 1
        assert capabilities[0].token_required is False
        assert capabilities[0].consumed_at is not None
    finally:
        await _truncate_test_data()


@pytest.mark.asyncio
async def test_expired_and_revoked_capabilities_are_terminal(tmp_path: Path) -> None:
    await _truncate_test_data()
    try:
        async with _client(_settings(tmp_path)) as client:
            initial_status = await client.get("/api/v1/auth/status")
            assert initial_status.json()["bootstrap_state"] == "available"
            await _set_capability_terminal_state(expires=True)
            expired = await client.post(
                "/api/v1/auth/bootstrap",
                headers={"X-Pandary-Bootstrap-Token": BOOTSTRAP_TOKEN},
                json=_bootstrap_payload(),
            )
            assert expired.status_code == 410
            assert (await client.get("/api/v1/auth/status")).json()["bootstrap_state"] == "expired"

            await _set_capability_terminal_state(revoked=True)
            revoked = await client.post(
                "/api/v1/auth/bootstrap",
                headers={"X-Pandary-Bootstrap-Token": BOOTSTRAP_TOKEN},
                json=_bootstrap_payload(),
            )
            assert revoked.status_code == 410
            assert (await client.get("/api/v1/auth/status")).json()["bootstrap_state"] == "revoked"
        assert await _count(Account) == 0
    finally:
        await _truncate_test_data()


@pytest.mark.asyncio
async def test_web_and_mobile_bootstrap_consume_the_capability_and_preserve_client_shapes(
    tmp_path: Path,
) -> None:
    await _truncate_test_data()
    try:
        async with _client(_settings(tmp_path / "web")) as client:
            web = await client.post(
                "/api/v1/auth/bootstrap",
                headers={"X-Pandary-Bootstrap-Token": BOOTSTRAP_TOKEN},
                json=_bootstrap_payload(),
            )
            assert web.status_code == 201, web.text
            assert web.json()["csrf_token"]
            assert web.json()["access_token"] is None
            assert "pandary_session=" in web.headers["set-cookie"]
            after_setup = await client.get("/api/v1/auth/status")
            assert after_setup.json()["bootstrapped"] is True
            assert after_setup.json()["bootstrap_token_required"] is False
            assert after_setup.json()["bootstrap_available"] is False
            assert after_setup.json()["bootstrap_state"] == "bootstrapped"
            replay = await client.post(
                "/api/v1/auth/bootstrap",
                headers={"X-Pandary-Bootstrap-Token": BOOTSTRAP_TOKEN},
                json=_bootstrap_payload(),
            )
            assert replay.status_code == 409

        capabilities = await _capabilities()
        assert len(capabilities) == 1
        assert capabilities[0].consumed_at is not None
        assert capabilities[0].consumed_by_account_id is not None

        await _truncate_test_data()
        mobile_device_id = uuid.uuid7()
        async with _client(_settings(tmp_path / "mobile")) as client:
            mobile = await client.post(
                "/api/v1/auth/bootstrap",
                headers={"X-Pandary-Bootstrap-Token": BOOTSTRAP_TOKEN},
                json=_bootstrap_payload(client_kind="mobile", device_id=mobile_device_id),
            )
            assert mobile.status_code == 201, mobile.text
            payload = mobile.json()
            assert payload["access_token"]
            assert payload["refresh_token"]
            assert payload["token_type"] == "bearer"
            assert payload["csrf_token"] is None
        assert await _count(Account) == 1
        assert await _count(Device) == 1
    finally:
        await _truncate_test_data()


@pytest.mark.asyncio
async def test_concurrent_bootstrap_allows_one_owner_and_rolls_back_downstream_failures(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    await _truncate_test_data()
    try:
        async with _client(_settings(tmp_path / "concurrent")) as client:
            assert (await client.get("/api/v1/auth/status")).status_code == 200
            first, second = await asyncio.gather(
                client.post(
                    "/api/v1/auth/bootstrap",
                    headers={"X-Pandary-Bootstrap-Token": BOOTSTRAP_TOKEN},
                    json=_bootstrap_payload(email="first@example.test"),
                ),
                client.post(
                    "/api/v1/auth/bootstrap",
                    headers={"X-Pandary-Bootstrap-Token": BOOTSTRAP_TOKEN},
                    json=_bootstrap_payload(email="second@example.test"),
                ),
            )
            assert sorted((first.status_code, second.status_code)) == [201, 409]
        assert await _count(Account) == 1
        capabilities = await _capabilities()
        assert len(capabilities) == 1
        assert capabilities[0].consumed_at is not None

        await _truncate_test_data()

        async def fail_seed(*_: object) -> None:
            raise RuntimeError("forced bootstrap downstream failure")

        monkeypatch.setattr(auth_api, "seed_workspace_defaults", fail_seed)
        async with _client(
            _settings(tmp_path / "rollback"),
            raise_app_exceptions=False,
        ) as client:
            assert (await client.get("/api/v1/auth/status")).status_code == 200
            failed = await client.post(
                "/api/v1/auth/bootstrap",
                headers={"X-Pandary-Bootstrap-Token": BOOTSTRAP_TOKEN},
                json=_bootstrap_payload(),
            )
            assert failed.status_code == 500
        assert await _count(Account) == 0
        capabilities = await _capabilities()
        assert len(capabilities) == 1
        assert capabilities[0].consumed_at is None
        assert capabilities[0].consumed_by_account_id is None
    finally:
        await _truncate_test_data()


@pytest.mark.asyncio
async def test_capability_binding_and_config_change_history(
    tmp_path: Path,
) -> None:
    await _truncate_test_data()
    media_root = tmp_path / "shared-media"
    try:
        async with _client(
            _settings(
                tmp_path / "first",
                media_root=media_root,
                environment="development",
            )
        ) as client:
            initial = await client.get("/api/v1/auth/status")
            assert initial.status_code == 200
            original_installation_id = initial.json()["installation_id"]

        async with _client(
            _settings(
                tmp_path / "origin-mismatch",
                web_origin="https://different.example.test",
                media_root=media_root,
                environment="development",
            )
        ) as mismatched_client:
            unavailable = await mismatched_client.get("/api/v1/auth/status")
            assert unavailable.status_code == 200
            assert unavailable.json()["bootstrap_state"] == "unavailable"
            assert unavailable.json()["bootstrap_token_required"] is True
            assert unavailable.json()["installation_id"] == original_installation_id
            rejected = await mismatched_client.post(
                "/api/v1/auth/bootstrap",
                headers={"X-Pandary-Bootstrap-Token": BOOTSTRAP_TOKEN},
                json=_bootstrap_payload(),
            )
            assert rejected.status_code == 410
        capabilities = await _capabilities()
        assert len(capabilities) == 1
        assert capabilities[0].revoked_at is None

        async with _client(
            _settings(
                tmp_path / "installation-mismatch",
                media_root=tmp_path / "different-media",
                environment="development",
            )
        ) as mismatched_client:
            installation_mismatch = await mismatched_client.get("/api/v1/auth/status")
            assert installation_mismatch.status_code == 200
            assert installation_mismatch.json()["bootstrap_state"] == "unavailable"
            assert installation_mismatch.json()["installation_id"] != original_installation_id
            rejected = await mismatched_client.post(
                "/api/v1/auth/bootstrap",
                headers={"X-Pandary-Bootstrap-Token": BOOTSTRAP_TOKEN},
                json=_bootstrap_payload(),
            )
            assert rejected.status_code == 410

        replacement_token = "replacement-bootstrap-capability-token-0123456789"
        async with _client(
            _settings(
                tmp_path / "replacement",
                token=replacement_token,
                media_root=media_root,
                environment="development",
            )
        ) as replacement_client:
            replacement = await replacement_client.get("/api/v1/auth/status")
            assert replacement.status_code == 200
            assert replacement.json()["bootstrap_state"] == "available"
            assert replacement.json()["bootstrap_token_required"] is True
        capabilities = await _capabilities()
        assert len(capabilities) == 2
        assert capabilities[0].revoked_at is not None
        assert capabilities[1].revoked_at is None
    finally:
        await _truncate_test_data()
