import asyncio
import hashlib
import time
import uuid
from collections import deque
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path, PurePosixPath
from typing import Literal

import anyio
from fastapi import APIRouter, HTTPException, Request, status
from fastapi.responses import FileResponse, Response
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession
from starlette.requests import ClientDisconnect
from starlette.types import Message, Receive

from pandary.api.conditional import etag_matches
from pandary.config import Settings
from pandary.db.locks import LockConnection, hold_slot, upload_lock_key, upload_lock_prefix
from pandary.db.models import (
    AuditEvent,
    CaptureRecoveryMediaExpectation,
    CaptureRecoveryReceipt,
    ChangeEvent,
    IngestionBatch,
    IngestionEntry,
    MediaAsset,
    Node,
    Observation,
    ObservationMedia,
    OutboxEvent,
    UploadSession,
)
from pandary.dependencies import (
    CsrfPrincipal,
    DatabaseSession,
    Principal,
    PrincipalDependency,
    SettingsDependency,
)
from pandary.domain.capture_recovery import maybe_complete_capture_recovery
from pandary.domain.operations import enqueue_outbox
from pandary.media.derivatives import trusted_image_dimensions, verified_image_dimensions
from pandary.media.image_derivatives.encoding import ImageEncoderUnavailable
from pandary.media.image_derivatives.profiles import ImageVariant
from pandary.media.image_derivatives.service import (
    ensure_image_derivatives,
    expected_profile,
    get_ready_derivative,
    image_derivative_eligible,
)
from pandary.media.storage import (
    content_addressed_storage_key,
    promote_temporary_file,
    remove_if_present,
    safe_media_path,
)
from pandary.processing.scheduling import release_pending_runs_for_entry
from pandary.processing.transcription import queue_transcription_job

router = APIRouter(prefix="/media", tags=["media"])

_FOCUS_REVIEW_STAGING_SEGMENT = "focus-review-evidence"
_UPLOAD_LOCK_POLL_SECONDS = 0.1
_PROBE_BUFFER_LIMIT = 64 * 1024

SUPPORTED_MEDIA_TYPES = frozenset(
    {
        "image/jpeg",
        "image/png",
        "image/webp",
        "image/avif",
        "image/heic",
        "image/heif",
        "audio/mpeg",
        "audio/mp4",
        "audio/ogg",
        "audio/wav",
        "audio/webm",
        "audio/flac",
        "audio/3gpp",
        "application/pdf",
        "text/plain",
    }
)


def media_signature_matches(mime_type: str, header: bytes) -> bool:
    if mime_type == "image/jpeg":
        return header.startswith(b"\xff\xd8\xff")
    if mime_type == "image/png":
        return header.startswith(b"\x89PNG\r\n\x1a\n")
    if mime_type == "image/webp":
        return header.startswith(b"RIFF") and header[8:12] == b"WEBP"
    if mime_type in {"image/avif", "image/heic", "image/heif"}:
        if header[4:8] != b"ftyp":
            return False
        brand = header[8:12]
        allowed_brands = {
            "image/avif": {b"avif", b"avis"},
            "image/heic": {b"heic", b"heix", b"hevc", b"hevx"},
            "image/heif": {b"mif1", b"msf1", b"heic", b"heix"},
        }
        return brand in allowed_brands[mime_type]
    if mime_type == "application/pdf":
        return header.startswith(b"%PDF-")
    if mime_type == "audio/wav":
        return header.startswith(b"RIFF") and header[8:12] == b"WAVE"
    if mime_type == "audio/ogg":
        return header.startswith(b"OggS")
    if mime_type == "audio/flac":
        return header.startswith(b"fLaC")
    if mime_type == "audio/mpeg":
        return header.startswith(b"ID3") or (len(header) >= 2 and header[0] == 0xFF)
    if mime_type in {"audio/mp4", "audio/3gpp"}:
        return header[4:8] == b"ftyp"
    if mime_type == "audio/webm":
        return header.startswith(b"\x1aE\xdf\xa3")
    if mime_type == "text/plain":
        return b"\x00" not in header
    return False


class UploadSessionManifest(BaseModel):
    """Normalized immutable upload bytes manifest shared by upload entry points."""

    client_upload_id: uuid.UUID
    expected_sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    expected_size: int = Field(ge=0)
    mime_type: str = Field(min_length=1, max_length=255)

    @field_validator("expected_sha256")
    @classmethod
    def normalize_sha256(cls, value: str) -> str:
        return value.casefold()

    @field_validator("mime_type")
    @classmethod
    def normalize_mime_type(cls, value: str) -> str:
        return value.strip().casefold()


class UploadSessionCreate(UploadSessionManifest):
    ingestion_entry_id: uuid.UUID | None = None


class MediaAssetView(BaseModel):
    id: uuid.UUID
    sha256: str
    mime_type: str
    byte_size: int
    width: int | None = None
    height: int | None = None
    derivation: dict[str, object] | None = None
    status: str


class UploadSessionView(BaseModel):
    id: uuid.UUID
    client_upload_id: uuid.UUID
    ingestion_entry_id: uuid.UUID | None
    expected_sha256: str
    expected_size: int
    committed_size: int
    mime_type: str
    status: str
    expires_at: datetime
    media: MediaAssetView | None = None
    upload_url: str | None = None
    deduplicated: bool = False


