"""PostgreSQL acceptance for integration-authorized document capture."""

from __future__ import annotations

import hashlib
import io
import os
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from PIL import Image
from services.api.tests.integration.test_integration_credentials import (
    _bootstrap_browser,
    _issue,
    _reset,
    _settings,
)
from sqlalchemy import func, select

from pandary.db.models import (
    DocumentRevision,
    IdempotencyRecord,
    IngestionBatch,
    IngestionEntry,
    MediaAsset,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    ProcessingRun,
    UploadSession,
)
from pandary.documents.service import source_digest, source_manifest_for_node
from pandary.main import create_app
from pandary.media.storage import safe_media_path

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
DISPOSABLE_DATABASE = os.environ.get("PANDARY_DISPOSABLE_DATABASE") == "yes"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None or not DISPOSABLE_DATABASE,
        reason="a marked disposable PANDARY_TEST_DATABASE_URL is required",
    ),
]


def _tiny_jpeg() -> bytes:
    output = io.BytesIO()
    Image.new("RGB", (1, 1), (30, 90, 150)).save(output, format="JPEG")
    return output.getvalue()


def _capture_payload(
    *,
    intent: str,
    batch_id: uuid.UUID | None = None,
    operation_id: uuid.UUID | None = None,
    entry_id: uuid.UUID | None = None,
    client_entry_id: uuid.UUID | None = None,
    node_id: uuid.UUID | None = None,
    observation_id: uuid.UUID | None = None,
    expected_upload_count: int = 0,
    revision_id: uuid.UUID | None = None,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": str(batch_id or uuid.uuid7()),
        "client_operation_id": str(operation_id or uuid.uuid7()),
        "mode": "loose_item",
        "processing_intent": intent,
        "entries": [
            {
                "id": str(entry_id or uuid.uuid7()),
                "client_entry_id": str(client_entry_id or uuid.uuid7()),
                "node_id": str(node_id or uuid.uuid7()),
                "observation_id": str(observation_id or uuid.uuid7()),
                "kind": "photo",
                "node_kind_key": "item",
                "provisional_name": "Integration capture evidence",
                "note": "Captured through a scoped integration.",
                "expected_upload_count": expected_upload_count,
            }
        ],
    }
    if revision_id is not None:
        payload["processing_profile_revision_id"] = str(revision_id)
    return payload


async def _persist_document_read_fixture(
    app: Any,
    *,
    workspace_id: uuid.UUID,
    account_id: uuid.UUID,
    node_id: uuid.UUID,
    observation_id: uuid.UUID,
    media_id: uuid.UUID,
    media_sha256: str,
) -> uuid.UUID:
    revision_id = uuid.uuid7()
    async with app.state.session_factory() as session:
        source_manifest = await source_manifest_for_node(session, workspace_id, node_id)
        assert len(source_manifest) == 1
        page_id = str(source_manifest[0]["page_id"])
        session.add(
            DocumentRevision(
                id=revision_id,
                workspace_id=workspace_id,
                node_id=node_id,
                supersedes_id=None,
                stage_run_id=None,
                processing_run_id=None,
                created_by_account_id=account_id,
                source_kind="user",
                review_state="edited",
                is_current=True,
                completeness="complete",
                source_digest=source_digest(source_manifest),
                recipe="integration-document-read-fixture/v1",
                source_manifest=source_manifest,
                metadata_={},
                pages=[
                    {
                        "page_id": page_id,
                        "status": "readable",
                        "html": "<p>Scoped document read fixture</p>",
                        "markdown": "Scoped document read fixture",
                        "uncertainties": [],
                    }
                ],
                plain_text="Scoped document read fixture",
            )
        )
        await session.commit()
    return revision_id


