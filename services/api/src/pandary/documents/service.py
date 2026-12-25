"""Workspace-scoped document evidence, revision persistence, and selection."""

from __future__ import annotations

import hashlib
import json
import uuid

from fastapi import HTTPException
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import MediaAsset, Node, Observation, ObservationMedia, ObservationNodeLink
from pandary.db.models.documents import DocumentRevision
from pandary.documents.content import CONTENT_RECIPE, normalize_content
from pandary.documents.contracts import (
    DocumentPayload,
    DocumentRevisionView,
    DocumentView,
    SourcePage,
)

MAX_DOCUMENT_BODY_BYTES = 4 * 1024 * 1024


def source_digest(manifest: list[dict[str, object]]) -> str:
    encoded = json.dumps(
        manifest, ensure_ascii=False, sort_keys=True, separators=(",", ":")
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _base_manifest(manifest: list[dict[str, object]]) -> list[dict[str, object]]:
    """Collapse rendered PDF pages back to their original evidence identity/order."""
    if not manifest or len(manifest) > 32:
        raise HTTPException(status_code=422, detail="Document source page count is invalid")
    bases: list[dict[str, object]] = []
    seen: dict[str, SourcePage] = {}
    last_asset_id: str | None = None
    last_pdf_number = 0
    for logical_position, entry in enumerate(manifest):
        source = SourcePage.model_validate(entry)
        asset_id = str(source.media_asset_id)
        if source.position != logical_position:
            raise HTTPException(status_code=422, detail="Document source pages are out of order")
        if source.pdf_page_number is None:
            if source.page_id != asset_id or asset_id in seen:
                raise HTTPException(status_code=422, detail="Image source page identity is invalid")
        elif (
            source.page_id != f"{asset_id}:p{source.pdf_page_number}"
            or source.image_sha256 is None
            or source.render_recipe is None
        ):
            raise HTTPException(status_code=422, detail="PDF source page identity is invalid")
        if asset_id in seen:
            previous = seen[asset_id]
            if (
                asset_id != last_asset_id
                or source.pdf_page_number is None
                or source.pdf_page_number != last_pdf_number + 1
                or previous.observation_id != source.observation_id
                or previous.original_sha256 != source.original_sha256
            ):
                raise HTTPException(status_code=422, detail="PDF source pages are not contiguous")
            last_pdf_number = source.pdf_page_number
            continue
        if source.pdf_page_number is not None and source.pdf_page_number != 1:
            raise HTTPException(status_code=422, detail="PDF source must begin at page one")
        seen[asset_id] = source
        last_asset_id = asset_id
        last_pdf_number = source.pdf_page_number or 0
        bases.append(
            SourcePage(
                page_id=asset_id,
                observation_id=source.observation_id,
                media_asset_id=source.media_asset_id,
                original_sha256=source.original_sha256,
                position=len(bases),
            ).model_dump(mode="json", exclude_none=True)
        )
    return bases


async def source_manifest_for_node(
    session: AsyncSession, workspace_id: uuid.UUID, node_id: uuid.UUID
) -> list[dict[str, object]]:
    node = await session.scalar(
        select(Node).where(
            Node.workspace_id == workspace_id,
            Node.id == node_id,
            Node.deleted_at.is_(None),
            Node.archived_at.is_(None),
        )
    )
    if node is None:
        raise HTTPException(status_code=404, detail="Node not found")
    rows = (
        await session.execute(
            select(Observation, ObservationMedia, MediaAsset)
            .join(
                ObservationNodeLink,
                (ObservationNodeLink.observation_id == Observation.id)
                & (ObservationNodeLink.workspace_id == workspace_id),
            )
            .join(
                ObservationMedia,
                (ObservationMedia.observation_id == Observation.id)
                & (ObservationMedia.workspace_id == workspace_id),
            )
            .join(
                MediaAsset,
                (MediaAsset.id == ObservationMedia.media_asset_id)
                & (MediaAsset.workspace_id == workspace_id),
            )
            .where(
                Observation.workspace_id == workspace_id,
                ObservationNodeLink.node_id == node_id,
                MediaAsset.status == "available",
                MediaAsset.original_asset_id.is_(None),
            )
            .order_by(Observation.received_at, Observation.id, ObservationMedia.position)
        )
    ).all()
    candidates: list[tuple[uuid.UUID, dict[str, object]]] = []
    seen: set[uuid.UUID] = set()
    for observation, _association, media in rows:
        if media.id in seen or not (
            media.mime_type.startswith("image/") or media.mime_type == "application/pdf"
        ):
            continue
        seen.add(media.id)
        candidates.append(
            (
                media.id,
                SourcePage(
                    page_id=str(media.id),
                    observation_id=observation.id,
                    media_asset_id=media.id,
                    original_sha256=media.sha256,
                    position=len(candidates),
                ).model_dump(mode="json", exclude_none=True),
            )
        )
    if node.photo_order_ids:
        photo_rank = {media_id: index for index, media_id in enumerate(node.photo_order_ids)}
        candidates.sort(
            key=lambda item: (
                (0, photo_rank[item[0]]) if item[0] in photo_rank else (1, item[1]["position"])
            )
        )
    return [dict(page, position=index) for index, (_, page) in enumerate(candidates)]


def _normalize_payload(
    payload: DocumentPayload, manifest: list[dict[str, object]], *, allow_reorder: bool = True
) -> tuple[list[dict[str, object]], str, str]:
    sources = [SourcePage.model_validate(item) for item in manifest]
    source_ids = [source.page_id for source in sources]
    payload_ids = [page.page_id for page in payload.pages]
    if (
        len(set(source_ids)) != len(source_ids)
        or set(source_ids) != set(payload_ids)
        or len(source_ids) != len(payload_ids)
    ):
        raise HTTPException(
            status_code=409, detail="Document pages do not match frozen source pages"
        )
    if not allow_reorder and source_ids != payload_ids:
        raise HTTPException(status_code=409, detail="Model pages are out of source order")
    if len(sources) > 32:
        raise HTTPException(status_code=422, detail="Document source has too many pages")
    pages: list[dict[str, object]] = []
    body_bytes = 0
    for page in payload.pages:
        if not page.html.strip() and page.status in {"blank", "unreadable"}:
            normalized = {"html": "", "markdown": "", "plain_text": ""}
        else:
            try:
                content = normalize_content(page.html)
            except ValueError as error:
                raise HTTPException(status_code=422, detail=str(error)) from error
            normalized = (
                content
                if isinstance(content, dict)
                else {
                    "html": content.html,
                    "markdown": content.markdown,
                    "plain_text": content.plain_text,
                }
            )
        body_bytes += sum(
            len(str(normalized[field]).encode("utf-8"))
            for field in ("html", "markdown", "plain_text")
        )
        if body_bytes > MAX_DOCUMENT_BODY_BYTES:
            raise HTTPException(status_code=422, detail="Document body exceeds 4 MiB")
        pages.append(
            {
                "page_id": page.page_id,
                "status": page.status,
                "html": normalized["html"],
                "markdown": normalized["markdown"],
                "plain_text": normalized["plain_text"],
                "uncertainties": page.uncertainties,
            }
        )
    plain_text = "\n\n".join(f"[Page {i}]\n{page['plain_text']}" for i, page in enumerate(pages, 1))
    completeness = (
        "partial" if any(page["status"] == "unreadable" for page in pages) else "complete"
    )
    return pages, plain_text, completeness


async def persist_model_revision(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    processing_run_id: uuid.UUID,
    stage_run_id: uuid.UUID,
    manifest: list[dict[str, object]],
    payload: dict[str, object],
    expected_source_digest: str,
) -> DocumentRevision:
    node = await session.scalar(
        select(Node)
        .where(
            Node.workspace_id == workspace_id,
            Node.id == node_id,
            Node.deleted_at.is_(None),
            Node.archived_at.is_(None),
        )
        .with_for_update()
    )
    if node is None:
        raise HTTPException(status_code=404, detail="Node not found")
    try:
        frozen = [
            SourcePage.model_validate(entry).model_dump(mode="json", exclude_none=True)
            for entry in manifest
        ]
        parsed = DocumentPayload.model_validate(payload)
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=error.errors()) from error
    if source_digest(_base_manifest(frozen)) != expected_source_digest:
        raise HTTPException(
            status_code=409, detail="Document source manifest does not match original evidence"
        )
    pages, plain_text, completeness = _normalize_payload(parsed, frozen, allow_reorder=False)
    metadata = {key: value.model_dump(mode="json") for key, value in parsed.metadata.items()}
    recipe = CONTENT_RECIPE
    existing = await session.scalar(
        select(DocumentRevision).where(
            DocumentRevision.workspace_id == workspace_id,
            DocumentRevision.processing_run_id == processing_run_id,
        )
    )
    if existing is not None:
        if (
            existing.node_id,
            existing.stage_run_id,
            existing.source_digest,
            existing.source_manifest,
            existing.pages,
            existing.metadata_,
            existing.plain_text,
        ) != (node_id, stage_run_id, expected_source_digest, frozen, pages, metadata, plain_text):
            raise HTTPException(
                status_code=409, detail="Processing run already has a different document revision"
            )
        return existing
    if (
        source_digest(await source_manifest_for_node(session, workspace_id, node_id))
        != expected_source_digest
    ):
        raise HTTPException(status_code=409, detail="Document source evidence changed")
    from pandary.db.models import ProcessingRun, StageRun

    run = await session.scalar(
        select(ProcessingRun).where(
            ProcessingRun.workspace_id == workspace_id,
            ProcessingRun.id == processing_run_id,
        )
    )
    stage = await session.scalar(
        select(StageRun).where(
            StageRun.workspace_id == workspace_id,
            StageRun.id == stage_run_id,
            StageRun.processing_run_id == processing_run_id,
        )
    )
    if run is None or stage is None:
        raise HTTPException(status_code=409, detail="Document processing provenance is invalid")
    current = await session.scalar(
        select(DocumentRevision)
        .where(
            DocumentRevision.workspace_id == workspace_id,
            DocumentRevision.node_id == node_id,
            DocumentRevision.is_current,
        )
        .with_for_update()
    )
    is_current = current is None or current.review_state == "proposed"
    if is_current and current is not None:
        current.is_current = False
        current.review_state = "superseded"
        await session.flush()
    revision = DocumentRevision(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        node_id=node_id,
        supersedes_id=current.id if current is not None else None,
        stage_run_id=stage_run_id,
        processing_run_id=processing_run_id,
        created_by_account_id=None,
        source_kind="model",
        review_state="proposed",
        is_current=is_current,
        completeness=completeness,
        source_digest=expected_source_digest,
        recipe=recipe,
        source_manifest=frozen,
        metadata_=metadata,
        pages=pages,
        plain_text=plain_text,
    )
    session.add(revision)
    await session.flush()
    return revision


