from __future__ import annotations

import hashlib
import os
import uuid
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from PIL import Image
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    MediaAsset,
    Node,
    NodeLineageEvent,
    NodeLineageMember,
    ObservationMedia,
    OutboxEvent,
)
from pandary.main import create_app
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


async def _bootstrap(client: httpx.AsyncClient) -> tuple[uuid.UUID, dict[str, str]]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "node-crop@example.test",
            "password": "a long node crop testing password",
            "workspace_name": "Workshop",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return uuid.UUID(body["workspace"]["id"]), {"X-CSRF-Token": body["csrf_token"]}


async def _ingest_record(
    client: httpx.AsyncClient,
    headers: dict[str, str],
) -> tuple[uuid.UUID, uuid.UUID]:
    node_id = uuid.uuid7()
    observation_id = uuid.uuid7()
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
                    "node_id": str(node_id),
                    "observation_id": str(observation_id),
                    "kind": "note",
                    "provisional_name": "Record with a cover photo",
                }
            ],
        },
    )
    assert ingestion.status_code == 201, ingestion.text
    return node_id, observation_id


async def _upload_image(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    tmp_path: Path,
    *,
    name: str,
    colour: str = "black",
) -> uuid.UUID:
    source_path = tmp_path / f"{name}.png"
    Image.new("RGB", (16, 10), colour).save(source_path, format="PNG")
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
    return uuid.UUID(upload_commit.json()["media"]["id"])


async def _link_media(
    app: FastAPI,
    *,
    workspace_id: uuid.UUID,
    observation_id: uuid.UUID,
    media_id: uuid.UUID,
    position: int = 0,
) -> None:
    async with app.state.session_factory() as session:
        session.add(
            ObservationMedia(
                workspace_id=workspace_id,
                observation_id=observation_id,
                media_asset_id=media_id,
                role="original",
                position=position,
            )
        )
        await session.commit()


def _crop_payload(
    *,
    media_id: uuid.UUID,
    expected_version: int,
    rect: dict[str, object] | None = None,
) -> dict[str, object]:
    return {
        "operation_id": str(uuid.uuid7()),
        "expected_version": expected_version,
        "crop": {
            "source_media_id": str(media_id),
            "coordinate_space": "normalized_orientation_v1",
            "rect": rect or {"x": 0, "y": 0, "width": "0.5", "height": 1},
        },
    }


async def _request_crop(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    node_id: uuid.UUID,
    payload: dict[str, object],
    *,
    idempotency_key: str | None = None,
) -> httpx.Response:
    request_headers = dict(headers)
    if idempotency_key is not None:
        request_headers["Idempotency-Key"] = idempotency_key
    return await client.post(
        f"/api/v1/nodes/{node_id}/crop",
        headers=request_headers,
        json=payload,
    )


async def _crop_outbox_event(
    app: FastAPI,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
) -> OutboxEvent:
    async with app.state.session_factory() as session:
        event = await session.scalar(
            select(OutboxEvent)
            .where(
                OutboxEvent.workspace_id == workspace_id,
                OutboxEvent.topic == "media.derive_crop",
                OutboxEvent.payload["result_node_id"].as_string() == str(node_id),
            )
            .order_by(OutboxEvent.created_at.desc())
        )
        assert event is not None
        return event


async def _run_crop_worker(
    app: FastAPI,
    settings: Settings,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
) -> None:
    event = await _crop_outbox_event(app, workspace_id=workspace_id, node_id=node_id)
    async with app.state.session_factory() as session:
        stored = await session.get(OutboxEvent, event.id)
        assert stored is not None
        await _handle_event(session, stored, runtime_settings=settings)
        await session.commit()


