"""The catalogue command batch: one transaction, one idempotency key, one receipt.

Every command is a thin adapter over ``domain.node_commands``.  This module owns the
things a batch needs and a single REST route does not: reference resolution, one
deterministic lock order, per-command operation identities derived from the batch
operation, rollback that names the failing index, one projection per touched record
and a final-state receipt.
"""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, timedelta
from typing import Annotated, Literal

from fastapi import APIRouter, Header, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.api.command_support import command_context
from pandary.api.lineage_take import take_from_lot
from pandary.config import Settings
from pandary.db.models import Collection, Node, NodeKind, Taxon
from pandary.dependencies import CsrfPrincipal, DatabaseSession, Principal, SettingsDependency
from pandary.domain import loan_commands, record_codes
from pandary.domain import node_commands as commands
from pandary.domain.attributes import lock_attribute_definition_key
from pandary.domain.commands import CommandContext, CommandError, CommandOutcome
from pandary.domain.containment import is_container
from pandary.domain.loans import LOAN_PROPERTY_KEYS
from pandary.domain.locks import lock_containment
from pandary.domain.node_events import enqueue_subtree_reprojection
from pandary.domain.operations import (
    begin_idempotent_operation,
    complete_idempotent_operation,
    request_digest,
)
from pandary.domain.parts import LeftAs, fitted_within
from pandary.domain.projection import project_catalogue_nodes
from pandary.domain.stock import MAX_QUANTITY, QUANTITY_KEY, TO_BUY_KEY
from pandary.domain.stock_commands import change_quantity
from pandary.domain.tags import lock_tag_names
from pandary.domain.taxonomy import lock_category_tree

router = APIRouter(prefix="/catalogue", tags=["catalogue"])

COMMAND_LIMIT = 200
MAX_REFERENCE_LENGTH = 40
MAX_PROPERTY_KEY_LENGTH = 160


class CommandErrorResponse(BaseModel):
    """The single `detail` string a refused command batch responds with."""

    detail: str


TAG_LENGTH_LIMIT = 160
COLLECTION_NAME_LENGTH_LIMIT = 240
CATEGORY_KEY_LENGTH_LIMIT = 160


def _unique_list(values: list[str], *, label: str, limit: int) -> list[str]:
    cleaned: list[str] = []
    seen: set[str] = set()
    for value in values:
        item = value.strip()
        if not item:
            raise ValueError(f"A {label} must not be blank")
        if len(item) > limit:
            raise ValueError(f"A {label} must be at most {limit} characters")
        identity = item.casefold()
        if identity in seen:
            raise ValueError(f"Duplicate {label}: {item}")
        seen.add(identity)
        cleaned.append(item)
    return cleaned


class _Command(BaseModel):
    model_config = ConfigDict(extra="forbid")


class _VersionedCommand(_Command):
    expected_version: int | None = Field(default=None, ge=1)


class _NodeCommand(_VersionedCommand):
    """A command that addresses one existing record."""

    node: str


class CreateCommand(_Command):
    op: Literal["create"]
    ref: str | None = Field(
        default=None, min_length=1, max_length=MAX_REFERENCE_LENGTH, pattern=r"^[A-Za-z0-9_-]+$"
    )
    id: uuid.UUID | None = None
    name: str = Field(min_length=1, max_length=320)
    kind: str = Field(default="item", min_length=1, max_length=80)
    parent: str | None = None
    description: str | None = Field(default=None, max_length=100_000)
    container: bool = False
    code: str | None = Field(default=None, max_length=MAX_REFERENCE_LENGTH)
    promote_parent: bool = False
    as_part: bool = False


class RenameCommand(_NodeCommand):
    op: Literal["rename"]
    name: str = Field(min_length=1, max_length=320)


class DescribeCommand(_NodeCommand):
    op: Literal["describe"]
    description: str | None = Field(default=None, max_length=100_000)


class SetKindCommand(_NodeCommand):
    op: Literal["set_kind"]
    kind: str = Field(min_length=1, max_length=80)


class SetContainerCommand(_NodeCommand):
    op: Literal["set_container"]
    value: bool


class MoveCommand(_NodeCommand):
    op: Literal["move"]
    # An explicit null makes the record loose; an absent field is a client error.
    to: str | None
    promote_destination: bool = False
    as_part: bool = False
    reason: str | None = Field(default=None, max_length=320)

    @model_validator(mode="after")
    def fits_or_stores(self) -> MoveCommand:
        if self.as_part and self.promote_destination:
            raise ValueError("Something can have parts without holding other things")
        return self


