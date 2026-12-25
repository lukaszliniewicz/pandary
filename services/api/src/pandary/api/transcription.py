"""Workspace transcription configuration and job status."""

import uuid
from datetime import datetime
from typing import Literal, cast

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import func, select

from pandary.api.pagination import (
    DEFAULT_PAGE_SIZE,
    CursorQuery,
    LimitQuery,
    decode_cursor,
    newest_first,
    page_of,
)
from pandary.db.models import (
    MediaAsset,
    Node,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    ProviderConnection,
    TranscriptionJob,
    TranscriptionSetting,
    Workspace,
)
from pandary.dependencies import (
    AdminCsrfPrincipal,
    AdminPrincipal,
    DatabaseSession,
    PrincipalDependency,
)
from pandary.domain.operations import enqueue_outbox
from pandary.processing.transcription import (
    queue_transcription_job,
    validated_transcription_base_url,
)

router = APIRouter(prefix="/transcription", tags=["transcription"])
LOCAL_MODEL_ID = "parakeet-tdt-0.6b-v3-q8_0"


class TranscriptionSettingsView(BaseModel):
    mode: Literal["off", "local", "remote"]
    model_id: str | None
    provider_connection_id: uuid.UUID | None
    version: int
    local_model_id: str = LOCAL_MODEL_ID


class TranscriptionSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    mode: Literal["off", "local", "remote"]
    model_id: str | None = Field(default=None, max_length=500)
    provider_connection_id: uuid.UUID | None = None
    expected_version: int = Field(ge=0)


class TranscriptionJobStart(BaseModel):
    model_config = ConfigDict(extra="forbid")

    node_id: uuid.UUID
    observation_id: uuid.UUID
    media_asset_id: uuid.UUID


class TranscriptionJobView(BaseModel):
    id: uuid.UUID
    state: str
    provider_mode: str
    model_id: str
    observation_id: uuid.UUID
    media_asset_id: uuid.UUID
    attempts: int
    failure_code: str | None
    created_at: datetime
    completed_at: datetime | None


class TranscriptionJobsView(BaseModel):
    items: list[TranscriptionJobView]
    total: int = 0
    next_cursor: str | None = None
    has_more: bool = False


def _settings_view(setting: TranscriptionSetting | None) -> TranscriptionSettingsView:
    return TranscriptionSettingsView(
        mode=cast(Literal["off", "local", "remote"], setting.mode) if setting else "off",
        model_id=setting.model_id if setting else None,
        provider_connection_id=setting.provider_connection_id if setting else None,
        version=setting.version if setting else 0,
    )


def _job_view(job: TranscriptionJob) -> TranscriptionJobView:
    return TranscriptionJobView.model_validate(job, from_attributes=True)


@router.get("/settings", response_model=TranscriptionSettingsView)
async def get_transcription_settings(
    principal: AdminPrincipal, session: DatabaseSession
) -> TranscriptionSettingsView:
    setting = await session.get(TranscriptionSetting, principal.workspace_id)
    return _settings_view(setting)


@router.put("/settings", response_model=TranscriptionSettingsView)
async def put_transcription_settings(
    request: TranscriptionSettingsUpdate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> TranscriptionSettingsView:
    await session.scalar(
        select(Workspace).where(Workspace.id == principal.workspace_id).with_for_update()
    )
    setting = await session.get(TranscriptionSetting, principal.workspace_id)
    if (setting.version if setting else 0) != request.expected_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Transcription settings changed"
        )
    model_id: str | None = None
    provider_id: uuid.UUID | None = None
    if request.mode == "local":
        if request.provider_connection_id is not None or request.model_id not in {
            None,
            LOCAL_MODEL_ID,
        }:
            raise HTTPException(status_code=422, detail="Local transcription uses the fixed model")
        model_id = LOCAL_MODEL_ID
    elif request.mode == "remote":
        model_id = (request.model_id or "").strip()
        if not model_id or len(model_id) > 500 or request.provider_connection_id is None:
            raise HTTPException(
                status_code=422, detail="Remote transcription requires provider and model"
            )
        provider = await session.scalar(
            select(ProviderConnection)
            .where(
                ProviderConnection.id == request.provider_connection_id,
                ProviderConnection.workspace_id == principal.workspace_id,
            )
            .with_for_update()
        )
        if (
            provider is None
            or provider.provider_type not in {"openai", "openai_compatible"}
            or provider.lifecycle_state == "retired"
        ):
            raise HTTPException(
                status_code=422,
                detail="A non-retired OpenAI-compatible workspace provider is required",
            )
        try:
            validated_transcription_base_url(provider)
        except ValueError as error:
            raise HTTPException(status_code=422, detail="Provider base URL is invalid") from error
        if provider.auth_strategy == "none":
            if provider.provider_type != "openai_compatible":
                raise HTTPException(status_code=422, detail="OpenAI requires provider credentials")
        elif provider.auth_strategy not in {"api_key", "bearer_token"}:
            raise HTTPException(status_code=422, detail="Provider authentication is unsupported")
        elif provider.credential_ciphertext is None:
            raise HTTPException(status_code=422, detail="Provider credentials are required")
        provider_id = provider.id
    elif request.model_id is not None or request.provider_connection_id is not None:
        raise HTTPException(status_code=422, detail="Off mode cannot select a model or provider")

    if setting is None:
        setting = TranscriptionSetting(workspace_id=principal.workspace_id)
        session.add(setting)
    setting.mode = request.mode
    setting.model_id = model_id
    setting.provider_connection_id = provider_id
    setting.version = request.expected_version + 1
    await session.commit()
    return _settings_view(setting)