def _media_view(media: MediaAsset | None) -> MediaAssetView | None:
    if media is None:
        return None
    return MediaAssetView(
        id=media.id,
        sha256=media.sha256,
        mime_type=media.mime_type,
        byte_size=media.byte_size,
        width=media.width,
        height=media.height,
        derivation=_safe_derivation(media),
        status=media.status,
    )


def _recovery_media_manifest_conflicts(
    media: MediaAsset | None,
    request: UploadSessionManifest,
) -> bool:
    """Return whether a selected same-SHA original cannot satisfy recovery."""

    return media is not None and (
        media.sha256 != request.expected_sha256
        or media.byte_size != request.expected_size
        or media.mime_type != request.mime_type
    )


def _raise_recovery_media_conflict() -> None:
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail="The recovery expectation conflicts with an existing asset for the same SHA-256",
    )


def _safe_derivation(media: MediaAsset) -> dict[str, object] | None:
    """Expose only crop-transform metadata, never lineage or worker internals."""

    derivation = media.derivation
    if (
        media.original_asset_id is None
        or not isinstance(derivation, dict)
        or derivation.get("schema") != "crop_v1"
        or derivation.get("algorithm") != "pillow_orientation_crop_v1"
        or not isinstance(derivation.get("source_media_id"), str)
        or not isinstance(derivation.get("coordinate_space"), str)
        or not isinstance(derivation.get("rect"), dict)
    ):
        return None
    rect = derivation["rect"]
    if set(rect) != {"x", "y", "width", "height"} or not all(
        isinstance(rect.get(key), str) for key in ("x", "y", "width", "height")
    ):
        return None
    return {
        "schema": "crop_v1",
        "source_media_id": derivation["source_media_id"],
        "coordinate_space": derivation["coordinate_space"],
        "rect": {key: rect[key] for key in ("x", "y", "width", "height")},
    }


async def _verified_crop_source_dimensions(
    *,
    media_root: Path,
    storage_key: str,
    mime_type: str,
    sha256: str,
) -> tuple[int, int]:
    """Return exact, orientation-normalized dimensions for an available image.

    This deliberately performs no database work.  Callers snapshot immutable
    asset identity before this filesystem read and lock/revalidate afterwards,
    so verification never holds a row lock across hashing or image decoding.
    """

    if not mime_type.startswith("image/"):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Media is not a supported image crop source",
        )
    try:
        path = safe_media_path(media_root, storage_key)
    except RuntimeError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Media content is temporarily unavailable",
        ) from error
    if not await asyncio.to_thread(path.is_file):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Media content is temporarily unavailable",
        )
    dimensions = await asyncio.to_thread(verified_image_dimensions, path, mime_type, sha256)
    if dimensions is not None:
        return dimensions
    if not await asyncio.to_thread(path.is_file):
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Media content is temporarily unavailable",
        )
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail="Media is not a supported verified image crop source",
    )


def _upload_view(
    upload: UploadSession, media: MediaAsset | None = None, *, deduplicated: bool = False
) -> UploadSessionView:
    return UploadSessionView(
        id=upload.id,
        client_upload_id=upload.client_upload_id,
        ingestion_entry_id=upload.ingestion_entry_id,
        expected_sha256=upload.expected_sha256,
        expected_size=upload.expected_size,
        committed_size=upload.committed_size,
        mime_type=upload.mime_type,
        status=upload.status,
        expires_at=upload.expires_at,
        media=_media_view(media),
        upload_url=None if upload.status == "committed" else f"/api/v1/media/uploads/{upload.id}",
        deduplicated=deduplicated,
    )


def _temporary_storage_key(
    *, workspace_id: uuid.UUID, upload_id: uuid.UUID, require_focus_later: bool
) -> str:
    """Build a server-owned persisted attachment-policy marker for an upload.

    Upload sessions predate the Focus Review endpoint, so adding a policy column
    would require a migration for a single internal bit.  The storage key is
    already immutable, server-generated, and persisted for each session.  Its
    exact Focus-only form is therefore a safe durable marker that the commit
    path can rederive after retries or process restarts.  Clients never provide
    or control this value.
    """

    parts = ["staging", str(workspace_id)]
    if require_focus_later:
        parts.append(_FOCUS_REVIEW_STAGING_SEGMENT)
    parts.append(f"{upload_id}.part")
    return str(PurePosixPath(*parts))


def _requires_focus_later(upload: UploadSession) -> bool:
    """Return whether this persisted upload must obey Focus Later policy."""

    return upload.temporary_storage_key == _temporary_storage_key(
        workspace_id=upload.workspace_id,
        upload_id=upload.id,
        require_focus_later=True,
    )


async def _entry_for_workspace(
    session: AsyncSession, workspace_id: uuid.UUID, entry_id: uuid.UUID
) -> IngestionEntry:
    entry = await session.scalar(
        select(IngestionEntry).where(
            IngestionEntry.id == entry_id,
            IngestionEntry.workspace_id == workspace_id,
        )
    )
    if entry is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Unknown ingestion entry",
        )
    return entry


