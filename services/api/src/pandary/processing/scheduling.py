import uuid

from fastapi import HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import (
    IngestionBatch,
    IngestionEntry,
    MediaAsset,
    ObservationMedia,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    TranscriptionJob,
    UploadSession,
    Workspace,
)
from pandary.domain.operations import enqueue_outbox
from pandary.texts import phrase


class ProcessingProfileUnavailable(ValueError):
    """Raised when ingestion selects a profile revision that cannot accept new work."""


def expected_upload_count(entry: IngestionEntry) -> int:
    """Return the capture-declared upload count, ignoring legacy malformed manifests."""

    value = entry.source_manifest.get("expected_upload_count", 0)
    if isinstance(value, int) and not isinstance(value, bool) and value > 0:
        return value
    return 0


async def require_available_observation_media(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    observation_id: uuid.UUID,
    purpose: str,
) -> None:
    """Require every declared source upload, without retaining failed replacement history.

    A source observation can have several ingestion entries over its lifetime.  Only
    committed uploads that still resolve to an available attachment count toward the
    declarations on its entries.  A rejected historical attempt therefore cannot
    poison a later successful replacement, while partial/missing declarations remain
    a conflict for any consumer that needs the original evidence.
    """

    media_states = list(
        (
            await session.scalars(
                select(MediaAsset.status)
                .join(ObservationMedia, ObservationMedia.media_asset_id == MediaAsset.id)
                .where(
                    ObservationMedia.workspace_id == workspace_id,
                    ObservationMedia.observation_id == observation_id,
                    MediaAsset.workspace_id == workspace_id,
                )
            )
        ).all()
    )
    if any(media_state != "available" for media_state in media_states):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"All observation media must be available before {purpose}",
        )
    entries = list(
        (
            await session.scalars(
                select(IngestionEntry)
                .where(
                    IngestionEntry.workspace_id == workspace_id,
                    IngestionEntry.observation_id == observation_id,
                )
                .with_for_update()
            )
        ).all()
    )
    if not entries:
        return
    entry_ids = [entry.id for entry in entries]
    completed_upload_ids = set(
        (
            await session.scalars(
                select(UploadSession.id)
                .join(MediaAsset, MediaAsset.id == UploadSession.media_asset_id)
                .join(
                    ObservationMedia,
                    (ObservationMedia.media_asset_id == MediaAsset.id)
                    & (ObservationMedia.workspace_id == workspace_id),
                )
                .where(
                    UploadSession.workspace_id == workspace_id,
                    UploadSession.ingestion_entry_id.in_(entry_ids),
                    UploadSession.status == "committed",
                    MediaAsset.workspace_id == workspace_id,
                    MediaAsset.status == "available",
                    ObservationMedia.observation_id == observation_id,
                )
            )
        ).all()
    )
    required_uploads = sum(expected_upload_count(entry) for entry in entries)
    if len(completed_upload_ids) < required_uploads:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Observation media upload is incomplete. "
                f"Re-upload declared media before {purpose}."
            ),
        )


async def load_active_profile_revision(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> ProcessingProfileRevision:
    revision = await session.scalar(
        select(ProcessingProfileRevision).where(
            ProcessingProfileRevision.id == revision_id,
            ProcessingProfileRevision.workspace_id == workspace_id,
            ProcessingProfileRevision.lifecycle_state == "active",
        )
    )
    if revision is None:
        raise ProcessingProfileUnavailable("The selected processing profile revision is not active")
    return revision


async def load_capture_default_revision(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
) -> ProcessingProfileRevision | None:
    """Resolve a configured capture default under lock, or allow basic no-AI capture."""

    # Default changes lock this row first too, so a capture either sees the previous
    # default or waits and resolves the replacement; it cannot observe an empty gap.
    await session.scalar(select(Workspace).where(Workspace.id == workspace_id).with_for_update())

    profile = await session.scalar(
        select(ProcessingProfile)
        .where(
            ProcessingProfile.workspace_id == workspace_id,
            ProcessingProfile.is_capture_default,
        )
        .with_for_update()
    )
    if profile is None:
        return None
    revision = await session.scalar(
        select(ProcessingProfileRevision)
        .where(
            ProcessingProfileRevision.workspace_id == workspace_id,
            ProcessingProfileRevision.profile_id == profile.id,
            ProcessingProfileRevision.lifecycle_state == "active",
        )
        .order_by(ProcessingProfileRevision.revision.desc())
        .limit(1)
        .with_for_update()
    )
    if revision is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=phrase(
                "Capture-default profile “{name}” has no active revision. "
                "An administrator must activate a revision before capture can use it.",
                name=profile.display_name,
            ),
        )
    return revision