def revision_view(revision: DocumentRevision, *, include_body: bool = True) -> DocumentRevisionView:
    return DocumentRevisionView(
        id=revision.id,
        node_id=revision.node_id,
        supersedes_id=revision.supersedes_id,
        stage_run_id=revision.stage_run_id,
        source_kind=revision.source_kind,
        review_state=revision.review_state,
        is_current=revision.is_current,
        completeness=revision.completeness,
        created_at=revision.created_at,
        source_digest=revision.source_digest,
        recipe=revision.recipe,
        source_manifest=[SourcePage.model_validate(page) for page in revision.source_manifest],
        metadata=revision.metadata_,
        page_count=len(revision.pages),
        pages=revision.pages if include_body else [],
        plain_text=revision.plain_text if include_body else "",
    )


async def document_view_for_node(
    session: AsyncSession, workspace_id: uuid.UUID, node_id: uuid.UUID
) -> DocumentView:
    revisions = list(
        (
            await session.scalars(
                select(DocumentRevision)
                .where(
                    DocumentRevision.workspace_id == workspace_id,
                    DocumentRevision.node_id == node_id,
                )
                .order_by(DocumentRevision.created_at.desc(), DocumentRevision.id.desc())
                .limit(20)
            )
        ).all()
    )
    current = await session.scalar(
        select(DocumentRevision).where(
            DocumentRevision.workspace_id == workspace_id,
            DocumentRevision.node_id == node_id,
            DocumentRevision.is_current,
            DocumentRevision.review_state.in_(("accepted", "edited", "proposed")),
        )
    )
    pending = list(
        (
            await session.scalars(
                select(DocumentRevision)
                .where(
                    DocumentRevision.workspace_id == workspace_id,
                    DocumentRevision.node_id == node_id,
                    DocumentRevision.review_state == "proposed",
                )
                .order_by(DocumentRevision.created_at.desc(), DocumentRevision.id.desc())
                .limit(20)
            )
        ).all()
    )
    if current is not None:
        node = await session.scalar(
            select(Node).where(Node.workspace_id == workspace_id, Node.id == node_id)
        )
        if (
            node is None
            or node.deleted_at is not None
            or node.archived_at is not None
            or source_digest(await source_manifest_for_node(session, workspace_id, node_id))
            != current.source_digest
        ):
            current = None
    return DocumentView(
        current=revision_view(current) if current is not None else None,
        revisions=[revision_view(revision, include_body=False) for revision in revisions],
        pending_revisions=[
            revision_view(
                revision,
                include_body=index == 0 and (current is None or revision.id != current.id),
            )
            for index, revision in enumerate(pending)
        ],
    )


