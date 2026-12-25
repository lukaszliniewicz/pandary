from __future__ import annotations

import asyncio
import hashlib
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from pandary.api import media as media_api
from pandary.config import Settings
from pandary.db.models import (
    ChangeEvent,
    IngestionEntry,
    MediaAsset,
    Node,
    ObservationMedia,
    UploadSession,
    Workspace,
    WorkspaceMember,
)
from pandary.dependencies import Principal
from pandary.domain.bootstrap import seed_workspace_defaults
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
_FOCUS_UPLOAD_URL = "/api/v1/review/focus/evidence/uploads"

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


async def _bootstrap(
    client: httpx.AsyncClient,
    *,
    email: str,
    workspace_name: str,
) -> tuple[dict[str, str], uuid.UUID, uuid.UUID]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": email,
            "password": "a long focus evidence password",
            "workspace_name": workspace_name,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return (
        {"X-CSRF-Token": body["csrf_token"]},
        uuid.UUID(body["workspace"]["id"]),
        uuid.UUID(body["account"]["id"]),
    )


async def _capture(
    client: httpx.AsyncClient,
    *,
    headers: dict[str, str],
    name: str,
    processing_intent: str = "none",
) -> tuple[uuid.UUID, uuid.UUID]:
    node_id = uuid.uuid7()
    observation_id = uuid.uuid7()
    response = await client.post(
        "/api/v1/ingestion-batches",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "client_operation_id": str(uuid.uuid7()),
            "mode": "loose_item",
            "processing_intent": processing_intent,
            "entries": [
                {
                    "id": str(uuid.uuid7()),
                    "client_entry_id": str(uuid.uuid7()),
                    "node_id": str(node_id),
                    "observation_id": str(observation_id),
                    "kind": "photo",
                    "node_kind_key": "item",
                    "provisional_name": name,
                    "captured_at": datetime.now(UTC).isoformat(),
                    "expected_upload_count": 0,
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    return node_id, observation_id


def _audio_manifest(
    *,
    node_id: uuid.UUID,
    observation_id: uuid.UUID,
    client_upload_id: uuid.UUID | None = None,
    mime_type: str = "audio/wav",
    content: bytes | None = None,
) -> tuple[dict[str, str | int], bytes]:
    audio = content or (b"RIFF" + b"\x04\x00\x00\x00" + b"WAVE" + b"focus voice note")
    return (
        {
            "node_id": str(node_id),
            "observation_id": str(observation_id),
            "client_upload_id": str(client_upload_id or uuid.uuid7()),
            "expected_sha256": hashlib.sha256(audio).hexdigest(),
            "expected_size": len(audio),
            "mime_type": mime_type,
        },
        audio,
    )


async def _matching_entries(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    observation_id: uuid.UUID,
) -> list[IngestionEntry]:
    return list(
        (
            await session.scalars(
                select(IngestionEntry)
                .where(
                    IngestionEntry.workspace_id == workspace_id,
                    IngestionEntry.node_id == node_id,
                    IngestionEntry.observation_id == observation_id,
                )
                .order_by(IngestionEntry.created_at, IngestionEntry.id)
            )
        ).all()
    )


async def _wait_for_advisory_lock_waiter(app: object) -> None:
    """Prove the second same-SHA request is queued behind the first promotion."""

    session_factory = app.state.session_factory  # type: ignore[attr-defined]
    for _ in range(100):
        async with session_factory() as session:
            waiting = await session.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_locks "
                    "WHERE locktype = 'advisory' AND NOT granted)"
                )
            )
        if waiting:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("same-SHA upload did not wait on the final-path transaction lock")


@pytest.mark.asyncio
async def test_focus_later_audio_upload_is_authoritative_idempotent_and_attached(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("focus-evidence-upload-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                node_id, observation_id = uuid.uuid7(), uuid.uuid7()
                manifest, audio = _audio_manifest(
                    node_id=node_id,
                    observation_id=observation_id,
                )
                assert (await client.post(_FOCUS_UPLOAD_URL, json=manifest)).status_code == 401

                headers, workspace_id, _account_id = await _bootstrap(
                    client,
                    email="focus-evidence@example.test",
                    workspace_name="Focus evidence",
                )
                node_id, observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Later audio target",
                )
                manifest, audio = _audio_manifest(
                    node_id=node_id,
                    observation_id=observation_id,
                )
                assert (await client.post(_FOCUS_UPLOAD_URL, json=manifest)).status_code == 403

                async with app.state.session_factory() as session:
                    entries = await _matching_entries(
                        session,
                        workspace_id=workspace_id,
                        node_id=node_id,
                        observation_id=observation_id,
                    )
                    assert len(entries) == 1
                    selected_entry_id = entries[0].id
                    session.add(
                        IngestionEntry(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            batch_id=entries[0].batch_id,
                            client_entry_id=uuid.uuid7(),
                            position=1,
                            entry_type="audio",
                            status="accepted",
                            node_id=node_id,
                            observation_id=observation_id,
                            source_manifest={},
                        )
                    )
                    await session.commit()

                created = await client.post(_FOCUS_UPLOAD_URL, headers=headers, json=manifest)
                assert created.status_code == 201, created.text
                created_body = created.json()
                assert created_body["ingestion_entry_id"] == str(selected_entry_id)
                assert created_body["status"] == "pending"
                assert created_body["expected_sha256"] == manifest["expected_sha256"]
                assert created_body["upload_url"] == f"/api/v1/media/uploads/{created_body['id']}"
                assert (await client.get(created_body["upload_url"])).status_code == 200

                replay_pending = await client.post(
                    _FOCUS_UPLOAD_URL, headers=headers, json=manifest
                )
                assert replay_pending.status_code == 201, replay_pending.text
                assert replay_pending.json()["id"] == created_body["id"]
                assert replay_pending.json()["status"] == "pending"

                other_node_id, other_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Different Later target",
                )
                different_target = {
                    **manifest,
                    "node_id": str(other_node_id),
                    "observation_id": str(other_observation_id),
                }
                assert (
                    await client.post(_FOCUS_UPLOAD_URL, headers=headers, json=different_target)
                ).status_code == 409
                different_content = {**manifest, "expected_sha256": "f" * 64}
                assert (
                    await client.post(_FOCUS_UPLOAD_URL, headers=headers, json=different_content)
                ).status_code == 409

                committed = await client.put(
                    created_body["upload_url"],
                    headers={**headers, "Content-Type": "application/octet-stream"},
                    content=audio,
                )
                assert committed.status_code == 200, committed.text
                committed_body = committed.json()
                assert committed_body["status"] == "committed"
                assert committed_body["media"]["mime_type"] == "audio/wav"

                recreated = await client.post(_FOCUS_UPLOAD_URL, headers=headers, json=manifest)
                assert recreated.status_code == 201, recreated.text
                assert recreated.json()["id"] == created_body["id"]
                assert recreated.json()["status"] == "committed"
                assert recreated.json()["deduplicated"] is True

                async with app.state.session_factory() as session:
                    upload = await session.get(UploadSession, uuid.UUID(created_body["id"]))
                    node = await session.get(Node, node_id)
                    assert upload is not None and node is not None
                    assert upload.ingestion_entry_id == selected_entry_id
                    assert upload.temporary_storage_key == (
                        f"staging/{workspace_id}/focus-review-evidence/{upload.id}.part"
                    )
                    assert upload.media_asset_id == uuid.UUID(committed_body["media"]["id"])
                    assert node.version == 2
                    assert (
                        await session.scalar(
                            select(func.count(ObservationMedia.media_asset_id)).where(
                                ObservationMedia.workspace_id == workspace_id,
                                ObservationMedia.observation_id == observation_id,
                            )
                        )
                    ) == 1
                    assert (
                        await session.scalar(
                            select(func.count(ChangeEvent.id)).where(
                                ChangeEvent.workspace_id == workspace_id,
                                ChangeEvent.entity_id == node_id,
                                ChangeEvent.operation == "evidence_added",
                                ChangeEvent.entity_version == 2,
                            )
                        )
                    ) == 1
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_focus_same_sha_failure_compensation_keeps_waiting_upload_retrievable(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """A failing Focus PUT must not delete a queued same-SHA upload's asset."""

    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("focus-evidence-same-sha-compensation-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, _account_id = await _bootstrap(
                    client,
                    email="focus-evidence-same-sha@example.test",
                    workspace_name="Focus evidence same SHA compensation",
                )
                failing_node_id, failing_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Failing Later target",
                )
                valid_node_id, valid_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Valid Later target",
                )
                audio = b"RIFF" + b"\x04\x00\x00\x00" + b"WAVE" + b"same sha voice note"
                failing_manifest, _ = _audio_manifest(
                    node_id=failing_node_id,
                    observation_id=failing_observation_id,
                    content=audio,
                )
                valid_manifest, _ = _audio_manifest(
                    node_id=valid_node_id,
                    observation_id=valid_observation_id,
                    content=audio,
                )
                failing_upload = await client.post(
                    _FOCUS_UPLOAD_URL, headers=headers, json=failing_manifest
                )
                valid_upload = await client.post(
                    _FOCUS_UPLOAD_URL, headers=headers, json=valid_manifest
                )
                assert failing_upload.status_code == valid_upload.status_code == 201

                async with app.state.session_factory() as session:
                    failing_node = await session.get(Node, failing_node_id)
                    assert failing_node is not None
                    failing_node.record_state = "needs_review"
                    await session.commit()

                failing_attach_entered = asyncio.Event()
                release_failing_attach = asyncio.Event()
                original_attach = media_api._attach_media_to_entry

                async def hold_failing_attach(
                    session: AsyncSession,
                    *,
                    principal: Principal,
                    entry: IngestionEntry,
                    media: MediaAsset,
                    require_focus_later: bool = False,
                ) -> None:
                    if entry.node_id == failing_node_id:
                        failing_attach_entered.set()
                        await release_failing_attach.wait()
                    await original_attach(
                        session,
                        principal=principal,
                        entry=entry,
                        media=media,
                        require_focus_later=require_focus_later,
                    )

                monkeypatch.setattr(media_api, "_attach_media_to_entry", hold_failing_attach)
                failing_put = asyncio.create_task(
                    client.put(
                        failing_upload.json()["upload_url"],
                        headers={**headers, "Content-Type": "application/octet-stream"},
                        content=audio,
                    )
                )
                await asyncio.wait_for(failing_attach_entered.wait(), timeout=3)
                valid_put = asyncio.create_task(
                    client.put(
                        valid_upload.json()["upload_url"],
                        headers={**headers, "Content-Type": "application/octet-stream"},
                        content=audio,
                    )
                )
                await _wait_for_advisory_lock_waiter(app)
                release_failing_attach.set()
                failed, committed = await asyncio.gather(failing_put, valid_put)
                assert failed.status_code == 409
                assert committed.status_code == 200, committed.text

                media_id = uuid.UUID(committed.json()["media"]["id"])
                asset = await client.get(f"/api/v1/media/assets/{media_id}")
                assert asset.status_code == 200, asset.text
                assert asset.content == audio
                sha256 = hashlib.sha256(audio).hexdigest()
                final_path = (
                    tmp_path / "workspaces" / str(workspace_id) / "originals" / sha256[:2] / sha256
                )
                assert final_path.read_bytes() == audio

                async with app.state.session_factory() as session:
                    assert (
                        await session.scalar(
                            select(func.count(MediaAsset.id)).where(
                                MediaAsset.workspace_id == workspace_id,
                                MediaAsset.sha256 == sha256,
                            )
                        )
                    ) == 1
                    assert (
                        await session.scalar(
                            select(func.count(ObservationMedia.media_asset_id)).where(
                                ObservationMedia.workspace_id == workspace_id,
                                ObservationMedia.observation_id == failing_observation_id,
                            )
                        )
                    ) == 0
                    assert (
                        await session.scalar(
                            select(func.count(ObservationMedia.media_asset_id)).where(
                                ObservationMedia.workspace_id == workspace_id,
                                ObservationMedia.observation_id == valid_observation_id,
                            )
                        )
                    ) == 1
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_focus_later_audio_upload_create_is_serialized_by_client_id(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("focus-evidence-concurrent-create-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, _account_id = await _bootstrap(
                    client,
                    email="focus-evidence-concurrent@example.test",
                    workspace_name="Focus evidence concurrent create",
                )
                node_id, observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Concurrent Later target",
                )
                manifest, _audio = _audio_manifest(
                    node_id=node_id,
                    observation_id=observation_id,
                )
                responses = await asyncio.gather(
                    *[
                        client.post(_FOCUS_UPLOAD_URL, headers=headers, json=manifest)
                        for _ in range(6)
                    ]
                )
                assert all(response.status_code == 201 for response in responses)
                upload_ids = {response.json()["id"] for response in responses}
                assert len(upload_ids) == 1

                async with app.state.session_factory() as session:
                    assert (
                        await session.scalar(
                            select(func.count(UploadSession.id)).where(
                                UploadSession.workspace_id == workspace_id,
                                UploadSession.client_upload_id
                                == uuid.UUID(str(manifest["client_upload_id"])),
                            )
                        )
                    ) == 1
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_focus_later_audio_upload_rejects_non_later_invalid_and_isolated_targets(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("focus-evidence-rejections-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id = await _bootstrap(
                    client,
                    email="focus-evidence-rejections@example.test",
                    workspace_name="Focus evidence rejections",
                )
                later_node_id, later_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Later target",
                )
                immediate_node_id, immediate_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Immediate target",
                    processing_intent="default",
                )
                ready_node_id, ready_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Ready target",
                )
                archived_node_id, archived_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Archived target",
                )
                deleted_node_id, deleted_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Deleted target",
                )
                async with app.state.session_factory() as session:
                    ready = await session.get(Node, ready_node_id)
                    archived = await session.get(Node, archived_node_id)
                    deleted = await session.get(Node, deleted_node_id)
                    assert ready is not None and archived is not None and deleted is not None
                    ready.record_state = "ready"
                    archived.record_state = "archived"
                    archived.archived_at = datetime.now(UTC)
                    deleted.deleted_at = datetime.now(UTC)
                    await session.commit()

                valid, _audio = _audio_manifest(
                    node_id=later_node_id,
                    observation_id=later_observation_id,
                )
                image_request = {**valid, "mime_type": "image/jpeg"}
                assert (
                    await client.post(_FOCUS_UPLOAD_URL, headers=headers, json=image_request)
                ).status_code == 415
                unsupported_audio = {**valid, "mime_type": "audio/not-real"}
                assert (
                    await client.post(_FOCUS_UPLOAD_URL, headers=headers, json=unsupported_audio)
                ).status_code == 415
                too_large = {
                    **valid,
                    "client_upload_id": str(uuid.uuid7()),
                    "expected_size": app.state.settings.maximum_upload_bytes + 1,
                }
                assert (
                    await client.post(_FOCUS_UPLOAD_URL, headers=headers, json=too_large)
                ).status_code == 413
                assert (
                    await client.post(
                        _FOCUS_UPLOAD_URL,
                        headers=headers,
                        json={**valid, "ingestion_entry_id": str(uuid.uuid7())},
                    )
                ).status_code == 422

                unavailable_pairs = [
                    (immediate_node_id, immediate_observation_id),
                    (ready_node_id, ready_observation_id),
                    (archived_node_id, archived_observation_id),
                    (deleted_node_id, deleted_observation_id),
                    (later_node_id, immediate_observation_id),
                    (uuid.uuid7(), uuid.uuid7()),
                ]
                unavailable_responses = []
                for node_id, observation_id in unavailable_pairs:
                    response = await client.post(
                        _FOCUS_UPLOAD_URL,
                        headers=headers,
                        json={
                            **valid,
                            "client_upload_id": str(uuid.uuid7()),
                            "node_id": str(node_id),
                            "observation_id": str(observation_id),
                        },
                    )
                    unavailable_responses.append(response)
                assert all(response.status_code == 422 for response in unavailable_responses)
                assert {response.json()["detail"] for response in unavailable_responses} == {
                    "The capture cannot accept Later evidence"
                }

                second_workspace_id = uuid.uuid7()
                second_workspace_slug = "focus-evidence-other"
                async with app.state.session_factory() as session:
                    session.add(
                        Workspace(
                            id=second_workspace_id,
                            owner_account_id=account_id,
                            name="Other focus evidence",
                            slug=second_workspace_slug,
                        )
                    )
                    await session.flush()
                    session.add(
                        WorkspaceMember(
                            id=uuid.uuid7(),
                            workspace_id=second_workspace_id,
                            account_id=account_id,
                            role="owner",
                        )
                    )
                    await seed_workspace_defaults(session, second_workspace_id)
                    await session.commit()

                async with httpx.AsyncClient(transport=transport, base_url="http://test") as other:
                    login = await other.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "focus-evidence-rejections@example.test",
                            "password": "a long focus evidence password",
                            "workspace_slug": second_workspace_slug,
                            "client_kind": "web",
                            "device": {
                                "id": str(uuid.uuid7()),
                                "display_name": "Other workspace browser",
                                "platform": "web",
                                "app_version": "test",
                                "api_version": "v1",
                            },
                        },
                    )
                    assert login.status_code == 200, login.text
                    other_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
                    other_node_id, other_observation_id = await _capture(
                        other,
                        headers=other_headers,
                        name="Other workspace Later target",
                    )
                cross_workspace = await client.post(
                    _FOCUS_UPLOAD_URL,
                    headers=headers,
                    json={
                        **valid,
                        "client_upload_id": str(uuid.uuid7()),
                        "node_id": str(other_node_id),
                        "observation_id": str(other_observation_id),
                    },
                )
                assert cross_workspace.status_code == 422
                assert (
                    cross_workspace.json()["detail"] == unavailable_responses[-1].json()["detail"]
                )

                async with app.state.session_factory() as session:
                    assert (
                        await session.scalar(
                            select(func.count(UploadSession.id)).where(
                                UploadSession.workspace_id == workspace_id
                            )
                        )
                    ) == 0
    finally:
        await _truncate()


