"""Permanent deletion of tombstoned records, in one bounded transaction.

The caller owns the transaction: the API route, a worker batch and the
``erasures apply`` administration command all call :func:`erase_nodes` and
decide when to commit.  The plan is always recomputed under the node row locks,
so a preview digest that no longer fits is refused rather than acted upon.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, cast

from sqlalchemy import (
    ARRAY,
    Text,
    delete,
    exists,
    false,
    func,
    literal_column,
    or_,
    select,
    text,
    update,
)
from sqlalchemy import (
    cast as sql_cast,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.engine import CursorResult
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from pandary.db.models import (
    Artifact,
    AuditEvent,
    CatalogueDocument,
    CatalogueRequest,
    ChangeEvent,
    ContainmentEvent,
    DocumentRevision,
    Embedding,
    EmbeddingProjectionBuildNode,
    Erasure,
    ExternalEvidenceArtifact,
    ExternalMetadataAssertion,
    IdempotencyRecord,
    IngestionBatch,
    IngestionEntry,
    Label,
    MediaAsset,
    Node,
    NodeAttributeValue,
    NodeBookBinding,
    NodeCode,
    NodeCollectionMembership,
    NodeDecompositionProposal,
    NodeFieldValue,
    NodeLineageEvent,
    NodeLineageMember,
    NodeReclassificationSet,
    NodeTag,
    NodeTaxonValue,
    NodeTombstone,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    OutboxEvent,
    PassiveWorkItem,
    PrintAttempt,
    PrintJob,
    ProcessingRun,
    ProcessingRunCommand,
    ProcessingRunLease,
    ProviderInvocation,
    RecordCodeCounter,
    ReviewDecision,
    ShareLink,
    StageRun,
    Tag,
    ToolRun,
    TranscriptionJob,
    UploadSession,
    Workspace,
)
from pandary.domain.erasure_ids import all_id, any_id, any_text
from pandary.domain.erasure_plan import (
    MAX_ERASURE_BATCH,
    ErasurePlan,
    ErasurePlanError,
    build_erasure_plan,
)
from pandary.domain.operations import enqueue_outbox
from pandary.domain.tags import tag_proposal_id


@dataclass(frozen=True, slots=True)
class ErasureResult:
    erasure_id: uuid.UUID
    records: int
    digest: str
    media_keys: tuple[str, ...]


async def _delete(
    session: AsyncSession,
    model: Any,
    *conditions: Any,
) -> int:
    result = await session.execute(delete(model).where(*conditions))
    return int(cast(CursorResult[Any], result).rowcount or 0)


async def _update(
    session: AsyncSession,
    model: Any,
    values: dict[str, object],
    *conditions: Any,
) -> int:
    result = await session.execute(update(model).where(*conditions).values(**values))
    return int(cast(CursorResult[Any], result).rowcount or 0)


async def _resolve_and_lock(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: list[uuid.UUID] | None,
    automatic_before: datetime | None,
) -> list[uuid.UUID]:
    """Choose one bounded batch and lock its nodes in id order.

    An explicit selection keeps every requested id (validation happens in the
    plan).  Whole-Trash and automatic batches choose up to 100 eligible ids and
    then drop any that stopped being eligible while the locks were waited for.
    """

    if node_ids is not None:
        wanted = sorted(set(node_ids))
    else:
        child = aliased(Node)
        query = (
            select(Node.id)
            .join(
                NodeTombstone,
                (NodeTombstone.workspace_id == Node.workspace_id)
                & (NodeTombstone.node_id == Node.id),
            )
            .where(
                Node.workspace_id == workspace_id,
                Node.deleted_at.is_not(None),
                Node.purged_at.is_(None),
                NodeTombstone.state == "active",
                ~exists(
                    select(child.id).where(
                        child.parent_id == Node.id,
                        child.purged_at.is_(None),
                    )
                ),
            )
            .order_by(Node.id)
            .limit(MAX_ERASURE_BATCH)
        )
        if automatic_before is not None:
            query = query.join(Workspace, Workspace.id == Node.workspace_id).where(
                Workspace.trash_auto_empty,
                NodeTombstone.purge_after <= automatic_before,
            )
        wanted = sorted((await session.scalars(query)).all())
    if not wanted:
        return []
    locked = sorted(
        (
            await session.scalars(
                select(Node.id)
                .where(Node.workspace_id == workspace_id, any_id(Node.id, wanted))
                .order_by(Node.id)
                .with_for_update()
            )
        ).all()
    )
    await session.execute(
        select(NodeTombstone.id)
        .where(
            NodeTombstone.workspace_id == workspace_id,
            any_id(NodeTombstone.node_id, locked),
            NodeTombstone.state == "active",
        )
        .order_by(NodeTombstone.node_id)
        .with_for_update()
    )
    if node_ids is None:
        still_eligible = (
            select(Node.id)
            .join(
                NodeTombstone,
                (NodeTombstone.workspace_id == Node.workspace_id)
                & (NodeTombstone.node_id == Node.id),
            )
            .where(
                any_id(Node.id, locked),
                Node.deleted_at.is_not(None),
                Node.purged_at.is_(None),
                NodeTombstone.state == "active",
            )
        )
        if automatic_before is not None:
            still_eligible = still_eligible.join(
                Workspace, Workspace.id == Node.workspace_id
            ).where(
                Workspace.trash_auto_empty,
                NodeTombstone.purge_after <= automatic_before,
            )
        eligible = set((await session.scalars(still_eligible)).all())
        return sorted(eligible)
    return locked


async def _lock_erasure_candidates(
    session: AsyncSession,
    plan: ErasurePlan,
) -> None:
    """Lock observations, then media, then tags, each in id order.

    Everything the records touch is locked, also what the first plan keeps:
    two deletions of records that share a photo would otherwise each see the
    other's record alive, keep the photo and leave it behind.  A concurrent
    append either commits before the plan is rebuilt (and is seen) or waits
    here and fails its foreign key.
    """

    for model, values in (
        (
            Observation,
            (
                *plan.observation_ids,
                *plan.kept_observation_ids,
                *plan.pinned_observation_ids,
            ),
        ),
        (MediaAsset, plan.candidate_media_ids),
        (Tag, plan.tag_ids),
    ):
        if not values:
            continue
        await session.execute(
            select(model.id)
            .where(any_id(model.id, sorted(values)))
            .order_by(model.id)
            .with_for_update()
        )


async def _reparent_children(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: set[uuid.UUID],
    erased_context_ids: set[uuid.UUID],
    actor_account_id: uuid.UUID | None,
    now: datetime,
) -> None:
    """Move children that stay to the nearest ancestor that stays."""

    erased = node_ids | erased_context_ids

    children = list(
        (
            await session.scalars(
                select(Node)
                .where(
                    Node.workspace_id == workspace_id,
                    any_id(Node.parent_id, node_ids),
                    all_id(Node.id, node_ids),
                )
                .order_by(Node.id)
                .with_for_update()
            )
        ).all()
    )
    if not children:
        return
    actor = actor_account_id
    if actor is None:
        actor = await session.scalar(
            select(Workspace.owner_account_id).where(Workspace.id == workspace_id)
        )
    for child in children:
        target: uuid.UUID | None = child.parent_id
        seen: set[uuid.UUID] = set()
        while target is not None and target in erased and target not in seen:
            seen.add(target)
            target = await session.scalar(
                select(Node.parent_id).where(Node.workspace_id == workspace_id, Node.id == target)
            )
        previous = child.parent_id
        if previous == target:
            continue
        child.parent_id = target
        child.is_part = False
        child.version += 1
        session.add(
            ContainmentEvent(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=child.id,
                previous_parent_id=previous,
                new_parent_id=target,
                actor_account_id=actor,
                node_version=child.version,
                occurred_at=now,
                reason="parent erased",
            )
        )
        session.add(
            ChangeEvent(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                entity_type="node",
                entity_id=child.id,
                operation="moved",
                entity_version=child.version,
                changed_fields={"parent_id": str(target) if target is not None else None},
            )
        )


async def _detach_self_references(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: list[uuid.UUID],
) -> None:
    """Break self-referencing chains inside rows that all go away."""

    await _update(
        session,
        DocumentRevision,
        {"supersedes_id": None},
        DocumentRevision.workspace_id == workspace_id,
        any_id(DocumentRevision.node_id, node_ids),
    )
    for model in (
        NodeFieldValue,
        NodeAttributeValue,
        NodeTaxonValue,
        NodeBookBinding,
        NodeDecompositionProposal,
    ):
        await _update(
            session,
            model,
            {"supersedes_id": None},
            model.workspace_id == workspace_id,
            any_id(model.node_id, node_ids),
        )


async def _delete_record_content(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    plan: ErasurePlan,
) -> None:
    node_ids = list(plan.node_ids)
    observation_ids = list(plan.observation_ids)
    media_ids = list(plan.media_ids)
    run_ids = list(plan.processing_run_ids)
    stage_ids = list(plan.stage_run_ids)
    erased_ids = sorted(
        {
            *node_ids,
            *observation_ids,
            *media_ids,
            *run_ids,
            *stage_ids,
            *plan.document_revision_ids,
            *plan.tool_run_ids,
            *plan.reclassification_ids,
        }
    )

    await _detach_self_references(session, workspace_id=workspace_id, node_ids=node_ids)

    # Values and proposals about the record.
    for model in (
        NodeDecompositionProposal,
        NodeAttributeValue,
        NodeFieldValue,
        NodeTaxonValue,
        NodeBookBinding,
        NodeTag,
        NodeCollectionMembership,
        ShareLink,
    ):
        await _delete(
            session,
            model,
            model.workspace_id == workspace_id,
            any_id(model.node_id, node_ids),
        )
    # A plan for another record can name this one. What was done is forgotten with it, and
    # what waits for an answer waits for a new plan.
    names_erased = CatalogueRequest.plan_node_ids.overlap(sorted(node_ids))
    await _delete(
        session,
        CatalogueRequest,
        CatalogueRequest.workspace_id == workspace_id,
        or_(
            any_id(CatalogueRequest.node_id, node_ids),
            names_erased & (CatalogueRequest.state == "done"),
        ),
    )
    await _update(
        session,
        CatalogueRequest,
        {
            "state": "waiting",
            "version": CatalogueRequest.version + 1,
            "plan": None,
            "plan_node_ids": [],
            "prepared_by": None,
            "prepared_at": None,
            "feedback": None,
        },
        CatalogueRequest.workspace_id == workspace_id,
        names_erased,
    )
    if plan.tag_ids:
        await _delete(
            session,
            Tag,
            Tag.workspace_id == workspace_id,
            any_id(Tag.id, list(plan.tag_ids)),
        )

    # Search projection, embeddings and their build rows.
    await _delete(
        session,
        CatalogueDocument,
        CatalogueDocument.workspace_id == workspace_id,
        any_id(CatalogueDocument.node_id, node_ids),
    )
    await _delete(
        session,
        Embedding,
        Embedding.workspace_id == workspace_id,
        or_(
            any_id(Embedding.node_id, node_ids),
            any_id(Embedding.media_asset_id, media_ids) if media_ids else false(),
        ),
    )
    await _delete(
        session,
        EmbeddingProjectionBuildNode,
        EmbeddingProjectionBuildNode.workspace_id == workspace_id,
        any_id(EmbeddingProjectionBuildNode.node_id, node_ids),
    )

    # Documents before the stages that produced them.
    await _delete(
        session,
        DocumentRevision,
        DocumentRevision.workspace_id == workspace_id,
        any_id(DocumentRevision.node_id, node_ids),
    )

    # Evidence and its media links.  A pinned observation keeps only its row.
    emptied_observation_ids = [*observation_ids, *plan.pinned_observation_ids]
    await _delete(
        session,
        TranscriptionJob,
        TranscriptionJob.workspace_id == workspace_id,
        any_id(TranscriptionJob.observation_id, emptied_observation_ids),
    )
    await _delete(
        session,
        ObservationMedia,
        ObservationMedia.workspace_id == workspace_id,
        any_id(ObservationMedia.observation_id, emptied_observation_ids),
    )
    # Links of kept evidence stay: a surviving split member still validates its
    # crop through the source member's link.  Links of observations that go are
    # removed with them.
    if observation_ids:
        await _delete(
            session,
            ObservationNodeLink,
            ObservationNodeLink.workspace_id == workspace_id,
            any_id(ObservationNodeLink.observation_id, observation_ids),
        )
    if observation_ids:
        await _delete(
            session,
            Observation,
            Observation.workspace_id == workspace_id,
            any_id(Observation.id, observation_ids),
        )

    # Processing work that existed only for the record.
    removed_run_ids = [*run_ids, *plan.pinned_run_ids]
    if removed_run_ids:
        await _delete(
            session,
            PassiveWorkItem,
            PassiveWorkItem.workspace_id == workspace_id,
            any_id(PassiveWorkItem.run_id, removed_run_ids),
        )
        await _delete(
            session,
            ProcessingRunCommand,
            ProcessingRunCommand.workspace_id == workspace_id,
            any_id(ProcessingRunCommand.processing_run_id, removed_run_ids),
        )
    if run_ids:
        await _delete(
            session,
            ProcessingRunLease,
            ProcessingRunLease.workspace_id == workspace_id,
            any_id(ProcessingRunLease.processing_run_id, run_ids),
        )
    if stage_ids:
        await _update(
            session,
            ProviderInvocation,
            {"failure_detail": None},
            ProviderInvocation.workspace_id == workspace_id,
            any_id(ProviderInvocation.stage_run_id, stage_ids),
        )
        await _delete(
            session,
            Artifact,
            Artifact.workspace_id == workspace_id,
            any_id(Artifact.stage_run_id, stage_ids),
        )
        await _delete(
            session,
            StageRun,
            StageRun.workspace_id == workspace_id,
            any_id(StageRun.id, stage_ids),
        )
    if run_ids:
        await _delete(
            session,
            ProcessingRun,
            ProcessingRun.workspace_id == workspace_id,
            any_id(ProcessingRun.id, run_ids),
        )

    # Tool evidence: the run row and its cost stay, its arguments and fetched
    # evidence do not.
    if plan.tool_run_ids:
        tool_ids = list(plan.tool_run_ids)
        await _delete(
            session,
            ExternalEvidenceArtifact,
            ExternalEvidenceArtifact.workspace_id == workspace_id,
            any_id(ExternalEvidenceArtifact.tool_run_id, tool_ids),
        )
        await _update(
            session,
            ToolRun,
            {"arguments_redacted": {}, "failure_detail": None},
            ToolRun.workspace_id == workspace_id,
            any_id(ToolRun.id, tool_ids),
        )

    # Assertions about the record, before the artefacts they may cite.
    await _delete(
        session,
        ExternalMetadataAssertion,
        ExternalMetadataAssertion.workspace_id == workspace_id,
        any_id(ExternalMetadataAssertion.subject_id, erased_ids),
    )

    if media_ids:
        # A session whose media is gone must not keep saying "committed": a
        # repeated PUT then answers exactly like any expired session.
        await _update(
            session,
            UploadSession,
            {"status": "expired"},
            UploadSession.workspace_id == workspace_id,
            any_id(UploadSession.media_asset_id, media_ids),
            UploadSession.status.in_(("pending", "uploading", "verifying", "committed")),
        )
    await delete_media_rows(session, media_ids)


async def delete_media_rows(session: AsyncSession, media_ids: Iterable[uuid.UUID]) -> None:
    """Remove media rows, one childless layer at a time.

    A derivative cannot go after the row it derives from.
    """

    remaining = set(media_ids)
    while remaining:
        still_parents = {
            value
            for value in (
                await session.scalars(
                    select(MediaAsset.original_asset_id).where(
                        any_id(MediaAsset.id, remaining),
                        MediaAsset.original_asset_id.is_not(None),
                    )
                )
            ).all()
            if value is not None
        }
        leaves = remaining - still_parents
        if not leaves:
            raise RuntimeError("media derivative chain has no removable leaf")
        await _delete(session, MediaAsset, any_id(MediaAsset.id, leaves))
        remaining -= leaves


async def _blank_record_content(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    plan: ErasurePlan,
    now: datetime,
) -> None:
    node_ids = list(plan.node_ids)
    erased_ids = sorted(
        {
            *node_ids,
            *plan.observation_ids,
            *plan.media_ids,
            *plan.document_revision_ids,
            *plan.processing_run_ids,
            *plan.stage_run_ids,
            *plan.tool_run_ids,
            *plan.reclassification_ids,
        }
    )

    # The shell keeps its identity and times; every content column is emptied.
    await _update(
        session,
        Node,
        {
            "parent_id": None,
            "is_part": False,
            "left_as": None,
            "provisional_name": None,
            "description": None,
            "properties": {},
            "photo_order_ids": [],
            "representative_media_id": None,
            "representative_media_source": None,
            "purged_at": now,
        },
        Node.workspace_id == workspace_id,
        any_id(Node.id, node_ids),
    )

    # Append-only history: the guards allow exactly these single-column blanks
    # inside this marked transaction.
    await _update(
        session,
        ChangeEvent,
        {"changed_fields": {}},
        ChangeEvent.workspace_id == workspace_id,
        or_(
            (ChangeEvent.entity_type == "node") & any_id(ChangeEvent.entity_id, node_ids),
            any_id(ChangeEvent.entity_id, erased_ids),
        ),
    )
    await _update(
        session,
        AuditEvent,
        {"detail": {}},
        AuditEvent.workspace_id == workspace_id,
        any_id(AuditEvent.subject_id, erased_ids),
    )
    await _update(
        session,
        ContainmentEvent,
        {"reason": None},
        ContainmentEvent.workspace_id == workspace_id,
        or_(
            any_id(ContainmentEvent.node_id, node_ids),
            any_id(ContainmentEvent.previous_parent_id, node_ids),
            any_id(ContainmentEvent.new_parent_id, node_ids),
        ),
        # The move this erasure itself records explains where a surviving
        # child went and names no erased content.
        ContainmentEvent.occurred_at < now,
    )

    # An observation pinned by a kept history row keeps its identifier and loses
    # the captured text it no longer has a surviving user for.
    if plan.pinned_observation_ids:
        await _update(
            session,
            Observation,
            {
                "node_id": None,
                "raw_user_text": None,
                "barcode_value": None,
                "source_metadata": {},
            },
            Observation.workspace_id == workspace_id,
            any_id(Observation.id, list(plan.pinned_observation_ids)),
        )

    if plan.pinned_run_ids:
        await _update(
            session,
            ProcessingRun,
            {"input_manifest": {}, "failure_detail": None},
            ProcessingRun.workspace_id == workspace_id,
            any_id(ProcessingRun.id, list(plan.pinned_run_ids)),
        )

    # History rows that stay keep only their identifiers.
    await _update(
        session,
        NodeLineageMember,
        {"snapshot": {}},
        NodeLineageMember.workspace_id == workspace_id,
        any_id(NodeLineageMember.node_id, node_ids),
    )
    await _scrub_lineage_details(session, workspace_id=workspace_id, node_ids=node_ids)
    if plan.reclassification_ids:
        await _update(
            session,
            NodeReclassificationSet,
            {
                "correction_note": None,
                "evidence_manifest": {},
                "baseline_snapshot": {},
                "candidate_snapshot": {},
                "validation_report": {},
                "failure_detail": None,
                "resolution": {},
            },
            NodeReclassificationSet.workspace_id == workspace_id,
            any_id(NodeReclassificationSet.id, plan.reclassification_ids),
        )

    # Review decisions keep their history but not the values they quoted.
    review_subject_ids = await _review_subject_ids(session, workspace_id=workspace_id, plan=plan)
    if review_subject_ids:
        await _update(
            session,
            ReviewDecision,
            {"before_value": None, "after_value": None, "note": None},
            ReviewDecision.workspace_id == workspace_id,
            any_id(ReviewDecision.subject_id, sorted(review_subject_ids)),
        )

    # Printed page content and upload text.
    print_job_id_list: list[uuid.UUID] = []
    if plan.label_ids:
        print_job_ids = select(PrintJob.id).where(
            PrintJob.workspace_id == workspace_id,
            any_id(PrintJob.label_id, list(plan.label_ids)),
        )
        print_job_id_list = list((await session.scalars(print_job_ids)).all())
        await _update(
            session,
            PrintJob,
            {"document_snapshot": {}, "last_error_detail": None},
            PrintJob.workspace_id == workspace_id,
            PrintJob.id.in_(print_job_ids),
        )
        await _update(
            session,
            PrintAttempt,
            {"error_detail": None, "diagnostics": {}},
            PrintAttempt.workspace_id == workspace_id,
            PrintAttempt.job_id.in_(print_job_ids),
        )
    await _update(
        session,
        IngestionEntry,
        {"note": None, "source_manifest": {}, "error_detail": None},
        IngestionEntry.workspace_id == workspace_id,
        any_id(IngestionEntry.node_id, node_ids),
    )
    batch_ids = select(IngestionEntry.batch_id).where(
        IngestionEntry.workspace_id == workspace_id,
        any_id(IngestionEntry.node_id, node_ids),
    )
    await _update(
        session,
        IngestionBatch,
        {"title": None},
        IngestionBatch.workspace_id == workspace_id,
        IngestionBatch.id.in_(batch_ids),
    )
    # A batch summary aggregates its entries.  It can only be emptied safely
    # when every entry of that batch belongs to the erasure; a partly surviving
    # batch keeps a valid summary for the entries that stay.
    wholly_erased_batch_ids = (
        select(IngestionEntry.batch_id)
        .where(
            IngestionEntry.workspace_id == workspace_id,
            any_id(IngestionEntry.node_id, node_ids),
        )
        .group_by(IngestionEntry.batch_id)
        .having(
            func.count(IngestionEntry.id)
            == func.count(IngestionEntry.id).filter(any_id(IngestionEntry.node_id, node_ids))
        )
    )
    await _update(
        session,
        IngestionBatch,
        {"manifest": {}},
        IngestionBatch.workspace_id == workspace_id,
        IngestionBatch.id.in_(wholly_erased_batch_ids),
    )

    # Replay receipts and queued payloads that carry names.
    await _blank_receipts(
        session,
        workspace_id=workspace_id,
        erased_ids=[*erased_ids, *plan.pinned_run_ids, *plan.pinned_observation_ids],
    )
    await _redact_outbox(
        session,
        workspace_id=workspace_id,
        erased_ids=[*erased_ids, *print_job_id_list],
    )


UUID_PATTERN = r"[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}"


#: Stored answers that can be about several records.  A phone or a script may
#: still repeat such a request for the records that stay.
RECEIPTS_ABOUT_SEVERAL = (
    "catalogue_command_batch",
    "ingestion_batch",
    "node",
    "node_lineage_event",
)


async def _blank_receipts(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    erased_ids: list[uuid.UUID],
) -> None:
    """Take erased content out of stored responses.

    An answer that names an erased row is emptied, and repeating its request
    says "deleted for good" from now on.  Only the kinds of answers above, when
    they are about a record that stays, keep the parts that do not describe an
    erased row.
    """

    mentions = _text_mentions(IdempotencyRecord.response_body.cast(Text), erased_ids)
    await _update(
        session,
        IdempotencyRecord,
        {"response_body": {"deleted_for_good": True}},
        IdempotencyRecord.workspace_id == workspace_id,
        or_(
            any_id(IdempotencyRecord.resource_id, erased_ids),
            any_text(
                func.substring(IdempotencyRecord.request_path, UUID_PATTERN),
                [str(value) for value in erased_ids],
            ),
            mentions
            & func.coalesce(IdempotencyRecord.resource_type, "").not_in(RECEIPTS_ABOUT_SEVERAL),
        ),
    )
    erased = {str(value) for value in erased_ids}
    others = await session.scalars(
        select(IdempotencyRecord)
        .where(IdempotencyRecord.workspace_id == workspace_id, mentions)
        .order_by(IdempotencyRecord.id)
        .with_for_update()
    )
    for receipt in others:
        receipt.response_body = _without_erased(receipt.response_body, erased)


def _without_erased(value: Any, erased: set[str]) -> Any:
    """A stored answer without the parts that describe an erased row.

    Plain ids stay: they are no content, and the phone's parser expects them.
    """

    if isinstance(value, list):
        return [_without_erased(item, erased) for item in value if not _describes(item, erased)]
    if not isinstance(value, dict):
        return value
    result = {
        key: None if _describes(item, erased) else _without_erased(item, erased)
        for key, item in value.items()
    }
    if "client_entry_id" in value and str(value.get("node_id")) in erased:
        result |= {key: None for key in ("provisional_name", "code") if key in value}
    if "lineage_events" in value and _mentions(value["lineage_events"], erased):
        result["lineage_events"] = []
    if "summary" in value:
        # "Moved the cup to the red box" names a record other than its own.
        result["summary"] = ""
    return result


def _describes(value: Any, erased: set[str]) -> bool:
    return isinstance(value, dict) and str(value.get("id", value.get("node_id"))) in erased


def _mentions(value: Any, erased: set[str]) -> bool:
    if isinstance(value, dict):
        return any(_mentions(item, erased) for item in value.values())
    if isinstance(value, list):
        return any(_mentions(item, erased) for item in value)
    return isinstance(value, str) and value in erased


def _text_mentions(column_expression: Any, identifiers: list[uuid.UUID]) -> Any:
    """SQL predicate: the text contains one of these UUIDs.

    One fixed regular expression per row, then a membership test, rather than
    one alternative pattern per record.
    """

    wanted = [str(identifier) for identifier in identifiers]
    matches = select(
        sql_cast(func.regexp_matches(column_expression, UUID_PATTERN, "g"), ARRAY(Text)).label(
            "value"
        )
    ).subquery("text_mentions")
    return exists(
        select(1).select_from(matches).where(any_text(matches.c.value[literal_column("1")], wanted))
    )


def _notification_items(payload: Any) -> Any:
    """One row per entry of a notification payload's item list."""

    return (
        func.jsonb_array_elements(payload["items"]).table_valued("value").alias("notification_item")
    )


