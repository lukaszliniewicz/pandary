import hashlib
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AuthSession,
    Device,
    IdempotencyRecord,
    IngestionBatch,
    IngestionEntry,
    MediaAsset,
    Node,
    Observation,
    ObservationMedia,
    OutboxEvent,
    UploadSession,
)
from pandary.main import create_app
from pandary.media.storage import safe_media_path

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]

WORKSPACE_MISMATCH = {
    "detail": {
        "code": "workspace_context_mismatch",
        "message": "The browser workspace changed. Return to the capture workspace before syncing.",
    }
}


def _device(device_id: uuid.UUID, name: str, platform: str = "web") -> dict[str, str]:
    return {
        "id": str(device_id),
        "display_name": name,
        "platform": platform,
        "app_version": "workspace-context-integration",
        "api_version": "v1",
    }


async def _truncate_test_data() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text("TRUNCATE TABLE authentication_throttles, accounts CASCADE")
            )
    finally:
        await engine.dispose()


def _settings(tmp_path: Path) -> Settings:
    assert DATABASE_URL is not None
    return Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("workspace-context-integration-secret"),
    )


def _assert_workspace_mismatch(response: httpx.Response) -> None:
    assert response.status_code == 409
    assert response.json() == WORKSPACE_MISMATCH


async def _set_old_auth_touches(
    app: FastAPI,
    *,
    session_id: uuid.UUID,
    device_id: uuid.UUID,
) -> datetime:
    old_timestamp = datetime.now(UTC) - timedelta(hours=1)
    async with app.state.session_factory() as session:
        auth_session = await session.get(AuthSession, session_id)
        device = await session.get(Device, device_id)
        assert auth_session is not None
        assert device is not None
        auth_session.last_used_at = old_timestamp
        device.last_seen_at = old_timestamp
        await session.commit()
    return old_timestamp


async def _assert_auth_touches(
    app: FastAPI,
    *,
    session_id: uuid.UUID,
    device_id: uuid.UUID,
    expected: datetime,
) -> None:
    async with app.state.session_factory() as session:
        auth_session = await session.get(AuthSession, session_id)
        device = await session.get(Device, device_id)
        assert auth_session is not None
        assert device is not None
        assert auth_session.last_used_at == expected
        assert device.last_seen_at == expected


