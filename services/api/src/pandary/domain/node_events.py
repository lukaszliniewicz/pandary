"""Change, audit and projection events for one catalogue node.

The ``api`` layer passes a request principal; the command layer passes the ids it
already resolved.  Both reach the same writer so a node change always produces the
same change event, audit row and projection request.
"""

from __future__ import annotations

import uuid
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import AuditEvent, ChangeEvent, Node
from pandary.domain.operations import enqueue_outbox


def record_node_change(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actor_account_id: uuid.UUID,
    device_id: uuid.UUID | None,
    node: Node,
    operation: str,
    operation_id: uuid.UUID,
    changed_fields: dict[str, object],
    now: datetime,
) -> None:
    """Record one node change without committing or projecting it."""

    session.add(
        ChangeEvent(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            entity_type="node",
            entity_id=node.id,
            operation=operation,
            entity_version=node.version,
            changed_fields=changed_fields,
            operation_id=operation_id,
        )
    )
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            actor_account_id=actor_account_id,
            device_id=device_id,
            action=f"node.{operation}",
            subject_type="node",
            subject_id=node.id,
            operation_id=operation_id,
            detail=changed_fields,
            occurred_at=now,
        )
    )
    enqueue_outbox(
        session,
        workspace_id=workspace_id,
        event_key=f"node:{node.id}:project:{node.version}",
        topic="catalogue.project",
        aggregate_type="node",
        aggregate_id=node.id,
        payload={"node_id": str(node.id), "source_version": node.version},
        priority=20,
    )


__all__ = ["record_node_change"]


def enqueue_subtree_reprojection(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node: Node,
) -> None:
    """Ask the worker to rebuild this record and every descendant projection."""

    enqueue_outbox(
        session,
        workspace_id=workspace_id,
        event_key=f"node:{node.id}:project-subtree:{node.version}",
        topic="catalogue.project_subtree",
        aggregate_type="node",
        aggregate_id=node.id,
        payload={"root_node_id": str(node.id)},
        priority=21,
    )
