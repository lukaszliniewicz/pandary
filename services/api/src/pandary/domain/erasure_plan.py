"""One deterministic answer to "what would permanent deletion remove?".

The preview and the deletion both call :func:`build_erasure_plan`.  The
deletion recomputes the plan under row locks and refuses to continue when the
digest no longer matches what the person confirmed, so a record restored or
changed in between is never erased on a stale preview.

Shared content is the dangerous part.  A photo, recording or note that some
surviving record still uses stays, even when that record is itself in the
Trash.  The same is true for rows that history keeps alive through a RESTRICT
foreign key (a reclassification set keeps its source observation, for
example): the row stays and its content columns are blanked by the deletion.
"""

from __future__ import annotations

import hashlib
import uuid
from collections import Counter
from collections.abc import Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Any, Final

from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import (
    CaptureRecoveryReceipt,
    CatalogueDocument,
    ChangeEvent,
    DocumentRevision,
    Embedding,
    IngestionEntry,
    Label,
    MediaAsset,
    Node,
    NodeAttributeValue,
    NodeBookBinding,
    NodeCode,
    NodeDecompositionProposal,
    NodeFieldValue,
    NodeLineageMember,
    NodeReclassificationSet,
    NodeTag,
    NodeTaxonValue,
    NodeTombstone,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    ProcessingRun,
    StageRun,
    Tag,
    ToolRun,
    TranscriptionJob,
    UploadSession,
    Workspace,
)
from pandary.domain.erasure_ids import all_id, any_id, any_text

#: A request that names more records is refused; one deletion transaction is bounded.
MAX_ERASURE_BATCH = 100

_EMPTY_DIGEST: Final[str] = hashlib.sha256(b"").hexdigest()


class ErasurePlanError(Exception):
    """A refusal the API or CLI maps to a status and a human reason."""

    def __init__(self, code: str, reason: str) -> None:
        super().__init__(reason)
        self.code = code
        self.reason = reason


@dataclass(frozen=True, slots=True)
class ErasureCounts:
    records: int
    photos: int
    notes: int
    documents: int
    bytes: int

    def as_dict(self) -> dict[str, int]:
        return {
            "records": self.records,
            "photos": self.photos,
            "notes": self.notes,
            "documents": self.documents,
            "bytes": self.bytes,
        }


@dataclass(frozen=True, slots=True)
class ErasurePlan:
    """Identifiers and content-free counts, never names."""

    workspace_id: uuid.UUID
    node_ids: tuple[uuid.UUID, ...]
    node_versions: tuple[tuple[uuid.UUID, int], ...]
    already_purged_ids: tuple[uuid.UUID, ...]
    observation_ids: tuple[uuid.UUID, ...]
    kept_observation_ids: tuple[uuid.UUID, ...]
    pinned_observation_ids: tuple[uuid.UUID, ...]
    media_ids: tuple[uuid.UUID, ...]
    media_keys: tuple[str, ...]
    deferred_media_keys: tuple[str, ...]
    candidate_media_ids: tuple[uuid.UUID, ...]
    document_revision_ids: tuple[uuid.UUID, ...]
    processing_run_ids: tuple[uuid.UUID, ...]
    pinned_run_ids: tuple[uuid.UUID, ...]
    stage_run_ids: tuple[uuid.UUID, ...]
    tool_run_ids: tuple[uuid.UUID, ...]
    reclassification_ids: tuple[uuid.UUID, ...]
    label_ids: tuple[uuid.UUID, ...]
    tag_ids: tuple[uuid.UUID, ...]
    collection_ids: tuple[uuid.UUID, ...]
    counts: ErasureCounts
    kept_shared: int
    blocked: int
    digest: str

    @property
    def is_empty(self) -> bool:
        return not self.node_ids

    def planned(self) -> list[dict[str, object]]:
        """The confirmed plan as identifiers and versions, for a durable job."""

        return [{"id": str(node_id), "version": version} for node_id, version in self.node_versions]

    def preview(self) -> dict[str, object]:
        return {
            **self.counts.as_dict(),
            "digest": self.digest,
            "kept_shared": self.kept_shared,
            "blocked": self.blocked,
        }


def _entries_digest(entries: list[str]) -> str:
    if not entries:
        return _EMPTY_DIGEST
    return hashlib.sha256("\n".join(sorted(entries)).encode("utf-8")).hexdigest()


def _ids(values: Iterable[uuid.UUID | None] = ()) -> set[uuid.UUID]:
    """Drop NULLs from a column that is only optionally an identifier."""

    return {value for value in values if value is not None}


def _snapshot_media_id(snapshot: object) -> uuid.UUID | None:
    if not isinstance(snapshot, dict):
        return None
    raw = snapshot.get("representative_media_id")
    if not isinstance(raw, str):
        return None
    try:
        return uuid.UUID(raw)
    except ValueError:
        return None


