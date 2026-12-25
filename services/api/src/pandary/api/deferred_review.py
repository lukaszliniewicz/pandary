import uuid
from datetime import datetime

from fastapi import APIRouter, Query
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select, union

from pandary.db.models import (
    IngestionBatch,
    IngestionEntry,
    MediaAsset,
    Node,
    NodeKind,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    ProcessingRun,
)
from pandary.dependencies import DatabaseSession, PrincipalDependency
from pandary.domain.display_titles import DisplayTitle, resolve_display_titles
from pandary.domain.requests import has_open_request

router = APIRouter(prefix="/review/captures", tags=["review"])

_ACTIVE_RUN_STATES = frozenset({"pending", "runnable", "running", "retry_wait"})


class DeferredReviewMediaView(BaseModel):
    media_asset_id: uuid.UUID
    mime_type: str
    role: str
    position: int
    content_url: str


class DeferredReviewProcessingRunView(BaseModel):
    run_id: uuid.UUID
    state: str
    active: bool
    requested_at: datetime
    finished_at: datetime | None


class DeferredReviewCaptureView(BaseModel):
    node_id: uuid.UUID
    observation_id: uuid.UUID
    node_title: str
    node_title_suggested: bool = False
    node_kind: str
    node_created_at: datetime
    node_version: int
    observed_at: datetime | None
    received_at: datetime
    raw_user_text: str | None
    barcode_value: str | None
    media: list[DeferredReviewMediaView] = Field(default_factory=list)
    processing_run: DeferredReviewProcessingRunView | None = None


class DeferredReviewCaptureInbox(BaseModel):
    captures: list[DeferredReviewCaptureView]


def _node_title(display: DisplayTitle | None, kind: NodeKind) -> str:
    title = display.title.strip() if display is not None and display.title else ""
    return title or f"Unclassified {kind.display_name.casefold()}"


def _title_is_suggestion(display: DisplayTitle | None) -> bool:
    return bool(display and display.suggested and display.title and display.title.strip())


async def _captured_observation_node_rows(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    limit: int,
) -> list[tuple[Node, Observation, NodeKind]]:
    """Return one workspace-scoped row per observation/node association.

    An observation may retain both its canonical ``node_id`` and an origin link.  A
    SQL ``UNION`` intentionally collapses that duplicate before the FIFO limit is
    applied, rather than relying on a broad ``DISTINCT`` after media joins.
    """

    direct_pairs = select(
        Observation.node_id.label("node_id"),
        Observation.id.label("observation_id"),
    ).where(
        Observation.workspace_id == workspace_id,
        Observation.node_id.is_not(None),
    )
    linked_pairs = select(
        ObservationNodeLink.node_id.label("node_id"),
        ObservationNodeLink.observation_id.label("observation_id"),
    ).where(ObservationNodeLink.workspace_id == workspace_id)
    pairs = union(direct_pairs, linked_pairs).subquery("captured_observation_node_pairs")
    deferred_entry_pairs = (
        select(
            IngestionEntry.node_id.label("node_id"),
            IngestionEntry.observation_id.label("observation_id"),
        )
        .join(
            IngestionBatch,
            (IngestionBatch.id == IngestionEntry.batch_id)
            & (IngestionBatch.workspace_id == IngestionEntry.workspace_id),
        )
        .where(
            IngestionEntry.workspace_id == workspace_id,
            IngestionEntry.node_id.is_not(None),
            IngestionEntry.observation_id.is_not(None),
            IngestionBatch.manifest["processing_intent"].as_string() == "none",
        )
        .distinct()
        .subquery("deferred_ingestion_entry_pairs")
    )
    fifo_at = func.coalesce(Observation.captured_at, Observation.received_at)
    result = await session.execute(
        select(Node, Observation, NodeKind)
        .join(pairs, pairs.c.node_id == Node.id)
        .join(
            deferred_entry_pairs,
            (deferred_entry_pairs.c.node_id == pairs.c.node_id)
            & (deferred_entry_pairs.c.observation_id == pairs.c.observation_id),
        )
        .join(
            Observation,
            (Observation.id == pairs.c.observation_id)
            & (Observation.workspace_id == Node.workspace_id),
        )
        .join(
            NodeKind,
            (NodeKind.id == Node.kind_id) & (NodeKind.workspace_id == Node.workspace_id),
        )
        .where(
            Node.workspace_id == workspace_id,
            Node.record_state == "captured",
            ~has_open_request(workspace_id, Node.id),
            Node.archived_at.is_(None),
            Node.deleted_at.is_(None),
        )
        .order_by(fifo_at, Observation.received_at, Observation.id)
        .limit(limit)
    )
    return list(result.tuples().all())


async def _available_media_by_observation(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    observation_ids: set[uuid.UUID],
) -> dict[uuid.UUID, list[DeferredReviewMediaView]]:
    media_by_observation: dict[uuid.UUID, list[DeferredReviewMediaView]] = {
        observation_id: [] for observation_id in observation_ids
    }
    if not observation_ids:
        return media_by_observation
    rows = (
        await session.execute(
            select(ObservationMedia, MediaAsset)
            .join(
                MediaAsset,
                (MediaAsset.id == ObservationMedia.media_asset_id)
                & (MediaAsset.workspace_id == ObservationMedia.workspace_id),
            )
            .where(
                ObservationMedia.workspace_id == workspace_id,
                ObservationMedia.observation_id.in_(observation_ids),
                MediaAsset.status == "available",
            )
            .order_by(
                ObservationMedia.observation_id,
                ObservationMedia.position,
                ObservationMedia.media_asset_id,
            )
        )
    ).all()
    for association, media in rows:
        media_by_observation[association.observation_id].append(
            DeferredReviewMediaView(
                media_asset_id=media.id,
                mime_type=media.mime_type,
                role=association.role,
                position=association.position,
                content_url=f"/api/v1/media/assets/{media.id}",
            )
        )
    return media_by_observation


