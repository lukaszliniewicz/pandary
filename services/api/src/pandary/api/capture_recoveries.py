"""Explicit, provenance-preserving copy of a complete capture into this workspace."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from hashlib import sha256
from typing import Literal, cast

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from pandary.api.ingestion import (
    IngestionBatchCreate,
    IngestionEntryCreate,
    _create_ingestion_batch_impl,
)
from pandary.api.media import SUPPORTED_MEDIA_TYPES
from pandary.db.models import (
    AuditEvent,
    CaptureRecoveryMediaExpectation,
    CaptureRecoveryReceipt,
    IngestionBatch,
    IngestionEntry,
    Node,
    Observation,
)
from pandary.dependencies import CsrfPrincipal, DatabaseSession
from pandary.domain.capture_recovery import (
    maybe_complete_capture_recovery,
    recovery_attached_media_count,
)

router = APIRouter(prefix="/capture-recoveries", tags=["capture-recovery"])

_MEDIA_REQUIRED_KINDS = frozenset({"photo", "audio", "scan", "import", "mixed"})


class CaptureRecoveryMediaManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    client_upload_id: uuid.UUID
    expected_sha256: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    expected_size: int = Field(ge=0, le=2**63 - 1)
    mime_type: str = Field(min_length=1, max_length=255)

    @field_validator("expected_sha256")
    @classmethod
    def normalize_sha256(cls, value: str) -> str:
        return value.casefold()

    @field_validator("mime_type")
    @classmethod
    def normalize_mime_type(cls, value: str) -> str:
        normalized = value.strip().casefold()
        if normalized not in SUPPORTED_MEDIA_TYPES:
            raise ValueError("Unsupported media type")
        return normalized


class CaptureRecoveryCreate(BaseModel):
    """Bounded recovery manifest; no source file paths or source reads are accepted."""

    model_config = ConfigDict(extra="forbid")

    source_workspace_id: uuid.UUID
    source_capture_id: uuid.UUID
    manifest_digest: str = Field(pattern=r"^[0-9a-fA-F]{64}$")
    target_batch_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    target_client_operation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    target_entry_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    target_client_entry_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    target_node_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    target_observation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    destination_node_id: uuid.UUID
    kind: Literal["photo", "audio", "note", "barcode", "scan", "import", "mixed"]
    node_kind_key: str = Field(default="item", min_length=1, max_length=80)
    provisional_name: str | None = Field(default=None, max_length=320)
    note: str | None = Field(default=None, max_length=100_000)
    barcode_value: str | None = Field(default=None, max_length=512)
    captured_at: datetime | None = None
    quantity: int | None = Field(default=None, ge=1, le=1_000_000)
    media: list[CaptureRecoveryMediaManifest] = Field(default_factory=list, max_length=32)

    @field_validator("manifest_digest")
    @classmethod
    def normalize_manifest_digest(cls, value: str) -> str:
        return value.casefold()

    @model_validator(mode="after")
    def validate_media_contract(self) -> CaptureRecoveryCreate:
        upload_ids = [manifest.client_upload_id for manifest in self.media]
        if len(upload_ids) != len(set(upload_ids)):
            raise ValueError("Recovery media client upload IDs must be unique")
        # MediaAsset originals are deduplicated by workspace + SHA-256.  Two
        # entries with the same digest cannot represent distinct originals even
        # when a client supplies different size or MIME claims.
        content_ids = [manifest.expected_sha256 for manifest in self.media]
        if len(content_ids) != len(set(content_ids)):
            raise ValueError("Recovery media SHA-256 identities must be unique")
        if self.kind in _MEDIA_REQUIRED_KINDS and not self.media:
            raise ValueError("This capture kind requires at least one recovered original")
        return self


def _recovery_request_digest(request: CaptureRecoveryCreate) -> str:
    """Hash only canonical source-manifest and exact ordered media expectations."""

    payload = {
        "manifest_digest": request.manifest_digest,
        "media": [manifest.model_dump(mode="json") for manifest in request.media],
    }
    serialized = json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()
    return sha256(serialized).hexdigest()


class CaptureRecoveryView(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID
    source_workspace_id: uuid.UUID
    source_capture_id: uuid.UUID
    manifest_digest: str
    target_batch_id: uuid.UUID
    target_client_operation_id: uuid.UUID
    target_entry_id: uuid.UUID
    target_client_entry_id: uuid.UUID
    target_node_id: uuid.UUID
    target_observation_id: uuid.UUID
    destination_node_id: uuid.UUID
    expected_media_count: int
    media: list[CaptureRecoveryMediaManifest]
    attached_media_count: int
    state: Literal["accepted", "completed"]
    accepted_at: datetime
    completed_at: datetime | None


async def _capture_recovery_view(
    session: DatabaseSession,
    receipt: CaptureRecoveryReceipt,
) -> CaptureRecoveryView:
    attached_count = await recovery_attached_media_count(
        session,
        workspace_id=receipt.workspace_id,
        receipt_id=receipt.id,
    )
    destination_node_id = await session.scalar(
        select(IngestionBatch.destination_node_id).where(
            IngestionBatch.id == receipt.target_batch_id,
            IngestionBatch.workspace_id == receipt.workspace_id,
        )
    )
    if destination_node_id is None:
        raise RuntimeError("Recovery target is missing its required destination")
    expectations = (
        await session.scalars(
            select(CaptureRecoveryMediaExpectation)
            .where(
                CaptureRecoveryMediaExpectation.workspace_id == receipt.workspace_id,
                CaptureRecoveryMediaExpectation.receipt_id == receipt.id,
            )
            .order_by(CaptureRecoveryMediaExpectation.position)
        )
    ).all()
    return CaptureRecoveryView(
        id=receipt.id,
        source_workspace_id=receipt.source_workspace_id,
        source_capture_id=receipt.source_capture_id,
        manifest_digest=receipt.manifest_digest,
        target_batch_id=receipt.target_batch_id,
        target_client_operation_id=receipt.target_client_operation_id,
        target_entry_id=receipt.target_entry_id,
        target_client_entry_id=receipt.target_client_entry_id,
        target_node_id=receipt.target_node_id,
        target_observation_id=receipt.target_observation_id,
        destination_node_id=destination_node_id,
        expected_media_count=receipt.expected_media_count,
        media=[
            CaptureRecoveryMediaManifest(
                client_upload_id=expectation.client_upload_id,
                expected_sha256=expectation.expected_sha256,
                expected_size=expectation.expected_size,
                mime_type=expectation.mime_type,
            )
            for expectation in expectations
        ],
        attached_media_count=attached_count,
        state=cast(Literal["accepted", "completed"], receipt.state),
        accepted_at=receipt.accepted_at,
        completed_at=receipt.completed_at,
    )


async def _find_receipt(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    source_workspace_id: uuid.UUID,
    source_capture_id: uuid.UUID,
) -> CaptureRecoveryReceipt | None:
    return cast(
        CaptureRecoveryReceipt | None,
        await session.scalar(
            select(CaptureRecoveryReceipt)
            .where(
                CaptureRecoveryReceipt.workspace_id == workspace_id,
                CaptureRecoveryReceipt.source_workspace_id == source_workspace_id,
                CaptureRecoveryReceipt.source_capture_id == source_capture_id,
            )
            .with_for_update()
        ),
    )


async def _ensure_fresh_target_identities(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    request: CaptureRecoveryCreate,
) -> None:
    checks = (
        (IngestionBatch, IngestionBatch.id == request.target_batch_id),
        (
            IngestionBatch,
            (IngestionBatch.workspace_id == workspace_id)
            & (IngestionBatch.client_operation_id == request.target_client_operation_id),
        ),
        (IngestionEntry, IngestionEntry.id == request.target_entry_id),
        (IngestionEntry, IngestionEntry.client_entry_id == request.target_client_entry_id),
        (Node, Node.id == request.target_node_id),
        (Observation, Observation.id == request.target_observation_id),
        (
            Observation,
            (Observation.workspace_id == workspace_id)
            & (Observation.client_operation_id == request.target_client_entry_id),
        ),
    )
    for model, predicate in checks:
        if await session.scalar(select(model.id).where(predicate).limit(1)) is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Recovery target identities must be fresh",
            )


async def _lock_recovery_target_identities(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    request: CaptureRecoveryCreate,
) -> None:
    """Serialize recovery requests that contend for any target identity.

    Locks are acquired in a stable lexical order so requests with overlapping
    target sets cannot deadlock. Ordinary ingestion does not take these
    advisory locks; its concurrent races are rejected by the database
    identities and translated to the same 409 response below.
    """

    keys = sorted(
        {
            f"batch-id:{request.target_batch_id}",
            f"batch-client-operation:{request.target_client_operation_id}",
            f"entry-id:{request.target_entry_id}",
            f"entry-client:{request.target_client_entry_id}",
            f"node-id:{request.target_node_id}",
            f"observation-id:{request.target_observation_id}",
        }
    )
    for identity_key in keys:
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 29))"),
            {"key": (f"capture-recovery-target:{workspace_id}:{identity_key}")},
        )


@router.post(
    "",
    response_model=CaptureRecoveryView,
    status_code=status.HTTP_201_CREATED,
    responses={
        200: {"model": CaptureRecoveryView, "description": "Durable replay"},
        409: {"description": "Manifest or target identity conflict"},
        422: {"description": "Invalid source boundary, destination, or recovery manifest"},
    },
)
async def create_capture_recovery(
    request: CaptureRecoveryCreate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    response: Response,
) -> CaptureRecoveryView:
    if request.source_workspace_id == principal.workspace_id:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Capture recovery requires a different source workspace",
        )
    # Serialize concurrent retries of the same untrusted source claim.  This is
    # only a target-database lock; it never resolves or reads the source IDs.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 29))"),
        {
            "key": (
                f"capture-recovery:{principal.workspace_id}:"
                f"{request.source_workspace_id}:{request.source_capture_id}"
            )
        },
    )
    receipt = await _find_receipt(
        session,
        workspace_id=principal.workspace_id,
        source_workspace_id=request.source_workspace_id,
        source_capture_id=request.source_capture_id,
    )
    request_digest = _recovery_request_digest(request)
    if receipt is not None:
        if (
            receipt.manifest_digest != request.manifest_digest
            or receipt.request_digest != request_digest
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The source capture was already recovered with a different manifest",
            )
        await maybe_complete_capture_recovery(
            session,
            workspace_id=principal.workspace_id,
            target_entry_id=receipt.target_entry_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
        )
        response.status_code = status.HTTP_200_OK
        await session.commit()
        return await _capture_recovery_view(session, receipt)

    await _lock_recovery_target_identities(
        session,
        workspace_id=principal.workspace_id,
        request=request,
    )
    await _ensure_fresh_target_identities(
        session,
        workspace_id=principal.workspace_id,
        request=request,
    )

    ingestion_request = IngestionBatchCreate(
        id=request.target_batch_id,
        client_operation_id=request.target_client_operation_id,
        destination_node_id=request.destination_node_id,
        processing_profile_revision_id=None,
        processing_intent="none",
        mode="single",
        title="Recovered capture",
        entries=[
            IngestionEntryCreate(
                id=request.target_entry_id,
                client_entry_id=request.target_client_entry_id,
                node_id=request.target_node_id,
                observation_id=request.target_observation_id,
                kind=request.kind,
                node_kind_key=request.node_kind_key,
                destination_node_id=request.destination_node_id,
                provisional_name=request.provisional_name,
                note=request.note,
                barcode_value=request.barcode_value,
                captured_at=request.captured_at,
                expected_upload_count=len(request.media),
                quantity=request.quantity,
            )
        ],
    )
    # This is the ordinary ingestion transaction with processing forced to none;
    # the receipt is added below before the one and only commit.  Recovery must
    # observe a newly-created target, never an ingestion replay.
    try:
        creation = await _create_ingestion_batch_impl(
            ingestion_request,
            principal,
            session,
            None,
            use_idempotency=False,
            commit=False,
        )
        if not creation.created:
            await session.rollback()
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Recovery target identities must be fresh",
            )
        batch = await session.scalar(
            select(IngestionBatch)
            .where(
                IngestionBatch.id == request.target_batch_id,
                IngestionBatch.workspace_id == principal.workspace_id,
            )
            .with_for_update()
        )
        entry = await session.scalar(
            select(IngestionEntry)
            .where(
                IngestionEntry.id == request.target_entry_id,
                IngestionEntry.workspace_id == principal.workspace_id,
            )
            .with_for_update()
        )
        if batch is None or entry is None:
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Recovery target was not created",
            )
        now = datetime.now(UTC)
        receipt = CaptureRecoveryReceipt(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            source_workspace_id=request.source_workspace_id,
            source_capture_id=request.source_capture_id,
            manifest_digest=request.manifest_digest,
            request_digest=request_digest,
            target_batch_id=batch.id,
            target_client_operation_id=batch.client_operation_id,
            target_entry_id=entry.id,
            target_client_entry_id=entry.client_entry_id,
            target_node_id=entry.node_id,
            target_observation_id=entry.observation_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            expected_media_count=len(request.media),
            state="accepted",
            accepted_at=now,
        )
        # Keep provenance on target records without turning source IDs into lookup
        # authority.  Neither field can contain a local path.
        batch.manifest = {
            **batch.manifest,
            "capture_recovery_receipt_id": str(receipt.id),
            "recovery_manifest_digest": request.manifest_digest,
            "recovery_request_digest": request_digest,
        }
        entry.source_manifest = {
            **entry.source_manifest,
            "capture_recovery_receipt_id": str(receipt.id),
            "recovery_expected_media_count": len(request.media),
        }
        session.add(receipt)
        await session.flush()
        session.add(
            AuditEvent(
                id=uuid.uuid7(),
                workspace_id=principal.workspace_id,
                actor_account_id=principal.account_id,
                device_id=principal.device_id,
                action="capture_recovery.accepted",
                subject_type="capture_recovery_receipt",
                subject_id=receipt.id,
                operation_id=batch.client_operation_id,
                detail={
                    "manifest_digest": request.manifest_digest,
                    "expected_media_count": len(request.media),
                },
                occurred_at=now,
            )
        )
        session.add_all(
            [
                CaptureRecoveryMediaExpectation(
                    workspace_id=principal.workspace_id,
                    receipt_id=receipt.id,
                    position=position,
                    client_upload_id=manifest.client_upload_id,
                    expected_sha256=manifest.expected_sha256,
                    expected_size=manifest.expected_size,
                    mime_type=manifest.mime_type,
                )
                for position, manifest in enumerate(request.media)
            ]
        )
        await session.flush()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Recovery target identities must be fresh",
        ) from error
    await maybe_complete_capture_recovery(
        session,
        workspace_id=principal.workspace_id,
        target_entry_id=entry.id,
        actor_account_id=principal.account_id,
        device_id=principal.device_id,
    )
    await session.commit()
    return await _capture_recovery_view(session, receipt)


@router.post(
    "/{receipt_id}/complete",
    response_model=CaptureRecoveryView,
    responses={
        404: {"description": "Recovery receipt not found"},
        409: {"description": "Expected recovered media is incomplete"},
    },
)
async def complete_capture_recovery(
    receipt_id: uuid.UUID,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> CaptureRecoveryView:
    receipt = await session.scalar(
        select(CaptureRecoveryReceipt)
        .where(
            CaptureRecoveryReceipt.id == receipt_id,
            CaptureRecoveryReceipt.workspace_id == principal.workspace_id,
        )
        .with_for_update()
    )
    if receipt is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Recovery not found")
    await maybe_complete_capture_recovery(
        session,
        workspace_id=principal.workspace_id,
        target_entry_id=receipt.target_entry_id,
        actor_account_id=principal.account_id,
        device_id=principal.device_id,
    )
    if receipt.state != "completed":
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Recovered media is not complete",
        )
    await session.commit()
    return await _capture_recovery_view(session, receipt)
