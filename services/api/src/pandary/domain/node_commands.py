"""Catalogue command functions shared by the REST routes and the batch endpoint.

A command receives an already-loaded and already-locked node, validates, writes,
bumps ``node.version`` once when something changed, and records the change through
``domain.node_events``.  Commands never commit, never own an idempotency record and
never project the catalogue: the caller decides when to project and when to enqueue
a subtree rebuild.

Two helpers are deliberately reached through a function-local import (tombstone
cancellation lives with the subsystems it stops), matching how the API layer used to
call them while holding the node lock.
"""

from __future__ import annotations

import uuid
from collections.abc import Sequence
from dataclasses import replace
from datetime import datetime, timedelta
from typing import Any, Literal, cast

from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import (
    AttributeDefinition,
    AuditEvent,
    ChangeEvent,
    Collection,
    ContainmentEvent,
    Label,
    Node,
    NodeAttributeValue,
    NodeCollectionMembership,
    NodeFieldValue,
    NodeKind,
    NodeTag,
    NodeTaxonValue,
    NodeTombstone,
    Tag,
    Taxon,
)
from pandary.domain import record_codes
from pandary.domain.attributes import (
    active_attribute_definition,
    default_unit,
    normalized_attribute_parts,
    validate_attribute_value,
)
from pandary.domain.commands import CommandContext, CommandError, CommandOutcome
from pandary.domain.containment import is_container
from pandary.domain.display_titles import resolve_display_titles
from pandary.domain.node_events import record_node_change
from pandary.domain.parts import LeftAs, fitted_within
from pandary.domain.tags import normalized_tag_name, resolve_tag
from pandary.domain.taxonomy import lock_category_tree

MarkingMethod = Literal["unrecorded", "printed", "handwritten"]

BOOK_OR_DOCUMENT_KINDS = frozenset({"book", "document"})
_CONFIRMED_REVIEW_STATES = frozenset({"accepted", "edited"})


def _kind_is_container(kind: NodeKind) -> bool:
    return kind.suggests_children or kind.is_structural


def _record_change(
    ctx: CommandContext,
    node: Node,
    *,
    operation: str,
    changed_fields: dict[str, object],
) -> None:
    node.version += 1
    record_node_change(
        ctx.session,
        workspace_id=ctx.workspace_id,
        actor_account_id=ctx.actor_account_id,
        device_id=ctx.device_id,
        node=node,
        operation=operation,
        operation_id=ctx.operation_id,
        changed_fields=changed_fields,
        now=ctx.now,
    )


async def _node_kind(ctx: CommandContext, node: Node) -> NodeKind:
    kind = await ctx.session.scalar(
        select(NodeKind).where(
            NodeKind.workspace_id == ctx.workspace_id,
            NodeKind.id == node.kind_id,
        )
    )
    if kind is None:
        raise CommandError(422, "The record's place type no longer exists")
    return kind


async def load_active_kind(ctx: CommandContext, kind_key: str) -> NodeKind:
    kind = await ctx.session.scalar(
        select(NodeKind).where(
            NodeKind.workspace_id == ctx.workspace_id,
            NodeKind.stable_key == kind_key,
            NodeKind.archived_at.is_(None),
        )
    )
    if kind is None:
        raise CommandError(422, f"Unknown node kind: {kind_key}")
    return kind


async def live_child_count(
    ctx: CommandContext, node_id: uuid.UUID, *, stored_only: bool = False
) -> int:
    """Records directly inside.  ``stored_only`` leaves out the fitted parts."""

    query = select(func.count(Node.id)).where(
        Node.workspace_id == ctx.workspace_id,
        Node.parent_id == node_id,
        Node.deleted_at.is_(None),
    )
    if stored_only:
        query = query.where(~Node.is_part)
    return int(await ctx.session.scalar(query) or 0)


async def _has_live_children(ctx: CommandContext, node: Node) -> bool:
    return await live_child_count(ctx, node.id) > 0


async def display_titles(ctx: CommandContext, nodes: Sequence[Node]) -> dict[uuid.UUID, str | None]:
    resolved = await resolve_display_titles(ctx.session, ctx.workspace_id, nodes)
    return {node_id: display.title for node_id, display in resolved.items()}


async def display_title(ctx: CommandContext, node: Node) -> str | None:
    return (await display_titles(ctx, [node])).get(node.id)


async def replace_user_core_field(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node: Node,
    field_key: str,
    value: str | None,
) -> None:
    """Publish a user-authored core field value, superseding the previous one."""

    current = await session.scalar(
        select(NodeFieldValue)
        .where(
            NodeFieldValue.workspace_id == workspace_id,
            NodeFieldValue.node_id == node.id,
            NodeFieldValue.field_key == field_key,
            NodeFieldValue.is_current,
        )
        .with_for_update()
    )
    if (
        current is not None
        and current.value == value
        and current.source_kind == "user"
        and current.review_state in {"accepted", "edited"}
    ):
        return
    if current is not None:
        current.is_current = False
        current.review_state = "superseded"
        await session.flush()
    if value is None:
        return
    session.add(
        NodeFieldValue(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=node.id,
            field_key=field_key,
            value=value,
            source_kind="user",
            confidence=None,
            review_state="edited" if current is not None else "accepted",
            supersedes_id=current.id if current is not None else None,
            is_current=True,
        )
    )


async def _apply_name(ctx: CommandContext, node: Node, name: str | None) -> dict[str, object]:
    if node.provisional_name == name:
        return {}
    node.provisional_name = name
    await replace_user_core_field(
        ctx.session,
        workspace_id=ctx.workspace_id,
        node=node,
        field_key="title",
        value=name,
    )
    return {"provisional_name": name}


async def _apply_description(
    ctx: CommandContext, node: Node, description: str | None
) -> dict[str, object]:
    if node.description == description:
        return {}
    node.description = description
    await replace_user_core_field(
        ctx.session,
        workspace_id=ctx.workspace_id,
        node=node,
        field_key="description",
        value=description,
    )
    return {"description": description}


def _apply_properties(node: Node, properties: dict[str, object]) -> dict[str, object]:
    if node.properties == properties:
        return {}
    node.properties = properties
    return {"properties": properties}


async def _apply_kind(ctx: CommandContext, node: Node, kind_key: str) -> dict[str, object]:
    current_kind = await _node_kind(ctx, node)
    target = await load_active_kind(ctx, kind_key)
    if target.id == node.kind_id:
        return {}
    if current_kind.stable_key in BOOK_OR_DOCUMENT_KINDS or (
        target.stable_key in BOOK_OR_DOCUMENT_KINDS
    ):
        raise CommandError(422, "Books and documents change kind through review")
    if not _kind_is_container(target) and not node.holds_items:
        children = await live_child_count(ctx, node.id, stored_only=True)
        if children:
            raise CommandError(409, f"Record still holds {children} records; move them out first")
    if (
        target.is_structural
        and not current_kind.is_structural
        and await live_child_count(ctx, node.id)
        > await live_child_count(ctx, node.id, stored_only=True)
    ):
        raise CommandError(409, "A room or another fixed place has no parts; take them out first")
    node.kind_id = target.id
    fields: dict[str, object] = {"kind_key": target.stable_key}
    if _kind_is_container(target):
        assignment = await record_codes.auto_assign_if_enabled(
            ctx.session,
            workspace_id=ctx.workspace_id,
            node=node,
            kind=target,
            actor_account_id=ctx.actor_account_id,
            operation_id=ctx.operation_id,
        )
        if assignment is not None and assignment.changed:
            fields["code"] = assignment.code
            fields["previous_code"] = assignment.previous_code
    return fields


