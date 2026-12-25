"""Requests: a capture that asks for something, which an assistant then prepares."""

from __future__ import annotations

import uuid

from sqlalchemy import ColumnElement, func, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute

from pandary.db.models import CatalogueRequest, Node, Observation


def make_request(observation: Observation, *, node_id: uuid.UUID) -> CatalogueRequest:
    """The words are the observation's; this only says that they ask for something."""

    if observation.actor_account_id is None:
        raise ValueError("A request needs somebody who asked")
    return CatalogueRequest(
        id=uuid.uuid7(),
        workspace_id=observation.workspace_id,
        node_id=node_id,
        observation_id=observation.id,
        asked_by_account_id=observation.actor_account_id,
        state="waiting",
        version=1,
    )


def has_open_request(
    workspace_id: uuid.UUID, node_id: InstrumentedAttribute[uuid.UUID]
) -> ColumnElement[bool]:
    """Whether a record waits for an assistant, and so not for ordinary processing."""

    return (
        select(CatalogueRequest.id)
        .where(
            CatalogueRequest.workspace_id == workspace_id,
            CatalogueRequest.node_id == node_id,
            CatalogueRequest.state != "done",
        )
        .exists()
    )


async def ready_requests(session: AsyncSession, workspace_id: uuid.UUID) -> int:
    """How many plans wait for a yes."""

    count = await session.scalar(
        select(func.count(CatalogueRequest.id))
        .join(
            Node,
            (Node.workspace_id == CatalogueRequest.workspace_id)
            & (Node.id == CatalogueRequest.node_id),
        )
        .where(
            CatalogueRequest.workspace_id == workspace_id,
            CatalogueRequest.state == "ready",
            Node.archived_at.is_(None),
            Node.deleted_at.is_(None),
        )
    )
    return int(count or 0)


__all__ = ["has_open_request", "make_request", "ready_requests"]
