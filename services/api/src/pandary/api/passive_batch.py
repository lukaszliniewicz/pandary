"""Bounded batch access to immutable passive work packets."""

from __future__ import annotations

import base64
import binascii
import hashlib
import re
import uuid
from typing import Annotated, Any

from fastapi import APIRouter, HTTPException, Path, Response
from sqlalchemy import func, select

from pandary.api.passive_models import (
    PassiveBatchClaimReceipt,
    PassiveBatchClaimRequest,
    PassiveBatchStatusError,
    PassiveBatchStatusItem,
    PassiveBatchStatusReceipt,
    PassiveBatchStatusRequest,
    PassiveBatchSubmitOutcome,
    PassiveBatchSubmitReceipt,
    PassiveBatchSubmitRequest,
    PassiveClaimView,
    _receipt,
    _view,
)
from pandary.db.models.passive import PassiveWorkItem
from pandary.db.models.processing import ProcessingRun, StageRun
from pandary.dependencies import CsrfPrincipal, DatabaseSession, PrincipalDependency
from pandary.domain.operations import (
    begin_idempotent_operation,
    complete_idempotent_operation,
    request_digest,
)
from pandary.processing.passive_queue import claim_items, submit_item

router = APIRouter(prefix="/passive-work", tags=["passive processing"])
MAX_MEDIA_BYTES = 24 * 1024 * 1024
MAX_ENCODED_MEDIA_BYTES = 4 * ((MAX_MEDIA_BYTES + 2) // 3)
MAX_STATUS_ISSUES = 100
MAX_STATUS_TEXT = 500
MAX_STATUS_COUNT = 2**31 - 1


def _thin_packet(packet: dict[str, Any], item_id: uuid.UUID) -> dict[str, Any]:
    """Retain the frozen contract while replacing embedded media bytes with handles."""
    thin = {key: value for key, value in packet.items() if key != "media"}
    manifest = packet.get("media_manifest")
    manifest_entries = manifest if isinstance(manifest, list) else []
    media = packet.get("media")
    media_entries = media if isinstance(media, list) else []
    descriptors: list[dict[str, Any]] = []
    for index, entry in enumerate(media_entries, start=1):
        metadata = manifest_entries[index - 1] if index <= len(manifest_entries) else {}
        if not isinstance(metadata, dict):
            metadata = {}
        if not isinstance(entry, dict):
            entry = {}
        descriptor: dict[str, Any] = {
            "index": index,
            "mime_type": entry.get("mime_type") or metadata.get("mime_type"),
            "ref": metadata.get("ref"),
            "byte_size": metadata.get("byte_size"),
            "tool": "passive_media_get",
            "arguments": {"item_id": str(item_id), "index": index},
        }
        descriptors.append(descriptor)
    thin["media"] = descriptors
    return thin


@router.post("/batch/claim", response_model=PassiveBatchClaimReceipt)
async def batch_claim_passive_work(
    request: PassiveBatchClaimRequest, principal: CsrfPrincipal, session: DatabaseSession
) -> PassiveBatchClaimReceipt:
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key=f"account:{principal.account_id}:passive-batch-claim",
        idempotency_key=str(request.operation_id),
        http_method="POST",
        request_path="/api/v1/passive-work/batch/claim",
        digest=request_digest(request.model_dump_json().encode()),
    )
    if attempt.replay_body is not None:
        return PassiveBatchClaimReceipt.model_validate(attempt.replay_body)
    items = await claim_items(
        session,
        workspace_id=principal.workspace_id,
        account_id=principal.account_id,
        client_id=request.client_id,
        lease_seconds=request.lease_seconds,
        run_id=request.run_id,
        limit=request.limit,
    )
    claims: list[PassiveClaimView] = []
    for item in items:
        await session.refresh(item)
        assert item.claim_token is not None
        view = _view(item, include_packet=True)
        assert view.packet is not None
        view.packet = _thin_packet(view.packet, item.id)
        claims.append(PassiveClaimView(item=view, claim_token=item.claim_token))
    receipt = PassiveBatchClaimReceipt(items=claims, operation_id=request.operation_id)
    complete_idempotent_operation(
        attempt,
        response_status=200,
        response_body=receipt.model_dump(mode="json"),
        resource_type="passive_batch_claim",
        resource_id=request.operation_id,
    )
    await session.commit()
    return receipt


@router.post(
    "/batch/submit", response_model=PassiveBatchSubmitReceipt, response_model_exclude_none=True
)
async def batch_submit_passive_work(
    request: PassiveBatchSubmitRequest, principal: CsrfPrincipal, session: DatabaseSession
) -> PassiveBatchSubmitReceipt:
    outcomes: list[PassiveBatchSubmitOutcome] = []
    for candidate in request.items:
        try:
            item = await submit_item(
                session,
                workspace_id=principal.workspace_id,
                account_id=principal.account_id,
                item_id=candidate.item_id,
                claim_token=candidate.claim_token,
                result=candidate.result,
            )
            await session.commit()
        except HTTPException as exc:
            await session.rollback()
            outcomes.append(
                PassiveBatchSubmitOutcome(
                    item_id=candidate.item_id,
                    status="error",
                    http_status=exc.status_code,
                    detail=str(exc.detail)[:500],
                )
            )
            continue
        outcomes.append(
            PassiveBatchSubmitOutcome(
                item_id=candidate.item_id,
                status="submitted",
                http_status=200,
                receipt=_receipt(item),
            )
        )
    return PassiveBatchSubmitReceipt(items=outcomes)


