from __future__ import annotations

import asyncio
import hashlib
import os
import uuid
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import cast

import httpx
import pytest
from PIL import Image
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    CatalogueDocument,
    ChangeEvent,
    MediaAsset,
    Node,
    NodeLineageEvent,
    NodeLineageMember,
    ObservationMedia,
    OutboxEvent,
)
from pandary.main import create_app
from pandary.media import derivatives as derivative_module
from pandary.media.storage import safe_media_path
from pandary.worker import _handle_event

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


@pytest.mark.asyncio
async def test_node_detail_explains_accepted_crop_delivery_states(tmp_path: Path) -> None:
    """The NodeDetail projection never guesses readiness from incomplete lineage."""

    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("crop-status-integration-secret"),
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "crop-status@example.test",
                        "password": "a long crop status testing password",
                        "workspace_name": "Workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
                source_node_id = uuid.uuid7()
                source_observation_id = uuid.uuid7()
                ingestion = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json={
                        "client_operation_id": str(uuid.uuid7()),
                        "mode": "manual",
                        "entries": [
                            {
                                "id": str(uuid.uuid7()),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(source_node_id),
                                "observation_id": str(source_observation_id),
                                "kind": "note",
                                "provisional_name": "Source evidence",
                            }
                        ],
                    },
                )
                assert ingestion.status_code == 201, ingestion.text

                source_path = tmp_path / "status-source.png"
                Image.new("RGB", (16, 10), "purple").save(source_path, format="PNG")
                source_bytes = source_path.read_bytes()
                upload = await client.post(
                    "/api/v1/media/uploads",
                    headers=headers,
                    json={
                        "client_upload_id": str(uuid.uuid7()),
                        "expected_sha256": hashlib.sha256(source_bytes).hexdigest(),
                        "expected_size": len(source_bytes),
                        "mime_type": "image/png",
                    },
                )
                assert upload.status_code == 201, upload.text
                upload_commit = await client.put(
                    upload.json()["upload_url"],
                    headers={**headers, "Content-Length": str(len(source_bytes))},
                    content=source_bytes,
                )
                assert upload_commit.status_code == 200, upload_commit.text
                source_media_id = uuid.UUID(upload_commit.json()["media"]["id"])
                async with app.state.session_factory() as session:
                    session.add(
                        ObservationMedia(
                            workspace_id=workspace_id,
                            observation_id=source_observation_id,
                            media_asset_id=source_media_id,
                            role="original",
                            position=0,
                        )
                    )
                    await session.commit()

                result_ids = {
                    name: uuid.uuid7()
                    for name in (
                        "pending",
                        "ready",
                        "inactive",
                        "dead_letter",
                        "terminal",
                        "malformed",
                        "missing_outbox",
                        "plain_no_crop",
                        "invalid_snapshot",
                        "ambiguous",
                    )
                }
                crop = {
                    "source_media_id": str(source_media_id),
                    "coordinate_space": "normalized_orientation_v1",
                    "rect": {"x": 0, "y": 0, "width": "0.5", "height": 1},
                }
                split = await client.post(
                    f"/api/v1/nodes/{source_node_id}/split",
                    headers=headers,
                    json={
                        "expected_version": 1,
                        "parts": [
                            {
                                "id": str(result_id),
                                "provisional_name": name,
                                **({"crop": crop} if name != "plain_no_crop" else {}),
                            }
                            for name, result_id in result_ids.items()
                        ],
                    },
                )
                assert split.status_code == 200, split.text
                lineage_event_id = uuid.UUID(split.json()["event_id"])

                async with app.state.session_factory() as session:
                    crop_events = list(
                        (
                            await session.scalars(
                                select(OutboxEvent).where(
                                    OutboxEvent.workspace_id == workspace_id,
                                    OutboxEvent.topic == "media.derive_crop",
                                )
                            )
                        ).all()
                    )
                    assert len(crop_events) == len(result_ids) - 1
                    event_by_result = {
                        uuid.UUID(str(event.payload["result_node_id"])): event
                        for event in crop_events
                    }
                    dead_letter = event_by_result[result_ids["dead_letter"]]
                    dead_letter.state = "dead_letter"
                    dead_letter.attempts = 10
                    dead_letter.retry_generation = 2
                    dead_letter.last_error_code = "crop_source_unavailable"
                    dead_letter.last_error = "This detail must not reach NodeDetail."

                    terminal = await session.get(Node, result_ids["terminal"])
                    assert terminal is not None
                    terminal.archived_at = datetime.now(UTC)
                    terminal.record_state = "archived"

                    lineage_event = await session.get(NodeLineageEvent, lineage_event_id)
                    assert lineage_event is not None
                    malformed_conditions = dict(lineage_event.detail["crop_apply_conditions"])
                    malformed_conditions[str(result_ids["malformed"])] = {
                        "expected_result_version": 0,
                        "expected_representative_media_id": None,
                    }
                    lineage_event.detail = {
                        **lineage_event.detail,
                        "crop_apply_conditions": malformed_conditions,
                    }
                    invalid_snapshot_member = await session.scalar(
                        select(NodeLineageMember).where(
                            NodeLineageMember.workspace_id == workspace_id,
                            NodeLineageMember.event_id == lineage_event_id,
                            NodeLineageMember.node_id == result_ids["invalid_snapshot"],
                            NodeLineageMember.role == "result",
                        )
                    )
                    assert invalid_snapshot_member is not None
                    invalid_snapshot_member.snapshot = {"version": 2}
                    await session.delete(event_by_result[result_ids["missing_outbox"]])

                    source_node = await session.get(Node, source_node_id)
                    assert source_node is not None
                    malformed_history_id = uuid.uuid7()
                    ambiguous_history_id = uuid.uuid7()
                    session.add_all(
                        [
                            NodeLineageEvent(
                                id=malformed_history_id,
                                workspace_id=workspace_id,
                                operation_id=uuid.uuid7(),
                                event_type="split",
                                actor_account_id=source_node.created_by_account_id,
                                device_id=None,
                                occurred_at=datetime.now(UTC) + timedelta(seconds=1),
                                # This corrupt historical event has no way to
                                # identify a crop for this exact result, so it
                                # must not invent a fallback status.
                                detail={"crop_intents": "not-an-object"},
                            ),
                            NodeLineageMember(
                                workspace_id=workspace_id,
                                event_id=malformed_history_id,
                                node_id=result_ids["plain_no_crop"],
                                role="result",
                                position=0,
                                snapshot={"version": 1},
                            ),
                            NodeLineageEvent(
                                id=ambiguous_history_id,
                                workspace_id=workspace_id,
                                operation_id=uuid.uuid7(),
                                event_type="split",
                                actor_account_id=source_node.created_by_account_id,
                                device_id=None,
                                occurred_at=datetime.now(UTC) + timedelta(seconds=2),
                                detail={
                                    "crop_intents": {str(result_ids["ambiguous"]): crop},
                                    "crop_apply_conditions": {
                                        str(result_ids["ambiguous"]): {
                                            "expected_result_version": 1,
                                            "expected_representative_media_id": None,
                                        }
                                    },
                                },
                            ),
                            NodeLineageMember(
                                workspace_id=workspace_id,
                                event_id=ambiguous_history_id,
                                node_id=result_ids["ambiguous"],
                                role="result",
                                position=0,
                                # This second exact-key membership is malformed.
                                # It must still make the status ambiguous rather
                                # than being skipped in favour of the valid row.
                                snapshot={"version": 2},
                            ),
                        ]
                    )
                    await session.commit()

                async def crop_status(result_id: uuid.UUID) -> dict[str, object]:
                    detail = await client.get(f"/api/v1/nodes/{result_id}")
                    assert detail.status_code == 200, detail.text
                    status_payload = detail.json()["crop_derivative_status"]
                    assert isinstance(status_payload, dict)
                    return status_payload

                pending = await crop_status(result_ids["pending"])
                pending_event = event_by_result[result_ids["pending"]]
                assert pending == {
                    "state": "pending",
                    "lineage_event_id": str(lineage_event_id),
                    "source_media_id": str(source_media_id),
                    "derivative_media_id": None,
                    "active_representative": False,
                    "outbox_event_id": str(pending_event.id),
                    "outbox_state": "pending",
                    "attempts": 0,
                    "retry_generation": 0,
                    "next_attempt_at": pending["next_attempt_at"],
                    "failure_code": None,
                    "retryable": False,
                }
                assert isinstance(pending["next_attempt_at"], str)

                dead_letter_status = await crop_status(result_ids["dead_letter"])
                assert dead_letter_status["state"] == "fallback"
                assert dead_letter_status["outbox_state"] == "dead_letter"
                assert dead_letter_status["attempts"] == 10
                assert dead_letter_status["retry_generation"] == 2
                assert dead_letter_status["failure_code"] == "crop_source_unavailable"
                assert dead_letter_status["retryable"] is True
                assert "failure_detail" not in dead_letter_status

                terminal_status = await crop_status(result_ids["terminal"])
                assert terminal_status["state"] == "superseded"
                assert terminal_status["retryable"] is False

                malformed_status = await crop_status(result_ids["malformed"])
                assert malformed_status["state"] == "fallback"
                assert malformed_status["derivative_media_id"] is None

                missing_outbox_status = await crop_status(result_ids["missing_outbox"])
                assert missing_outbox_status["state"] == "fallback"
                assert missing_outbox_status["outbox_event_id"] is None
                assert missing_outbox_status["outbox_state"] is None

                no_crop_detail = await client.get(f"/api/v1/nodes/{result_ids['plain_no_crop']}")
                assert no_crop_detail.status_code == 200, no_crop_detail.text
                assert no_crop_detail.json()["crop_derivative_status"] is None

                invalid_snapshot_status = await crop_status(result_ids["invalid_snapshot"])
                assert invalid_snapshot_status["state"] == "fallback"
                assert invalid_snapshot_status["source_media_id"] is None

                ambiguous_status = await crop_status(result_ids["ambiguous"])
                assert ambiguous_status["state"] == "fallback"
                assert ambiguous_status["source_media_id"] is None

                async with app.state.session_factory() as session:
                    ready_event = await session.get(
                        OutboxEvent,
                        event_by_result[result_ids["ready"]].id,
                    )
                    assert ready_event is not None
                    await _handle_event(session, ready_event, runtime_settings=settings)
                    await session.commit()

                    inactive_event = await session.get(
                        OutboxEvent,
                        event_by_result[result_ids["inactive"]].id,
                    )
                    assert inactive_event is not None
                    await _handle_event(session, inactive_event, runtime_settings=settings)
                    await session.commit()

                ready_status = await crop_status(result_ids["ready"])
                assert ready_status["state"] == "ready"
                assert ready_status["derivative_media_id"] is not None
                assert ready_status["active_representative"] is True

                inactive_detail = await client.get(f"/api/v1/nodes/{result_ids['inactive']}")
                assert inactive_detail.status_code == 200, inactive_detail.text
                set_manual_cover = await client.put(
                    f"/api/v1/nodes/{result_ids['inactive']}/representative-media",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": inactive_detail.json()["version"],
                        "media_asset_id": str(source_media_id),
                    },
                )
                assert set_manual_cover.status_code == 200, set_manual_cover.text
                inactive_status = await crop_status(result_ids["inactive"])
                assert inactive_status["state"] == "ready"
                assert inactive_status["derivative_media_id"] == ready_status["derivative_media_id"]
                assert inactive_status["active_representative"] is False
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_pending_crop_null_clear_is_durable_and_blocks_representative_apply(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("pending-crop-clear-integration-secret"),
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "pending-crop-clear@example.test",
                        "password": "a long pending crop clear password",
                        "workspace_name": "Workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
                source_node_id = uuid.uuid7()
                source_observation_id = uuid.uuid7()
                ingestion = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json={
                        "client_operation_id": str(uuid.uuid7()),
                        "mode": "manual",
                        "entries": [
                            {
                                "id": str(uuid.uuid7()),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(source_node_id),
                                "observation_id": str(source_observation_id),
                                "kind": "note",
                                "provisional_name": "Crop source",
                            }
                        ],
                    },
                )
                assert ingestion.status_code == 201, ingestion.text

                source_path = tmp_path / "pending-crop-source.png"
                Image.new("RGB", (16, 10), "orange").save(source_path, format="PNG")
                source_bytes = source_path.read_bytes()
                upload = await client.post(
                    "/api/v1/media/uploads",
                    headers=headers,
                    json={
                        "client_upload_id": str(uuid.uuid7()),
                        "expected_sha256": hashlib.sha256(source_bytes).hexdigest(),
                        "expected_size": len(source_bytes),
                        "mime_type": "image/png",
                    },
                )
                assert upload.status_code == 201, upload.text
                upload_commit = await client.put(
                    upload.json()["upload_url"],
                    headers={**headers, "Content-Length": str(len(source_bytes))},
                    content=source_bytes,
                )
                assert upload_commit.status_code == 200, upload_commit.text
                source_media_id = uuid.UUID(upload_commit.json()["media"]["id"])
                async with app.state.session_factory() as session:
                    session.add(
                        ObservationMedia(
                            workspace_id=workspace_id,
                            observation_id=source_observation_id,
                            media_asset_id=source_media_id,
                            role="original",
                            position=0,
                        )
                    )
                    await session.commit()

                crop_result_id = uuid.uuid7()
                other_result_id = uuid.uuid7()
                split = await client.post(
                    f"/api/v1/nodes/{source_node_id}/split",
                    headers=headers,
                    json={
                        "expected_version": 1,
                        "parts": [
                            {
                                "id": str(crop_result_id),
                                "provisional_name": "Pending crop result",
                                "crop": {
                                    "source_media_id": str(source_media_id),
                                    "coordinate_space": "normalized_orientation_v1",
                                    "rect": {
                                        "x": 0,
                                        "y": 0,
                                        "width": "0.5",
                                        "height": 1,
                                    },
                                },
                            },
                            {
                                "id": str(other_result_id),
                                "provisional_name": "Other result",
                            },
                        ],
                    },
                )
                assert split.status_code == 200, split.text

                async with app.state.session_factory() as session:
                    crop_event = await session.scalar(
                        select(OutboxEvent).where(
                            OutboxEvent.workspace_id == workspace_id,
                            OutboxEvent.topic == "media.derive_crop",
                            OutboxEvent.payload["result_node_id"].as_string()
                            == str(crop_result_id),
                        )
                    )
                    assert crop_event is not None
                    assert crop_event.payload["expected_result_version"] == 1
                    assert crop_event.payload["expected_representative_media_id"] is None

                clear_operation_id = uuid.uuid7()
                clear = await client.put(
                    f"/api/v1/nodes/{crop_result_id}/representative-media",
                    headers=headers,
                    json={
                        "operation_id": str(clear_operation_id),
                        "expected_version": 1,
                        "media_asset_id": None,
                    },
                )
                assert clear.status_code == 200, clear.text
                assert clear.json()["version"] == 2
                assert clear.json()["representative_media_id"] == str(source_media_id)
                assert clear.json()["representative_media_source"] == "automatic"

                async with app.state.session_factory() as session:
                    clear_event = await session.scalar(
                        select(ChangeEvent).where(
                            ChangeEvent.workspace_id == workspace_id,
                            ChangeEvent.entity_id == crop_result_id,
                            ChangeEvent.operation_id == clear_operation_id,
                            ChangeEvent.operation == "representative_media_updated",
                        )
                    )
                    assert clear_event is not None
                    assert clear_event.entity_version == 2
                    assert clear_event.changed_fields["representative_media_id"] is None
                    assert clear_event.changed_fields["representative_media_source"] is None
                    await _handle_event(
                        session,
                        crop_event,
                        runtime_settings=settings,
                    )
                    await session.commit()

                async with app.state.session_factory() as session:
                    result = await session.get(Node, crop_result_id)
                    assert result is not None
                    assert result.version == 2
                    assert result.representative_media_id is None
                    assert result.representative_media_source is None
                    derivatives = list(
                        (
                            await session.scalars(
                                select(MediaAsset).where(
                                    MediaAsset.workspace_id == workspace_id,
                                    MediaAsset.original_asset_id == source_media_id,
                                    MediaAsset.status == "available",
                                )
                            )
                        ).all()
                    )
                    assert len(derivatives) == 1

                detail = await client.get(f"/api/v1/nodes/{crop_result_id}")
                assert detail.status_code == 200, detail.text
                assert detail.json()["version"] == 2
                assert detail.json()["representative_media_id"] == str(source_media_id)
                assert detail.json()["representative_media_source"] == "automatic"
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_split_crop_is_idempotent_and_never_leaks_to_a_sibling(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("crop-derivation-integration-secret"),
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "crop@example.test",
                        "password": "a long crop testing password",
                        "workspace_name": "Workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
                source_node_id = uuid.uuid7()
                source_observation_id = uuid.uuid7()
                ingestion = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json={
                        "client_operation_id": str(uuid.uuid7()),
                        "mode": "manual",
                        "entries": [
                            {
                                "id": str(uuid.uuid7()),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(source_node_id),
                                "observation_id": str(source_observation_id),
                                "kind": "note",
                                "provisional_name": "Drawer with two objects",
                            }
                        ],
                    },
                )
                assert ingestion.status_code == 201, ingestion.text

                source_path = tmp_path / "crop-source.png"
                image = Image.new("RGB", (16, 10), "black")
                image.save(source_path, format="PNG")
                source_bytes = source_path.read_bytes()
                upload = await client.post(
                    "/api/v1/media/uploads",
                    headers=headers,
                    json={
                        "client_upload_id": str(uuid.uuid7()),
                        "expected_sha256": hashlib.sha256(source_bytes).hexdigest(),
                        "expected_size": len(source_bytes),
                        "mime_type": "image/png",
                    },
                )
                assert upload.status_code == 201, upload.text
                upload_commit = await client.put(
                    upload.json()["upload_url"],
                    headers={**headers, "Content-Length": str(len(source_bytes))},
                    content=source_bytes,
                )
                assert upload_commit.status_code == 200, upload_commit.text
                source_media = upload_commit.json()["media"]
                assert source_media["width"] == 16
                assert source_media["height"] == 10
                source_media_id = uuid.UUID(source_media["id"])
                async with app.state.session_factory() as session:
                    source_asset = await session.get(MediaAsset, source_media_id)
                    assert source_asset is not None
                    # Exercise safe, request-time metadata backfill for media
                    # created before trusted dimensions existed.
                    source_asset.width = None
                    source_asset.height = None
                    source_storage_path = safe_media_path(tmp_path, source_asset.storage_key)
                    session.add(
                        ObservationMedia(
                            workspace_id=workspace_id,
                            observation_id=source_observation_id,
                            media_asset_id=source_media_id,
                            role="original",
                            position=0,
                        )
                    )
                    await session.commit()

                malformed_bytes = b"\x89PNG\r\n\x1a\nnot-a-complete-png"
                malformed_upload = await client.post(
                    "/api/v1/media/uploads",
                    headers=headers,
                    json={
                        "client_upload_id": str(uuid.uuid7()),
                        "expected_sha256": hashlib.sha256(malformed_bytes).hexdigest(),
                        "expected_size": len(malformed_bytes),
                        "mime_type": "image/png",
                    },
                )
                assert malformed_upload.status_code == 201, malformed_upload.text
                malformed_commit = await client.put(
                    malformed_upload.json()["upload_url"],
                    headers={**headers, "Content-Length": str(len(malformed_bytes))},
                    content=malformed_bytes,
                )
                assert malformed_commit.status_code == 200, malformed_commit.text
                malformed_media = malformed_commit.json()["media"]
                assert malformed_media["width"] is None
                assert malformed_media["height"] is None
                malformed_media_id = uuid.UUID(malformed_media["id"])
                async with app.state.session_factory() as session:
                    session.add(
                        ObservationMedia(
                            workspace_id=workspace_id,
                            observation_id=source_observation_id,
                            media_asset_id=malformed_media_id,
                            role="original",
                            position=1,
                        )
                    )
                    await session.commit()

                rejected_result_ids = (uuid.uuid7(), uuid.uuid7())
                rejected_split = await client.post(
                    f"/api/v1/nodes/{source_node_id}/split",
                    headers=headers,
                    json={
                        "expected_version": 1,
                        "parts": [
                            {
                                "id": str(rejected_result_ids[0]),
                                "crop": {
                                    "source_media_id": str(malformed_media_id),
                                    "coordinate_space": "normalized_orientation_v1",
                                    "rect": {"x": 0, "y": 0, "width": 1, "height": 1},
                                },
                            },
                            {"id": str(rejected_result_ids[1])},
                        ],
                    },
                )
                assert rejected_split.status_code == 422, rejected_split.text
                async with app.state.session_factory() as session:
                    source_after_rejection = await session.get(Node, source_node_id)
                    assert source_after_rejection is not None
                    assert source_after_rejection.version == 1
                    assert source_after_rejection.archived_at is None
                    assert (
                        await session.scalar(
                            select(func.count(NodeLineageEvent.id)).where(
                                NodeLineageEvent.workspace_id == workspace_id
                            )
                        )
                        == 0
                    )

                left_result_id = uuid.uuid7()
                right_result_id = uuid.uuid7()
                terminal_result_id = uuid.uuid7()
                split_payload = {
                    "expected_version": 1,
                    "parts": [
                        {
                            "id": str(left_result_id),
                            "provisional_name": "Left object",
                            "crop": {
                                "source_media_id": str(source_media_id),
                                "coordinate_space": "normalized_orientation_v1",
                                "rect": {"x": "0", "y": 0, "width": "0.5", "height": 1},
                            },
                        },
                        {
                            "id": str(right_result_id),
                            "provisional_name": "Right object",
                            "crop": {
                                "source_media_id": str(source_media_id),
                                "coordinate_space": "normalized_orientation_v1",
                                "rect": {"x": "0.5", "y": 0, "width": "0.5", "height": 1},
                            },
                        },
                        {
                            "id": str(terminal_result_id),
                            "provisional_name": "Superseded object",
                            "crop": {
                                "source_media_id": str(source_media_id),
                                "coordinate_space": "normalized_orientation_v1",
                                "rect": {"x": 0, "y": 0, "width": "0.5", "height": "0.5"},
                            },
                        },
                    ],
                }
                split_key = str(uuid.uuid7())
                split = await client.post(
                    f"/api/v1/nodes/{source_node_id}/split",
                    headers={**headers, "Idempotency-Key": split_key},
                    json=split_payload,
                )
                assert split.status_code == 200, split.text
                replay = await client.post(
                    f"/api/v1/nodes/{source_node_id}/split",
                    headers={**headers, "Idempotency-Key": split_key},
                    json=split_payload,
                )
                assert replay.status_code == 200, replay.text
                assert replay.json() == split.json()

                async with app.state.session_factory() as session:
                    source_after_split = await session.get(MediaAsset, source_media_id)
                    assert source_after_split is not None
                    assert (source_after_split.width, source_after_split.height) == (16, 10)
                    crop_events = list(
                        (
                            await session.scalars(
                                select(OutboxEvent).where(
                                    OutboxEvent.workspace_id == workspace_id,
                                    OutboxEvent.topic == "media.derive_crop",
                                )
                            )
                        ).all()
                    )
                    assert len(crop_events) == 3
                    crop_event_by_result = {
                        str(event.payload["result_node_id"]): event for event in crop_events
                    }
                    assert crop_event_by_result[str(left_result_id)].payload == {
                        "lineage_event_id": split.json()["event_id"],
                        "result_node_id": str(left_result_id),
                        "expected_result_version": 1,
                        "expected_representative_media_id": None,
                    }
                    terminal = await session.get(Node, terminal_result_id)
                    assert terminal is not None
                    terminal.archived_at = datetime.now(UTC)
                    terminal.record_state = "archived"
                    await session.commit()

                # A valid PNG with the same dimensions but different bytes must
                # fail closed in the worker before Pillow derives from it.
                Image.new("RGB", (16, 10), "white").save(source_storage_path, format="PNG")
                async with app.state.session_factory() as session:
                    with pytest.raises(ValueError, match="trusted metadata"):
                        await _handle_event(
                            session,
                            crop_event_by_result[str(left_result_id)],
                            runtime_settings=settings,
                        )
                    await session.rollback()
                source_storage_path.write_bytes(source_bytes)

                # A deleted or archived result supersedes delayed work.  It is
                # terminally acknowledged without a derivative or retry-facing
                # exception.
                async with app.state.session_factory() as session:
                    await _handle_event(
                        session,
                        crop_event_by_result[str(terminal_result_id)],
                        runtime_settings=settings,
                    )
                    await session.commit()
                    assert (
                        await session.scalar(
                            select(func.count(MediaAsset.id)).where(
                                MediaAsset.workspace_id == workspace_id,
                                MediaAsset.original_asset_id == source_media_id,
                            )
                        )
                        == 0
                    )

                # The left job creates a shared output path, then fails before
                # commit.  The right job has a distinct derivation key but the
                # same black PNG bytes, so it must wait for the digest lock and
                # keep the file that it commits.
                first_promoted = asyncio.Event()
                release_left_failure = asyncio.Event()
                right_rendered = asyncio.Event()
                right_entered_promotion = asyncio.Event()
                original_apply = derivative_module._apply_derivative_representative
                original_render = derivative_module._render_derivative
                original_promote = cast(
                    Callable[..., Awaitable[bool]],
                    getattr(derivative_module, "promote_temporary_file"),  # noqa: B009
                )
                loop = asyncio.get_running_loop()
                promotion_calls = 0

                async def fail_left_after_promotion(
                    session: AsyncSession,
                    **kwargs: object,
                ) -> None:
                    node = kwargs["node"]
                    assert isinstance(node, Node)
                    if node.id == left_result_id:
                        first_promoted.set()
                        await release_left_failure.wait()
                        raise RuntimeError("forced failure after crop promotion")
                    await original_apply(session, **kwargs)  # type: ignore[arg-type]

                def observe_right_render(**kwargs: object) -> tuple[str, int, int, int]:
                    metadata = original_render(**kwargs)  # type: ignore[arg-type]
                    intent = kwargs["intent"]
                    assert isinstance(intent, derivative_module.CropIntent)
                    if intent.x == "0.5":
                        loop.call_soon_threadsafe(right_rendered.set)
                    return metadata

                async def observe_promotion(**kwargs: object) -> bool:
                    nonlocal promotion_calls
                    promotion_calls += 1
                    if promotion_calls == 2:
                        right_entered_promotion.set()
                    return await original_promote(**kwargs)

                monkeypatch.setattr(
                    derivative_module,
                    "_apply_derivative_representative",
                    fail_left_after_promotion,
                )
                monkeypatch.setattr(derivative_module, "_render_derivative", observe_right_render)
                monkeypatch.setattr(derivative_module, "promote_temporary_file", observe_promotion)

                async def run_left_failure() -> None:
                    async with app.state.session_factory() as session:
                        with pytest.raises(RuntimeError, match="forced failure"):
                            await _handle_event(
                                session,
                                crop_event_by_result[str(left_result_id)],
                                runtime_settings=settings,
                            )
                        await session.rollback()

                async def run_right_success() -> None:
                    async with app.state.session_factory() as session:
                        await _handle_event(
                            session,
                            crop_event_by_result[str(right_result_id)],
                            runtime_settings=settings,
                        )
                        await session.commit()

                left_task = asyncio.create_task(run_left_failure())
                await first_promoted.wait()
                right_task = asyncio.create_task(run_right_success())
                await right_rendered.wait()
                await asyncio.sleep(0)
                assert not right_entered_promotion.is_set()
                release_left_failure.set()
                await left_task
                await right_task
                assert right_entered_promotion.is_set()

                left_manual = await client.put(
                    f"/api/v1/nodes/{left_result_id}/representative-media",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 1,
                        "media_asset_id": str(source_media_id),
                    },
                )
                assert left_manual.status_code == 200, left_manual.text
                assert left_manual.json()["representative_media_id"] == str(source_media_id)
                assert left_manual.json()["representative_media_source"] == "manual"

                monkeypatch.setattr(
                    derivative_module,
                    "_apply_derivative_representative",
                    original_apply,
                )
                monkeypatch.setattr(derivative_module, "_render_derivative", original_render)
                monkeypatch.setattr(derivative_module, "promote_temporary_file", original_promote)
                async with app.state.session_factory() as session:
                    await _handle_event(
                        session,
                        crop_event_by_result[str(left_result_id)],
                        runtime_settings=settings,
                    )
                    await session.commit()

                async with app.state.session_factory() as session:
                    derivatives = list(
                        (
                            await session.scalars(
                                select(MediaAsset).where(
                                    MediaAsset.workspace_id == workspace_id,
                                    MediaAsset.original_asset_id == source_media_id,
                                )
                            )
                        ).all()
                    )
                    assert len(derivatives) == 2
                    # Distinct approved regions can render byte-identical output.
                    # They retain their transform identities while sharing the one
                    # immutable content-addressed object.
                    assert len({item.sha256 for item in derivatives}) == 1
                    assert len({item.storage_key for item in derivatives}) == 1
                    assert len({item.derivation_key for item in derivatives}) == 2
                    assert safe_media_path(tmp_path, derivatives[0].storage_key).is_file()
                    left = await session.get(Node, left_result_id)
                    right = await session.get(Node, right_result_id)
                    assert left is not None and right is not None
                    assert left.version == 2
                    assert left.representative_media_id == source_media_id
                    assert left.representative_media_source == "manual"
                    assert right.representative_media_source == "automatic"
                    derivative = await session.get(MediaAsset, right.representative_media_id)
                    assert derivative is not None
                    assert derivative.derivation_key is not None
                    assert derivative.width == 8
                    assert derivative.height == 10
                    left_derivative = next(item for item in derivatives if item.id != derivative.id)
                    assert (
                        await session.scalar(
                            select(func.count(ObservationMedia.media_asset_id)).where(
                                ObservationMedia.workspace_id == workspace_id,
                                ObservationMedia.media_asset_id == left_derivative.id,
                            )
                        )
                        == 0
                    )
                    assert (
                        await session.scalar(
                            select(func.count(MediaAsset.id)).where(
                                MediaAsset.workspace_id == workspace_id,
                                MediaAsset.original_asset_id == source_media_id,
                            )
                        )
                        == 2
                    )
                    project_event = await session.scalar(
                        select(OutboxEvent)
                        .where(
                            OutboxEvent.workspace_id == workspace_id,
                            OutboxEvent.topic == "catalogue.project",
                            OutboxEvent.payload["node_id"].as_string() == str(right_result_id),
                        )
                        .order_by(OutboxEvent.created_at.desc())
                    )
                    assert project_event is not None
                    await _handle_event(session, project_event, runtime_settings=settings)
                    await session.commit()
                    document = await session.scalar(
                        select(CatalogueDocument).where(
                            CatalogueDocument.workspace_id == workspace_id,
                            CatalogueDocument.node_id == right_result_id,
                        )
                    )
                    assert document is not None
                    assert document.representative_media_id == derivative.id

                right_detail = await client.get(f"/api/v1/nodes/{right_result_id}")
                assert right_detail.status_code == 200, right_detail.text
                assert right_detail.json()["representative_media_id"] == str(derivative.id)
                assert right_detail.json()["representative_media_source"] == "automatic"
                pin_operation_id = uuid.uuid7()
                pin_request = {
                    "operation_id": str(pin_operation_id),
                    "expected_version": right_detail.json()["version"],
                    "media_asset_id": str(derivative.id),
                }
                pin_headers = {
                    **headers,
                    "Idempotency-Key": str(pin_operation_id),
                }
                pinned_crop = await client.put(
                    f"/api/v1/nodes/{right_result_id}/representative-media",
                    headers=pin_headers,
                    json=pin_request,
                )
                assert pinned_crop.status_code == 200, pinned_crop.text
                assert pinned_crop.json()["version"] == right_detail.json()["version"] + 1
                assert pinned_crop.json()["representative_media_id"] == str(derivative.id)
                assert pinned_crop.json()["representative_media_source"] == "manual"
                pinned_crop_replay = await client.put(
                    f"/api/v1/nodes/{right_result_id}/representative-media",
                    headers=pin_headers,
                    json=pin_request,
                )
                assert pinned_crop_replay.status_code == 200, pinned_crop_replay.text
                assert pinned_crop_replay.json() == pinned_crop.json()

                async with app.state.session_factory() as session:
                    await _handle_event(
                        session,
                        crop_event_by_result[str(right_result_id)],
                        runtime_settings=settings,
                    )
                    await session.commit()
                retained_manual = await client.get(f"/api/v1/nodes/{right_result_id}")
                assert retained_manual.status_code == 200, retained_manual.text
                assert retained_manual.json()["version"] == pinned_crop.json()["version"]
                assert retained_manual.json()["representative_media_id"] == str(derivative.id)
                assert retained_manual.json()["representative_media_source"] == "manual"

                right_clear_operation_id = uuid.uuid7()
                cleared_crop = await client.put(
                    f"/api/v1/nodes/{right_result_id}/representative-media",
                    headers=headers,
                    json={
                        "operation_id": str(right_clear_operation_id),
                        "expected_version": retained_manual.json()["version"],
                        "media_asset_id": None,
                    },
                )
                assert cleared_crop.status_code == 200, cleared_crop.text
                assert cleared_crop.json()["version"] == retained_manual.json()["version"] + 1
                assert cleared_crop.json()["representative_media_id"] == str(source_media_id)
                assert cleared_crop.json()["representative_media_source"] == "automatic"

                async with app.state.session_factory() as session:
                    await _handle_event(
                        session,
                        crop_event_by_result[str(right_result_id)],
                        runtime_settings=settings,
                    )
                    await session.commit()
                after_crop_retry = await client.get(f"/api/v1/nodes/{right_result_id}")
                assert after_crop_retry.status_code == 200, after_crop_retry.text
                assert after_crop_retry.json()["version"] == cleared_crop.json()["version"]
                assert after_crop_retry.json()["representative_media_id"] == str(source_media_id)
                assert after_crop_retry.json()["representative_media_source"] == "automatic"

                sibling_detail = await client.get(f"/api/v1/nodes/{right_result_id}")
                assert sibling_detail.status_code == 200, sibling_detail.text
                sibling_representative = await client.put(
                    f"/api/v1/nodes/{right_result_id}/representative-media",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": sibling_detail.json()["version"],
                        "media_asset_id": str(left_derivative.id),
                    },
                )
                assert sibling_representative.status_code == 422
    finally:
        await _truncate()
