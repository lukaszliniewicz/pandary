"""The title and description people see for a record, shared by commands, review
and processing.

Kept apart from the command module so processing can use it without importing
the API layer that command side effects reach into.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import dataclass

from sqlalchemy import and_, select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import CatalogueDocument, Node, NodeBookBinding, NodeFieldValue


@dataclass(frozen=True, slots=True)
class DisplayTitle:
    """A record's visible title and whether it is still an unreviewed suggestion."""

    title: str | None
    suggested: bool = False


@dataclass(frozen=True, slots=True)
class DisplayDescription:
    """A record's visible description and whether it is still an unreviewed suggestion."""

    text: str | None
    suggested: bool = False


async def resolve_display_titles(
    session: AsyncSession, workspace_id: uuid.UUID, nodes: Sequence[Node]
) -> dict[uuid.UUID, DisplayTitle]:
    """The title people see, in the projection's order of preference.

    The current title field wins, including an unreviewed proposal, exactly as the
    catalogue projection shows it. Otherwise the last projected title (which covers
    book titles, a suggestion while the book binding is only proposed), then the
    record's own name.
    """

    if not nodes:
        return {}
    node_ids = [node.id for node in nodes]
    titles: dict[uuid.UUID, DisplayTitle] = {
        node.id: DisplayTitle(node.provisional_name) for node in nodes
    }
    projected = await session.execute(
        select(
            CatalogueDocument.node_id,
            CatalogueDocument.title,
            NodeBookBinding.review_state,
        )
        .outerjoin(
            NodeBookBinding,
            and_(
                NodeBookBinding.workspace_id == CatalogueDocument.workspace_id,
                NodeBookBinding.node_id == CatalogueDocument.node_id,
                NodeBookBinding.is_current,
                NodeBookBinding.review_state.not_in(["rejected", "superseded"]),
            ),
        )
        .where(
            CatalogueDocument.workspace_id == workspace_id,
            CatalogueDocument.node_id.in_(node_ids),
        )
    )
    own_names = {node.id: (node.provisional_name or "").strip() for node in nodes}
    for node_id, title, binding_state in projected:
        if isinstance(title, str) and title.strip():
            # A proposed book binding names the record before anyone accepts it.
            suggested = binding_state == "proposed" and title.strip() != own_names.get(node_id)
            titles[node_id] = DisplayTitle(title, suggested=suggested)
    fields = await session.execute(
        select(NodeFieldValue.node_id, NodeFieldValue.value, NodeFieldValue.review_state)
        .where(
            NodeFieldValue.workspace_id == workspace_id,
            NodeFieldValue.node_id.in_(node_ids),
            NodeFieldValue.field_key == "title",
            NodeFieldValue.is_current,
            NodeFieldValue.review_state.not_in(["rejected", "superseded"]),
        )
        .order_by(NodeFieldValue.created_at)
    )
    for node_id, value, review_state in fields:
        if isinstance(value, str) and value.strip():
            titles[node_id] = DisplayTitle(value, suggested=review_state == "proposed")
    return titles


async def resolve_display_descriptions(
    session: AsyncSession, workspace_id: uuid.UUID, nodes: Sequence[Node]
) -> dict[uuid.UUID, DisplayDescription]:
    """The description people see, as the catalogue projection shows it.

    The current description field wins, including an unreviewed proposal, so a
    processed record does not look empty before anyone reviews it. Otherwise the
    record's own description.
    """

    if not nodes:
        return {}
    descriptions = {node.id: DisplayDescription(node.description) for node in nodes}
    own = {node.id: (node.description or "").strip() for node in nodes}
    fields = await session.execute(
        select(NodeFieldValue.node_id, NodeFieldValue.value, NodeFieldValue.review_state)
        .where(
            NodeFieldValue.workspace_id == workspace_id,
            NodeFieldValue.node_id.in_([node.id for node in nodes]),
            NodeFieldValue.field_key == "description",
            NodeFieldValue.is_current,
            NodeFieldValue.review_state.not_in(["rejected", "superseded"]),
        )
        .order_by(NodeFieldValue.created_at)
    )
    for node_id, value, review_state in fields:
        if isinstance(value, str) and value.strip():
            descriptions[node_id] = DisplayDescription(
                value,
                suggested=review_state == "proposed" and value.strip() != own.get(node_id),
            )
    return descriptions