def _notification_names_record(identifiers: list[uuid.UUID]) -> Any:
    """SQL predicate: a notification item names one of these records."""

    wanted = [str(identifier) for identifier in identifiers]
    items = _notification_items(OutboxEvent.payload)
    value = sql_cast(items.c.value, JSONB)
    return exists(select(1).select_from(items).where(any_text(value["record_id"].astext, wanted)))


async def _redact_outbox(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    erased_ids: list[uuid.UUID],
) -> None:
    if not erased_ids:
        return
    # Match the structured identity fields instead of scanning every payload
    # with one hundred patterns.  A name in a notification always travels with
    # the record id it describes.
    mentions = or_(
        _notification_names_record(erased_ids),
        any_text(OutboxEvent.payload["record_id"].astext, [str(value) for value in erased_ids]),
        any_text(OutboxEvent.payload["node_id"].astext, [str(value) for value in erased_ids]),
    )
    # A pending notification would otherwise still deliver a name after the
    # record is gone.  Its structure stays valid with an empty item list.
    await _update(
        session,
        OutboxEvent,
        {"payload": {"items": []}, "last_error": None},
        OutboxEvent.workspace_id == workspace_id,
        OutboxEvent.topic == "notification.send",
        OutboxEvent.state.not_in(["completed", "dead_letter"]),
        mentions,
    )
    # Delivery bookkeeping that is already finished may keep its envelope but
    # not the names inside it.
    await _update(
        session,
        OutboxEvent,
        {"payload": {}, "last_error": None},
        OutboxEvent.workspace_id == workspace_id,
        OutboxEvent.state.in_(["completed", "dead_letter"]),
        or_(any_id(OutboxEvent.aggregate_id, erased_ids), mentions),
    )


