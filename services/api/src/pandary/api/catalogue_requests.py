"""Requests: what somebody asked for with a capture, an assistant's plan, and the answer.

An assistant only ever prepares.  It says which records are meant; the server turns that
into catalogue commands, runs them as a preview and describes what would change.  A
person reads that and runs it, sends it back with a few words, or drops the request.

What the person read is what happens.  Every change has a line in the server's words, a
command that changed nothing in the preview is left out of the plan, and a run that
reaches a record the preview did not reach is taken back.
"""

from __future__ import annotations

import uuid
from collections.abc import Callable, Collection, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any, Literal, cast

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter, field_validator
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.api.catalogue_commands import (
    AppliedBatch,
    ArchiveCommand,
    AssignCodeCommand,
    CatalogueCommandBatch,
    CatalogueCommandReceipt,
    ClearCodeCommand,
    Command,
    CommandResult,
    CreateCommand,
    DeleteCommand,
    DescribeCommand,
    LendCommand,
    MoveCommand,
    RemoveTagsCommand,
    RenameCommand,
    RestoreDeletedCommand,
    SetCategoriesCommand,
    SetCodeCommand,
    SetCollectionsCommand,
    SetPropertyCommand,
    TakeCommand,
    UnarchiveCommand,
    _load_node_by_reference,
    apply_command_batch,
)
from pandary.api.locations import _effective_representatives
from pandary.db.models import (
    Account,
    CatalogueRequest,
    IngestionEntry,
    IntegrationToken,
    MediaAsset,
    Node,
    NodeFieldValue,
    Observation,
    ObservationMedia,
    TranscriptionJob,
    UploadSession,
)
from pandary.dependencies import (
    CsrfPrincipal,
    DatabaseSession,
    Principal,
    PrincipalDependency,
    SettingsDependency,
)
from pandary.domain.commands import CommandError
from pandary.domain.display_titles import resolve_display_titles
from pandary.domain.node_events import record_node_change
from pandary.domain.projection import project_catalogue_nodes
from pandary.domain.record_codes import current_codes
from pandary.domain.stock import MAX_QUANTITY, QUANTITY_KEY
from pandary.domain.stock_commands import (
    confirmed_quantities,
    suggested_counts,
)
from pandary.processing.scheduling import expected_upload_count
from pandary.texts import message_of, phrase

router = APIRouter(prefix="/requests", tags=["requests"])

RequestState = Literal["waiting", "ready", "done"]
MAX_PARTS = 50
#: A longer line would not be read before somebody says yes.
MAX_LINE = 1_000
_COMMAND: TypeAdapter[Command] = TypeAdapter(Command)


class PlanPart(BaseModel):
    """One thing the person named, and the record it is."""

    model_config = ConfigDict(extra="forbid")

    said: str = Field(min_length=1, max_length=200, description="What the person called it.")
    node: str = Field(description="The record it is: a UUID or code:<code>.")
    count: int = Field(
        default=1, ge=1, le=MAX_QUANTITY, description="How many of a counted lot are used."
    )
    sure: bool = Field(
        default=True, description="False if this is only the best guess; name others then."
    )
    others: list[str] = Field(
        default_factory=list, max_length=3, description="Records it could be instead, best first."
    )


class RequestPlan(BaseModel):
    """What an assistant proposes to do."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1, description="The version of the request that was read.")
    summary: str = Field(
        min_length=1, max_length=300, description="One plain sentence for the person who asked."
    )
    name: str | None = Field(
        default=None, min_length=1, max_length=320, description="A name for the photographed thing."
    )
    place: str | None = Field(
        default=None,
        description="Where the photographed thing goes. Leave it out if it stays where it is.",
    )
    parts: list[PlanPart] = Field(
        default_factory=list,
        max_length=MAX_PARTS,
        description="What the photographed thing is made of. The server takes them out and fits "
        "them; do not repeat them as commands.",
    )
    commands: list[Command] = Field(
        default_factory=list,
        max_length=100,
        description="Anything else that was asked for, as catalogue commands.",
    )

    @field_validator("summary", "name")
    @classmethod
    def one_line(cls, value: str | None) -> str | None:
        if value is None:
            return None
        cleaned = " ".join(value.split())
        if not cleaned:
            raise ValueError("Must not be blank")
        return cleaned

    @field_validator("commands")
    @classmethod
    def can_be_shown(cls, value: list[Command]) -> list[Command]:
        """Only what fits in one line each, for the person who decides."""

        for command in value:
            if isinstance(command, DeleteCommand | RestoreDeletedCommand):
                raise ValueError("A plan cannot delete anything; archive it instead")
            if isinstance(command, SetCategoriesCommand | SetCollectionsCommand):
                raise ValueError(f"A plan cannot use {command.op}; add or remove them one by one")
            if getattr(command, "promote_destination", False) or getattr(
                command, "promote_parent", False
            ):
                raise ValueError("Let the place hold things first, with set_container")
            if isinstance(command, CreateCommand) and command.code is not None:
                raise ValueError("Give a new record its code with set_code")
        return value


class RequestRecord(BaseModel):
    id: uuid.UUID
    title: str | None
    code: str | None
    photo_id: uuid.UUID | None
    #: The record it is in now, or None if it is loose.
    place: str | None
    #: How many somebody confirmed; only ``count`` of them are taken.
    quantity: int | None


class RequestPartView(BaseModel):
    said: str
    sure: bool
    count: int
    record: RequestRecord
    others: list[RequestRecord]


class RequestChange(BaseModel):
    """Something else that would change, in the server's words."""

    #: None for something the plan makes; the words name it then.
    record: RequestRecord | None
    what: str


