from __future__ import annotations

import os
import secrets
import uuid
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.domain.attributes import TEXT_TOO_LONG_MESSAGE
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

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
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_long_property_text_answers_422_and_the_limit_is_saved(tmp_path: Path) -> None:
    await _truncate()
    assert DATABASE_URL is not None
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("attribute-text-length-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "text-length@example.test",
                        "password": "a long attribute text length password",
                        "workspace_name": "Text lengths",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}

                definitions = await client.get(
                    "/api/v1/metadata/attribute-definitions",
                    params={"kind_key": "item"},
                )
                assert definitions.status_code == 200, definitions.text
                definition = next(row for row in definitions.json() if row["key"] == "object_type")

                created = await client.post(
                    "/api/v1/nodes",
                    headers=headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "operation_id": str(uuid.uuid7()),
                        "kind_key": "item",
                        "provisional_name": "Long text subject",
                    },
                )
                assert created.status_code == 201, created.text
                node_id = created.json()["id"]

                def attribute_url() -> str:
                    return f"/api/v1/nodes/{node_id}/attributes/object_type"

                def attribute_body(value: str) -> dict[str, Any]:
                    return {
                        "expected_version": 1,
                        "expected_definition_id": definition["id"],
                        "expected_definition_revision": definition["revision"],
                        "value": value,
                    }

                # Incompressible bytes well past the btree index row limit: the old
                # route reached the INSERT and answered 500 instead of refusing.
                long_value = secrets.token_urlsafe(3500)
                too_long = await client.put(
                    attribute_url(),
                    headers=headers,
                    json=attribute_body(long_value),
                )
                assert too_long.status_code == 422, too_long.text
                assert too_long.json()["detail"] == TEXT_TOO_LONG_MESSAGE

                # Raw single-codepoint bytes fit, but strip().casefold() expands the
                # stored normalized text past the same limit.
                expanded_value = "İ" * 1299
                assert len(expanded_value.encode("utf-8")) <= 2_600
                assert len(expanded_value.strip().casefold().encode("utf-8")) > 2_600
                expanded = await client.put(
                    attribute_url(),
                    headers=headers,
                    json=attribute_body(expanded_value),
                )
                assert expanded.status_code == 422, expanded.text
                assert expanded.json()["detail"] == TEXT_TOO_LONG_MESSAGE

                at_limit = await client.put(
                    attribute_url(),
                    headers=headers,
                    json=attribute_body("a" * 2_600),
                )
                assert at_limit.status_code == 200, at_limit.text
                saved = next(
                    row
                    for row in cast(dict[str, Any], at_limit.json())["attributes"]
                    if row["key"] == "object_type"
                )
                assert saved["value"] == "a" * 2_600
                assert saved["review_state"] == "accepted"
    finally:
        await _truncate()