async def _review_subject_ids(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    plan: ErasurePlan,
) -> set[uuid.UUID]:
    node_ids = list(plan.node_ids)
    subjects: set[uuid.UUID] = set(node_ids)
    for model in (
        NodeFieldValue,
        NodeAttributeValue,
        NodeTaxonValue,
        NodeBookBinding,
        NodeDecompositionProposal,
    ):
        subjects |= set(
            (
                await session.scalars(
                    select(model.id).where(
                        model.workspace_id == workspace_id,
                        any_id(model.node_id, node_ids),
                    )
                )
            ).all()
        )
    subjects |= set(plan.document_revision_ids)
    subjects |= set(plan.reclassification_ids)
    for node_id, tag_id in (
        await session.execute(
            select(NodeTag.node_id, NodeTag.tag_id).where(
                NodeTag.workspace_id == workspace_id,
                any_id(NodeTag.node_id, node_ids),
            )
        )
    ).all():
        subjects.add(tag_proposal_id(node_id, tag_id))
    return subjects


async def _retire_labels_and_codes(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    plan: ErasurePlan,
    now: datetime,
) -> None:
    if plan.label_ids:
        await _update(
            session,
            Label,
            {"node_id": None, "status": "revoked", "revoked_at": now},
            Label.workspace_id == workspace_id,
            any_id(Label.id, list(plan.label_ids)),
        )
    codes = list(
        (
            await session.scalars(
                select(NodeCode)
                .where(
                    NodeCode.workspace_id == workspace_id,
                    any_id(NodeCode.node_id, list(plan.node_ids)),
                    NodeCode.state == "current",
                )
                .with_for_update()
            )
        ).all()
    )
    for code in codes:
        code.state = "retired"
        code.retired_at = now
    # A number above every retired code can never be handed out again.
    for code in codes:
        if code.number is None:
            continue
        counter_prefix = code.prefix_key or ""
        counter = await session.scalar(
            select(RecordCodeCounter)
            .where(
                RecordCodeCounter.workspace_id == workspace_id,
                RecordCodeCounter.prefix_key == counter_prefix,
            )
            .with_for_update()
        )
        if counter is not None and counter.next_value <= code.number:
            counter.next_value = code.number + 1