class RequestPlanView(BaseModel):
    summary: str
    name: str | None
    place: str | None
    parts: list[RequestPartView]
    also: list[RequestChange]
    prepared_by: str | None
    prepared_at: datetime | None


class RequestView(BaseModel):
    id: uuid.UUID
    state: RequestState
    version: int
    created_at: datetime
    asked_by: str | None
    record: RequestRecord
    photo_ids: list[uuid.UUID]
    recording_ids: list[uuid.UUID]
    #: What was typed and what was heard in the recordings.
    words: str
    #: A phone still sends photos or recordings, or the server still listens to one.
    arriving: bool
    feedback: str | None
    plan: RequestPlanView | None
    answered_at: datetime | None
    can_undo: bool


class RequestList(BaseModel):
    items: list[RequestView]


class RequestAnswer(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)


class RequestRun(RequestAnswer):
    #: For a part, by its position: which of its other records it is.
    picks: dict[int, uuid.UUID] = Field(default_factory=dict, max_length=MAX_PARTS)


class RequestReturn(RequestAnswer):
    words: str = Field(min_length=1, max_length=2_000)


@router.get("", response_model=RequestList)
async def list_requests(
    principal: PrincipalDependency,
    session: DatabaseSession,
    state: RequestState | None = None,
    node_id: uuid.UUID | None = None,
    limit: int = Query(default=50, ge=1, le=100),
) -> RequestList:
    """Requests that are not done, oldest first; ``state`` or ``node_id`` narrow it."""

    query = _live(principal.workspace_id)
    if state is not None:
        query = query.where(CatalogueRequest.state == state)
    elif node_id is None:
        query = query.where(CatalogueRequest.state != "done")
    if node_id is None:
        query = query.where(Node.archived_at.is_(None))
    else:
        query = query.where(CatalogueRequest.node_id == node_id)
    rows = await session.scalars(
        query.order_by(CatalogueRequest.created_at, CatalogueRequest.id).limit(limit)
    )
    return RequestList(items=await _views(session, principal.workspace_id, list(rows)))


@router.get("/{request_id}", response_model=RequestView)
async def get_request(
    request_id: uuid.UUID, principal: PrincipalDependency, session: DatabaseSession
) -> RequestView:
    return await _view(session, await _load(session, principal.workspace_id, request_id))


@router.post("/{request_id}/plan", response_model=RequestView)
async def propose_plan(
    request_id: uuid.UUID,
    plan: RequestPlan,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> RequestView:
    """Hand in a plan. Nothing changes until a person has read it and said yes."""

    asked = await _load(session, principal.workspace_id, request_id)
    _require(asked, plan.expected_version, "waiting")
    node_id = asked.node_id
    batch = await _batch(
        session, principal.workspace_id, node_id, _raw_plan(plan), operation_id=uuid.uuid7()
    )
    try:
        preview = await apply_command_batch(
            session,
            principal=principal,
            request=batch.model_copy(update={"dry_run": True}),
            settings=settings,
        )
    finally:
        await session.rollback()
    stored, named = await _stored_plan(session, principal.workspace_id, node_id, plan, preview)
    # Somebody may delete one of them for good right now. That takes records before requests
    # too, so either it is over by now or it finds this plan.
    there = await session.scalars(
        select(Node.id)
        .where(
            Node.workspace_id == principal.workspace_id,
            Node.id.in_(named),
            Node.deleted_at.is_(None),
        )
        .order_by(Node.id)
        .with_for_update(read=True, key_share=True)
    )
    if set(there) != named:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="One of the records has just been deleted"
        )

    asked = await _load(session, principal.workspace_id, request_id, lock=True)
    _require(asked, plan.expected_version, "waiting")
    asked.plan = stored
    asked.plan_node_ids = sorted(named)
    asked.state = "ready"
    asked.version += 1
    # It can name a record that this plan does not.
    asked.feedback = None
    asked.prepared_at = datetime.now(UTC)
    asked.prepared_by = await session.scalar(
        select(IntegrationToken.name).where(IntegrationToken.session_id == principal.session_id)
    )
    await session.commit()
    return await _view(session, asked)