@pytest.mark.asyncio
@pytest.mark.parametrize("lifecycle", ["archived", "deleted", "needs_review", "ready"])
async def test_focus_later_audio_upload_fails_closed_if_final_policy_changes_before_commit(
    tmp_path: Path,
    lifecycle: Literal["archived", "deleted", "needs_review", "ready"],
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr(f"focus-evidence-{lifecycle}-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, _account_id = await _bootstrap(
                    client,
                    email=f"focus-evidence-{lifecycle}@example.test",
                    workspace_name=f"Focus evidence {lifecycle}",
                )
                node_id, observation_id = await _capture(
                    client,
                    headers=headers,
                    name=f"{lifecycle.title()} before audio commit",
                )
                manifest, audio = _audio_manifest(node_id=node_id, observation_id=observation_id)
                created = await client.post(_FOCUS_UPLOAD_URL, headers=headers, json=manifest)
                assert created.status_code == 201, created.text

                async with app.state.session_factory() as session:
                    node = await session.get(Node, node_id)
                    assert node is not None
                    if lifecycle == "archived":
                        node.archived_at = datetime.now(UTC)
                        node.record_state = "archived"
                    else:
                        if lifecycle == "deleted":
                            node.deleted_at = datetime.now(UTC)
                        else:
                            node.record_state = lifecycle
                    await session.commit()

                rejected = await client.put(
                    created.json()["upload_url"],
                    headers={**headers, "Content-Type": "application/octet-stream"},
                    content=audio,
                )
                assert rejected.status_code == 409

                async with app.state.session_factory() as session:
                    node = await session.get(Node, node_id)
                    upload = await session.get(UploadSession, uuid.UUID(created.json()["id"]))
                    assert node is not None and upload is not None
                    assert node.version == 1
                    assert upload.status == "pending"
                    assert (
                        await session.scalar(
                            select(func.count(ObservationMedia.media_asset_id)).where(
                                ObservationMedia.workspace_id == workspace_id,
                                ObservationMedia.observation_id == observation_id,
                            )
                        )
                    ) == 0
                    assert (
                        await session.scalar(
                            select(func.count(MediaAsset.id)).where(
                                MediaAsset.workspace_id == workspace_id,
                                MediaAsset.sha256 == str(manifest["expected_sha256"]),
                            )
                        )
                    ) == 0
                expected_sha256 = str(manifest["expected_sha256"])
                final_path = (
                    tmp_path
                    / "workspaces"
                    / str(workspace_id)
                    / "originals"
                    / expected_sha256[:2]
                    / expected_sha256
                )
                assert not final_path.exists()
    finally:
        await _truncate()
