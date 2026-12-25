"""ASR adapters and durable job lifecycle."""

import asyncio
import importlib
import json
import uuid
from contextlib import suppress
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit

import httpx
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.config import Settings
from pandary.db.models import (
    ChangeEvent,
    IngestionEntry,
    MediaAsset,
    Node,
    NodeFieldValue,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    ProviderConnection,
    TranscriptionJob,
    TranscriptionSetting,
)
from pandary.domain.operations import enqueue_outbox
from pandary.media.storage import safe_media_path
from pandary.net.guarded import BlockedOutgoingAddress, private_network_access
from pandary.processing.scheduling import release_pending_runs_for_entry
from pandary.secret_vault import credential_envelope_version, decrypt_connection_credentials
from pandary.tools.url_policy import UnsafeUrlError, validate_public_https_url

MAX_AUDIO_BYTES = 25_000_000
MAX_TRANSCRIPT_CHARS = 100_000
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_ATTEMPTS = 3
ACTIVE_ASR_STATES = frozenset({"queued", "running", "retry_wait"})
_AUDIO_EXTENSIONS = {
    "audio/mpeg": ".mp3",
    "audio/mp4": ".m4a",
    "audio/ogg": ".ogg",
    "audio/wav": ".wav",
    "audio/webm": ".webm",
    "audio/flac": ".flac",
    "audio/3gpp": ".3gp",
}
PERMANENT_FAILURE_CODES = frozenset(
    {
        "audio_too_large",
        "audio_unavailable",
        "empty_transcript",
        "transcript_too_large",
        "local_runtime_unavailable",
        "provider_configuration_invalid",
        "provider_configuration_changed",
    }
)


class TranscriptionFailure(Exception):
    def __init__(self, code: str):
        super().__init__(code)
        self.code = code


def validated_transcription_base_url(connection: ProviderConnection) -> str:
    """Validate the persisted provider URL again before using it for ASR."""
    value = connection.base_url or (
        "https://api.openai.com/v1" if connection.provider_type == "openai" else None
    )
    if not value:
        raise ValueError("provider_base_url_missing")
    parsed = urlsplit(value)
    if parsed.username or parsed.password or parsed.query or parsed.fragment:
        raise ValueError("provider_base_url_invalid")
    if connection.transport_settings.get("allow_private_network") is True:
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise ValueError("provider_base_url_invalid")
        return value.rstrip("/")
    try:
        return validate_public_https_url(value).url.rstrip("/")
    except UnsafeUrlError as error:
        raise ValueError("provider_base_url_invalid") from error


async def active_transcription_exists(
    session: AsyncSession, *, workspace_id: uuid.UUID, observation_id: uuid.UUID
) -> bool:
    return (
        await session.scalar(
            select(TranscriptionJob.id)
            .where(
                TranscriptionJob.workspace_id == workspace_id,
                TranscriptionJob.observation_id == observation_id,
                TranscriptionJob.state.in_(ACTIVE_ASR_STATES),
            )
            .limit(1)
        )
    ) is not None


async def queue_transcription_job(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    observation_id: uuid.UUID,
    media: MediaAsset,
) -> TranscriptionJob | None:
    if not media.mime_type.startswith("audio/"):
        return None
    await session.scalar(
        select(Observation.id)
        .where(
            Observation.workspace_id == workspace_id,
            Observation.id == observation_id,
        )
        .with_for_update()
    )
    setting = await session.get(TranscriptionSetting, workspace_id)
    if setting is None or setting.mode == "off" or not setting.model_id:
        return None
    existing = await session.scalar(
        select(TranscriptionJob).where(
            TranscriptionJob.workspace_id == workspace_id,
            TranscriptionJob.observation_id == observation_id,
            TranscriptionJob.media_asset_id == media.id,
        )
    )
    if existing is not None:
        return existing
    provider_type: str | None = None
    base_url: str | None = None
    if setting.mode == "remote" and setting.provider_connection_id is not None:
        connection = await session.scalar(
            select(ProviderConnection).where(
                ProviderConnection.id == setting.provider_connection_id,
                ProviderConnection.workspace_id == workspace_id,
            )
        )
        if connection is not None:
            provider_type = connection.provider_type
            with suppress(ValueError):
                base_url = validated_transcription_base_url(connection)
    job = TranscriptionJob(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        node_id=node_id,
        observation_id=observation_id,
        media_asset_id=media.id,
        provider_mode=setting.mode,
        model_id=setting.model_id,
        provider_connection_id=setting.provider_connection_id,
        config_snapshot={
            "mode": setting.mode,
            "model_id": setting.model_id,
            "provider_connection_id": str(setting.provider_connection_id)
            if setting.provider_connection_id
            else None,
            "settings_version": setting.version,
            "provider_type": provider_type,
            "base_url": base_url,
        },
        state="queued",
        attempts=0,
    )
    session.add(job)
    await session.flush()
    enqueue_outbox(
        session,
        workspace_id=workspace_id,
        event_key=f"transcription:{job.id}:initial",
        topic="transcription.run",
        aggregate_type="transcription_job",
        aggregate_id=job.id,
        payload={"transcription_job_id": str(job.id)},
        priority=10,
    )
    return job