@pytest.mark.asyncio
async def test_capture_scope_uploads_none_intent_and_reads_document_sources(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None and DISPOSABLE_DATABASE
    await _reset()
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)

    batch_id, operation_id = uuid.uuid7(), uuid.uuid7()
    entry_id, client_entry_id = uuid.uuid7(), uuid.uuid7()
    node_id, observation_id = uuid.uuid7(), uuid.uuid7()
    batch_idempotency_key = "document-capture-none-replay"
    upload_client_id = uuid.uuid7()
    media_bytes = _tiny_jpeg()
    media_sha256 = hashlib.sha256(media_bytes).hexdigest()
    upload_payload = {
        "client_upload_id": str(upload_client_id),
        "ingestion_entry_id": str(entry_id),
        "expected_sha256": media_sha256,
        "expected_size": len(media_bytes),
        "mime_type": "image/jpeg",
    }
    revoked_upload_client_id = uuid.uuid7()

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as browser,
        httpx.AsyncClient(transport=transport, base_url="http://test") as api,
    ):
        csrf = await _bootstrap_browser(browser)
        owner = (await browser.get("/api/v1/auth/me")).json()
        workspace_id = uuid.UUID(owner["workspace_id"])
        account_id = uuid.UUID(owner["account_id"])
        credential = await _issue(
            browser,
            csrf,
            name="Document capture integration",
            scopes=["catalogue:read", "capture:write"],
        )
        token = str(credential["access_token"])
        bearer = {"Authorization": f"Bearer {token}"}
        read_credential = await _issue(
            browser,
            csrf,
            name="Document source read only",
            scopes=["catalogue:read"],
        )
        read_bearer = {"Authorization": f"Bearer {read_credential['access_token']}"}

        other_workspace = await browser.post(
            "/api/v1/identity/workspaces",
            headers={"X-CSRF-Token": csrf},
            json={"name": "Other capture workspace", "slug": "other-capture-workspace"},
        )
        assert other_workspace.status_code == 201, other_workspace.text
        foreign_workspace_id = other_workspace.json()["id"]

        denied_workspace_batch = _capture_payload(
            intent="none",
            expected_upload_count=1,
        )
        mismatch_batch = await api.post(
            "/api/v1/ingestion-batches",
            headers={
                **bearer,
                "X-Pandary-Workspace-Id": foreign_workspace_id,
                "Idempotency-Key": "document-capture-wrong-workspace",
            },
            json=denied_workspace_batch,
        )
        assert mismatch_batch.status_code == 409, mismatch_batch.text
        assert mismatch_batch.json()["detail"]["code"] == "workspace_context_mismatch"
        mismatch_upload = await api.post(
            "/api/v1/media/uploads",
            headers={**bearer, "X-Pandary-Workspace-Id": foreign_workspace_id},
            json=upload_payload,
        )
        assert mismatch_upload.status_code == 409, mismatch_upload.text

        async with app.state.session_factory() as session:
            assert (
                await session.get(IngestionBatch, uuid.UUID(denied_workspace_batch["id"])) is None
            )
            assert (
                await session.get(
                    Observation,
                    uuid.UUID(denied_workspace_batch["entries"][0]["observation_id"]),
                )
                is None
            )
            assert (
                await session.scalar(
                    select(UploadSession.id).where(
                        UploadSession.workspace_id == workspace_id,
                        UploadSession.client_upload_id == upload_client_id,
                    )
                )
                is None
            )
            assert (
                await session.scalar(
                    select(IdempotencyRecord.id).where(
                        IdempotencyRecord.workspace_id == workspace_id,
                        IdempotencyRecord.idempotency_key == "document-capture-wrong-workspace",
                    )
                )
                is None
            )

        batch_payload = _capture_payload(
            intent="none",
            batch_id=batch_id,
            operation_id=operation_id,
            entry_id=entry_id,
            client_entry_id=client_entry_id,
            node_id=node_id,
            observation_id=observation_id,
            expected_upload_count=1,
        )
        accepted = await api.post(
            "/api/v1/ingestion-batches",
            headers={**bearer, "Idempotency-Key": batch_idempotency_key},
            json=batch_payload,
        )
        assert accepted.status_code == 201, accepted.text
        assert accepted.json()["id"] == str(batch_id)

        prepared = await api.post("/api/v1/media/uploads", headers=bearer, json=upload_payload)
        assert prepared.status_code == 201, prepared.text
        upload_id = uuid.UUID(prepared.json()["id"])
        assert prepared.json()["status"] == "pending"
        status_before_put = await api.get(f"/api/v1/media/uploads/{upload_id}", headers=bearer)
        assert status_before_put.status_code == 200, status_before_put.text
        assert status_before_put.json()["status"] == "pending"

        committed = await api.put(
            f"/api/v1/media/uploads/{upload_id}",
            headers={**bearer, "Content-Type": "application/octet-stream"},
            content=media_bytes,
        )
        assert committed.status_code == 200, committed.text
        assert committed.json()["status"] == "committed"
        assert committed.json()["media"]["sha256"] == media_sha256
        media_id = uuid.UUID(committed.json()["media"]["id"])

        batch_status = await api.get(f"/api/v1/ingestion-batches/{batch_id}", headers=bearer)
        assert batch_status.status_code == 200, batch_status.text
        assert batch_status.json()["entries"][0]["observation_id"] == str(observation_id)
        assert batch_status.json()["processing_profile_revision_id"] is None

        original = await api.get(f"/api/v1/media/assets/{media_id}", headers=read_bearer)
        assert original.status_code == 200, original.text
        assert original.content == media_bytes

        revision_id = await _persist_document_read_fixture(
            app,
            workspace_id=workspace_id,
            account_id=account_id,
            node_id=node_id,
            observation_id=observation_id,
            media_id=media_id,
            media_sha256=media_sha256,
        )
        history = await api.get(f"/api/v1/nodes/{node_id}/document-revisions", headers=read_bearer)
        assert history.status_code == 200, history.text
        assert history.json()["current"]["id"] == str(revision_id)
        assert history.json()["current"]["source_manifest"][0]["media_asset_id"] == str(media_id)
        revision = await api.get(
            f"/api/v1/nodes/{node_id}/document-revisions/{revision_id}", headers=read_bearer
        )
        assert revision.status_code == 200, revision.text
        assert revision.json()["pages"][0]["html"] == "<p>Scoped document read fixture</p>"
        exported = await api.get(
            f"/api/v1/nodes/{node_id}/document-revisions/{revision_id}/export",
            headers=read_bearer,
            params={"format": "markdown"},
        )
        assert exported.status_code == 200, exported.text
        assert exported.text == "Scoped document read fixture"

        replay = await api.post(
            "/api/v1/ingestion-batches",
            headers={**bearer, "Idempotency-Key": batch_idempotency_key},
            json=batch_payload,
        )
        assert replay.status_code == 201, replay.text
        assert replay.json() == accepted.json()

        async with app.state.session_factory() as session:
            stored_batch = await session.get(IngestionBatch, batch_id)
            stored_entry = await session.get(IngestionEntry, entry_id)
            stored_observation = await session.get(Observation, observation_id)
            stored_media = await session.get(MediaAsset, media_id)
            stored_upload = await session.get(UploadSession, upload_id)
            idempotency = await session.scalar(
                select(IdempotencyRecord).where(
                    IdempotencyRecord.workspace_id == workspace_id,
                    IdempotencyRecord.scope_key == "workspace:ingestion-batch",
                    IdempotencyRecord.idempotency_key == batch_idempotency_key,
                )
            )
            attached = list(
                (
                    await session.scalars(
                        select(ObservationMedia).where(
                            ObservationMedia.workspace_id == workspace_id,
                            ObservationMedia.observation_id == observation_id,
                        )
                    )
                ).all()
            )
            origin = await session.get(ObservationNodeLink, (observation_id, node_id))
            assert stored_batch is not None and stored_batch.device_id is None
            assert stored_batch.manifest["processing_intent"] == "none"
            assert stored_entry is not None and stored_entry.observation_id == observation_id
            assert stored_observation is not None and stored_observation.device_id is None
            assert stored_media is not None
            assert stored_media.workspace_id == workspace_id
            assert stored_media.sha256 == media_sha256
            assert stored_media.byte_size == len(media_bytes)
            assert stored_media.status == "available"
            assert safe_media_path(tmp_path, stored_media.storage_key).read_bytes() == media_bytes
            assert stored_upload is not None and stored_upload.status == "committed"
            assert [item.media_asset_id for item in attached] == [media_id]
            assert origin is not None
            assert idempotency is not None and idempotency.resource_id == batch_id
            assert idempotency.state == "completed"
            assert (
                await session.scalar(
                    select(func.count(IngestionBatch.id)).where(
                        IngestionBatch.workspace_id == workspace_id,
                        IngestionBatch.client_operation_id == operation_id,
                    )
                )
                == 1
            )
            assert (
                await session.scalar(
                    select(func.count(Observation.id)).where(
                        Observation.workspace_id == workspace_id,
                        Observation.id == observation_id,
                    )
                )
                == 1
            )
            assert (
                await session.scalar(
                    select(func.count(MediaAsset.id)).where(
                        MediaAsset.workspace_id == workspace_id,
                        MediaAsset.sha256 == media_sha256,
                    )
                )
                == 1
            )
            assert (
                await session.scalar(
                    select(func.count(ProcessingRun.id)).where(
                        ProcessingRun.workspace_id == workspace_id,
                        ProcessingRun.observation_id == observation_id,
                    )
                )
                == 0
            )

        wrong_workspace_read = await api.get(
            f"/api/v1/nodes/{node_id}/document-revisions",
            headers={**read_bearer, "X-Pandary-Workspace-Id": foreign_workspace_id},
        )
        assert wrong_workspace_read.status_code == 409, wrong_workspace_read.text

        revoked = await browser.post(
            f"/api/v1/integrations/{credential['credential']['id']}/revoke",
            headers={"X-CSRF-Token": csrf},
        )
        assert revoked.status_code == 204, revoked.text
        assert (
            await api.get(f"/api/v1/media/uploads/{upload_id}", headers=bearer)
        ).status_code == 401
        assert (
            await api.get(f"/api/v1/nodes/{node_id}/document-revisions", headers=bearer)
        ).status_code == 401
        rejected_after_revoke = await api.post(
            "/api/v1/media/uploads",
            headers=bearer,
            json={**upload_payload, "client_upload_id": str(revoked_upload_client_id)},
        )
        assert rejected_after_revoke.status_code == 401
        async with app.state.session_factory() as session:
            assert (
                await session.scalar(
                    select(UploadSession.id).where(
                        UploadSession.client_upload_id == revoked_upload_client_id
                    )
                )
                is None
            )