def _leaf_first(nodes: list[Node]) -> list[Node]:
    """Children before parents, so a box follows when its contents are gone."""

    by_id = {node.id: node for node in nodes}
    depth: dict[uuid.UUID, int] = {}
    for node in nodes:
        trail: list[Node] = []
        current = node
        seen: set[uuid.UUID] = set()
        while current.id not in depth and current.id not in seen:
            seen.add(current.id)
            trail.append(current)
            if current.parent_id is None or current.parent_id not in by_id:
                break
            current = by_id[current.parent_id]
        base = depth.get(current.id, -1)
        for item in reversed(trail):
            base += 1
            depth[item.id] = base
    return sorted(nodes, key=lambda item: (-depth[item.id], str(item.id)))


async def trash_selection(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    automatic_before: datetime | None = None,
) -> tuple[list[Node], int]:
    """What emptying the Trash can delete, leaf first, and how much stays.

    A box stays while anything that is not part of the selection is inside it,
    at any depth, and so does every box around it.
    """

    query = (
        select(Node)
        .join(
            NodeTombstone,
            (NodeTombstone.workspace_id == Node.workspace_id) & (NodeTombstone.node_id == Node.id),
        )
        .where(
            Node.workspace_id == workspace_id,
            Node.deleted_at.is_not(None),
            Node.purged_at.is_(None),
            NodeTombstone.state == "active",
        )
        .order_by(Node.id)
    )
    if automatic_before is not None:
        query = query.join(Workspace, Workspace.id == Node.workspace_id).where(
            Workspace.trash_auto_empty,
            NodeTombstone.purge_after <= automatic_before,
        )
    nodes = list((await session.scalars(query)).all())
    parents = {node.id: node.parent_id for node in nodes}
    if not nodes:
        return [], 0
    holders = await session.scalars(
        select(Node.parent_id).where(
            Node.workspace_id == workspace_id,
            any_id(Node.parent_id, parents),
            all_id(Node.id, parents),
            Node.purged_at.is_(None),
        )
    )
    blocked: set[uuid.UUID] = _ids()
    for holder in holders:
        current = holder
        while current is not None and current in parents and current not in blocked:
            blocked.add(current)
            current = parents[current]
    return _leaf_first([node for node in nodes if node.id not in blocked]), len(blocked)


async def _selected_nodes(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: list[uuid.UUID] | None,
    automatic_before: datetime | None,
    allow_live: bool,
) -> tuple[list[Node], set[uuid.UUID], int]:
    if node_ids is not None:
        requested = sorted(_ids(node_ids))
        if not requested:
            return [], _ids(), 0
        nodes = list(
            (
                await session.scalars(
                    select(Node)
                    .where(Node.workspace_id == workspace_id, any_id(Node.id, requested))
                    .order_by(Node.id)
                )
            ).all()
        )
        found = {node.id for node in nodes}
        if _ids(requested) - found:
            raise ErasurePlanError("not_found", "Record not found")
        already_purged = {node.id for node in nodes if node.purged_at is not None}
        nodes = [node for node in nodes if node.purged_at is None]
        if allow_live:
            return nodes, already_purged, 0
        if nodes:
            active = _ids(
                (
                    await session.scalars(
                        select(NodeTombstone.node_id).where(
                            NodeTombstone.workspace_id == workspace_id,
                            any_id(NodeTombstone.node_id, [node.id for node in nodes]),
                            NodeTombstone.state == "active",
                        )
                    )
                ).all()
            )
            for node in nodes:
                if node.deleted_at is None or node.id not in active:
                    raise ErasurePlanError(
                        "conflict",
                        "Only a record in the Trash can be deleted for good",
                    )
        return nodes, already_purged, 0

    nodes, blocked = await trash_selection(
        session, workspace_id=workspace_id, automatic_before=automatic_before
    )
    return nodes, _ids(), blocked


async def _children_outside_selection(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: set[uuid.UUID],
) -> list[uuid.UUID]:
    if not node_ids:
        return []
    rows = await session.scalars(
        select(Node.id).where(
            Node.workspace_id == workspace_id,
            any_id(Node.parent_id, node_ids),
            all_id(Node.id, node_ids),
            Node.purged_at.is_(None),
        )
    )
    return sorted(rows.all())


async def _candidate_observations(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: set[uuid.UUID],
) -> set[uuid.UUID]:
    if not node_ids:
        return _ids()
    owned = _ids(
        (
            await session.scalars(
                select(Observation.id).where(
                    Observation.workspace_id == workspace_id,
                    any_id(Observation.node_id, node_ids),
                )
            )
        ).all()
    )
    linked = _ids(
        (
            await session.scalars(
                select(ObservationNodeLink.observation_id).where(
                    ObservationNodeLink.workspace_id == workspace_id,
                    any_id(ObservationNodeLink.node_id, node_ids),
                )
            )
        ).all()
    )
    return owned | linked


