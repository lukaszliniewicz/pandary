"""Append-only client observations preserve prior catalogue evidence and state."""

import hashlib
import io
import os
import uuid
import wave
from datetime import UTC, datetime
from decimal import Decimal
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
    MediaAsset,
    Node,
    NodeFieldValue,
    NodeKind,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    TranscriptionJob,
    TranscriptionSetting,
    Workspace,
    WorkspaceMember,
)
from pandary.domain.bootstrap import seed_workspace_defaults
from pandary.main import create_app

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
            secret_key=SecretStr("node-observation-append-secret"),
        )
    )


async def _bootstrap(
    client: httpx.AsyncClient,
) -> tuple[dict[str, str], uuid.UUID, uuid.UUID]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "node-observation@example.test",
            "password": "a long observation password",
            "workspace_name": "Observation workshop",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return (
        {"X-CSRF-Token": body["csrf_token"]},
        uuid.UUID(body["workspace"]["id"]),
        uuid.UUID(body["account"]["id"]),
    )


async def _node(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    name: str,
) -> dict[str, Any]:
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
    client: httpx.AsyncClient,
    headers: dict[str, str],
    data: bytes,
    mime_type: str,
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
    committed = await client.put(
        f"/api/v1/media/uploads/{upload.json()['id']}",
        headers={**headers, "Content-Type": "application/octet-stream"},
        content=data,
    )
    assert committed.status_code == 200, committed.text
    return cast(str, committed.json()["media"]["id"])


def _wav_bytes() -> bytes:
    buffer = io.BytesIO()
    with wave.open(buffer, "wb") as audio:
        audio.setnchannels(1)
        audio.setsampwidth(2)
        audio.setframerate(16_000)
        audio.writeframes(b"\0\0" * 160)
    return buffer.getvalue()


