import base64
import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.admin import audit_vault, retire_vault_key, rotate_authentication, rotate_vault
from pandary.config import Settings
from pandary.db.models import (
    AccountSecondFactor,
    AuditEvent,
    AuthSession,
    NotificationChannel,
    ProviderConnection,
    ToolConnection,
)
from pandary.identity.second_factor import decrypt_second_factor_secret
from pandary.identity.totp import decode_secret, totp
from pandary.main import create_app
from pandary.secret_vault import credential_envelope_version, decrypt_connection_credentials

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
BOOTSTRAP_TOKEN = "e" * 32

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


def _settings(tmp_path: Path, *, vault_key_id: str, auth_key_id: str) -> Settings:
    assert DATABASE_URL is not None
    keyring = tmp_path / "keyring.json"
    keyring.write_text(
        json.dumps(
            {
                "keys": {
                    "vault-old": base64.urlsafe_b64encode(b"a" * 32).decode(),
                    "vault-new": base64.urlsafe_b64encode(b"b" * 32).decode(),
                    "auth-old": base64.urlsafe_b64encode(b"c" * 32).decode(),
                    "auth-new": base64.urlsafe_b64encode(b"d" * 32).decode(),
                }
            }
        ),
        encoding="utf-8",
    )
    keyring.chmod(0o600)
    bootstrap_token = tmp_path / "bootstrap.token"
    bootstrap_token.write_text(BOOTSTRAP_TOKEN, encoding="utf-8")
    bootstrap_token.chmod(0o600)
    return Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path / "media",
        vault_keyring_file=keyring,
        vault_active_key_id=vault_key_id,
        auth_keyring_file=keyring,
        auth_active_key_id=auth_key_id,
        bootstrap_token_file=bootstrap_token,
    )