async def update_core(
    ctx: CommandContext,
    node: Node,
    *,
    kind_key: str | None = None,
    name: str | None = None,
    name_supplied: bool = False,
    description: str | None = None,
    description_supplied: bool = False,
    properties: dict[str, object] | None = None,
    properties_supplied: bool = False,
) -> CommandOutcome:
    """Apply every supplied core field of one record in a single version bump."""

    changed: dict[str, object] = {}
    if kind_key is not None:
        changed.update(await _apply_kind(ctx, node, kind_key))
    if name_supplied:
        changed.update(await _apply_name(ctx, node, name))
    if description_supplied:
        changed.update(await _apply_description(ctx, node, description))
    if properties_supplied and properties is not None:
        changed.update(_apply_properties(node, properties))
    if not changed:
        return CommandOutcome(False, "No change")
    _record_change(ctx, node, operation="updated", changed_fields=changed)
    return CommandOutcome(
        True,
        _updated_summary(changed),
        reproject_subtree=(
            bool({"kind_key", "provisional_name", "code"} & set(changed))
            and await _has_live_children(ctx, node)
        ),
        details=dict(changed),
    )


def _updated_summary(changed: dict[str, object]) -> str:
    if "code" in changed:
        return f"Assigned code {changed['code']}"
    if "kind_key" in changed:
        return f"Changed kind to {changed['kind_key']}"
    if "provisional_name" in changed:
        name = changed["provisional_name"]
        return f"Renamed to '{name}'" if name else "Cleared the name"
    return "Updated the record"


async def rename(ctx: CommandContext, node: Node, *, name: str) -> CommandOutcome:
    if not name.strip():
        raise CommandError(422, "A record needs a non-blank name")
    changed = await _apply_name(ctx, node, name)
    if not changed:
        return CommandOutcome(False, f"No change: already named '{name}'")
    _record_change(ctx, node, operation="updated", changed_fields=changed)
    return CommandOutcome(
        True,
        f"Renamed '{name}'",
        reproject_subtree=await _has_live_children(ctx, node),
        details=dict(changed),
    )


async def describe(ctx: CommandContext, node: Node, *, description: str | None) -> CommandOutcome:
    changed = await _apply_description(ctx, node, description)
    if not changed:
        return CommandOutcome(False, "No change: the description already matches")
    _record_change(ctx, node, operation="updated", changed_fields=changed)
    return CommandOutcome(True, "Updated the description", details=dict(changed))


async def set_kind(ctx: CommandContext, node: Node, *, kind_key: str) -> CommandOutcome:
    changed = await _apply_kind(ctx, node, kind_key)
    if not changed:
        return CommandOutcome(False, f"No change: already a {kind_key}")
    _record_change(ctx, node, operation="updated", changed_fields=changed)
    return CommandOutcome(
        True,
        f"Changed kind to {kind_key}",
        reproject_subtree=await _has_live_children(ctx, node),
        details=dict(changed),
    )


async def replace_properties_blob(
    ctx: CommandContext, node: Node, *, properties: dict[str, object]
) -> CommandOutcome:
    changed = _apply_properties(node, properties)
    if not changed:
        return CommandOutcome(False, "No change: the properties already match")
    _record_change(ctx, node, operation="updated", changed_fields=changed)
    return CommandOutcome(True, "Replaced the record properties", details=dict(changed))


async def set_container(ctx: CommandContext, node: Node, *, value: bool) -> CommandOutcome:
    kind = await _node_kind(ctx, node)
    changed: dict[str, object] = {}
    if value:
        if not node.holds_items:
            node.holds_items = True
            changed["holds_items"] = True
        assignment = await record_codes.auto_assign_if_enabled(
            ctx.session,
            workspace_id=ctx.workspace_id,
            node=node,
            kind=kind,
            actor_account_id=ctx.actor_account_id,
            operation_id=ctx.operation_id,
        )
        if assignment is not None and assignment.changed:
            changed["code"] = assignment.code
            changed["previous_code"] = assignment.previous_code
    elif node.holds_items:
        children = await live_child_count(ctx, node.id, stored_only=True)
        if children and not _kind_is_container(kind):
            raise CommandError(409, f"Record still holds {children} records; move them out first")
        node.holds_items = False
        changed["holds_items"] = False
    if not changed:
        return CommandOutcome(
            False,
            "No change: already a container" if value else "No change: not a container",
        )
    _record_change(ctx, node, operation="updated", changed_fields=changed)
    return CommandOutcome(
        True,
        "The record now holds items" if value else "The record no longer holds items",
        reproject_subtree=await _has_live_children(ctx, node),
        details=dict(changed),
    )


async def _promote_destination(ctx: CommandContext, destination: Node) -> CommandOutcome:
    """Promote a destination exactly as an explicit ``set_container(true)`` does.

    That includes the workspace's automatic code, so a record promoted by a move or
    a create behaves like one promoted on purpose.
    """

    return await set_container(ctx, destination, value=True)


async def _destination_would_cycle(ctx: CommandContext, node: Node, destination: Node) -> bool:
    """True when the destination is the record itself or one of its descendants."""

    if destination.id == node.id:
        return True
    found = await ctx.session.scalar(
        text(
            """
            WITH RECURSIVE ancestors AS (
                SELECT ancestor.id, ancestor.parent_id
                FROM nodes AS ancestor
                WHERE ancestor.workspace_id = :workspace_id AND ancestor.id = :destination_id
                UNION ALL
                SELECT parent.id, parent.parent_id
                FROM nodes AS parent
                JOIN ancestors AS child ON parent.id = child.parent_id
                WHERE parent.workspace_id = :workspace_id
            )
            SELECT 1 FROM ancestors WHERE id = :node_id LIMIT 1
            """
        ),
        {
            "workspace_id": ctx.workspace_id,
            "destination_id": destination.id,
            "node_id": node.id,
        },
    )
    return found is not None


