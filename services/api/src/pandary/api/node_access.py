import uuid

from fastapi import HTTPException, status
from sqlalchemy import select

from pandary.api.conflicts import assert_expected_version
from pandary.db.models import Node
from pandary.dependencies import DatabaseSession


async def load_node(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> Node:
    query = select(Node).where(Node.id == node_id, Node.workspace_id == workspace_id)
    if for_update:
        query = query.with_for_update()
    node = await session.scalar(query)
    if node is None or node.deleted_at is not None or node.purged_at is not None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    return node


def assert_node_version(node: Node, expected_version: int) -> None:
    assert_expected_version(current_version=node.version, expected_version=expected_version)