_DROP = object()


def _scrub_lineage_value(value: object, erased: set[str]) -> object:
    """Remove erased identifiers and free text, keep everything about survivors."""

    if isinstance(value, str):
        return _DROP if value in erased else value
    if isinstance(value, list):
        kept = [_scrub_lineage_value(item, erased) for item in value]
        return [item for item in kept if item is not _DROP]
    if isinstance(value, dict):
        result: dict[str, object] = {}
        for key, item in value.items():
            # Maps such as crop_intents and result_media_asset_ids are keyed by
            # the record they describe: drop the erased records' entries and
            # keep the survivors' intact.
            if isinstance(key, str) and key in erased:
                continue
            scrubbed = _scrub_lineage_value(item, erased)
            if scrubbed is not _DROP:
                result[key] = scrubbed
        return result
    return value


def _scrub_lineage_detail(detail: dict[str, object], erased: set[str]) -> dict[str, object]:
    result: dict[str, object] = {}
    for key, value in detail.items():
        if key == "note":
            continue
        if key == "source_node_ids" and isinstance(value, list):
            result[key] = [item for item in value if str(item) not in erased]
            continue
        if key == "target_node_id" and str(value) in erased:
            continue
        if key == "conflicts" and isinstance(value, list):
            conflicts: list[object] = []
            for conflict in value:
                if not isinstance(conflict, dict):
                    continue
                sources = [
                    item
                    for item in conflict.get("sources", [])
                    if isinstance(item, dict) and str(item.get("node_id")) not in erased
                ]
                if not sources:
                    continue
                cleaned = dict(conflict)
                cleaned["sources"] = sources
                if str(cleaned.get("target")) in erased:
                    cleaned["target"] = None
                conflicts.append(cleaned)
            result[key] = conflicts
            continue
        scrubbed = _scrub_lineage_value(value, erased)
        if scrubbed is not _DROP:
            result[key] = scrubbed
    return result


