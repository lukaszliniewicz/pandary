import asyncio
import hashlib
import os
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AttributeDefinition,
    CatalogueDocument,
    IdempotencyRecord,
    MediaAsset,
    Node,
    NodeAttributeValue,
    ObservationMedia,
    OutboxEvent,
)
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


async def _truncate_test_data() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


async def _wait_for_background_projection(node_id: uuid.UUID) -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        for _ in range(100):
            async with engine.connect() as connection:
                completed = await connection.scalar(
                    select(func.count(OutboxEvent.id)).where(
                        OutboxEvent.state == "completed",
                        OutboxEvent.topic == "catalogue.project",
                        OutboxEvent.aggregate_id == node_id,
                    )
                )
                projected_version = await connection.scalar(
                    select(CatalogueDocument.source_version).where(
                        CatalogueDocument.node_id == node_id
                    )
                )
            if completed == 2 and projected_version == 2:
                return
            await asyncio.sleep(0.1)
    finally:
        await engine.dispose()
    pytest.fail("The outbox did not produce the catalogue projection in time")


@pytest.mark.asyncio
async def test_web_bootstrap_idempotent_capture_and_content_addressed_upload(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate_test_data()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("integration-test-secret"),
    )
    app = create_app(settings)
    entry_id, node_id, observation_id = uuid.uuid7(), uuid.uuid7(), uuid.uuid7()
    client_entry_id, batch_id, batch_operation_id = uuid.uuid7(), uuid.uuid7(), uuid.uuid7()
    media_bytes = b"\xff\xd8\xff" + b"pandary-test-image" * 20
    media_sha256 = hashlib.sha256(media_bytes).hexdigest()

    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                initial_status = (await client.get("/api/v1/auth/status")).json()
                assert initial_status["bootstrapped"] is False
                assert initial_status["bootstrap_token_required"] is False
                assert initial_status["bootstrap_available"] is True
                assert initial_status["bootstrap_state"] == "available"
                assert initial_status["installation_id"]
                assert initial_status["canonical_origin"] == "http://localhost:5173"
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
                csrf_token = bootstrap.json()["csrf_token"]
                assert csrf_token

                me = await client.get("/api/v1/auth/me")
                assert me.status_code == 200
                assert me.json()["account"]["email"] == "owner@example.test"
                assert me.json()["workspace"]["name"] == "Home"
                configured_status = (await client.get("/api/v1/auth/status")).json()
                assert configured_status["bootstrapped"] is True
                assert configured_status["bootstrap_token_required"] is False
                assert configured_status["bootstrap_available"] is False
                assert configured_status["bootstrap_state"] == "bootstrapped"
                ready = await client.get("/api/v1/ready")
                assert ready.status_code == 200
                assert ready.json()["status"] == "ready"

                batch_payload = {
                    "id": str(batch_id),
                    "client_operation_id": str(batch_operation_id),
                    "mode": "loose_item",
                    "entries": [
                        {
                            "id": str(entry_id),
                            "client_entry_id": str(client_entry_id),
                            "node_id": str(node_id),
                            "observation_id": str(observation_id),
                            "kind": "photo",
                            "node_kind_key": "item",
                            "provisional_name": "A wrench, exact type unknown",
                            "note": "Please classify this later",
                            "quantity": 3,
                        }
                    ],
                }
                missing_csrf = await client.post("/api/v1/ingestion-batches", json=batch_payload)
                assert missing_csrf.status_code == 403

                headers = {
                    "X-CSRF-Token": csrf_token,
                    "Idempotency-Key": "capture-one",
                }
                created = await client.post(
                    "/api/v1/ingestion-batches",
                    json=batch_payload,
                    headers=headers,
                )
                assert created.status_code == 201, created.text
                replay = await client.post(
                    "/api/v1/ingestion-batches",
                    json=batch_payload,
                    headers=headers,
                )
                assert replay.status_code == 201
                assert replay.json() == created.json()

                upload_client_id = uuid.uuid7()
                upload_manifest = {
                    "client_upload_id": str(upload_client_id),
                    "ingestion_entry_id": str(entry_id),
                    "expected_sha256": media_sha256,
                    "expected_size": len(media_bytes),
                    "mime_type": "image/jpeg",
                }
                upload_session = await client.post(
                    "/api/v1/media/uploads",
                    json=upload_manifest,
                    headers={"X-CSRF-Token": csrf_token},
                )
                assert upload_session.status_code == 201, upload_session.text
                upload_id = upload_session.json()["id"]
                committed = await client.put(
                    f"/api/v1/media/uploads/{upload_id}",
                    content=media_bytes,
                    headers={
                        "X-CSRF-Token": csrf_token,
                        "Content-Type": "application/octet-stream",
                    },
                )
                assert committed.status_code == 200, committed.text
                assert committed.json()["status"] == "committed"
                assert committed.json()["media"]["sha256"] == media_sha256
                media_response = await client.get(
                    f"/api/v1/media/assets/{committed.json()['media']['id']}"
                )
                assert media_response.status_code == 200
                assert media_response.content == media_bytes
                assert media_response.headers["x-content-type-options"] == "nosniff"
                revalidated = await client.get(
                    f"/api/v1/media/assets/{committed.json()['media']['id']}",
                    headers={"If-None-Match": f"W/{media_response.headers['etag']}"},
                )
                assert revalidated.status_code == 304
                assert revalidated.content == b""
                assert revalidated.headers["etag"] == media_response.headers["etag"]
                assert (
                    revalidated.headers["cache-control"]
                    == (media_response.headers["cache-control"])
                )
                changed = await client.get(
                    f"/api/v1/media/assets/{committed.json()['media']['id']}",
                    headers={"If-None-Match": '"sha256-something-else"'},
                )
                assert changed.status_code == 200
                assert changed.content == media_bytes

                repeated_upload = await client.post(
                    "/api/v1/media/uploads",
                    json=upload_manifest,
                    headers={"X-CSRF-Token": csrf_token},
                )
                assert repeated_upload.status_code == 201
                assert repeated_upload.json()["status"] == "committed"

                jobs = await client.get("/api/v1/jobs")
                assert jobs.status_code == 200
                projection_jobs = [
                    job
                    for job in jobs.json()["jobs"]
                    if job["record_type"] == "outbox_event" and job["kind"] == "catalogue.project"
                ]
                assert len(projection_jobs) == 2
                assert all(job["subject_id"] == str(node_id) for job in projection_jobs)

                if os.environ.get("PANDARY_TEST_BACKGROUND_JOBS") == "1":
                    await _wait_for_background_projection(node_id)

                logged_out = await client.post(
                    "/api/v1/auth/logout", headers={"X-CSRF-Token": csrf_token}
                )
                assert logged_out.status_code == 204
                assert (await client.get("/api/v1/auth/me")).status_code == 401

            async with httpx.AsyncClient(transport=transport, base_url="http://test") as mobile:
                mobile_login = await mobile.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "owner@example.test",
                        "password": "a long integration password",
                        "client_kind": "mobile",
                        "device": {
                            "id": str(uuid.uuid7()),
                            "display_name": "Fedora integration phone",
                            "platform": "android",
                            "app_version": "test",
                        },
                    },
                )
                assert mobile_login.status_code == 200, mobile_login.text
                access_token = mobile_login.json()["access_token"]
                bearer_headers = {"Authorization": f"Bearer {access_token}"}
                assert (
                    await mobile.get("/api/v1/auth/me", headers=bearer_headers)
                ).status_code == 200
                assert (
                    await mobile.post("/api/v1/auth/logout", headers=bearer_headers)
                ).status_code == 204
                assert (
                    await mobile.get("/api/v1/auth/me", headers=bearer_headers)
                ).status_code == 401

        engine = create_async_engine(DATABASE_URL)
        try:
            async with engine.connect() as connection:
                assert (await connection.scalar(select(func.count(IdempotencyRecord.id)))) == 1
                assert (await connection.scalar(select(func.count(MediaAsset.id)))) == 1
                assert (
                    await connection.scalar(select(func.count(ObservationMedia.media_asset_id)))
                ) == 1
                assert (
                    await connection.scalar(
                        select(func.count(OutboxEvent.id)).where(
                            OutboxEvent.topic == "catalogue.project",
                            OutboxEvent.aggregate_id == node_id,
                        )
                    )
                ) == 2
                assert (
                    await connection.scalar(select(Node.version).where(Node.id == node_id))
                ) == 2
                stored_quantity = await connection.scalar(
                    select(NodeAttributeValue.numeric_value)
                    .join(
                        AttributeDefinition,
                        AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
                    )
                    .where(
                        NodeAttributeValue.node_id == node_id,
                        AttributeDefinition.stable_key == "quantity",
                        NodeAttributeValue.is_current.is_(True),
                        NodeAttributeValue.source_kind == "user",
                    )
                )
                assert stored_quantity == 3
        finally:
            await engine.dispose()

        stored_media = (
            tmp_path
            / "workspaces"
            / str(bootstrap.json()["workspace"]["id"])
            / "originals"
            / media_sha256[:2]
            / media_sha256
        )
        assert stored_media.read_bytes() == media_bytes
    finally:
        await _truncate_test_data()