async def move(
    ctx: CommandContext,
    node: Node,
    *,
    destination: Node | None,
    promote_destination: bool = False,
    reason: str | None = None,
    strict_destination: bool = False,
    occurred_at: datetime | None = None,
    as_part: bool = False,
) -> CommandOutcome:
    """Move one record; ``strict_destination`` is the batch's stricter surface.

    ``as_part`` fits the record in the destination, which then need not be a container.
    Every other move ends an earlier fitting.
    """

    if as_part and destination is None:
        raise CommandError(422, "Say what the record becomes a part of")
    previous_parent_id = node.parent_id
    new_parent_id = destination.id if destination is not None else None
    titles = await display_titles(ctx, [node] if destination is None else [node, destination])
    if previous_parent_id == new_parent_id and not await _changes_fitting(
        ctx, node, destination, as_part=as_part
    ):
        name = titles.get(destination.id) if destination is not None else None
        if node.is_part:
            return CommandOutcome(False, f"No change: already a part of '{name or 'the record'}'")
        return CommandOutcome(
            False,
            f"No change: already in '{name}'" if name else "No change: already loose",
        )
    promotion: CommandOutcome | None = None
    if destination is not None:
        if destination.deleted_at is not None:
            raise CommandError(422, "The destination record is deleted")
        if (strict_destination or as_part) and destination.archived_at is not None:
            raise CommandError(422, "The destination record is archived")
        if as_part and node.archived_at is not None:
            raise CommandError(422, "Restore the record before making it a part")
        if await _destination_would_cycle(ctx, node, destination):
            raise CommandError(409, "the move would put a record inside itself")
        destination_kind = await _node_kind(ctx, destination)
        if as_part:
            if destination_kind.is_structural:
                raise CommandError(
                    422, "A room or another fixed place has no parts; move the record there instead"
                )
        elif not is_container(destination, destination_kind):
            if promote_destination:
                promotion = await _promote_destination(ctx, destination)
            elif strict_destination:
                raise CommandError(
                    422,
                    "Destination is not a container; promote it first or pass promote_destination",
                )
    was_part = node.is_part
    node.parent_id = new_parent_id
    node.is_part = as_part
    node.version += 1
    ctx.session.add(
        ContainmentEvent(
            id=uuid.uuid7(),
            workspace_id=ctx.workspace_id,
            node_id=node.id,
            previous_parent_id=previous_parent_id,
            new_parent_id=new_parent_id,
            actor_account_id=ctx.actor_account_id,
            device_id=ctx.device_id,
            operation_id=ctx.operation_id,
            node_version=node.version,
            # The client's capture time belongs to the containment fact only.
            occurred_at=occurred_at or ctx.now,
            as_part=as_part,
            reason=reason,
        )
    )
    record_node_change(
        ctx.session,
        workspace_id=ctx.workspace_id,
        actor_account_id=ctx.actor_account_id,
        device_id=ctx.device_id,
        node=node,
        operation="moved",
        operation_id=ctx.operation_id,
        changed_fields={
            "previous_parent_id": str(previous_parent_id) if previous_parent_id else None,
            "new_parent_id": str(new_parent_id) if new_parent_id else None,
            **({"as_part": as_part} if as_part != was_part else {}),
        },
        now=ctx.now,
    )
    return CommandOutcome(
        True,
        _move_summary(titles, node, destination, promotion),
        reproject_subtree=True,
        details={
            "previous_parent_id": str(previous_parent_id) if previous_parent_id else None,
            "new_parent_id": str(new_parent_id) if new_parent_id else None,
        },
    )


async def _changes_fitting(
    ctx: CommandContext, node: Node, destination: Node | None, *, as_part: bool
) -> bool:
    """Whether a move to where the record already is still changes how it is there.

    A hotend fitted in a printer can end up loose in the printer's drawer.  In a thing
    that holds nothing but its parts there is no such other way to be in it.
    """

    if destination is None or as_part == node.is_part:
        return False
    return as_part or is_container(destination, await _node_kind(ctx, destination))


def _move_summary(
    titles: dict[uuid.UUID, str | None],
    node: Node,
    destination: Node | None,
    promotion: CommandOutcome | None,
) -> str:
    title = titles.get(node.id) or "The record"
    if destination is None:
        return f"Made '{title}' loose"
    destination_title = titles.get(destination.id) or "a record"
    if node.is_part:
        return f"Made '{title}' a part of '{destination_title}'"
    if promotion is not None and promotion.changed:
        code = promotion.details.get("code")
        suffix = f" (code {code})" if isinstance(code, str) else ""
        return f"Moved '{title}' into '{destination_title}', which now holds items{suffix}"
    return f"Moved '{title}' to '{destination_title}'"


async def archive(
    ctx: CommandContext, node: Node, *, reason: LeftAs | None = None
) -> CommandOutcome:
    """Archive a record and the parts fitted in it, and say what became of them."""

    if node.archived_at is not None:
        if reason is None or reason == node.left_as:
            return CommandOutcome(False, "No change: already archived")
        if reason == "taken_apart" and await fitted_within(
            ctx.session,
            workspace_id=ctx.workspace_id,
            node_ids=[node.id],
            archived_at=node.archived_at,
        ):
            raise CommandError(
                409, "Its parts were archived with it; restore it and take them out first"
            )
        node.left_as = reason
        _record_change(ctx, node, operation="updated", changed_fields={"left_as": reason})
        return CommandOutcome(True, f"Marked the archived record as {_left_as_words(reason)}")
    parts = await fitted_within(
        ctx.session, workspace_id=ctx.workspace_id, node_ids=[node.id], lock=True
    )
    fitted = sum(part.parent_id == node.id for part in parts)
    if reason == "taken_apart" and fitted:
        raise CommandError(
            409,
            f"{'1 part is' if fitted == 1 else f'{fitted} parts are'} still fitted; "
            "take everything out first, so that it stays in use",
        )
    for record in [node, *parts]:
        record.archived_at = ctx.now
        record.record_state = "archived"
        record.left_as = reason
        _record_change(
            ctx,
            record,
            operation="archived",
            changed_fields={"archived": True, **({"left_as": reason} if reason else {})},
        )
    summary = (
        f"Archived the record as {_left_as_words(reason)}" if reason else "Archived the record"
    )
    if parts:
        summary = f"{summary}, with {_counted_parts(parts)}"
    return CommandOutcome(True, summary, reproject_subtree=bool(parts))


async def unarchive(ctx: CommandContext, node: Node) -> CommandOutcome:
    """Restore a record, and the parts that were archived with it."""

    if node.archived_at is None:
        return CommandOutcome(False, "No change: not archived")
    parts = await fitted_within(
        ctx.session,
        workspace_id=ctx.workspace_id,
        node_ids=[node.id],
        archived_at=node.archived_at,
        lock=True,
    )
    for record in [node, *parts]:
        record.archived_at = None
        record.record_state = "ready"
        record.left_as = None
        _record_change(ctx, record, operation="restored", changed_fields={"archived": False})
    summary = "Restored the record from the archive"
    if parts:
        summary = f"{summary}, with {_counted_parts(parts)}"
    return CommandOutcome(True, summary, reproject_subtree=bool(parts))


def _left_as_words(reason: LeftAs) -> str:
    return reason.replace("_", " ")


def _counted_parts(parts: Sequence[Node]) -> str:
    return "its part" if len(parts) == 1 else f"its {len(parts)} parts"


def tombstone_fields(tombstone: NodeTombstone) -> dict[str, object]:
    """Return the JSON-safe tombstone snapshot shared by events and receipts."""

    return {
        "tombstone_id": str(tombstone.id),
        "node_id": str(tombstone.node_id),
        "state": tombstone.state,
        "deleted_at": tombstone.deleted_at.isoformat(),
        "deletion_version": tombstone.deletion_version,
        "purge_after": tombstone.purge_after.isoformat(),
        "restored_at": (
            tombstone.restored_at.isoformat() if tombstone.restored_at is not None else None
        ),
        "restoration_version": tombstone.restoration_version,
    }


async def _active_tombstone(ctx: CommandContext, node_id: uuid.UUID) -> NodeTombstone | None:
    return cast(
        NodeTombstone | None,
        await ctx.session.scalar(
            select(NodeTombstone)
            .where(
                NodeTombstone.workspace_id == ctx.workspace_id,
                NodeTombstone.node_id == node_id,
                NodeTombstone.state == "active",
            )
            .with_for_update()
        ),
    )


