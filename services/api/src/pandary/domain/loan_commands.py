"""Lending a record and getting it back, over the properties a loan is spread across."""

from __future__ import annotations

from datetime import date

from sqlalchemy import and_, or_, select

from pandary.db.models import AttributeDefinition, Node, NodeAttributeValue
from pandary.domain.commands import CommandContext, CommandError, CommandOutcome
from pandary.domain.loans import (
    DUE_BACK_KEY,
    LENT_ON_KEY,
    LENT_TO_KEY,
    LOAN_PROPERTY_DEFINITIONS,
)
from pandary.domain.node_commands import clear_property, set_property

# A workspace may have used one of the keys for something else before loans existed. That
# property is left alone.
IS_LOAN_PROPERTY = or_(
    *(
        and_(
            AttributeDefinition.stable_key == item.stable_key,
            AttributeDefinition.value_type == item.value_type,
        )
        for item in LOAN_PROPERTY_DEFINITIONS
    )
)


async def lend(
    ctx: CommandContext,
    node: Node,
    *,
    lent_to: str,
    lent_on: date | None,
    due_back: date | None,
) -> CommandOutcome:
    """Record one loan, leaving nothing behind of the one before.

    A date that is not given is cleared. The day it was lent is dropped without a word
    when the workspace retired that property; a return date is not, because someone
    counts on being reminded.
    """
    if lent_on is not None and due_back is not None and due_back < lent_on:
        raise CommandError(422, "The return date is before the day it was lent")
    definitions = await _loan_definitions(ctx)
    needed = {LENT_TO_KEY} if due_back is None else {LENT_TO_KEY, DUE_BACK_KEY}
    if missing := needed - definitions.keys():
        raise CommandError(
            422, f"This workspace has no {' or '.join(sorted(missing))} property for loans"
        )
    borrower = await set_property(ctx, node, key=LENT_TO_KEY, value=lent_to)
    changed = borrower.changed
    for key, day in ((LENT_ON_KEY, lent_on), (DUE_BACK_KEY, due_back)):
        definition = definitions.get(key)
        if definition is None:
            continue
        if day is None:
            outcome = await clear_property(ctx, node, key=key, definition=definition)
        else:
            try:
                outcome = await set_property(ctx, node, key=key, value=day.isoformat())
            except CommandError:
                if key != LENT_ON_KEY:
                    raise
                outcome = await clear_property(ctx, node, key=key, definition=definition)
        changed = changed or outcome.changed
    return CommandOutcome(
        changed,
        f"Lent to {lent_to}" if changed else f"No change: already lent to {lent_to}",
        replaced_confirmed=borrower.replaced_confirmed,
        replaced_suggestion=borrower.replaced_suggestion,
    )


async def return_loan(ctx: CommandContext, node: Node) -> CommandOutcome:
    """Clear the whole loan, also where a property was retired since."""
    outcomes = [
        await clear_property(ctx, node, key=key, definition=definition)
        for key, definition in (await _loan_definitions(ctx)).items()
    ]
    if not any(outcome.changed for outcome in outcomes):
        return CommandOutcome(False, "No change: the record is not lent out")
    return CommandOutcome(True, "Returned")


async def refuse_half_a_loan(
    ctx: CommandContext,
    node: Node,
    *,
    key: str,
    value: object = None,
    only_if_empty: bool = False,
) -> None:
    """Keep one property's own edit from giving a borrower somebody else's dates.

    `value` is what "Lent to" is about to become; None clears it. With `only_if_empty` a
    name that is there stays, so there is nothing to refuse.
    """
    if key != LENT_TO_KEY:
        return
    rows = await ctx.session.execute(
        select(AttributeDefinition.stable_key, NodeAttributeValue.value)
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
            IS_LOAN_PROPERTY,
        )
    )
    loan = dict(rows.tuples().all())
    if only_if_empty and LENT_TO_KEY in loan:
        return
    if loan.keys() - {LENT_TO_KEY} and loan.get(LENT_TO_KEY) != value:
        raise CommandError(
            422,
            "Who has it and the dates are one loan. Use lend to change who has it, "
            "or return when it is back",
        )


async def _loan_definitions(ctx: CommandContext) -> dict[str, AttributeDefinition]:
    """The newest definition of each loan property, retired ones included."""
    definitions = await ctx.session.scalars(
        select(AttributeDefinition)
        .where(AttributeDefinition.workspace_id == ctx.workspace_id, IS_LOAN_PROPERTY)
        .order_by(AttributeDefinition.revision)
    )
    return {definition.stable_key: definition for definition in definitions}


__all__ = ["IS_LOAN_PROPERTY", "lend", "refuse_half_a_loan", "return_loan"]