async def transcribe_remote(
    *,
    client: httpx.AsyncClient,
    audio_path: Path,
    mime_type: str,
    base_url: str,
    model_id: str,
    bearer_token: str | None,
    allow_private_network: bool = False,
) -> str:
    """Submit bounded multipart audio to an OpenAI-compatible transcription endpoint."""
    if not model_id:
        raise TranscriptionFailure("provider_configuration_invalid")
    headers = {"Accept": "application/json"}
    if bearer_token:
        headers["Authorization"] = f"Bearer {bearer_token}"
    filename = (
        audio_path.name if audio_path.suffix else f"audio{_AUDIO_EXTENSIONS.get(mime_type, '.bin')}"
    )
    try:
        if (await asyncio.to_thread(audio_path.stat)).st_size > MAX_AUDIO_BYTES:
            raise TranscriptionFailure("audio_too_large")
        content = await asyncio.to_thread(audio_path.read_bytes)
        if len(content) > MAX_AUDIO_BYTES:
            raise TranscriptionFailure("audio_too_large")
        with private_network_access(allow_private_network):
            async with client.stream(
                "POST",
                f"{base_url}/audio/transcriptions",
                headers=headers,
                data={"model": model_id},
                files={"file": (filename, content, mime_type)},
                timeout=httpx.Timeout(60.0, connect=10.0),
                follow_redirects=False,
            ) as response:
                if response.status_code >= 300:
                    raise TranscriptionFailure("provider_request_failed")
                body = bytearray()
                async for chunk in response.aiter_bytes():
                    body.extend(chunk)
                    if len(body) > MAX_RESPONSE_BYTES:
                        raise TranscriptionFailure("provider_response_too_large")
                try:
                    result: Any = json.loads(body)
                except (ValueError, UnicodeDecodeError) as error:
                    raise TranscriptionFailure("provider_response_invalid") from error
    except TranscriptionFailure:
        raise
    except BlockedOutgoingAddress as error:
        raise TranscriptionFailure(error.code) from error
    except httpx.HTTPError as error:
        # A timeout may occur after the provider accepted the upload and billed it.
        raise TranscriptionFailure("provider_outcome_unknown") from error
    except OSError as error:
        raise TranscriptionFailure("audio_unavailable") from error
    text = result.get("text") if isinstance(result, dict) else None
    if not isinstance(text, str):
        raise TranscriptionFailure("provider_response_invalid")
    text = text.strip()
    if not text:
        raise TranscriptionFailure("empty_transcript")
    if len(text) > MAX_TRANSCRIPT_CHARS:
        raise TranscriptionFailure("transcript_too_large")
    return text