async def delete(ctx: CommandContext, node: Node, *, grace_days: int) -> CommandOutcome:
    if node.deleted_at is not None:
        raise CommandError(409, "The record is already deleted")
    if await _has_live_children(ctx, node):
        raise CommandError(409, "Only a record without live children can be deleted")
    if await _active_tombstone(ctx, node.id) is not None:
        raise CommandError(409, "The record's deletion state is inconsistent")
    deleted_at = ctx.now
    node.deleted_at = deleted_at
    node.version += 1
    tombstone = NodeTombstone(
        id=uuid.uuid7(),
        workspace_id=ctx.workspace_id,
        node_id=node.id,
        state="active",
        deleted_at=deleted_at,
        deletion_version=node.version,
        purge_after=deleted_at + timedelta(days=grace_days),
        deletion_operation_id=ctx.operation_id,
        deleted_by_account_id=ctx.actor_account_id,
    )
    ctx.session.add(tombstone)
    # Keep label and attempt history, but stop work that has not reached the
    # printer or a worker from continuing after the record disappears.
    from pandary.api.print_jobs import cancel_tombstoned_node_print_jobs
    from pandary.api.processing_runs import cancel_runs_targeting_tombstoned_node

    await cancel_tombstoned_node_print_jobs(
        ctx.session,
        workspace_id=ctx.workspace_id,
        actor_account_id=ctx.actor_account_id,
        device_id=ctx.device_id,
        node_id=node.id,
    )
    processing_cancellation = await cancel_runs_targeting_tombstoned_node(
        ctx.session,
        workspace_id=ctx.workspace_id,
        requested_by_account_id=ctx.actor_account_id,
        node_id=node.id,
    )
    if processing_cancellation.requested_run_ids:
        ctx.session.add(
            AuditEvent(
                id=uuid.uuid7(),
                workspace_id=ctx.workspace_id,
                actor_account_id=ctx.actor_account_id,
                device_id=ctx.device_id,
                action="node.processing_cancellation_requested",
                subject_type="node",
                subject_id=node.id,
                operation_id=ctx.operation_id,
                detail={
                    "requested_run_count": len(processing_cancellation.requested_run_ids),
                    "inserted_command_count": len(processing_cancellation.inserted_command_ids),
                    "immediately_cancelled_run_count": len(
                        processing_cancellation.immediately_cancelled_run_ids
                    ),
                    "deferred_run_count": len(processing_cancellation.requested_run_ids)
                    - len(processing_cancellation.immediately_cancelled_run_ids),
                    "run_ids": [
                        str(run_id) for run_id in processing_cancellation.requested_run_ids[:20]
                    ],
                },
                occurred_at=ctx.now,
            )
        )
    fields = tombstone_fields(tombstone)
    record_node_change(
        ctx.session,
        workspace_id=ctx.workspace_id,
        actor_account_id=ctx.actor_account_id,
        device_id=ctx.device_id,
        node=node,
        operation="deleted",
        operation_id=ctx.operation_id,
        changed_fields={"tombstone": fields},
        now=ctx.now,
    )
    return CommandOutcome(
        True,
        "Deleted the record",
        details={"tombstone": fields},
    )


async def restore_deleted(ctx: CommandContext, node: Node) -> CommandOutcome:
    if node.purged_at is not None:
        raise CommandError(409, "The record was permanently deleted")
    if node.deleted_at is None:
        raise CommandError(409, "The record is not deleted")
    tombstone = await _active_tombstone(ctx, node.id)
    if tombstone is None:
        raise CommandError(409, "The record's deletion state is unavailable")
    if ctx.now >= tombstone.purge_after:
        raise CommandError(409, "The record deletion grace period has expired")
    node.deleted_at = None
    node.version += 1
    tombstone.state = "restored"
    tombstone.restored_at = ctx.now
    tombstone.restoration_version = node.version
    tombstone.restoration_operation_id = ctx.operation_id
    tombstone.restored_by_account_id = ctx.actor_account_id
    fields = tombstone_fields(tombstone)
    record_node_change(
        ctx.session,
        workspace_id=ctx.workspace_id,
        actor_account_id=ctx.actor_account_id,
        device_id=ctx.device_id,
        node=node,
        operation="restored",
        operation_id=ctx.operation_id,
        changed_fields={"tombstone": fields},
        now=ctx.now,
    )
    return CommandOutcome(
        True,
        "Restored the deleted record",
        details={"tombstone": fields},
    )


async def _current_attribute_values(
    ctx: CommandContext, node: Node, definition: AttributeDefinition
) -> list[NodeAttributeValue]:
    """Current values of one property key across every revision of its definition."""

    return list(
        await ctx.session.scalars(
            select(NodeAttributeValue)
            .join(
                AttributeDefinition,
                AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
            )
            .where(
                NodeAttributeValue.workspace_id == ctx.workspace_id,
                NodeAttributeValue.node_id == node.id,
                NodeAttributeValue.is_current,
                AttributeDefinition.workspace_id == ctx.workspace_id,
                AttributeDefinition.stable_key == definition.stable_key,
            )
            .order_by(NodeAttributeValue.created_at.desc(), NodeAttributeValue.id.desc())
            .with_for_update(of=NodeAttributeValue)
        )
    )


async def set_property(
    ctx: CommandContext,
    node: Node,
    *,
    key: str,
    value: Any,
    unit: str | None = None,
    expected_definition_revision: int | None = None,
    only_if_empty: bool = False,
    definition: AttributeDefinition | None = None,
) -> CommandOutcome:
    if definition is None:
        definition = await active_attribute_definition(
            ctx.session,
            workspace_id=ctx.workspace_id,
            attribute_key=key,
            node_kind_id=node.kind_id,
            expected_definition_revision=expected_definition_revision,
        )
    resolved_unit = default_unit(definition, unit)
    validate_attribute_value(definition, value, unit=resolved_unit)
    previous_values = await _current_attribute_values(ctx, node, definition)
    previous = previous_values[0] if previous_values else None
    confirmed = next(
        (
            previous_value
            for previous_value in previous_values
            if previous_value.review_state in _CONFIRMED_REVIEW_STATES
        ),
        None,
    )
    if only_if_empty and confirmed is not None:
        kept_confirmed = confirmed.value != value or confirmed.unit != resolved_unit
        return CommandOutcome(
            False,
            (
                f"No change: {key} already has a confirmed value"
                if kept_confirmed
                else f"No change: {key} already holds that value"
            ),
            kept_confirmed=kept_confirmed,
        )
    if (
        previous is not None
        and previous.value == value
        and previous.unit == resolved_unit
        and previous.review_state in _CONFIRMED_REVIEW_STATES
        and previous.source_kind == "user"
    ):
        return CommandOutcome(False, f"No change: {key} already holds that value")
    replaced_confirmed = any(
        previous_value.review_state in _CONFIRMED_REVIEW_STATES
        and (previous_value.value != value or previous_value.unit != resolved_unit)
        for previous_value in previous_values
    )
    replaced_suggestion = any(
        previous_value.review_state == "proposed" for previous_value in previous_values
    )
    for previous_value in previous_values:
        previous_value.is_current = False
        previous_value.review_state = "superseded"
    if previous_values:
        await ctx.session.flush()
    normalized_text, numeric_value, boolean_value, date_value = normalized_attribute_parts(value)
    ctx.session.add(
        NodeAttributeValue(
            id=uuid.uuid7(),
            workspace_id=ctx.workspace_id,
            node_id=node.id,
            attribute_definition_id=definition.id,
            value=value,
            normalized_text=normalized_text,
            numeric_value=numeric_value,
            boolean_value=boolean_value,
            date_value=date_value,
            unit=resolved_unit,
            source_kind="user",
            review_state="accepted",
            supersedes_id=previous.id if previous is not None else None,
            is_current=True,
        )
    )
    _record_change(
        ctx,
        node,
        operation="attribute_updated",
        changed_fields={"attribute_key": key},
    )
    return CommandOutcome(
        True,
        f"Set {key}",
        replaced_confirmed=replaced_confirmed,
        replaced_suggestion=replaced_suggestion,
    )