@router.post(
    "/batch/status", response_model=PassiveBatchStatusReceipt, response_model_exclude_none=True
)
async def batch_status_passive_work(
    request: PassiveBatchStatusRequest, principal: PrincipalDependency, session: DatabaseSession
) -> PassiveBatchStatusReceipt:
    statement = (
        select(
            PassiveWorkItem.id,
            PassiveWorkItem.run_id,
            PassiveWorkItem.stage_run_id,
            PassiveWorkItem.state,
            ProcessingRun.state,
            StageRun.state,
            func.coalesce(
                PassiveWorkItem.packet["node_id"].as_string(),
                ProcessingRun.input_manifest["target_node_id"].as_string(),
            ),
            StageRun.validation_report["issues"],
            StageRun.validation_report["proposals_applied"],
            StageRun.validation_report["proposals_proposed"],
            ProcessingRun.failure_code,
            ProcessingRun.failure_detail,
            StageRun.failure_code,
            StageRun.failure_detail,
        )
        .join(
            ProcessingRun,
            (ProcessingRun.id == PassiveWorkItem.run_id)
            & (ProcessingRun.workspace_id == PassiveWorkItem.workspace_id),
        )
        .join(
            StageRun,
            (StageRun.id == PassiveWorkItem.stage_run_id)
            & (StageRun.workspace_id == PassiveWorkItem.workspace_id),
        )
        .where(
            PassiveWorkItem.workspace_id == principal.workspace_id,
            PassiveWorkItem.id.in_(request.item_ids),
        )
    )
    rows = (await session.execute(statement)).all()
    by_id = {row[0]: row for row in rows}
    views: list[PassiveBatchStatusItem | PassiveBatchStatusError] = []
    for item_id in request.item_ids:
        row = by_id.get(item_id)
        if row is None:
            views.append(PassiveBatchStatusError(item_id=item_id))
            continue
        summary: dict[str, Any] = {}
        if isinstance(row[7], list):
            summary["issues"] = [
                issue[:MAX_STATUS_TEXT]
                for issue in row[7][:MAX_STATUS_ISSUES]
                if isinstance(issue, str)
            ]
        for key, value in (
            ("proposals_applied", row[8]),
            ("proposals_proposed", row[9]),
        ):
            if isinstance(value, int) and not isinstance(value, bool):
                summary[key] = min(max(value, 0), MAX_STATUS_COUNT)
        try:
            node_id = uuid.UUID(row[6]) if row[6] else None
        except ValueError, TypeError:
            node_id = None
        views.append(
            PassiveBatchStatusItem(
                item_id=item_id,
                run_id=row[1],
                stage_run_id=row[2],
                state=row[3],
                run_state=row[4],
                stage_state=row[5],
                node_id=node_id,
                validation_summary=summary,
                failure_code=row[12] or row[10],
                failure_detail=(row[13] or row[11])[:MAX_STATUS_TEXT]
                if row[13] or row[11]
                else None,
            )
        )
    return PassiveBatchStatusReceipt(items=views)


@router.get("/{item_id}/media/{index}")
async def get_passive_media(
    item_id: uuid.UUID,
    index: Annotated[int, Path(ge=1, le=100)],
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> Response:
    projection = select(
        PassiveWorkItem.packet["media"][index - 1],
        PassiveWorkItem.packet["media_manifest"][index - 1],
    ).where(
        PassiveWorkItem.id == item_id,
        PassiveWorkItem.workspace_id == principal.workspace_id,
    )
    row = (await session.execute(projection)).one_or_none()
    if row is None or not isinstance(row[0], dict):
        raise HTTPException(status_code=404, detail="Passive media not found")
    media, manifest = row
    encoded = media.get("data")
    mime_type = media.get("mime_type")
    if not isinstance(encoded, str) or not isinstance(mime_type, str):
        raise HTTPException(status_code=409, detail="Passive media is corrupt")
    if len(encoded) > MAX_ENCODED_MEDIA_BYTES or len(encoded) % 4:
        raise HTTPException(status_code=409, detail="Passive media is corrupt")
    try:
        content = base64.b64decode(encoded, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise HTTPException(status_code=409, detail="Passive media is corrupt") from exc
    if len(content) > MAX_MEDIA_BYTES:
        raise HTTPException(status_code=409, detail="Passive media is corrupt")
    if isinstance(manifest, dict):
        expected_size = manifest.get("byte_size")
        expected_sha = manifest.get("sha256")
        if (expected_size is not None and expected_size != len(content)) or (
            expected_sha is not None and expected_sha != hashlib.sha256(content).hexdigest()
        ):
            raise HTTPException(status_code=409, detail="Passive media is corrupt")
    if not re.fullmatch(r"[a-z0-9.+-]+/[a-z0-9.+-]+", mime_type) or not (
        (mime_type.startswith("image/") and mime_type != "image/svg+xml")
        or mime_type.startswith("audio/")
        or mime_type in {"application/octet-stream", "application/pdf"}
    ):
        raise HTTPException(status_code=409, detail="Passive media has an unsupported type")
    return Response(
        content=content,
        media_type=mime_type,
        headers={
            "Cache-Control": "no-store",
            "X-Content-Type-Options": "nosniff",
            "Content-Disposition": "attachment",
        },
    )
