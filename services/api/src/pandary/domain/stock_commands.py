"""Using things up and buying more, as a change to the count rather than a new count."""

from __future__ import annotations

import uuid
from collections.abc import Collection

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import AttributeDefinition, Node, NodeAttributeValue
from pandary.domain.commands import CommandContext, CommandOutcome
from pandary.domain.node_commands import clear_property, set_property
from pandary.domain.stock import MAX_QUANTITY, QUANTITY_KEY, TO_BUY_KEY

COUNT_IS_A_SUGGESTION = (
    "Its quantity is only a suggestion; set quantity first, or move the record itself"
)


async def change_quantity(ctx: CommandContext, node: Node, *, by: int) -> CommandOutcome:
    """Add or take a number of units.

    Saying how many went or came, and not how many are left, lets changes made at the
    same time or on a phone without a connection add up. A record without a confirmed
    count is one thing. The count stops at 0, and what is added counts towards the
    number still to buy.
    """
    counted = await _confirmed_number(ctx, node, QUANTITY_KEY)
    before = 1 if counted is None else counted[1]
    after = max(0, min(MAX_QUANTITY, before + by))
    if after == before:
        return CommandOutcome(
            False, "No change: there is none left" if by < 0 else "No change: the count is full"
        )
    outcome = await set_property(ctx, node, key=QUANTITY_KEY, value=after)
    to_buy = await _confirmed_number(ctx, node, TO_BUY_KEY) if by > 0 else None
    if to_buy is not None:
        definition, wanted = to_buy
        if wanted > by and definition.retired_at is None:
            await set_property(ctx, node, key=TO_BUY_KEY, value=wanted - by)
        else:
            await clear_property(ctx, node, key=TO_BUY_KEY, definition=definition)
    return CommandOutcome(
        True,
        f"Quantity {before} → {after}",
        replaced_suggestion=outcome.replaced_suggestion,
    )


async def confirmed_quantity(ctx: CommandContext, node: Node) -> int | None:
    """How many there are, or None when nobody has confirmed a count."""

    counted = await _confirmed_number(ctx, node, QUANTITY_KEY)
    return None if counted is None else int(counted[1])


async def confirmed_quantities(
    session: AsyncSession, *, workspace_id: uuid.UUID, node_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """The confirmed counts of several records. One that nobody counted is left out."""

    rows = await session.execute(
        select(NodeAttributeValue.node_id, NodeAttributeValue.numeric_value)
        .join(
            AttributeDefinition,
            AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
        )
        .where(
            NodeAttributeValue.workspace_id == workspace_id,
            NodeAttributeValue.node_id.in_(node_ids),
            NodeAttributeValue.is_current,
            NodeAttributeValue.review_state.in_(("accepted", "edited")),
            AttributeDefinition.stable_key == QUANTITY_KEY,
            AttributeDefinition.value_type == "number",
        )
        .order_by(NodeAttributeValue.created_at, NodeAttributeValue.id)
    )
    return {node_id: int(count) for node_id, count in rows if count is not None}


async def suggested_counts(
    session: AsyncSession, *, workspace_id: uuid.UUID, node_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, int]:
    """The counts that a model guessed and nobody has looked at."""

    rows = await session.execute(
        select(NodeAttributeValue.node_id, NodeAttributeValue.numeric_value)
        .join(
            AttributeDefinition,
            AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
        )
        .where(
            NodeAttributeValue.workspace_id == workspace_id,
            NodeAttributeValue.node_id.in_(node_ids),
            NodeAttributeValue.is_current,
            NodeAttributeValue.review_state == "proposed",
            AttributeDefinition.stable_key == QUANTITY_KEY,
        )
        .order_by(NodeAttributeValue.numeric_value)
    )
    return {node_id: int(count or 0) for node_id, count in rows}


async def _confirmed_number(
    ctx: CommandContext, node: Node, key: str
) -> tuple[AttributeDefinition, int | float] | None:
    row = (
        await ctx.session.execute(
            select(AttributeDefinition, NodeAttributeValue.value)
            .select_from(NodeAttributeValue)
            .join(
                AttributeDefinition,
                AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
            )
            .where(
                NodeAttributeValue.workspace_id == ctx.workspace_id,
                NodeAttributeValue.node_id == node.id,
                NodeAttributeValue.is_current,
                NodeAttributeValue.review_state.in_(("accepted", "edited")),
                AttributeDefinition.stable_key == key,
                AttributeDefinition.value_type == "number",
            )
            .order_by(NodeAttributeValue.created_at.desc(), NodeAttributeValue.id.desc())
            .limit(1)
        )
    ).first()
    if row is None or isinstance(row[1], bool) or not isinstance(row[1], int | float):
        return None
    return row[0], row[1]


__all__ = [
    "COUNT_IS_A_SUGGESTION",
    "change_quantity",
    "confirmed_quantities",
    "confirmed_quantity",
    "suggested_counts",
]