async def _require_focus_later_pair(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    entry: IngestionEntry,
    node: Node,
) -> None:
    """Revalidate the server-persisted Later policy under the final node lock."""

    if entry.node_id != node.id or entry.observation_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The capture no longer accepts Focus Review evidence",
        )
    exact_later_pair = await session.scalar(
        select(IngestionEntry.id)
        .join(
            IngestionBatch,
            (IngestionBatch.id == IngestionEntry.batch_id)
            & (IngestionBatch.workspace_id == IngestionEntry.workspace_id),
        )
        .join(
            Observation,
            (Observation.id == IngestionEntry.observation_id)
            & (Observation.workspace_id == IngestionEntry.workspace_id),
        )
        .where(
            IngestionEntry.id == entry.id,
            IngestionEntry.workspace_id == workspace_id,
            IngestionEntry.node_id == node.id,
            IngestionBatch.manifest["processing_intent"].as_string() == "none",
            Observation.node_id == node.id,
        )
    )
    if exact_later_pair is None or node.record_state != "captured":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The capture no longer accepts Focus Review evidence",
        )


async def _attach_media_to_entry(
    session: AsyncSession,
    *,
    principal: Principal,
    entry: IngestionEntry,
    media: MediaAsset,
    require_focus_later: bool = False,
) -> None:
    if entry.observation_id is None or entry.node_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The ingestion entry has not created its catalogue record",
        )
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 1))"),
        {"key": str(entry.observation_id)},
    )
    # An upload can be created while its capture is valid, then reach commit after
    # the record has been archived or deleted.  Never attach evidence to a record
    # whose lifecycle no longer permits mutation.
    node = await session.scalar(
        select(Node)
        .where(
            Node.id == entry.node_id,
            Node.workspace_id == principal.workspace_id,
        )
        .with_for_update()
    )
    if node is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Catalogue node is missing"
        )
    if node.archived_at is not None or node.deleted_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Catalogue node can no longer accept evidence",
        )
    if require_focus_later:
        await _require_focus_later_pair(
            session,
            workspace_id=principal.workspace_id,
            entry=entry,
            node=node,
        )
    already_attached = await session.scalar(
        select(ObservationMedia.media_asset_id).where(
            ObservationMedia.workspace_id == principal.workspace_id,
            ObservationMedia.observation_id == entry.observation_id,
            ObservationMedia.media_asset_id == media.id,
        )
    )
    if already_attached is not None:
        await queue_transcription_job(
            session,
            workspace_id=principal.workspace_id,
            node_id=node.id,
            observation_id=entry.observation_id,
            media=media,
        )
        await release_pending_runs_for_entry(
            session,
            workspace_id=principal.workspace_id,
            entry=entry,
        )
        return
    previous_position = await session.scalar(
        select(func.coalesce(func.max(ObservationMedia.position), -1)).where(
            ObservationMedia.workspace_id == principal.workspace_id,
            ObservationMedia.observation_id == entry.observation_id,
        )
    )
    assert previous_position is not None
    next_position = previous_position + 1
    session.add(
        ObservationMedia(
            workspace_id=principal.workspace_id,
            observation_id=entry.observation_id,
            media_asset_id=media.id,
            role="original",
            position=next_position,
        )
    )
    await session.flush()
    await queue_transcription_job(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        observation_id=entry.observation_id,
        media=media,
    )
    node.version += 1
    entry.status = "accepted"
    session.add(
        ChangeEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            entity_type="node",
            entity_id=node.id,
            operation="evidence_added",
            entity_version=node.version,
            changed_fields={"media_asset_id": str(media.id)},
            operation_id=entry.client_entry_id,
        )
    )
    enqueue_outbox(
        session,
        workspace_id=principal.workspace_id,
        event_key=f"node:{node.id}:project:{node.version}",
        topic="catalogue.project",
        aggregate_type="node",
        aggregate_id=node.id,
        payload={"node_id": str(node.id), "source_version": node.version},
        priority=20,
    )
    await release_pending_runs_for_entry(
        session,
        workspace_id=principal.workspace_id,
        entry=entry,
    )
    await maybe_complete_capture_recovery(
        session,
        workspace_id=principal.workspace_id,
        target_entry_id=entry.id,
        actor_account_id=principal.account_id,
        device_id=principal.device_id,
    )


async def _validate_recovery_upload_manifest(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    entry: IngestionEntry,
    request: UploadSessionManifest,
) -> CaptureRecoveryReceipt | None:
    """Gate recovery uploads before allocating an upload session.

    The receipt and all expectation rows are locked before a new UploadSession
    is allocated. Existing upload retries already hold their upload row lock;
    both paths then proceed receipt -> expectation rows, matching completion's
    upload-row -> receipt order and avoiding a lock inversion.
    """

    receipt = await session.scalar(
        select(CaptureRecoveryReceipt)
        .where(
            CaptureRecoveryReceipt.workspace_id == workspace_id,
            CaptureRecoveryReceipt.target_entry_id == entry.id,
        )
        .with_for_update()
    )
    if receipt is None or receipt.state == "completed":
        return None
    expectations = (
        await session.scalars(
            select(CaptureRecoveryMediaExpectation)
            .where(
                CaptureRecoveryMediaExpectation.workspace_id == workspace_id,
                CaptureRecoveryMediaExpectation.receipt_id == receipt.id,
            )
            .with_for_update()
        )
    ).all()
    expectation = next(
        (item for item in expectations if item.client_upload_id == request.client_upload_id),
        None,
    )
    if expectation is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This upload is not listed in the active capture recovery manifest",
        )
    if (
        expectation.expected_sha256 != request.expected_sha256
        or expectation.expected_size != request.expected_size
        or expectation.mime_type != request.mime_type
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The upload manifest does not match the active capture recovery expectation",
        )
    return receipt