async def _kept_observations(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: set[uuid.UUID],
    candidates: set[uuid.UUID],
) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    """Split candidates into content another record uses and rows kept for a key.

    The first set stays whole: an outside record owns or cites that evidence.
    The second set keeps only its row, because a RESTRICT reference from a kept
    history row needs the identifier but not the captured text.
    """

    if not candidates:
        return _ids(), _ids()
    shared: set[uuid.UUID] = _ids()

    # Evidence owned by, or linked to, a record outside the selection.
    shared |= _ids(
        (
            await session.scalars(
                select(Observation.id)
                .join(Node, Node.id == Observation.node_id)
                .where(
                    Observation.workspace_id == workspace_id,
                    any_id(Observation.id, candidates),
                    all_id(Observation.node_id, node_ids),
                    Node.purged_at.is_(None),
                )
            )
        ).all()
    )
    shared |= _ids(
        (
            await session.scalars(
                select(ObservationNodeLink.observation_id)
                .join(Node, Node.id == ObservationNodeLink.node_id)
                .where(
                    ObservationNodeLink.workspace_id == workspace_id,
                    any_id(ObservationNodeLink.observation_id, candidates),
                    all_id(ObservationNodeLink.node_id, node_ids),
                    Node.purged_at.is_(None),
                )
            )
        ).all()
    )
    # Surviving values that quote this evidence still use it.
    for attribute, owner in (
        (NodeAttributeValue.evidence_observation_id, NodeAttributeValue.node_id),
        (NodeFieldValue.evidence_observation_id, NodeFieldValue.node_id),
        (NodeTaxonValue.evidence_observation_id, NodeTaxonValue.node_id),
        (NodeBookBinding.evidence_observation_id, NodeBookBinding.node_id),
        (
            NodeDecompositionProposal.evidence_observation_id,
            NodeDecompositionProposal.node_id,
        ),
    ):
        shared |= _ids(
            (
                await session.scalars(
                    select(attribute).where(
                        any_id(attribute, candidates),
                        all_id(owner, node_ids),
                    )
                )
            ).all()
        )

    # RESTRICT references from rows that stay (their content is blanked later).
    pinned: set[uuid.UUID] = _ids()
    pinned |= _ids(
        (
            await session.scalars(
                select(CaptureRecoveryReceipt.target_observation_id).where(
                    CaptureRecoveryReceipt.workspace_id == workspace_id,
                    any_id(CaptureRecoveryReceipt.target_observation_id, candidates),
                )
            )
        ).all()
    )
    pinned |= _ids(
        (
            await session.scalars(
                select(NodeReclassificationSet.source_observation_id).where(
                    NodeReclassificationSet.workspace_id == workspace_id,
                    any_id(NodeReclassificationSet.source_observation_id, candidates),
                )
            )
        ).all()
    )
    return shared, pinned - shared


@dataclass(frozen=True, slots=True)
class _MediaUse:
    """How often media was attached or removed, and when that last happened."""

    times: int
    last: datetime


async def _removed_evidence(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: set[uuid.UUID],
) -> tuple[set[uuid.UUID], dict[uuid.UUID, _MediaUse]]:
    """Evidence a record let go of earlier, read before its history is blanked."""

    observations: set[uuid.UUID] = _ids()
    media: dict[uuid.UUID, _MediaUse] = {}
    if not node_ids:
        return observations, media
    rows = await session.execute(
        select(ChangeEvent.changed_fields, ChangeEvent.created_at)
        .where(
            ChangeEvent.workspace_id == workspace_id,
            ChangeEvent.entity_type == "node",
            any_id(ChangeEvent.entity_id, node_ids),
            ChangeEvent.operation == "evidence_removed",
        )
        .order_by(ChangeEvent.created_at)
    )
    for fields, removed_at in rows:
        observation_id = _history_id(fields, "observation_id")
        if observation_id is not None:
            observations.add(observation_id)
        media_id = _history_id(fields, "media_asset_id")
        if media_id is not None:
            earlier = media.get(media_id)
            media[media_id] = _MediaUse(1 if earlier is None else earlier.times + 1, removed_at)
    return observations, media


def _history_id(fields: object, key: str) -> uuid.UUID | None:
    if not isinstance(fields, dict) or fields.get(key) is None:
        return None
    try:
        return uuid.UUID(str(fields[key]))
    except ValueError:
        return None


async def _deleted_document_revisions(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: set[uuid.UUID],
) -> set[uuid.UUID]:
    if not node_ids:
        return _ids()
    return _ids(
        (
            await session.scalars(
                select(DocumentRevision.id).where(
                    DocumentRevision.workspace_id == workspace_id,
                    any_id(DocumentRevision.node_id, node_ids),
                )
            )
        ).all()
    )


