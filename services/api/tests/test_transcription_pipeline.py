"""Focused ASR configuration, adapter, and review invariants."""

import hashlib
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

import httpx
import pytest
from fastapi import HTTPException
from sqlalchemy.dialects import postgresql

from pandary import worker as worker_module
from pandary.api.transcription import (
    TranscriptionJobStart,
    TranscriptionSettingsUpdate,
    _settings_view,
    list_transcription_jobs,
    put_transcription_settings,
    retry_transcription_job,
    start_transcription_job,
)
from pandary.db.models import (
    MediaAsset,
    Node,
    NodeFieldValue,
    OutboxEvent,
    ProviderConnection,
    TranscriptionJob,
)
from pandary.outbox import MAX_ATTEMPTS as OUTBOX_MAX_ATTEMPTS
from pandary.outbox import OutboxDeliveryError, SafeDeliveryFailure
from pandary.processing import transcription as transcription_module
from pandary.processing.engine import _stage_evidence
from pandary.processing.scheduling import release_pending_runs_for_entry
from pandary.processing.transcription import (
    TranscriptionFailure,
    _persist_transcript_field,
    execute_transcription_job,
    fail_transcription_delivery,
    queue_transcription_job,
    transcribe_remote,
    validated_transcription_base_url,
)


@pytest.mark.asyncio
async def test_remote_adapter_posts_multipart_audio_without_redirects(tmp_path: Path) -> None:
    audio = tmp_path / "spoken.wav"
    audio.write_bytes(b"RIFF example audio")
    requests: list[httpx.Request] = []

    async def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        body = await request.aread()
        assert b'name="model"\r\n\r\nvoice-model' in body
        assert b'name="file"; filename="spoken.wav"' in body
        assert b"RIFF example audio" in body
        return httpx.Response(200, json={"text": " Spoken words. "})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        transcript = await transcribe_remote(
            client=client,
            audio_path=audio,
            mime_type="audio/wav",
            base_url="https://example.test/v1",
            model_id="voice-model",
            bearer_token="secret-token",
        )

    assert transcript == "Spoken words."
    assert len(requests) == 1
    assert requests[0].url.path == "/v1/audio/transcriptions"
    assert requests[0].headers["authorization"] == "Bearer secret-token"


