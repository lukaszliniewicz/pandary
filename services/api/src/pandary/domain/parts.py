"""Things made of other things.

A part is a record that is fitted in the record it is inside.  It keeps its own
identity, and its place is the thing it is part of, so there is one answer to where
it is.  The place history remembers which moves were a fitting.
"""

from __future__ import annotations

import uuid
from collections.abc import Collection, Sequence
from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import ARRAY, Uuid, any_, bindparam, cast, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import Node
from pandary.db.models.catalogue import LeftAs


@dataclass(frozen=True, slots=True)
class Fitting:
    """The time one record spent as a part of another."""

    node_id: uuid.UUID
    fitted_at: datetime
    #: None while it is still fitted.
    left_at: datetime | None


async def fitted_within(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: Collection[uuid.UUID],
    archived_at: datetime | None = None,
    lock: bool = False,
) -> list[Node]:
    """The parts of the given records, and the parts of those parts.

    By default the ones still in use.  With ``archived_at`` the ones archived at that
    very moment, which is how the parts that went with a thing are told from the
    ones that wore out before.
    """

    state = Node.archived_at.is_(None) if archived_at is None else Node.archived_at == archived_at
    found: dict[uuid.UUID, Node] = {}
    above = set(node_ids)
    while above:
        query = (
            select(Node)
            .where(
                Node.workspace_id == workspace_id,
                Node.parent_id == any_(cast(sorted(above), ARRAY(Uuid))),
                Node.is_part,
                Node.deleted_at.is_(None),
                state,
            )
            .order_by(Node.id)
        )
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        level = [node for node in await session.scalars(query) if node.id not in found]
        found.update((node.id, node) for node in level)
        above = {node.id for node in level}
    return [found[node_id] for node_id in sorted(found)]


_FITTINGS = text("""
SELECT DISTINCT ON (event.node_id) event.node_id, event.occurred_at AS fitted_at, event.left_at
FROM (
    SELECT node_id, new_parent_id, as_part, occurred_at, node_version,
           lead(occurred_at) OVER (PARTITION BY node_id ORDER BY node_version) AS left_at
    FROM containment_events
    WHERE workspace_id = :workspace_id
      AND node_id IN (
          SELECT node_id FROM containment_events
          WHERE workspace_id = :workspace_id AND new_parent_id = :whole_id AND as_part
      )
) AS event
WHERE event.new_parent_id = :whole_id AND event.as_part
ORDER BY event.node_id, event.node_version DESC
""")


async def lock_with_parts(
    session: AsyncSession, *, workspace_id: uuid.UUID, node_id: uuid.UUID
) -> None:
    """Lock a record together with the parts it takes along, in the order of a batch.

    Taking the thing first and its parts afterwards can deadlock with a batch or a
    move, which lock by identifier.
    """

    # Only the time is read here.  The record itself is loaded once it is locked.
    archived_at = await session.scalar(
        select(Node.archived_at).where(Node.workspace_id == workspace_id, Node.id == node_id)
    )
    parts = await fitted_within(
        session, workspace_id=workspace_id, node_ids=[node_id], archived_at=archived_at
    )
    if not parts:
        return
    await session.execute(
        select(Node.id)
        .where(
            Node.workspace_id == workspace_id,
            Node.id == any_(cast([node_id, *(part.id for part in parts)], ARRAY(Uuid))),
        )
        .order_by(Node.id)
        .with_for_update()
    )


async def fittings_in(
    session: AsyncSession, *, workspace_id: uuid.UUID, whole_id: uuid.UUID
) -> dict[uuid.UUID, Fitting]:
    """Everything that is or was a part of the record, with its latest time there."""

    rows = await session.execute(_FITTINGS, {"workspace_id": workspace_id, "whole_id": whole_id})
    return {row.node_id: Fitting(row.node_id, row.fitted_at, row.left_at) for row in rows}


_KEPT_BEFORE = text("""
SELECT DISTINCT ON (event.node_id) event.node_id, event.new_parent_id
FROM containment_events AS event
JOIN nodes AS place ON place.workspace_id = event.workspace_id AND place.id = event.new_parent_id
JOIN node_kinds AS kind ON kind.workspace_id = place.workspace_id AND kind.id = place.kind_id
WHERE event.workspace_id = :workspace_id
  AND event.node_id = ANY(:node_ids)
  AND NOT event.as_part
  -- The drawer of a printer is a place too, also for what is fitted in that printer.
  AND (place.holds_items OR kind.suggests_children OR kind.is_structural)
  AND place.deleted_at IS NULL
  AND place.archived_at IS NULL
ORDER BY event.node_id, event.node_version DESC
""").bindparams(bindparam("node_ids", type_=ARRAY(Uuid)))


async def kept_before(
    session: AsyncSession, *, workspace_id: uuid.UUID, node_ids: Sequence[uuid.UUID]
) -> dict[uuid.UUID, uuid.UUID]:
    """Where each part was kept before it was fitted, if that is still a place."""

    if not node_ids:
        return {}
    rows = await session.execute(
        _KEPT_BEFORE, {"workspace_id": workspace_id, "node_ids": list(node_ids)}
    )
    return {row.node_id: row.new_parent_id for row in rows}


__all__ = [
    "Fitting",
    "LeftAs",
    "fitted_within",
    "fittings_in",
    "kept_before",
    "lock_with_parts",
]