async def _candidate_runs(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: set[uuid.UUID],
    observation_ids: set[uuid.UUID],
) -> set[uuid.UUID]:
    if not node_ids and not observation_ids:
        return _ids()
    conditions = []
    if node_ids:
        conditions.append(
            any_text(
                ProcessingRun.input_manifest["target_node_id"].as_string(),
                [str(value) for value in node_ids],
            )
        )
    if observation_ids:
        conditions.append(any_id(ProcessingRun.observation_id, observation_ids))
    return _ids(
        (
            await session.scalars(
                select(ProcessingRun.id).where(
                    ProcessingRun.workspace_id == workspace_id,
                    or_(*conditions),
                )
            )
        ).all()
    )


async def _runs_kept_for_other_work(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: set[uuid.UUID],
    deleted_document_ids: set[uuid.UUID],
    candidate_runs: set[uuid.UUID],
) -> set[uuid.UUID]:
    """Runs whose stages or outputs a surviving row still needs."""

    if not candidate_runs:
        return _ids()
    stage_ids = _ids(
        (
            await session.scalars(
                select(StageRun.id).where(
                    StageRun.workspace_id == workspace_id,
                    any_id(StageRun.processing_run_id, candidate_runs),
                )
            )
        ).all()
    )
    shared: set[uuid.UUID] = _ids()

    # A kept document revision pins its run and stage through RESTRICT.
    shared |= {
        value
        for value in (
            await session.scalars(
                select(DocumentRevision.processing_run_id).where(
                    DocumentRevision.workspace_id == workspace_id,
                    all_id(DocumentRevision.id, deleted_document_ids),
                    any_id(DocumentRevision.processing_run_id, candidate_runs),
                )
            )
        ).all()
        if value is not None
    }
    if stage_ids:
        shared |= {
            value
            for value in (
                await session.scalars(
                    select(DocumentRevision.processing_run_id)
                    .join(StageRun, StageRun.id == DocumentRevision.stage_run_id)
                    .where(
                        DocumentRevision.workspace_id == workspace_id,
                        all_id(DocumentRevision.id, deleted_document_ids),
                        any_id(StageRun.id, stage_ids),
                    )
                )
            ).all()
            if value is not None
        }

    # A kept reclassification set pins its run through RESTRICT.
    shared |= _ids(
        (
            await session.scalars(
                select(NodeReclassificationSet.processing_run_id).where(
                    NodeReclassificationSet.workspace_id == workspace_id,
                    any_id(NodeReclassificationSet.processing_run_id, candidate_runs),
                    all_id(NodeReclassificationSet.node_id, node_ids),
                )
            )
        ).all()
    )

    # Values of surviving records that quote one of these stages mean the run
    # also worked for that record.
    if stage_ids:
        for attribute, table in (
            (NodeAttributeValue.stage_run_id, NodeAttributeValue),
            (NodeFieldValue.stage_run_id, NodeFieldValue),
            (NodeTaxonValue.stage_run_id, NodeTaxonValue),
            (NodeBookBinding.stage_run_id, NodeBookBinding),
            (NodeDecompositionProposal.stage_run_id, NodeDecompositionProposal),
        ):
            shared |= _ids(
                (
                    await session.scalars(
                        select(StageRun.processing_run_id)
                        .join(table, attribute == StageRun.id)
                        .where(
                            any_id(StageRun.id, stage_ids),
                            all_id(table.node_id, node_ids),
                        )
                    )
                ).all()
            )
    return shared


async def _candidate_media(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: set[uuid.UUID],
    observation_ids: set[uuid.UUID],
    catalogue_document_ids: set[uuid.UUID],
) -> set[uuid.UUID]:
    candidates: set[uuid.UUID] = _ids()
    if observation_ids:
        candidates |= _ids(
            (
                await session.scalars(
                    select(ObservationMedia.media_asset_id).where(
                        ObservationMedia.workspace_id == workspace_id,
                        any_id(ObservationMedia.observation_id, observation_ids),
                    )
                )
            ).all()
        )
        candidates |= _ids(
            (
                await session.scalars(
                    select(TranscriptionJob.media_asset_id).where(
                        TranscriptionJob.workspace_id == workspace_id,
                        any_id(TranscriptionJob.observation_id, observation_ids),
                    )
                )
            ).all()
        )
    if node_ids:
        candidates |= _ids(
            (
                await session.scalars(
                    select(Node.representative_media_id).where(
                        Node.workspace_id == workspace_id,
                        any_id(Node.id, node_ids),
                        Node.representative_media_id.is_not(None),
                    )
                )
            ).all()
        )
        candidates |= _ids(
            (
                await session.scalars(
                    select(Embedding.media_asset_id).where(
                        Embedding.workspace_id == workspace_id,
                        any_id(Embedding.node_id, node_ids),
                        Embedding.media_asset_id.is_not(None),
                    )
                )
            ).all()
        )
    if catalogue_document_ids:
        candidates |= _ids(
            (
                await session.scalars(
                    select(CatalogueDocument.representative_media_id).where(
                        CatalogueDocument.workspace_id == workspace_id,
                        any_id(CatalogueDocument.id, catalogue_document_ids),
                        CatalogueDocument.representative_media_id.is_not(None),
                    )
                )
            ).all()
        )
    return candidates


