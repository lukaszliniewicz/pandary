"""CLI acceptance for workspace ownership transfer and account deletion."""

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
from pandary.db.models import Account, AuditEvent, Workspace
from pandary.db.session import create_engine, create_session_factory
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
SECRET = "workspace-cli-workflow-secret"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


async def _cli(
    tmp_path: Path, *arguments: str, input_text: str | None = None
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
        *arguments,
        stdin=asyncio.subprocess.PIPE,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        env=environment,
        cwd=tmp_path,
    )
    try:
        output, errors = await asyncio.wait_for(
            process.communicate(input_text.encode() if input_text is not None else None),
            timeout=45,
        )
    except TimeoutError:
        process.kill()
        await process.wait()
        raise
    assert process.returncode is not None
    return process.returncode, output.decode(), errors.decode()


@pytest.mark.asyncio
async def test_workspace_transfer_and_user_deletion_commands(tmp_path: Path) -> None:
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
            csrf = bootstrap.json()["csrf_token"]
            members: dict[str, dict[str, object]] = {}
            for email in ("receiver@example.test", "leaver@example.test"):
                created = await owner.post(
                    "/api/v1/identity/members",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "email": email,
                        "temporary_password": "member integration password",
                        "role": "admin" if email.startswith("receiver") else "member",
                        "must_change_password": False,
                    },
                )
                assert created.status_code == 201, created.text
                members[email] = created.json()

            code, output, errors = await _cli(
                tmp_path,
                "workspaces",
                "transfer-ownership",
                workspace["slug"],
                "receiver@example.test",
            )
            assert code == 0, errors
            transfer = json.loads(output)
            assert transfer["workspace"]["id"] == workspace["id"]
            assert transfer["previous_owner"]["role"] == "admin"
            assert transfer["new_owner"]["role"] == "owner"
            async with factory() as session:
                stored = await session.get(Workspace, uuid.UUID(workspace["id"]))
                assert stored is not None
                assert stored.owner_account_id == uuid.UUID(
                    str(members["receiver@example.test"]["account_id"])
                )
                event = await session.scalar(
                    select(AuditEvent).where(AuditEvent.action == "identity.ownership_transferred")
                )
                assert event is not None
                assert event.actor_account_id is None
                assert event.detail["source"] == "local_cli"

            code, output, errors = await _cli(
                tmp_path,
                "users",
                "delete",
                "leaver@example.test",
                "--confirm",
                "wrong@example.test",
            )
            assert code != 0 and "Confirmation email does not match" in errors

            code, output, errors = await _cli(
                tmp_path,
                "users",
                "delete",
                "leaver@example.test",
                "--confirm",
                "leaver@example.test",
            )
            assert code == 0, errors
            deletion = json.loads(output)
            assert deletion["deleted"] is True
            assert deletion["email"] == "Deleted account"
            leaver_id = uuid.UUID(str(members["leaver@example.test"]["account_id"]))
            async with factory() as session:
                leaver = await session.get(Account, leaver_id)
                assert leaver is not None and leaver.deleted_at is not None
                assert leaver.email.endswith("@account.invalid")

            code, output, errors = await _cli(tmp_path, "users", "list")
            assert code == 0, errors
            listed = {item["id"]: item for item in json.loads(output)["users"]}
            assert listed[str(leaver_id)]["email"] == "Deleted account"
            assert listed[str(leaver_id)]["deleted"] is True
            assert listed[str(leaver_id)]["display_name"] is None

            code, output, errors = await _cli(tmp_path, "users", "enable", str(leaver_id))
            assert code != 0 and "Account is deleted" in errors
            code, output, errors = await _cli(
                tmp_path,
                "users",
                "reset-password",
                str(leaver_id),
                "--password-stdin",
                input_text="replacement password for a deleted account\n",
            )
            assert code != 0 and "Account is deleted" in errors

            code, output, errors = await _cli(
                tmp_path, "users", "delete", str(leaver_id), "--confirm", "Deleted account"
            )
            assert code != 0 and "already deleted" in errors
    finally:
        async with engine.begin() as connection:
            await connection.execute(
                text("TRUNCATE TABLE authentication_throttles, accounts CASCADE")
            )
        await engine.dispose()