async def _persist_transcript_field(
    session: AsyncSession, job: TranscriptionJob, text: str
) -> None:
    node = await session.scalar(
        select(Node)
        .where(
            Node.id == job.node_id,
            Node.workspace_id == job.workspace_id,
        )
        .with_for_update()
    )
    if node is None or node.deleted_at is not None or node.archived_at is not None:
        return
    linked = await session.scalar(
        select(ObservationNodeLink.observation_id).where(
            ObservationNodeLink.workspace_id == job.workspace_id,
            ObservationNodeLink.node_id == job.node_id,
            ObservationNodeLink.observation_id == job.observation_id,
        )
    )
    attached = await session.scalar(
        select(ObservationMedia.media_asset_id).where(
            ObservationMedia.workspace_id == job.workspace_id,
            ObservationMedia.observation_id == job.observation_id,
            ObservationMedia.media_asset_id == job.media_asset_id,
        )
    )
    if linked is None or attached is None:
        return
    current = await session.scalar(
        select(NodeFieldValue)
        .where(
            NodeFieldValue.workspace_id == job.workspace_id,
            NodeFieldValue.node_id == job.node_id,
            NodeFieldValue.field_key == "transcription",
            NodeFieldValue.is_current,
        )
        .with_for_update()
    )
    if current is not None and (
        current.review_state in {"accepted", "edited"} or current.source_kind == "user"
    ):
        return
    if current is not None:
        current.is_current = False
        current.review_state = "superseded"
        await session.flush()
    session.add(
        NodeFieldValue(
            id=uuid.uuid7(),
            workspace_id=job.workspace_id,
            node_id=job.node_id,
            field_key="transcription",
            value=text,
            source_kind="asr",
            confidence=None,
            review_state="proposed",
            evidence_observation_id=job.observation_id,
            supersedes_id=current.id if current else None,
            is_current=True,
        )
    )
    node.version += 1
    session.add(
        ChangeEvent(
            id=uuid.uuid7(),
            workspace_id=job.workspace_id,
            entity_type="node",
            entity_id=node.id,
            operation="transcription_proposed",
            entity_version=node.version,
            changed_fields={"transcription_job_id": str(job.id)},
            operation_id=job.id,
        )
    )
    enqueue_outbox(
        session,
        workspace_id=job.workspace_id,
        event_key=f"node:{node.id}:project:{node.version}",
        topic="catalogue.project",
        aggregate_type="node",
        aggregate_id=node.id,
        payload={"node_id": str(node.id), "source_version": node.version},
        priority=20,
    )


async def _release_ingestion(session: AsyncSession, job: TranscriptionJob) -> None:
    entries = (
        await session.scalars(
            select(IngestionEntry).where(
                IngestionEntry.workspace_id == job.workspace_id,
                IngestionEntry.observation_id == job.observation_id,
            )
        )
    ).all()
    for entry in entries:
        await release_pending_runs_for_entry(session, workspace_id=job.workspace_id, entry=entry)


async def fail_transcription_delivery(
    session: AsyncSession, *, workspace_id: uuid.UUID, job_id: uuid.UUID
) -> bool:
    """Atomically release ingestion when an ASR outbox event is dead-lettered."""
    job = await session.scalar(
        select(TranscriptionJob)
        .where(TranscriptionJob.id == job_id, TranscriptionJob.workspace_id == workspace_id)
        .with_for_update()
    )
    if job is None or job.state not in ACTIVE_ASR_STATES:
        return False
    job.state = "failed"
    job.failure_code = "transcription_delivery_failed"
    job.completed_at = datetime.now(UTC)
    await session.flush()
    await _release_ingestion(session, job)
    return True