@router.post("/{request_id}/do", response_model=RequestView)
async def do_request(
    request_id: uuid.UUID,
    answer: RequestRun,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> RequestView:
    """Run the plan as the person who said yes: all of it, or none."""

    asked = await _load(session, principal.workspace_id, request_id, lock=True)
    if asked.state == "done" and asked.version == answer.expected_version + 1:
        # The same press sent again, because its answer got lost.
        return await _view(session, asked)
    _require(asked, answer.expected_version, "ready")
    plan = _with_picks(asked.plan or {}, answer.picks)
    try:
        batch = await _batch(
            session,
            principal.workspace_id,
            asked.node_id,
            plan,
            operation_id=uuid.uuid5(asked.id, f"do:{asked.version}"),
        )
        applied = await apply_command_batch(
            session, principal=principal, request=batch, settings=settings
        )
        _only(applied.receipt, {str(asked.node_id), *plan["touches"]})
    except HTTPException as error:
        await session.rollback()
        if error.status_code not in (404, 409, 422):
            raise
        # The catalogue went on. Nothing was done, and an assistant looks at it again.
        asked = await _load(session, principal.workspace_id, request_id, lock=True)
        _require(asked, answer.expected_version, "ready")
        named = asked.plan_node_ids
        reason = message_of(error.detail)
        _back_to_waiting(asked, f"The plan no longer fits the catalogue: {reason}")
        # The reason can name one of them.
        asked.plan_node_ids = named
        await session.commit()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={"code": "request_plan_outdated", "message": reason},
        ) from error
    await _mark_ready(session, principal, asked.node_id, batch.operation_id)
    asked.plan = plan
    asked.undo = await _undo(session, principal.workspace_id, asked.node_id, batch, applied)
    asked.plan_node_ids = sorted(
        {
            *asked.plan_node_ids,
            *(node.id for node in applied.receipt.nodes),
            *(before.parent_id for before in applied.before.values() if before.parent_id),
        }
        - {asked.node_id}
    )
    asked.state = "done"
    asked.version += 1
    asked.feedback = None
    asked.answered_by_account_id = principal.account_id
    asked.answered_at = datetime.now(UTC)
    await session.commit()
    return await _view(session, asked)


@router.post("/{request_id}/undo", response_model=RequestView)
async def undo_request(
    request_id: uuid.UUID,
    answer: RequestAnswer,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> RequestView:
    """Take it all back, as long as nobody has changed one of the records since."""

    asked = await _load(session, principal.workspace_id, request_id, lock=True)
    _require(asked, answer.expected_version, "done")
    if not asked.undo:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="This cannot be taken back in one step"
        )
    batch = CatalogueCommandBatch.model_validate(
        {
            "operation_id": uuid.uuid5(asked.id, f"undo:{asked.version}"),
            "commands": asked.undo["commands"],
        }
    )
    try:
        applied = await apply_command_batch(
            session, principal=principal, request=batch, settings=settings
        )
        _only(applied.receipt, asked.undo["touches"])
    except HTTPException:
        await session.rollback()
        raise
    plan = dict(asked.plan or {})
    # What this request did and undid is no reason to refuse it the next time.
    versions = await session.execute(
        select(Node.id, Node.version).where(
            Node.workspace_id == principal.workspace_id,
            Node.id.in_(map(uuid.UUID, plan["versions"].keys() & set(asked.undo["touches"]))),
        )
    )
    plan["versions"] = plan["versions"] | {str(node_id): version for node_id, version in versions}
    asked.plan = plan
    asked.undo = None
    asked.state = "ready"
    asked.version += 1
    asked.answered_by_account_id = None
    asked.answered_at = None
    await session.commit()
    return await _view(session, asked)


@router.post("/{request_id}/return", response_model=RequestView)
async def return_request(
    request_id: uuid.UUID,
    answer: RequestReturn,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> RequestView:
    """Not like this: say what is wrong and let an assistant try again."""

    asked = await _load(session, principal.workspace_id, request_id, lock=True)
    _require(asked, answer.expected_version, "ready")
    _back_to_waiting(asked, answer.words.strip() or None)
    await session.commit()
    return await _view(session, asked)


@router.delete("/{request_id}", status_code=status.HTTP_204_NO_CONTENT)
async def drop_request(
    request_id: uuid.UUID,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    expected_version: int = Query(ge=1),
) -> Response:
    """Forget the request. The photo and the words stay on their record."""

    asked = await _load(session, principal.workspace_id, request_id, lock=True)
    _require(asked, expected_version, "waiting", "ready")
    await session.delete(asked)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


# Reading and checking


def _live(workspace_id: uuid.UUID) -> Any:
    return (
        select(CatalogueRequest)
        .join(
            Node,
            (Node.workspace_id == CatalogueRequest.workspace_id)
            & (Node.id == CatalogueRequest.node_id),
        )
        .where(
            CatalogueRequest.workspace_id == workspace_id,
            Node.deleted_at.is_(None),
        )
    )


async def _load(
    session: AsyncSession, workspace_id: uuid.UUID, request_id: uuid.UUID, *, lock: bool = False
) -> CatalogueRequest:
    query = _live(workspace_id).where(CatalogueRequest.id == request_id)
    if lock:
        query = query.with_for_update(of=CatalogueRequest).execution_options(populate_existing=True)
    asked: CatalogueRequest | None = await session.scalar(query)
    if asked is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Request not found")
    return asked


def _require(asked: CatalogueRequest, expected_version: int, *states: str) -> None:
    if asked.version != expected_version or asked.state not in states:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "version_conflict",
                "message": "The request changed in the meantime",
                "expected_version": expected_version,
                "current_version": asked.version,
            },
        )


