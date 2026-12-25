import os
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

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
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_misspelt_fields_and_oversized_keys_are_refused_not_ignored(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("error-contract-integration-secret"),
        )
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            bootstrap = await client.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": f"contract-{uuid.uuid7()}@example.test",
                    "password": "a long error contract password",
                    "workspace_name": "Contract",
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
            created = await client.post(
                "/api/v1/nodes",
                headers=headers,
                json={"kind_key": "item", "provisional_name": "Wrench", "properties": {}},
            )
            assert created.status_code == 201, created.text
            node = created.json()

            # A misspelt field used to be a silent no-op success (X09-F03).
            misspelt = await client.patch(
                f"/api/v1/nodes/{node['id']}",
                headers=headers,
                json={"expected_version": node["version"], "provisonal_name": "Spanner"},
            )
            assert misspelt.status_code == 422, misspelt.text
            assert "provisonal_name" in misspelt.text
            unchanged = await client.get(f"/api/v1/nodes/{node['id']}")
            assert unchanged.json()["version"] == node["version"]

            # A key longer than the column used to reach the database (C66-F02).
            oversized = await client.post(
                "/api/v1/collections",
                headers={**headers, "Idempotency-Key": "k" * 300},
                json={"display_name": "Workshop tools"},
            )
            assert oversized.status_code == 422, oversized.text