class TakeCommand(_NodeCommand):
    """Some of a counted lot, as a record of its own."""

    op: Literal["take"]
    count: int = Field(default=1, ge=1, le=MAX_QUANTITY)
    ref: str | None = Field(
        default=None, min_length=1, max_length=MAX_REFERENCE_LENGTH, pattern=r"^[A-Za-z0-9_-]+$"
    )
    id: uuid.UUID | None = None
    # As with a move, null makes the new record loose and leaving it out is an error.
    to: str | None
    as_part: bool = False


class AssignCodeCommand(_NodeCommand):
    op: Literal["assign_code"]
    style: Literal["number", "prefixed"] | None = None
    prefix: str | None = Field(default=None, max_length=MAX_REFERENCE_LENGTH)
    if_missing: bool = False


class SetCodeCommand(_NodeCommand):
    op: Literal["set_code"]
    code: str = Field(min_length=1, max_length=MAX_REFERENCE_LENGTH)
    exact: bool = False


class ClearCodeCommand(_NodeCommand):
    op: Literal["clear_code"]


class SetPropertyCommand(_NodeCommand):
    op: Literal["set_property"]
    key: str = Field(min_length=1, max_length=MAX_PROPERTY_KEY_LENGTH)
    value: object
    unit: str | None = Field(default=None, max_length=40)
    expected_definition_revision: int | None = Field(default=None, ge=1)
    only_if_empty: bool = False


class ClearPropertyCommand(_NodeCommand):
    op: Literal["clear_property"]
    key: str = Field(min_length=1, max_length=MAX_PROPERTY_KEY_LENGTH)


class LendCommand(_NodeCommand):
    """Who has the record now. A date left out is cleared, also one from an earlier loan."""

    op: Literal["lend"]
    lent_to: str = Field(min_length=1, max_length=320)
    lent_on: date | None = None
    due_back: date | None = None

    @field_validator("lent_to")
    @classmethod
    def clean_borrower(cls, value: str) -> str:
        return _unique_list([value], label="name", limit=320)[0]


class ReturnCommand(_NodeCommand):
    op: Literal["return"]


class ChangeQuantityCommand(_NodeCommand):
    """Units used (negative) or added. The count never drops below 0."""

    op: Literal["change_quantity"]
    by: int = Field(ge=-MAX_QUANTITY, le=MAX_QUANTITY)

    @field_validator("by")
    @classmethod
    def refuse_zero(cls, value: int) -> int:
        if value == 0:
            raise ValueError("Say how many were used or added")
        return value


class AddTagsCommand(_NodeCommand):
    op: Literal["add_tags"]
    tags: list[str] = Field(min_length=1, max_length=50)

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, value: list[str]) -> list[str]:
        return _unique_list(value, label="tag", limit=TAG_LENGTH_LIMIT)


class RemoveTagsCommand(_NodeCommand):
    op: Literal["remove_tags"]
    tags: list[str] = Field(min_length=1, max_length=50)

    @field_validator("tags")
    @classmethod
    def clean_tags(cls, value: list[str]) -> list[str]:
        return _unique_list(value, label="tag", limit=TAG_LENGTH_LIMIT)


class SetCategoriesCommand(_NodeCommand):
    op: Literal["set_categories"]
    categories: list[str] = Field(default_factory=list, max_length=10)

    @field_validator("categories")
    @classmethod
    def clean_categories(cls, value: list[str]) -> list[str]:
        return _unique_list(value, label="category", limit=CATEGORY_KEY_LENGTH_LIMIT)


class _CategoryReferenceCommand(_NodeCommand):
    category: str

    @field_validator("category")
    @classmethod
    def clean_category(cls, value: str) -> str:
        return _unique_list([value], label="category", limit=CATEGORY_KEY_LENGTH_LIMIT)[0]


class AddCategoryCommand(_CategoryReferenceCommand):
    op: Literal["add_category"]


class RemoveCategoryCommand(_CategoryReferenceCommand):
    op: Literal["remove_category"]


class SetCollectionsCommand(_NodeCommand):
    op: Literal["set_collections"]
    collections: list[str] = Field(default_factory=list, max_length=50)

    @field_validator("collections")
    @classmethod
    def clean_collections(cls, value: list[str]) -> list[str]:
        return _unique_list(value, label="collection", limit=COLLECTION_NAME_LENGTH_LIMIT)


class _CollectionReferenceCommand(_NodeCommand):
    collection: str

    @field_validator("collection")
    @classmethod
    def clean_collection(cls, value: str) -> str:
        return _unique_list([value], label="collection", limit=COLLECTION_NAME_LENGTH_LIMIT)[0]