@pytest.mark.asyncio
async def test_remote_adapter_omits_authorization_for_no_auth_lan(tmp_path: Path) -> None:
    audio = tmp_path / "spoken.wav"
    audio.write_bytes(b"RIFF example audio")

    async def handler(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        assert request.url.path == "/v1/audio/transcriptions"
        assert b"RIFF example audio" in await request.aread()
        return httpx.Response(200, json={"text": "LAN transcript"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        transcript = await transcribe_remote(
            client=client,
            audio_path=audio,
            mime_type="audio/wav",
            base_url="http://192.168.1.10:8000/v1",
            model_id="lan-asr",
            bearer_token=None,
        )
    assert transcript == "LAN transcript"


@pytest.mark.asyncio
async def test_remote_adapter_rejects_empty_and_redirect_response(tmp_path: Path) -> None:
    audio = tmp_path / "spoken.wav"
    audio.write_bytes(b"RIFF")
    for response in (
        httpx.Response(200, json={"text": "  "}),
        httpx.Response(302, headers={"location": "https://elsewhere.test"}),
    ):
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda _, fixed=response: fixed)
        ) as client:
            with pytest.raises(TranscriptionFailure):
                await transcribe_remote(
                    client=client,
                    audio_path=audio,
                    mime_type="audio/wav",
                    base_url="https://example.test/v1",
                    model_id="voice-model",
                    bearer_token="secret-token",
                )


def test_default_mode_off_and_provider_base_url_validation() -> None:
    assert _settings_view(None).model_dump() == {
        "mode": "off",
        "model_id": None,
        "provider_connection_id": None,
        "version": 0,
        "local_model_id": "parakeet-tdt-0.6b-v3-q8_0",
    }
    provider = ProviderConnection(
        id=uuid.uuid7(),
        workspace_id=uuid.uuid7(),
        provider_type="openai",
        auth_strategy="api_key",
        base_url=None,
        transport_settings={},
    )
    assert validated_transcription_base_url(provider) == "https://api.openai.com/v1"
    provider.base_url = "https://user:password@example.test/v1"
    with pytest.raises(ValueError, match="provider_base_url_invalid"):
        validated_transcription_base_url(provider)


@pytest.mark.asyncio
async def test_remote_setting_rejects_provider_outside_workspace() -> None:
    session = SimpleNamespace(
        scalar=AsyncMock(side_effect=[object(), None]),
        get=AsyncMock(return_value=None),
    )
    principal = SimpleNamespace(workspace_id=uuid.uuid7())
    with pytest.raises(HTTPException) as raised:
        await put_transcription_settings(
            TranscriptionSettingsUpdate(
                mode="remote",
                model_id="asr-model",
                provider_connection_id=uuid.uuid7(),
                expected_version=0,
            ),
            principal,
            session,
        )
    assert raised.value.status_code == 422
    assert "provider_connections.workspace_id" in str(session.scalar.call_args_list[1].args[0])


@pytest.mark.asyncio
async def test_remote_setting_accepts_draft_no_auth_lan_but_rejects_retired_and_openai() -> None:
    workspace_id = uuid.uuid7()
    provider = ProviderConnection(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        provider_type="openai_compatible",
        auth_strategy="none",
        base_url="http://192.168.1.10:8000/v1",
        transport_settings={"allow_private_network": True},
        lifecycle_state="draft",
        credential_ciphertext=None,
    )
    principal = SimpleNamespace(workspace_id=workspace_id)
    session = SimpleNamespace(
        scalar=AsyncMock(side_effect=[object(), provider]),
        get=AsyncMock(return_value=None),
        add=MagicMock(),
        commit=AsyncMock(),
    )
    view = await put_transcription_settings(
        TranscriptionSettingsUpdate(
            mode="remote",
            model_id="lan-asr",
            provider_connection_id=provider.id,
            expected_version=0,
        ),
        principal,
        session,
    )
    assert view.mode == "remote"
    assert view.provider_connection_id == provider.id
    provider.lifecycle_state = "retired"
    session.scalar = AsyncMock(side_effect=[object(), provider])
    with pytest.raises(HTTPException) as retired:
        await put_transcription_settings(
            TranscriptionSettingsUpdate(
                mode="remote",
                model_id="lan-asr",
                provider_connection_id=provider.id,
                expected_version=0,
            ),
            principal,
            session,
        )
    assert retired.value.status_code == 422
    provider.lifecycle_state = "draft"
    provider.provider_type = "openai"
    provider.base_url = None
    session.scalar = AsyncMock(side_effect=[object(), provider])
    with pytest.raises(HTTPException) as raised:
        await put_transcription_settings(
            TranscriptionSettingsUpdate(
                mode="remote",
                model_id="whisper-1",
                provider_connection_id=provider.id,
                expected_version=0,
            ),
            principal,
            session,
        )
    assert raised.value.status_code == 422
    provider.auth_strategy = "api_key"
    provider.credential_ciphertext = b"encrypted"
    session.scalar = AsyncMock(side_effect=[object(), provider])
    authenticated = await put_transcription_settings(
        TranscriptionSettingsUpdate(
            mode="remote",
            model_id="whisper-1",
            provider_connection_id=provider.id,
            expected_version=0,
        ),
        principal,
        session,
    )
    assert authenticated.provider_connection_id == provider.id


@pytest.mark.asyncio
async def test_draft_no_auth_connection_runs_remote_job_without_authorization(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = uuid.uuid7()
    provider_id = uuid.uuid7()
    (tmp_path / "source.wav").write_bytes(b"RIFF source audio")
    job = TranscriptionJob(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        node_id=uuid.uuid7(),
        observation_id=uuid.uuid7(),
        media_asset_id=uuid.uuid7(),
        provider_mode="remote",
        model_id="lan-asr",
        provider_connection_id=provider_id,
        state="queued",
        attempts=0,
        config_snapshot={
            "base_url": "http://192.168.1.10:8000/v1",
            "provider_type": "openai_compatible",
        },
    )
    media = MediaAsset(
        id=job.media_asset_id,
        workspace_id=workspace_id,
        mime_type="audio/wav",
        storage_key="source.wav",
        status="available",
    )
    provider = ProviderConnection(
        id=provider_id,
        workspace_id=workspace_id,
        provider_type="openai_compatible",
        auth_strategy="none",
        base_url="http://192.168.1.10:8000/v1",
        transport_settings={"allow_private_network": True},
        lifecycle_state="draft",
        credential_ciphertext=None,
    )
    session = SimpleNamespace(
        scalar=AsyncMock(side_effect=[job, media, provider, job]),
        commit=AsyncMock(),
        rollback=AsyncMock(),
    )
    monkeypatch.setattr(transcription_module, "_persist_transcript_field", AsyncMock())
    monkeypatch.setattr(transcription_module, "_release_ingestion", AsyncMock())

    async def handler(request: httpx.Request) -> httpx.Response:
        assert "authorization" not in request.headers
        assert request.url.path == "/v1/audio/transcriptions"
        return httpx.Response(200, json={"text": "Draft LAN transcript"})

    async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
        await execute_transcription_job(
            session,
            workspace_id=workspace_id,
            job_id=job.id,
            settings=SimpleNamespace(media_root=tmp_path),
            client=client,
        )
    assert job.state == "succeeded"
    assert job.transcript_text == "Draft LAN transcript"
    provider_query = str(session.scalar.call_args_list[2].args[0])
    assert "provider_connections.lifecycle_state !=" in provider_query


@pytest.mark.asyncio
async def test_local_setting_enforces_fixed_model_and_no_provider() -> None:
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=object()),
        get=AsyncMock(return_value=None),
    )
    principal = SimpleNamespace(workspace_id=uuid.uuid7())
    with pytest.raises(HTTPException) as raised:
        await put_transcription_settings(
            TranscriptionSettingsUpdate(
                mode="local",
                model_id="another-model",
                expected_version=0,
            ),
            principal,
            session,
        )
    assert raised.value.status_code == 422