async def entry_media_types(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    observation_id: uuid.UUID,
) -> list[str]:
    return list(
        (
            await session.scalars(
                select(MediaAsset.mime_type)
                .join(ObservationMedia, ObservationMedia.media_asset_id == MediaAsset.id)
                .where(
                    ObservationMedia.observation_id == observation_id,
                    ObservationMedia.workspace_id == workspace_id,
                    MediaAsset.workspace_id == workspace_id,
                    MediaAsset.status == "available",
                )
                .order_by(ObservationMedia.position)
            )
        ).all()
    )


def enqueue_processing_run(
    session: AsyncSession,
    *,
    run: ProcessingRun,
    dispatch_key: str,
) -> None:
    enqueue_outbox(
        session,
        workspace_id=run.workspace_id,
        event_key=f"processing:{run.id}:dispatch:{dispatch_key}",
        topic="processing.run",
        aggregate_type="processing_run",
        aggregate_id=run.id,
        payload={"processing_run_id": str(run.id)},
        priority=run.priority,
    )


async def schedule_ingestion_entry(
    session: AsyncSession,
    *,
    batch: IngestionBatch,
    entry: IngestionEntry,
    profile_revision: ProcessingProfileRevision,
    requested_by_account_id: uuid.UUID,
) -> ProcessingRun:
    if entry.observation_id is None:
        raise ValueError("An ingestion entry needs an observation before processing can be queued")
    mime_types = await entry_media_types(
        session,
        workspace_id=batch.workspace_id,
        observation_id=entry.observation_id,
    )
    expected_uploads = expected_upload_count(entry)
    # Profile capabilities select compatible endpoints; only the capture's declaration
    # determines whether uploads must finish before it can run.
    runnable = expected_uploads == 0
    run = ProcessingRun(
        id=uuid.uuid7(),
        workspace_id=batch.workspace_id,
        profile_revision_id=profile_revision.id,
        observation_id=entry.observation_id,
        ingestion_entry_id=entry.id,
        requested_by_account_id=requested_by_account_id,
        idempotency_key=f"ingestion:{entry.id}:profile:{profile_revision.id}",
        state="runnable" if runnable else "pending",
        priority=10,
        input_manifest={
            "source": "ingestion",
            "available_media_types": mime_types,
            "expected_upload_count": expected_uploads,
            "committed_upload_count": 0,
            "retry_generation": 0,
        },
    )
    session.add(run)
    await session.flush()
    if runnable:
        entry.status = "queued"
        enqueue_processing_run(session, run=run, dispatch_key="initial")
    else:
        entry.status = "uploading"
    batch.status = "processing"
    return run


async def release_pending_runs_for_entry(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    entry: IngestionEntry,
) -> list[ProcessingRun]:
    if entry.observation_id is None:
        return []
    expected_uploads = expected_upload_count(entry)
    committed_upload_count = 0
    if expected_uploads:
        committed_upload_count = int(
            await session.scalar(
                select(func.count(UploadSession.id)).where(
                    UploadSession.workspace_id == workspace_id,
                    UploadSession.ingestion_entry_id == entry.id,
                    UploadSession.status == "committed",
                )
            )
            or 0
        )
        if committed_upload_count < expected_uploads:
            entry.status = "uploading"
            return []
    active_asr = await session.scalar(
        select(TranscriptionJob.id)
        .where(
            TranscriptionJob.workspace_id == workspace_id,
            TranscriptionJob.observation_id == entry.observation_id,
            TranscriptionJob.state.in_(("queued", "running", "retry_wait")),
        )
        .limit(1)
    )
    if active_asr is not None:
        entry.status = "uploading"
        return []
    runs = list(
        (
            await session.scalars(
                select(ProcessingRun)
                .where(
                    ProcessingRun.workspace_id == workspace_id,
                    ProcessingRun.ingestion_entry_id == entry.id,
                    ProcessingRun.state == "pending",
                )
                .with_for_update()
            )
        ).all()
    )
    if not runs:
        return []
    mime_types = await entry_media_types(
        session,
        workspace_id=workspace_id,
        observation_id=entry.observation_id,
    )
    released: list[ProcessingRun] = []
    for run in runs:
        # Every upload this capture declared is committed, so missing optional media
        # must not leave the run pending indefinitely.
        run.state = "runnable"
        run.input_manifest = {
            **run.input_manifest,
            "available_media_types": mime_types,
            "committed_upload_count": committed_upload_count,
        }
        enqueue_processing_run(session, run=run, dispatch_key="media-ready")
        released.append(run)
    if released:
        entry.status = "queued"
    return released
