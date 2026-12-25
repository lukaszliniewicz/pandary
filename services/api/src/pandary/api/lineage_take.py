"""Take some of a counted lot, such as one nozzle out of ten.

A split replaces the lot by its results.  Here the lot stays what it is, with its
code and history, and only counts fewer.  The new record starts with what is known
about the lot and shares its photos, so it is stored as a split whose source lives on.
"""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from decimal import Decimal

from sqlalchemy import select

from pandary.api.lineage_facts import (
    _definitions,
    _inherit_source_facts,
    _snapshot,
)
from pandary.api.lineage_media import ordered_available_image_ids
from pandary.db.models import (
    ContainmentEvent,
    MediaAsset,
    Node,
    NodeAttributeValue,
    NodeKind,
    NodeLineageEvent,
    NodeLineageMember,
    ObservationNodeLink,
)
from pandary.domain.commands import CommandContext, CommandError, CommandOutcome
from pandary.domain.loans import LOAN_PROPERTY_KEYS
from pandary.domain.node_commands import display_title, live_child_count, move
from pandary.domain.node_events import record_node_change
from pandary.domain.stock import QUANTITY_KEY
from pandary.domain.stock_commands import (
    COUNT_IS_A_SUGGESTION,
    change_quantity,
    confirmed_quantity,
    suggested_counts,
)
from pandary.domain.value_totals import MONEY_KEYS
from pandary.media.derivatives import (
    CropIntentError,
    crop_intent_matches_media,
    parse_crop_intent,
)

#: What was said about all of the lot, or about who has it, stays with the lot.
_STAYS_WITH_THE_LOT = frozenset(LOAN_PROPERTY_KEYS) | frozenset(MONEY_KEYS)