@pytest.mark.asyncio
async def test_capture_only_token_cannot_implicitly_schedule_processing(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None and DISPOSABLE_DATABASE
    await _reset()
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)

    requests = [
        (
            "default",
            _capture_payload(intent="default"),
            "document-capture-default-without-processing",
        ),
        (
            "pinned",
            _capture_payload(intent="pinned", revision_id=uuid.uuid7()),
            "document-capture-pinned-without-processing",
        ),
    ]
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as browser,
        httpx.AsyncClient(transport=transport, base_url="http://test") as api,
    ):
        csrf = await _bootstrap_browser(browser)
        credential = await _issue(
            browser,
            csrf,
            name="Capture only processing guard",
            scopes=["catalogue:read", "capture:write"],
        )
        bearer = {"Authorization": f"Bearer {credential['access_token']}"}

        for _intent, payload, key in requests:
            denied = await api.post(
                "/api/v1/ingestion-batches",
                headers={**bearer, "Idempotency-Key": key},
                json=payload,
            )
            assert denied.status_code == 403, denied.text
            assert denied.json()["detail"]["code"] == "integration_scope_required"

        async with app.state.session_factory() as session:
            for _intent, payload, key in requests:
                assert (
                    await session.scalar(
                        select(IdempotencyRecord.id).where(
                            IdempotencyRecord.idempotency_key == key,
                            IdempotencyRecord.scope_key == "workspace:ingestion-batch",
                        )
                    )
                    is None
                )
                assert await session.get(IngestionBatch, uuid.UUID(payload["id"])) is None
                assert (
                    await session.get(
                        Observation,
                        uuid.UUID(payload["entries"][0]["observation_id"]),
                    )
                    is None
                )
                assert (
                    await session.get(
                        IngestionEntry,
                        uuid.UUID(payload["entries"][0]["id"]),
                    )
                    is None
                )