async def clear_property(
    ctx: CommandContext,
    node: Node,
    *,
    key: str,
    definition: AttributeDefinition | None = None,
) -> CommandOutcome:
    if definition is None:
        definition = await active_attribute_definition(
            ctx.session,
            workspace_id=ctx.workspace_id,
            attribute_key=key,
            node_kind_id=node.kind_id,
        )
    current_values = await _current_attribute_values(ctx, node, definition)
    if not current_values:
        return CommandOutcome(False, f"No change: {key} has no value")
    replaced_confirmed = any(
        current_value.review_state in _CONFIRMED_REVIEW_STATES for current_value in current_values
    )
    replaced_suggestion = any(
        current_value.review_state == "proposed" for current_value in current_values
    )
    for current_value in current_values:
        current_value.is_current = False
        current_value.review_state = "superseded"
    _record_change(
        ctx,
        node,
        operation="attribute_cleared",
        changed_fields={"attribute_key": key},
    )
    return CommandOutcome(
        True,
        f"Cleared {key}",
        replaced_confirmed=replaced_confirmed,
        replaced_suggestion=replaced_suggestion,
    )


def _validated_tag_name(name: str) -> str:
    normalized = normalized_tag_name(name)
    if not normalized or len(normalized) > 160:
        raise CommandError(422, "Invalid tag")
    return normalized


async def _attach_tag(ctx: CommandContext, node: Node, name: str) -> tuple[str | None, bool]:
    """Attach or accept one tag; return its display name and whether a suggestion was confirmed."""

    tag = await resolve_tag(ctx.session, workspace_id=ctx.workspace_id, name=name)
    existing = await ctx.session.scalar(
        select(NodeTag)
        .where(
            NodeTag.workspace_id == ctx.workspace_id,
            NodeTag.node_id == node.id,
            NodeTag.tag_id == tag.id,
        )
        .with_for_update()
    )
    if existing is None:
        ctx.session.add(
            NodeTag(
                workspace_id=ctx.workspace_id,
                node_id=node.id,
                tag_id=tag.id,
                source_kind="user",
                review_state="accepted",
            )
        )
        return tag.name, False
    if existing.review_state == "proposed":
        # An explicit user add is an acceptance: keep the row and its evidence links.
        existing.source_kind = "user"
        existing.review_state = "accepted"
        return tag.name, True
    return None, False


async def add_tag(ctx: CommandContext, node: Node, *, name: str) -> CommandOutcome:
    _validated_tag_name(name)
    attached, confirmed_suggestion = await _attach_tag(ctx, node, name)
    if attached is None:
        return CommandOutcome(False, f"No change: already tagged '{name}'")
    _record_change(ctx, node, operation="tag_added", changed_fields={"tag": attached})
    return CommandOutcome(
        True,
        f"Tagged '{attached}'",
        details={"tag": attached},
        replaced_suggestion=confirmed_suggestion,
    )


async def add_tags(ctx: CommandContext, node: Node, *, names: Sequence[str]) -> CommandOutcome:
    """Attach several tags with one version bump and one change event."""

    for name in names:
        _validated_tag_name(name)
    attached: list[str] = []
    confirmed_suggestion = False
    for name in sorted(names, key=normalized_tag_name):
        value, accepted_proposal = await _attach_tag(ctx, node, name)
        confirmed_suggestion = confirmed_suggestion or accepted_proposal
        if value is not None and value not in attached:
            attached.append(value)
    if not attached:
        return CommandOutcome(False, "No change: the tags already match")
    _record_change(ctx, node, operation="tag_added", changed_fields={"tags": attached})
    return CommandOutcome(
        True,
        f"Tagged {', '.join(attached)}",
        details={"tags": attached},
        replaced_suggestion=confirmed_suggestion,
    )


async def remove_tag(
    ctx: CommandContext,
    node: Node,
    *,
    tag_id: uuid.UUID | None = None,
    name: str | None = None,
) -> CommandOutcome:
    if tag_id is None:
        if name is None:
            raise CommandError(422, "A tag is required")
        normalized = normalized_tag_name(name)
        if not normalized:
            raise CommandError(422, "Invalid tag")
        tag_id = await ctx.session.scalar(
            select(Tag.id).where(
                Tag.workspace_id == ctx.workspace_id,
                Tag.normalized_name == normalized,
            )
        )
        if tag_id is None:
            return CommandOutcome(False, f"No change: '{name}' is not attached")
    association = await ctx.session.scalar(
        select(NodeTag).where(
            NodeTag.workspace_id == ctx.workspace_id,
            NodeTag.node_id == node.id,
            NodeTag.tag_id == tag_id,
        )
    )
    if association is None:
        return CommandOutcome(False, "No change: the tag is not attached")
    replaced_confirmed = association.review_state in _CONFIRMED_REVIEW_STATES
    replaced_suggestion = association.review_state == "proposed"
    await _detach_tag(ctx, association)
    _record_change(
        ctx,
        node,
        operation="tag_removed",
        changed_fields={"tag_id": str(association.tag_id)},
    )
    return CommandOutcome(
        True,
        "Removed the tag",
        replaced_confirmed=replaced_confirmed,
        replaced_suggestion=replaced_suggestion,
    )


async def _detach_tag(ctx: CommandContext, association: NodeTag) -> None:
    await ctx.session.delete(association)


async def _tag_id_by_name(ctx: CommandContext, node: Node, name: str) -> uuid.UUID | None:
    _validated_tag_name(name)
    del node
    return cast(
        uuid.UUID | None,
        await ctx.session.scalar(
            select(Tag.id).where(
                Tag.workspace_id == ctx.workspace_id,
                Tag.normalized_name == normalized_tag_name(name),
            )
        ),
    )


async def remove_tags(ctx: CommandContext, node: Node, *, names: Sequence[str]) -> CommandOutcome:
    """Detach several tags with one version bump and one change event."""

    removed: list[str] = []
    replaced_confirmed = False
    replaced_suggestion = False
    for name in sorted(names, key=normalized_tag_name):
        tag_id = await _tag_id_by_name(ctx, node, name)
        if tag_id is None:
            continue
        association = await ctx.session.scalar(
            select(NodeTag).where(
                NodeTag.workspace_id == ctx.workspace_id,
                NodeTag.node_id == node.id,
                NodeTag.tag_id == tag_id,
            )
        )
        if association is None:
            continue
        replaced_confirmed = (
            replaced_confirmed or association.review_state in _CONFIRMED_REVIEW_STATES
        )
        replaced_suggestion = replaced_suggestion or association.review_state == "proposed"
        await _detach_tag(ctx, association)
        removed.append(name.strip())
    if not removed:
        return CommandOutcome(False, "No change: none of the tags were attached")
    _record_change(ctx, node, operation="tag_removed", changed_fields={"tags": removed})
    return CommandOutcome(
        True,
        f"Removed {', '.join(removed)}",
        replaced_confirmed=replaced_confirmed,
        replaced_suggestion=replaced_suggestion,
    )