@pytest.mark.asyncio
async def test_job_list_is_bounded_and_workspace_scoped() -> None:
    workspace_id = uuid.uuid7()
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=0),
        scalars=AsyncMock(return_value=SimpleNamespace(all=list)),
    )
    result = await list_transcription_jobs(
        SimpleNamespace(workspace_id=workspace_id),
        session,
    )
    assert result.items == []
    assert result.total == 0
    assert result.has_more is False
    count_statement = str(session.scalar.call_args.args[0])
    assert "count(transcription_jobs.id)" in count_statement
    assert "transcription_jobs.workspace_id" in count_statement
    statement = str(session.scalars.call_args.args[0])
    assert "transcription_jobs.workspace_id" in statement
    assert "LIMIT" in statement
    assert "transcription_jobs.node_id" not in str(session.scalars.call_args.args[0].whereclause)

    node_id = uuid.uuid7()
    await list_transcription_jobs(
        SimpleNamespace(workspace_id=workspace_id),
        session,
        node_id=node_id,
    )
    filtered_statement = session.scalars.call_args.args[0]
    assert "transcription_jobs.node_id" in str(filtered_statement.whereclause)
    assert "transcription_jobs.node_id" in str(session.scalar.call_args.args[0])


@pytest.mark.asyncio
async def test_off_mode_does_not_queue_audio_job() -> None:
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=uuid.uuid7()),
        get=AsyncMock(return_value=None),
        add=MagicMock(),
    )
    media = MediaAsset(
        id=uuid.uuid7(),
        workspace_id=uuid.uuid7(),
        mime_type="audio/wav",
    )
    result = await queue_transcription_job(
        session,
        workspace_id=media.workspace_id,
        node_id=uuid.uuid7(),
        observation_id=uuid.uuid7(),
        media=media,
    )
    assert result is None
    session.add.assert_not_called()


@pytest.mark.asyncio
async def test_audio_attach_queues_one_durable_job_and_outbox_event() -> None:
    workspace_id = uuid.uuid7()
    observation_id = uuid.uuid7()
    media = MediaAsset(id=uuid.uuid7(), workspace_id=workspace_id, mime_type="audio/wav")
    setting = SimpleNamespace(
        mode="remote",
        model_id="voice-model",
        provider_connection_id=uuid.uuid7(),
        version=2,
    )
    provider = ProviderConnection(
        id=setting.provider_connection_id,
        workspace_id=workspace_id,
        provider_type="openai",
        auth_strategy="api_key",
        base_url=None,
        transport_settings={},
    )
    session = SimpleNamespace(
        get=AsyncMock(return_value=setting),
        scalar=AsyncMock(side_effect=[observation_id, None, provider]),
        add=MagicMock(),
        flush=AsyncMock(),
    )
    job = await queue_transcription_job(
        session,
        workspace_id=workspace_id,
        node_id=uuid.uuid7(),
        observation_id=observation_id,
        media=media,
    )
    assert job is not None
    assert job.state == "queued"
    assert job.config_snapshot["settings_version"] == 2
    assert job.config_snapshot["base_url"] == "https://api.openai.com/v1"
    assert job.config_snapshot["provider_type"] == "openai"
    assert session.add.call_count == 2
    outbox = session.add.call_args_list[1].args[0]
    assert outbox.topic == "transcription.run"
    assert outbox.payload["transcription_job_id"] == str(job.id)
    session.scalar = AsyncMock(side_effect=[observation_id, job])
    replay = await queue_transcription_job(
        session,
        workspace_id=workspace_id,
        node_id=job.node_id,
        observation_id=observation_id,
        media=media,
    )
    assert replay is job
    assert session.add.call_count == 2