@pytest.mark.asyncio
async def test_read_only_integration_token_cannot_prepare_upload(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None and DISPOSABLE_DATABASE
    await _reset()
    app = create_app(_settings(tmp_path))
    transport = httpx.ASGITransport(app=app)
    media_bytes = _tiny_jpeg()
    client_upload_id = uuid.uuid7()
    upload_payload = {
        "client_upload_id": str(client_upload_id),
        "expected_sha256": hashlib.sha256(media_bytes).hexdigest(),
        "expected_size": len(media_bytes),
        "mime_type": "image/jpeg",
    }

    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=transport, base_url="http://test") as browser,
        httpx.AsyncClient(transport=transport, base_url="http://test") as api,
    ):
        csrf = await _bootstrap_browser(browser)
        credential = await _issue(browser, csrf, name="Document capture read-only")
        bearer = {"Authorization": f"Bearer {credential['access_token']}"}

        read = await api.get("/api/v1/catalogue", headers=bearer)
        assert read.status_code == 200, read.text
        denied = await api.post("/api/v1/media/uploads", headers=bearer, json=upload_payload)
        assert denied.status_code == 403, denied.text
        assert denied.json()["detail"]["code"] == "integration_scope_required"

        async with app.state.session_factory() as session:
            assert (
                await session.scalar(
                    select(UploadSession.id).where(
                        UploadSession.client_upload_id == client_upload_id
                    )
                )
                is None
            )
            assert (
                await session.scalar(
                    select(MediaAsset.id).where(
                        MediaAsset.sha256 == hashlib.sha256(media_bytes).hexdigest()
                    )
                )
                is None
            )