def _back_to_waiting(asked: CatalogueRequest, feedback: str | None) -> None:
    asked.state = "waiting"
    asked.version += 1
    asked.plan = None
    asked.plan_node_ids = []
    asked.prepared_by = None
    asked.prepared_at = None
    asked.feedback = feedback


# From a plan to commands


def _raw_plan(plan: RequestPlan) -> dict[str, Any]:
    return plan.model_dump(mode="json", exclude={"expected_version"}) | {
        "commands": [_dump(command) for command in plan.commands]
    }


def _dump(command: Command) -> dict[str, Any]:
    # An unset field and an explicit null differ, for a move above all.
    return command.model_dump(mode="json", exclude_unset=True) | {"op": command.op}


def _with_picks(plan: Mapping[str, Any], picks: Mapping[int, uuid.UUID]) -> dict[str, Any]:
    """The plan with the records the person chose instead of the best guess."""

    parts = [dict(part) for part in plan.get("parts", [])]
    for position, node_id in picks.items():
        part = parts[position] if 0 <= position < len(parts) else None
        chosen = str(node_id)
        if part is None or chosen not in {part["node"], *part["others"]}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="That record is not one of the suggestions",
            )
        if chosen != part["node"]:
            part["others"] = [
                part["node"] if other == chosen else other for other in part["others"]
            ]
            part["node"] = chosen
        part["sure"] = True
    if len({part["node"] for part in parts}) < len(parts):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Two of the parts are the same record now; choose another one",
        )
    return {
        **plan,
        "parts": parts,
        "touches": sorted({*plan["touches"], *map(str, picks.values())}),
    }


def _only(receipt: CatalogueCommandReceipt, shown: Collection[str]) -> None:
    """Refuse a run that reached a record nobody was told about.

    A part fitted after the preview is archived with its whole, for example.
    """

    if any(
        node.previous_version not in (None, node.version) and str(node.id) not in shown
        for node in receipt.nodes
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="It would change more records now than it did when it was prepared",
        )


async def _batch(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    thing_id: uuid.UUID,
    plan: Mapping[str, Any],
    *,
    operation_id: uuid.UUID,
) -> CatalogueCommandBatch:
    """What the photographed thing becomes, then its parts, then the rest."""

    thing = str(thing_id)
    commands: list[dict[str, Any]] = []
    if plan.get("name"):
        commands.append({"op": "rename", "node": thing, "name": plan["name"]})
    if plan.get("place"):
        commands.append({"op": "move", "node": thing, "to": plan["place"], "reason": "Asked for"})
    parts = plan.get("parts", [])
    records = await _resolve(session, workspace_id, [part["node"] for part in parts])
    lots = await _lots(session, workspace_id, set(records.values()))
    used: set[uuid.UUID] = set()
    for part in parts:
        node_id = records[part["node"]]
        if node_id == thing_id or node_id in used:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=phrase(
                    "“{said}” needs a record of its own; count takes several of a lot",
                    said=part["said"],
                ),
            )
        used.add(node_id)
        fitting = lots.fitting(node_id, part["count"], said=part["said"])
        if fitting["op"] != "take" and part["node"] in plan.get("lots", ()):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=phrase(
                    "“{said}”: these are the last of the lot, so it would go in itself",
                    said=part["said"],
                ),
            )
        commands.append(
            {
                **fitting,
                "node": str(node_id),
                "to": thing,
                "as_part": True,
            }
        )
    commands.extend(plan.get("commands", []))
    if not commands:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="The plan does nothing"
        )
    versions = plan.get("versions", {})
    return CatalogueCommandBatch(
        operation_id=operation_id,
        commands=[
            _COMMAND.validate_python(
                {**command, "expected_version": versions[command["node"]]}
                if command.get("node") in versions
                else command
            )
            for command in commands
        ],
    )


@dataclass(frozen=True, slots=True)
class _Lots:
    counted: Mapping[uuid.UUID, int]
    guessed: Mapping[uuid.UUID, int]

    def fitting(self, node_id: uuid.UUID, count: int, *, said: str) -> dict[str, Any]:
        """Some of a lot becomes a record of its own; the last of it goes in itself."""

        there = self.counted.get(node_id)
        if there is not None and there > count:
            return {"op": "take", "count": count}
        problem = None
        if there is None and self.guessed.get(node_id, 0) > count:
            problem = phrase(
                "“{said}”: Its quantity is only a suggestion; set quantity first, "
                "or move the record itself",
                said=said,
            )
        elif there is not None and there < count:
            problem = phrase("“{said}”: There are only {there}", said=said, there=there)
        elif there is None and count > 1:
            problem = phrase(
                "“{said}”: Nobody has counted them, so {count} cannot be taken; set quantity first",
                said=said,
                count=count,
            )
        if problem:
            raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail=problem)
        return {"op": "move"}