@pytest.mark.asyncio
async def test_manual_transcription_start_commits_job_and_outbox_with_observation_lock() -> None:
    workspace_id = uuid.uuid7()
    node_id = uuid.uuid7()
    observation_id = uuid.uuid7()
    media_id = uuid.uuid7()
    node = SimpleNamespace(id=node_id)
    observation = SimpleNamespace(id=observation_id)
    media = MediaAsset(
        id=media_id,
        workspace_id=workspace_id,
        mime_type="audio/wav",
        status="available",
    )
    setting = SimpleNamespace(
        mode="local",
        model_id="parakeet-tdt-0.6b-v3-q8_0",
        provider_connection_id=None,
        version=3,
    )

    async def flush_job() -> None:
        session.add.call_args_list[-1].args[0].created_at = datetime.now(UTC)

    session = SimpleNamespace(
        scalar=AsyncMock(
            side_effect=[
                node,
                observation,
                observation_id,
                media_id,
                media,
                observation_id,
                None,
            ]
        ),
        get=AsyncMock(return_value=setting),
        add=MagicMock(),
        flush=AsyncMock(side_effect=flush_job),
        commit=AsyncMock(),
    )

    result = await start_transcription_job(
        TranscriptionJobStart(
            node_id=node_id,
            observation_id=observation_id,
            media_asset_id=media_id,
        ),
        SimpleNamespace(workspace_id=workspace_id),
        session,
    )

    assert result.state == "queued"
    assert session.add.call_count == 2
    job, outbox = [call.args[0] for call in session.add.call_args_list]
    assert isinstance(job, TranscriptionJob)
    assert outbox.topic == "transcription.run"
    assert outbox.payload["transcription_job_id"] == str(job.id)
    session.commit.assert_awaited_once()

    lock_statements = [
        str(session.scalar.call_args_list[index].args[0].compile(dialect=postgresql.dialect()))
        for index in (0, 1, 5)
    ]
    assert all("FOR UPDATE" in statement for statement in lock_statements)
    assert "observation_node_links" in str(session.scalar.call_args_list[2].args[0])
    assert "observation_media" in str(session.scalar.call_args_list[3].args[0])


