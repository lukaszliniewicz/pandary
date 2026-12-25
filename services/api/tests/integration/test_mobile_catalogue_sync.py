import hashlib
import os
import uuid
from pathlib import Path
from typing import Any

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


async def _mobile_login(
    client: httpx.AsyncClient,
    device_id: uuid.UUID,
) -> tuple[dict[str, str], dict[str, Any]]:
    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "owner@example.test",
            "password": "a long integration password",
            "client_kind": "mobile",
            "device": {
                "id": str(device_id),
                "display_name": "Android replay test",
                "platform": "android",
                "app_version": "rc2-test",
                "api_version": "v1",
            },
        },
    )
    assert response.status_code == 200, response.text
    body = response.json()
    return {"Authorization": f"Bearer {body['access_token']}"}, body


@pytest.mark.asyncio
async def test_mobile_metadata_media_replay_and_opaque_pull(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("mobile-sync-integration-secret"),
        )
    )
    device_id = uuid.uuid7()
    place_id, place_operation_id = uuid.uuid7(), uuid.uuid7()
    item_id, batch_id, batch_operation_id = uuid.uuid7(), uuid.uuid7(), uuid.uuid7()
    entry_id, client_entry_id, observation_id = uuid.uuid7(), uuid.uuid7(), uuid.uuid7()
    upload_client_id = uuid.uuid7()
    media_bytes = b"\xff\xd8\xff" + b"mobile-sync-image" * 12
    media_hash = hashlib.sha256(media_bytes).hexdigest()

    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "owner@example.test",
                        "password": "a long integration password",
                        "display_name": "Owner",
                        "workspace_name": "Home",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers, auth = await _mobile_login(client, device_id)
                assert auth["workspace"]["id"] == bootstrap.json()["workspace"]["id"]

                node_request = {
                    "id": str(place_id),
                    "operation_id": str(place_operation_id),
                    "parent_id": None,
                    "kind_key": "place",
                    "provisional_name": "Garage",
                    "properties": {"android_location_kind": "Garage"},
                }
                created = await client.post(
                    "/api/v1/nodes",
                    json=node_request,
                    headers={**headers, "Idempotency-Key": str(place_operation_id)},
                )
                assert created.status_code == 201, created.text
                assert created.json()["version"] == 1
                replay = await client.post(
                    "/api/v1/nodes",
                    json=node_request,
                    headers={**headers, "Idempotency-Key": str(place_operation_id)},
                )
                assert replay.json() == created.json()

                batch_request = {
                    "id": str(batch_id),
                    "client_operation_id": str(batch_operation_id),
                    "destination_node_id": str(place_id),
                    "mode": "single",
                    "title": "A wrench",
                    "entries": [
                        {
                            "id": str(entry_id),
                            "client_entry_id": str(client_entry_id),
                            "node_id": str(item_id),
                            "observation_id": str(observation_id),
                            "kind": "mixed",
                            "node_kind_key": "item",
                            "destination_node_id": str(place_id),
                            "provisional_name": "A wrench",
                            "note": "Unknown type; please classify",
                            "expected_upload_count": 1,
                        }
                    ],
                }
                batch = await client.post(
                    "/api/v1/ingestion-batches",
                    json=batch_request,
                    headers={**headers, "Idempotency-Key": str(batch_operation_id)},
                )
                assert batch.status_code == 201, batch.text

                manifest = {
                    "client_upload_id": str(upload_client_id),
                    "ingestion_entry_id": str(entry_id),
                    "expected_sha256": media_hash,
                    "expected_size": len(media_bytes),
                    "mime_type": "image/jpeg",
                }
                upload = await client.post("/api/v1/media/uploads", json=manifest, headers=headers)
                assert upload.status_code == 201, upload.text
                upload_id = upload.json()["id"]
                rejected = await client.put(
                    f"/api/v1/media/uploads/{upload_id}",
                    content=b"x" * len(media_bytes),
                    headers=headers,
                )
                assert rejected.status_code == 422
                reset = await client.post("/api/v1/media/uploads", json=manifest, headers=headers)
                assert reset.status_code == 201
                assert reset.json()["status"] == "pending"
                committed = await client.put(
                    f"/api/v1/media/uploads/{upload_id}",
                    content=media_bytes,
                    headers=headers,
                )
                assert committed.status_code == 200, committed.text
                assert committed.json()["media"]["sha256"] == media_hash

                update_operation_id = uuid.uuid7()
                update_request = {
                    "operation_id": str(update_operation_id),
                    "expected_version": 2,
                    "provisional_name": "Adjustable wrench",
                }
                updated = await client.patch(
                    f"/api/v1/nodes/{item_id}", json=update_request, headers=headers
                )
                assert updated.status_code == 200, updated.text
                assert updated.json()["version"] == 3  # media attachment and explicit edit

                assert (
                    await client.post("/api/v1/auth/logout", headers=headers)
                ).status_code == 204
                second_headers, _ = await _mobile_login(client, device_id)
                cross_session_replay = await client.patch(
                    f"/api/v1/nodes/{item_id}", json=update_request, headers=second_headers
                )
                assert cross_session_replay.status_code == 200, cross_session_replay.text
                assert cross_session_replay.json() == updated.json()
                node_replay = await client.post(
                    "/api/v1/nodes",
                    json=node_request,
                    headers={
                        **second_headers,
                        "Idempotency-Key": str(place_operation_id),
                    },
                )
                assert node_replay.json() == created.json()

                changes = await client.get("/api/v1/sync/changes", headers=second_headers)
                assert changes.status_code == 200
                assert changes.json()["contract_version"] == "pandary.sync.v1"
                assert "sequence" not in changes.text
                cursor = changes.json()["next_cursor"]
                empty_page = await client.get(
                    "/api/v1/sync/changes",
                    params={"after_cursor": cursor},
                    headers=second_headers,
                )
                assert empty_page.status_code == 200
                assert empty_page.json()["changes"] == []
                assert empty_page.json()["next_cursor"] == cursor
    finally:
        await _truncate()
