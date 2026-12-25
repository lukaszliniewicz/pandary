from __future__ import annotations

import os
import uuid
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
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
            "email": "review-count@example.test",
            "password": "a long review count password",
            "workspace_name": "Review count",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return {"X-CSRF-Token": body["csrf_token"]}, uuid.UUID(body["workspace"]["id"])


async def _create_node(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    name: str,
) -> uuid.UUID:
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
async def test_review_inbox_reports_pending_count_beyond_the_returned_page(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("review-count-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id = await _bootstrap(client)
                node_id = await _create_node(client, headers, "Counted item")
                filtered_node_id = await _create_node(client, headers, "Filtered item")
                async with app.state.session_factory() as session:
                    for index, field_key in enumerate(
                        ("title", "description", "ocr", "transcription", "notes", "material")
                    ):
                        session.add(
                            NodeFieldValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=node_id,
                                field_key=field_key,
                                value=f"Pending value {index}",
                                source_kind="model",
                                confidence=Decimal("0.60"),
                                review_state="proposed",
                                is_current=True,
                            )
                        )
                    session.add(
                        NodeFieldValue(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            node_id=filtered_node_id,
                            field_key="title",
                            value="Filtered proposal",
                            source_kind="model",
                            confidence=Decimal("0.60"),
                            review_state="proposed",
                            is_current=True,
                        )
                    )
                    await session.commit()

                page = await client.get("/api/v1/review", params={"limit": 3})
                assert page.status_code == 200, page.text
                body = page.json()
                assert len(body["proposals"]) == 3
                assert body["pending_count"] == 7
                assert body["affected_record_count"] == 2

                full = await client.get("/api/v1/review", params={"limit": 500})
                assert full.status_code == 200, full.text
                assert len(full.json()["proposals"]) == 7
                assert full.json()["pending_count"] == 7

                filtered = await client.get(
                    "/api/v1/review",
                    params={"limit": 3, "node_id": str(filtered_node_id)},
                )
                assert filtered.status_code == 200, filtered.text
                assert len(filtered.json()["proposals"]) == 1
                assert filtered.json()["pending_count"] == 1
    finally:
        await _truncate()