async def _latest_node_process_run_by_pair(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    pairs: set[tuple[uuid.UUID, uuid.UUID]],
) -> dict[tuple[uuid.UUID, uuid.UUID], DeferredReviewProcessingRunView]:
    """Return only the latest exact node-process run summary for each inbox pair.

    The page is capped at 50 node/observation pairs.  The ranked SQL subquery limits
    the returned run rows to one exact source/target pair each; the route selects no
    input-manifest column for its response path.
    """

    if not pairs:
        return {}
    target_node_id = ProcessingRun.input_manifest["target_node_id"].as_string()
    exact_pair = or_(
        *(
            and_(
                ProcessingRun.observation_id == observation_id,
                target_node_id == str(node_id),
            )
            for node_id, observation_id in pairs
        )
    )
    ranked = (
        select(
            ProcessingRun.id.label("run_id"),
            func.row_number()
            .over(
                partition_by=(ProcessingRun.observation_id, target_node_id),
                order_by=(ProcessingRun.created_at.desc(), ProcessingRun.id.desc()),
            )
            .label("rank"),
        )
        .where(
            ProcessingRun.workspace_id == workspace_id,
            ProcessingRun.input_manifest["source"].as_string() == "node_process",
            exact_pair,
        )
        .subquery("latest_deferred_node_process_run")
    )
    rows = (
        await session.execute(
            select(
                ProcessingRun.id,
                ProcessingRun.observation_id,
                target_node_id,
                ProcessingRun.state,
                ProcessingRun.created_at,
                ProcessingRun.completed_at,
            )
            .join(ranked, ranked.c.run_id == ProcessingRun.id)
            .where(ranked.c.rank == 1)
        )
    ).all()
    latest: dict[tuple[uuid.UUID, uuid.UUID], DeferredReviewProcessingRunView] = {}
    for run_id, observation_id, target_node_id_value, state, created_at, completed_at in rows:
        if observation_id is None or not isinstance(target_node_id_value, str):
            continue
        try:
            pair = (uuid.UUID(target_node_id_value), observation_id)
        except ValueError:
            continue
        if pair in pairs:
            latest[pair] = DeferredReviewProcessingRunView(
                run_id=run_id,
                state=state,
                active=state in _ACTIVE_RUN_STATES,
                requested_at=created_at,
                finished_at=completed_at,
            )
    return latest


@router.get("", response_model=DeferredReviewCaptureInbox)
async def deferred_review_captures(
    principal: PrincipalDependency,
    session: DatabaseSession,
    limit: int = Query(default=20, ge=1, le=50),
) -> DeferredReviewCaptureInbox:
    """List unclassified captures for the deferred, user-directed review flow."""

    rows = await _captured_observation_node_rows(
        session,
        workspace_id=principal.workspace_id,
        limit=limit,
    )
    if not rows:
        return DeferredReviewCaptureInbox(captures=[])
    observation_ids = {observation.id for _, observation, _ in rows}
    pair_ids = {(node.id, observation.id) for node, observation, _ in rows}
    media_by_observation, latest_run_by_pair = await _load_deferred_review_details(
        session,
        workspace_id=principal.workspace_id,
        observation_ids=observation_ids,
        pair_ids=pair_ids,
    )
    titles = await resolve_display_titles(
        session, principal.workspace_id, [node for node, _, _ in rows]
    )
    return DeferredReviewCaptureInbox(
        captures=[
            DeferredReviewCaptureView(
                node_id=node.id,
                observation_id=observation.id,
                node_title=_node_title(titles.get(node.id), kind),
                node_title_suggested=_title_is_suggestion(titles.get(node.id)),
                node_kind=kind.stable_key,
                node_created_at=node.created_at,
                node_version=node.version,
                observed_at=observation.captured_at,
                received_at=observation.received_at,
                raw_user_text=observation.raw_user_text,
                barcode_value=observation.barcode_value,
                media=media_by_observation[observation.id],
                processing_run=latest_run_by_pair.get((node.id, observation.id)),
            )
            for node, observation, kind in rows
        ]
    )


async def _load_deferred_review_details(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    observation_ids: set[uuid.UUID],
    pair_ids: set[tuple[uuid.UUID, uuid.UUID]],
) -> tuple[
    dict[uuid.UUID, list[DeferredReviewMediaView]],
    dict[tuple[uuid.UUID, uuid.UUID], DeferredReviewProcessingRunView],
]:
    media_by_observation = await _available_media_by_observation(
        session,
        workspace_id=workspace_id,
        observation_ids=observation_ids,
    )
    latest_run_by_pair = await _latest_node_process_run_by_pair(
        session,
        workspace_id=workspace_id,
        pairs=pair_ids,
    )
    return media_by_observation, latest_run_by_pair