async def create_upload_session_for_entry(
    request: UploadSessionManifest,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
    *,
    entry: IngestionEntry | None,
    require_focus_later: bool = False,
) -> UploadSessionView:
    if request.expected_size > settings.maximum_upload_bytes:
        raise HTTPException(
            status_code=status.HTTP_413_CONTENT_TOO_LARGE,
            detail="Upload exceeds the configured size limit",
        )
    if request.mime_type not in SUPPORTED_MEDIA_TYPES:
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Unsupported media type",
        )
    if require_focus_later and entry is None:
        raise RuntimeError("Focus Review uploads require an authoritative ingestion entry")
    # The database uniqueness constraint is the final guard.  This transaction
    # lock keeps normal replay deterministic as well: concurrent identical
    # creates observe one committed session, while divergent manifests still get
    # the ordinary conflict response instead of a transient unique violation.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 15))"),
        {"key": f"upload-session:{principal.workspace_id}:{request.client_upload_id}"},
    )
    existing_upload = await session.scalar(
        select(UploadSession)
        .where(
            UploadSession.workspace_id == principal.workspace_id,
            UploadSession.client_upload_id == request.client_upload_id,
        )
        .with_for_update()
    )
    # Recovery upload lock order is: client-upload advisory lock, existing
    # upload row (when present), recovery receipt, expectation rows.  The PUT
    # path follows the same upload-row -> receipt order before completion, so a
    # retry cannot deadlock while the receipt is being completed.  New recovery
    # uploads validate the locked receipt/expectations before allocating any
    # UploadSession row.
    recovery_receipt = None
    if entry is not None:
        recovery_receipt = await _validate_recovery_upload_manifest(
            session,
            workspace_id=principal.workspace_id,
            entry=entry,
            request=request,
        )
    if existing_upload is not None:
        if (
            existing_upload.expected_sha256 != request.expected_sha256
            or existing_upload.expected_size != request.expected_size
            or existing_upload.mime_type != request.mime_type
            or existing_upload.ingestion_entry_id != (entry.id if entry is not None else None)
            or _requires_focus_later(existing_upload) != require_focus_later
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The client upload ID was already used for different content",
            )
        media = None
        if existing_upload.media_asset_id is not None:
            media = await session.scalar(
                select(MediaAsset).where(
                    MediaAsset.id == existing_upload.media_asset_id,
                    MediaAsset.workspace_id == principal.workspace_id,
                )
            )
        if recovery_receipt is not None and media is None:
            # A pending recovery session can outlive an ordinary upload that
            # commits the same SHA. Re-check storage on every retry instead of
            # returning a stale pending session.
            media = await session.scalar(
                select(MediaAsset).where(
                    MediaAsset.workspace_id == principal.workspace_id,
                    MediaAsset.sha256 == request.expected_sha256,
                    MediaAsset.original_asset_id.is_(None),
                    MediaAsset.status == "available",
                )
            )
        if recovery_receipt is not None and _recovery_media_manifest_conflicts(media, request):
            _raise_recovery_media_conflict()
        if (
            recovery_receipt is not None
            and media is not None
            and existing_upload.media_asset_id is None
        ):
            existing_upload.media_asset_id = media.id
            existing_upload.status = "committed"
            existing_upload.committed_size = request.expected_size
            existing_upload.committed_at = datetime.now(UTC)
            existing_upload.failure_reason = None
            if entry is not None:
                await _attach_media_to_entry(
                    session,
                    principal=principal,
                    entry=entry,
                    media=media,
                    require_focus_later=require_focus_later,
                )
            await session.commit()
            return _upload_view(existing_upload, media, deduplicated=True)
        if media is None and (
            existing_upload.status in {"rejected", "expired"}
            or existing_upload.expires_at <= datetime.now(UTC)
        ):
            # A stable client upload ID must survive an outage, process death, and a
            # session expiry. Resetting the identical manifest makes retry safe while
            # still rejecting any attempt to reuse the ID for different bytes.
            existing_upload.status = "pending"
            existing_upload.committed_size = 0
            existing_upload.failure_reason = None
            existing_upload.expires_at = datetime.now(UTC) + timedelta(
                hours=settings.upload_session_lifetime_hours
            )
            existing_upload.committed_at = None
            await session.commit()
        return _upload_view(existing_upload, media, deduplicated=media is not None)

    media = await session.scalar(
        select(MediaAsset).where(
            MediaAsset.workspace_id == principal.workspace_id,
            MediaAsset.sha256 == request.expected_sha256,
            MediaAsset.original_asset_id.is_(None),
            MediaAsset.status == "available",
        )
    )
    if (
        recovery_receipt is not None
        and media is not None
        and (media.byte_size != request.expected_size or media.mime_type != request.mime_type)
    ):
        # Storage deduplicates originals by workspace + SHA-256.  Refuse to
        # allocate this client upload ID rather than binding an incompatible
        # existing asset to an exact recovery expectation.
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "The recovery expectation conflicts with an existing asset for the same SHA-256"
            ),
        )
    upload_id = uuid.uuid7()
    upload = UploadSession(
        id=upload_id,
        workspace_id=principal.workspace_id,
        client_upload_id=request.client_upload_id,
        ingestion_entry_id=entry.id if entry is not None else None,
        media_asset_id=media.id if media is not None else None,
        expected_sha256=request.expected_sha256,
        expected_size=request.expected_size,
        committed_size=request.expected_size if media is not None else 0,
        mime_type=request.mime_type,
        temporary_storage_key=str(
            _temporary_storage_key(
                workspace_id=principal.workspace_id,
                upload_id=upload_id,
                require_focus_later=require_focus_later,
            )
        ),
        status="committed" if media is not None else "pending",
        expires_at=datetime.now(UTC) + timedelta(hours=settings.upload_session_lifetime_hours),
        committed_at=datetime.now(UTC) if media is not None else None,
    )
    session.add(upload)
    if media is not None and entry is not None:
        await _attach_media_to_entry(
            session,
            principal=principal,
            entry=entry,
            media=media,
            require_focus_later=require_focus_later,
        )
    await session.commit()
    return _upload_view(upload, media, deduplicated=media is not None)