class AddToCollectionCommand(_CollectionReferenceCommand):
    op: Literal["add_to_collection"]


class RemoveFromCollectionCommand(_CollectionReferenceCommand):
    op: Literal["remove_from_collection"]


class ArchiveCommand(_NodeCommand):
    op: Literal["archive"]
    reason: LeftAs | None = None


class UnarchiveCommand(_NodeCommand):
    op: Literal["unarchive"]


class DeleteCommand(_NodeCommand):
    op: Literal["delete"]


class RestoreDeletedCommand(_NodeCommand):
    op: Literal["restore_deleted"]


class SetLabelMarkingCommand(_NodeCommand):
    op: Literal["set_label_marking"]
    marking: Literal["unrecorded", "printed", "handwritten"]


Command = Annotated[
    CreateCommand
    | RenameCommand
    | DescribeCommand
    | SetKindCommand
    | SetContainerCommand
    | MoveCommand
    | TakeCommand
    | AssignCodeCommand
    | SetCodeCommand
    | ClearCodeCommand
    | SetPropertyCommand
    | ClearPropertyCommand
    | LendCommand
    | ReturnCommand
    | ChangeQuantityCommand
    | AddTagsCommand
    | RemoveTagsCommand
    | SetCategoriesCommand
    | AddCategoryCommand
    | RemoveCategoryCommand
    | SetCollectionsCommand
    | AddToCollectionCommand
    | RemoveFromCollectionCommand
    | ArchiveCommand
    | UnarchiveCommand
    | DeleteCommand
    | RestoreDeletedCommand
    | SetLabelMarkingCommand,
    Field(discriminator="op"),
]


class CatalogueCommandBatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: uuid.UUID
    dry_run: bool = False
    commands: list[Command] = Field(min_length=1, max_length=COMMAND_LIMIT)


class CommandResult(BaseModel):
    index: int
    op: str
    node_id: uuid.UUID
    ref: str | None = None
    changed: bool
    summary: str
    code: str | None = None
    previous_code: str | None = None
    kept_confirmed: bool = False
    replaced_confirmed: bool = False
    replaced_suggestion: bool = False


class CommandNodeState(BaseModel):
    id: uuid.UUID
    title: str | None
    kind_key: str
    parent_id: uuid.UUID | None
    version: int
    previous_version: int | None = None
    code: str | None
    is_container: bool
    is_part: bool = False
    record_state: str
    archived: bool
    left_as: LeftAs | None = None
    deleted: bool


class CatalogueCommandReceipt(BaseModel):
    operation_id: uuid.UUID
    dry_run: bool
    applied: bool
    results: list[CommandResult]
    nodes: list[CommandNodeState]


_RECEIPT_PATH = "/api/v1/catalogue/commands"
_RECEIPT_SCOPE = "workspace:catalogue-commands"