async def selected_document_text(
    session: AsyncSession, workspace_id: uuid.UUID, node_id: uuid.UUID
) -> str:
    current = await session.scalar(
        select(DocumentRevision).where(
            DocumentRevision.workspace_id == workspace_id,
            DocumentRevision.node_id == node_id,
            DocumentRevision.is_current,
            DocumentRevision.review_state.in_(("accepted", "edited", "proposed")),
        )
    )
    if current is None:
        return ""
    node = await session.scalar(
        select(Node).where(Node.workspace_id == workspace_id, Node.id == node_id)
    )
    if node is None or node.deleted_at is not None or node.archived_at is not None:
        return ""
    if (
        source_digest(await source_manifest_for_node(session, workspace_id, node_id))
        != current.source_digest
    ):
        return ""
    return current.plain_text


async def apply_reviewed_document_kind(
    session: AsyncSession, workspace_id: uuid.UUID, node: Node
) -> bool:
    from pandary.db.models import NodeBookBinding, NodeKind

    if (
        await session.scalar(
            select(NodeBookBinding.id).where(
                NodeBookBinding.workspace_id == workspace_id,
                NodeBookBinding.node_id == node.id,
                NodeBookBinding.is_current,
                NodeBookBinding.review_state.not_in(["rejected", "superseded"]),
            )
        )
        is not None
    ):
        raise HTTPException(status_code=409, detail="A book binding prevents Document acceptance")
    kinds = list(
        (
            await session.scalars(
                select(NodeKind).where(
                    NodeKind.workspace_id == workspace_id,
                    NodeKind.stable_key.in_(("item", "document")),
                    NodeKind.archived_at.is_(None),
                )
            )
        ).all()
    )
    by_key = {kind.stable_key: kind for kind in kinds}
    if (
        "document" not in by_key
        or not by_key["document"].is_system
        or node.kind_id not in {kind.id for kind in kinds}
    ):
        raise HTTPException(
            status_code=409, detail="Document acceptance requires an active Item or Document kind"
        )
    if node.kind_id == by_key["document"].id:
        return False
    node.kind_id = by_key["document"].id
    return True


