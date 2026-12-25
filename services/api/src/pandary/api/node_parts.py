"""What a thing is made of, now and before."""

from __future__ import annotations

import uuid
from datetime import datetime

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel
from sqlalchemy import func, select

from pandary.api.locations import _effective_representatives
from pandary.db.models import Node, NodeKind
from pandary.dependencies import DatabaseSession, PrincipalDependency
from pandary.domain.display_titles import resolve_display_titles
from pandary.domain.parts import LeftAs, fittings_in, kept_before
from pandary.domain.record_codes import current_codes

router = APIRouter(prefix="/nodes", tags=["nodes"])


class PartPlace(BaseModel):
    id: uuid.UUID
    title: str | None


class Part(BaseModel):
    id: uuid.UUID
    title: str | None
    kind_key: str
    code: str | None
    version: int
    representative_media_id: uuid.UUID | None
    part_count: int
    fitted_at: datetime | None


class FittedPart(Part):
    #: Where it was kept before, which is where it goes when it is taken out.
    kept_before: PartPlace | None


class EarlierPart(Part):
    left_at: datetime | None
    left_as: LeftAs | None
    #: Where it is now, unless it is gone.
    now_in: PartPlace | None
    archived: bool


class NodeParts(BaseModel):
    parts: list[FittedPart]
    earlier: list[EarlierPart]


@router.get("/{node_id}/parts", response_model=NodeParts)
async def node_parts(
    node_id: uuid.UUID, principal: PrincipalDependency, session: DatabaseSession
) -> NodeParts:
    workspace_id = principal.workspace_id
    whole = await session.scalar(
        select(Node.id).where(
            Node.workspace_id == workspace_id, Node.id == node_id, Node.deleted_at.is_(None)
        )
    )
    if whole is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Record not found")
    fittings = await fittings_in(session, workspace_id=workspace_id, whole_id=node_id)
    rows = (
        await session.execute(
            select(Node, NodeKind.stable_key)
            .join(
                NodeKind,
                (NodeKind.id == Node.kind_id) & (NodeKind.workspace_id == Node.workspace_id),
            )
            .where(
                Node.workspace_id == workspace_id,
                Node.deleted_at.is_(None),
                # An import could bring a part without a place history.
                Node.id.in_(fittings) | ((Node.parent_id == node_id) & Node.is_part),
            )
        )
    ).all()
    nodes = [row[0] for row in rows]
    fitted = [
        node
        for node in nodes
        if node.is_part and node.parent_id == node_id and node.archived_at is None
    ]
    before = await kept_before(
        session, workspace_id=workspace_id, node_ids=[node.id for node in fitted]
    )
    place_ids = set(before.values()) | {node.parent_id for node in nodes if node.parent_id}
    places = list(
        await session.scalars(
            select(Node).where(Node.workspace_id == workspace_id, Node.id.in_(place_ids))
        )
    )
    titles = await resolve_display_titles(session, workspace_id, [*nodes, *places])
    codes = await current_codes(session, workspace_id, [node.id for node in nodes])
    covers = await _effective_representatives(session, workspace_id=workspace_id, nodes=nodes)
    counts = await part_counts(session, workspace_id, [node.id for node in nodes])
    kind_keys = {node.id: kind_key for node, kind_key in rows}

    def title_of(record_id: uuid.UUID) -> str | None:
        display = titles.get(record_id)
        return display.title if display is not None else None

    def place(record_id: uuid.UUID | None) -> PartPlace | None:
        return PartPlace(id=record_id, title=title_of(record_id)) if record_id else None

    def shared(node: Node) -> dict[str, object]:
        fitting = fittings.get(node.id)
        return {
            "id": node.id,
            "title": title_of(node.id),
            "kind_key": kind_keys[node.id],
            "code": codes.get(node.id),
            "version": node.version,
            "representative_media_id": covers.get(node.id),
            "part_count": counts.get(node.id, 0),
            "fitted_at": fitting.fitted_at if fitting is not None else None,
        }

    fitted_ids = {node.id for node in fitted}
    parts = [
        FittedPart.model_validate({**shared(node), "kept_before": place(before.get(node.id))})
        for node in fitted
    ]
    earlier = [
        EarlierPart.model_validate(
            {
                **shared(node),
                "left_at": _left_at(node, node_id, fittings[node.id].left_at),
                "left_as": node.left_as,
                "now_in": place(node.parent_id if node.parent_id != node_id else None),
                "archived": node.archived_at is not None,
            }
        )
        for node in nodes
        if node.id not in fitted_ids and node.id in fittings
    ]
    parts.sort(key=lambda part: ((part.title or "").casefold(), str(part.id)))
    earlier.sort(key=lambda part: part.left_at.timestamp() if part.left_at else 0, reverse=True)
    return NodeParts(parts=parts, earlier=earlier)


def _left_at(node: Node, whole_id: uuid.UUID, moved_at: datetime | None) -> datetime | None:
    """A worn out part never moved: it stopped being one when it was archived."""

    return moved_at or (node.archived_at if node.parent_id == whole_id else None)


async def part_counts(
    session: DatabaseSession, workspace_id: uuid.UUID, node_ids: list[uuid.UUID]
) -> dict[uuid.UUID, int]:
    if not node_ids:
        return {}
    rows = await session.execute(
        select(Node.parent_id, func.count(Node.id))
        .where(
            Node.workspace_id == workspace_id,
            Node.parent_id.in_(node_ids),
            Node.is_part,
            Node.archived_at.is_(None),
            Node.deleted_at.is_(None),
        )
        .group_by(Node.parent_id)
    )
    return {parent_id: count for parent_id, count in rows if parent_id is not None}