@router.post("/jobs", response_model=TranscriptionJobView)
async def start_transcription_job(
    request: TranscriptionJobStart,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> TranscriptionJobView:
    node = await session.scalar(
        select(Node)
        .where(
            Node.id == request.node_id,
            Node.workspace_id == principal.workspace_id,
            Node.deleted_at.is_(None),
            Node.archived_at.is_(None),
        )
        .with_for_update()
    )
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")

    observation = await session.scalar(
        select(Observation)
        .where(
            Observation.id == request.observation_id,
            Observation.workspace_id == principal.workspace_id,
        )
        .with_for_update()
    )
    if observation is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Observation not found")

    linked = await session.scalar(
        select(ObservationNodeLink.observation_id).where(
            ObservationNodeLink.workspace_id == principal.workspace_id,
            ObservationNodeLink.node_id == node.id,
            ObservationNodeLink.observation_id == observation.id,
        )
    )
    if linked is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Observation is not linked to this node",
        )

    media_link = await session.scalar(
        select(ObservationMedia.media_asset_id).where(
            ObservationMedia.workspace_id == principal.workspace_id,
            ObservationMedia.observation_id == observation.id,
            ObservationMedia.media_asset_id == request.media_asset_id,
        )
    )
    if media_link is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Media asset is not linked to this observation",
        )

    media = await session.scalar(
        select(MediaAsset).where(
            MediaAsset.id == request.media_asset_id,
            MediaAsset.workspace_id == principal.workspace_id,
            MediaAsset.status == "available",
        )
    )
    if media is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Available media asset not found",
        )
    if not media.mime_type.startswith("audio/"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Only audio media can be transcribed",
        )

    job = await queue_transcription_job(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        observation_id=observation.id,
        media=media,
    )
    if job is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Transcription is not enabled or configured for this workspace",
        )
    await session.commit()
    return _job_view(job)


@router.get("/jobs", response_model=TranscriptionJobsView)
async def list_transcription_jobs(
    principal: PrincipalDependency,
    session: DatabaseSession,
    node_id: uuid.UUID | None = None,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_PAGE_SIZE,
) -> TranscriptionJobsView:
    scope = [TranscriptionJob.workspace_id == principal.workspace_id]
    if node_id is not None:
        scope.append(TranscriptionJob.node_id == node_id)
    total = int(await session.scalar(select(func.count(TranscriptionJob.id)).where(*scope)) or 0)
    jobs = (
        await session.scalars(
            newest_first(
                select(TranscriptionJob).where(*scope),
                TranscriptionJob.created_at,
                TranscriptionJob.id,
                cursor=decode_cursor(cursor),
                limit=limit,
            )
        )
    ).all()
    page = page_of(jobs, limit, lambda job: (job.created_at, job.id))
    return TranscriptionJobsView(
        items=[_job_view(job) for job in page.rows],
        total=total,
        next_cursor=page.next_cursor,
        has_more=page.has_more,
    )


@router.post("/jobs/{job_id}/retry", response_model=TranscriptionJobView)
async def retry_transcription_job(
    job_id: uuid.UUID, principal: AdminCsrfPrincipal, session: DatabaseSession
) -> TranscriptionJobView:
    node_id = await session.scalar(
        select(TranscriptionJob.node_id).where(
            TranscriptionJob.id == job_id,
            TranscriptionJob.workspace_id == principal.workspace_id,
        )
    )
    if node_id is None:
        raise HTTPException(status_code=404, detail="Transcription job not found")

    node = await session.scalar(
        select(Node)
        .where(
            Node.id == node_id,
            Node.workspace_id == principal.workspace_id,
        )
        .with_for_update()
    )
    if node is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Transcription evidence is no longer attached to a live node",
        )

    job = await session.scalar(
        select(TranscriptionJob)
        .where(
            TranscriptionJob.id == job_id,
            TranscriptionJob.workspace_id == principal.workspace_id,
        )
        .with_for_update()
    )
    if job is None:
        raise HTTPException(status_code=404, detail="Transcription job not found")
    if job.node_id != node_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Transcription job evidence changed while retrying",
        )
    if job.state != "failed":
        raise HTTPException(status_code=409, detail="Only failed transcription jobs may be retried")
    if node.deleted_at is not None or node.archived_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Transcription evidence is no longer attached to a live node",
        )

    linked_observation = await session.scalar(
        select(ObservationNodeLink.observation_id).where(
            ObservationNodeLink.workspace_id == principal.workspace_id,
            ObservationNodeLink.node_id == node.id,
            ObservationNodeLink.observation_id == job.observation_id,
        )
    )
    if linked_observation is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Transcription evidence is no longer linked to this node",
        )
    linked_media = await session.scalar(
        select(ObservationMedia.media_asset_id).where(
            ObservationMedia.workspace_id == principal.workspace_id,
            ObservationMedia.observation_id == job.observation_id,
            ObservationMedia.media_asset_id == job.media_asset_id,
        )
    )
    if linked_media is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Transcription evidence is no longer linked to this observation",
        )

    job.state = "queued"
    job.attempts = 0
    job.failure_code = None
    job.started_at = None
    job.completed_at = None
    enqueue_outbox(
        session,
        workspace_id=job.workspace_id,
        event_key=f"transcription:{job.id}:manual:{uuid.uuid7()}",
        topic="transcription.run",
        aggregate_type="transcription_job",
        aggregate_id=job.id,
        payload={"transcription_job_id": str(job.id)},
        priority=10,
    )
    await session.commit()
    return _job_view(job)