async def _create_other_workspace_records(
    app: FastAPI,
    *,
    owner_id: uuid.UUID,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    workspace_id = uuid.uuid7()
    node_id = uuid.uuid7()
    media_id = uuid.uuid7()
    async with app.state.session_factory() as session:
        session.add(
            Workspace(
                id=workspace_id,
                owner_account_id=owner_id,
                name="Other observation workshop",
                slug=f"other-observations-{workspace_id.hex}",
            )
        )
        await session.flush()
        session.add(
            WorkspaceMember(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                account_id=owner_id,
                role="owner",
            )
        )
        await seed_workspace_defaults(session, workspace_id)
        kind = await session.scalar(
            select(NodeKind).where(
                NodeKind.workspace_id == workspace_id,
                NodeKind.stable_key == "item",
            )
        )
        assert kind is not None
        session.add(
            Node(
                id=node_id,
                workspace_id=workspace_id,
                kind_id=kind.id,
                created_by_account_id=owner_id,
                provisional_name="Foreign target",
            )
        )
        session.add(
            MediaAsset(
                id=media_id,
                workspace_id=workspace_id,
                sha256=uuid.uuid4().hex * 2,
                storage_key=f"integration/foreign/{media_id}",
                mime_type="image/jpeg",
                byte_size=8,
                status="available",
            )
        )
        await session.commit()
    return workspace_id, node_id, media_id


@pytest.mark.asyncio
async def test_text_and_ordered_batch_append_preserve_existing_state_and_replay_current_detail(
    tmp_path: Path,
) -> None:
    app = await _app(tmp_path)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers, workspace_id, _ = await _bootstrap(client)
            node = await _node(client, headers, "Append-only evidence")
            node_id = uuid.UUID(node["id"])

            original_observation_id = uuid.uuid7()
            original_operation_id = uuid.uuid7()
            original_text = "  original text as supplied\n"
            text_only = await client.post(
                f"/api/v1/nodes/{node_id}/observations",
                headers=headers,
                json={
                    "observation_id": str(original_observation_id),
                    "client_operation_id": str(original_operation_id),
                    "raw_user_text": original_text,
                },
            )
            assert text_only.status_code == 200, text_only.text
            assert text_only.json()["version"] == 2
            assert text_only.json()["observations"][0]["id"] == str(original_observation_id)
            assert text_only.json()["observations"][0]["kind"] == "note"
            assert text_only.json()["observations"][0]["raw_user_text"] == original_text

            first_photo = await _upload(
                client,
                headers,
                b"\xff\xd8\xff" + b"first-photo" * 12,
                "image/jpeg",
            )
            voice = await _upload(client, headers, _wav_bytes(), "audio/wav")
            second_photo = await _upload(
                client,
                headers,
                b"\xff\xd8\xff" + b"second-photo" * 12,
                "image/jpeg",
            )
            async with app.state.session_factory() as session:
                setting = await session.get(TranscriptionSetting, workspace_id)
                if setting is None:
                    session.add(
                        TranscriptionSetting(
                            workspace_id=workspace_id,
                            mode="local",
                            model_id="integration-asr",
                        )
                    )
                else:
                    setting.mode = "local"
                    setting.model_id = "integration-asr"
                session.add(
                    NodeFieldValue(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=node_id,
                        field_key="title",
                        value="Accepted before append",
                        source_kind="user",
                        confidence=Decimal("1.0"),
                        review_state="accepted",
                        is_current=True,
                    )
                )
                await session.commit()

            batch_observation_id = uuid.uuid7()
            batch_operation_id = uuid.uuid7()
            captured_at = "2026-10-12T10:30:00+02:00"
            batch_body = {
                "observation_id": str(batch_observation_id),
                "client_operation_id": str(batch_operation_id),
                "raw_user_text": "  photo and voice note  ",
                "media_asset_ids": [second_photo, voice, first_photo],
                "captured_at": captured_at,
            }
            batch = await client.post(
                f"/api/v1/nodes/{node_id}/observations",
                headers=headers,
                json=batch_body,
            )
            assert batch.status_code == 200, batch.text
            assert batch.json()["version"] == 3
            appended = next(
                item
                for item in batch.json()["observations"]
                if item["id"] == str(batch_observation_id)
            )
            assert appended["kind"] == "mixed"
            assert appended["raw_user_text"] == batch_body["raw_user_text"]
            assert datetime.fromisoformat(appended["captured_at"]) == datetime.fromisoformat(
                captured_at
            )
            assert [item["id"] for item in appended["media"]] == [
                second_photo,
                voice,
                first_photo,
            ]
            assert any(
                item["id"] == str(original_observation_id)
                and item["raw_user_text"] == original_text
                for item in batch.json()["observations"]
            )

            selected_cover = await client.put(
                f"/api/v1/nodes/{node_id}/representative-media",
                headers=headers,
                json={
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": 3,
                    "media_asset_id": first_photo,
                },
            )
            assert selected_cover.status_code == 200, selected_cover.text
            assert selected_cover.json()["representative_media_source"] == "manual"
            updated = await client.patch(
                f"/api/v1/nodes/{node_id}",
                headers=headers,
                json={
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": 4,
                    "description": "A queued catalogue edit advanced the node.",
                },
            )
            assert updated.status_code == 200, updated.text
            assert updated.json()["version"] == 5

            replay = await client.post(
                f"/api/v1/nodes/{node_id}/observations",
                headers=headers,
                json=batch_body,
            )
            assert replay.status_code == 200, replay.text
            assert replay.json()["version"] == 5
            assert replay.json()["description"] == "A queued catalogue edit advanced the node."
            assert replay.json()["representative_media_id"] == first_photo
            assert replay.json()["representative_media_source"] == "manual"
            assert (
                sum(
                    item["id"] == str(batch_observation_id)
                    for item in replay.json()["observations"]
                )
                == 1
            )

            async with app.state.session_factory() as session:
                accepted_title = await session.scalar(
                    select(NodeFieldValue).where(
                        NodeFieldValue.workspace_id == workspace_id,
                        NodeFieldValue.node_id == node_id,
                        NodeFieldValue.field_key == "title",
                        NodeFieldValue.is_current.is_(True),
                    )
                )
                assert accepted_title is not None
                assert accepted_title.value == "Accepted before append"
                assert accepted_title.review_state == "accepted"
                links = (
                    await session.scalars(
                        select(ObservationMedia)
                        .where(
                            ObservationMedia.workspace_id == workspace_id,
                            ObservationMedia.observation_id == batch_observation_id,
                        )
                        .order_by(ObservationMedia.position)
                    )
                ).all()
                assert [link.media_asset_id for link in links] == [
                    uuid.UUID(second_photo),
                    uuid.UUID(voice),
                    uuid.UUID(first_photo),
                ]
                assert [link.position for link in links] == [0, 1, 2]
                job_count = await session.scalar(
                    select(func.count(TranscriptionJob.id)).where(
                        TranscriptionJob.workspace_id == workspace_id,
                        TranscriptionJob.observation_id == batch_observation_id,
                    )
                )
                assert job_count == 1
                observation_count = await session.scalar(
                    select(func.count(Observation.id)).where(
                        Observation.workspace_id == workspace_id,
                        Observation.node_id == node_id,
                    )
                )
                assert observation_count == 2


@pytest.mark.asyncio
async def test_observation_and_operation_identity_conflicts_do_not_reveal_prior_content(
    tmp_path: Path,
) -> None:
    app = await _app(tmp_path)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers, workspace_id, owner_id = await _bootstrap(client)
            node = await _node(client, headers, "Identity conflicts")
            node_id = uuid.UUID(node["id"])
            prior_observation_id = uuid.uuid7()
            prior_operation_id = uuid.uuid7()
            prior_body = {
                "observation_id": str(prior_observation_id),
                "client_operation_id": str(prior_operation_id),
                "raw_user_text": "private prior text",
            }
            first = await client.post(
                f"/api/v1/nodes/{node_id}/observations", headers=headers, json=prior_body
            )
            assert first.status_code == 200, first.text

            changed_payload = await client.post(
                f"/api/v1/nodes/{node_id}/observations",
                headers=headers,
                json={**prior_body, "raw_user_text": "different text"},
            )
            assert changed_payload.status_code == 409
            assert "private prior text" not in changed_payload.text

            reused_observation_id = await client.post(
                f"/api/v1/nodes/{node_id}/observations",
                headers=headers,
                json={
                    "observation_id": str(prior_observation_id),
                    "client_operation_id": str(uuid.uuid7()),
                    "raw_user_text": "private prior text",
                },
            )
            assert reused_observation_id.status_code == 409
            assert "private prior text" not in reused_observation_id.text

            conflicting_operation_id = uuid.uuid7()
            direct_prior_id = uuid.uuid7()
            async with app.state.session_factory() as session:
                session.add(
                    Observation(
                        id=direct_prior_id,
                        workspace_id=workspace_id,
                        node_id=node_id,
                        kind="note",
                        raw_user_text="another private prior text",
                        barcode_value=None,
                        actor_account_id=owner_id,
                        client_operation_id=conflicting_operation_id,
                        captured_at=None,
                        received_at=datetime.now(UTC),
                    )
                )
                session.add(
                    ObservationNodeLink(
                        workspace_id=workspace_id,
                        observation_id=direct_prior_id,
                        node_id=node_id,
                        role="later",
                        source_kind="user",
                    )
                )
                await session.commit()
            operation_collision = await client.post(
                f"/api/v1/nodes/{node_id}/observations",
                headers=headers,
                json={
                    "observation_id": str(uuid.uuid7()),
                    "client_operation_id": str(conflicting_operation_id),
                    "raw_user_text": "not the stored content",
                },
            )
            assert operation_collision.status_code == 409
            assert "another private prior text" not in operation_collision.text

            (
                foreign_workspace_id,
                foreign_node_id,
                foreign_media_id,
            ) = await _create_other_workspace_records(app, owner_id=owner_id)
            cross_workspace_id = uuid.uuid7()
            async with app.state.session_factory() as session:
                session.add(
                    Observation(
                        id=cross_workspace_id,
                        workspace_id=foreign_workspace_id,
                        node_id=foreign_node_id,
                        kind="note",
                        raw_user_text="unrelated",
                        barcode_value=None,
                        actor_account_id=owner_id,
                        client_operation_id=uuid.uuid7(),
                        captured_at=None,
                        received_at=datetime.now(UTC),
                    )
                )
                session.add(
                    ObservationNodeLink(
                        workspace_id=foreign_workspace_id,
                        observation_id=cross_workspace_id,
                        node_id=foreign_node_id,
                        role="later",
                        source_kind="user",
                    )
                )
                await session.commit()

            foreign_id_reuse = await client.post(
                f"/api/v1/nodes/{node_id}/observations",
                headers=headers,
                json={
                    "observation_id": str(cross_workspace_id),
                    "client_operation_id": str(uuid.uuid7()),
                    "raw_user_text": "new content",
                },
            )
            assert foreign_id_reuse.status_code == 409
            assert str(foreign_media_id) not in foreign_id_reuse.text


@pytest.mark.asyncio
async def test_scope_media_lifecycle_and_missing_failures_are_atomic(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers, workspace_id, owner_id = await _bootstrap(client)
            node = await _node(client, headers, "Scope and lifecycle")
            node_id = uuid.UUID(node["id"])
            valid_media_id = await _upload(
                client,
                headers,
                b"\xff\xd8\xff" + b"valid-media" * 12,
                "image/jpeg",
            )
            _, foreign_node_id, foreign_media_id = await _create_other_workspace_records(
                app,
                owner_id=owner_id,
            )
            quarantined_media_id = uuid.uuid7()
            async with app.state.session_factory() as session:
                session.add(
                    MediaAsset(
                        id=quarantined_media_id,
                        workspace_id=workspace_id,
                        sha256=uuid.uuid4().hex * 2,
                        storage_key=f"integration/quarantined/{quarantined_media_id}",
                        mime_type="image/jpeg",
                        byte_size=8,
                        status="quarantined",
                    )
                )
                await session.commit()

            for invalid_media_id in (
                str(foreign_media_id),
                str(quarantined_media_id),
                str(uuid.uuid7()),
            ):
                observation_id = uuid.uuid7()
                operation_id = uuid.uuid7()
                rejected = await client.post(
                    f"/api/v1/nodes/{node_id}/observations",
                    headers=headers,
                    json={
                        "observation_id": str(observation_id),
                        "client_operation_id": str(operation_id),
                        "raw_user_text": "valid text cannot make invalid media usable",
                        "media_asset_ids": [valid_media_id, invalid_media_id],
                    },
                )
                assert rejected.status_code == 422
                assert str(invalid_media_id) not in rejected.text
                async with app.state.session_factory() as session:
                    assert (
                        await session.scalar(
                            select(Observation.id).where(
                                Observation.workspace_id == workspace_id,
                                Observation.id == observation_id,
                            )
                        )
                    ) is None
                    association_count = await session.scalar(
                        select(func.count(ObservationMedia.media_asset_id)).where(
                            ObservationMedia.workspace_id == workspace_id,
                            ObservationMedia.observation_id == observation_id,
                        )
                    )
                    assert association_count == 0

            foreign_target = await client.post(
                f"/api/v1/nodes/{foreign_node_id}/observations",
                headers=headers,
                json={
                    "observation_id": str(uuid.uuid7()),
                    "client_operation_id": str(uuid.uuid7()),
                    "raw_user_text": "cross-workspace target",
                },
            )
            assert foreign_target.status_code == 404
            assert str(foreign_node_id) not in foreign_target.text

            archived_node = await _node(client, headers, "Archived target")
            archived = await client.post(
                f"/api/v1/nodes/{archived_node['id']}/archive",
                headers=headers,
                params={"expected_version": 1, "operation_id": str(uuid.uuid7())},
            )
            assert archived.status_code == 200, archived.text
            archive_append = await client.post(
                f"/api/v1/nodes/{archived_node['id']}/observations",
                headers=headers,
                json={
                    "observation_id": str(uuid.uuid7()),
                    "client_operation_id": str(uuid.uuid7()),
                    "raw_user_text": "not attached to archived node",
                },
            )
            assert archive_append.status_code == 409

            deleted_node = await _node(client, headers, "Deleted target")
            deleted = await client.post(
                f"/api/v1/nodes/{deleted_node['id']}/tombstone",
                headers=headers,
                params={"expected_version": 1, "operation_id": str(uuid.uuid7())},
            )
            assert deleted.status_code == 200, deleted.text
            deleted_append = await client.post(
                f"/api/v1/nodes/{deleted_node['id']}/observations",
                headers=headers,
                json={
                    "observation_id": str(uuid.uuid7()),
                    "client_operation_id": str(uuid.uuid7()),
                    "raw_user_text": "not attached to deleted node",
                },
            )
            assert deleted_append.status_code == 404

            missing = await client.post(
                f"/api/v1/nodes/{uuid.uuid7()}/observations",
                headers=headers,
                json={
                    "observation_id": str(uuid.uuid7()),
                    "client_operation_id": str(uuid.uuid7()),
                    "raw_user_text": "not attached to missing node",
                },
            )
            assert missing.status_code == 404


@pytest.mark.asyncio
async def test_completed_append_replays_after_the_record_was_archived(tmp_path: Path) -> None:
    """A replay is the stored answer to a success, not a new edit of an archive."""

    app = await _app(tmp_path)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers, _workspace_id, _account_id = await _bootstrap(client)
            node = await _node(client, headers, "Archived after append")
            node_id = node["id"]
            body = {
                "observation_id": str(uuid.uuid7()),
                "client_operation_id": str(uuid.uuid7()),
                "raw_user_text": "recorded before archiving",
            }
            appended = await client.post(
                f"/api/v1/nodes/{node_id}/observations", headers=headers, json=body
            )
            assert appended.status_code == 200, appended.text
            archived = await client.post(
                f"/api/v1/nodes/{node_id}/archive",
                headers=headers,
                params={"expected_version": appended.json()["version"]},
            )
            assert archived.status_code == 200, archived.text
            blocked = await client.post(
                f"/api/v1/nodes/{node_id}/observations",
                headers=headers,
                json={
                    "observation_id": str(uuid.uuid7()),
                    "client_operation_id": str(uuid.uuid7()),
                    "raw_user_text": "new evidence after archiving",
                },
            )
            assert blocked.status_code == 409

            replay = await client.post(
                f"/api/v1/nodes/{node_id}/observations", headers=headers, json=body
            )
            assert replay.status_code == 200, replay.text
            assert replay.json()["id"] == node_id
            assert replay.json()["record_state"] == "archived"