async def _scrub_lineage_details(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: list[uuid.UUID],
) -> None:
    """Keep a split or merge event useful for its surviving members."""

    erased = {str(node_id) for node_id in node_ids}
    events = list(
        (
            await session.scalars(
                select(NodeLineageEvent)
                .where(
                    NodeLineageEvent.workspace_id == workspace_id,
                    NodeLineageEvent.id.in_(
                        select(NodeLineageMember.event_id).where(
                            NodeLineageMember.workspace_id == workspace_id,
                            any_id(NodeLineageMember.node_id, node_ids),
                        )
                    ),
                )
                .order_by(NodeLineageEvent.id)
                .with_for_update()
            )
        ).all()
    )
    for event in events:
        members = set(
            (
                await session.scalars(
                    select(NodeLineageMember.node_id).where(NodeLineageMember.event_id == event.id)
                )
            ).all()
        )
        if members and all(str(member) in erased for member in members):
            event.detail = {}
        else:
            event.detail = _scrub_lineage_detail(event.detail, erased)


def _audit_detail(plan: ErasurePlan) -> dict[str, object]:
    return {
        "records": plan.counts.records,
        "node_ids": [str(node_id) for node_id in plan.node_ids],
        "photos": plan.counts.photos,
        "notes": plan.counts.notes,
        "documents": plan.counts.documents,
        "bytes": plan.counts.bytes,
        "kept_shared": plan.kept_shared,
    }


