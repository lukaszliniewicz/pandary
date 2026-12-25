"""Upload-first catalogue evidence editing keeps media and provenance intact."""

import hashlib
import io
import os
import uuid
import wave
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AuditEvent,
    CatalogueDocument,
    ChangeEvent,
    MediaAsset,
    NodeTombstone,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    OutboxEvent,
    TranscriptionJob,
    Workspace,
    WorkspaceMember,
)
from pandary.domain.bootstrap import seed_workspace_defaults
from pandary.main import create_app
from pandary.processing.transcription import _persist_transcript_field

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


async def _app(tmp_path: Path) -> FastAPI:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()
    return create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-evidence-editing-secret"),
        )
    )


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], uuid.UUID, uuid.UUID]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "node-evidence@example.test",
            "password": "a long node evidence password",
            "workspace_name": "Evidence workshop",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return (
        {"X-CSRF-Token": body["csrf_token"]},
        uuid.UUID(body["workspace"]["id"]),
        uuid.UUID(body["account"]["id"]),
    )


async def _node(client: httpx.AsyncClient, headers: dict[str, str], name: str) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/nodes",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": "item",
            "provisional_name": name,
        },
    )
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json())


async def _upload(
    client: httpx.AsyncClient, headers: dict[str, str], data: bytes, mime_type: str
) -> str:
    upload = await client.post(
        "/api/v1/media/uploads",
        headers=headers,
        json={
            "client_upload_id": str(uuid.uuid7()),
            "expected_sha256": hashlib.sha256(data).hexdigest(),
            "expected_size": len(data),
            "mime_type": mime_type,
        },
    )
    assert upload.status_code == 201, upload.text
    assert upload.json()["ingestion_entry_id"] is None
    committed = await client.put(
        f"/api/v1/media/uploads/{upload.json()['id']}",
        headers={**headers, "Content-Type": "application/octet-stream"},
        content=data,
    )
    assert committed.status_code == 200, committed.text
    return cast(str, committed.json()["media"]["id"])


