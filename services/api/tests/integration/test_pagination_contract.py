"""Every paged list returns a second page and a total that matches its rows (M2b)."""

from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import Device, NodeFieldValue, NodeTag, OutboxEvent, Tag
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]

EMAIL = "pages@example.test"
PASSWORD = "a long pagination password"


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


async def _walk(
    client: httpx.AsyncClient,
    path: str,
    items_key: str,
    *,
    limit: int,
    params: dict[str, Any] | None = None,
) -> tuple[list[dict[str, Any]], int, dict[str, Any]]:
    """Follow next_cursor to the end; return every item, the page count and page one."""

    items: list[dict[str, Any]] = []
    cursor: str | None = None
    pages = 0
    first: dict[str, Any] = {}
    while True:
        query = {**(params or {}), "limit": limit}
        if cursor is not None:
            query["cursor"] = cursor
        response = await client.get(path, params=query)
        assert response.status_code == 200, response.text
        body = response.json()
        first = first or body
        pages += 1
        assert len(body[items_key]) <= limit
        items.extend(body[items_key])
        assert body["has_more"] is (body["next_cursor"] is not None)
        if not body["has_more"]:
            return items, pages, first
        cursor = body["next_cursor"]
        assert pages < 50, "pagination did not terminate"


async def _node(client: httpx.AsyncClient, headers: dict[str, str], name: str) -> uuid.UUID:
    node_id = uuid.uuid7()
    created = await client.post(
        "/api/v1/nodes",
        headers=headers,
        json={"id": str(node_id), "kind_key": "item", "provisional_name": name},
    )
    assert created.status_code == 201, created.text
    return node_id


@pytest.mark.asyncio
async def test_paged_lists_reach_every_row_and_count_them(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("pagination-contract-secret"),
        )
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            bootstrap = await client.post(
                "/api/v1/auth/bootstrap",
                json={"email": EMAIL, "password": PASSWORD, "workspace_name": "Pages"},
            )
            assert bootstrap.status_code == 201, bootstrap.text
            body = bootstrap.json()
            headers = {"X-CSRF-Token": body["csrf_token"]}
            workspace_id = uuid.UUID(body["workspace"]["id"])
            account_id = uuid.UUID(body["account"]["id"])

            # Review inbox: seven sources share one order. Ties in confidence and time
            # (including tag proposals, which share their tag's timestamp) must still
            # come out exactly once across pages.
            nodes = [await _node(client, headers, f"Proposal holder {index}") for index in range(3)]
            same_moment = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
            async with app.state.session_factory() as session:
                for index, confidence in enumerate(
                    [None, None, Decimal("0.5"), Decimal("0.5"), Decimal("0.9")]
                ):
                    session.add(
                        NodeFieldValue(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            node_id=nodes[index % 3],
                            field_key=f"note_{index}",
                            value=f"Proposal {index}",
                            source_kind="model",
                            confidence=confidence,
                            review_state="proposed",
                            is_current=True,
                            created_at=same_moment,
                        )
                    )
                tag = Tag(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    name="Garage",
                    normalized_name="garage",
                )
                session.add(tag)
                await session.flush()
                for node_id in nodes:
                    session.add(
                        NodeTag(
                            workspace_id=workspace_id,
                            node_id=node_id,
                            tag_id=tag.id,
                            source_kind="model",
                            review_state="proposed",
                        )
                    )
                await session.commit()
            whole = await client.get("/api/v1/review", params={"limit": 500})
            assert whole.status_code == 200, whole.text
            proposals, pages, first = await _walk(client, "/api/v1/review", "proposals", limit=3)
            assert pages == 3
            assert [proposal["id"] for proposal in proposals] == [
                proposal["id"] for proposal in whole.json()["proposals"]
            ]
            assert len({proposal["id"] for proposal in proposals}) == 8
            assert first["pending_count"] == 8
            assert first["affected_record_count"] == 3

            # Trash.
            for index in range(5):
                node_id = await _node(client, headers, f"Deleted {index}")
                deleted = await client.post(
                    f"/api/v1/nodes/{node_id}/tombstone",
                    headers=headers,
                    params={"expected_version": 1},
                )
                assert deleted.status_code == 200, deleted.text
            trash, pages, first = await _walk(client, "/api/v1/nodes/deleted", "items", limit=2)
            assert pages == 3
            assert len({item["node_id"] for item in trash}) == 5 == first["total"]

            # Job ledger: outbox events and processing runs share one cursor.
            async with app.state.session_factory() as session:
                for index in range(5):
                    session.add(
                        OutboxEvent(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            event_key=f"pagination-test-{index}",
                            topic="pagination.test",
                            aggregate_type="node",
                            aggregate_id=uuid.uuid7(),
                            payload={},
                            state="completed",
                            retry_generation=0,
                            available_at=same_moment,
                            created_at=same_moment - timedelta(days=index % 2),
                        )
                    )
                await session.commit()
            jobs, pages, first = await _walk(client, "/api/v1/jobs", "jobs", limit=2)
            assert pages >= 3
            assert len({job["id"] for job in jobs}) == len(jobs) == first["total"]
            assert first["total"] >= 5

            # Sessions and devices.
            for index in range(2):
                login = await client.post(
                    "/api/v1/auth/login",
                    json={
                        "email": EMAIL,
                        "password": PASSWORD,
                        "client_kind": "web",
                        "device": {
                            "id": str(uuid.uuid7()),
                            "display_name": f"Browser {index}",
                            "platform": "web",
                            "app_version": "pagination",
                            "api_version": "v1",
                        },
                    },
                )
                assert login.status_code == 200, login.text
                headers = {"X-CSRF-Token": login.json()["csrf_token"]}
            async with app.state.session_factory() as session:
                for index in range(3):
                    session.add(
                        Device(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            account_id=account_id,
                            installation_hint=uuid.uuid7(),
                            display_name=f"Old phone {index}",
                            platform="android",
                        )
                    )
                await session.commit()
            sessions, pages, first = await _walk(
                client, "/api/v1/identity/sessions", "items", limit=2
            )
            assert pages >= 2
            assert len({item["id"] for item in sessions}) == len(sessions) == first["total"] >= 3
            devices, pages, first = await _walk(
                client, "/api/v1/identity/devices", "items", limit=2
            )
            assert pages >= 3
            assert len({item["id"] for item in devices}) == len(devices) == first["total"] >= 5

            active_devices = await client.get(
                "/api/v1/identity/devices", params={"active_only": "true", "limit": 1}
            )
            assert active_devices.status_code == 200, active_devices.text
            assert active_devices.json()["total"] == len(
                [item for item in devices if item["revoked_at"] is None]
            )

            damaged = await client.get("/api/v1/nodes/deleted", params={"cursor": "not-a-cursor"})
            assert damaged.status_code == 422