async def _current_category_values(
    ctx: CommandContext, node: Node, taxon_id: uuid.UUID
) -> list[NodeTaxonValue]:
    return list(
        await ctx.session.scalars(
            select(NodeTaxonValue)
            .where(
                NodeTaxonValue.workspace_id == ctx.workspace_id,
                NodeTaxonValue.node_id == node.id,
                NodeTaxonValue.is_current,
                NodeTaxonValue.taxon_id == taxon_id,
            )
            .order_by(NodeTaxonValue.created_at.desc(), NodeTaxonValue.id.desc())
            .with_for_update()
        )
    )


async def _attach_category_values(
    ctx: CommandContext, node: Node, category: Taxon
) -> tuple[bool, bool]:
    """Add or accept one category; return whether a row changed and a proposal was confirmed."""

    current = await _current_category_values(ctx, node, category.id)
    proposed = next((value for value in current if value.review_state == "proposed"), None)
    if proposed is None and current:
        return False, False
    superseded: NodeTaxonValue | None = None
    if proposed is not None:
        for value in current:
            value.is_current = False
            value.review_state = "superseded"
            superseded = value
        await ctx.session.flush()
    ctx.session.add(
        NodeTaxonValue(
            id=uuid.uuid7(),
            workspace_id=ctx.workspace_id,
            node_id=node.id,
            taxon_id=category.id,
            source_kind="user",
            confidence=None,
            review_state="accepted",
            supersedes_id=superseded.id if superseded is not None else None,
            is_current=True,
        )
    )
    return True, proposed is not None


async def _detach_category_values(
    ctx: CommandContext, node: Node, taxon_id: uuid.UUID
) -> tuple[bool, bool, bool]:
    """Supersede current rows for one category; report what was removed."""

    current = await _current_category_values(ctx, node, taxon_id)
    if not current:
        return False, False, False
    replaced_confirmed = any(value.review_state in _CONFIRMED_REVIEW_STATES for value in current)
    replaced_suggestion = any(value.review_state == "proposed" for value in current)
    for value in current:
        value.is_current = False
        value.review_state = "superseded"
    return True, replaced_confirmed, replaced_suggestion


async def add_category(ctx: CommandContext, node: Node, *, category: Taxon) -> CommandOutcome:
    await lock_category_tree(ctx.session, ctx.workspace_id)
    changed, confirmed_suggestion = await _attach_category_values(ctx, node, category)
    if not changed:
        return CommandOutcome(False, f"No change: already in '{category.display_name}'")
    _record_change(
        ctx,
        node,
        operation="taxon_added",
        changed_fields={"taxon_id": str(category.id)},
    )
    return CommandOutcome(
        True,
        f"Added category '{category.display_name}'",
        details={"taxon_id": str(category.id)},
        replaced_suggestion=confirmed_suggestion,
    )


async def remove_category(ctx: CommandContext, node: Node, *, category: Taxon) -> CommandOutcome:
    await lock_category_tree(ctx.session, ctx.workspace_id)
    changed, replaced_confirmed, replaced_suggestion = await _detach_category_values(
        ctx, node, category.id
    )
    if not changed:
        return CommandOutcome(False, f"No change: not in '{category.display_name}'")
    _record_change(
        ctx,
        node,
        operation="taxon_removed",
        changed_fields={"taxon_id": str(category.id)},
    )
    return CommandOutcome(
        True,
        f"Removed category '{category.display_name}'",
        details={"taxon_id": str(category.id)},
        replaced_confirmed=replaced_confirmed,
        replaced_suggestion=replaced_suggestion,
    )


async def set_categories(
    ctx: CommandContext, node: Node, *, categories: Sequence[Taxon]
) -> CommandOutcome:
    """Replace the record's categories with one version bump and one event."""

    # The category tree is locked even for an empty target, because removals still
    # have to serialise against category lifecycle changes.
    await lock_category_tree(ctx.session, ctx.workspace_id)
    desired = {category.id: category for category in categories}
    before = set(
        await ctx.session.scalars(
            select(NodeTaxonValue.taxon_id).where(
                NodeTaxonValue.workspace_id == ctx.workspace_id,
                NodeTaxonValue.node_id == node.id,
                NodeTaxonValue.is_current,
            )
        )
    )
    changed = False
    replaced_confirmed = False
    replaced_suggestion = False
    for taxon_id in sorted(before - set(desired)):
        detached, had_confirmed, had_suggestion = await _detach_category_values(ctx, node, taxon_id)
        changed = detached or changed
        replaced_confirmed = replaced_confirmed or had_confirmed
        replaced_suggestion = replaced_suggestion or had_suggestion
    for taxon_id in sorted(desired):
        attached, confirmed_suggestion = await _attach_category_values(ctx, node, desired[taxon_id])
        changed = attached or changed
        replaced_suggestion = replaced_suggestion or confirmed_suggestion
    if not changed:
        return CommandOutcome(False, "No change: the categories already match")
    _record_change(
        ctx,
        node,
        operation="taxa_replaced",
        changed_fields={
            "before_taxon_ids": sorted(str(value) for value in before),
            "after_taxon_ids": sorted(str(value) for value in desired),
        },
    )
    return CommandOutcome(
        True,
        f"Now in {len(desired)} category(ies)",
        details={"taxon_ids": sorted(str(value) for value in desired)},
        replaced_confirmed=replaced_confirmed,
        replaced_suggestion=replaced_suggestion,
    )


async def lock_code_allocation(ctx: CommandContext) -> None:
    """One workspace-level lock for anything that can take a number or key.

    A batch takes this before its node locks; a single REST edit only ever holds
    one record lock, so it takes the counter rows after it.
    """

    await ctx.session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 16))"),
        {"key": f"{ctx.workspace_id}:record-code-allocation"},
    )


async def lock_collection_lifecycle(ctx: CommandContext) -> None:
    await ctx.session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 3))"),
        {"key": f"{ctx.workspace_id}:collection-lifecycle"},
    )


async def lock_collection(ctx: CommandContext, collection_id: uuid.UUID) -> Collection:
    collection = await ctx.session.scalar(
        select(Collection)
        .where(
            Collection.workspace_id == ctx.workspace_id,
            Collection.id == collection_id,
        )
        .with_for_update()
    )
    if collection is None:
        raise CommandError(422, "Collection is missing or belongs to another workspace")
    if collection.archived_at is not None:
        raise CommandError(422, "Archived collections cannot be assigned")
    return collection


async def _desired_memberships(
    ctx: CommandContext, collections: Sequence[Collection]
) -> list[Collection]:
    await lock_collection_lifecycle(ctx)
    unique = {collection.id: collection for collection in collections}
    ordered = sorted(unique.values(), key=lambda value: value.id)
    locked: list[Collection] = []
    for collection in ordered:
        locked.append(await lock_collection(ctx, collection.id))
    return locked