@pytest.mark.asyncio
async def test_workspace_context_fences_cookie_switched_capture_and_upload(tmp_path: Path) -> None:
    await _truncate_test_data()
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)

    batch_id = uuid.uuid7()
    operation_id = uuid.uuid7()
    entry_id = uuid.uuid7()
    client_entry_id = uuid.uuid7()
    node_id = uuid.uuid7()
    observation_id = uuid.uuid7()
    idempotency_key = "workspace-context-capture-q22a"
    batch_payload = {
        "id": str(batch_id),
        "client_operation_id": str(operation_id),
        "mode": "batch",
        "processing_intent": "none",
        "entries": [
            {
                "id": str(entry_id),
                "client_entry_id": str(client_entry_id),
                "node_id": str(node_id),
                "observation_id": str(observation_id),
                "kind": "mixed",
                "node_kind_key": "item",
                "provisional_name": "Workspace-fenced capture",
                "note": "Keep this capture in its original workspace.",
                "expected_upload_count": 1,
            }
        ],
    }
    media_bytes = b"\xff\xd8\xff" + b"workspace-context-upload" * 20
    media_sha256 = hashlib.sha256(media_bytes).hexdigest()
    client_upload_id = uuid.uuid7()
    upload_manifest = {
        "client_upload_id": str(client_upload_id),
        "ingestion_entry_id": str(entry_id),
        "expected_sha256": media_sha256,
        "expected_size": len(media_bytes),
        "mime_type": "image/jpeg",
    }

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as browser,
    ):
        bootstrap = await browser.post(
            "/api/v1/auth/bootstrap",
            json={
                "email": "workspace-context@example.test",
                "password": "workspace context integration password",
                "display_name": "Workspace Context",
                "workspace_name": "Home",
                "client_kind": "web",
                "device": _device(uuid.uuid7(), "Workspace context browser"),
            },
        )
        assert bootstrap.status_code == 201, bootstrap.text
        workspace_a = uuid.UUID(bootstrap.json()["workspace"]["id"])
        csrf_a = bootstrap.json()["csrf_token"]

        created_workspace = await browser.post(
            "/api/v1/identity/workspaces",
            headers={
                "X-CSRF-Token": csrf_a,
                "X-Pandary-Workspace-Id": str(workspace_a),
            },
            json={"name": "Workshop", "slug": "workspace-context-workshop"},
        )
        assert created_workspace.status_code == 201, created_workspace.text
        workspace_b = uuid.UUID(created_workspace.json()["id"])

        switched_to_b = await browser.post(
            "/api/v1/auth/switch-workspace",
            headers={
                "X-CSRF-Token": csrf_a,
                "X-Pandary-Workspace-Id": str(workspace_a),
            },
            json={"workspace_id": str(workspace_b)},
        )
        assert switched_to_b.status_code == 200, switched_to_b.text
        csrf_b = switched_to_b.json()["csrf_token"]

        stale_batch = await browser.post(
            "/api/v1/ingestion-batches",
            headers={
                "X-CSRF-Token": csrf_b,
                "Idempotency-Key": idempotency_key,
                "X-Pandary-Workspace-Id": str(workspace_a),
            },
            json=batch_payload,
        )
        _assert_workspace_mismatch(stale_batch)

        stable_ids = {
            batch_id,
            operation_id,
            entry_id,
            client_entry_id,
            node_id,
            observation_id,
        }
        async with app.state.session_factory() as session:
            assert (
                await session.scalar(
                    select(IngestionBatch.id).where(
                        IngestionBatch.id == batch_id,
                        IngestionBatch.workspace_id.in_([workspace_a, workspace_b]),
                    )
                )
                is None
            )
            assert (
                await session.scalar(
                    select(IngestionEntry.id).where(
                        IngestionEntry.id == entry_id,
                        IngestionEntry.workspace_id.in_([workspace_a, workspace_b]),
                    )
                )
                is None
            )
            assert (
                await session.scalar(
                    select(IngestionEntry.id).where(
                        IngestionEntry.client_entry_id == client_entry_id,
                        IngestionEntry.workspace_id.in_([workspace_a, workspace_b]),
                    )
                )
                is None
            )
            assert (
                await session.scalar(
                    select(Node.id).where(
                        Node.id == node_id,
                        Node.workspace_id.in_([workspace_a, workspace_b]),
                    )
                )
                is None
            )
            assert (
                await session.scalar(
                    select(Observation.id).where(
                        Observation.id == observation_id,
                        Observation.workspace_id.in_([workspace_a, workspace_b]),
                    )
                )
                is None
            )
            assert (
                await session.scalar(
                    select(IdempotencyRecord.id).where(
                        IdempotencyRecord.workspace_id.in_([workspace_a, workspace_b]),
                        IdempotencyRecord.scope_key == "workspace:ingestion-batch",
                        IdempotencyRecord.idempotency_key == idempotency_key,
                    )
                )
                is None
            )
            assert (
                await session.scalar(
                    select(OutboxEvent.id).where(
                        OutboxEvent.workspace_id.in_([workspace_a, workspace_b]),
                        OutboxEvent.aggregate_id.in_(stable_ids),
                    )
                )
                is None
            )

        switched_to_a = await browser.post(
            "/api/v1/auth/switch-workspace",
            headers={
                "X-CSRF-Token": csrf_b,
                "X-Pandary-Workspace-Id": str(workspace_b),
            },
            json={"workspace_id": str(workspace_a)},
        )
        assert switched_to_a.status_code == 200, switched_to_a.text
        csrf_a = switched_to_a.json()["csrf_token"]
        workspace_a_headers = {
            "X-CSRF-Token": csrf_a,
            "X-Pandary-Workspace-Id": str(workspace_a),
        }

        accepted_batch = await browser.post(
            "/api/v1/ingestion-batches",
            headers={**workspace_a_headers, "Idempotency-Key": idempotency_key},
            json=batch_payload,
        )
        assert accepted_batch.status_code == 201, accepted_batch.text
        replayed_batch = await browser.post(
            "/api/v1/ingestion-batches",
            headers={**workspace_a_headers, "Idempotency-Key": idempotency_key},
            json=batch_payload,
        )
        assert replayed_batch.status_code == 201
        assert replayed_batch.json() == accepted_batch.json()
        async with app.state.session_factory() as session:
            stored_batch = await session.get(IngestionBatch, batch_id)
            assert stored_batch is not None
            assert stored_batch.workspace_id == workspace_a
            stored_idempotency = await session.scalar(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.workspace_id == workspace_a,
                    IdempotencyRecord.scope_key == "workspace:ingestion-batch",
                    IdempotencyRecord.idempotency_key == idempotency_key,
                )
            )
            assert stored_idempotency is not None
            assert stored_idempotency.resource_id == batch_id

        created_upload = await browser.post(
            "/api/v1/media/uploads",
            headers=workspace_a_headers,
            json=upload_manifest,
        )
        assert created_upload.status_code == 201, created_upload.text
        upload_receipt = created_upload.json()
        upload_id = uuid.UUID(upload_receipt["id"])
        assert upload_receipt["client_upload_id"] == str(client_upload_id)
        assert upload_receipt["ingestion_entry_id"] == str(entry_id)
        assert upload_receipt["status"] == "pending"

        switched_to_b = await browser.post(
            "/api/v1/auth/switch-workspace",
            headers=workspace_a_headers,
            json={"workspace_id": str(workspace_b)},
        )
        assert switched_to_b.status_code == 200, switched_to_b.text
        csrf_b = switched_to_b.json()["csrf_token"]
        workspace_b_headers = {
            "X-CSRF-Token": csrf_b,
            "X-Pandary-Workspace-Id": str(workspace_b),
        }
        stale_manifest = await browser.post(
            "/api/v1/media/uploads",
            headers={
                "X-CSRF-Token": csrf_b,
                "X-Pandary-Workspace-Id": str(workspace_a),
            },
            json=upload_manifest,
        )
        _assert_workspace_mismatch(stale_manifest)
        stale_put = await browser.put(
            f"/api/v1/media/uploads/{upload_id}",
            headers={
                "X-CSRF-Token": csrf_b,
                "X-Pandary-Workspace-Id": str(workspace_a),
                "Content-Type": "application/octet-stream",
            },
            content=media_bytes,
        )
        _assert_workspace_mismatch(stale_put)

        async with app.state.session_factory() as session:
            pending_upload = await session.get(UploadSession, upload_id)
            assert pending_upload is not None
            assert pending_upload.workspace_id == workspace_a
            assert pending_upload.ingestion_entry_id == entry_id
            assert pending_upload.status == "pending"
            assert pending_upload.committed_size == 0
            assert pending_upload.media_asset_id is None
            assert (
                await session.scalar(
                    select(UploadSession.id).where(
                        UploadSession.workspace_id == workspace_b,
                        UploadSession.client_upload_id == client_upload_id,
                    )
                )
                is None
            )
            assert not safe_media_path(tmp_path, pending_upload.temporary_storage_key).exists()
            assert (
                await session.scalar(
                    select(MediaAsset.id).where(
                        MediaAsset.workspace_id.in_([workspace_a, workspace_b]),
                        MediaAsset.sha256 == media_sha256,
                    )
                )
                is None
            )

        switched_to_a = await browser.post(
            "/api/v1/auth/switch-workspace",
            headers=workspace_b_headers,
            json={"workspace_id": str(workspace_a)},
        )
        assert switched_to_a.status_code == 200, switched_to_a.text
        csrf_a = switched_to_a.json()["csrf_token"]
        workspace_a_headers = {
            "X-CSRF-Token": csrf_a,
            "X-Pandary-Workspace-Id": str(workspace_a),
        }

        replayed_manifest = await browser.post(
            "/api/v1/media/uploads",
            headers=workspace_a_headers,
            json=upload_manifest,
        )
        assert replayed_manifest.status_code == 201, replayed_manifest.text
        assert replayed_manifest.json()["id"] == str(upload_id)
        assert replayed_manifest.json()["client_upload_id"] == str(client_upload_id)
        assert replayed_manifest.json()["ingestion_entry_id"] == str(entry_id)
        assert replayed_manifest.json()["status"] == "pending"

        committed_upload = await browser.put(
            f"/api/v1/media/uploads/{upload_id}",
            headers={**workspace_a_headers, "Content-Type": "application/octet-stream"},
            content=media_bytes,
        )
        assert committed_upload.status_code == 200, committed_upload.text
        committed_receipt = committed_upload.json()
        assert committed_receipt["id"] == str(upload_id)
        assert committed_receipt["client_upload_id"] == str(client_upload_id)
        assert committed_receipt["status"] == "committed"
        assert committed_receipt["media"]["sha256"] == media_sha256

        manifest_after_commit = await browser.post(
            "/api/v1/media/uploads",
            headers=workspace_a_headers,
            json=upload_manifest,
        )
        assert manifest_after_commit.status_code == 201
        assert manifest_after_commit.json()["id"] == str(upload_id)
        assert manifest_after_commit.json()["ingestion_entry_id"] == str(entry_id)
        assert manifest_after_commit.json()["status"] == "committed"
        committed_put_replay = await browser.put(
            f"/api/v1/media/uploads/{upload_id}",
            headers={**workspace_a_headers, "Content-Type": "application/octet-stream"},
            content=media_bytes,
        )
        assert committed_put_replay.status_code == 200
        assert committed_put_replay.json()["id"] == committed_receipt["id"]
        assert committed_put_replay.json()["status"] == "committed"
        assert committed_put_replay.json()["media"]["id"] == committed_receipt["media"]["id"]

        async with app.state.session_factory() as session:
            stored_upload = await session.get(UploadSession, upload_id)
            assert stored_upload is not None
            assert stored_upload.workspace_id == workspace_a
            assert stored_upload.ingestion_entry_id == entry_id
            assert stored_upload.status == "committed"
            assert stored_upload.committed_size == len(media_bytes)
            assert stored_upload.media_asset_id is not None
            stored_media = await session.get(MediaAsset, stored_upload.media_asset_id)
            assert stored_media is not None
            assert stored_media.workspace_id == workspace_a
            assert stored_media.sha256 == media_sha256
            assert stored_media.byte_size == len(media_bytes)
            attached_observations = list(
                (
                    await session.scalars(
                        select(ObservationMedia).where(
                            ObservationMedia.workspace_id == workspace_a,
                            ObservationMedia.media_asset_id == stored_media.id,
                        )
                    )
                ).all()
            )
            assert [row.observation_id for row in attached_observations] == [observation_id]
            assert safe_media_path(tmp_path, stored_media.storage_key).read_bytes() == media_bytes
            assert (
                await session.scalar(
                    select(MediaAsset.id).where(
                        MediaAsset.workspace_id == workspace_b,
                        MediaAsset.sha256 == media_sha256,
                    )
                )
                is None
            )