def _command_digest(request: CatalogueCommandBatch) -> bytes:
    return request_digest(
        json.dumps(
            request.model_dump(mode="json"),
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
    )


def _command_operation_id(batch_operation_id: uuid.UUID, index: int) -> uuid.UUID:
    return uuid.uuid5(batch_operation_id, f"command:{index}")


def _failure(index: int, command: Command, reason: str) -> str:
    return f"Command {index} ({command.op}) failed: {reason}"


def _http_failure(index: int, command: Command, error: CommandError) -> HTTPException:
    return HTTPException(status_code=error.status, detail=_failure(index, command, error.reason))


def _split_reference(value: str) -> tuple[Literal["id", "code", "ref"], str]:
    if value.startswith("code:"):
        return "code", value[len("code:") :]
    if value.startswith("ref:"):
        return "ref", value[len("ref:") :]
    return "id", value


def _referenced_nodes(command: Command) -> list[str]:
    if isinstance(command, CreateCommand):
        return [command.parent] if command.parent is not None else []
    references = [command.node]
    if isinstance(command, MoveCommand | TakeCommand) and command.to is not None:
        references.append(command.to)
    return references


def _referenced_categories(command: Command) -> list[str]:
    if isinstance(command, (AddCategoryCommand, RemoveCategoryCommand)):
        return [command.category]
    if isinstance(command, SetCategoriesCommand):
        return list(command.categories)
    return []


def _referenced_collections(command: Command) -> list[str]:
    if isinstance(command, (AddToCollectionCommand, RemoveFromCollectionCommand)):
        return [command.collection]
    if isinstance(command, SetCollectionsCommand):
        return list(command.collections)
    return []


def _can_allocate_code(commands: Sequence[Command]) -> bool:
    """Whether any command may take a record-code number or custom key."""

    for command in commands:
        if isinstance(
            command,
            CreateCommand | AssignCodeCommand | SetCodeCommand | SetKindCommand,
        ):
            return True
        if isinstance(command, SetContainerCommand) and command.value:
            return True
        if isinstance(command, MoveCommand) and command.promote_destination:
            return True
        if isinstance(command, CreateCommand) and command.promote_parent:
            return True
    return False


def _integrity_reason(error: IntegrityError) -> str:
    """Only the containment trigger is a cycle; everything else is a conflict."""

    diagnostics = getattr(error.orig, "diag", None)
    message = getattr(diagnostics, "message_primary", None) or str(error.orig)
    if "containment cycle detected" in message:
        return "the move would put a record inside itself"
    return "the change conflicts with existing data"


async def _load_node_by_reference(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    raw: str,
) -> Node:
    kind, value = _split_reference(raw)
    node_id: uuid.UUID | None = None
    if kind == "code":
        resolved = await record_codes.resolve_code(session, workspace_id, value)
        node_id = resolved.node_id if resolved is not None else None
    elif kind == "id":
        try:
            node_id = uuid.UUID(value)
        except ValueError:
            node_id = None
    if node_id is None:
        raise CommandError(422, f"Unknown record reference: {raw}")
    node = await session.scalar(
        select(Node).where(Node.workspace_id == workspace_id, Node.id == node_id)
    )
    if node is None:
        raise CommandError(422, f"Unknown record reference: {raw}")
    return node


async def _resolve_category(session: AsyncSession, *, workspace_id: uuid.UUID, raw: str) -> Taxon:
    await lock_category_tree(session, workspace_id)
    try:
        category_id: uuid.UUID | None = uuid.UUID(raw)
    except ValueError:
        category_id = None
    query = select(Taxon).where(Taxon.workspace_id == workspace_id)
    query = (
        query.where(Taxon.id == category_id)
        if category_id is not None
        else query.where(Taxon.stable_key == raw)
    )
    category = await session.scalar(query.with_for_update())
    if (
        category is None
        or category.archived_at is not None
        or category.governance_state != "governed"
    ):
        raise CommandError(422, f"Unknown or inactive category: {raw}")
    return category


async def _resolve_collection(
    session: AsyncSession, *, workspace_id: uuid.UUID, raw: str
) -> Collection:
    try:
        collection_id: uuid.UUID | None = uuid.UUID(raw)
    except ValueError:
        collection_id = None
    if collection_id is not None:
        collection = await session.scalar(
            select(Collection)
            .where(Collection.workspace_id == workspace_id, Collection.id == collection_id)
            .with_for_update()
        )
        if collection is None or collection.archived_at is not None:
            raise CommandError(422, f"Unknown or inactive collection: {raw}")
        return collection
    name = raw.strip()
    if not name:
        raise CommandError(422, "A collection name must not be blank")
    matches = list(
        await session.scalars(
            select(Collection)
            .where(
                Collection.workspace_id == workspace_id,
                func.lower(Collection.display_name) == name.lower(),
            )
            .with_for_update()
        )
    )
    active = [collection for collection in matches if collection.archived_at is None]
    if not active:
        raise CommandError(422, f"Unknown or inactive collection: {raw}")
    if len(active) > 1:
        # Wildcards are not a name: an ambiguous name has no safe answer.
        raise CommandError(422, f"Several collections are named '{raw}'; use the collection id")
    return active[0]


class _BatchState:
    """Resolved and locked records for the duration of one batch."""

    def __init__(self, context: CommandContext) -> None:
        self.context = context
        self.nodes: dict[uuid.UUID, Node] = {}
        self.locked_versions: dict[uuid.UUID, int] = {}
        self.resolved_references: dict[str, uuid.UUID] = {}
        self.created: dict[str, Node] = {}
        self.created_ids: set[uuid.UUID] = set()
        self.categories: dict[str, Taxon] = {}
        self.collections: dict[str, Collection] = {}

    def add_created(self, node: Node, *, ref: str | None) -> None:
        if ref is not None:
            self.created[ref] = node
        self.created_ids.add(node.id)
        self.nodes[node.id] = node

    def node_for(self, raw: str) -> Node:
        kind, value = _split_reference(raw)
        if kind == "ref":
            node = self.created.get(value)
            if node is None:
                raise CommandError(422, f"Unknown record reference: {raw}")
            return node
        node_id = self.resolved_references.get(raw)
        if node_id is None and kind == "id":
            try:
                node_id = uuid.UUID(value)
            except ValueError as error:
                raise CommandError(422, f"Unknown record reference: {raw}") from error
        if node_id is None:
            raise CommandError(422, f"Unknown record reference: {raw}")
        node = self.nodes.get(node_id)
        if node is None:
            raise CommandError(422, f"Unknown record reference: {raw}")
        return node


async def _resolve_batch(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    request: CatalogueCommandBatch,
    context: CommandContext,
) -> _BatchState:
    state = _BatchState(context)
    declared_refs: set[str] = set()
    node_references: list[tuple[int, Command, str]] = []
    category_references: list[tuple[int, Command, str]] = []
    collection_references: list[tuple[int, Command, str]] = []
    for index, command in enumerate(request.commands):
        for raw in _referenced_nodes(command):
            reference_kind, value = _split_reference(raw)
            if reference_kind == "ref":
                if value not in declared_refs:
                    raise _http_failure(
                        index, command, CommandError(422, f"Unknown record reference: {raw}")
                    )
            else:
                node_references.append((index, command, raw))
        if isinstance(command, CreateCommand | TakeCommand) and command.ref is not None:
            if command.ref in declared_refs:
                raise _http_failure(
                    index,
                    command,
                    CommandError(422, f"Duplicate record reference: {command.ref}"),
                )
            declared_refs.add(command.ref)
        category_references.extend((index, command, raw) for raw in _referenced_categories(command))
        collection_references.extend(
            (index, command, raw) for raw in _referenced_collections(command)
        )

    # Global lock order for a batch: category tree, collection lifecycle,
    # collection rows, attribute keys (sorted), code allocation, node rows
    # (sorted by id), containment (only when a command can insert or move a node),
    # tag keys (sorted by normalized name), labels, counter rows.  Every advisory
    # lock is taken before the first node lock, except containment and tag keys,
    # which follow the node rows because triggers and tag resolution would take
    # them during command execution; pre-locking them here keeps batches and
    # imports in the same containment-before-tags order.
    operations = {command.op for command in request.commands}
    if operations & {"add_category", "remove_category", "set_categories"}:
        await lock_category_tree(session, workspace_id)
    if operations & {"set_collections", "add_to_collection", "remove_from_collection"}:
        await commands.lock_collection_lifecycle(context)
    for reference_index, reference_command, raw in category_references:
        try:
            state.categories[raw] = await _resolve_category(
                session, workspace_id=workspace_id, raw=raw
            )
        except CommandError as error:
            raise _http_failure(reference_index, reference_command, error) from error
    for reference_index, reference_command, raw in collection_references:
        try:
            state.collections[raw] = await _resolve_collection(
                session, workspace_id=workspace_id, raw=raw
            )
        except CommandError as error:
            raise _http_failure(reference_index, reference_command, error) from error
    attribute_keys = sorted(
        {
            command.key
            for command in request.commands
            if isinstance(command, SetPropertyCommand | ClearPropertyCommand)
        }
        | (LOAN_PROPERTY_KEYS if operations & {"lend", "return"} else set())
        | ({QUANTITY_KEY, TO_BUY_KEY} if operations & {"change_quantity", "take"} else set())
    )
    for attribute_key in attribute_keys:
        await lock_attribute_definition_key(
            session, workspace_id=workspace_id, stable_key=attribute_key
        )
    if _can_allocate_code(request.commands):
        await commands.lock_code_allocation(context)

    resolved: dict[uuid.UUID, Node] = {}
    for reference_index, reference_command, raw in node_references:
        try:
            node = await _load_node_by_reference(session, workspace_id=workspace_id, raw=raw)
        except CommandError as error:
            raise _http_failure(reference_index, reference_command, error) from error
        resolved[node.id] = node
        state.resolved_references[raw] = node.id
    # Archiving and restoring take the fitted parts along, so they are locked in the same order.
    for thing_id in {
        state.resolved_references[raw]
        for _index, command, raw in node_references
        if isinstance(command, ArchiveCommand | UnarchiveCommand)
    }:
        for part in await fitted_within(
            session,
            workspace_id=workspace_id,
            node_ids=[thing_id],
            archived_at=resolved[thing_id].archived_at,
        ):
            resolved[part.id] = part
    for node_id in sorted(resolved):
        locked = await session.scalar(
            select(Node)
            .where(Node.workspace_id == workspace_id, Node.id == node_id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if locked is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="A referenced record disappeared while the batch was starting",
            )
        state.nodes[node_id] = locked
        state.locked_versions[node_id] = locked.version
    if operations & {"create", "move", "take"}:
        await lock_containment(session, workspace_id=workspace_id)
    tag_names = [
        name
        for command in request.commands
        if isinstance(command, AddTagsCommand)
        for name in command.tags
    ]
    if tag_names:
        await lock_tag_names(session, workspace_id=workspace_id, names=tag_names)
    return state


def _check_expected_version(command: Command, state: _BatchState, node: Node) -> None:
    expected = getattr(command, "expected_version", None)
    if expected is None or node.id in state.created_ids:
        # A record created earlier in the batch has no earlier snapshot to compare.
        return
    current = state.locked_versions.get(node.id, node.version)
    if expected != current:
        raise CommandError(
            409, f"version conflict on {node.id}: expected {expected}, current {current}"
        )


async def _execute_command(
    index: int,
    command: Command,
    state: _BatchState,
    *,
    grace_days: int,
) -> tuple[Node, CommandOutcome, str | None]:
    ctx = CommandContext(
        session=state.context.session,
        workspace_id=state.context.workspace_id,
        actor_account_id=state.context.actor_account_id,
        device_id=state.context.device_id,
        operation_id=_command_operation_id(state.context.operation_id, index),
        # One moment after the other: what an archive takes along is told by its time.
        now=state.context.now + timedelta(microseconds=index),
    )
    if isinstance(command, CreateCommand):
        parent = state.node_for(command.parent) if command.parent is not None else None
        node, outcome = await commands.create(
            ctx,
            name=command.name,
            kind_key=command.kind,
            node_id=command.id,
            description=command.description,
            container=command.container,
            code=command.code,
            parent=parent,
            promote_parent=command.promote_parent,
            strict_parent=True,
            as_part=command.as_part,
        )
        state.add_created(node, ref=command.ref)
        return node, outcome, command.ref

    node = state.node_for(command.node)
    if node.deleted_at is not None and not isinstance(command, RestoreDeletedCommand):
        raise CommandError(422, "The record is deleted")
    _check_expected_version(command, state, node)
    if isinstance(command, TakeCommand):
        taken, outcome = await take_from_lot(
            ctx,
            node,
            count=command.count,
            node_id=command.id,
            destination=state.node_for(command.to) if command.to is not None else None,
            as_part=command.as_part,
        )
        state.add_created(taken, ref=command.ref)
        return taken, outcome, command.ref
    if isinstance(command, RenameCommand):
        return node, await commands.rename(ctx, node, name=command.name), None
    if isinstance(command, DescribeCommand):
        return node, await commands.describe(ctx, node, description=command.description), None
    if isinstance(command, SetKindCommand):
        return node, await commands.set_kind(ctx, node, kind_key=command.kind), None
    if isinstance(command, SetContainerCommand):
        return node, await commands.set_container(ctx, node, value=command.value), None
    if isinstance(command, MoveCommand):
        destination = state.node_for(command.to) if command.to is not None else None
        return (
            node,
            await commands.move(
                ctx,
                node,
                destination=destination,
                promote_destination=command.promote_destination,
                reason=command.reason,
                strict_destination=True,
                as_part=command.as_part,
            ),
            None,
        )
    if isinstance(command, AssignCodeCommand):
        return (
            node,
            await commands.assign_code(
                ctx,
                node,
                style=command.style,
                prefix=command.prefix,
                if_missing=command.if_missing,
            ),
            None,
        )
    if isinstance(command, SetCodeCommand):
        return (
            node,
            await commands.set_code(ctx, node, code=command.code, exact=command.exact),
            None,
        )
    if isinstance(command, ClearCodeCommand):
        return node, await commands.clear_code(ctx, node), None
    if isinstance(command, SetPropertyCommand):
        await loan_commands.refuse_half_a_loan(
            ctx,
            node,
            key=command.key,
            value=command.value,
            only_if_empty=command.only_if_empty,
        )
        return (
            node,
            await commands.set_property(
                ctx,
                node,
                key=command.key,
                value=command.value,
                unit=command.unit,
                expected_definition_revision=command.expected_definition_revision,
                only_if_empty=command.only_if_empty,
            ),
            None,
        )
    if isinstance(command, ClearPropertyCommand):
        await loan_commands.refuse_half_a_loan(ctx, node, key=command.key)
        return node, await commands.clear_property(ctx, node, key=command.key), None
    if isinstance(command, LendCommand):
        return (
            node,
            await loan_commands.lend(
                ctx,
                node,
                lent_to=command.lent_to,
                lent_on=command.lent_on,
                due_back=command.due_back,
            ),
            None,
        )
    if isinstance(command, ReturnCommand):
        return node, await loan_commands.return_loan(ctx, node), None
    if isinstance(command, ChangeQuantityCommand):
        return node, await change_quantity(ctx, node, by=command.by), None
    if isinstance(command, AddTagsCommand):
        return node, await commands.add_tags(ctx, node, names=command.tags), None
    if isinstance(command, RemoveTagsCommand):
        return node, await commands.remove_tags(ctx, node, names=command.tags), None
    if isinstance(command, SetCategoriesCommand):
        return (
            node,
            await commands.set_categories(
                ctx, node, categories=[state.categories[raw] for raw in command.categories]
            ),
            None,
        )
    if isinstance(command, AddCategoryCommand):
        return (
            node,
            await commands.add_category(ctx, node, category=state.categories[command.category]),
            None,
        )
    if isinstance(command, RemoveCategoryCommand):
        return (
            node,
            await commands.remove_category(ctx, node, category=state.categories[command.category]),
            None,
        )
    if isinstance(command, SetCollectionsCommand):
        return (
            node,
            await commands.set_collections(
                ctx, node, collections=[state.collections[raw] for raw in command.collections]
            ),
            None,
        )
    if isinstance(command, AddToCollectionCommand):
        return (
            node,
            await commands.add_to_collection(
                ctx, node, collection=state.collections[command.collection]
            ),
            None,
        )
    if isinstance(command, RemoveFromCollectionCommand):
        return (
            node,
            await commands.remove_from_collection(
                ctx, node, collection=state.collections[command.collection]
            ),
            None,
        )
    if isinstance(command, ArchiveCommand):
        return node, await commands.archive(ctx, node, reason=command.reason), None
    if isinstance(command, UnarchiveCommand):
        return node, await commands.unarchive(ctx, node), None
    if isinstance(command, DeleteCommand):
        return node, await commands.delete(ctx, node, grace_days=grace_days), None
    if isinstance(command, RestoreDeletedCommand):
        return node, await commands.restore_deleted(ctx, node), None
    if isinstance(command, SetLabelMarkingCommand):
        _label, marking_outcome = await commands.set_label_marking(
            ctx, node, marking=command.marking
        )
        return node, marking_outcome, None
    raise CommandError(422, "Unsupported command")


def _touched_ids(results: Sequence[CommandResult], state: _BatchState) -> list[uuid.UUID]:
    touched = {result.node_id for result in results} | state.created_ids
    touched |= {
        node_id
        for node_id, node in state.nodes.items()
        if node.version != state.locked_versions.get(node_id, node.version)
    }
    return sorted(touched)


async def _node_states(
    state: _BatchState, *, workspace_id: uuid.UUID, node_ids: Sequence[uuid.UUID]
) -> list[CommandNodeState]:
    session = state.context.session
    nodes: list[Node] = []
    for node_id in node_ids:
        node = state.nodes.get(node_id)
        if node is not None:
            nodes.append(node)
    if not nodes:
        return []
    kinds = {
        kind.id: kind
        for kind in await session.scalars(
            select(NodeKind).where(
                NodeKind.workspace_id == workspace_id,
                NodeKind.id.in_({node.kind_id for node in nodes}),
            )
        )
    }
    codes = await record_codes.current_codes(session, workspace_id, [node.id for node in nodes])
    titles = await commands.display_titles(state.context, nodes)
    return [
        CommandNodeState(
            id=node.id,
            title=titles.get(node.id),
            kind_key=kinds[node.kind_id].stable_key if node.kind_id in kinds else "",
            parent_id=node.parent_id,
            version=node.version,
            previous_version=state.locked_versions.get(node.id),
            code=codes.get(node.id),
            is_container=(
                is_container(node, kinds[node.kind_id])
                if node.kind_id in kinds
                else node.holds_items
            ),
            is_part=node.is_part,
            record_state=node.record_state,
            archived=node.archived_at is not None,
            left_as=node.left_as,
            deleted=node.deleted_at is not None,
        )
        for node in nodes
    ]


@dataclass(frozen=True, slots=True)
class RecordBefore:
    """What a batch found, for taking it back later."""

    parent_id: uuid.UUID | None
    is_part: bool
    name: str | None
    archived: bool
    left_as: str | None


@dataclass(frozen=True, slots=True)
class AppliedBatch:
    receipt: CatalogueCommandReceipt
    #: Which record each identifier or code in the batch stood for.
    references: dict[str, uuid.UUID]
    before: dict[uuid.UUID, RecordBefore]


async def apply_command_batch(
    session: AsyncSession,
    *,
    principal: Principal,
    request: CatalogueCommandBatch,
    settings: Settings,
) -> AppliedBatch:
    """Run a batch in the caller's transaction, which the caller commits or rolls back."""

    context = command_context(session, principal, operation_id=request.operation_id)
    state = await _resolve_batch(
        session,
        workspace_id=principal.workspace_id,
        request=request,
        context=context,
    )
    before = {
        node.id: RecordBefore(
            parent_id=node.parent_id,
            is_part=node.is_part,
            name=node.provisional_name,
            archived=node.archived_at is not None,
            left_as=node.left_as,
        )
        for node in state.nodes.values()
    }
    results: list[CommandResult] = []
    # One event per record: the outbox key is (node, version), so a record
    # added by two commands would collide and fail the transaction.
    subtree_nodes: dict[uuid.UUID, Node] = {}
    for index, command in enumerate(request.commands):
        try:
            node, outcome, reference = await _execute_command(
                index,
                command,
                state,
                grace_days=settings.node_tombstone_grace_days,
            )
        except CommandError as error:
            raise _http_failure(index, command, error) from error
        if outcome.reproject_subtree:
            subtree_nodes[node.id] = node
        code = outcome.details.get("code")
        previous_code = outcome.details.get("previous_code")
        results.append(
            CommandResult(
                index=index,
                op=command.op,
                node_id=node.id,
                ref=reference,
                changed=outcome.changed,
                summary=outcome.summary,
                code=code if isinstance(code, str) else None,
                previous_code=previous_code if isinstance(previous_code, str) else None,
                kept_confirmed=outcome.kept_confirmed,
                replaced_confirmed=outcome.replaced_confirmed,
                replaced_suggestion=outcome.replaced_suggestion,
            )
        )
        try:
            # Flush per command so a cycle trigger names the failing index.
            await session.flush()
        except IntegrityError as error:
            raise _http_failure(
                index,
                command,
                CommandError(409, _integrity_reason(error)),
            ) from error
    node_ids = _touched_ids(results, state)
    node_states = await _node_states(state, workspace_id=principal.workspace_id, node_ids=node_ids)
    receipt = CatalogueCommandReceipt(
        operation_id=request.operation_id,
        dry_run=request.dry_run,
        applied=not request.dry_run,
        results=results,
        nodes=node_states,
    )
    batch = AppliedBatch(receipt, references=state.resolved_references, before=before)
    if request.dry_run:
        return batch
    for subtree_node in subtree_nodes.values():
        enqueue_subtree_reprojection(
            session, workspace_id=principal.workspace_id, node=subtree_node
        )
    await project_catalogue_nodes(
        session,
        workspace_id=principal.workspace_id,
        node_ids=node_ids,
        source_versions={node_id: state.nodes[node_id].version for node_id in node_ids},
    )
    return batch


@router.post(
    "/commands",
    response_model=CatalogueCommandReceipt,
    responses={
        status.HTTP_409_CONFLICT: {"model": CommandErrorResponse},
        status.HTTP_422_UNPROCESSABLE_CONTENT: {"model": CommandErrorResponse},
    },
)
async def run_catalogue_commands(
    request: CatalogueCommandBatch,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        max_length=128,
        json_schema_extra={"format": "uuid"},
    ),
) -> CatalogueCommandReceipt:
    # The body operation_id is the durable identity of the batch, so the header is
    # accepted for clients that send both but never overrides the body.
    """Apply 1-200 catalogue commands in one transaction.

    ``expected_version`` is compared with the record's version **as it was when the
    batch started**, not with the version left by an earlier command in the same
    batch, so several commands may target one record with the same expected version.
    A record created earlier in the same batch has no earlier version, so its
    ``expected_version`` is not compared.
    A failure rolls back the whole batch and names the failing index and operation.
    ``dry_run`` executes and rolls back, returning the same receipt with
    ``applied`` false.
    """

    del idempotency_key
    attempt = None
    if not request.dry_run:
        attempt = await begin_idempotent_operation(
            session,
            workspace_id=principal.workspace_id,
            scope_key=_RECEIPT_SCOPE,
            idempotency_key=str(request.operation_id),
            http_method="POST",
            request_path=_RECEIPT_PATH,
            digest=_command_digest(request),
        )
        if attempt.replay_body is not None:
            return CatalogueCommandReceipt.model_validate(attempt.replay_body)

    try:
        batch = await apply_command_batch(
            session, principal=principal, request=request, settings=settings
        )
        if request.dry_run:
            await session.rollback()
            return batch.receipt
        if attempt is not None:
            complete_idempotent_operation(
                attempt,
                response_status=status.HTTP_200_OK,
                response_body=batch.receipt.model_dump(mode="json"),
                resource_type="catalogue_command_batch",
                resource_id=request.operation_id,
            )
        await session.commit()
        return batch.receipt
    except HTTPException:
        await session.rollback()
        raise
