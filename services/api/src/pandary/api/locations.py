import uuid
from collections.abc import Mapping, Sequence
from typing import Any

from fastapi import APIRouter
from pydantic import BaseModel
from sqlalchemy import Select, and_, func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.api.node_models import NodeKindView
from pandary.api.node_reads import _kind_view
from pandary.db.models import (
    CatalogueDocument,
    MediaAsset,
    Node,
    NodeCode,
    NodeKind,
    NodeLineageEvent,
    NodeLineageMember,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
)
from pandary.dependencies import DatabaseSession, PrincipalDependency
from pandary.domain.containment import is_container
from pandary.domain.photo_order import ordered_photo_ids
from pandary.media.derivatives import CropIntentError, crop_intent_matches_media, parse_crop_intent

# The name people see in the catalogue (a capture's proposed title, a book title),
# falling back to the record's own name before it has been projected.
_DISPLAY_NAME = func.coalesce(CatalogueDocument.title, Node.provisional_name)


def _with_display_name(query: Select[Any]) -> Select[Any]:
    return query.outerjoin(
        CatalogueDocument,
        and_(
            CatalogueDocument.workspace_id == Node.workspace_id,
            CatalogueDocument.node_id == Node.id,
        ),
    )


router = APIRouter(prefix="/locations", tags=["locations"])


