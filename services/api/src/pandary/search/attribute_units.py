"""Workspace-scoped attribute units for visible catalogue results."""

from __future__ import annotations

import uuid
from collections.abc import Collection

from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models.catalogue import AttributeDefinition, NodeAttributeValue


async def catalogue_attribute_units(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: Collection[uuid.UUID],
) -> dict[uuid.UUID, dict[str, str]]:
    """Return explicit units for current, visible attribute values on selected nodes."""
    selected_node_ids = set(node_ids)
    if not selected_node_ids:
        return {}

    rows = (
        await session.execute(
            select(
                NodeAttributeValue.node_id,
                AttributeDefinition.stable_key,
                NodeAttributeValue.unit,
            )
            .join(
                AttributeDefinition,
                (AttributeDefinition.workspace_id == NodeAttributeValue.workspace_id)
                & (AttributeDefinition.id == NodeAttributeValue.attribute_definition_id),
            )
            .where(
                NodeAttributeValue.workspace_id == workspace_id,
                AttributeDefinition.workspace_id == workspace_id,
                NodeAttributeValue.node_id.in_(selected_node_ids),
                NodeAttributeValue.is_current,
                NodeAttributeValue.review_state.not_in(("rejected", "superseded")),
                NodeAttributeValue.unit.is_not(None),
                func.btrim(NodeAttributeValue.unit) != "",
            )
        )
    ).tuples()

    units_by_node: dict[uuid.UUID, dict[str, str]] = {}
    for node_id, stable_key, unit in rows:
        if isinstance(unit, str) and unit.strip():
            units_by_node.setdefault(node_id, {})[stable_key] = unit
    return units_by_node