@pytest.mark.asyncio
async def test_vault_rotation_is_atomic_and_auth_rotation_revokes_sessions(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    source_settings = _settings(tmp_path, vault_key_id="vault-old", auth_key_id="auth-old")
    app = create_app(source_settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            bootstrap = await client.post(
                "/api/v1/auth/bootstrap",
                headers={"X-Pandary-Bootstrap-Token": BOOTSTRAP_TOKEN},
                json={
                    "email": "rotation@example.test",
                    "password": "a long rotation password",
                    "workspace_name": "Home",
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
            provider = await client.post(
                "/api/v1/providers",
                headers=headers,
                json={
                    "provider_type": "openai_compatible",
                    "display_name": "Provider credentials",
                    "base_url": "https://models.example.test/v1",
                    "auth_strategy": "api_key",
                    "credentials": {"api_key": "provider-secret"},
                },
            )
            assert provider.status_code == 201, provider.text
            tool = await client.post(
                "/api/v1/tool-connections",
                headers=headers,
                json={
                    "adapter_type": "google_books",
                    "display_name": "Book credentials",
                    "credentials": {"api_key": "tool-secret"},
                },
            )
            assert tool.status_code == 201, tool.text
            notification = await client.post(
                "/api/v1/notification-channels",
                headers=headers,
                json={
                    "format": "json",
                    "display_name": "Notification credentials",
                    "endpoint": "https://hooks.example.test/pandary",
                    "token": "notification-secret",
                    "events": ["due"],
                },
            )
            assert notification.status_code == 201, notification.text
            setup = await client.post(
                "/api/v1/auth/second-factor/setup",
                headers=headers,
                json={"current_password": "a long rotation password"},
            )
            assert setup.status_code == 200, setup.text
            second_factor_secret = decode_secret(setup.json()["secret"])
            confirm = await client.post(
                "/api/v1/auth/second-factor/confirm",
                headers=headers,
                json={"code": totp(second_factor_secret, datetime.now(UTC))},
            )
            assert confirm.status_code == 200, confirm.text

        target_settings = _settings(tmp_path, vault_key_id="vault-new", auth_key_id="auth-new")
        factory = app.state.session_factory
        async with factory() as session, session.begin():
            counts = await rotate_vault(
                session,
                settings=target_settings,
                from_key_id="vault-old",
                to_key_id="vault-new",
            )
            assert counts == {
                "provider_connections": 1,
                "tool_connections": 1,
                "notification_channels": 1,
                "account_second_factors": 1,
            }
            audit = await audit_vault(session, settings=target_settings)
            assert audit["provider_connections"] == {"vault-new:v2": 1}
            assert audit["tool_connections"] == {"vault-new:v2": 1}
            assert audit["notification_channels"] == {"vault-new:v2": 1}
            assert audit["account_second_factors"] == {"vault-new:v2": 1}
            with pytest.raises(RuntimeError, match="still has encrypted credential references"):
                await retire_vault_key(session, settings=target_settings, key_id="vault-new")

        async with factory() as session, session.begin():
            assert await retire_vault_key(
                session, settings=target_settings, key_id="vault-old"
            ) == {
                "key_id": "vault-old",
                "references": 0,
                "remaining_credentials_authenticated": True,
            }

        async with factory() as session:
            provider_row = await session.scalar(select(ProviderConnection))
            tool_row = await session.scalar(select(ToolConnection))
            notification_row = await session.scalar(select(NotificationChannel))
            factor_row = await session.scalar(select(AccountSecondFactor))
            assert provider_row is not None and tool_row is not None
            assert notification_row is not None and factor_row is not None
            assert decrypt_connection_credentials(
                provider_row.credential_ciphertext or b"",
                settings=target_settings,
                workspace_id=provider_row.workspace_id,
                record_id=provider_row.id,
                record_type="provider_connection",
                envelope_version=credential_envelope_version(provider_row),
                key_id=provider_row.credential_key_id,
            ) == {"api_key": "provider-secret"}
            assert decrypt_connection_credentials(
                tool_row.credential_ciphertext or b"",
                settings=target_settings,
                workspace_id=tool_row.workspace_id,
                record_id=tool_row.id,
                record_type="tool_connection",
                envelope_version=credential_envelope_version(tool_row),
                key_id=tool_row.credential_key_id,
            ) == {"api_key": "tool-secret"}
            assert decrypt_connection_credentials(
                notification_row.credential_ciphertext or b"",
                settings=target_settings,
                workspace_id=notification_row.workspace_id,
                record_id=notification_row.id,
                record_type="notification_channel",
                envelope_version=credential_envelope_version(notification_row),
                key_id=notification_row.credential_key_id,
            ) == {"token": "notification-secret"}
            assert (
                decrypt_second_factor_secret(factor_row, settings=target_settings)
                == second_factor_secret
            )

        async with factory() as session, session.begin():
            auth_counts = await rotate_authentication(
                session,
                settings=target_settings,
                to_key_id="auth-new",
                revoke_all_sessions=True,
            )
            assert auth_counts["sessions_revoked"] == 1
        async with factory() as session:
            auth_session = await session.scalar(select(AuthSession))
            assert auth_session is not None and auth_session.revoked_at is not None


@pytest.mark.asyncio
async def test_vault_rotation_records_each_workspaces_own_audit_counts(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    source_settings = _settings(tmp_path, vault_key_id="vault-old", auth_key_id="auth-old")
    app = create_app(source_settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            bootstrap = await client.post(
                "/api/v1/auth/bootstrap",
                headers={"X-Pandary-Bootstrap-Token": BOOTSTRAP_TOKEN},
                json={
                    "email": "rotation-audit@example.test",
                    "password": "a long rotation audit password",
                    "workspace_name": "Home",
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            csrf = bootstrap.json()["csrf_token"]
            home_workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
            provider = await client.post(
                "/api/v1/providers",
                headers={"X-CSRF-Token": csrf},
                json={
                    "provider_type": "openai_compatible",
                    "display_name": "Home provider",
                    "base_url": "https://models.example.test/v1",
                    "auth_strategy": "api_key",
                    "credentials": {"api_key": "home-provider-secret"},
                },
            )
            assert provider.status_code == 201, provider.text
            home_tool = await client.post(
                "/api/v1/tool-connections",
                headers={"X-CSRF-Token": csrf},
                json={
                    "adapter_type": "google_books",
                    "display_name": "Home tool",
                    "credentials": {"api_key": "home-tool-secret"},
                },
            )
            assert home_tool.status_code == 201, home_tool.text
            home_notification = await client.post(
                "/api/v1/notification-channels",
                headers={"X-CSRF-Token": csrf},
                json={
                    "format": "json",
                    "display_name": "Home notification",
                    "endpoint": "https://hooks.example.test/home",
                    "token": "home-notification-secret",
                    "events": ["due"],
                },
            )
            assert home_notification.status_code == 201, home_notification.text
            created_workspace = await client.post(
                "/api/v1/identity/workspaces",
                headers={"X-CSRF-Token": csrf},
                json={"name": "Second", "slug": "second"},
            )
            assert created_workspace.status_code == 201, created_workspace.text
            second_workspace_id = uuid.UUID(created_workspace.json()["id"])
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as second:
                login = await second.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "rotation-audit@example.test",
                        "password": "a long rotation audit password",
                        "workspace_slug": "second",
                        "client_kind": "web",
                    },
                )
                assert login.status_code == 200, login.text
                second_tool = await second.post(
                    "/api/v1/tool-connections",
                    headers={"X-CSRF-Token": login.json()["csrf_token"]},
                    json={
                        "adapter_type": "google_books",
                        "display_name": "Second tool",
                        "credentials": {"api_key": "second-tool-secret"},
                    },
                )
                assert second_tool.status_code == 201, second_tool.text
                second_notification = await second.post(
                    "/api/v1/notification-channels",
                    headers={"X-CSRF-Token": login.json()["csrf_token"]},
                    json={
                        "format": "json",
                        "display_name": "Second notification",
                        "endpoint": "https://hooks.example.test/second",
                        "token": "second-notification-secret",
                        "events": ["review"],
                    },
                )
                assert second_notification.status_code == 201, second_notification.text

        target_settings = _settings(tmp_path, vault_key_id="vault-new", auth_key_id="auth-new")
        factory = app.state.session_factory
        async with factory() as session, session.begin():
            counts = await rotate_vault(
                session,
                settings=target_settings,
                from_key_id="vault-old",
                to_key_id="vault-new",
            )
            assert counts == {
                "provider_connections": 1,
                "tool_connections": 2,
                "notification_channels": 2,
                "account_second_factors": 0,
            }

        async with factory() as session:
            events = list(
                await session.scalars(
                    select(AuditEvent).where(AuditEvent.action == "system.vault_rotated")
                )
            )
            by_workspace = {event.workspace_id: event.detail for event in events}
            assert by_workspace == {
                home_workspace_id: {
                    "from_key_id": "vault-old",
                    "to_key_id": "vault-new",
                    "counts": {
                        "provider_connections": 1,
                        "tool_connections": 1,
                        "notification_channels": 1,
                    },
                },
                second_workspace_id: {
                    "from_key_id": "vault-old",
                    "to_key_id": "vault-new",
                    "counts": {
                        "provider_connections": 0,
                        "tool_connections": 1,
                        "notification_channels": 1,
                    },
                },
            }