async def _apply_membership_set(
    ctx: CommandContext, node: Node, collections: Sequence[Collection]
) -> CommandOutcome:
    locked = await _desired_memberships(ctx, collections)
    existing_rows = (
        await ctx.session.execute(
            select(NodeCollectionMembership, Collection)
            .join(
                Collection,
                (Collection.id == NodeCollectionMembership.collection_id)
                & (Collection.workspace_id == NodeCollectionMembership.workspace_id),
            )
            .where(
                NodeCollectionMembership.workspace_id == ctx.workspace_id,
                NodeCollectionMembership.node_id == node.id,
                Collection.workspace_id == ctx.workspace_id,
            )
        )
    ).all()
    active_existing_ids = {
        membership.collection_id
        for membership, collection in existing_rows
        if collection.archived_at is None
    }
    retained_archived_ids = {
        membership.collection_id
        for membership, collection in existing_rows
        if collection.archived_at is not None
    }
    desired_ids = {collection.id for collection in locked}
    if active_existing_ids == desired_ids:
        return CommandOutcome(False, "No change: the collections already match")
    for membership, collection in existing_rows:
        if collection.archived_at is None and membership.collection_id not in desired_ids:
            await ctx.session.delete(membership)
    for collection in locked:
        if collection.id not in active_existing_ids:
            ctx.session.add(
                NodeCollectionMembership(
                    workspace_id=ctx.workspace_id,
                    node_id=node.id,
                    collection_id=collection.id,
                )
            )
    await ctx.session.flush()
    # Keep the timestamp honest: a membership-only edit must not look like a core
    # node edit.  Both values are taken from the row itself inside the UPDATE, so
    # nothing here lazily loads a server-generated column after a flush.
    await ctx.session.execute(
        update(Node)
        .where(Node.workspace_id == ctx.workspace_id, Node.id == node.id)
        .values(
            collection_membership_version=Node.collection_membership_version + 1,
            updated_at=Node.updated_at,
        )
    )
    await ctx.session.refresh(node)
    detail = {
        "before_active_collection_ids": sorted(
            str(collection_id) for collection_id in active_existing_ids
        ),
        "after_active_collection_ids": sorted(str(collection_id) for collection_id in desired_ids),
        "retained_archived_collection_ids": sorted(
            str(collection_id) for collection_id in retained_archived_ids
        ),
    }
    ctx.session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=ctx.workspace_id,
            actor_account_id=ctx.actor_account_id,
            device_id=ctx.device_id,
            action="node.collection_membership_replaced",
            subject_type="node",
            subject_id=node.id,
            operation_id=ctx.operation_id,
            detail={
                **detail,
                "collection_membership_version": node.collection_membership_version,
            },
            occurred_at=ctx.now,
        )
    )
    ctx.session.add(
        ChangeEvent(
            id=uuid.uuid7(),
            workspace_id=ctx.workspace_id,
            entity_type="node_collection_membership",
            entity_id=node.id,
            operation="replaced",
            entity_version=node.collection_membership_version,
            changed_fields=detail,
            operation_id=ctx.operation_id,
        )
    )
    return CommandOutcome(
        True,
        f"Now in {len(desired_ids)} collection(s)",
        details={"collection_ids": sorted(str(value) for value in desired_ids)},
    )


async def set_collections(
    ctx: CommandContext, node: Node, *, collections: Sequence[Collection]
) -> CommandOutcome:
    return await _apply_membership_set(ctx, node, collections)


async def add_to_collection(
    ctx: CommandContext, node: Node, *, collection: Collection
) -> CommandOutcome:
    current = list(
        await ctx.session.scalars(
            select(Collection)
            .join(
                NodeCollectionMembership,
                (NodeCollectionMembership.collection_id == Collection.id)
                & (NodeCollectionMembership.workspace_id == Collection.workspace_id),
            )
            .where(
                Collection.workspace_id == ctx.workspace_id,
                Collection.archived_at.is_(None),
                NodeCollectionMembership.workspace_id == ctx.workspace_id,
                NodeCollectionMembership.node_id == node.id,
            )
        )
    )
    if collection.id in {value.id for value in current}:
        return CommandOutcome(False, f"No change: already in '{collection.display_name}'")
    wanted = [Collection(id=value) for value in sorted({*(v.id for v in current), collection.id})]
    outcome = await _apply_membership_set(ctx, node, wanted)
    return replace(outcome, summary=f"Added to the collection '{collection.display_name}'")


async def remove_from_collection(
    ctx: CommandContext, node: Node, *, collection: Collection
) -> CommandOutcome:
    memberships = list(
        await ctx.session.scalars(
            select(Collection)
            .join(
                NodeCollectionMembership,
                (NodeCollectionMembership.collection_id == Collection.id)
                & (NodeCollectionMembership.workspace_id == Collection.workspace_id),
            )
            .where(
                Collection.workspace_id == ctx.workspace_id,
                Collection.archived_at.is_(None),
                NodeCollectionMembership.workspace_id == ctx.workspace_id,
                NodeCollectionMembership.node_id == node.id,
            )
        )
    )
    if collection.id not in {value.id for value in memberships}:
        return CommandOutcome(False, f"No change: not in '{collection.display_name}'")
    wanted = [value for value in memberships if value.id != collection.id]
    outcome = await _apply_membership_set(ctx, node, wanted)
    return replace(outcome, summary=f"Removed from the collection '{collection.display_name}'")


def code_command_error(error: record_codes.RecordCodeError) -> CommandError:
    status = {
        "invalid_code": 422,
        "code_taken": 409,
        "code_exhausted": 409,
    }[error.code]
    return CommandError(status, error.message)


def _code_outcome(
    ctx: CommandContext,
    node: Node,
    assignment: record_codes.CodeAssignment,
    *,
    summary: str,
    has_children: bool,
) -> CommandOutcome:
    details: dict[str, object] = {
        "code": assignment.code,
        "previous_code": assignment.previous_code,
    }
    if not assignment.changed:
        current = assignment.code
        return CommandOutcome(
            False,
            f"No change: code is already {current}" if current else "No change: no code",
            details=details,
        )
    _record_change(
        ctx,
        node,
        operation="updated",
        changed_fields={"code": assignment.code, "previous_code": assignment.previous_code},
    )
    return CommandOutcome(
        True,
        summary,
        reproject_subtree=has_children,
        details=details,
    )


async def assign_code(
    ctx: CommandContext,
    node: Node,
    *,
    style: record_codes.CodeStyle | None = None,
    prefix: str | None = None,
    if_missing: bool = False,
) -> CommandOutcome:
    kind = await _node_kind(ctx, node)
    settings = await record_codes.load_settings(ctx.session, ctx.workspace_id)
    resolved_style: record_codes.CodeStyle = style or settings.default_style
    resolved_prefix: str | None = None
    if resolved_style == "prefixed":
        resolved_prefix = prefix if prefix is not None else record_codes.default_prefix(node, kind)
    try:
        assignment = await record_codes.assign_code(
            ctx.session,
            workspace_id=ctx.workspace_id,
            node_id=node.id,
            actor_account_id=ctx.actor_account_id,
            operation_id=ctx.operation_id,
            strategy=resolved_style,
            prefix=resolved_prefix,
            if_missing=if_missing,
        )
    except record_codes.RecordCodeError as error:
        raise code_command_error(error) from error
    return _code_outcome(
        ctx,
        node,
        assignment,
        summary=f"Assigned code {assignment.code}",
        has_children=await _has_live_children(ctx, node),
    )


async def set_code(
    ctx: CommandContext, node: Node, *, code: str, exact: bool = False
) -> CommandOutcome:
    try:
        assignment = await record_codes.assign_code(
            ctx.session,
            workspace_id=ctx.workspace_id,
            node_id=node.id,
            actor_account_id=ctx.actor_account_id,
            operation_id=ctx.operation_id,
            strategy="custom",
            code=code,
            exact=exact,
        )
    except record_codes.RecordCodeError as error:
        raise code_command_error(error) from error
    return _code_outcome(
        ctx,
        node,
        assignment,
        summary=f"Set code {assignment.code}",
        has_children=await _has_live_children(ctx, node),
    )


