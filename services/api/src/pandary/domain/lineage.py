"""What a split, merge or crop event may still show once some of its records are deleted."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from typing import Any


def visible_lineage_detail(
    detail: dict[str, Any],
    *,
    deleted_ids: Collection[uuid.UUID],
    target_id: uuid.UUID | None,
) -> dict[str, Any]:
    """Leave out the values that a merge event quotes from records deleted since.

    The event itself stays complete at rest, so restoring a record brings them back.
    """

    if not deleted_ids:
        return detail
    visible = dict(detail)
    target_deleted = target_id in deleted_ids
    if target_deleted:
        visible.pop("merged_quantity", None)
    if "conflicts" in detail:
        deleted = {str(node_id) for node_id in deleted_ids}
        conflicts: list[dict[str, Any]] = []
        for conflict in detail["conflicts"]:
            sources = [item for item in conflict["sources"] if item.get("node_id") not in deleted]
            if sources:
                target = None if target_deleted else conflict["target"]
                conflicts.append({**conflict, "sources": sources, "target": target})
        visible["conflicts"] = conflicts
    return visible