async def _node_detail(client: httpx.AsyncClient, node_id: uuid.UUID) -> dict[str, object]:
    response = await client.get(f"/api/v1/nodes/{node_id}")
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_crop_records_one_lineage_event_and_replays_idempotently(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("node-crop-request-integration-secret"),
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                workspace_id, headers = await _bootstrap(client)
                node_id, observation_id = await _ingest_record(client, headers)
                media_id = await _upload_image(
                    client, headers, tmp_path, name="crop-source", colour="purple"
                )
                await _link_media(
                    app,
                    workspace_id=workspace_id,
                    observation_id=observation_id,
                    media_id=media_id,
                )

                payload = _crop_payload(media_id=media_id, expected_version=1)
                idempotency_key = str(uuid.uuid7())
                response = await _request_crop(
                    client,
                    headers,
                    node_id,
                    payload,
                    idempotency_key=idempotency_key,
                )
                assert response.status_code == 200, response.text
                body = response.json()
                assert body["version"] == 2
                crop_status = body["crop_derivative_status"]
                assert crop_status["state"] == "pending"
                assert crop_status["source_media_id"] == str(media_id)
                assert crop_status["lineage_event_id"] is not None

                replay = await _request_crop(
                    client,
                    headers,
                    node_id,
                    payload,
                    idempotency_key=idempotency_key,
                )
                assert replay.status_code == 200, replay.text
                assert replay.json() == body

                async with app.state.session_factory() as session:
                    events = list(
                        (
                            await session.scalars(
                                select(NodeLineageEvent).where(
                                    NodeLineageEvent.workspace_id == workspace_id,
                                    NodeLineageEvent.event_type == "crop",
                                )
                            )
                        ).all()
                    )
                    assert len(events) == 1
                    event = events[0]
                    assert event.detail["crop_intents"] == {
                        str(node_id): {
                            "source_media_id": str(media_id),
                            "rect": {"x": "0", "y": "0", "width": "0.5", "height": "1"},
                            "coordinate_space": "normalized_orientation_v1",
                        }
                    }
                    assert event.detail["crop_apply_conditions"] == {
                        str(node_id): {
                            "expected_result_version": None,
                            "expected_representative_media_id": None,
                        }
                    }
                    members = list(
                        (
                            await session.scalars(
                                select(NodeLineageMember).where(
                                    NodeLineageMember.workspace_id == workspace_id,
                                    NodeLineageMember.event_id == event.id,
                                )
                            )
                        ).all()
                    )
                    assert {(member.node_id, member.role) for member in members} == {
                        (node_id, "source"),
                        (node_id, "result"),
                    }
                    outbox = list(
                        (
                            await session.scalars(
                                select(OutboxEvent).where(
                                    OutboxEvent.workspace_id == workspace_id,
                                    OutboxEvent.topic == "media.derive_crop",
                                )
                            )
                        ).all()
                    )
                    assert len(outbox) == 1
                    assert outbox[0].event_key == f"lineage:{event.id}:derive-crop:{node_id}"
                    assert outbox[0].payload == {
                        "lineage_event_id": str(event.id),
                        "result_node_id": str(node_id),
                        "expected_result_version": None,
                        "expected_representative_media_id": None,
                    }
                    node = await session.get(Node, node_id)
                    assert node is not None
                    assert node.version == 2
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_crop_worker_derives_and_applies_a_manual_representative(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("node-crop-worker-integration-secret"),
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                workspace_id, headers = await _bootstrap(client)
                node_id, observation_id = await _ingest_record(client, headers)
                media_id = await _upload_image(
                    client, headers, tmp_path, name="worker-source", colour="orange"
                )
                await _link_media(
                    app,
                    workspace_id=workspace_id,
                    observation_id=observation_id,
                    media_id=media_id,
                )

                response = await _request_crop(
                    client,
                    headers,
                    node_id,
                    _crop_payload(media_id=media_id, expected_version=1),
                    idempotency_key=str(uuid.uuid7()),
                )
                assert response.status_code == 200, response.text
                assert response.json()["version"] == 2

                await _run_crop_worker(
                    app,
                    settings,
                    workspace_id=workspace_id,
                    node_id=node_id,
                )

                async with app.state.session_factory() as session:
                    derivatives = list(
                        (
                            await session.scalars(
                                select(MediaAsset).where(
                                    MediaAsset.workspace_id == workspace_id,
                                    MediaAsset.original_asset_id == media_id,
                                )
                            )
                        ).all()
                    )
                    assert len(derivatives) == 1
                    derivative = derivatives[0]
                    derivative_id = derivative.id
                    node = await session.get(Node, node_id)
                    assert node is not None
                    assert node.representative_media_id == derivative.id
                    assert node.representative_media_source == "manual"
                    assert node.version == 3
                    assert (
                        await session.scalar(
                            select(func.count(ObservationMedia.media_asset_id)).where(
                                ObservationMedia.workspace_id == workspace_id,
                                ObservationMedia.media_asset_id == derivative.id,
                            )
                        )
                        == 0
                    )

                detail = await _node_detail(client, node_id)
                assert detail["representative_media_id"] == str(derivative_id)
                assert detail["representative_media_source"] == "manual"
                crop_status = detail["crop_derivative_status"]
                assert crop_status["state"] == "ready"
                assert crop_status["derivative_media_id"] == str(derivative_id)
                assert crop_status["active_representative"] is True
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_crop_apply_ignores_a_later_title_edit(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("node-crop-title-integration-secret"),
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                workspace_id, headers = await _bootstrap(client)
                node_id, observation_id = await _ingest_record(client, headers)
                media_id = await _upload_image(
                    client, headers, tmp_path, name="title-source", colour="green"
                )
                await _link_media(
                    app,
                    workspace_id=workspace_id,
                    observation_id=observation_id,
                    media_id=media_id,
                )

                response = await _request_crop(
                    client,
                    headers,
                    node_id,
                    _crop_payload(media_id=media_id, expected_version=1),
                    idempotency_key=str(uuid.uuid7()),
                )
                assert response.status_code == 200, response.text

                edited = await client.patch(
                    f"/api/v1/nodes/{node_id}",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 2,
                        "provisional_name": "Renamed after the crop request",
                    },
                )
                assert edited.status_code == 200, edited.text
                assert edited.json()["version"] == 3

                await _run_crop_worker(
                    app,
                    settings,
                    workspace_id=workspace_id,
                    node_id=node_id,
                )

                async with app.state.session_factory() as session:
                    derivative = await session.scalar(
                        select(MediaAsset).where(
                            MediaAsset.workspace_id == workspace_id,
                            MediaAsset.original_asset_id == media_id,
                        )
                    )
                    assert derivative is not None
                    node = await session.get(Node, node_id)
                    assert node is not None
                    assert node.provisional_name == "Renamed after the crop request"
                    assert node.representative_media_id == derivative.id
                    assert node.representative_media_source == "manual"
                    assert node.version == 4
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_crop_apply_is_guarded_by_the_representative(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("node-crop-representative-integration-secret"),
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                workspace_id, headers = await _bootstrap(client)
                node_id, observation_id = await _ingest_record(client, headers)
                media_id = await _upload_image(
                    client, headers, tmp_path, name="guard-source", colour="blue"
                )
                await _link_media(
                    app,
                    workspace_id=workspace_id,
                    observation_id=observation_id,
                    media_id=media_id,
                )

                response = await _request_crop(
                    client,
                    headers,
                    node_id,
                    _crop_payload(media_id=media_id, expected_version=1),
                    idempotency_key=str(uuid.uuid7()),
                )
                assert response.status_code == 200, response.text

                changed = await client.put(
                    f"/api/v1/nodes/{node_id}/representative-media",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 2,
                        "media_asset_id": str(media_id),
                    },
                )
                assert changed.status_code == 200, changed.text
                assert changed.json()["representative_media_id"] == str(media_id)
                assert changed.json()["representative_media_source"] == "manual"

                await _run_crop_worker(
                    app,
                    settings,
                    workspace_id=workspace_id,
                    node_id=node_id,
                )

                async with app.state.session_factory() as session:
                    derivative = await session.scalar(
                        select(MediaAsset).where(
                            MediaAsset.workspace_id == workspace_id,
                            MediaAsset.original_asset_id == media_id,
                        )
                    )
                    assert derivative is not None
                    derivative_id = derivative.id
                    node = await session.get(Node, node_id)
                    assert node is not None
                    # The crop was derived but not applied: someone else's later
                    # representative choice wins, and no version bump is invented.
                    assert node.representative_media_id == media_id
                    assert node.representative_media_source == "manual"
                    assert node.version == 3

                detail = await _node_detail(client, node_id)
                crop_status = detail["crop_derivative_status"]
                assert crop_status["state"] == "ready"
                assert crop_status["derivative_media_id"] == str(derivative_id)
                assert crop_status["active_representative"] is False
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_crop_rejects_stale_archived_foreign_and_invalid_requests(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("node-crop-rejection-integration-secret"),
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                workspace_id, headers = await _bootstrap(client)
                node_id, observation_id = await _ingest_record(client, headers)
                media_id = await _upload_image(
                    client, headers, tmp_path, name="reject-source", colour="red"
                )
                await _link_media(
                    app,
                    workspace_id=workspace_id,
                    observation_id=observation_id,
                    media_id=media_id,
                )
                foreign_media_id = await _upload_image(
                    client, headers, tmp_path, name="foreign-source", colour="white"
                )

                stale = await _request_crop(
                    client,
                    headers,
                    node_id,
                    _crop_payload(media_id=media_id, expected_version=9),
                    idempotency_key=str(uuid.uuid7()),
                )
                assert stale.status_code == 409, stale.text
                assert stale.json()["detail"]["code"] == "version_conflict"

                foreign = await _request_crop(
                    client,
                    headers,
                    node_id,
                    _crop_payload(media_id=foreign_media_id, expected_version=1),
                    idempotency_key=str(uuid.uuid7()),
                )
                assert foreign.status_code == 422, foreign.text

                invalid_rect = await _request_crop(
                    client,
                    headers,
                    node_id,
                    _crop_payload(
                        media_id=media_id,
                        expected_version=1,
                        rect={"x": "0.8", "y": 0, "width": "0.5", "height": 1},
                    ),
                    idempotency_key=str(uuid.uuid7()),
                )
                assert invalid_rect.status_code == 422, invalid_rect.text

                missing = await _request_crop(
                    client,
                    headers,
                    uuid.uuid7(),
                    _crop_payload(media_id=media_id, expected_version=1),
                    idempotency_key=str(uuid.uuid7()),
                )
                assert missing.status_code == 404, missing.text

                async with app.state.session_factory() as session:
                    assert (
                        await session.scalar(
                            select(func.count(NodeLineageEvent.id)).where(
                                NodeLineageEvent.workspace_id == workspace_id
                            )
                        )
                        == 0
                    )
                    node = await session.get(Node, node_id)
                    assert node is not None
                    assert node.version == 1
                    assert node.archived_at is None

                archived = await client.post(
                    f"/api/v1/nodes/{node_id}/archive",
                    headers=headers,
                    params={"expected_version": 1},
                )
                assert archived.status_code == 200, archived.text
                assert archived.json()["version"] == 2
                rejected_archived = await _request_crop(
                    client,
                    headers,
                    node_id,
                    _crop_payload(media_id=media_id, expected_version=2),
                    idempotency_key=str(uuid.uuid7()),
                )
                assert rejected_archived.status_code == 409, rejected_archived.text
                assert rejected_archived.json()["detail"] == "Record is archived"
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_second_crop_supersedes_status_but_first_derivative_stays_selectable(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("node-crop-supersede-integration-secret"),
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                workspace_id, headers = await _bootstrap(client)
                node_id, observation_id = await _ingest_record(client, headers)
                media_id = await _upload_image(
                    client, headers, tmp_path, name="supersede-source", colour="cyan"
                )
                await _link_media(
                    app,
                    workspace_id=workspace_id,
                    observation_id=observation_id,
                    media_id=media_id,
                )

                first = await _request_crop(
                    client,
                    headers,
                    node_id,
                    _crop_payload(media_id=media_id, expected_version=1),
                    idempotency_key=str(uuid.uuid7()),
                )
                assert first.status_code == 200, first.text
                first_event_id = first.json()["crop_derivative_status"]["lineage_event_id"]
                await _run_crop_worker(
                    app,
                    settings,
                    workspace_id=workspace_id,
                    node_id=node_id,
                )
                after_first = await _node_detail(client, node_id)
                assert after_first["version"] == 3
                first_derivative_id = after_first["representative_media_id"]

                second = await _request_crop(
                    client,
                    headers,
                    node_id,
                    _crop_payload(
                        media_id=media_id,
                        expected_version=3,
                        rect={"x": "0.5", "y": 0, "width": "0.5", "height": 1},
                    ),
                    idempotency_key=str(uuid.uuid7()),
                )
                assert second.status_code == 200, second.text
                second_event_id = second.json()["crop_derivative_status"]["lineage_event_id"]
                assert second_event_id != first_event_id
                await _run_crop_worker(
                    app,
                    settings,
                    workspace_id=workspace_id,
                    node_id=node_id,
                )

                after_second = await _node_detail(client, node_id)
                second_derivative_id = after_second["representative_media_id"]
                assert second_derivative_id != first_derivative_id
                assert after_second["crop_derivative_status"]["lineage_event_id"] == second_event_id
                assert (
                    after_second["crop_derivative_status"]["derivative_media_id"]
                    == second_derivative_id
                )
                assert after_second["crop_derivative_status"]["active_representative"] is True

                reselect_first = await client.put(
                    f"/api/v1/nodes/{node_id}/representative-media",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": after_second["version"],
                        "media_asset_id": first_derivative_id,
                    },
                )
                assert reselect_first.status_code == 200, reselect_first.text
                assert reselect_first.json()["representative_media_id"] == first_derivative_id
                assert reselect_first.json()["representative_media_source"] == "manual"
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_the_newest_of_two_queued_crops_becomes_the_cover(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("node-crop-queued-integration-secret"),
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                workspace_id, headers = await _bootstrap(client)
                node_id, observation_id = await _ingest_record(client, headers)
                media_id = await _upload_image(
                    client, headers, tmp_path, name="queued-source", colour="orange"
                )
                await _link_media(
                    app,
                    workspace_id=workspace_id,
                    observation_id=observation_id,
                    media_id=media_id,
                )

                first = await _request_crop(
                    client,
                    headers,
                    node_id,
                    _crop_payload(media_id=media_id, expected_version=1),
                    idempotency_key=str(uuid.uuid7()),
                )
                assert first.status_code == 200, first.text
                second = await _request_crop(
                    client,
                    headers,
                    node_id,
                    _crop_payload(
                        media_id=media_id,
                        expected_version=2,
                        rect={"x": "0.5", "y": 0, "width": "0.5", "height": 1},
                    ),
                    idempotency_key=str(uuid.uuid7()),
                )
                assert second.status_code == 200, second.text
                second_event_id = second.json()["crop_derivative_status"]["lineage_event_id"]

                # The dispatcher may reach the older request first.
                async with app.state.session_factory() as session:
                    queued = (
                        await session.scalars(
                            select(OutboxEvent)
                            .where(
                                OutboxEvent.workspace_id == workspace_id,
                                OutboxEvent.topic == "media.derive_crop",
                            )
                            .order_by(OutboxEvent.created_at, OutboxEvent.id)
                        )
                    ).all()
                assert len(queued) == 2
                for outbox_event in queued:
                    async with app.state.session_factory() as session:
                        stored = await session.get(OutboxEvent, outbox_event.id)
                        assert stored is not None
                        await _handle_event(session, stored, runtime_settings=settings)
                        await session.commit()

                detail = await _node_detail(client, node_id)
                status = detail["crop_derivative_status"]
                assert isinstance(status, dict)
                assert status["lineage_event_id"] == second_event_id
                assert status["state"] == "ready"
                assert status["active_representative"] is True
                assert detail["representative_media_id"] == status["derivative_media_id"]
                assert detail["representative_media_source"] == "manual"
                # Two requests and one application.
                assert detail["version"] == 4
    finally:
        await _truncate()