@pytest.mark.asyncio
async def test_upload_first_attach_remove_preserves_bytes_and_history(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers, workspace_id, owner_id = await _bootstrap(client)
            node = await _node(client, headers, "Evidence field case")
            node_id = node["id"]
            media_bytes = b"\xff\xd8\xff" + b"evidence-field-case" * 20
            media_id = await _upload(client, headers, media_bytes, "image/jpeg")

            async with app.state.session_factory() as session:
                other_workspace_id = uuid.uuid7()
                other_media_id = uuid.uuid7()
                session.add(
                    Workspace(
                        id=other_workspace_id,
                        owner_account_id=owner_id,
                        name="Other evidence workshop",
                        slug="other-evidence-workshop",
                    )
                )
                await session.flush()
                session.add(
                    WorkspaceMember(
                        id=uuid.uuid7(),
                        workspace_id=other_workspace_id,
                        account_id=owner_id,
                        role="owner",
                    )
                )
                await seed_workspace_defaults(session, other_workspace_id)
                session.add(
                    MediaAsset(
                        id=other_media_id,
                        workspace_id=other_workspace_id,
                        sha256="a" * 64,
                        storage_key="other-workspace-only",
                        mime_type="image/jpeg",
                        byte_size=3,
                        status="available",
                    )
                )
                await session.commit()

            operation_id = uuid.uuid7()
            attach_body = {
                "expected_version": 1,
                "media_asset_id": media_id,
                "client_operation_id": str(operation_id),
            }
            wrong_workspace = await client.post(
                f"/api/v1/nodes/{node_id}/evidence",
                headers=headers,
                json={**attach_body, "media_asset_id": str(other_media_id)},
            )
            assert wrong_workspace.status_code == 422
            attached = await client.post(
                f"/api/v1/nodes/{node_id}/evidence", headers=headers, json=attach_body
            )
            assert attached.status_code == 200, attached.text
            assert attached.json()["version"] == 2
            observation_id = attached.json()["observations"][0]["id"]
            assert attached.json()["observations"][0]["kind"] == "photo"
            assert attached.json()["observations"][0]["media"][0]["id"] == media_id
            replay = await client.post(
                f"/api/v1/nodes/{node_id}/evidence", headers=headers, json=attach_body
            )
            assert replay.status_code == 200 and replay.json() == attached.json()
            stale = await client.post(
                f"/api/v1/nodes/{node_id}/evidence",
                headers=headers,
                json={**attach_body, "client_operation_id": str(uuid.uuid7())},
            )
            assert stale.status_code == 409

            other_node = await _node(client, headers, "Different evidence field case")
            remove_path = (
                f"/api/v1/nodes/{node_id}/evidence/{observation_id}/media/{media_id}/remove"
            )
            wrong_link = await client.post(
                remove_path.replace(node_id, other_node["id"]),
                headers=headers,
                params={"expected_version": 1, "operation_id": str(uuid.uuid7())},
            )
            assert wrong_link.status_code == 404
            shared_link = uuid.uuid7()
            async with app.state.session_factory() as session:
                session.add(
                    ObservationNodeLink(
                        workspace_id=workspace_id,
                        observation_id=uuid.UUID(observation_id),
                        node_id=uuid.UUID(other_node["id"]),
                        role="later",
                        source_kind="user",
                    )
                )
                await session.commit()
            shared = await client.post(
                remove_path,
                headers=headers,
                params={"expected_version": 2, "operation_id": str(shared_link)},
            )
            assert shared.status_code == 409
            archived_other = await client.post(
                f"/api/v1/nodes/{other_node['id']}/archive",
                headers=headers,
                params={"expected_version": 1},
            )
            assert archived_other.status_code == 200, archived_other.text
            shared_archived = await client.post(
                remove_path,
                headers=headers,
                params={"expected_version": 2, "operation_id": str(uuid.uuid7())},
            )
            assert shared_archived.status_code == 409
            async with app.state.session_factory() as session:
                link = await session.get(
                    ObservationNodeLink, (uuid.UUID(observation_id), uuid.UUID(other_node["id"]))
                )
                assert link is not None
                await session.delete(link)
                await session.commit()

            representative = await client.put(
                f"/api/v1/nodes/{node_id}/representative-media",
                headers=headers,
                json={
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": 2,
                    "media_asset_id": media_id,
                },
            )
            assert representative.status_code == 200, representative.text
            assert representative.json()["representative_media_id"] == media_id
            remove_operation_id = uuid.uuid7()
            remove_params: dict[str, str | int] = {
                "expected_version": 3,
                "operation_id": str(remove_operation_id),
            }
            removed = await client.post(remove_path, headers=headers, params=remove_params)
            assert removed.status_code == 200, removed.text
            assert removed.json()["version"] == 4
            assert removed.json()["observations"] == []
            assert removed.json()["representative_media_id"] is None
            replay_remove = await client.post(remove_path, headers=headers, params=remove_params)
            assert replay_remove.status_code == 200
            assert replay_remove.json() == removed.json()
            stale_remove = await client.post(
                remove_path,
                headers=headers,
                params={"expected_version": 3, "operation_id": str(uuid.uuid7())},
            )
            assert stale_remove.status_code == 409

            retained = await client.get(f"/api/v1/media/assets/{media_id}")
            assert retained.status_code == 200 and retained.content == media_bytes
            async with app.state.session_factory() as session:
                observation = await session.get(Observation, uuid.UUID(observation_id))
                association = await session.get(
                    ObservationMedia, (uuid.UUID(observation_id), uuid.UUID(media_id))
                )
                document = await session.scalar(
                    select(CatalogueDocument).where(
                        CatalogueDocument.workspace_id == workspace_id,
                        CatalogueDocument.node_id == uuid.UUID(node_id),
                    )
                )
                assert observation is not None and observation.node_id is None
                assert association is None
                assert document is not None and document.source_version == 4
                for operation, operation_uuid in (
                    ("evidence_added", operation_id),
                    ("evidence_removed", remove_operation_id),
                ):
                    change_count = await session.scalar(
                        select(func.count(ChangeEvent.sequence)).where(
                            ChangeEvent.workspace_id == workspace_id,
                            ChangeEvent.entity_id == uuid.UUID(node_id),
                            ChangeEvent.operation_id == operation_uuid,
                            ChangeEvent.operation == operation,
                        )
                    )
                    audit_count = await session.scalar(
                        select(func.count(AuditEvent.id)).where(
                            AuditEvent.workspace_id == workspace_id,
                            AuditEvent.subject_id == uuid.UUID(node_id),
                            AuditEvent.operation_id == operation_uuid,
                        )
                    )
                    projected_version = 2 if operation == "evidence_added" else 4
                    outbox_count = await session.scalar(
                        select(func.count(OutboxEvent.id)).where(
                            OutboxEvent.workspace_id == workspace_id,
                            OutboxEvent.event_key == f"node:{node_id}:project:{projected_version}",
                        )
                    )
                    assert change_count == audit_count == outbox_count == 1

            noted = await client.post(
                f"/api/v1/nodes/{node_id}/evidence",
                headers=headers,
                json={
                    "expected_version": 4,
                    "media_asset_id": media_id,
                    "client_operation_id": str(uuid.uuid7()),
                    "raw_user_text": "Keep this field note.",
                },
            )
            assert noted.status_code == 200, noted.text
            noted_observation_id = noted.json()["observations"][0]["id"]
            media_removed_from_note = await client.post(
                f"/api/v1/nodes/{node_id}/evidence/{noted_observation_id}/media/{media_id}/remove",
                headers=headers,
                params={"expected_version": 5, "operation_id": str(uuid.uuid7())},
            )
            assert media_removed_from_note.status_code == 200, media_removed_from_note.text
            assert media_removed_from_note.json()["observations"][0]["id"] == noted_observation_id
            assert media_removed_from_note.json()["observations"][0]["raw_user_text"] == (
                "Keep this field note."
            )
            assert media_removed_from_note.json()["observations"][0]["media"] == []


@pytest.mark.asyncio
async def test_audio_queue_active_work_and_deleted_list(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers, workspace_id, owner_id = await _bootstrap(client)
            async with app.state.session_factory() as session:
                other_workspace_id = uuid.uuid7()
                session.add(
                    Workspace(
                        id=other_workspace_id,
                        owner_account_id=owner_id,
                        name="Other deleted workshop",
                        slug="other-deleted-workshop",
                    )
                )
                await session.flush()
                now = datetime.now(UTC)
                session.add(
                    NodeTombstone(
                        id=uuid.uuid7(),
                        workspace_id=other_workspace_id,
                        node_id=uuid.uuid7(),
                        state="active",
                        deleted_at=now,
                        deletion_version=2,
                        purge_after=now + timedelta(days=7),
                        deletion_operation_id=uuid.uuid7(),
                    )
                )
                await session.commit()
            node = await _node(client, headers, "Recorded field case")
            node_id = node["id"]
            configured = await client.put(
                "/api/v1/transcription/settings",
                headers=headers,
                json={
                    "mode": "local",
                    "model_id": None,
                    "provider_connection_id": None,
                    "expected_version": 0,
                },
            )
            assert configured.status_code == 200, configured.text
            audio = io.BytesIO()
            with wave.open(audio, "wb") as writer:
                writer.setnchannels(1)
                writer.setsampwidth(2)
                writer.setframerate(16_000)
                writer.writeframes(b"\x00\x00" * 160)
            media_id = await _upload(client, headers, audio.getvalue(), "audio/wav")
            attached = await client.post(
                f"/api/v1/nodes/{node_id}/evidence",
                headers=headers,
                json={
                    "expected_version": 1,
                    "media_asset_id": media_id,
                    "client_operation_id": str(uuid.uuid7()),
                },
            )
            assert attached.status_code == 200, attached.text
            observation_id = attached.json()["observations"][0]["id"]
            assert attached.json()["observations"][0]["kind"] == "audio"
            remove_path = (
                f"/api/v1/nodes/{node_id}/evidence/{observation_id}/media/{media_id}/remove"
            )
            active = await client.post(
                remove_path,
                headers=headers,
                params={"expected_version": 2, "operation_id": str(uuid.uuid7())},
            )
            assert active.status_code == 409
            async with app.state.session_factory() as session:
                job = await session.scalar(
                    select(TranscriptionJob).where(
                        TranscriptionJob.workspace_id == workspace_id,
                        TranscriptionJob.observation_id == uuid.UUID(observation_id),
                    )
                )
                assert job is not None and job.state == "queued"
                job.state = "succeeded"
                job.transcript_text = "The recorded toolbox is on the shelf."
                await _persist_transcript_field(session, job, job.transcript_text)
                await session.commit()
            with_transcript = await client.get(f"/api/v1/nodes/{node_id}")
            assert with_transcript.status_code == 200, with_transcript.text
            assert with_transcript.json()["version"] == 3
            assert any(
                value["field_key"] == "transcription"
                and value["value"] == "The recorded toolbox is on the shelf."
                for value in with_transcript.json()["field_values"]
            )
            removed = await client.post(
                remove_path,
                headers=headers,
                params={"expected_version": 3, "operation_id": str(uuid.uuid7())},
            )
            assert removed.status_code == 200, removed.text
            assert removed.json()["version"] == 4
            assert not any(
                value["field_key"] == "transcription" for value in removed.json()["field_values"]
            )
            assert removed.json()["transcript_history"] == [
                {
                    **with_transcript.json()["transcript_history"][0],
                    "review_state": "superseded",
                    "is_current": False,
                }
            ]
            async with app.state.session_factory() as session:
                job = await session.get(TranscriptionJob, job.id)
                assert job is not None and job.state == "succeeded"

            deleted = await client.post(
                f"/api/v1/nodes/{node_id}/tombstone",
                headers=headers,
                params={"expected_version": 4},
            )
            assert deleted.status_code == 200, deleted.text
            listing = await client.get("/api/v1/nodes/deleted")
            assert listing.status_code == 200, listing.text
            assert listing.json()["items"] == [
                {
                    "node_id": node_id,
                    "display_name": "Recorded field case",
                    "version": deleted.json()["deletion_version"],
                    "deleted_at": deleted.json()["deleted_at"],
                    "purge_after": deleted.json()["purge_after"],
                }
            ]
            restored = await client.post(
                f"/api/v1/nodes/{node_id}/restore-deleted",
                headers=headers,
                params={"expected_version": deleted.json()["deletion_version"]},
            )
            assert restored.status_code == 200, restored.text
            assert (await client.get("/api/v1/nodes/deleted")).json()["items"] == []