async def execute_transcription_job(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    settings: Settings,
    client: httpx.AsyncClient,
) -> datetime | None:
    job = await session.scalar(
        select(TranscriptionJob)
        .where(
            TranscriptionJob.id == job_id,
            TranscriptionJob.workspace_id == workspace_id,
        )
        .with_for_update()
    )
    if job is None or job.state in {"succeeded", "failed"}:
        return None
    provider_mode = job.provider_mode
    if (
        job.state == "running"
        and job.started_at is not None
        and job.started_at > datetime.now(UTC) - timedelta(minutes=10)
    ):
        return datetime.now(UTC) + timedelta(seconds=30)
    if job.attempts >= MAX_ATTEMPTS or (provider_mode == "remote" and job.attempts > 0):
        job.state = "failed"
        job.failure_code = (
            "provider_outcome_unknown" if provider_mode == "remote" else "transcription_interrupted"
        )
        job.completed_at = datetime.now(UTC)
        await _release_ingestion(session, job)
        await session.commit()
        return None
    # An expired delivery can resume after the worker has stopped.
    job.state = "running"
    job.attempts += 1
    job.started_at = datetime.now(UTC)
    media_asset_id = job.media_asset_id
    provider_connection_id = job.provider_connection_id
    model_id = job.model_id
    config_snapshot = dict(job.config_snapshot or {})
    await session.commit()  # Release row lock before filesystem work or provider HTTP.

    failure_code: str | None = None
    transcript: str | None = None
    try:
        media = await session.scalar(
            select(MediaAsset).where(
                MediaAsset.id == media_asset_id,
                MediaAsset.workspace_id == workspace_id,
                MediaAsset.status == "available",
            )
        )
        if media is None:
            raise TranscriptionFailure("audio_unavailable")
        audio_path = safe_media_path(settings.media_root, media.storage_key)
        mime_type = media.mime_type
        await session.rollback()  # No open read transaction during outbound HTTP.
        if provider_mode == "local":
            try:
                local_asr = importlib.import_module("pandary.processing.local_asr")
            except ModuleNotFoundError as error:
                raise TranscriptionFailure("local_runtime_unavailable") from error
            transcript = await local_asr.transcribe_local(audio_path=audio_path, settings=settings)
        else:
            connection = await session.scalar(
                select(ProviderConnection).where(
                    ProviderConnection.id == provider_connection_id,
                    ProviderConnection.workspace_id == workspace_id,
                    ProviderConnection.lifecycle_state != "retired",
                )
            )
            if connection is None:
                raise TranscriptionFailure("provider_configuration_invalid")
            try:
                base_url = validated_transcription_base_url(connection)
            except ValueError as error:
                raise TranscriptionFailure("provider_configuration_changed") from error
            if base_url != config_snapshot.get(
                "base_url"
            ) or connection.provider_type != config_snapshot.get("provider_type"):
                raise TranscriptionFailure("provider_configuration_changed")
            token: str | None = None
            if connection.auth_strategy == "none":
                if connection.provider_type != "openai_compatible":
                    raise TranscriptionFailure("provider_configuration_invalid")
            elif connection.auth_strategy in {"api_key", "bearer_token"}:
                if connection.credential_ciphertext is None:
                    raise TranscriptionFailure("provider_configuration_invalid")
                try:
                    credentials = decrypt_connection_credentials(
                        connection.credential_ciphertext,
                        settings=settings,
                        workspace_id=workspace_id,
                        record_id=connection.id,
                        record_type="provider_connection",
                        envelope_version=credential_envelope_version(connection),
                        key_id=connection.credential_key_id,
                    )
                except Exception as error:
                    raise TranscriptionFailure("provider_configuration_invalid") from error
                raw_token = credentials.get("api_key") or credentials.get("bearer_token")
                if not isinstance(raw_token, str) or not raw_token:
                    raise TranscriptionFailure("provider_configuration_invalid")
                token = raw_token
            else:
                raise TranscriptionFailure("provider_configuration_invalid")
            await session.rollback()
            transcript = await transcribe_remote(
                client=client,
                audio_path=audio_path,
                mime_type=mime_type,
                base_url=base_url,
                model_id=model_id,
                bearer_token=token,
                allow_private_network=(
                    connection.transport_settings.get("allow_private_network") is True
                ),
            )
        if not transcript or not transcript.strip():
            raise TranscriptionFailure("empty_transcript")
        if len(transcript) > MAX_TRANSCRIPT_CHARS:
            raise TranscriptionFailure("transcript_too_large")
    except TranscriptionFailure as error:
        failure_code = error.code
    except Exception:
        failure_code = "transcription_unavailable"

    await session.rollback()
    job = await session.scalar(
        select(TranscriptionJob)
        .where(
            TranscriptionJob.id == job_id,
            TranscriptionJob.workspace_id == workspace_id,
        )
        .with_for_update()
    )
    if job is None or job.state != "running":
        return None
    if failure_code is None and transcript is not None:
        job.state = "succeeded"
        job.transcript_text = transcript
        job.failure_code = None
        job.completed_at = datetime.now(UTC)
        await _persist_transcript_field(session, job, transcript)
        await _release_ingestion(session, job)
    elif (
        provider_mode == "remote"
        or job.attempts >= MAX_ATTEMPTS
        or failure_code in PERMANENT_FAILURE_CODES
    ):
        job.state = "failed"
        job.failure_code = failure_code or "transcription_unavailable"
        job.completed_at = datetime.now(UTC)
        await _release_ingestion(session, job)
    else:
        job.state = "retry_wait"
        job.failure_code = failure_code or "transcription_unavailable"
        enqueue_outbox(
            session,
            workspace_id=workspace_id,
            event_key=f"transcription:{job.id}:attempt:{job.attempts + 1}",
            topic="transcription.run",
            aggregate_type="transcription_job",
            aggregate_id=job.id,
            payload={"transcription_job_id": str(job.id)},
            priority=10,
        )
    await session.commit()
    return None