@router.post("/uploads", response_model=UploadSessionView, status_code=status.HTTP_201_CREATED)
async def create_upload_session(
    request: UploadSessionCreate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> UploadSessionView:
    entry = None
    if request.ingestion_entry_id is not None:
        entry = await _entry_for_workspace(
            session, principal.workspace_id, request.ingestion_entry_id
        )
    return await create_upload_session_for_entry(
        request,
        principal,
        session,
        settings,
        entry=entry,
        require_focus_later=False,
    )


@dataclass(frozen=True, slots=True)
class _WritableUpload:
    upload: UploadSession
    entry: IngestionEntry | None
    recovery_receipt: CaptureRecoveryReceipt | None


@dataclass(frozen=True, slots=True)
class _StreamFailure:
    """A body that cannot become media, recorded under the row lock at finalise."""

    detail: str
    reason: str
    received: int | None = None


def _upload_in_progress() -> HTTPException:
    # 503, not 409: clients treat a 409 as a conflict to surface, but this is a wait to retry.
    return HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail={
            "code": "upload_in_progress",
            "message": "Another request is still sending this upload. Try again shortly.",
        },
        headers={"Retry-After": "5"},
    )


class _BufferedReceive:
    """An ASGI receive that can look for a disconnect without losing body chunks.

    ``Request.is_disconnected`` discards a pending body message. This keeps it and
    replays it, so a request can check on its client while it waits for the upload lock.
    """

    def __init__(self, receive: Receive, *, limit: int = _PROBE_BUFFER_LIMIT) -> None:
        self._receive = receive
        self._buffer: deque[Message] = deque()
        self._buffered_bytes = 0
        self._limit = limit
        self._disconnected = False

    async def __call__(self) -> Message:
        if self._buffer:
            message = self._buffer.popleft()
            self._buffered_bytes -= len(message.get("body", b""))
            return message
        return await self._receive()

    async def disconnected(self) -> bool:
        if self._disconnected:
            return True
        if self._buffered_bytes >= self._limit:
            # Each probe lets the server read more of the body. Past the limit stop
            # looking and let TCP back-pressure hold the client, as it did before.
            return False
        try:
            message = await asyncio.wait_for(self._receive(), timeout=0.01)
        except TimeoutError:
            return False
        self._buffer.append(message)
        self._buffered_bytes += len(message.get("body", b""))
        self._disconnected = message["type"] == "http.disconnect"
        return self._disconnected


async def _remove_attempt_files(stored: Path) -> None:
    """After a commit, drop what dead attempts left: ``{id}.*.part`` and ``{id}.part``.

    A writer still streaming is one whose lock was lost; its finalise fails and its
    own cleanup tolerates the file being gone.
    """
    with suppress(Exception):
        leftovers = await asyncio.to_thread(
            lambda: [stored, *stored.parent.glob(f"{stored.stem}.*.part")]
        )
        for path in leftovers:
            await remove_if_present(path)


async def _poll_upload_lock() -> None:
    await asyncio.sleep(_UPLOAD_LOCK_POLL_SECONDS)


async def _replay_committed_upload(
    session: AsyncSession,
    upload: UploadSession,
    principal: Principal,
    settings: Settings,
) -> UploadSessionView:
    media = await session.scalar(
        select(MediaAsset).where(
            MediaAsset.id == upload.media_asset_id,
            MediaAsset.workspace_id == principal.workspace_id,
        )
    )
    view = _upload_view(upload, media, deduplicated=True)
    if media is not None:
        try:
            async with session.begin_nested():
                await ensure_image_derivatives(session, media, settings)
            await session.commit()
        except ImageEncoderUnavailable, SQLAlchemyError:
            await session.rollback()
    return view