@pytest.mark.asyncio
async def test_manual_transcription_start_reuses_existing_failed_job() -> None:
    workspace_id = uuid.uuid7()
    node_id = uuid.uuid7()
    observation_id = uuid.uuid7()
    media_id = uuid.uuid7()
    existing = TranscriptionJob(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        node_id=node_id,
        observation_id=observation_id,
        media_asset_id=media_id,
        provider_mode="local",
        model_id="parakeet-tdt-0.6b-v3-q8_0",
        config_snapshot={},
        state="failed",
        attempts=2,
        failure_code="local_runtime_unavailable",
        created_at=datetime.now(UTC),
    )
    setting = SimpleNamespace(
        mode="local",
        model_id=existing.model_id,
        provider_connection_id=None,
        version=3,
    )
    media = MediaAsset(
        id=media_id,
        workspace_id=workspace_id,
        mime_type="audio/wav",
        status="available",
    )
    session = SimpleNamespace(
        scalar=AsyncMock(
            side_effect=[
                SimpleNamespace(id=node_id),
                SimpleNamespace(id=observation_id),
                observation_id,
                media_id,
                media,
                observation_id,
                existing,
            ]
        ),
        get=AsyncMock(return_value=setting),
        add=MagicMock(),
        flush=AsyncMock(),
        commit=AsyncMock(),
    )

    result = await start_transcription_job(
        TranscriptionJobStart(
            node_id=node_id,
            observation_id=observation_id,
            media_asset_id=media_id,
        ),
        SimpleNamespace(workspace_id=workspace_id),
        session,
    )

    assert result.id == existing.id
    assert result.state == "failed"
    session.add.assert_not_called()
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_manual_transcription_start_rejects_disabled_setting() -> None:
    workspace_id = uuid.uuid7()
    node_id = uuid.uuid7()
    observation_id = uuid.uuid7()
    media_id = uuid.uuid7()
    media = MediaAsset(
        id=media_id,
        workspace_id=workspace_id,
        mime_type="audio/wav",
        status="available",
    )
    session = SimpleNamespace(
        scalar=AsyncMock(
            side_effect=[
                SimpleNamespace(id=node_id),
                SimpleNamespace(id=observation_id),
                observation_id,
                media_id,
                media,
                observation_id,
            ]
        ),
        get=AsyncMock(return_value=None),
        add=MagicMock(),
        flush=AsyncMock(),
        commit=AsyncMock(),
    )

    with pytest.raises(HTTPException) as raised:
        await start_transcription_job(
            TranscriptionJobStart(
                node_id=node_id,
                observation_id=observation_id,
                media_asset_id=media_id,
            ),
            SimpleNamespace(workspace_id=workspace_id),
            session,
        )

    assert raised.value.status_code == 409
    assert "not enabled" in raised.value.detail
    session.add.assert_not_called()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    ("failure_stage", "expected_status"),
    [
        ("node", 404),
        ("archived_node", 404),
        ("observation", 404),
        ("node_link", 404),
        ("media_link", 404),
        ("available_media", 404),
        ("non_audio", 422),
    ],
)
async def test_manual_transcription_start_rejects_unlinked_or_invalid_media(
    failure_stage: str, expected_status: int
) -> None:
    workspace_id = uuid.uuid7()
    node_id = uuid.uuid7()
    observation_id = uuid.uuid7()
    media_id = uuid.uuid7()
    node = SimpleNamespace(id=node_id)
    observation = SimpleNamespace(id=observation_id)
    rows: list[object] = [node, observation, observation_id, media_id]
    if failure_stage in {"node", "archived_node"}:
        rows = [None]
    elif failure_stage == "observation":
        rows = [node, None]
    elif failure_stage == "node_link":
        rows = [node, observation, None]
    elif failure_stage == "media_link":
        rows = [node, observation, observation_id, None]
    elif failure_stage == "available_media":
        rows.append(None)
    elif failure_stage == "non_audio":
        rows.append(
            MediaAsset(
                id=media_id,
                workspace_id=workspace_id,
                mime_type="image/jpeg",
                status="available",
            )
        )
    else:
        raise AssertionError(f"Unknown failure stage: {failure_stage}")
    session = SimpleNamespace(
        scalar=AsyncMock(side_effect=rows),
        get=AsyncMock(return_value=None),
        add=MagicMock(),
        commit=AsyncMock(),
    )

    with pytest.raises(HTTPException) as raised:
        await start_transcription_job(
            TranscriptionJobStart(
                node_id=node_id,
                observation_id=observation_id,
                media_asset_id=media_id,
            ),
            SimpleNamespace(workspace_id=workspace_id),
            session,
        )

    assert raised.value.status_code == expected_status
    statement_texts = [str(call.args[0]) for call in session.scalar.call_args_list]
    assert all("workspace_id" in statement for statement in statement_texts)
    assert "deleted_at IS NULL" in statement_texts[0]
    assert "archived_at IS NULL" in statement_texts[0]
    session.get.assert_not_awaited()
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
@pytest.mark.parametrize(
    "failure_stage",
    ["deleted_node", "archived_node", "detached_observation", "detached_media"],
)
async def test_transcription_retry_rejects_detached_evidence(failure_stage: str) -> None:
    workspace_id = uuid.uuid7()
    node_id = uuid.uuid7()
    observation_id = uuid.uuid7()
    media_id = uuid.uuid7()
    job = TranscriptionJob(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        node_id=node_id,
        observation_id=observation_id,
        media_asset_id=media_id,
        provider_mode="remote",
        model_id="snapshot-model",
        config_snapshot={"settings_version": 4, "model_id": "snapshot-model"},
        state="failed",
        attempts=3,
        failure_code="provider_unavailable",
        created_at=datetime.now(UTC),
    )
    snapshot = dict(job.config_snapshot)
    node = SimpleNamespace(
        id=node_id,
        deleted_at=datetime.now(UTC) if failure_stage == "deleted_node" else None,
        archived_at=datetime.now(UTC) if failure_stage == "archived_node" else None,
    )
    rows: list[object] = [node_id, node, job]
    if failure_stage == "detached_observation":
        rows.append(None)
    elif failure_stage == "detached_media":
        rows.extend([observation_id, None])
    session = SimpleNamespace(
        scalar=AsyncMock(side_effect=rows),
        add=MagicMock(),
        commit=AsyncMock(),
    )

    with pytest.raises(HTTPException) as raised:
        await retry_transcription_job(
            job.id,
            SimpleNamespace(workspace_id=workspace_id),
            session,
        )

    assert raised.value.status_code == 409
    assert job.state == "failed"
    assert job.attempts == 3
    assert job.failure_code == "provider_unavailable"
    assert job.config_snapshot == snapshot
    session.add.assert_not_called()
    session.commit.assert_not_awaited()

    statements = [
        str(call.args[0].compile(dialect=postgresql.dialect()))
        for call in session.scalar.call_args_list
    ]
    assert "FOR UPDATE" not in statements[0]
    assert "FROM nodes" in statements[1] and "FOR UPDATE" in statements[1]
    assert "FROM transcription_jobs" in statements[2] and "FOR UPDATE" in statements[2]