async def clear_code(ctx: CommandContext, node: Node) -> CommandOutcome:
    retired = await record_codes.clear_code(
        ctx.session, workspace_id=ctx.workspace_id, node_id=node.id
    )
    if retired is None:
        return CommandOutcome(False, "No change: no code to clear")
    _record_change(
        ctx,
        node,
        operation="updated",
        changed_fields={"code": None, "previous_code": retired},
    )
    return CommandOutcome(
        True,
        f"Cleared code {retired}",
        reproject_subtree=await _has_live_children(ctx, node),
        details={"code": None, "previous_code": retired},
    )


async def set_label_marking(
    ctx: CommandContext,
    node: Node,
    *,
    marking: MarkingMethod,
    label: Label | None = None,
) -> tuple[Label, CommandOutcome]:
    if label is None:
        label = await ctx.session.scalar(
            select(Label)
            .where(
                Label.workspace_id == ctx.workspace_id,
                Label.node_id == node.id,
                Label.status == "active",
            )
            .with_for_update()
        )
    if label is None or label.status != "active":
        raise CommandError(422, "The record has no active label")
    if label.marking_method == marking:
        return label, CommandOutcome(False, "No change: the physical marking already matches")
    previous = label.marking_method
    label.marking_method = marking
    label.version += 1
    _record_change(
        ctx,
        node,
        operation="label_marking_updated",
        changed_fields={"label_id": str(label.id), "marking_method": marking},
    )
    ctx.session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=ctx.workspace_id,
            actor_account_id=ctx.actor_account_id,
            device_id=ctx.device_id,
            action="labels.marking_updated",
            subject_type="label",
            subject_id=label.id,
            operation_id=ctx.operation_id,
            detail={"previous": previous, "marking_method": marking},
            occurred_at=ctx.now,
        )
    )
    return label, CommandOutcome(
        True,
        f"Set the physical marking to {marking}",
        details={"label_id": str(label.id), "marking_method": marking},
    )


async def create(
    ctx: CommandContext,
    *,
    name: str | None,
    kind_key: str = "item",
    node_id: uuid.UUID | None = None,
    description: str | None = None,
    properties: dict[str, object] | None = None,
    container: bool = False,
    code: str | None = None,
    parent: Node | None = None,
    promote_parent: bool = False,
    strict_parent: bool = False,
    as_part: bool = False,
) -> tuple[Node, CommandOutcome]:
    if as_part and parent is None:
        raise CommandError(422, "Say what the record becomes a part of")
    kind = await load_active_kind(ctx, kind_key)
    promotion: CommandOutcome | None = None
    if parent is not None:
        if parent.deleted_at is not None:
            raise CommandError(422, "The parent record is deleted")
        if strict_parent and parent.archived_at is not None:
            raise CommandError(422, "The parent record is archived")
        parent_kind = await _node_kind(ctx, parent)
        if as_part:
            if parent_kind.is_structural:
                raise CommandError(
                    422, "A room or another fixed place has no parts; create the record there"
                )
        elif not is_container(parent, parent_kind):
            if promote_parent:
                promotion = await _promote_destination(ctx, parent)
            elif strict_parent:
                raise CommandError(
                    422,
                    "Parent is not a container; promote it first or pass promote_parent",
                )
    target_id = node_id or uuid.uuid7()
    if (
        await ctx.session.scalar(
            select(Node.id).where(
                Node.workspace_id == ctx.workspace_id,
                Node.id == target_id,
            )
        )
        is not None
    ):
        raise CommandError(409, f"A record with id {target_id} already exists")
    node = Node(
        id=target_id,
        workspace_id=ctx.workspace_id,
        parent_id=parent.id if parent is not None else None,
        kind_id=kind.id,
        created_by_account_id=ctx.actor_account_id,
        provisional_name=name,
        description=description,
        properties=properties or {},
        holds_items=container,
        is_part=as_part,
        record_state="ready",
        version=1,
    )
    ctx.session.add(node)
    await ctx.session.flush()
    assignment: record_codes.CodeAssignment | None = None
    if code is None:
        assignment = await record_codes.auto_assign_if_enabled(
            ctx.session,
            workspace_id=ctx.workspace_id,
            node=node,
            kind=kind,
            actor_account_id=ctx.actor_account_id,
            operation_id=ctx.operation_id,
        )
    elif code != "none":
        settings = await record_codes.load_settings(ctx.session, ctx.workspace_id)
        try:
            if code == "auto":
                assignment = await record_codes.assign_code(
                    ctx.session,
                    workspace_id=ctx.workspace_id,
                    node_id=node.id,
                    actor_account_id=ctx.actor_account_id,
                    operation_id=ctx.operation_id,
                    strategy=settings.default_style,
                    prefix=(
                        record_codes.default_prefix(node, kind)
                        if settings.default_style == "prefixed"
                        else None
                    ),
                )
            else:
                assignment = await record_codes.assign_code(
                    ctx.session,
                    workspace_id=ctx.workspace_id,
                    node_id=node.id,
                    actor_account_id=ctx.actor_account_id,
                    operation_id=ctx.operation_id,
                    strategy="custom",
                    code=code,
                )
        except record_codes.RecordCodeError as error:
            raise code_command_error(error) from error
    ctx.session.add(
        ContainmentEvent(
            id=uuid.uuid7(),
            workspace_id=ctx.workspace_id,
            node_id=node.id,
            previous_parent_id=None,
            new_parent_id=node.parent_id,
            actor_account_id=ctx.actor_account_id,
            device_id=ctx.device_id,
            operation_id=ctx.operation_id,
            node_version=node.version,
            occurred_at=ctx.now,
            as_part=as_part,
            reason="manual creation",
        )
    )
    record_node_change(
        ctx.session,
        workspace_id=ctx.workspace_id,
        actor_account_id=ctx.actor_account_id,
        device_id=ctx.device_id,
        node=node,
        operation="created",
        operation_id=ctx.operation_id,
        changed_fields={"parent_id": str(node.parent_id) if node.parent_id is not None else None},
        now=ctx.now,
    )
    summary = f"Created '{name}'" if name else "Created a record"
    if parent is not None and promotion is not None and promotion.changed:
        promoted_code = promotion.details.get("code")
        suffix = f" (code {promoted_code})" if isinstance(promoted_code, str) else ""
        summary = f"{summary} in a record that now holds items{suffix}"
    return node, CommandOutcome(
        True,
        summary,
        details={
            "node_id": str(node.id),
            "code": assignment.code if assignment is not None else None,
        },
    )


__all__ = [
    "add_category",
    "add_tag",
    "add_tags",
    "add_to_collection",
    "archive",
    "assign_code",
    "clear_code",
    "clear_property",
    "code_command_error",
    "create",
    "delete",
    "describe",
    "display_title",
    "display_titles",
    "live_child_count",
    "load_active_kind",
    "lock_code_allocation",
    "lock_collection",
    "lock_collection_lifecycle",
    "move",
    "remove_category",
    "remove_from_collection",
    "remove_tag",
    "remove_tags",
    "rename",
    "replace_properties_blob",
    "replace_user_core_field",
    "restore_deleted",
    "set_categories",
    "set_code",
    "set_collections",
    "set_container",
    "set_kind",
    "set_label_marking",
    "set_property",
    "tombstone_fields",
    "unarchive",
    "update_core",
]
