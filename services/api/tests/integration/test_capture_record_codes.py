"""Capture-time containers join the record-code contract."""

from __future__ import annotations

import os
import uuid
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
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


def _app(tmp_path: Path) -> FastAPI:
    assert DATABASE_URL is not None
    return create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("capture-record-code-secret"),
        )
    )


async def _bootstrap(client: httpx.AsyncClient) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "capture-codes@example.test",
            "password": "a long capture record code password",
            "workspace_name": "Capture codes",
        },
    )
    assert response.status_code == 201, response.text
    body = cast(dict[str, Any], response.json())
    return {"X-CSRF-Token": body["csrf_token"]}


def _capture_payload(*, kind: str, name: str) -> dict[str, object]:
    return {
        "id": str(uuid.uuid7()),
        "client_operation_id": str(uuid.uuid7()),
        "mode": "loose_item",
        "entries": [
            {
                "id": str(uuid.uuid7()),
                "client_entry_id": str(uuid.uuid7()),
                "node_id": str(uuid.uuid7()),
                "observation_id": str(uuid.uuid7()),
                "kind": "note",
                "node_kind_key": kind,
                "provisional_name": name,
                "note": "Captured through the ingestion route",
                "expected_upload_count": 0,
            }
        ],
    }


async def _post_capture(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    payload: dict[str, object],
    *,
    idempotency_key: str,
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/ingestion-batches",
        headers={**headers, "Idempotency-Key": idempotency_key},
        json=payload,
    )
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json())


async def _set_auto_assign(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    expected_version: int,
    enabled: bool,
) -> int:
    response = await client.put(
        "/api/v1/catalogue/code-settings",
        headers=headers,
        json={
            "expected_version": expected_version,
            "default_style": "number",
            "auto_assign_containers": enabled,
            "operation_id": str(uuid.uuid7()),
        },
    )
    assert response.status_code == 200, response.text
    return cast(int, response.json()["version"])


@pytest.mark.integration
@pytest.mark.asyncio
async def test_captured_containers_receive_the_workspace_automatic_code(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path)
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers = await _bootstrap(client)
            accepted = await _post_capture(
                client,
                headers,
                _capture_payload(kind="box", name="Captured box"),
                idempotency_key="captured-box",
            )
            entry = accepted["entries"][0]
            assert entry["code"] == "1"
            detail = await client.get(f"/api/v1/nodes/{entry['node_id']}", headers=headers)
            assert detail.status_code == 200, detail.text
            assert detail.json()["code"] == "1"
            assert detail.json()["is_container"] is True
            assert [part["code"] for part in detail.json()["breadcrumb"]] == ["1"]

            replay_payload = _capture_payload(kind="box", name="Replayed box")
            first = await _post_capture(
                client, headers, replay_payload, idempotency_key="captured-box-replay"
            )
            assert first["entries"][0]["code"] == "2"
            replay = await _post_capture(
                client, headers, replay_payload, idempotency_key="captured-box-replay"
            )
            assert replay == first

            item = await _post_capture(
                client,
                headers,
                _capture_payload(kind="item", name="Captured item"),
                idempotency_key="captured-item",
            )
            assert item["entries"][0]["code"] is None

            version = await _set_auto_assign(client, headers, expected_version=1, enabled=False)
            assert version == 2
            uncoded = await _post_capture(
                client,
                headers,
                _capture_payload(kind="box", name="Uncoded capture"),
                idempotency_key="captured-box-disabled",
            )
            assert uncoded["entries"][0]["code"] is None
    finally:
        await app.state.db_engine.dispose()
        # Capture tests share bootstrap availability: leave no account behind for
        # the next capture test, which cannot bootstrap over an existing one.
        await _truncate()
