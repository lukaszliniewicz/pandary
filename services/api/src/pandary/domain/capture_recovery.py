"""Shared state transitions for explicit cross-workspace capture recovery."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import (
    AuditEvent,
    CaptureRecoveryMediaExpectation,
    CaptureRecoveryReceipt,
    MediaAsset,
    ObservationMedia,
    UploadSession,
)


async def recovery_attached_media_count(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    receipt_id: uuid.UUID,
) -> int:
    """Count only exact expected originals available in the target workspace."""

    count = await session.scalar(
        select(func.count())
        .select_from(CaptureRecoveryMediaExpectation)
        .join(
            UploadSession,
            (UploadSession.workspace_id == CaptureRecoveryMediaExpectation.workspace_id)
            & (UploadSession.client_upload_id == CaptureRecoveryMediaExpectation.client_upload_id)
            & (UploadSession.status == "committed"),
        )
        .join(
            MediaAsset,
            (MediaAsset.workspace_id == UploadSession.workspace_id)
            & (MediaAsset.id == UploadSession.media_asset_id)
            & (MediaAsset.sha256 == CaptureRecoveryMediaExpectation.expected_sha256)
            & (MediaAsset.byte_size == CaptureRecoveryMediaExpectation.expected_size)
            & (MediaAsset.mime_type == CaptureRecoveryMediaExpectation.mime_type)
            & (MediaAsset.status == "available"),
        )
        .join(
            ObservationMedia,
            (ObservationMedia.workspace_id == CaptureRecoveryMediaExpectation.workspace_id)
            & (ObservationMedia.media_asset_id == MediaAsset.id)
            & (ObservationMedia.role == "original"),
        )
        .where(
            CaptureRecoveryMediaExpectation.workspace_id == workspace_id,
            CaptureRecoveryMediaExpectation.receipt_id == receipt_id,
            UploadSession.ingestion_entry_id
            == (
                select(CaptureRecoveryReceipt.target_entry_id)
                .where(
                    CaptureRecoveryReceipt.workspace_id == workspace_id,
                    CaptureRecoveryReceipt.id == receipt_id,
                )
                .scalar_subquery()
            ),
            ObservationMedia.observation_id
            == (
                select(CaptureRecoveryReceipt.target_observation_id)
                .where(
                    CaptureRecoveryReceipt.workspace_id == workspace_id,
                    CaptureRecoveryReceipt.id == receipt_id,
                )
                .scalar_subquery()
            ),
        )
    )
    return int(count or 0)


async def maybe_complete_capture_recovery(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    target_entry_id: uuid.UUID,
    actor_account_id: uuid.UUID,
    device_id: uuid.UUID | None,
) -> CaptureRecoveryReceipt | None:
    """Complete a receipt only after every expected target original is available.

    The caller owns the surrounding transaction.  Locking the receipt makes an
    upload retry and an explicit completion request converge on one audit event.
    """

    receipt = await session.scalar(
        select(CaptureRecoveryReceipt)
        .where(
            CaptureRecoveryReceipt.workspace_id == workspace_id,
            CaptureRecoveryReceipt.target_entry_id == target_entry_id,
        )
        .with_for_update()
    )
    if receipt is None or receipt.state == "completed":
        return receipt
    attached = await recovery_attached_media_count(
        session,
        workspace_id=workspace_id,
        receipt_id=receipt.id,
    )
    if attached < receipt.expected_media_count:
        return receipt

    now = datetime.now(UTC)
    receipt.state = "completed"
    receipt.completed_at = now
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            actor_account_id=actor_account_id,
            device_id=device_id,
            action="capture_recovery.completed",
            subject_type="capture_recovery_receipt",
            subject_id=receipt.id,
            operation_id=receipt.target_client_operation_id,
            detail={
                "manifest_digest": receipt.manifest_digest,
                "expected_media_count": receipt.expected_media_count,
            },
            occurred_at=now,
        )
    )
    await session.flush()
    return receipt