async def _lots(
    session: AsyncSession, workspace_id: uuid.UUID, node_ids: Collection[uuid.UUID]
) -> _Lots:
    return _Lots(
        await confirmed_quantities(session, workspace_id=workspace_id, node_ids=node_ids),
        await suggested_counts(session, workspace_id=workspace_id, node_ids=node_ids),
    )


async def _resolve(
    session: AsyncSession, workspace_id: uuid.UUID, references: Collection[str]
) -> dict[str, uuid.UUID]:
    found: dict[str, uuid.UUID] = {}
    for raw in sorted(set(references)):
        try:
            node = await _load_node_by_reference(session, workspace_id=workspace_id, raw=raw)
        except CommandError as error:
            raise HTTPException(status_code=error.status, detail=error.reason) from error
        if node.deleted_at is not None or node.archived_at is not None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"{raw} is no longer in use",
            )
        found[raw] = node.id
    return found


async def _stored_plan(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    thing_id: uuid.UUID,
    plan: RequestPlan,
    preview: AppliedBatch,
) -> tuple[dict[str, Any], set[uuid.UUID]]:
    """What is kept of a plan, and every record that it names.

    Codes can move to another record before somebody answers, so identifiers are kept.
    """

    receipt = preview.receipt
    if not any(result.changed for result in receipt.results):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"The plan changes nothing. {receipt.results[0].summary}",
        )
    named = dict(preview.references)
    named |= await _resolve(
        session, workspace_id, [raw for part in plan.parts for raw in (part.node, *part.others)]
    )
    lots = await _lots(session, workspace_id, set(named.values()))
    # What is taken from a lot leaves the lot as it is for the next one.
    taken: set[uuid.UUID] = set()
    for part in plan.parts:
        for raw in (part.node, *part.others):
            if named[raw] == thing_id:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="The photographed thing cannot be a part of itself",
                )
            if lots.fitting(named[raw], part.count, said=part.said)["op"] == "take":
                taken.add(named[raw])

    def fixed(raw: Any) -> Any:
        return str(named[raw]) if raw in named else raw

    stored = _raw_plan(plan)
    stored["place"] = fixed(stored["place"])
    for part in stored["parts"]:
        part["node"] = fixed(part["node"])
        part["others"] = [
            other
            for other in dict.fromkeys(fixed(raw) for raw in part["others"])
            if other != part["node"]
        ]

    # The name, the place and the parts have lines of their own; the rest follows them.
    rest = len(receipt.results) - len(plan.commands)
    called = await _names(session, workspace_id, named, plan.commands)
    commands: list[dict[str, Any]] = []
    stored["also"] = []
    for command, raw, result in zip(
        plan.commands, stored["commands"], receipt.results[rest:], strict=True
    ):
        if not result.changed:
            # It could change something by the time somebody says yes.
            continue
        what = _what(command, result, called)
        about = fixed(raw.get("node"))
        if about is None or about.startswith("ref:"):
            what = what if about is None else f"{called(about)}: {what}"
            about = None
        if len(what) > MAX_LINE:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"“{what[:60]}…” is too long to be read before a yes",
            )
        stored["also"].append({"node": about, "what": what})
        kept = {
            key: fixed(value) if key in ("node", "to", "parent") else value
            for key, value in raw.items()
            # An identifier cannot be used again after an undo, and a reason is not shown.
            if key != "id" and not (key == "reason" and isinstance(command, MoveCommand))
        }
        if isinstance(command, SetCodeCommand):
            # This code, and not the next one like it if somebody takes it first.
            kept |= {"code": result.code, "exact": True}
        commands.append(kept)
    stored["commands"] = commands

    changed = {result.node_id for result in receipt.results if result.changed}
    versions = {
        node.id: node.previous_version
        for node in receipt.nodes
        if node.previous_version is not None
        and (node.id in changed or node.version != node.previous_version)
    }
    stored["touches"] = sorted(map(str, versions))
    others = await session.execute(
        select(Node.id, Node.version).where(
            Node.workspace_id == workspace_id,
            Node.id.in_([named[raw] for part in plan.parts for raw in part.others]),
        )
    )
    # A change to the photographed thing or to the rest of a lot does no harm, unless the
    # plan changes that record itself.
    itself = {command.get("node") for command in commands}
    stored["lots"] = sorted(map(str, taken))
    stored["versions"] = {
        str(node_id): version
        for node_id, version in {**dict(others.tuples().all()), **versions}.items()
        if str(node_id) in itself or node_id not in {thing_id, *taken}
    }
    ids = {thing_id, *named.values(), *versions}
    places = await session.scalars(
        select(Node.parent_id).where(
            Node.workspace_id == workspace_id, Node.id.in_(ids), Node.parent_id.is_not(None)
        )
    )
    return stored, {*ids, *(place for place in places if place)} - {thing_id}


