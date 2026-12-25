from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import Node, Workspace, WorkspaceMember
from pandary.domain.bootstrap import seed_workspace_defaults
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
OWNER_EMAIL = "node-contents@example.test"
OWNER_PASSWORD = "a long node contents password"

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


def _app(tmp_path: Path) -> FastAPI:
    assert DATABASE_URL is not None
    return create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-contents-secret"),
        )
    )


async def _create_node(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    name: str | None,
    parent_id: str | None = None,
    holds_items: bool = False,
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/nodes",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": "item" if not holds_items else "box",
            "provisional_name": name,
            "parent_id": parent_id,
            "holds_items": holds_items,
        },
    )
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json())


async def _contents(client: httpx.AsyncClient, node_id: str, **params: object) -> dict[str, Any]:
    response = await client.get(f"/api/v1/nodes/{node_id}/contents", params=params)
    assert response.status_code == 200, response.text
    return cast(dict[str, Any], response.json())


@pytest.mark.asyncio
async def test_node_contents_paginate_every_live_child_once(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": OWNER_EMAIL,
                        "password": OWNER_PASSWORD,
                        "workspace_name": "Contents",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                csrf = bootstrap.json()["csrf_token"]
                headers = {"X-CSRF-Token": csrf}
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])

                parent = await _create_node(client, headers, name="Full box", holds_items=True)
                equal_names = [
                    await _create_node(client, headers, name="Same name", parent_id=parent["id"])
                    for _ in range(3)
                ]
                other_children = [
                    await _create_node(client, headers, name=name, parent_id=parent["id"])
                    for name in ("Alpha", "Zeta")
                ]
                archived = await _create_node(
                    client, headers, name="Archived child", parent_id=parent["id"]
                )
                archived_response = await client.post(
                    f"/api/v1/nodes/{archived['id']}/archive",
                    headers=headers,
                    params={"expected_version": 1},
                )
                assert archived_response.status_code == 200, archived_response.text
                deleted = await _create_node(
                    client, headers, name="Deleted child", parent_id=parent["id"]
                )
                deleted_response = await client.post(
                    f"/api/v1/nodes/{deleted['id']}/tombstone",
                    headers=headers,
                    params={"expected_version": 1},
                )
                assert deleted_response.status_code == 200, deleted_response.text

                # Equal names must not make pages overlap or skip a child.
                shared_created_at = datetime(2026, 1, 2, 3, 4, 5, tzinfo=UTC)
                async with app.state.session_factory() as session:
                    await session.execute(
                        update(Node)
                        .where(
                            Node.workspace_id == workspace_id,
                            Node.id.in_([uuid.UUID(child["id"]) for child in equal_names]),
                        )
                        .values(created_at=shared_created_at)
                    )
                    await session.commit()

                live_ids = {child["id"] for child in equal_names + other_children}
                seen: list[str] = []
                offset = 0
                while True:
                    page = await _contents(client, parent["id"], limit=2, offset=offset)
                    assert page["total"] == 5
                    assert page["limit"] == 2
                    assert page["offset"] == offset
                    assert "recursive" not in page
                    assert len(page["nodes"]) == min(2, 5 - offset)
                    assert page["has_more"] is (offset + 2 < 5)
                    seen.extend(node["id"] for node in page["nodes"])
                    if not page["has_more"]:
                        break
                    offset += 2
                assert len(seen) == len(set(seen)) == 5
                assert set(seen) == live_ids
                assert {child["id"] for child in equal_names} <= set(seen)
                assert archived["id"] not in seen
                assert deleted["id"] not in seen

                with_archived: list[str] = []
                offset = 0
                while True:
                    page = await _contents(
                        client,
                        parent["id"],
                        include_archived="true",
                        limit=2,
                        offset=offset,
                    )
                    assert page["total"] == 6
                    assert page["has_more"] is (offset + 2 < 6)
                    with_archived.extend(node["id"] for node in page["nodes"])
                    if not page["has_more"]:
                        break
                    offset += 2
                assert len(with_archived) == len(set(with_archived)) == 6
                assert set(with_archived) == live_ids | {archived["id"]}
                assert deleted["id"] not in with_archived

                last_page = await _contents(client, parent["id"], limit=2, offset=50)
                assert last_page["nodes"] == []
                assert last_page["total"] == 5
                assert last_page["has_more"] is False

                invalid_limit = await client.get(
                    f"/api/v1/nodes/{parent['id']}/contents", params={"limit": 201}
                )
                assert invalid_limit.status_code == 422

                owner_id = uuid.UUID(bootstrap.json()["account"]["id"])
                second_workspace_id = uuid.uuid7()
                async with app.state.session_factory() as session:
                    session.add(
                        Workspace(
                            id=second_workspace_id,
                            owner_account_id=owner_id,
                            name="Other contents workspace",
                            slug="other-contents-workspace",
                        )
                    )
                    await session.flush()
                    session.add(
                        WorkspaceMember(
                            id=uuid.uuid7(),
                            workspace_id=second_workspace_id,
                            account_id=owner_id,
                            role="owner",
                        )
                    )
                    await seed_workspace_defaults(session, second_workspace_id)
                    await session.commit()

                async with httpx.AsyncClient(transport=transport, base_url="http://test") as second:
                    login = await second.post(
                        "/api/v1/auth/login",
                        json={
                            "email": OWNER_EMAIL,
                            "password": OWNER_PASSWORD,
                            "workspace_slug": "other-contents-workspace",
                        },
                    )
                    assert login.status_code == 200, login.text
                    foreign = await second.get(f"/api/v1/nodes/{parent['id']}/contents")
                    assert foreign.status_code == 404
    finally:
        await _truncate()
