from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import NodeFieldValue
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


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], uuid.UUID]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "display-titles@example.test",
            "password": "a long display titles password",
            "workspace_name": "Display titles",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return {"X-CSRF-Token": body["csrf_token"]}, uuid.UUID(body["workspace"]["id"])


async def _create_node(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    name: str | None,
    parent_id: uuid.UUID | None = None,
    holds_items: bool = False,
) -> uuid.UUID:
    node_id = uuid.uuid7()
    response = await client.post(
        "/api/v1/nodes",
        headers=headers,
        json={
            "id": str(node_id),
            "operation_id": str(uuid.uuid7()),
            "parent_id": str(parent_id) if parent_id is not None else None,
            "kind_key": "item",
            "provisional_name": name,
            "holds_items": holds_items,
        },
    )
    assert response.status_code == 201, response.text
    return node_id


async def _capture_without_name(
    client: httpx.AsyncClient,
    headers: dict[str, str],
) -> uuid.UUID:
    node_id = uuid.uuid7()
    response = await client.post(
        "/api/v1/ingestion-batches",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "client_operation_id": str(uuid.uuid7()),
            "mode": "loose_item",
            "processing_intent": "none",
            "entries": [
                {
                    "id": str(uuid.uuid7()),
                    "client_entry_id": str(uuid.uuid7()),
                    "node_id": str(node_id),
                    "observation_id": str(uuid.uuid7()),
                    "kind": "photo",
                    "node_kind_key": "item",
                    "provisional_name": None,
                    "note": "Awaiting a reviewed title",
                    "captured_at": datetime(2026, 1, 2, tzinfo=UTC).isoformat(),
                    "expected_upload_count": 0,
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    return node_id


async def _propose_title(
    app: FastAPI,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    title: str,
    field_key: str = "title",
) -> None:
    async with app.state.session_factory() as session:
        session.add(
            NodeFieldValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=node_id,
                field_key=field_key,
                value=title,
                source_kind="model",
                confidence=Decimal("0.82"),
                review_state="proposed",
                is_current=True,
            )
        )
        await session.commit()


@pytest.mark.asyncio
async def test_one_display_title_is_used_by_detail_breadcrumb_contents_and_deferred(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("display-titles-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id = await _bootstrap(client)
                parent_id = await _create_node(
                    client,
                    headers,
                    name="Workshop shelf",
                    holds_items=True,
                )
                child_id = await _create_node(
                    client,
                    headers,
                    name=None,
                    parent_id=parent_id,
                )
                deferred_id = await _capture_without_name(client, headers)
                for node_id, title in (
                    (child_id, "Proposed adjustable wrench"),
                    (deferred_id, "Proposed field notebook"),
                ):
                    await _propose_title(
                        app,
                        workspace_id=workspace_id,
                        node_id=node_id,
                        title=title,
                    )

                detail = await client.get(f"/api/v1/nodes/{child_id}")
                assert detail.status_code == 200, detail.text
                body = detail.json()
                assert body["provisional_name"] is None
                assert body["display_title"] == "Proposed adjustable wrench"
                assert body["display_title_suggested"] is True
                assert body["breadcrumb"][-1]["name"] == "Proposed adjustable wrench"

                contents = await client.get(f"/api/v1/nodes/{parent_id}/contents")
                assert contents.status_code == 200, contents.text
                listed = next(
                    node for node in contents.json()["nodes"] if node["id"] == str(child_id)
                )
                assert listed["title"] == "Proposed adjustable wrench"
                assert listed["title_suggested"] is True

                deferred = await client.get("/api/v1/review/captures")
                assert deferred.status_code == 200, deferred.text
                capture = next(
                    item
                    for item in deferred.json()["captures"]
                    if item["node_id"] == str(deferred_id)
                )
                assert capture["node_title"] == "Proposed field notebook"
                assert capture["node_title_suggested"] is True

                deleted = await client.post(
                    f"/api/v1/nodes/{child_id}/tombstone",
                    headers=headers,
                    params={"expected_version": 1},
                )
                assert deleted.status_code == 200, deleted.text
                deleted_list = await client.get("/api/v1/nodes/deleted")
                assert deleted_list.status_code == 200, deleted_list.text
                entry = next(
                    item
                    for item in deleted_list.json()["items"]
                    if item["node_id"] == str(child_id)
                )
                assert entry["display_name"] == "Proposed adjustable wrench"
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_an_unreviewed_description_is_shown_as_a_suggestion_until_replaced(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("display-descriptions-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id = await _bootstrap(client)
                capture_id = await _capture_without_name(client, headers)
                await _propose_title(
                    app,
                    workspace_id=workspace_id,
                    node_id=capture_id,
                    title="A spiral field notebook with a pencil loop.",
                    field_key="description",
                )

                detail = await client.get(f"/api/v1/nodes/{capture_id}")
                assert detail.status_code == 200, detail.text
                body = detail.json()
                assert body["description"] is None
                assert body["display_description"] == (
                    "A spiral field notebook with a pencil loop."
                )
                assert body["display_description_suggested"] is True

                focus = await client.get("/api/v1/review/focus", params={"filter": "later"})
                assert focus.status_code == 200, focus.text
                slide = next(
                    item for item in focus.json()["slides"] if item["node_id"] == str(capture_id)
                )
                assert slide["node_description"] == "A spiral field notebook with a pencil loop."
                assert slide["node_description_suggested"] is True

                edited = await client.patch(
                    f"/api/v1/nodes/{capture_id}",
                    headers=headers,
                    json={
                        "expected_version": body["version"],
                        "description": "My notebook for the allotment.",
                    },
                )
                assert edited.status_code == 200, edited.text
                assert edited.json()["display_description"] == "My notebook for the allotment."
                assert edited.json()["display_description_suggested"] is False
    finally:
        await _truncate()
