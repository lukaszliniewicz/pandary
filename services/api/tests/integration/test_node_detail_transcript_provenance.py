from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    MediaAsset,
    NodeFieldValue,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    Workspace,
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


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


async def _create_node(
    client: httpx.AsyncClient,
    *,
    csrf_token: str,
    name: str | None = "Transcript evidence fixture",
    description: str | None = None,
) -> uuid.UUID:
    response = await client.post(
        "/api/v1/nodes",
        headers={"X-CSRF-Token": csrf_token},
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": "item",
            "provisional_name": name,
            "description": description,
        },
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["id"])


@pytest.mark.asyncio
async def test_node_detail_exposes_bounded_transcript_provenance_without_leaking_workspaces(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-detail-transcript-provenance-secret"),
        )
    )
    base_time = datetime(2026, 8, 13, tzinfo=UTC)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "transcript-provenance@example.test",
                        "password": "a long transcript provenance password",
                        "workspace_name": "Transcript provenance",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                bootstrap_body = bootstrap.json()
                workspace_id = uuid.UUID(bootstrap_body["workspace"]["id"])
                account_id = uuid.UUID(bootstrap_body["account"]["id"])
                node_id = await _create_node(client, csrf_token=bootstrap_body["csrf_token"])

                note_observation_id = uuid.uuid7()
                audio_observation_id = uuid.uuid7()
                generated_id = uuid.uuid7()
                corrected_id = uuid.uuid7()
                foreign_workspace_id = uuid.uuid7()
                audio_asset_id = uuid.uuid7()
                async with app.state.session_factory() as session:
                    session.add_all(
                        [
                            Observation(
                                id=note_observation_id,
                                workspace_id=workspace_id,
                                node_id=node_id,
                                kind="note",
                                raw_user_text="The label says: battery printer.",
                                actor_account_id=account_id,
                                client_operation_id=uuid.uuid7(),
                                source_metadata={},
                            ),
                            Observation(
                                id=audio_observation_id,
                                workspace_id=workspace_id,
                                node_id=node_id,
                                kind="audio",
                                raw_user_text=None,
                                actor_account_id=account_id,
                                client_operation_id=uuid.uuid7(),
                                source_metadata={},
                            ),
                            ObservationNodeLink(
                                workspace_id=workspace_id,
                                observation_id=note_observation_id,
                                node_id=node_id,
                                role="origin",
                                source_kind="capture",
                            ),
                            ObservationNodeLink(
                                workspace_id=workspace_id,
                                observation_id=audio_observation_id,
                                node_id=node_id,
                                role="later",
                                source_kind="capture",
                            ),
                            MediaAsset(
                                id=audio_asset_id,
                                workspace_id=workspace_id,
                                sha256="a" * 64,
                                storage_key="node-detail-transcript-provenance/audio.ogg",
                                mime_type="audio/ogg",
                                byte_size=42,
                                status="available",
                                derivation={},
                            ),
                            Workspace(
                                id=foreign_workspace_id,
                                owner_account_id=account_id,
                                name="Transcript provenance foreign workspace",
                                slug="transcript-provenance-foreign",
                            ),
                        ]
                    )
                    await session.flush()
                    session.add(
                        ObservationMedia(
                            workspace_id=workspace_id,
                            observation_id=audio_observation_id,
                            media_asset_id=audio_asset_id,
                            role="original",
                            position=0,
                        )
                    )

                    lifecycle_states = (
                        "proposed",
                        "accepted",
                        "edited",
                        "rejected",
                        "superseded",
                    )
                    session.add_all(
                        [
                            NodeFieldValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=node_id,
                                field_key="transcription",
                                value=f"Earlier transcript {index}",
                                source_kind="user",
                                confidence=None,
                                review_state=lifecycle_states[index % len(lifecycle_states)],
                                is_current=False,
                                created_at=base_time + timedelta(seconds=index),
                            )
                            for index in range(19)
                        ]
                    )
                    session.add_all(
                        [
                            NodeFieldValue(
                                id=generated_id,
                                workspace_id=workspace_id,
                                node_id=node_id,
                                field_key="transcription",
                                value="Generated audio transcription",
                                source_kind="model",
                                confidence=Decimal("0.83"),
                                review_state="superseded",
                                evidence_observation_id=audio_observation_id,
                                stage_run_id=None,
                                supersedes_id=None,
                                is_current=False,
                                created_at=base_time + timedelta(seconds=19),
                            ),
                            NodeFieldValue(
                                id=corrected_id,
                                workspace_id=workspace_id,
                                node_id=node_id,
                                field_key="transcription",
                                value="Corrected: battery printer",
                                source_kind="user",
                                confidence=None,
                                review_state="edited",
                                evidence_observation_id=note_observation_id,
                                stage_run_id=None,
                                supersedes_id=generated_id,
                                is_current=True,
                                created_at=base_time + timedelta(seconds=20),
                            ),
                            NodeFieldValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=node_id,
                                field_key="transcription",
                                value={"not": "a transcript string"},
                                source_kind="model",
                                confidence=Decimal("0.5"),
                                review_state="rejected",
                                is_current=False,
                                created_at=base_time + timedelta(seconds=21),
                            ),
                            NodeFieldValue(
                                id=uuid.uuid7(),
                                workspace_id=foreign_workspace_id,
                                node_id=node_id,
                                field_key="transcription",
                                value="Foreign workspace transcript",
                                source_kind="model",
                                confidence=Decimal("0.99"),
                                review_state="accepted",
                                is_current=False,
                                created_at=base_time + timedelta(seconds=22),
                            ),
                        ]
                    )
                    await session.commit()

                detail = await client.get(f"/api/v1/nodes/{node_id}")
                assert detail.status_code == 200, detail.text
                body = detail.json()

                observations = {
                    observation["id"]: observation for observation in body["observations"]
                }
                assert observations[str(note_observation_id)]["raw_user_text"] == (
                    "The label says: battery printer."
                )
                assert observations[str(audio_observation_id)]["kind"] == "audio"
                assert observations[str(audio_observation_id)]["media"] == [
                    {
                        "id": str(audio_asset_id),
                        "mime_type": "audio/ogg",
                        "byte_size": 42,
                        "width": None,
                        "height": None,
                        "role": "original",
                        "position": 0,
                        "url": f"/api/v1/media/assets/{audio_asset_id}",
                    }
                ]

                assert body["transcript_history_count"] == 21
                assert body["transcript_history_truncated"] is True
                history = body["transcript_history"]
                assert len(history) == 20
                assert [entry["value"] for entry in history] == [
                    *(f"Earlier transcript {index}" for index in range(1, 19)),
                    "Generated audio transcription",
                    "Corrected: battery printer",
                ]
                assert "Foreign workspace transcript" not in str(history)
                assert all(isinstance(entry["value"], str) for entry in history)
                assert {entry["review_state"] for entry in history} == {
                    "proposed",
                    "accepted",
                    "edited",
                    "rejected",
                    "superseded",
                }

                generated, correction = history[-2:]
                assert generated["id"] == str(generated_id)
                assert generated["observation_id"] == str(audio_observation_id)
                assert generated["source_kind"] == "model"
                assert generated["confidence"] == 0.83
                assert generated["review_state"] == "superseded"
                assert generated["stage_run_id"] is None
                assert generated["supersedes_id"] is None
                assert generated["is_current"] is False
                assert generated["transcript_kind"] == "generated"
                assert datetime.fromisoformat(generated["created_at"].replace("Z", "+00:00")) == (
                    base_time + timedelta(seconds=19)
                )
                assert correction["id"] == str(corrected_id)
                assert correction["observation_id"] == str(note_observation_id)
                assert correction["source_kind"] == "user"
                assert correction["confidence"] is None
                assert correction["review_state"] == "edited"
                assert correction["stage_run_id"] is None
                assert correction["supersedes_id"] == str(generated_id)
                assert correction["is_current"] is True
                assert correction["transcript_kind"] == "user_correction"
                assert datetime.fromisoformat(correction["created_at"].replace("Z", "+00:00")) == (
                    base_time + timedelta(seconds=20)
                )

                current_transcription = next(
                    value for value in body["field_values"] if value["field_key"] == "transcription"
                )
                assert current_transcription["id"] == str(corrected_id)
                assert current_transcription["evidence_observation_id"] == str(note_observation_id)
                assert current_transcription["stage_run_id"] is None
                assert current_transcription["supersedes_id"] == str(generated_id)
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_node_detail_keeps_proposed_core_fields_out_of_canonical_projection(
    tmp_path: Path,
) -> None:
    """Proposals stay review-visible without masquerading as server-canonical fields."""

    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-detail-canonical-projection-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "canonical-projection@example.test",
                        "password": "a long canonical projection password",
                        "workspace_name": "Canonical projection",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                bootstrap_body = bootstrap.json()
                workspace_id = uuid.UUID(bootstrap_body["workspace"]["id"])
                csrf_token = bootstrap_body["csrf_token"]
                canonical_id = await _create_node(
                    client,
                    csrf_token=csrf_token,
                    description="Canonical server description",
                )

                proposed_values = [
                    ("title", "Model hallucinated title", "0.71"),
                    ("description", "Model hallucinated description", "0.63"),
                    ("ocr", "Unclassified photo", "0.54"),
                    ("transcription", "Unclassified photo", "0.49"),
                ]
                proposal_ids: dict[str, uuid.UUID] = {}
                async with app.state.session_factory() as session:
                    for field_key, value, confidence in proposed_values:
                        proposal_id = uuid.uuid7()
                        proposal_ids[field_key] = proposal_id
                        session.add(
                            NodeFieldValue(
                                id=proposal_id,
                                workspace_id=workspace_id,
                                node_id=canonical_id,
                                field_key=field_key,
                                value=value,
                                source_kind="model",
                                confidence=Decimal(confidence),
                                review_state="proposed",
                                is_current=True,
                            )
                        )
                    await session.commit()

                detail = await client.get(f"/api/v1/nodes/{canonical_id}")
                assert detail.status_code == 200, detail.text
                body = detail.json()
                assert body["provisional_name"] == "Transcript evidence fixture"
                assert body["description"] == "Canonical server description"
                fields = {field["field_key"]: field for field in body["field_values"]}
                assert set(fields) == {field_key for field_key, _, _ in proposed_values}
                for field_key, value, confidence in proposed_values:
                    assert fields[field_key]["id"] == str(proposal_ids[field_key])
                    assert fields[field_key]["value"] == value
                    assert fields[field_key]["source_kind"] == "model"
                    assert fields[field_key]["confidence"] == float(confidence)
                    assert fields[field_key]["review_state"] == "proposed"

                fallback_id = await _create_node(client, csrf_token=csrf_token, name=None)
                accepted_title_id = uuid.uuid7()
                accepted_description_id = uuid.uuid7()
                async with app.state.session_factory() as session:
                    session.add_all(
                        [
                            NodeFieldValue(
                                id=accepted_title_id,
                                workspace_id=workspace_id,
                                node_id=fallback_id,
                                field_key="title",
                                value="Accepted historical title",
                                source_kind="model",
                                confidence=Decimal("0.91"),
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeFieldValue(
                                id=accepted_description_id,
                                workspace_id=workspace_id,
                                node_id=fallback_id,
                                field_key="description",
                                value="Accepted historical description",
                                source_kind="model",
                                confidence=Decimal("0.88"),
                                review_state="edited",
                                is_current=True,
                            ),
                        ]
                    )
                    await session.commit()

                fallback_detail = await client.get(f"/api/v1/nodes/{fallback_id}")
                assert fallback_detail.status_code == 200, fallback_detail.text
                fallback_body = fallback_detail.json()
                assert fallback_body["provisional_name"] == "Accepted historical title"
                assert fallback_body["description"] == "Accepted historical description"
    finally:
        await _truncate()