async def _lock_upload_for_write(
    session: AsyncSession,
    principal: Principal,
    upload_id: uuid.UUID,
    settings: Settings,
    *,
    check_clock: bool = True,
) -> UploadSessionView | _WritableUpload:
    """Lock the upload row and run every check that decides whether bytes may be written.

    Runs before the body is read and again before it is promoted, so expiry,
    rejection and recovery-manifest changes made while it streamed are honoured.
    Returns the replayed view when the upload is already committed. Finalising passes
    ``check_clock=False``: the clock was validated before the body was read, and an
    upload that runs past ``expires_at`` while it streams is still accepted. An explicit
    change of status is not.
    """
    upload = await session.scalar(
        select(UploadSession)
        .where(
            UploadSession.id == upload_id,
            UploadSession.workspace_id == principal.workspace_id,
        )
        .with_for_update()
    )
    if upload is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found")
    if upload.status == "committed":
        return await _replay_committed_upload(session, upload, principal, settings)
    entry = None
    recovery_receipt = None
    if upload.ingestion_entry_id is not None:
        entry = await _entry_for_workspace(
            session,
            principal.workspace_id,
            upload.ingestion_entry_id,
        )
        recovery_receipt = await _validate_recovery_upload_manifest(
            session,
            workspace_id=principal.workspace_id,
            entry=entry,
            request=UploadSessionManifest(
                client_upload_id=upload.client_upload_id,
                expected_sha256=upload.expected_sha256,
                expected_size=upload.expected_size,
                mime_type=upload.mime_type,
            ),
        )
    if upload.status in {"rejected", "expired"} or (
        check_clock and upload.expires_at <= datetime.now(UTC)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Upload is no longer writable"
        )
    return _WritableUpload(upload, entry, recovery_receipt)


@router.put("/uploads/{upload_id}", response_model=UploadSessionView)
async def upload_media(
    upload_id: uuid.UUID,
    request: Request,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> UploadSessionView:
    """Receive an upload body without a transaction, a row lock or a pooled connection.

    A session advisory lock on the upload, held on a lock-pool connection for the
    whole request, serialises requests for the same upload and keeps the staging
    sweeper away. The row is locked only in two short transactions, before the body is
    read and before it is promoted, in the order upload lock, row lock, ``media-final``
    lock.
    """
    engine = session.bind
    if not isinstance(engine, AsyncEngine):
        raise TypeError("Uploads require an async database engine")
    # Authentication left a read transaction open; the wait for the lock can be long.
    await session.commit()
    declared = request.headers.get("content-length", "")
    if declared.isdecimal() and int(declared) > settings.maximum_upload_bytes:
        # Refuse before waiting for the lock, with the answer the stream check gives.
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Uploaded body exceeds its manifest",
        )
    body = _BufferedReceive(request.receive)

    async def stop_if_client_left() -> None:
        if await body.disconnected():
            raise ClientDisconnect

    async with hold_slot(
        engine,
        key_prefix=upload_lock_prefix(principal.workspace_id, upload_id),
        slots=1,
        busy=_upload_in_progress,
        deadline=time.monotonic() + settings.upload_lock_wait_seconds,
        poll=_poll_upload_lock,
        before_attempt=stop_if_client_left,
    ) as held:
        return await _receive_upload(
            upload_id,
            Request(request.scope, receive=body),
            principal,
            session,
            settings,
            held.locks,
        )


