"""A member edit must judge its expected version against the row it locked."""

import os
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

import pandary.api.identity as identity_api
from pandary.config import Settings
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("TRUNCATE TABLE authentication_throttles, accounts CASCADE")
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_member_edit_rejects_a_version_changed_before_its_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("member-update-lock-integration-secret"),
        )
    )
    concurrent = create_async_engine(DATABASE_URL)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
                bootstrap = await owner.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "member-lock-owner@example.test",
                        "password": "a long member lock owner password",
                        "workspace_name": "Member lock",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
                created = await owner.post(
                    "/api/v1/identity/members",
                    headers=headers,
                    json={
                        "email": "member-lock-target@example.test",
                        "temporary_password": "member lock target password",
                        "display_name": "Target",
                        "role": "member",
                        "must_change_password": False,
                    },
                )
                assert created.status_code == 201, created.text
                member: dict[str, Any] = created.json()
                membership_id = uuid.UUID(member["id"])

                real_lock = identity_api.lock_pairing_account

                async def lock_after_concurrent_edit(session: Any, account_id: uuid.UUID) -> None:
                    # Another administrator's edit commits after this request read
                    # the membership but before it takes the row locks.
                    async with concurrent.begin() as connection:
                        await connection.execute(
                            text(
                                "UPDATE workspace_members SET role = 'admin', version = version + 1"
                                " WHERE id = :id"
                            ),
                            {"id": membership_id},
                        )
                    await real_lock(session, account_id)

                monkeypatch.setattr(
                    identity_api, "lock_pairing_account", lock_after_concurrent_edit
                )
                stale = await owner.patch(
                    f"/api/v1/identity/members/{membership_id}",
                    headers=headers,
                    json={"expected_version": member["version"], "active": False},
                )

                assert stale.status_code == 409, stale.text
    finally:
        await concurrent.dispose()
        await _truncate()
