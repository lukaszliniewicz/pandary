from __future__ import annotations

import asyncio
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pandary.config import Settings
from pandary.db.models import AttributeDefinition, Node
from pandary.domain.commands import CommandContext
from pandary.domain.node_commands import _current_attribute_values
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


async def _create_node(client: httpx.AsyncClient, headers: dict[str, str], name: str) -> uuid.UUID:
    node_id = uuid.uuid7()
    response = await client.post(
        "/api/v1/nodes",
        headers=headers,
        json={
            "id": str(node_id),
            "operation_id": str(uuid.uuid7()),
            "kind_key": "item",
            "provisional_name": name,
        },
    )
    assert response.status_code == 201, response.text
    return node_id


@pytest.mark.asyncio
async def test_property_reads_on_different_nodes_do_not_lock_the_shared_definition(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("attribute-definition-lock-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "attribute-lock@example.test",
                        "password": "a long attribute lock password",
                        "workspace_name": "Attribute lock",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                body: dict[str, Any] = bootstrap.json()
                headers = {"X-CSRF-Token": str(body["csrf_token"])}
                workspace_id = uuid.UUID(str(body["workspace"]["id"]))
                account_id = uuid.UUID(str(body["account"]["id"]))
                first_node_id = await _create_node(client, headers, "First record")
                second_node_id = await _create_node(client, headers, "Second record")
                operation_id = uuid.uuid7()
                seeded = await client.post(
                    "/api/v1/catalogue/commands",
                    headers={**headers, "Idempotency-Key": str(operation_id)},
                    json={
                        "operation_id": str(operation_id),
                        "dry_run": False,
                        "commands": [
                            {
                                "op": "set_property",
                                "node": str(first_node_id),
                                "key": "quantity",
                                "value": 1,
                            },
                            {
                                "op": "set_property",
                                "node": str(second_node_id),
                                "key": "quantity",
                                "value": 2,
                            },
                        ],
                    },
                )
                assert seeded.status_code == 200, seeded.text

                factory = async_sessionmaker(app.state.db_engine, expire_on_commit=False)
                async with factory() as first_session, factory() as second_session:
                    first_node = await first_session.get(Node, first_node_id)
                    second_node = await second_session.get(Node, second_node_id)
                    first_definition = await first_session.scalar(
                        select(AttributeDefinition).where(
                            AttributeDefinition.workspace_id == workspace_id,
                            AttributeDefinition.stable_key == "quantity",
                        )
                    )
                    second_definition = await second_session.scalar(
                        select(AttributeDefinition).where(
                            AttributeDefinition.workspace_id == workspace_id,
                            AttributeDefinition.stable_key == "quantity",
                        )
                    )
                    assert first_node is not None and second_node is not None
                    assert first_definition is not None and second_definition is not None
                    now = datetime.now(UTC)
                    first_context = CommandContext(
                        session=first_session,
                        workspace_id=workspace_id,
                        actor_account_id=account_id,
                        device_id=None,
                        operation_id=uuid.uuid7(),
                        now=now,
                    )
                    second_context = CommandContext(
                        session=second_session,
                        workspace_id=workspace_id,
                        actor_account_id=account_id,
                        device_id=None,
                        operation_id=uuid.uuid7(),
                        now=now,
                    )
                    first_values = await _current_attribute_values(
                        first_context, first_node, first_definition
                    )
                    assert [value.node_id for value in first_values] == [first_node_id]
                    await second_session.execute(text("SET LOCAL lock_timeout = '500ms'"))
                    second_values = await asyncio.wait_for(
                        _current_attribute_values(second_context, second_node, second_definition),
                        timeout=3,
                    )
                    assert [value.node_id for value in second_values] == [second_node_id]
                    await first_session.rollback()
                    await second_session.rollback()
    finally:
        await _truncate()