class LocationTreeNode(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    name: str | None
    kind: NodeKindView
    record_state: str
    version: int
    direct_child_count: int
    holds_items: bool = False
    is_container: bool = False
    code: str | None = None
    representative_media_id: uuid.UUID | None = None


class LocationTree(BaseModel):
    nodes: list[LocationTreeNode]
    roots: list[uuid.UUID]


async def _available_images_by_node(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: Sequence[uuid.UUID],
) -> dict[uuid.UUID, list[uuid.UUID]]:
    """Collect each node's available linked images in node-detail order."""
    ordered: dict[uuid.UUID, list[uuid.UUID]] = {node_id: [] for node_id in node_ids}
    seen: dict[uuid.UUID, set[uuid.UUID]] = {node_id: set() for node_id in node_ids}
    rows = (
        await session.execute(
            select(ObservationNodeLink.node_id, MediaAsset.id)
            .join(
                ObservationMedia,
                (ObservationMedia.observation_id == ObservationNodeLink.observation_id)
                & (ObservationMedia.workspace_id == ObservationNodeLink.workspace_id),
            )
            .join(Observation, Observation.id == ObservationMedia.observation_id)
            .join(
                MediaAsset,
                (MediaAsset.id == ObservationMedia.media_asset_id)
                & (MediaAsset.workspace_id == ObservationNodeLink.workspace_id),
            )
            .where(
                ObservationNodeLink.workspace_id == workspace_id,
                ObservationNodeLink.node_id.in_(node_ids),
                Observation.workspace_id == workspace_id,
                ObservationMedia.workspace_id == workspace_id,
                MediaAsset.workspace_id == workspace_id,
                MediaAsset.status == "available",
                MediaAsset.mime_type.like("image/%"),
            )
            .order_by(
                ObservationNodeLink.node_id,
                Observation.received_at.desc(),
                Observation.id.desc(),
                ObservationMedia.position,
                MediaAsset.id,
            )
        )
    ).tuples()
    for node_id, media_id in rows:
        if media_id in seen[node_id]:
            continue
        seen[node_id].add(media_id)
        ordered[node_id].append(media_id)
    return ordered


async def _valid_stored_representatives(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    nodes: Sequence[Node],
) -> set[tuple[uuid.UUID, uuid.UUID]]:
    """Mirror node detail's stored-cover validity for every node at once."""
    candidates = {
        node.id: node.representative_media_id
        for node in nodes
        if node.representative_media_id is not None
    }
    if not candidates:
        return set()
    media_by_id = {
        media.id: media
        for media in (
            await session.scalars(
                select(MediaAsset).where(
                    MediaAsset.workspace_id == workspace_id,
                    MediaAsset.id.in_(set(candidates.values())),
                    MediaAsset.status == "available",
                    MediaAsset.mime_type.like("image/%"),
                )
            )
        ).all()
    }
    valid: set[tuple[uuid.UUID, uuid.UUID]] = set()
    original_candidates = {
        node_id: media_id
        for node_id, media_id in candidates.items()
        if media_id in media_by_id and media_by_id[media_id].original_asset_id is None
    }
    if original_candidates:
        linked = (
            await session.execute(
                select(ObservationNodeLink.node_id, ObservationMedia.media_asset_id)
                .join(
                    ObservationMedia,
                    (ObservationMedia.observation_id == ObservationNodeLink.observation_id)
                    & (ObservationMedia.workspace_id == ObservationNodeLink.workspace_id),
                )
                .where(
                    ObservationNodeLink.workspace_id == workspace_id,
                    ObservationNodeLink.node_id.in_(list(original_candidates)),
                    ObservationMedia.workspace_id == workspace_id,
                    ObservationMedia.media_asset_id.in_(list(original_candidates.values())),
                )
            )
        ).tuples()
        valid.update(
            (node_id, media_id)
            for node_id, media_id in linked
            if original_candidates.get(node_id) == media_id
        )
    derivative_candidates = {
        node_id: media_by_id[media_id]
        for node_id, media_id in candidates.items()
        if media_id in media_by_id
        and media_by_id[media_id].original_asset_id is not None
        and isinstance(media_by_id[media_id].derivation, dict)
    }
    if derivative_candidates:
        events = (
            await session.scalars(
                select(NodeLineageEvent)
                .join(
                    NodeLineageMember,
                    (NodeLineageMember.event_id == NodeLineageEvent.id)
                    & (NodeLineageMember.workspace_id == NodeLineageEvent.workspace_id),
                )
                .where(
                    NodeLineageEvent.workspace_id == workspace_id,
                    NodeLineageEvent.event_type.in_(("split", "crop")),
                    NodeLineageMember.workspace_id == workspace_id,
                    NodeLineageMember.node_id.in_(list(derivative_candidates)),
                    NodeLineageMember.role == "result",
                )
            )
        ).all()
        matched_sources: list[tuple[uuid.UUID, uuid.UUID, uuid.UUID]] = []
        for event in events:
            raw_intents = (
                event.detail.get("crop_intents") if isinstance(event.detail, dict) else None
            )
            if not isinstance(raw_intents, Mapping):
                continue
            for node_id, media in derivative_candidates.items():
                raw_intent = raw_intents.get(str(node_id))
                if not isinstance(raw_intent, Mapping):
                    continue
                try:
                    intent = parse_crop_intent(raw_intent)
                except CropIntentError:
                    continue
                if crop_intent_matches_media(media, intent):
                    matched_sources.append((event.id, node_id, intent.source_media_id))
        if matched_sources:
            exact_pairs = set(
                (
                    await session.execute(
                        select(NodeLineageMember.event_id, ObservationMedia.media_asset_id)
                        .join(
                            ObservationNodeLink,
                            (ObservationNodeLink.node_id == NodeLineageMember.node_id)
                            & (ObservationNodeLink.workspace_id == NodeLineageMember.workspace_id),
                        )
                        .join(
                            ObservationMedia,
                            (ObservationMedia.observation_id == ObservationNodeLink.observation_id)
                            & (ObservationMedia.workspace_id == ObservationNodeLink.workspace_id),
                        )
                        .where(
                            NodeLineageMember.workspace_id == workspace_id,
                            NodeLineageMember.event_id.in_(
                                {event_id for event_id, _, _ in matched_sources}
                            ),
                            NodeLineageMember.role == "source",
                            ObservationNodeLink.workspace_id == workspace_id,
                            ObservationMedia.workspace_id == workspace_id,
                        )
                        .distinct()
                    )
                ).tuples()
            )
            # A derivative represents the node only when its event stores the
            # matching crop intent and that intent's source is source evidence.
            valid.update(
                (node_id, derivative_candidates[node_id].id)
                for event_id, node_id, source_media_id in matched_sources
                if (event_id, source_media_id) in exact_pairs
            )
    return valid


async def _effective_representatives(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    nodes: Sequence[Node],
) -> dict[uuid.UUID, uuid.UUID | None]:
    """Resolve every node's effective cover without a query per node."""
    if not nodes:
        return {}
    available = await _available_images_by_node(
        session, workspace_id=workspace_id, node_ids=[node.id for node in nodes]
    )
    valid_stored = await _valid_stored_representatives(
        session, workspace_id=workspace_id, nodes=nodes
    )
    effective: dict[uuid.UUID, uuid.UUID | None] = {}
    for node in nodes:
        stored = node.representative_media_id
        if stored is not None and (node.id, stored) in valid_stored:
            effective[node.id] = stored
            continue
        ordered = ordered_photo_ids(node.photo_order_ids, available.get(node.id, []))
        effective[node.id] = ordered[0] if ordered else None
    return effective


@router.get("/tree", response_model=LocationTree)
async def location_tree(
    principal: PrincipalDependency,
    session: DatabaseSession,
    include_items: bool = False,
    include_archived: bool = False,
) -> LocationTree:
    child_counts = (
        select(Node.parent_id.label("parent_id"), func.count(Node.id).label("child_count"))
        .where(
            Node.workspace_id == principal.workspace_id,
            Node.deleted_at.is_(None),
            # A thing made of parts is not a place because of them.
            ~Node.is_part,
        )
        .group_by(Node.parent_id)
        .subquery()
    )
    query = (
        select(
            Node,
            NodeKind,
            func.coalesce(child_counts.c.child_count, 0),
            NodeCode.code,
            _DISPLAY_NAME,
        )
        .join(NodeKind, NodeKind.id == Node.kind_id)
        .outerjoin(child_counts, child_counts.c.parent_id == Node.id)
        .outerjoin(
            NodeCode,
            and_(
                NodeCode.workspace_id == Node.workspace_id,
                NodeCode.node_id == Node.id,
                NodeCode.state == "current",
            ),
        )
        .where(
            Node.workspace_id == principal.workspace_id,
            NodeKind.workspace_id == principal.workspace_id,
            Node.deleted_at.is_(None),
        )
        .order_by(Node.parent_id.nulls_first(), NodeKind.sort_order, _DISPLAY_NAME.nulls_last())
    )
    query = _with_display_name(query)
    if not include_items:
        # A place is a kind-based destination, a record that has been promoted to
        # hold items, or a record that already has live children.  The last case
        # keeps an existing hierarchy browsable after a demoted placement.
        query = query.where(
            Node.holds_items
            | NodeKind.is_structural
            | NodeKind.suggests_children
            | (func.coalesce(child_counts.c.child_count, 0) > 0)
        )
    if not include_archived:
        query = query.where(Node.archived_at.is_(None))
    rows = (await session.execute(query)).all()
    covers = await _effective_representatives(
        session,
        workspace_id=principal.workspace_id,
        nodes=[row[0] for row in rows],
    )
    nodes = [
        LocationTreeNode(
            id=node.id,
            parent_id=node.parent_id,
            name=display_name,
            kind=_kind_view(kind),
            record_state=node.record_state,
            version=node.version,
            direct_child_count=child_count,
            holds_items=node.holds_items,
            is_container=is_container(node, kind),
            code=code,
            representative_media_id=covers.get(node.id),
        )
        for node, kind, child_count, code, display_name in rows
    ]
    visible_ids = {node.id for node in nodes}
    roots = [node.id for node in nodes if node.parent_id not in visible_ids]
    return LocationTree(nodes=nodes, roots=roots)


@router.get("/unassigned", response_model=list[LocationTreeNode])
async def unassigned_nodes(
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> list[LocationTreeNode]:
    rows = (
        await session.execute(
            _with_display_name(select(Node, NodeKind, NodeCode.code, _DISPLAY_NAME))
            .join(NodeKind, NodeKind.id == Node.kind_id)
            .outerjoin(
                NodeCode,
                and_(
                    NodeCode.workspace_id == Node.workspace_id,
                    NodeCode.node_id == Node.id,
                    NodeCode.state == "current",
                ),
            )
            .where(
                Node.workspace_id == principal.workspace_id,
                NodeKind.workspace_id == principal.workspace_id,
                Node.parent_id.is_(None),
                ~NodeKind.is_structural,
                Node.deleted_at.is_(None),
                Node.archived_at.is_(None),
            )
            .order_by(Node.created_at.desc())
        )
    ).all()
    return [
        LocationTreeNode(
            id=node.id,
            parent_id=None,
            name=display_name,
            kind=_kind_view(kind),
            record_state=node.record_state,
            version=node.version,
            direct_child_count=0,
            holds_items=node.holds_items,
            is_container=is_container(node, kind),
            code=code,
        )
        for node, kind, code, display_name in rows
    ]