@pytest.mark.asyncio
async def test_workspace_context_authentication_compatibility_and_touch_fence(
    tmp_path: Path,
) -> None:
    await _truncate_test_data()
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as browser,
    ):
        bootstrap = await browser.post(
            "/api/v1/auth/bootstrap",
            json={
                "email": "workspace-context-auth@example.test",
                "password": "workspace context auth password",
                "display_name": "Workspace Context Auth",
                "workspace_name": "Home",
                "client_kind": "web",
                "device": _device(uuid.uuid7(), "Workspace context auth browser"),
            },
        )
        assert bootstrap.status_code == 201, bootstrap.text
        workspace_a = uuid.UUID(bootstrap.json()["workspace"]["id"])

        legacy_read = await browser.get("/api/v1/auth/me")
        assert legacy_read.status_code == 200
        assert uuid.UUID(legacy_read.json()["workspace_id"]) == workspace_a
        matching_read = await browser.get(
            "/api/v1/auth/me",
            headers={"X-Pandary-Workspace-Id": str(workspace_a)},
        )
        assert matching_read.status_code == 200
        assert uuid.UUID(matching_read.json()["workspace_id"]) == workspace_a

        invalid_context = await browser.get(
            "/api/v1/auth/me",
            headers={"X-Pandary-Workspace-Id": "not-a-uuid"},
        )
        assert invalid_context.status_code == 422
        assert invalid_context.json() == {"detail": "Invalid workspace context"}

        cookie_session_id = uuid.UUID(legacy_read.json()["session_id"])
        cookie_device_id = uuid.UUID(legacy_read.json()["device_id"])
        old_cookie_touch = await _set_old_auth_touches(
            app,
            session_id=cookie_session_id,
            device_id=cookie_device_id,
        )
        cookie_mismatch = await browser.get(
            "/api/v1/auth/me",
            headers={"X-Pandary-Workspace-Id": str(uuid.uuid7())},
        )
        _assert_workspace_mismatch(cookie_mismatch)
        await _assert_auth_touches(
            app,
            session_id=cookie_session_id,
            device_id=cookie_device_id,
            expected=old_cookie_touch,
        )

        missing_csrf = await browser.post(
            "/api/v1/identity/workspaces",
            headers={"X-Pandary-Workspace-Id": str(workspace_a)},
            json={"name": "Must be CSRF protected", "slug": "workspace-context-no-csrf"},
        )
        assert missing_csrf.status_code == 403

        async with httpx.AsyncClient(transport=transport, base_url="http://test") as anonymous:
            anonymous_read = await anonymous.get(
                "/api/v1/auth/me",
                headers={"X-Pandary-Workspace-Id": str(workspace_a)},
            )
        assert anonymous_read.status_code == 401

        async with httpx.AsyncClient(transport=transport, base_url="http://test") as phone:
            mobile_login = await phone.post(
                "/api/v1/auth/login",
                json={
                    "email": "workspace-context-auth@example.test",
                    "password": "workspace context auth password",
                    "workspace_slug": bootstrap.json()["workspace"]["slug"],
                    "client_kind": "mobile",
                    "device": _device(uuid.uuid7(), "Workspace context phone", "android"),
                },
            )
            assert mobile_login.status_code == 200, mobile_login.text
            access_token = mobile_login.json()["access_token"]
            bearer_headers = {"Authorization": f"Bearer {access_token}"}

            mobile_legacy_read = await phone.get("/api/v1/auth/me", headers=bearer_headers)
            assert mobile_legacy_read.status_code == 200
            mobile_matching_read = await phone.get(
                "/api/v1/auth/me",
                headers={
                    **bearer_headers,
                    "X-Pandary-Workspace-Id": str(workspace_a),
                },
            )
            assert mobile_matching_read.status_code == 200
            assert uuid.UUID(mobile_matching_read.json()["workspace_id"]) == workspace_a

            mobile_session_id = uuid.UUID(mobile_legacy_read.json()["session_id"])
            mobile_device_id = uuid.UUID(mobile_legacy_read.json()["device_id"])
            old_mobile_touch = await _set_old_auth_touches(
                app,
                session_id=mobile_session_id,
                device_id=mobile_device_id,
            )
            mobile_mismatch = await phone.get(
                "/api/v1/auth/me",
                headers={
                    **bearer_headers,
                    "X-Pandary-Workspace-Id": str(uuid.uuid7()),
                },
            )
            _assert_workspace_mismatch(mobile_mismatch)
            await _assert_auth_touches(
                app,
                session_id=mobile_session_id,
                device_id=mobile_device_id,
                expected=old_mobile_touch,
            )