async def _names(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    named: Mapping[str, uuid.UUID],
    commands: Sequence[Command],
) -> Callable[[str | None], str]:
    """What a person calls the records in a plan, before the plan renames any."""

    nodes = list(
        await session.scalars(
            select(Node).where(Node.workspace_id == workspace_id, Node.id.in_(named.values()))
        )
    )
    titles = await resolve_display_titles(session, workspace_id, nodes)
    codes = await current_codes(session, workspace_id, [node.id for node in nodes])
    made: dict[str, str] = {}

    def called(raw: str | None) -> str:
        if raw in made:
            return made[raw]
        node_id = named[raw or ""]
        display = titles.get(node_id)
        name = f"“{display.title}”" if display and display.title else "a record without a name"
        return f"{name}, #{codes[node_id]}" if node_id in codes else name

    for command in commands:
        if isinstance(command, CreateCommand) and command.ref:
            made[f"ref:{command.ref}"] = f"“{command.name}”"
        elif isinstance(command, TakeCommand) and command.ref:
            made[f"ref:{command.ref}"] = f"What is taken from {called(command.node)}"
    return called


def _what(command: Command, result: CommandResult, called: Callable[[str | None], str]) -> str:
    """One line about one command. What it does and this does not say, nobody agreed to."""

    instead = f" instead of {result.previous_code}" if result.previous_code else ""
    match command:
        case CreateCommand():
            where = "" if command.parent is None else f" in {called(command.parent)}"
            details = [
                f"New {command.kind.replace('_', ' ')} “{command.name}”{where}",
                "a part of it" if command.as_part else "",
                "which can hold things" if command.container else "",
            ]
            what = ", ".join(detail for detail in details if detail)
            return f"{what}. {command.description}" if command.description else what
        case RenameCommand():
            return f"Renamed to “{command.name}”"
        case DescribeCommand():
            if not command.description:
                return "Description removed"
            return f"New description: {command.description}"
        case MoveCommand():
            if command.to is None:
                return "Taken out, and in no place"
            return f"{'Made a part of' if command.as_part else 'Moved to'} {called(command.to)}"
        case TakeCommand():
            where = "in no place" if command.to is None else f"to {called(command.to)}"
            part = ", as a part" if command.as_part else ""
            return f"{result.summary}. It goes {where}{part}"
        case AssignCodeCommand():
            return f"The next free code{instead}, which is {result.code} now"
        case SetCodeCommand():
            return f"Code {result.code}{instead}"
        case ClearCodeCommand():
            return f"Code {result.previous_code} removed"
        case SetPropertyCommand():
            confirmed = ", in place of a confirmed value" if result.replaced_confirmed else ""
            unit = f" {command.unit}" if command.unit else ""
            return f"{result.summary} to {_spoken(command.value)}{unit}{confirmed}"
        case LendCommand():
            since = f" since {command.lent_on}" if command.lent_on else ""
            until = f", due back {command.due_back}" if command.due_back else ""
            return f"{result.summary}{since}{until}"
        case RemoveTagsCommand():
            return f"{result.summary} from its tags"
        case _:
            return result.summary


def _spoken(value: object) -> str:
    if isinstance(value, bool):
        return "yes" if value else "no"
    if isinstance(value, list):
        return ", ".join(_spoken(item) for item in cast(list[object], value))
    return str(value)


# After the answer


async def _mark_ready(
    session: AsyncSession, principal: Principal, node_id: uuid.UUID, operation_id: uuid.UUID
) -> None:
    """The assistant did what processing would have done with an ordinary capture."""

    node = await session.scalar(
        select(Node)
        .where(Node.workspace_id == principal.workspace_id, Node.id == node_id)
        .with_for_update()
    )
    if node is None or node.record_state != "captured":
        return
    node.record_state = "ready"
    node.version += 1
    record_node_change(
        session,
        workspace_id=principal.workspace_id,
        actor_account_id=principal.account_id,
        device_id=principal.device_id,
        node=node,
        operation="updated",
        operation_id=uuid.uuid5(operation_id, "ready"),
        changed_fields={"record_state": "ready"},
        now=datetime.now(UTC),
    )
    await session.flush()
    await project_catalogue_nodes(
        session,
        workspace_id=principal.workspace_id,
        node_ids=[node.id],
        source_versions={node.id: node.version},
    )


def _versions(receipt: CatalogueCommandReceipt) -> dict[str, int]:
    return {str(node.id): node.version for node in receipt.nodes}


