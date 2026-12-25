"""A node create first sent before holds_items existed still replays after it."""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured")
async def test_create_replays_when_holds_items_appears_in_the_retried_body(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-create-compat-secret"),
        )
    )
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            bootstrap = await client.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "create-compat@example.test",
                    "password": "a long create compatibility password",
                    "workspace_name": "Compatibility",
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            headers = cast(dict[str, Any], bootstrap.json())
            csrf = {"X-CSRF-Token": headers["csrf_token"]}
            operation_id = uuid.uuid7()
            # As sent before the deploy: no holds_items field at all.
            legacy_body = {
                "id": str(uuid.uuid7()),
                "operation_id": str(operation_id),
                "kind_key": "item",
                "provisional_name": "Pre-deploy create",
            }
            created = await client.post(
                "/api/v1/nodes",
                headers={**csrf, "Idempotency-Key": str(operation_id)},
                json=legacy_body,
            )
            assert created.status_code == 201, created.text

            # The post-deploy client repeats the same operation with the field set.
            replayed = await client.post(
                "/api/v1/nodes",
                headers={**csrf, "Idempotency-Key": str(operation_id)},
                json={**legacy_body, "holds_items": False},
            )
            assert replayed.status_code == created.status_code, replayed.text
            assert replayed.json() == created.json()

            conflict = await client.post(
                "/api/v1/nodes",
                headers={**csrf, "Idempotency-Key": str(uuid.uuid7())},
                json={**legacy_body, "holds_items": True},
            )
            assert conflict.status_code == 409
    finally:
        await app.state.db_engine.dispose()