@pytest.mark.asyncio
async def test_transcription_retry_preserves_snapshot_when_evidence_is_linked() -> None:
    workspace_id = uuid.uuid7()
    node_id = uuid.uuid7()
    observation_id = uuid.uuid7()
    media_id = uuid.uuid7()
    job = TranscriptionJob(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        node_id=node_id,
        observation_id=observation_id,
        media_asset_id=media_id,
        provider_mode="remote",
        model_id="snapshot-model",
        config_snapshot={"settings_version": 4, "model_id": "snapshot-model"},
        state="failed",
        attempts=3,
        failure_code="provider_unavailable",
        created_at=datetime.now(UTC),
    )
    snapshot = dict(job.config_snapshot)
    session = SimpleNamespace(
        scalar=AsyncMock(
            side_effect=[
                node_id,
                SimpleNamespace(id=node_id, deleted_at=None, archived_at=None),
                job,
                observation_id,
                media_id,
            ]
        ),
        add=MagicMock(),
        commit=AsyncMock(),
    )

    result = await retry_transcription_job(
        job.id,
        SimpleNamespace(workspace_id=workspace_id),
        session,
    )

    assert result.state == "queued"
    assert job.attempts == 0
    assert job.failure_code is None
    assert job.config_snapshot == snapshot
    session.add.assert_called_once()
    outbox = session.add.call_args.args[0]
    assert outbox.topic == "transcription.run"
    assert outbox.payload["transcription_job_id"] == str(job.id)
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_terminal_failure_releases_waiting_ingestion(monkeypatch: pytest.MonkeyPatch) -> None:
    workspace_id = uuid.uuid7()
    job = TranscriptionJob(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        node_id=uuid.uuid7(),
        observation_id=uuid.uuid7(),
        media_asset_id=uuid.uuid7(),
        provider_mode="remote",
        model_id="voice-model",
        state="retry_wait",
        attempts=0,
    )
    session = SimpleNamespace(
        scalar=AsyncMock(side_effect=[job, None, job]),
        commit=AsyncMock(),
        rollback=AsyncMock(),
    )
    release = AsyncMock()
    monkeypatch.setattr(transcription_module, "_release_ingestion", release)
    async with httpx.AsyncClient(
        transport=httpx.MockTransport(lambda _: httpx.Response(500))
    ) as client:
        await execute_transcription_job(
            session,
            workspace_id=workspace_id,
            job_id=job.id,
            settings=SimpleNamespace(media_root=Path("/tmp")),
            client=client,
        )
    assert job.state == "failed"
    assert job.attempts == 1
    assert job.failure_code == "audio_unavailable"
    release.assert_awaited_once_with(session, job)
    assert session.commit.await_count == 2


@pytest.mark.asyncio
async def test_changed_provider_destination_fails_without_outbound_request(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = uuid.uuid7()
    provider_id = uuid.uuid7()
    (tmp_path / "source.wav").write_bytes(b"RIFF")
    job = TranscriptionJob(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        node_id=uuid.uuid7(),
        observation_id=uuid.uuid7(),
        media_asset_id=uuid.uuid7(),
        provider_mode="remote",
        model_id="voice-model",
        provider_connection_id=provider_id,
        state="retry_wait",
        attempts=0,
        config_snapshot={
            "base_url": "https://old.example.test/v1",
            "provider_type": "openai_compatible",
        },
    )
    media = MediaAsset(
        id=job.media_asset_id,
        workspace_id=workspace_id,
        mime_type="audio/wav",
        storage_key="source.wav",
        status="available",
    )
    connection = ProviderConnection(
        id=provider_id,
        workspace_id=workspace_id,
        provider_type="openai_compatible",
        base_url="https://new.example.test/v1",
        auth_strategy="api_key",
        credential_ciphertext=b"encrypted",
        transport_settings={},
        lifecycle_state="active",
    )
    session = SimpleNamespace(
        scalar=AsyncMock(side_effect=[job, media, connection, job]),
        commit=AsyncMock(),
        rollback=AsyncMock(),
    )
    release = AsyncMock()
    monkeypatch.setattr(transcription_module, "_release_ingestion", release)
    requests = MagicMock()
    async with httpx.AsyncClient(transport=httpx.MockTransport(requests)) as client:
        await execute_transcription_job(
            session,
            workspace_id=workspace_id,
            job_id=job.id,
            settings=SimpleNamespace(media_root=tmp_path),
            client=client,
        )
    assert job.state == "failed"
    assert job.failure_code == "provider_configuration_changed"
    requests.assert_not_called()
    release.assert_awaited_once()


@pytest.mark.asyncio
async def test_stale_remote_delivery_does_not_repeat_ambiguous_post(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    workspace_id = uuid.uuid7()
    job = TranscriptionJob(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        node_id=uuid.uuid7(),
        observation_id=uuid.uuid7(),
        media_asset_id=uuid.uuid7(),
        provider_mode="remote",
        model_id="voice-model",
        state="running",
        attempts=1,
        started_at=datetime.now(UTC) - timedelta(minutes=11),
    )
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=job),
        commit=AsyncMock(),
    )
    release = AsyncMock()
    monkeypatch.setattr(transcription_module, "_release_ingestion", release)
    async with httpx.AsyncClient() as client:
        await execute_transcription_job(
            session,
            workspace_id=workspace_id,
            job_id=job.id,
            settings=SimpleNamespace(media_root=Path("/tmp")),
            client=client,
        )
    assert job.state == "failed"
    assert job.failure_code == "provider_outcome_unknown"
    assert job.attempts == 1
    session.scalar.assert_awaited_once()
    release.assert_awaited_once()