async def decide_document_revision(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    node: Node,
    revision_id: uuid.UUID,
    decision: str,
    edited_payload: dict[str, object] | None,
    account_id: uuid.UUID,
) -> tuple[DocumentRevision, dict[str, object] | None]:
    revision = await session.scalar(
        select(DocumentRevision)
        .where(
            DocumentRevision.workspace_id == workspace_id,
            DocumentRevision.node_id == node.id,
            DocumentRevision.id == revision_id,
            DocumentRevision.review_state == "proposed",
        )
        .with_for_update()
    )
    if revision is None:
        raise HTTPException(status_code=404, detail="Document proposal not found")
    if decision not in {"accept", "edit", "reject"}:
        raise HTTPException(
            status_code=422, detail="Document decisions require accept, edit, or reject"
        )
    if decision in {"accept", "edit"}:
        if (
            source_digest(await source_manifest_for_node(session, workspace_id, node.id))
            != revision.source_digest
        ):
            raise HTTPException(status_code=409, detail="Document source evidence changed")
        await apply_reviewed_document_kind(session, workspace_id, node)
        other_proposals = list(
            (
                await session.scalars(
                    select(DocumentRevision)
                    .where(
                        DocumentRevision.workspace_id == workspace_id,
                        DocumentRevision.node_id == node.id,
                        DocumentRevision.id != revision.id,
                        DocumentRevision.review_state == "proposed",
                    )
                    .with_for_update()
                )
            ).all()
        )
        for other in other_proposals:
            other.review_state = "superseded"
            other.is_current = False
        if other_proposals:
            await session.flush()
    current = await session.scalar(
        select(DocumentRevision)
        .where(
            DocumentRevision.workspace_id == workspace_id,
            DocumentRevision.node_id == node.id,
            DocumentRevision.is_current,
        )
        .with_for_update()
    )
    after: dict[str, object] | None = None
    if decision == "reject":
        revision.review_state = "rejected"
        revision.is_current = False
        if current is revision:
            await session.flush()
            prior = await session.scalar(
                select(DocumentRevision)
                .where(
                    DocumentRevision.workspace_id == workspace_id,
                    DocumentRevision.node_id == node.id,
                    DocumentRevision.review_state.in_(("accepted", "edited")),
                )
                .order_by(DocumentRevision.created_at.desc(), DocumentRevision.id.desc())
                .limit(1)
            )
            if prior is not None:
                prior.is_current = True
        return revision, None
    if current is not None and current is not revision:
        current.is_current = False
        current.review_state = "superseded"
    if decision == "accept":
        if current is not None and current is not revision:
            await session.flush()
        revision.review_state = "accepted"
        revision.is_current = True
        return revision, {"revision_id": str(revision.id)}
    if edited_payload is None:
        raise HTTPException(status_code=422, detail="A document edit requires a payload")
    try:
        payload = DocumentPayload.model_validate(edited_payload)
    except ValidationError as error:
        raise HTTPException(status_code=422, detail=error.errors()) from error
    if {page.page_id for page in payload.pages} != {
        page["page_id"] for page in revision.source_manifest
    }:
        raise HTTPException(status_code=422, detail="An edit must retain every source page")
    pages, plain_text, completeness = _normalize_payload(payload, revision.source_manifest)
    revision.is_current = False
    revision.review_state = "superseded"
    await session.flush()
    edited = DocumentRevision(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        node_id=node.id,
        supersedes_id=revision.id,
        stage_run_id=revision.stage_run_id,
        processing_run_id=None,
        created_by_account_id=account_id,
        source_kind="user",
        review_state="edited",
        is_current=True,
        completeness=completeness,
        source_digest=revision.source_digest,
        recipe=revision.recipe,
        source_manifest=revision.source_manifest,
        metadata_={key: value.model_dump(mode="json") for key, value in payload.metadata.items()},
        pages=pages,
        plain_text=plain_text,
    )
    session.add(edited)
    await session.flush()
    after = {"revision_id": str(edited.id)}
    return edited, after