async def _undo(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    thing_id: uuid.UUID,
    batch: CatalogueCommandBatch,
    done: AppliedBatch,
) -> dict[str, Any] | None:
    """The commands that take a batch back, or None if one of its steps has no opposite."""

    made = {result.ref: result.node_id for result in done.receipt.results if result.ref}
    counted = await confirmed_quantities(
        session, workspace_id=workspace_id, node_ids=set(done.references.values())
    )
    back: list[dict[str, Any]] = []
    # The last step is the first to take back.
    for command, result in reversed(list(zip(batch.commands, done.receipt.results, strict=True))):
        if not result.changed:
            continue
        if isinstance(command, CreateCommand):
            back.append({"op": "delete", "node": str(result.node_id)})
            continue
        node_id = done.references.get(command.node) or made.get(command.node.removeprefix("ref:"))
        before = done.before.get(node_id) if node_id is not None else None
        if isinstance(command, TakeCommand):
            back.append({"op": "delete", "node": str(result.node_id)})
            if node_id is not None and node_id in counted:
                # The count as it was: adding would be buying, and shorten the shopping list.
                counted[node_id] += command.count
                back.append(
                    {
                        "op": "set_property",
                        "node": str(node_id),
                        "key": QUANTITY_KEY,
                        "value": counted[node_id],
                    }
                )
        elif before is None:
            # Made in this batch, so deleting it takes this step back too.
            continue
        elif isinstance(command, MoveCommand):
            back.append(
                {
                    "op": "move",
                    "node": str(node_id),
                    "to": str(before.parent_id) if before.parent_id is not None else None,
                    "as_part": before.is_part,
                    "reason": "Taken back",
                }
            )
        elif isinstance(command, RenameCommand):
            if before.name:
                back.append({"op": "rename", "node": str(node_id), "name": before.name})
            elif node_id != thing_id:
                return None
            # The photo had no name before, and keeps the one it has now.
        elif isinstance(command, ArchiveCommand) and not before.archived:
            back.append({"op": "unarchive", "node": str(node_id)})
        elif isinstance(command, UnarchiveCommand):
            back.append({"op": "archive", "node": str(node_id), "reason": before.left_as})
        else:
            return None
    if not back:
        return None
    versions = _versions(done.receipt)
    versions |= {
        str(node_id): version
        for node_id, version in await session.execute(
            select(Node.id, Node.version).where(
                Node.workspace_id == workspace_id,
                Node.id.in_([uuid.UUID(command["node"]) for command in back]),
            )
        )
    }
    return {
        "commands": [
            {**command, "expected_version": versions[command["node"]]} for command in back
        ],
        "touches": sorted(versions),
    }


# What people and assistants read


async def _view(session: AsyncSession, asked: CatalogueRequest) -> RequestView:
    return (await _views(session, asked.workspace_id, [asked]))[0]


async def _views(
    session: AsyncSession, workspace_id: uuid.UUID, rows: Sequence[CatalogueRequest]
) -> list[RequestView]:
    if not rows:
        return []
    plans: dict[uuid.UUID, dict[str, Any]] = {row.id: row.plan for row in rows if row.plan}
    records = await _records(
        session,
        workspace_id,
        {row.node_id for row in rows}
        | {
            uuid.UUID(node_id)
            for plan in plans.values()
            for part in plan["parts"]
            for node_id in (part["node"], *part["others"])
        }
        | {
            uuid.UUID(change["node"])
            for plan in plans.values()
            for change in plan["also"]
            if change["node"]
        }
        | {uuid.UUID(plan["place"]) for plan in plans.values() if plan.get("place")},
    )
    evidence = await _evidence(session, workspace_id, [row.observation_id for row in rows])
    names = await _account_names(session, {row.asked_by_account_id for row in rows})

    def plan_view(row: CatalogueRequest, plan: Mapping[str, Any]) -> RequestPlanView:
        return RequestPlanView(
            summary=plan["summary"],
            name=plan.get("name"),
            place=records[uuid.UUID(plan["place"])].title if plan.get("place") else None,
            parts=[
                RequestPartView(
                    said=part["said"],
                    sure=part["sure"],
                    count=part["count"],
                    record=records[uuid.UUID(part["node"])],
                    others=[records[uuid.UUID(other)] for other in part["others"]],
                )
                for part in plan["parts"]
            ],
            also=[
                RequestChange(
                    record=records[uuid.UUID(change["node"])] if change["node"] else None,
                    what=change["what"],
                )
                for change in plan["also"]
            ],
            prepared_by=row.prepared_by,
            prepared_at=row.prepared_at,
        )

    return [
        RequestView(
            id=row.id,
            state=cast(RequestState, row.state),
            version=row.version,
            created_at=row.created_at,
            asked_by=names.get(row.asked_by_account_id),
            record=records[row.node_id],
            photo_ids=evidence[row.observation_id].photo_ids,
            recording_ids=evidence[row.observation_id].recording_ids,
            words=evidence[row.observation_id].words,
            arriving=evidence[row.observation_id].arriving,
            feedback=row.feedback,
            plan=plan_view(row, plans[row.id]) if row.id in plans else None,
            answered_at=row.answered_at,
            can_undo=row.undo is not None,
        )
        for row in rows
    ]