async def expand_derivatives(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    media_ids: set[uuid.UUID],
) -> set[uuid.UUID]:
    expanded = _ids(media_ids)
    frontier = _ids(media_ids)
    for _ in range(8):
        if not frontier:
            break
        children = _ids(
            (
                await session.scalars(
                    select(MediaAsset.id).where(
                        MediaAsset.workspace_id == workspace_id,
                        any_id(MediaAsset.original_asset_id, frontier),
                    )
                )
            ).all()
        )
        frontier = children - expanded
        expanded |= children
    return expanded


async def _media_awaiting_attachment(
    session: AsyncSession,
    *,
    node_ids: set[uuid.UUID],
    candidates: set[uuid.UUID],
    removals: dict[uuid.UUID, _MediaUse],
    now: datetime,
) -> set[uuid.UUID]:
    """Media that somebody uploaded for a record which does not hold it yet.

    Nothing links an upload to the attachment it became.  An unexpired upload
    therefore keeps the file when it was committed after the file was last
    attached or removed, or when the file was uploaded more often than it was
    attached or removed.  The file may stay needlessly; maintenance releases
    it when the upload has expired.
    """

    uploads = list(
        (
            await session.scalars(
                select(UploadSession).where(
                    any_id(UploadSession.media_asset_id, candidates),
                    UploadSession.status == "committed",
                )
            )
        ).all()
    )
    # An upload for an erased record's own entry waits for nothing.
    erased_entries = _ids(
        (
            await session.scalars(
                select(IngestionEntry.id).where(
                    any_id(
                        IngestionEntry.id,
                        _ids(row.ingestion_entry_id for row in uploads),
                    ),
                    any_id(IngestionEntry.node_id, node_ids),
                )
            )
        ).all()
    )
    live = [
        row
        for row in uploads
        if row.expires_at > now and row.ingestion_entry_id not in erased_entries
    ]
    if not live:
        return _ids()
    uploaded = Counter(row.media_asset_id for row in uploads)
    attached = {
        row.media_asset_id: _MediaUse(row.times, row.last)
        for row in (
            await session.execute(
                select(
                    ObservationMedia.media_asset_id,
                    func.count().label("times"),
                    func.max(Observation.received_at).label("last"),
                )
                .join(Observation, Observation.id == ObservationMedia.observation_id)
                .where(any_id(ObservationMedia.media_asset_id, _ids(uploaded)))
                .group_by(ObservationMedia.media_asset_id)
            )
        ).all()
    }
    waiting: set[uuid.UUID] = _ids()
    for row in live:
        media_id = row.media_asset_id
        if media_id is None:
            continue
        uses = [use for use in (attached.get(media_id), removals.get(media_id)) if use is not None]
        committed_later = row.committed_at is not None and all(
            row.committed_at > use.last for use in uses
        )
        if committed_later or uploaded[media_id] > sum(use.times for use in uses):
            waiting.add(media_id)
    return waiting