async def _receive_upload(
    upload_id: uuid.UUID,
    request: Request,
    principal: Principal,
    session: AsyncSession,
    settings: Settings,
    locks: LockConnection,
) -> UploadSessionView:
    # Phase 1: a short transaction that decides whether the body may be written.
    opening = await _lock_upload_for_write(session, principal, upload_id, settings)
    if isinstance(opening, UploadSessionView):
        return opening
    upload = opening.upload
    declared_length = request.headers.get("content-length")
    if declared_length is not None:
        try:
            parsed_length = int(declared_length)
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_400_BAD_REQUEST, detail="Invalid Content-Length"
            ) from error
        if parsed_length != upload.expected_size:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Content-Length does not match the upload manifest",
            )

    expected_size = upload.expected_size
    expected_sha256 = upload.expected_sha256
    mime_type = upload.mime_type
    # Each attempt writes its own file. If the lock connection dies the advisory lock is
    # gone and a retry may run beside this request; separate files mean neither can
    # truncate, unlink or promote the other's bytes.
    stored = safe_media_path(settings.media_root, upload.temporary_storage_key)
    staging_path = stored.with_name(f"{stored.stem}.{uuid.uuid4().hex}.part")
    # End the transaction and release the row lock. The row is left as it is, so a
    # disconnect leaves the upload retryable and a failure at finalise rolls back to
    # what the client was told.
    await session.commit()

    # Phase 2: no transaction and no row lock while the body streams to disk. The
    # advisory lock admits one writer per upload, so one staging path per upload is safe.
    await asyncio.to_thread(staging_path.parent.mkdir, parents=True, exist_ok=True)
    digest = hashlib.sha256()
    signature_header = bytearray()
    received = 0
    failure: _StreamFailure | None = None
    try:
        async with await anyio.open_file(staging_path, "xb") as output:
            async for chunk in request.stream():
                received += len(chunk)
                if received > expected_size or received > settings.maximum_upload_bytes:
                    raise ValueError("Uploaded body exceeds its manifest")
                if len(signature_header) < 32:
                    signature_header.extend(chunk[: 32 - len(signature_header)])
                digest.update(chunk)
                await output.write(chunk)
    except ValueError as error:
        failure = _StreamFailure(detail=str(error), reason=str(error))
    except BaseException:
        with suppress(BaseException):
            await remove_if_present(staging_path)
        raise

    actual_sha256 = digest.hexdigest()
    trusted_dimensions: tuple[int, int] | None = None
    if failure is None and (
        received != expected_size
        or actual_sha256 != expected_sha256
        or not media_signature_matches(mime_type, bytes(signature_header))
    ):
        failure = _StreamFailure(
            detail="Uploaded bytes do not match the manifest",
            reason="Uploaded bytes do not match the declared media manifest",
            received=received,
        )
    try:
        if failure is None:
            trusted_dimensions = await asyncio.to_thread(
                trusted_image_dimensions,
                staging_path,
                mime_type,
            )
        # Phase 3: a short transaction that repeats the phase 1 checks on the row as it
        # is now, then promotes.
        session.expunge_all()
        closing = await _lock_upload_for_write(
            session, principal, upload_id, settings, check_clock=False
        )
        if isinstance(closing, _WritableUpload):
            # A rejection is recorded under the lock too: an orphaned attempt must not
            # mark an upload rejected while a live attempt is receiving good bytes.
            await locks.ensure_held(upload_lock_key(principal.workspace_id, upload_id))
    except BaseException:
        with suppress(BaseException):
            await remove_if_present(staging_path)
        raise
    if isinstance(closing, UploadSessionView):
        await remove_if_present(staging_path)
        return closing
    upload = closing.upload
    entry = closing.entry
    recovery_receipt = closing.recovery_receipt
    if failure is not None:
        await remove_if_present(staging_path)
        upload.status = "rejected"
        upload.failure_reason = failure.reason
        if failure.received is not None:
            upload.committed_size = failure.received
        await session.commit()
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=failure.detail)

    storage_key = content_addressed_storage_key(
        workspace_id=principal.workspace_id,
        namespace="originals",
        sha256=actual_sha256,
    )
    final_path = safe_media_path(settings.media_root, storage_key)
    # Serialize promotion of identical workspace-local bytes.  When this request
    # creates the final hard-link, no concurrent uploader can commit a database
    # reference to it until this transaction commits or compensates it away.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 16))"),
        {"key": f"media-final:{principal.workspace_id}:{actual_sha256}"},
    )
    final_path_created = False
    try:
        final_path_created = await promote_temporary_file(
            temporary_path=staging_path,
            final_path=final_path,
        )
    finally:
        await remove_if_present(staging_path)

    try:
        if recovery_receipt is not None:
            existing_media = await session.scalar(
                select(MediaAsset).where(
                    MediaAsset.workspace_id == principal.workspace_id,
                    MediaAsset.sha256 == actual_sha256,
                    MediaAsset.original_asset_id.is_(None),
                    MediaAsset.status == "available",
                )
            )
            if _recovery_media_manifest_conflicts(
                existing_media,
                UploadSessionManifest(
                    client_upload_id=upload.client_upload_id,
                    expected_sha256=upload.expected_sha256,
                    expected_size=upload.expected_size,
                    mime_type=upload.mime_type,
                ),
            ):
                _raise_recovery_media_conflict()
        media_id = uuid.uuid7()
        media_statement = (
            insert(MediaAsset)
            .values(
                id=media_id,
                workspace_id=principal.workspace_id,
                sha256=actual_sha256,
                storage_key=storage_key,
                mime_type=upload.mime_type,
                byte_size=received,
                width=trusted_dimensions[0] if trusted_dimensions is not None else None,
                height=trusted_dimensions[1] if trusted_dimensions is not None else None,
                status="available",
                derivation={},
                available_at=datetime.now(UTC),
            )
            .on_conflict_do_update(
                index_elements=[MediaAsset.workspace_id, MediaAsset.sha256],
                index_where=MediaAsset.original_asset_id.is_(None),
                set_={"status": "available"},
            )
            .returning(MediaAsset)
        )
        media = (await session.execute(media_statement)).scalar_one()
        if recovery_receipt is not None and _recovery_media_manifest_conflicts(
            media,
            UploadSessionManifest(
                client_upload_id=upload.client_upload_id,
                expected_sha256=upload.expected_sha256,
                expected_size=upload.expected_size,
                mime_type=upload.mime_type,
            ),
        ):
            _raise_recovery_media_conflict()
        upload.media_asset_id = media.id
        upload.status = "committed"
        upload.committed_size = received
        upload.committed_at = datetime.now(UTC)
        upload.failure_reason = None
        if entry is not None:
            await _attach_media_to_entry(
                session,
                principal=principal,
                entry=entry,
                media=media,
                require_focus_later=_requires_focus_later(upload),
            )
        session.add(
            AuditEvent(
                id=uuid.uuid7(),
                workspace_id=principal.workspace_id,
                actor_account_id=principal.account_id,
                device_id=principal.device_id,
                action="media.committed",
                subject_type="media_asset",
                subject_id=media.id,
                operation_id=upload.client_upload_id,
                detail={"sha256": media.sha256, "byte_size": media.byte_size},
                occurred_at=datetime.now(UTC),
            )
        )
        try:
            async with session.begin_nested():
                await ensure_image_derivatives(session, media, settings)
        except ImageEncoderUnavailable, SQLAlchemyError:
            # Renditions are opportunistic; the verified original remains usable.
            pass
        await session.commit()
        await _remove_attempt_files(stored)
    except BaseException:
        # Keep the per-hash transaction lock until a final path created by this
        # request is gone.  Releasing the lock first lets a waiting same-SHA
        # upload commit against the just-created path, which this failure would
        # then remove.  Cleanup errors never replace the original attachment
        # failure, and rollback always runs even when unlinking fails.
        try:
            if final_path_created:
                with suppress(BaseException):
                    await remove_if_present(final_path)
        finally:
            try:
                await session.rollback()
            except BaseException:
                # Do not return a possibly active transaction to a pooled
                # connection if rollback itself fails, while preserving the
                # original media/attachment error for the caller.
                with suppress(BaseException):
                    await session.close()
        raise
    return _upload_view(upload, media)