async def _account_names(
    session: AsyncSession, account_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, str | None]:
    accounts = await session.scalars(select(Account).where(Account.id.in_(account_ids)))
    return {account.id: account.display_name for account in accounts}


async def _records(
    session: AsyncSession, workspace_id: uuid.UUID, node_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, RequestRecord]:
    nodes = list(
        await session.scalars(
            select(Node).where(Node.workspace_id == workspace_id, Node.id.in_(node_ids))
        )
    )
    places = list(
        await session.scalars(
            select(Node).where(
                Node.workspace_id == workspace_id,
                Node.id.in_({node.parent_id for node in nodes if node.parent_id}),
            )
        )
    )
    titles = await resolve_display_titles(session, workspace_id, [*nodes, *places])
    codes = await current_codes(session, workspace_id, [node.id for node in nodes])
    covers = await _effective_representatives(session, workspace_id=workspace_id, nodes=nodes)
    counted = await confirmed_quantities(session, workspace_id=workspace_id, node_ids=node_ids)

    def title(node_id: uuid.UUID | None) -> str | None:
        display = titles.get(node_id) if node_id is not None else None
        return display.title if display is not None else None

    return {
        node.id: RequestRecord(
            id=node.id,
            title=title(node.id),
            code=codes.get(node.id),
            photo_id=covers.get(node.id),
            place=title(node.parent_id),
            quantity=counted.get(node.id),
        )
        for node in nodes
    }


@dataclass(slots=True)
class _Evidence:
    note: str = ""
    corrected: str | None = None
    heard: list[str] = field(default_factory=list)
    photo_ids: list[uuid.UUID] = field(default_factory=list)
    recording_ids: list[uuid.UUID] = field(default_factory=list)
    arriving: bool = False

    @property
    def words(self) -> str:
        # A correction of a transcript names the capture and not the recording.
        heard = [self.corrected] if self.corrected and len(self.recording_ids) == 1 else self.heard
        return "\n".join(text for text in (self.note, *heard) if text)


async def _evidence(
    session: AsyncSession, workspace_id: uuid.UUID, observation_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, _Evidence]:
    found = {observation_id: _Evidence() for observation_id in observation_ids}
    for observation_id, note in await session.execute(
        select(Observation.id, Observation.raw_user_text).where(
            Observation.workspace_id == workspace_id, Observation.id.in_(observation_ids)
        )
    ):
        found[observation_id].note = (note or "").strip()
    media = await session.execute(
        select(ObservationMedia.observation_id, MediaAsset.id, MediaAsset.mime_type)
        .join(MediaAsset, MediaAsset.id == ObservationMedia.media_asset_id)
        .where(
            ObservationMedia.workspace_id == workspace_id,
            ObservationMedia.observation_id.in_(observation_ids),
            MediaAsset.status == "available",
        )
        .order_by(ObservationMedia.position, MediaAsset.id)
    )
    for observation_id, media_id, mime_type in media:
        if mime_type.startswith("image/"):
            found[observation_id].photo_ids.append(media_id)
        elif mime_type.startswith("audio/"):
            found[observation_id].recording_ids.append(media_id)
    entries = await session.execute(
        select(IngestionEntry, func.count(UploadSession.id))
        .outerjoin(
            UploadSession,
            (UploadSession.ingestion_entry_id == IngestionEntry.id)
            & (UploadSession.status == "committed"),
        )
        .where(
            IngestionEntry.workspace_id == workspace_id,
            IngestionEntry.observation_id.in_(observation_ids),
        )
        .group_by(IngestionEntry.id)
    )
    for entry, arrived in entries:
        if entry.observation_id is not None and arrived < expected_upload_count(entry):
            found[entry.observation_id].arriving = True
    jobs = await session.scalars(
        select(TranscriptionJob)
        .where(
            TranscriptionJob.workspace_id == workspace_id,
            TranscriptionJob.observation_id.in_(observation_ids),
        )
        .order_by(TranscriptionJob.created_at, TranscriptionJob.id)
    )
    for job in jobs:
        if job.state in ("queued", "running", "retry_wait"):
            found[job.observation_id].arriving = True
        elif job.transcript_text:
            found[job.observation_id].heard.append(job.transcript_text.strip())
    corrections = await session.execute(
        select(NodeFieldValue.evidence_observation_id, NodeFieldValue.value)
        .where(
            NodeFieldValue.workspace_id == workspace_id,
            NodeFieldValue.evidence_observation_id.in_(observation_ids),
            NodeFieldValue.field_key == "transcription",
            NodeFieldValue.source_kind == "user",
            NodeFieldValue.is_current,
        )
        .order_by(NodeFieldValue.created_at)
    )
    for observation_id, value in corrections:
        if observation_id is not None and isinstance(value, str):
            found[observation_id].corrected = value.strip()
    return found