async def _kept_media(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: set[uuid.UUID],
    deleted_observation_ids: set[uuid.UUID],
    deleted_transcription_ids: set[uuid.UUID],
    deleted_catalogue_document_ids: set[uuid.UUID],
    candidates: set[uuid.UUID],
    removals: dict[uuid.UUID, _MediaUse],
    now: datetime,
) -> tuple[set[uuid.UUID], set[uuid.UUID]]:
    if not candidates:
        return _ids(), _ids()
    protected: set[uuid.UUID] = _ids()
    protected |= _ids(
        (
            await session.scalars(
                select(ObservationMedia.media_asset_id).where(
                    any_id(ObservationMedia.media_asset_id, candidates),
                    all_id(ObservationMedia.observation_id, deleted_observation_ids),
                )
            )
        ).all()
    )
    protected |= _ids(
        (
            await session.scalars(
                select(Node.representative_media_id).where(
                    any_id(Node.representative_media_id, candidates),
                    all_id(Node.id, node_ids),
                )
            )
        ).all()
    )
    protected |= _ids(
        (
            await session.scalars(
                select(TranscriptionJob.media_asset_id).where(
                    any_id(TranscriptionJob.media_asset_id, candidates),
                    all_id(TranscriptionJob.id, deleted_transcription_ids),
                )
            )
        ).all()
    )
    protected |= _ids(
        (
            await session.scalars(
                select(CatalogueDocument.representative_media_id).where(
                    any_id(CatalogueDocument.representative_media_id, candidates),
                    all_id(CatalogueDocument.id, deleted_catalogue_document_ids),
                )
            )
        ).all()
    )
    session_kept = await _media_awaiting_attachment(
        session,
        node_ids=node_ids,
        candidates=candidates,
        removals=removals,
        now=now,
    )
    # An embedding of a surviving record keeps its media.  A media-only
    # embedding (node_id NULL) belongs to the media itself and goes with it.
    protected |= _ids(
        (
            await session.scalars(
                select(Embedding.media_asset_id).where(
                    any_id(Embedding.media_asset_id, candidates),
                    Embedding.node_id.is_not(None),
                    all_id(Embedding.node_id, node_ids),
                )
            )
        ).all()
    )
    # A surviving derivative needs its original to stay.
    protected |= _ids(
        (
            await session.scalars(
                select(MediaAsset.original_asset_id).where(
                    MediaAsset.workspace_id == workspace_id,
                    any_id(MediaAsset.original_asset_id, candidates),
                    all_id(MediaAsset.id, candidates),
                )
            )
        ).all()
    )
    # Lineage snapshots of surviving records quote their representative media.
    lineage_rows = await session.scalars(
        select(NodeLineageMember.snapshot).where(
            NodeLineageMember.workspace_id == workspace_id,
            all_id(NodeLineageMember.node_id, node_ids),
            NodeLineageMember.event_id.in_(
                select(NodeLineageMember.event_id).where(
                    NodeLineageMember.workspace_id == workspace_id,
                    any_id(NodeLineageMember.node_id, node_ids),
                )
            ),
        )
    )
    for snapshot in lineage_rows:
        media_id = _snapshot_media_id(snapshot)
        if media_id is not None and media_id in candidates:
            protected.add(media_id)
    other_protected = set(protected)
    protected |= session_kept
    # A protected derivative keeps its own ancestors, and so does a file kept
    # only for an upload session.
    stable = False
    while not stable:
        rows = (
            await session.execute(
                select(MediaAsset.id, MediaAsset.original_asset_id).where(
                    MediaAsset.workspace_id == workspace_id,
                    any_id(MediaAsset.id, protected | candidates),
                )
            )
        ).all()
        by_id = {row.id: row.original_asset_id for row in rows}
        before = len(protected)
        for media_id in tuple(protected):
            original = by_id.get(media_id)
            if original is not None and original in candidates:
                protected.add(original)
                if media_id in session_kept:
                    session_kept.add(original)
        stable = len(protected) == before
    return protected, session_kept - other_protected


async def _unused_workspace_rows(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: set[uuid.UUID],
    row_model: Any,
    link_model: Any,
    link_row_column: Any,
) -> tuple[uuid.UUID, ...]:
    """Workspace vocabulary rows used only by the erased records."""

    if not node_ids:
        return ()
    candidates = _ids(
        (
            await session.scalars(
                select(link_row_column).where(
                    link_model.workspace_id == workspace_id,
                    any_id(link_model.node_id, node_ids),
                )
            )
        ).all()
    )
    if not candidates:
        return ()
    kept = _ids(
        (
            await session.scalars(
                select(link_row_column).where(
                    link_model.workspace_id == workspace_id,
                    all_id(link_model.node_id, node_ids),
                    any_id(link_row_column, candidates),
                )
            )
        ).all()
    )
    return tuple(sorted(candidates - kept))


