"""A synced note reaches the independent transcription queue and review."""

import asyncio
import hashlib
import io
import os
import uuid
import wave
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import inspect as sa_inspect
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import NodeFieldValue, Observation, OutboxEvent, TranscriptionJob
from pandary.main import create_app
from pandary.processing import local_asr
from pandary.worker import _handle_event

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


@pytest.mark.asyncio
async def test_synced_audio_transcribes_without_processing_profile_and_enters_review(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()

    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("transcription-capture-secret"),
    )
    app = create_app(settings)

    async def transcribe_fixture(*, audio_path: Path, settings: Settings) -> str:
        assert await asyncio.to_thread(audio_path.is_file)
        assert settings.media_root == tmp_path
        return "The blue toolbox is on the shelf."

    monkeypatch.setattr(local_asr, "transcribe_local", transcribe_fixture)

    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            bootstrap = await client.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "transcription@example.test",
                    "password": "a long transcription password",
                    "workspace_name": "Audio workshop",
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}

            local_settings = {
                "mode": "local",
                "model_id": None,
                "provider_connection_id": None,
                "expected_version": 0,
            }
            configured = await client.put(
                "/api/v1/transcription/settings",
                headers=headers,
                json=local_settings,
            )
            assert configured.status_code == 200, configured.text
            assert configured.json()["model_id"] == "parakeet-tdt-0.6b-v3-q8_0"
            assert configured.json()["version"] == 1

            stale_replay = await client.put(
                "/api/v1/transcription/settings",
                headers=headers,
                json=local_settings,
            )
            assert stale_replay.status_code == 409, stale_replay.text
            settings_after_replay = await client.get("/api/v1/transcription/settings")
            assert settings_after_replay.status_code == 200, settings_after_replay.text
            assert settings_after_replay.json()["version"] == 1

            accepted_settings_update = await client.put(
                "/api/v1/transcription/settings",
                headers=headers,
                json={**local_settings, "expected_version": 1},
            )
            assert accepted_settings_update.status_code == 200, accepted_settings_update.text
            assert accepted_settings_update.json()["version"] == 2

            entry_id, node_id, observation_id = uuid.uuid7(), uuid.uuid7(), uuid.uuid7()
            ingested = await client.post(
                "/api/v1/ingestion-batches",
                headers=headers,
                json={
                    "processing_intent": "none",
                    "mode": "loose_item",
                    "entries": [
                        {
                            "id": str(entry_id),
                            "client_entry_id": str(uuid.uuid7()),
                            "node_id": str(node_id),
                            "observation_id": str(observation_id),
                            "kind": "audio",
                            "node_kind_key": "item",
                            "provisional_name": "Blue toolbox",
                            "expected_upload_count": 1,
                        }
                    ],
                },
            )
            assert ingested.status_code == 201, ingested.text

            wav = io.BytesIO()
            with wave.open(wav, "wb") as writer:
                writer.setnchannels(1)
                writer.setsampwidth(2)
                writer.setframerate(16_000)
                writer.writeframes(b"\x00\x00" * 160)
            audio = wav.getvalue()
            upload = await client.post(
                "/api/v1/media/uploads",
                headers=headers,
                json={
                    "client_upload_id": str(uuid.uuid7()),
                    "ingestion_entry_id": str(entry_id),
                    "expected_sha256": hashlib.sha256(audio).hexdigest(),
                    "expected_size": len(audio),
                    "mime_type": "audio/wav",
                },
            )
            assert upload.status_code == 201, upload.text
            committed = await client.put(
                f"/api/v1/media/uploads/{upload.json()['id']}",
                headers={**headers, "Content-Type": "application/octet-stream"},
                content=audio,
            )
            assert committed.status_code == 200, committed.text

            listed = await client.get("/api/v1/transcription/jobs")
            assert listed.status_code == 200, listed.text
            assert len(listed.json()["items"]) == 1
            assert listed.json()["items"][0]["state"] == "queued"

            # Paging (M2b): a second job on its own observation lands on page two.
            async with app.state.session_factory() as session:
                job_row = await session.scalar(select(TranscriptionJob))
                assert job_row is not None
                observation_row = await session.get(Observation, job_row.observation_id)
                assert observation_row is not None
                observation_clone = Observation(
                    **{
                        attribute.key: getattr(observation_row, attribute.key)
                        for attribute in sa_inspect(Observation).column_attrs
                    }
                )
                observation_clone.id = uuid.uuid7()
                observation_clone.client_operation_id = uuid.uuid7()
                session.add(observation_clone)
                await session.flush()
                job_clone = TranscriptionJob(
                    **{
                        attribute.key: getattr(job_row, attribute.key)
                        for attribute in sa_inspect(TranscriptionJob).column_attrs
                    }
                )
                job_clone.id = uuid.uuid7()
                job_clone.observation_id = observation_clone.id
                session.add(job_clone)
                await session.commit()
                clone_ids = (job_clone.id, observation_clone.id)
            first_page = await client.get("/api/v1/transcription/jobs", params={"limit": 1})
            assert first_page.status_code == 200, first_page.text
            assert first_page.json()["total"] == 2
            assert first_page.json()["has_more"] is True
            second_page = await client.get(
                "/api/v1/transcription/jobs",
                params={"limit": 1, "cursor": first_page.json()["next_cursor"]},
            )
            assert second_page.status_code == 200, second_page.text
            assert second_page.json()["has_more"] is False
            assert {
                first_page.json()["items"][0]["id"],
                second_page.json()["items"][0]["id"],
            } == {str(job_row.id), str(clone_ids[0])}
            async with app.state.session_factory() as session:
                for model, row_id in zip((TranscriptionJob, Observation), clone_ids, strict=True):
                    row = await session.get(model, row_id)
                    assert row is not None
                    await session.delete(row)
                    await session.commit()
            processing_runs = await client.get("/api/v1/processing-runs")
            assert processing_runs.status_code == 200, processing_runs.text
            assert processing_runs.json()["runs"] == []

            async with app.state.session_factory() as session:
                event = await session.scalar(
                    select(OutboxEvent).where(OutboxEvent.topic == "transcription.run")
                )
                assert event is not None
                await _handle_event(session, event, runtime_settings=settings)

            async with app.state.session_factory() as session:
                job = await session.scalar(
                    select(TranscriptionJob).where(
                        TranscriptionJob.observation_id == observation_id
                    )
                )
                assert job is not None and job.state == "succeeded"
                transcript = await session.scalar(
                    select(NodeFieldValue).where(
                        NodeFieldValue.node_id == node_id,
                        NodeFieldValue.field_key == "transcription",
                        NodeFieldValue.is_current.is_(True),
                    )
                )
                assert transcript is not None
                assert transcript.value == "The blue toolbox is on the shelf."
                assert transcript.source_kind == "asr"
                assert transcript.review_state == "proposed"

            detail = await client.get(f"/api/v1/nodes/{node_id}")
            assert detail.status_code == 200, detail.text
            assert detail.json()["transcript_history"][0]["transcript_kind"] == "generated"

            async with app.state.session_factory() as session:
                job = await session.scalar(
                    select(TranscriptionJob).where(
                        TranscriptionJob.observation_id == observation_id
                    )
                )
                assert job is not None and job.state == "succeeded"
                job_identity = (
                    job.id,
                    job.node_id,
                    job.observation_id,
                    job.media_asset_id,
                    job.provider_mode,
                    job.model_id,
                    job.provider_connection_id,
                    dict(job.config_snapshot),
                )
                assert job.provider_mode == "local"
                assert job.provider_connection_id is None
                assert job.config_snapshot["mode"] == "local"
                assert job.config_snapshot["settings_version"] == 2
                assert job.config_snapshot["provider_connection_id"] is None
                job_id = job.id
                initial_events = list(
                    (
                        await session.scalars(
                            select(OutboxEvent).where(OutboxEvent.topic == "transcription.run")
                        )
                    ).all()
                )
                assert all(event.aggregate_id == job.id for event in initial_events)
                initial_event_keys = {outbox_event.event_key for outbox_event in initial_events}
                assert len(initial_event_keys) == 1
                assert initial_event_keys == {f"transcription:{job.id}:initial"}

            async def seed_terminal_failure(previous_state: str) -> None:
                # Seed only the failure metadata consumed by the retry route. The accepted job
                # above ran through the mocked local ASR path; this does not simulate or prove
                # delivery to a live remote provider.
                async with app.state.session_factory() as session:
                    failed_job = await session.scalar(
                        select(TranscriptionJob).where(
                            TranscriptionJob.observation_id == observation_id
                        )
                    )
                    assert failed_job is not None and failed_job.state == previous_state
                    failure_time = datetime.now(UTC)
                    failed_job.state = "failed"
                    failed_job.failure_code = "provider_outcome_unknown"
                    failed_job.attempts = max(failed_job.attempts, 1)
                    failed_job.started_at = failure_time
                    failed_job.completed_at = failure_time
                    await session.commit()

            async def assert_retry_reset(expected_event_count: int) -> set[str]:
                async with app.state.session_factory() as session:
                    retried_job = await session.scalar(
                        select(TranscriptionJob).where(
                            TranscriptionJob.observation_id == observation_id
                        )
                    )
                    assert retried_job is not None
                    assert retried_job.state == "queued"
                    assert retried_job.attempts == 0
                    assert retried_job.failure_code is None
                    assert retried_job.started_at is None
                    assert retried_job.completed_at is None
                    assert (
                        retried_job.id,
                        retried_job.node_id,
                        retried_job.observation_id,
                        retried_job.media_asset_id,
                        retried_job.provider_mode,
                        retried_job.model_id,
                        retried_job.provider_connection_id,
                        dict(retried_job.config_snapshot),
                    ) == job_identity
                    retry_events = list(
                        (
                            await session.scalars(
                                select(OutboxEvent).where(OutboxEvent.topic == "transcription.run")
                            )
                        ).all()
                    )
                    assert all(
                        outbox_event.aggregate_id == retried_job.id for outbox_event in retry_events
                    )
                    retry_event_keys = {outbox_event.event_key for outbox_event in retry_events}
                    assert len(retry_event_keys) == expected_event_count
                    assert initial_event_keys <= retry_event_keys
                    assert len(
                        [key for key in retry_event_keys if ":manual:" in key]
                    ) == expected_event_count - len(initial_event_keys)
                    return retry_event_keys

            retry_path = f"/api/v1/transcription/jobs/{job_id}/retry"
            await seed_terminal_failure(previous_state="succeeded")
            first_retry = await client.post(retry_path, headers=headers)
            assert first_retry.status_code == 200, first_retry.text
            first_retry_view = first_retry.json()
            assert first_retry_view["id"] == str(job_id)
            assert first_retry_view["state"] == "queued"
            assert first_retry_view["attempts"] == 0
            assert first_retry_view["failure_code"] is None
            first_retry_event_keys = await assert_retry_reset(expected_event_count=2)
            first_manual_event_keys = first_retry_event_keys - initial_event_keys
            assert len(first_manual_event_keys) == 1
            first_manual_event_key = next(iter(first_manual_event_keys))
            assert first_manual_event_key.startswith(f"transcription:{job_id}:manual:")

            duplicate_retry = await client.post(retry_path, headers=headers)
            assert duplicate_retry.status_code == 409, duplicate_retry.text
            after_duplicate_event_keys = await assert_retry_reset(expected_event_count=2)
            assert after_duplicate_event_keys == first_retry_event_keys

            await seed_terminal_failure(previous_state="queued")
            second_retry = await client.post(retry_path, headers=headers)
            assert second_retry.status_code == 200, second_retry.text
            second_retry_view = second_retry.json()
            assert second_retry_view["id"] == str(job_id)
            assert second_retry_view["state"] == "queued"
            assert second_retry_view["attempts"] == 0
            assert second_retry_view["failure_code"] is None
            second_retry_event_keys = await assert_retry_reset(expected_event_count=3)
            second_manual_event_keys = second_retry_event_keys - first_retry_event_keys
            assert len(second_manual_event_keys) == 1
            second_manual_event_key = next(iter(second_manual_event_keys))
            assert second_manual_event_key.startswith(f"transcription:{job_id}:manual:")
            assert second_manual_event_key != first_manual_event_key
