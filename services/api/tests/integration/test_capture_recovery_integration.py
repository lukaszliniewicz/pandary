from __future__ import annotations

import asyncio
import hashlib
import os
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select

from pandary.config import Settings
from pandary.db.models import CaptureRecoveryReceipt, IngestionBatch, IngestionEntry, UploadSession
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


@pytest.mark.asyncio
async def test_capture_recovery_exact_media_replay_and_isolation(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        secret_key=SecretStr("capture-recovery-integration-secret"),
        media_root=tmp_path,
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            bootstrap = await client.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "capture-recovery@example.test",
                    "password": "a long capture recovery password",
                    "workspace_name": "Recovery target",
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
            target_workspace_id = bootstrap.json()["workspace"]["id"]

            location_response = await client.post(
                "/api/v1/ingestion-batches",
                headers=headers,
                json={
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
                            "node_kind_key": "item",
                            "provisional_name": "Recovery destination",
                        }
                    ],
                },
            )
            assert location_response.status_code == 201, location_response.text
            destination_node_id = location_response.json()["entries"][0]["node_id"]

            concurrent_batch_id = uuid.uuid7()
            concurrent_operation_id = uuid.uuid7()
            concurrent_entry_id = uuid.uuid7()
            concurrent_client_entry_id = uuid.uuid7()
            concurrent_node_id = uuid.uuid7()
            concurrent_observation_id = uuid.uuid7()
            concurrent_payloads = [
                {
                    "source_workspace_id": str(uuid.uuid7()),
                    "source_capture_id": str(uuid.uuid7()),
                    "manifest_digest": "F" * 64,
                    "target_batch_id": str(concurrent_batch_id),
                    "target_client_operation_id": str(concurrent_operation_id),
                    "target_entry_id": str(concurrent_entry_id),
                    "target_client_entry_id": str(concurrent_client_entry_id),
                    "target_node_id": str(concurrent_node_id),
                    "target_observation_id": str(concurrent_observation_id),
                    "destination_node_id": destination_node_id,
                    "kind": "note",
                },
                {
                    "source_workspace_id": str(uuid.uuid7()),
                    "source_capture_id": str(uuid.uuid7()),
                    "manifest_digest": "F" * 64,
                    "target_batch_id": str(concurrent_batch_id),
                    "target_client_operation_id": str(concurrent_operation_id),
                    "target_entry_id": str(concurrent_entry_id),
                    "target_client_entry_id": str(concurrent_client_entry_id),
                    "target_node_id": str(concurrent_node_id),
                    "target_observation_id": str(concurrent_observation_id),
                    "destination_node_id": destination_node_id,
                    "kind": "note",
                },
            ]
            concurrent_responses = await asyncio.gather(
                *(
                    client.post(
                        "/api/v1/capture-recoveries",
                        headers=headers,
                        json=payload,
                    )
                    for payload in concurrent_payloads
                )
            )
            assert sorted(response.status_code for response in concurrent_responses) == [201, 409]
            concurrent_winner = next(
                response for response in concurrent_responses if response.status_code == 201
            )
            assert concurrent_winner.json()["state"] == "completed"
            async with app.state.session_factory() as verification_session:
                receipt_count = await verification_session.scalar(
                    select(func.count())
                    .select_from(CaptureRecoveryReceipt)
                    .where(
                        CaptureRecoveryReceipt.workspace_id == uuid.UUID(target_workspace_id),
                        CaptureRecoveryReceipt.target_batch_id == concurrent_batch_id,
                        CaptureRecoveryReceipt.target_entry_id == concurrent_entry_id,
                    )
                )
                batch_count = await verification_session.scalar(
                    select(func.count())
                    .select_from(IngestionBatch)
                    .where(
                        IngestionBatch.workspace_id == uuid.UUID(target_workspace_id),
                        IngestionBatch.id == concurrent_batch_id,
                    )
                )
                entry_count = await verification_session.scalar(
                    select(func.count())
                    .select_from(IngestionEntry)
                    .where(
                        IngestionEntry.workspace_id == uuid.UUID(target_workspace_id),
                        IngestionEntry.id == concurrent_entry_id,
                    )
                )
            assert (receipt_count, batch_count, entry_count) == (1, 1, 1)

            reused_batch_id = uuid.uuid7()
            reused_operation_id = uuid.uuid7()
            reused_entry_id = uuid.uuid7()
            reused_client_entry_id = uuid.uuid7()
            reused_node_id = uuid.uuid7()
            reused_observation_id = uuid.uuid7()
            precreated = await client.post(
                "/api/v1/ingestion-batches",
                headers=headers,
                json={
                    "id": str(reused_batch_id),
                    "client_operation_id": str(reused_operation_id),
                    "mode": "loose_item",
                    "entries": [
                        {
                            "id": str(reused_entry_id),
                            "client_entry_id": str(reused_client_entry_id),
                            "node_id": str(reused_node_id),
                            "observation_id": str(reused_observation_id),
                            "kind": "note",
                            "node_kind_key": "item",
                        }
                    ],
                },
            )
            assert precreated.status_code == 201, precreated.text
            reused_target = await client.post(
                "/api/v1/capture-recoveries",
                headers=headers,
                json={
                    "source_workspace_id": str(uuid.uuid7()),
                    "source_capture_id": str(uuid.uuid7()),
                    "manifest_digest": "E" * 64,
                    "target_batch_id": str(reused_batch_id),
                    "target_client_operation_id": str(reused_operation_id),
                    "target_entry_id": str(reused_entry_id),
                    "target_client_entry_id": str(reused_client_entry_id),
                    "target_node_id": str(reused_node_id),
                    "target_observation_id": str(reused_observation_id),
                    "destination_node_id": destination_node_id,
                    "kind": "note",
                },
            )
            assert reused_target.status_code == 409, reused_target.text

            expected_bytes = bytes([255, 216, 255]) + b"expected-original" * 20
            extra_bytes = bytes([255, 216, 255]) + b"unrelated-original" * 20
            expected_upload_id = uuid.uuid7()
            expected_manifest = {
                "client_upload_id": str(expected_upload_id),
                "expected_sha256": hashlib.sha256(expected_bytes).hexdigest(),
                "expected_size": len(expected_bytes),
                "mime_type": "image/jpeg",
            }
            dedupe_conflict_bytes = bytes([255, 216, 255]) + b"same-sha-existing-asset" * 20
            dedupe_conflict_sha = hashlib.sha256(dedupe_conflict_bytes).hexdigest()
            existing_asset_upload = await client.post(
                "/api/v1/media/uploads",
                headers=headers,
                json={
                    "client_upload_id": str(uuid.uuid7()),
                    "expected_sha256": dedupe_conflict_sha,
                    "expected_size": len(dedupe_conflict_bytes),
                    "mime_type": "image/jpeg",
                },
            )
            assert existing_asset_upload.status_code == 201, existing_asset_upload.text
            existing_asset_committed = await client.put(
                f"/api/v1/media/uploads/{existing_asset_upload.json()['id']}",
                headers=headers,
                content=dedupe_conflict_bytes,
            )
            assert existing_asset_committed.status_code == 200, existing_asset_committed.text
            dedupe_conflict_upload_id = uuid.uuid7()
            dedupe_conflict_recovery = await client.post(
                "/api/v1/capture-recoveries",
                headers=headers,
                json={
                    "source_workspace_id": str(uuid.uuid7()),
                    "source_capture_id": str(uuid.uuid7()),
                    "manifest_digest": "9" * 64,
                    "destination_node_id": destination_node_id,
                    "kind": "photo",
                    "media": [
                        {
                            "client_upload_id": str(dedupe_conflict_upload_id),
                            "expected_sha256": dedupe_conflict_sha,
                            "expected_size": len(dedupe_conflict_bytes) + 1,
                            "mime_type": "image/heic",
                        }
                    ],
                },
            )
            assert dedupe_conflict_recovery.status_code == 201, dedupe_conflict_recovery.text
            dedupe_conflict_upload = await client.post(
                "/api/v1/media/uploads",
                headers=headers,
                json={
                    "client_upload_id": str(dedupe_conflict_upload_id),
                    "ingestion_entry_id": dedupe_conflict_recovery.json()["target_entry_id"],
                    "expected_sha256": dedupe_conflict_sha,
                    "expected_size": len(dedupe_conflict_bytes) + 1,
                    "mime_type": "image/heic",
                },
            )
            assert dedupe_conflict_upload.status_code == 409, dedupe_conflict_upload.text
            async with app.state.session_factory() as verification_session:
                dedupe_conflict_upload_count = await verification_session.scalar(
                    select(func.count())
                    .select_from(UploadSession)
                    .where(
                        UploadSession.workspace_id == uuid.UUID(target_workspace_id),
                        UploadSession.client_upload_id == dedupe_conflict_upload_id,
                    )
                )
            assert dedupe_conflict_upload_count == 0
            race_bytes = b"%PDF-1.7\nrecovery-race" * 20
            race_sha = hashlib.sha256(race_bytes).hexdigest()
            race_recovery_upload_id = uuid.uuid7()
            race_recovery_payload = {
                "source_workspace_id": str(uuid.uuid7()),
                "source_capture_id": str(uuid.uuid7()),
                "manifest_digest": "8" * 64,
                "destination_node_id": destination_node_id,
                "kind": "import",
                "media": [
                    {
                        "client_upload_id": str(race_recovery_upload_id),
                        "expected_sha256": race_sha,
                        "expected_size": len(race_bytes),
                        "mime_type": "application/pdf",
                    }
                ],
            }
            race_recovery = await client.post(
                "/api/v1/capture-recoveries",
                headers=headers,
                json=race_recovery_payload,
            )
            assert race_recovery.status_code == 201, race_recovery.text
            pending_race_upload = await client.post(
                "/api/v1/media/uploads",
                headers=headers,
                json={
                    "client_upload_id": str(race_recovery_upload_id),
                    "ingestion_entry_id": race_recovery.json()["target_entry_id"],
                    "expected_sha256": race_sha,
                    "expected_size": len(race_bytes),
                    "mime_type": "application/pdf",
                },
            )
            assert pending_race_upload.status_code == 201, pending_race_upload.text
            ordinary_conflict_upload = await client.post(
                "/api/v1/media/uploads",
                headers=headers,
                json={
                    "client_upload_id": str(uuid.uuid7()),
                    "expected_sha256": race_sha,
                    "expected_size": len(race_bytes),
                    "mime_type": "text/plain",
                },
            )
            assert ordinary_conflict_upload.status_code == 201, ordinary_conflict_upload.text
            ordinary_conflict_commit = await client.put(
                f"/api/v1/media/uploads/{ordinary_conflict_upload.json()['id']}",
                headers=headers,
                content=race_bytes,
            )
            assert ordinary_conflict_commit.status_code == 200, ordinary_conflict_commit.text
            race_commit = await client.put(
                f"/api/v1/media/uploads/{pending_race_upload.json()['id']}",
                headers=headers,
                content=race_bytes,
            )
            assert race_commit.status_code == 409, race_commit.text
            race_retry = await client.put(
                f"/api/v1/media/uploads/{pending_race_upload.json()['id']}",
                headers=headers,
                content=race_bytes,
            )
            assert race_retry.status_code == 409, race_retry.text
            race_post_retry = await client.post(
                "/api/v1/media/uploads",
                headers=headers,
                json={
                    "client_upload_id": str(race_recovery_upload_id),
                    "ingestion_entry_id": race_recovery.json()["target_entry_id"],
                    "expected_sha256": race_sha,
                    "expected_size": len(race_bytes),
                    "mime_type": "application/pdf",
                },
            )
            assert race_post_retry.status_code == 409, race_post_retry.text
            async with app.state.session_factory() as verification_session:
                race_upload_row = await verification_session.scalar(
                    select(UploadSession).where(
                        UploadSession.workspace_id == uuid.UUID(target_workspace_id),
                        UploadSession.client_upload_id == race_recovery_upload_id,
                    )
                )
            assert race_upload_row is not None
            assert race_upload_row.status == "pending"
            assert race_upload_row.media_asset_id is None
            recovery_payload = {
                "source_workspace_id": str(uuid.uuid7()),
                "source_capture_id": str(uuid.uuid7()),
                "manifest_digest": "A" * 64,
                "destination_node_id": destination_node_id,
                "kind": "photo",
                "quantity": 3,
                "media": [expected_manifest],
            }
            created = await client.post(
                "/api/v1/capture-recoveries",
                headers=headers,
                json=recovery_payload,
            )
            assert created.status_code == 201, created.text
            receipt = created.json()
            assert receipt["state"] == "accepted"
            assert receipt["expected_media_count"] == 1
            assert receipt["media"] == [expected_manifest]

            replay = await client.post(
                "/api/v1/capture-recoveries",
                headers=headers,
                json={
                    **recovery_payload,
                    "target_batch_id": str(uuid.uuid7()),
                    "target_entry_id": str(uuid.uuid7()),
                    "target_node_id": str(uuid.uuid7()),
                    "target_observation_id": str(uuid.uuid7()),
                },
            )
            assert replay.status_code == 200, replay.text
            assert replay.json()["id"] == receipt["id"]
            changed_expectations = {
                **recovery_payload,
                "media": [{**expected_manifest, "expected_size": len(expected_bytes) + 1}],
            }
            changed_expectation_conflict = await client.post(
                "/api/v1/capture-recoveries",
                headers=headers,
                json=changed_expectations,
            )
            assert changed_expectation_conflict.status_code == 409, (
                changed_expectation_conflict.text
            )
            conflict = await client.post(
                "/api/v1/capture-recoveries",
                headers=headers,
                json={**recovery_payload, "manifest_digest": "B" * 64},
            )
            assert conflict.status_code == 409, conflict.text

            extra_upload = await client.post(
                "/api/v1/media/uploads",
                headers=headers,
                json={
                    "client_upload_id": str(uuid.uuid7()),
                    "ingestion_entry_id": receipt["target_entry_id"],
                    "expected_sha256": hashlib.sha256(extra_bytes).hexdigest(),
                    "expected_size": len(extra_bytes),
                    "mime_type": "image/jpeg",
                },
            )
            assert extra_upload.status_code == 409, extra_upload.text
            not_complete = await client.post(
                f"/api/v1/capture-recoveries/{receipt['id']}/complete",
                headers=headers,
            )
            assert not_complete.status_code == 409, not_complete.text

            wrong_expected = await client.post(
                "/api/v1/media/uploads",
                headers=headers,
                json={
                    **expected_manifest,
                    "expected_sha256": "0" * 64,
                    "ingestion_entry_id": receipt["target_entry_id"],
                },
            )
            assert wrong_expected.status_code == 409, wrong_expected.text

            expected_upload = await client.post(
                "/api/v1/media/uploads",
                headers=headers,
                json={
                    **expected_manifest,
                    "ingestion_entry_id": receipt["target_entry_id"],
                },
            )
            assert expected_upload.status_code == 201, expected_upload.text
            expected_committed = await client.put(
                f"/api/v1/media/uploads/{expected_upload.json()['id']}",
                headers=headers,
                content=expected_bytes,
            )
            assert expected_committed.status_code == 200, expected_committed.text
            completed = await client.post(
                f"/api/v1/capture-recoveries/{receipt['id']}/complete",
                headers=headers,
            )
            assert completed.status_code == 200, completed.text
            assert completed.json()["state"] == "completed"
            assert completed.json()["attached_media_count"] == 1

            post_completion_extra = await client.post(
                "/api/v1/media/uploads",
                headers=headers,
                json={
                    "client_upload_id": str(uuid.uuid7()),
                    "ingestion_entry_id": receipt["target_entry_id"],
                    "expected_sha256": hashlib.sha256(extra_bytes).hexdigest(),
                    "expected_size": len(extra_bytes),
                    "mime_type": "image/jpeg",
                },
            )
            assert post_completion_extra.status_code == 201, post_completion_extra.text
            post_completion_committed = await client.put(
                f"/api/v1/media/uploads/{post_completion_extra.json()['id']}",
                headers=headers,
                content=extra_bytes,
            )
            assert post_completion_committed.status_code == 200, post_completion_committed.text
            completed_replay = await client.post(
                f"/api/v1/capture-recoveries/{receipt['id']}/complete",
                headers=headers,
            )
            assert completed_replay.status_code == 200

            note_only = await client.post(
                "/api/v1/capture-recoveries",
                headers=headers,
                json={
                    "source_workspace_id": str(uuid.uuid7()),
                    "source_capture_id": str(uuid.uuid7()),
                    "manifest_digest": "C" * 64,
                    "destination_node_id": destination_node_id,
                    "kind": "note",
                },
            )
            assert note_only.status_code == 201, note_only.text
            assert note_only.json()["state"] == "completed"

            same_workspace = await client.post(
                "/api/v1/capture-recoveries",
                headers=headers,
                json={
                    "source_workspace_id": target_workspace_id,
                    "source_capture_id": str(uuid.uuid7()),
                    "manifest_digest": "D" * 64,
                    "destination_node_id": destination_node_id,
                    "kind": "note",
                },
            )
            assert same_workspace.status_code == 422, same_workspace.text