@pytest.mark.asyncio
async def test_dead_letter_failure_marks_active_job_terminal_and_releases_ingestion(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    job = TranscriptionJob(
        id=uuid.uuid7(),
        workspace_id=uuid.uuid7(),
        node_id=uuid.uuid7(),
        observation_id=uuid.uuid7(),
        media_asset_id=uuid.uuid7(),
        provider_mode="remote",
        model_id="asr",
        state="retry_wait",
        attempts=1,
    )
    session = SimpleNamespace(
        scalar=AsyncMock(return_value=job),
        flush=AsyncMock(),
    )
    release = AsyncMock()
    monkeypatch.setattr(transcription_module, "_release_ingestion", release)
    changed = await fail_transcription_delivery(
        session,
        workspace_id=job.workspace_id,
        job_id=job.id,
    )
    assert changed is True
    assert job.state == "failed"
    assert job.failure_code == "transcription_delivery_failed"
    assert job.completed_at is not None
    release.assert_awaited_once_with(session, job)
    session.scalar.assert_awaited_once()
    assert "transcription_jobs.workspace_id" in str(session.scalar.call_args.args[0])
    session.scalar = AsyncMock(return_value=job)
    assert (
        await fail_transcription_delivery(
            session,
            workspace_id=job.workspace_id,
            job_id=job.id,
        )
        is False
    )
    release.assert_awaited_once()


@pytest.mark.asyncio
async def test_transcription_dead_letter_invokes_terminal_job_hook(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event = OutboxEvent(
        id=uuid.uuid7(),
        workspace_id=uuid.uuid7(),
        event_key="transcription:test",
        topic="transcription.run",
        aggregate_type="transcription_job",
        aggregate_id=uuid.uuid7(),
        payload={},
        state="published",
        attempts=OUTBOX_MAX_ATTEMPTS,
    )
    session = SimpleNamespace(
        scalar=AsyncMock(side_effect=[event, event]),
        commit=AsyncMock(),
    )

    class Factory:
        def __call__(self):
            return self

        async def __aenter__(self):
            return session

        async def __aexit__(self, *args):
            return None

    hook = AsyncMock(return_value=True)
    monkeypatch.setattr(worker_module, "fail_transcription_delivery", hook)
    await worker_module._finish_delivery(
        Factory(),
        event_id=event.id,
        attempt_id=None,
        failure=SafeDeliveryFailure("outbox_handler_failed", "Safe detail"),
        defer_until=None,
    )
    assert event.state == "dead_letter"
    hook.assert_awaited_once_with(
        session,
        workspace_id=event.workspace_id,
        job_id=event.aggregate_id,
    )
    session.commit.assert_awaited_once()


@pytest.mark.asyncio
async def test_transcription_dead_letter_hook_failure_is_redacted(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    event = OutboxEvent(
        id=uuid.uuid7(),
        workspace_id=uuid.uuid7(),
        event_key="transcription:test-failure",
        topic="transcription.run",
        aggregate_type="transcription_job",
        aggregate_id=uuid.uuid7(),
        payload={},
        state="published",
        attempts=OUTBOX_MAX_ATTEMPTS,
    )
    session = SimpleNamespace(
        scalar=AsyncMock(side_effect=[event, event]),
        commit=AsyncMock(),
    )

    class Factory:
        def __call__(self):
            return self

        async def __aenter__(self):
            return session

        async def __aexit__(self, *args):
            return None

    monkeypatch.setattr(
        worker_module,
        "fail_transcription_delivery",
        AsyncMock(side_effect=RuntimeError("secret provider detail")),
    )
    with pytest.raises(OutboxDeliveryError) as raised:
        await worker_module._finish_delivery(
            Factory(),
            event_id=event.id,
            attempt_id=None,
            failure=SafeDeliveryFailure("outbox_handler_failed", "Safe detail"),
            defer_until=None,
        )
    assert str(raised.value) == "transcription_delivery_finalize_failed"
    assert raised.value.__cause__ is None
    session.commit.assert_not_awaited()


@pytest.mark.asyncio
async def test_stage_evidence_contains_current_audio_and_attributed_asr_text(
    tmp_path: Path,
) -> None:
    workspace_id = uuid.uuid7()
    node_id = uuid.uuid7()
    observation_id = uuid.uuid7()
    asset_id = uuid.uuid7()
    audio = b"RIFF source audio"
    (tmp_path / "source.wav").write_bytes(audio)
    asset = SimpleNamespace(
        id=asset_id,
        mime_type="audio/wav",
        byte_size=len(audio),
        storage_key="source.wav",
        sha256=hashlib.sha256(audio).hexdigest(),
    )
    observation = SimpleNamespace(
        id=observation_id,
        node_id=node_id,
        raw_user_text=None,
        barcode_value=None,
    )
    node = SimpleNamespace(provisional_name=None)
    run = SimpleNamespace(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        observation_id=observation_id,
        input_manifest={"source": "ingestion"},
    )
    transcript_job = SimpleNamespace(
        media_asset_id=asset_id,
        transcript_text="A spoken inventory note.",
    )
    session = SimpleNamespace(
        scalar=AsyncMock(side_effect=[observation, node]),
        scalars=AsyncMock(
            side_effect=[
                SimpleNamespace(all=list),
                SimpleNamespace(all=lambda: [transcript_job]),
            ]
        ),
        execute=AsyncMock(return_value=SimpleNamespace(all=lambda: [(asset, 0, "original")])),
    )
    evidence = await _stage_evidence(
        session,
        settings=SimpleNamespace(media_root=tmp_path),
        run=run,
        tasks=[SimpleNamespace(capability_requirements={"input.audio": True})],
    )
    assert "ASR transcript from audio attachment" in evidence.text
    assert str(observation_id) in evidence.text
    assert "A spoken inventory note." in evidence.text
    assert len(evidence.media) == 1
    assert evidence.media[0].content == audio
    # Frozen document pages are base64 images and must not reach a prompt as text.
    prior_artifacts = session.scalars.call_args_list[0].args[0].compile()
    assert "artifacts.artifact_type NOT IN" in str(prior_artifacts)
    assert set(prior_artifacts.params["artifact_type_1"]) == {"document.sources", "document.raw"}


@pytest.mark.asyncio
async def test_pending_ingestion_waits_while_any_asr_job_is_active() -> None:
    workspace_id = uuid.uuid7()
    entry = SimpleNamespace(
        observation_id=uuid.uuid7(),
        source_manifest={"expected_upload_count": 0},
        status="accepted",
    )
    session = SimpleNamespace(scalar=AsyncMock(return_value=uuid.uuid7()))
    released = await release_pending_runs_for_entry(
        session,
        workspace_id=workspace_id,
        entry=entry,
    )
    assert released == []
    assert entry.status == "uploading"
    assert "transcription_jobs.state IN" in str(session.scalar.call_args.args[0])


@pytest.mark.asyncio
async def test_accepted_transcript_is_preserved_when_asr_succeeds() -> None:
    workspace_id = uuid.uuid7()
    node_id = uuid.uuid7()
    current = NodeFieldValue(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        node_id=node_id,
        field_key="transcription",
        value="User correction",
        source_kind="user",
        review_state="accepted",
        is_current=True,
    )
    node = Node(id=node_id, workspace_id=workspace_id, version=3)
    job = TranscriptionJob(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        node_id=node_id,
        observation_id=uuid.uuid7(),
        media_asset_id=uuid.uuid7(),
    )
    session = SimpleNamespace(
        scalar=AsyncMock(side_effect=[node, job.observation_id, job.media_asset_id, current]),
        add=MagicMock(),
        flush=AsyncMock(),
    )
    await _persist_transcript_field(session, job, "ASR hypothesis")
    assert current.value == "User correction"
    assert current.is_current is True
    assert node.version == 3
    session.add.assert_not_called()


@pytest.mark.asyncio
async def test_completed_asr_does_not_publish_transcript_for_deleted_node() -> None:
    workspace_id = uuid.uuid7()
    node_id = uuid.uuid7()
    node = Node(
        id=node_id,
        workspace_id=workspace_id,
        version=3,
        deleted_at=datetime.now(UTC),
    )
    job = TranscriptionJob(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        node_id=node_id,
        observation_id=uuid.uuid7(),
        media_asset_id=uuid.uuid7(),
    )
    session = SimpleNamespace(scalar=AsyncMock(return_value=node), add=MagicMock())

    await _persist_transcript_field(session, job, "Stale ASR result")

    assert node.version == 3
    session.add.assert_not_called()
    session.scalar.assert_awaited_once()
