import asyncio
import json
import os
import sys
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text

from pandary.config import Settings
from pandary.db.models import Account, AuditEvent
from pandary.db.session import create_engine, create_session_factory
from pandary.main import create_app
from pandary.security import verify_password

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
SECRET = "cli-workflow-test-secret"
TEMPORARY_PASSWORD = "  temporary cli password  "

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


async def _cli(
    tmp_path: Path, *arguments: str, password: str | None = None
) -> tuple[int, str, str]:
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
        output, errors = await asyncio.wait_for(
            process.communicate((password + "\n").encode() if password is not None else None),
            timeout=45,
        )
    except TimeoutError:
        process.kill()
        await process.wait()
        raise
    assert process.returncode is not None
    stdout, stderr = output.decode(), errors.decode()
    assert TEMPORARY_PASSWORD not in stdout + stderr
    return process.returncode, stdout, stderr


@pytest.mark.asyncio
async def test_real_cli_persists_users_and_recovers_owner_without_login(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    settings = Settings(
        _env_file=None,
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr(SECRET),
    )
    engine = create_engine(settings)
    factory = create_session_factory(engine)
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE TABLE authentication_throttles, accounts CASCADE"))
    app = create_app(settings)
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as owner,
        ):
            bootstrap = await owner.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "owner@example.test",
                    "password": "original owner password",
                    "workspace_name": "Home",
                    "client_kind": "web",
                    "device": {
                        "id": str(uuid.uuid7()),
                        "display_name": "CLI owner browser",
                        "platform": "web",
                        "app_version": "cli-test",
                        "api_version": "v1",
                    },
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            workspace = bootstrap.json()["workspace"]

            code, output, errors = await _cli(tmp_path, "list")
            assert code == 0, errors
            assert [item["email"] for item in json.loads(output)["users"]] == ["owner@example.test"]
            assert "password_hash" not in output and "token" not in output

            code, output, errors = await _cli(
                tmp_path,
                "create",
                "New.User@Example.Test",
                "--workspace",
                workspace["slug"],
                "--role",
                "admin",
                "--display-name",
                "CLI administrator",
                "--password-stdin",
                password=TEMPORARY_PASSWORD,
            )
            assert code == 0, errors
            created = json.loads(output)
            assert created["email"] == "new.user@example.test"
            assert created["role"] == "admin" and created["must_change_password"]
            async with factory() as session:
                account = await session.get(Account, uuid.UUID(created["id"]))
                assert account is not None
                assert verify_password(TEMPORARY_PASSWORD, account.password_hash)
                assert not account.is_system_admin
                original_hash = account.password_hash
                events_before = list(await session.scalars(select(AuditEvent.id)))
            code, output, errors = await _cli(
                tmp_path,
                "create",
                "new.user@example.test",
                "--workspace",
                workspace["slug"],
                "--password-stdin",
                password="different duplicate password",
            )
            assert code != 0 and "Account already exists" in errors and output == ""
            async with factory() as session:
                account = await session.get(Account, uuid.UUID(created["id"]))
                assert account is not None and account.password_hash == original_hash
                assert set(await session.scalars(select(AuditEvent.id))) == set(events_before)

            code, output, errors = await _cli(tmp_path, "disable", created["id"])
            assert code == 0, errors
            assert json.loads(output)["active"] is False
            code, output, errors = await _cli(tmp_path, "enable", created["email"])
            assert code == 0, errors
            assert json.loads(output)["active"] is True

            code, output, errors = await _cli(tmp_path, "disable", "owner@example.test")
            assert code != 0 and output == ""
            async with factory() as session:
                owner_account = await session.scalar(
                    select(Account).where(Account.normalized_email == "owner@example.test")
                )
                assert owner_account is not None and owner_account.is_active

            code, output, errors = await _cli(
                tmp_path,
                "reset-password",
                "owner@example.test",
                "--password-stdin",
                password=TEMPORARY_PASSWORD,
            )
            assert code == 0, errors
            reset = json.loads(output)
            assert reset["must_change_password"] and reset["revoked_sessions"] >= 1
            assert (await owner.get("/api/v1/auth/me")).status_code == 401
            login = await owner.post(
                "/api/v1/auth/login",
                json={
                    "email": "owner@example.test",
                    "password": TEMPORARY_PASSWORD,
                    "client_kind": "web",
                    "device": {
                        "id": str(uuid.uuid7()),
                        "display_name": "Recovered browser",
                        "platform": "web",
                        "app_version": "cli-test",
                        "api_version": "v1",
                    },
                },
            )
            assert login.status_code == 200, login.text
            assert login.json()["account"]["must_change_password"]
            async with factory() as session:
                events = list(await session.scalars(select(AuditEvent)))
                operator_events = [
                    event for event in events if event.detail.get("source") == "local_cli"
                ]
                assert {event.action for event in operator_events} >= {
                    "identity.member_created",
                    "identity.account_disabled",
                    "identity.account_enabled",
                    "identity.password_reset",
                }
                assert all(
                    event.actor_account_id is None and event.device_id is None
                    for event in operator_events
                )
                assert TEMPORARY_PASSWORD not in json.dumps([event.detail for event in events])
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("TRUNCATE TABLE authentication_throttles, accounts CASCADE")
            )
        await engine.dispose()