async def take_from_lot(
    ctx: CommandContext,
    lot: Node,
    *,
    count: int,
    node_id: uuid.UUID | None,
    destination: Node | None,
    as_part: bool,
) -> tuple[Node, CommandOutcome]:
    if lot.archived_at is not None:
        raise CommandError(409, "The record is archived")
    if await live_child_count(ctx, lot.id):
        raise CommandError(409, "Something that holds other records cannot be taken from")
    counted = await confirmed_quantity(ctx, lot)
    if counted is None and await suggested_counts(
        ctx.session, workspace_id=ctx.workspace_id, node_ids=[lot.id]
    ):
        raise CommandError(409, COUNT_IS_A_SUGGESTION)
    if counted is not None and counted <= count:
        raise CommandError(
            409,
            "There is none left to take"
            if counted == 0
            else "That is all of it; move the record itself instead",
        )
    kind = await ctx.session.get(NodeKind, lot.kind_id)
    if kind is None:
        raise CommandError(422, "The record's place type no longer exists")
    target_id = node_id or uuid.uuid7()
    if await ctx.session.scalar(select(Node.id).where(Node.id == target_id)) is not None:
        raise CommandError(409, f"A record with id {target_id} already exists")

    title = await display_title(ctx, lot)
    snapshot = _snapshot(lot, kind.stable_key, counted)
    photo_ids = await ordered_available_image_ids(
        ctx.session, workspace_id=ctx.workspace_id, node_id=lot.id
    )
    crop_intent = await _crop_behind_cover(ctx, lot)
    detail: dict[str, object] = {
        "taken": count,
        "inherit_source_facts": True,
        "proposal_id": None,
        "note": None,
        "result_media_asset_ids": (
            {str(target_id): [str(photo_id) for photo_id in photo_ids]} if photo_ids else {}
        ),
        "crop_intents": {str(target_id): dict(crop_intent)} if crop_intent else {},
        "crop_apply_conditions": (
            {
                str(target_id): {
                    "expected_result_version": 1,
                    "expected_representative_media_id": None,
                }
            }
            if crop_intent
            else {}
        ),
    }
    event = NodeLineageEvent(
        id=uuid.uuid7(),
        workspace_id=ctx.workspace_id,
        operation_id=ctx.operation_id,
        event_type="split",
        actor_account_id=ctx.actor_account_id,
        device_id=ctx.device_id,
        occurred_at=ctx.now,
        detail=detail,
    )
    taken = Node(
        id=target_id,
        workspace_id=ctx.workspace_id,
        parent_id=lot.parent_id,
        is_part=lot.is_part,
        kind_id=lot.kind_id,
        created_by_account_id=ctx.actor_account_id,
        provisional_name=lot.provisional_name,
        description=lot.description,
        properties=dict(lot.properties),
        representative_media_id=lot.representative_media_id,
        representative_media_source=lot.representative_media_source,
        photo_order_ids=list(lot.photo_order_ids),
        record_state="ready",
        version=1,
    )
    ctx.session.add_all([event, taken])
    await ctx.session.flush()
    evidence = await ctx.session.scalars(
        select(ObservationNodeLink.observation_id).where(
            ObservationNodeLink.workspace_id == ctx.workspace_id,
            ObservationNodeLink.node_id == lot.id,
        )
    )
    ctx.session.add_all(
        ObservationNodeLink(
            workspace_id=ctx.workspace_id,
            observation_id=observation_id,
            node_id=taken.id,
            role="split",
            source_kind="lineage",
            lineage_event_id=event.id,
            created_at=ctx.now,
        )
        for observation_id in set(evidence)
    )
    await _inherit_source_facts(
        ctx.session,
        workspace_id=ctx.workspace_id,
        source_node_id=lot.id,
        result_node_id=taken.id,
        inherit_stock=False,
        excluded_field_keys=set(),
        excluded_property_keys=_STAYS_WITH_THE_LOT,
    )
    quantity = (await _definitions(ctx.session, ctx.workspace_id)).get(QUANTITY_KEY)
    if quantity is not None:
        ctx.session.add(
            NodeAttributeValue(
                id=uuid.uuid7(),
                workspace_id=ctx.workspace_id,
                node_id=taken.id,
                attribute_definition_id=quantity.id,
                value=count,
                normalized_text=str(count),
                numeric_value=Decimal(count),
                source_kind="user",
                confidence=None,
                review_state="accepted",
                is_current=True,
            )
        )
    if counted is not None:
        await change_quantity(ctx, lot, by=-count)
    ctx.session.add_all(
        [
            NodeLineageMember(
                workspace_id=ctx.workspace_id,
                event_id=event.id,
                node_id=lot.id,
                role="source",
                position=0,
                snapshot=snapshot,
            ),
            NodeLineageMember(
                workspace_id=ctx.workspace_id,
                event_id=event.id,
                node_id=taken.id,
                role="result",
                position=0,
                snapshot=_snapshot(taken, kind.stable_key, count),
            ),
            ContainmentEvent(
                id=uuid.uuid7(),
                workspace_id=ctx.workspace_id,
                node_id=taken.id,
                previous_parent_id=None,
                new_parent_id=taken.parent_id,
                actor_account_id=ctx.actor_account_id,
                device_id=ctx.device_id,
                operation_id=uuid.uuid5(ctx.operation_id, "taken"),
                node_version=taken.version,
                occurred_at=ctx.now,
                as_part=taken.is_part,
                reason="taken from a lot",
            ),
        ]
    )
    record_node_change(
        ctx.session,
        workspace_id=ctx.workspace_id,
        actor_account_id=ctx.actor_account_id,
        device_id=ctx.device_id,
        node=taken,
        operation="created",
        operation_id=ctx.operation_id,
        changed_fields={
            "lineage_event_id": str(event.id),
            "source_node_id": str(lot.id),
            "quantity": count,
        },
        now=ctx.now,
    )
    destination_id = destination.id if destination is not None else None
    if destination_id != taken.parent_id or as_part != taken.is_part:
        await move(ctx, taken, destination=destination, strict_destination=True, as_part=as_part)
    left = f", {counted - count} left" if counted is not None else ""
    return taken, CommandOutcome(
        True,
        f"Took {count} from '{title or 'the record'}'{left}",
        details={"node_id": str(taken.id), "source_node_id": str(lot.id), "left": left[2:] or None},
    )


async def _crop_behind_cover(ctx: CommandContext, node: Node) -> Mapping[str, object] | None:
    """How the cover was cut out of a photo, so that the new record may show it too."""

    if node.representative_media_id is None:
        return None
    cover = await ctx.session.get(MediaAsset, node.representative_media_id)
    if cover is None or cover.original_asset_id is None:
        return None
    details = await ctx.session.scalars(
        select(NodeLineageEvent.detail)
        .join(
            NodeLineageMember,
            (NodeLineageMember.event_id == NodeLineageEvent.id)
            & (NodeLineageMember.workspace_id == NodeLineageEvent.workspace_id),
        )
        .where(
            NodeLineageEvent.workspace_id == ctx.workspace_id,
            NodeLineageEvent.event_type.in_(("split", "crop")),
            NodeLineageMember.node_id == node.id,
            NodeLineageMember.role == "result",
        )
        .order_by(NodeLineageEvent.occurred_at.desc())
    )
    for detail in details:
        intents = detail.get("crop_intents")
        raw = intents.get(str(node.id)) if isinstance(intents, Mapping) else None
        if not isinstance(raw, Mapping):
            continue
        try:
            intent = parse_crop_intent(raw)
        except CropIntentError:
            continue
        if crop_intent_matches_media(cover, intent):
            return raw
    return None


__all__ = ["take_from_lot"]