@router.get("/uploads/{upload_id}", response_model=UploadSessionView)
async def get_upload_session(
    upload_id: uuid.UUID,
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> UploadSessionView:
    upload = await session.scalar(
        select(UploadSession).where(
            UploadSession.id == upload_id,
            UploadSession.workspace_id == principal.workspace_id,
        )
    )
    if upload is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Upload not found")
    media = None
    if upload.media_asset_id is not None:
        media = await session.scalar(
            select(MediaAsset).where(
                MediaAsset.id == upload.media_asset_id,
                MediaAsset.workspace_id == principal.workspace_id,
            )
        )
    return _upload_view(upload, media)


@router.post("/assets/{media_id}/verify-crop-source", response_model=MediaAssetView)
async def verify_crop_source(
    media_id: uuid.UUID,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> MediaAssetView:
    """Backfill dimensions for one legacy image without trusting client metadata.

    The operation is idempotent by stored state: a replay verifies the exact
    bytes again, then returns unchanged metadata when it already matches. Its
    two read phases avoid retaining a database row lock while hashing or decoding
    a potentially large image.
    """

    media = await session.scalar(
        select(MediaAsset).where(
            MediaAsset.id == media_id,
            MediaAsset.workspace_id == principal.workspace_id,
            MediaAsset.status == "available",
        )
    )
    if media is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media not found")
    snapshot = (media.sha256, media.storage_key, media.mime_type)
    dimensions = await _verified_crop_source_dimensions(
        media_root=settings.media_root,
        storage_key=snapshot[1],
        mime_type=snapshot[2],
        sha256=snapshot[0],
    )

    locked_media = await session.scalar(
        select(MediaAsset)
        .where(
            MediaAsset.id == media_id,
            MediaAsset.workspace_id == principal.workspace_id,
        )
        .with_for_update()
    )
    if locked_media is None or locked_media.status != "available":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media not found")
    if (locked_media.sha256, locked_media.storage_key, locked_media.mime_type) != snapshot:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Media source changed during crop verification",
        )

    stored_dimensions = (locked_media.width, locked_media.height)
    if stored_dimensions == (None, None):
        locked_media.width, locked_media.height = dimensions
    elif stored_dimensions != dimensions:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Stored media dimensions conflict with verified crop source dimensions",
        )
    await session.commit()
    view = _media_view(locked_media)
    assert view is not None
    return view


@router.get("/assets/{media_id}", response_class=FileResponse)
async def get_media_asset(
    media_id: uuid.UUID,
    request: Request,
    principal: PrincipalDependency,
    session: DatabaseSession,
    settings: SettingsDependency,
    variant: Literal["original", "preview", "thumbnail", "model"] = "original",
) -> Response:
    media = await session.scalar(
        select(MediaAsset).where(
            MediaAsset.id == media_id,
            MediaAsset.workspace_id == principal.workspace_id,
            MediaAsset.status == "available",
        )
    )
    if media is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Media not found")
    original_storage_key = media.storage_key
    original_sha256 = media.sha256
    original_mime_type = media.mime_type
    selected = media
    state: Literal["ready", "pending", "fallback"] = "fallback"
    actual_role = "original"
    requested: ImageVariant | None = None if variant == "original" else variant
    if requested is not None and media.mime_type.startswith("image/"):
        try:
            ready = await get_ready_derivative(session, media, requested, settings)
            if ready is not None:
                selected = ready
                state = "ready"
                actual_role = requested
            elif image_derivative_eligible(media, settings):
                async with session.begin_nested():
                    await ensure_image_derivatives(session, media, settings, variants=(requested,))
                await session.commit()
                profile = await expected_profile(requested, settings)
                event = await session.scalar(
                    select(OutboxEvent).where(
                        OutboxEvent.event_key
                        == (
                            f"derive-image:{media.workspace_id}:"
                            f"{profile.derivation_key(media.id, media.sha256)}"
                        ),
                        OutboxEvent.workspace_id == media.workspace_id,
                    )
                )
                if event is not None and event.state in {
                    "pending",
                    "publishing",
                    "published",
                    "retry_wait",
                }:
                    state = "pending"
        except ImageEncoderUnavailable, SQLAlchemyError:
            await session.rollback()
            state = "fallback"
    selected_storage_key = selected.storage_key if state == "ready" else original_storage_key
    selected_sha256 = selected.sha256 if state == "ready" else original_sha256
    selected_mime_type = selected.mime_type if state == "ready" else original_mime_type
    path = safe_media_path(settings.media_root, selected_storage_key)
    if not path.is_file():
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Media content is temporarily unavailable",
        )
    headers = {
        "Cache-Control": (
            "private, max-age=31536000, immutable"
            if variant == "original"
            else "private, max-age=3600"
            if state == "ready"
            else "no-store"
        ),
        "ETag": f'"sha256-{selected_sha256}"',
        "X-Content-Type-Options": "nosniff",
    }
    if variant != "original":
        headers["X-Pandary-Media-Variant"] = actual_role
        headers["X-Pandary-Derivative-State"] = state
    if etag_matches(request.headers.get("if-none-match"), headers["ETag"]):
        return Response(status_code=status.HTTP_304_NOT_MODIFIED, headers=headers)
    return FileResponse(
        path,
        media_type=selected_mime_type,
        headers=headers,
    )