async def build_erasure_plan(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: list[uuid.UUID] | None = None,
    automatic_before: datetime | None = None,
    allow_live: bool = False,
    now: datetime | None = None,
) -> ErasurePlan:
    """Find everything one bounded erasure batch removes.

    ``node_ids`` names an explicit selection; ``None`` selects the whole Trash,
    or, with ``automatic_before``, only tombstones whose purge deadline passed.
    ``allow_live`` is for replaying an erasure ledger on a restored database,
    where a record may be live again.
    """

    moment = now or datetime.now(UTC)
    nodes, already_purged, blocked = await _selected_nodes(
        session,
        workspace_id=workspace_id,
        node_ids=node_ids,
        automatic_before=automatic_before,
        allow_live=allow_live,
    )
    # An explicit selection is one bounded batch.  The whole Trash is planned
    # as a whole and then erased batch by batch in the worker.
    if node_ids is not None and len(nodes) > MAX_ERASURE_BATCH:
        raise ErasurePlanError(
            "too_many",
            f"At most {MAX_ERASURE_BATCH} records can be deleted in one batch",
        )
    node_id_set = {node.id for node in nodes}
    if node_ids is not None and node_id_set:
        children = await _children_outside_selection(
            session,
            workspace_id=workspace_id,
            node_ids=node_id_set,
        )
        if children:
            raise ErasurePlanError(
                "conflict",
                "A selected record still contains records outside this selection",
            )

    removed_observations, removed_media = await _removed_evidence(
        session, workspace_id=workspace_id, node_ids=node_id_set
    )
    observations = (
        await _candidate_observations(session, workspace_id=workspace_id, node_ids=node_id_set)
        | removed_observations
    )
    kept_observations, pinned_observations = await _kept_observations(
        session,
        workspace_id=workspace_id,
        node_ids=node_id_set,
        candidates=observations,
    )
    deleted_observations = observations - kept_observations - pinned_observations

    document_ids = await _deleted_document_revisions(
        session, workspace_id=workspace_id, node_ids=node_id_set
    )
    catalogue_document_ids = _ids(
        (
            await session.scalars(
                select(CatalogueDocument.id).where(
                    CatalogueDocument.workspace_id == workspace_id,
                    any_id(CatalogueDocument.node_id, node_id_set),
                )
            )
        ).all()
    )

    candidate_runs = await _candidate_runs(
        session,
        workspace_id=workspace_id,
        node_ids=node_id_set,
        observation_ids=deleted_observations,
    )
    kept_runs = await _runs_kept_for_other_work(
        session,
        workspace_id=workspace_id,
        node_ids=node_id_set,
        deleted_document_ids=document_ids,
        candidate_runs=candidate_runs,
    )
    pinned_runs: set[uuid.UUID] = _ids()
    if node_id_set:
        pinned_runs |= _ids(
            (
                await session.scalars(
                    select(NodeReclassificationSet.processing_run_id).where(
                        NodeReclassificationSet.workspace_id == workspace_id,
                        any_id(NodeReclassificationSet.node_id, node_id_set),
                    )
                )
            ).all()
        )
    if pinned_observations:
        pinned_runs |= _ids(
            (
                await session.scalars(
                    select(ProcessingRun.id).where(
                        ProcessingRun.workspace_id == workspace_id,
                        any_id(ProcessingRun.observation_id, pinned_observations),
                    )
                )
            ).all()
        )
    pinned_runs -= kept_runs
    deleted_runs = candidate_runs - kept_runs - pinned_runs
    removed_runs = deleted_runs | pinned_runs
    stage_ids = (
        _ids(
            (
                await session.scalars(
                    select(StageRun.id).where(
                        StageRun.workspace_id == workspace_id,
                        any_id(StageRun.processing_run_id, removed_runs),
                    )
                )
            ).all()
        )
        if removed_runs
        else _ids()
    )
    tool_ids = (
        _ids(
            (
                await session.scalars(
                    select(ToolRun.id).where(
                        ToolRun.workspace_id == workspace_id,
                        any_id(ToolRun.stage_run_id, stage_ids),
                    )
                )
            ).all()
        )
        if stage_ids
        else _ids()
    )

    deleted_transcription_ids = _ids(
        (
            await session.scalars(
                select(TranscriptionJob.id).where(
                    TranscriptionJob.workspace_id == workspace_id,
                    or_(
                        any_id(TranscriptionJob.node_id, node_id_set),
                        any_id(
                            TranscriptionJob.observation_id,
                            deleted_observations | pinned_observations,
                        ),
                    ),
                )
            )
        ).all()
    )

    media_candidates = (
        await _candidate_media(
            session,
            workspace_id=workspace_id,
            node_ids=node_id_set,
            observation_ids=deleted_observations | pinned_observations,
            catalogue_document_ids=catalogue_document_ids,
        )
        | removed_media.keys()
    )
    media_candidates = await expand_derivatives(
        session, workspace_id=workspace_id, media_ids=media_candidates
    )
    kept_media, deferred_media = await _kept_media(
        session,
        workspace_id=workspace_id,
        node_ids=node_id_set,
        deleted_observation_ids=deleted_observations | pinned_observations,
        deleted_transcription_ids=deleted_transcription_ids,
        deleted_catalogue_document_ids=catalogue_document_ids,
        candidates=media_candidates,
        removals=removed_media,
        now=moment,
    )
    deleted_media = media_candidates - kept_media
    deferred_media_keys = (
        tuple(
            sorted(
                (
                    await session.scalars(
                        select(MediaAsset.storage_key).where(any_id(MediaAsset.id, deferred_media))
                    )
                ).all()
            )
        )
        if deferred_media
        else ()
    )
    media_rows = (
        list(
            (
                await session.execute(
                    select(
                        MediaAsset.id,
                        MediaAsset.storage_key,
                        MediaAsset.byte_size,
                        MediaAsset.mime_type,
                        MediaAsset.original_asset_id,
                        MediaAsset.sha256,
                        MediaAsset.status,
                    ).where(any_id(MediaAsset.id, deleted_media))
                )
            ).all()
        )
        if deleted_media
        else []
    )
    media_keys = tuple(sorted({row.storage_key for row in media_rows}))
    bytes_freed = sum({row.storage_key: row.byte_size for row in media_rows}.values())
    photos = sum(
        1
        for row in media_rows
        if row.mime_type.startswith("image/") and row.original_asset_id is None
    )
    kinds: dict[uuid.UUID, str] = {}
    if deleted_observations:
        kinds = {
            row.id: row.kind
            for row in (
                await session.execute(
                    select(Observation.id, Observation.kind).where(
                        any_id(Observation.id, deleted_observations)
                    )
                )
            ).all()
        }
    notes = len([kind for kind in kinds.values() if kind in {"note", "audio"}])
    kept_photos = sum(
        1
        for row in (
            await session.execute(
                select(MediaAsset.mime_type, MediaAsset.original_asset_id).where(
                    any_id(MediaAsset.id, media_candidates & kept_media)
                )
            )
        ).all()
        if row.mime_type.startswith("image/") and row.original_asset_id is None
    )
    kept_shared = kept_photos + len(kept_observations)

    label_rows = (
        list(
            (
                await session.execute(
                    select(Label.id, Label.version).where(
                        Label.workspace_id == workspace_id,
                        any_id(Label.node_id, node_id_set),
                    )
                )
            ).all()
        )
        if node_id_set
        else []
    )
    code_rows = (
        list(
            (
                await session.execute(
                    select(NodeCode.id, NodeCode.state).where(
                        NodeCode.workspace_id == workspace_id,
                        any_id(NodeCode.node_id, node_id_set),
                    )
                )
            ).all()
        )
        if node_id_set
        else []
    )
    reclassification_ids = (
        _ids(
            (
                await session.scalars(
                    select(NodeReclassificationSet.id).where(
                        NodeReclassificationSet.workspace_id == workspace_id,
                        any_id(NodeReclassificationSet.node_id, node_id_set),
                    )
                )
            ).all()
        )
        if node_id_set
        else _ids()
    )
    tag_ids = await _unused_workspace_rows(
        session,
        workspace_id=workspace_id,
        node_ids=node_id_set,
        row_model=Tag,
        link_model=NodeTag,
        link_row_column=NodeTag.tag_id,
    )
    collection_ids: tuple[uuid.UUID, ...] = ()

    entries: list[str] = []
    for node in nodes:
        entries.append(f"node:{node.id}:{node.version}")
    for observation_id in sorted(observations):
        if observation_id in kept_observations:
            state = "keep"
        elif observation_id in pinned_observations:
            state = "pinned"
        else:
            state = "delete"
        entries.append(f"observation:{observation_id}:{state}")
    for row in media_rows:
        entries.append(f"media:{row.id}:{row.sha256}:{row.status}")
    for document_id in sorted(document_ids):
        entries.append(f"document:{document_id}")
    for run_id in sorted(deleted_runs):
        entries.append(f"run:{run_id}")
    for run_id in sorted(pinned_runs):
        entries.append(f"run-pinned:{run_id}")
    for stage_id in sorted(stage_ids):
        entries.append(f"stage:{stage_id}")
    for tool_id in sorted(tool_ids):
        entries.append(f"tool:{tool_id}")
    for record_id in sorted(reclassification_ids):
        entries.append(f"reclassification:{record_id}")
    for label_id, version in label_rows:
        entries.append(f"label:{label_id}:{version}")
    for code_id, state in code_rows:
        entries.append(f"code:{code_id}:{state}")
    for tag_id in tag_ids:
        entries.append(f"tag:{tag_id}")

    return ErasurePlan(
        workspace_id=workspace_id,
        node_ids=tuple(node.id for node in nodes),
        node_versions=tuple((node.id, node.version) for node in nodes),
        already_purged_ids=tuple(sorted(already_purged)),
        observation_ids=tuple(sorted(deleted_observations)),
        kept_observation_ids=tuple(sorted(kept_observations)),
        pinned_observation_ids=tuple(sorted(pinned_observations)),
        media_ids=tuple(sorted(deleted_media)),
        media_keys=media_keys,
        deferred_media_keys=deferred_media_keys,
        candidate_media_ids=tuple(sorted(media_candidates)),
        document_revision_ids=tuple(sorted(document_ids)),
        processing_run_ids=tuple(sorted(deleted_runs)),
        pinned_run_ids=tuple(sorted(pinned_runs)),
        stage_run_ids=tuple(sorted(stage_ids)),
        tool_run_ids=tuple(sorted(tool_ids)),
        reclassification_ids=tuple(sorted(reclassification_ids)),
        label_ids=tuple(sorted(row.id for row in label_rows)),
        tag_ids=tag_ids,
        collection_ids=collection_ids,
        counts=ErasureCounts(
            records=len(nodes),
            photos=photos,
            notes=notes,
            documents=len(document_ids),
            bytes=bytes_freed,
        ),
        kept_shared=kept_shared,
        blocked=blocked,
        digest=_entries_digest(entries),
    )


__all__ = [
    "MAX_ERASURE_BATCH",
    "ErasureCounts",
    "ErasurePlan",
    "ErasurePlanError",
    "build_erasure_plan",
    "expand_derivatives",
    "trash_selection",
]