async def correct_document_revision(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    node: Node,
    source_revision_id: uuid.UUID,
    payload: DocumentPayload,
    account_id: uuid.UUID,
) -> DocumentRevision:
    source = await session.scalar(
        select(DocumentRevision)
        .where(
            DocumentRevision.workspace_id == workspace_id,
            DocumentRevision.node_id == node.id,
            DocumentRevision.id == source_revision_id,
            DocumentRevision.review_state.in_(("accepted", "edited", "proposed")),
        )
        .with_for_update()
    )
    if source is None:
        raise HTTPException(status_code=404, detail="Source document revision not found")
    if (
        source_digest(await source_manifest_for_node(session, workspace_id, node.id))
        != source.source_digest
    ):
        raise HTTPException(status_code=409, detail="Document source evidence changed")
    if {page.page_id for page in payload.pages} != {
        page["page_id"] for page in source.source_manifest
    }:
        raise HTTPException(status_code=422, detail="A correction must retain every source page")
    await apply_reviewed_document_kind(session, workspace_id, node)
    pages, plain_text, completeness = _normalize_payload(payload, source.source_manifest)
    pending = list(
        (
            await session.scalars(
                select(DocumentRevision)
                .where(
                    DocumentRevision.workspace_id == workspace_id,
                    DocumentRevision.node_id == node.id,
                    DocumentRevision.review_state == "proposed",
                )
                .with_for_update()
            )
        ).all()
    )
    for proposal in pending:
        proposal.review_state = "superseded"
        proposal.is_current = False
    current = await session.scalar(
        select(DocumentRevision)
        .where(
            DocumentRevision.workspace_id == workspace_id,
            DocumentRevision.node_id == node.id,
            DocumentRevision.is_current,
        )
        .with_for_update()
    )
    if current is not None:
        current.is_current = False
        current.review_state = "superseded"
    await session.flush()
    corrected = DocumentRevision(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        node_id=node.id,
        supersedes_id=source.id,
        stage_run_id=source.stage_run_id,
        processing_run_id=None,
        created_by_account_id=account_id,
        source_kind="user",
        review_state="edited",
        is_current=True,
        completeness=completeness,
        source_digest=source.source_digest,
        recipe=source.recipe,
        source_manifest=source.source_manifest,
        metadata_={key: value.model_dump(mode="json") for key, value in payload.metadata.items()},
        pages=pages,
        plain_text=plain_text,
    )
    session.add(corrected)
    await session.flush()
    return corrected