async def erase_nodes(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actor_account_id: uuid.UUID | None,
    device_id: uuid.UUID | None = None,
    node_ids: list[uuid.UUID] | None,
    digest: str | None = None,
    job_id: uuid.UUID | None = None,
    automatic_before: datetime | None = None,
    allow_live: bool = False,
    reparent_children: bool = False,
    erased_context_ids: set[uuid.UUID] | None = None,
    now: datetime | None = None,
) -> ErasureResult:
    """Erase one bounded batch inside the caller's transaction.

    ``digest`` is the preview the person confirmed.  It is compared after the
    nodes are locked and the plan is rebuilt, and a mismatch raises
    ``ErasurePlanError('preview_changed')`` before anything is written.
    """

    moment = now or datetime.now(UTC)
    resolved_ids = await _resolve_and_lock(
        session,
        workspace_id=workspace_id,
        node_ids=node_ids,
        automatic_before=automatic_before,
    )

    if reparent_children:
        selected = set(resolved_ids)
        await _reparent_children(
            session,
            workspace_id=workspace_id,
            node_ids=selected,
            erased_context_ids=erased_context_ids or set(),
            actor_account_id=actor_account_id,
            now=moment,
        )

    try:
        preliminary = await build_erasure_plan(
            session,
            workspace_id=workspace_id,
            node_ids=resolved_ids,
            automatic_before=None,
            allow_live=allow_live,
        )
        if not preliminary.is_empty:
            await _lock_erasure_candidates(session, preliminary)
        plan = await build_erasure_plan(
            session,
            workspace_id=workspace_id,
            node_ids=resolved_ids,
            automatic_before=None,
            allow_live=allow_live,
        )
    except ErasurePlanError as error:
        # A record restored (or otherwise changed) between the preview and the
        # deletion is exactly the stale confirmation the digest exists to catch.
        if digest is not None and error.code == "conflict":
            raise ErasurePlanError(
                "preview_changed",
                "The Trash changed since the preview; review it and confirm again",
            ) from error
        raise
    if digest is not None and plan.digest != digest:
        raise ErasurePlanError(
            "preview_changed",
            "The Trash changed since the preview; review it and confirm again",
        )

    erasure = Erasure(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        actor_account_id=actor_account_id,
        job_id=job_id,
        node_ids=list(plan.node_ids),
        media_keys=[],
        state="pending",
        created_at=moment,
    )
    if plan.is_empty:
        erasure.state = "finished"
        erasure.finished_at = moment
        session.add(erasure)
        return ErasureResult(
            erasure_id=erasure.id,
            records=0,
            digest=plan.digest,
            media_keys=(),
        )

    # From here on the append-only guards accept exactly the single-column
    # blanks the registry allows, and nothing else.
    await session.execute(text("SET LOCAL pandary.erasure = 'on'"))

    # Blank first: the shell must let go of its representative photo before
    # that media row can be removed.
    await _blank_record_content(session, workspace_id=workspace_id, plan=plan, now=moment)
    try:
        await _delete_record_content(session, workspace_id=workspace_id, plan=plan)
    except IntegrityError as error:
        constraint = str(getattr(getattr(error.orig, "diag", None), "constraint_name", "") or "")
        if "observation_media" in constraint or "media_assets" in constraint:
            raise ErasurePlanError("media_gone", "The photo is no longer there") from error
        raise
    await _retire_labels_and_codes(session, workspace_id=workspace_id, plan=plan, now=moment)

    for node_id in plan.node_ids:
        node = await session.get(Node, node_id, with_for_update=True)
        if node is not None:
            node.version += 1
        session.add(
            ChangeEvent(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                entity_type="node",
                entity_id=node_id,
                operation="purged",
                entity_version=node.version if node is not None else None,
                changed_fields={},
            )
        )

    erasure.media_keys = list(plan.media_keys)
    erasure.kept_media_keys = list(plan.deferred_media_keys)
    session.add(erasure)
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            actor_account_id=actor_account_id,
            device_id=device_id,
            action="node.purged",
            subject_type="erasure",
            subject_id=erasure.id,
            detail=_audit_detail(plan),
            occurred_at=moment,
        )
    )
    enqueue_outbox(
        session,
        workspace_id=workspace_id,
        event_key=f"erasure:{erasure.id}:finish",
        topic="erasure.finish",
        aggregate_type="erasure",
        aggregate_id=erasure.id,
        payload={"erasure_id": str(erasure.id)},
        priority=30,
    )
    await session.execute(text("SET LOCAL pandary.erasure = 'off'"))
    await session.flush()
    return ErasureResult(
        erasure_id=erasure.id,
        records=plan.counts.records,
        digest=plan.digest,
        media_keys=plan.media_keys,
    )


__all__ = ["ErasureResult", "delete_media_rows", "erase_nodes"]
