"""Workspace-unique, human-facing record codes and their allocation.

A code belongs to the record, not to a printed sticker: it survives a replaced
label, and a replaced or cleared code becomes a *former* code which keeps
resolving to the same record but is never allocated again.

Allocation is server-side and race-safe.  Numbers come from a per-prefix counter
row locked with ``FOR UPDATE``; a custom code that is already taken receives the
next free suffix unless the caller asked for an exact code, and the workspace
unique constraint remains the final guard for a concurrent insert.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from collections.abc import Collection, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from typing import Literal, cast

from sqlalchemy import and_, select
from sqlalchemy.dialects.postgresql import insert as postgres_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import (
    Node,
    NodeCode,
    NodeKind,
    RecordCodeCounter,
    RecordCodeSettings,
)
from pandary.domain.containment import is_container

CodeStyle = Literal["number", "prefixed"]
CodeStrategy = Literal["number", "prefixed", "custom"]
RecordCodeErrorCode = Literal["invalid_code", "code_taken", "code_exhausted"]

MAX_CODE_LENGTH = 40
MAX_PREFIX_LENGTH = 24
#: How many already-taken candidates an allocation may walk before giving up.
MAX_ALLOCATION_ATTEMPTS = 10_000
#: How often a generated code may retry after losing a concurrent insert race.
MAX_INSERT_RACES = 5

CODE_SEPARATORS = "_-."
DEFAULT_PREFIX = "container"

_WHITESPACE_RUN = re.compile(r"\s+")
_SEPARATOR_RUN = re.compile(r"_+")
_UUID_HYPHENATED = re.compile(r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$")
_UUID_COMPACT = re.compile(r"^[0-9a-f]{32}$")
_MACHINE_LABEL_CODE = re.compile(r"^[0-9A-Za-z]{5}-[0-9A-Za-z]{5}-.$")
_RESERVED_PAYLOAD_PREFIXES = ("p1:", "pandary:v1:")


class RecordCodeError(Exception):
    """A rejected code operation that an API layer maps to a client error."""

    def __init__(self, code: RecordCodeErrorCode, message: str) -> None:
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass(frozen=True, slots=True)
class NormalizedCode:
    display: str
    key: str


@dataclass(frozen=True, slots=True)
class RecordCodeSettingsView:
    default_style: CodeStyle
    auto_assign_containers: bool
    version: int


@dataclass(frozen=True, slots=True)
class CodeAssignment:
    code: str | None
    previous_code: str | None
    changed: bool
    requested_code: str | None


@dataclass(frozen=True, slots=True)
class ResolvedCode:
    node_id: uuid.UUID
    code: str
    current: bool


def typed_code(raw: str) -> str:
    """A code as someone types it to find a record: codes are shown as ``#12``.

    Only lookups accept the marker; assigning a code still refuses ``#``.
    """

    text = raw.strip()
    return text[1:].lstrip() if text.startswith("#") else text


def normalize_code(raw: str) -> NormalizedCode:
    """Return the display form and comparison key of one requested code."""

    display = _WHITESPACE_RUN.sub("_", unicodedata.normalize("NFKC", raw).strip())
    if not display:
        raise RecordCodeError("invalid_code", "A code must not be empty")
    # Deliberately before the character rule: a payload prefix contains ":", so
    # only this earlier check can name the real reason for the refusal.
    if display.casefold().startswith(_RESERVED_PAYLOAD_PREFIXES):
        raise RecordCodeError("invalid_code", "A code must not look like a label payload")
    if len(display) > MAX_CODE_LENGTH:
        raise RecordCodeError(
            "invalid_code", f"A code must be at most {MAX_CODE_LENGTH} characters"
        )
    if any(not (character.isalnum() or character in CODE_SEPARATORS) for character in display):
        raise RecordCodeError(
            "invalid_code", "A code may contain only letters, digits, '_', '-' and '.'"
        )
    if not any(character.isalnum() for character in display):
        raise RecordCodeError("invalid_code", "A code must contain a letter or a digit")
    if display[0] in CODE_SEPARATORS or display[-1] in CODE_SEPARATORS:
        raise RecordCodeError("invalid_code", "A code must not start or end with '_', '-' or '.'")
    key = display.casefold()
    if _UUID_HYPHENATED.match(key) or _UUID_COMPACT.match(key):
        raise RecordCodeError("invalid_code", "A code must not look like an identifier")
    if _MACHINE_LABEL_CODE.match(display):
        raise RecordCodeError("invalid_code", "A code must not look like a printed label code")
    return NormalizedCode(display=display, key=key)


def prefix_from(text: str) -> str:
    """Derive the comparison prefix of a prefixed code from display text."""

    folded = unicodedata.normalize("NFKC", text).casefold()
    separated = "".join(character if character.isalnum() else "_" for character in folded)
    prefix = _SEPARATOR_RUN.sub("_", separated).strip("_")[:MAX_PREFIX_LENGTH].strip("_")
    return prefix or DEFAULT_PREFIX


def _trimmed_base(display: str, limit: int) -> str:
    """Trim the base to fit, never leaving a separator at the join."""

    available = max(limit, 1)
    return display[:available].rstrip(CODE_SEPARATORS) or display[:available]


def suffix_candidates(display: str) -> Iterator[str]:
    """Yield ``display`` and then the numbered alternatives a collision may take."""

    yield display
    for index in range(2, MAX_ALLOCATION_ATTEMPTS + 2):
        number = str(index)
        # The separator depends on the *trimmed* base: trimming can remove the
        # trailing digit that asked for "box2_3", so it has to be decided after.
        base = _trimmed_base(display, MAX_CODE_LENGTH - len(number) - 1)
        separator = "_" if base[-1:].isdigit() else ""
        if not separator:
            base = _trimmed_base(display, MAX_CODE_LENGTH - len(number))
        candidate = f"{base}{separator}{number}"
        try:
            normalize_code(candidate)
        except RecordCodeError:
            # A trimmed base can land on a reserved shape (for example 31 hex
            # digits plus a number is UUID-like); such a candidate is unusable.
            continue
        yield candidate


def default_prefix(node: Node, kind: NodeKind) -> str:
    """Return the default prefix for an automatically assigned prefixed code."""

    # The kind alone decides the default prefix; the node is part of the signature
    # so a caller never has to remember which half of a record to pass.
    del node
    if kind.suggests_children or kind.is_structural:
        return prefix_from(kind.stable_key)
    return DEFAULT_PREFIX


async def load_settings(session: AsyncSession, workspace_id: uuid.UUID) -> RecordCodeSettingsView:
    """Read the workspace's code settings, falling back to the defaults."""

    row = cast(
        RecordCodeSettings | None,
        await session.scalar(
            select(RecordCodeSettings).where(RecordCodeSettings.workspace_id == workspace_id)
        ),
    )
    if row is None:
        return RecordCodeSettingsView(
            default_style="number",
            auto_assign_containers=True,
            version=1,
        )
    return RecordCodeSettingsView(
        default_style=row.default_style,
        auto_assign_containers=row.auto_assign_containers,
        version=row.version,
    )


async def allocate_number(
    session: AsyncSession, *, workspace_id: uuid.UUID, prefix_key: str
) -> tuple[str, int]:
    """Reserve the next free number for one prefix and return its display form."""

    await session.execute(
        postgres_insert(RecordCodeCounter)
        .values(workspace_id=workspace_id, prefix_key=prefix_key, next_value=1)
        .on_conflict_do_nothing(index_elements=["workspace_id", "prefix_key"])
    )
    counter = cast(
        RecordCodeCounter | None,
        await session.scalar(
            select(RecordCodeCounter)
            .where(
                RecordCodeCounter.workspace_id == workspace_id,
                RecordCodeCounter.prefix_key == prefix_key,
            )
            .with_for_update()
        ),
    )
    if counter is None:
        raise RuntimeError("A record code counter disappeared during allocation")
    number = counter.next_value
    skipped = 0
    while True:
        display = str(number) if prefix_key == "" else f"{prefix_key}_{number}"
        taken = await session.scalar(
            select(NodeCode.id).where(
                NodeCode.workspace_id == workspace_id,
                NodeCode.code_key == display.casefold(),
            )
        )
        if taken is None:
            break
        skipped += 1
        if skipped >= MAX_ALLOCATION_ATTEMPTS:
            raise RecordCodeError(
                "code_exhausted",
                "No free number is left for this prefix",
            )
        number += 1
    counter.next_value = number + 1
    await session.flush()
    return display, number


async def assign_code(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    actor_account_id: uuid.UUID | None,
    operation_id: uuid.UUID | None,
    strategy: CodeStrategy,
    code: str | None = None,
    prefix: str | None = None,
    exact: bool = False,
    if_missing: bool = False,
) -> CodeAssignment:
    """Assign a current code to one record and retire its previous one."""

    await _lock_node(session, workspace_id=workspace_id, node_id=node_id)
    current = await _current_code(session, workspace_id=workspace_id, node_id=node_id)
    if if_missing and current is not None:
        return CodeAssignment(
            code=current.code,
            previous_code=current.code,
            changed=False,
            requested_code=code,
        )
    previous_code = current.code if current is not None else None
    if strategy != "custom":
        return await _assign_generated(
            session,
            workspace_id=workspace_id,
            node_id=node_id,
            actor_account_id=actor_account_id,
            operation_id=operation_id,
            strategy=strategy,
            prefix=prefix,
            current=current,
            previous_code=previous_code,
        )
    if code is None:
        raise RecordCodeError("invalid_code", "A custom code requires an explicit value")
    return await _assign_custom(
        session,
        workspace_id=workspace_id,
        node_id=node_id,
        actor_account_id=actor_account_id,
        operation_id=operation_id,
        normalized=normalize_code(code),
        exact=exact,
        current=current,
        previous_code=previous_code,
    )


async def clear_code(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    retired_at: datetime | None = None,
) -> str | None:
    """Retire the record's current code and return the retired display code."""

    await _lock_node(session, workspace_id=workspace_id, node_id=node_id)
    current = await _current_code(session, workspace_id=workspace_id, node_id=node_id)
    if current is None:
        return None
    current.state = "retired"
    current.retired_at = retired_at or datetime.now(UTC)
    await session.flush()
    return current.code


async def current_codes(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    node_ids: Collection[uuid.UUID],
) -> dict[uuid.UUID, str]:
    """Return the current display code of every requested record, if any."""

    requested_ids = list(node_ids)
    if not requested_ids:
        return {}
    rows = (
        await session.execute(
            select(NodeCode.node_id, NodeCode.code).where(
                NodeCode.workspace_id == workspace_id,
                NodeCode.node_id.in_(requested_ids),
                NodeCode.state == "current",
            )
        )
    ).all()
    return {row.node_id: row.code for row in rows}


async def former_codes(
    session: AsyncSession, workspace_id: uuid.UUID, node_id: uuid.UUID
) -> list[str]:
    """Return the record's retired codes, newest retirement first."""

    codes = await session.scalars(
        select(NodeCode.code)
        .where(
            NodeCode.workspace_id == workspace_id,
            NodeCode.node_id == node_id,
            NodeCode.state == "retired",
        )
        .order_by(NodeCode.retired_at.desc(), NodeCode.id.desc())
    )
    return list(codes)


async def resolve_code(
    session: AsyncSession, workspace_id: uuid.UUID, raw: str
) -> ResolvedCode | None:
    """Resolve a typed code to its record, ignoring codes of deleted records."""

    try:
        normalized = normalize_code(typed_code(raw))
    except RecordCodeError:
        return None
    row = (
        await session.execute(
            select(NodeCode.node_id, NodeCode.code, NodeCode.state)
            .join(
                Node,
                and_(
                    Node.workspace_id == NodeCode.workspace_id,
                    Node.id == NodeCode.node_id,
                ),
            )
            .where(
                NodeCode.workspace_id == workspace_id,
                NodeCode.code_key == normalized.key,
                Node.deleted_at.is_(None),
            )
        )
    ).one_or_none()
    if row is None:
        return None
    return ResolvedCode(node_id=row.node_id, code=row.code, current=row.state == "current")


async def auto_assign_if_enabled(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node: Node,
    kind: NodeKind,
    actor_account_id: uuid.UUID | None,
    operation_id: uuid.UUID | None,
) -> CodeAssignment | None:
    """Give a new container the workspace's default code when the setting is on."""

    settings = await load_settings(session, workspace_id)
    if not settings.auto_assign_containers:
        return None
    if not is_container(node, kind):
        return None
    assignment = await assign_code(
        session,
        workspace_id=workspace_id,
        node_id=node.id,
        actor_account_id=actor_account_id,
        operation_id=operation_id,
        strategy=settings.default_style,
        prefix=default_prefix(node, kind) if settings.default_style == "prefixed" else None,
        # The record is locked inside assign_code before its current code is read.
        if_missing=True,
    )
    return assignment if assignment.changed else None


async def _current_code(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
) -> NodeCode | None:
    return cast(
        NodeCode | None,
        await session.scalar(
            select(NodeCode)
            .where(
                NodeCode.workspace_id == workspace_id,
                NodeCode.node_id == node_id,
                NodeCode.state == "current",
            )
            .with_for_update()
        ),
    )


async def _lock_node(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
) -> None:
    """Lock the record before any of its code rows, as every label route does."""

    await session.execute(
        select(Node.id)
        .where(Node.workspace_id == workspace_id, Node.id == node_id)
        .with_for_update()
    )


async def _retired_codes_by_key(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
) -> dict[str, NodeCode]:
    rows = await session.scalars(
        select(NodeCode)
        .where(
            NodeCode.workspace_id == workspace_id,
            NodeCode.node_id == node_id,
            NodeCode.state == "retired",
        )
        .with_for_update()
    )
    return {row.code_key: row for row in rows}


_CODE_KEY_CONSTRAINT = "uq_node_codes_workspace_id_code_key"


def _code_key_collision(error: IntegrityError) -> bool:
    """True only for the workspace code-key uniqueness violation.

    Anything else (a missing record, a partial-index clash) is a real failure and
    must not be retried as if it were a lost race.
    """

    diagnostics = getattr(error.orig, "diag", None)
    return getattr(diagnostics, "constraint_name", None) == _CODE_KEY_CONSTRAINT


async def _code_key_is_taken(
    session: AsyncSession, *, workspace_id: uuid.UUID, code_key: str
) -> bool:
    """Codes are never reused, so a retired row takes its key out of circulation."""

    return (
        await session.scalar(
            select(NodeCode.id).where(
                NodeCode.workspace_id == workspace_id,
                NodeCode.code_key == code_key,
            )
        )
        is not None
    )


async def _retire_current_code(session: AsyncSession, current: NodeCode | None) -> None:
    """Retire the previous row and flush before any replacement is written.

    The partial unique index allows exactly one current row per record, so the
    retirement must reach the database before a new current row is inserted.
    """

    if current is None:
        return
    current.state = "retired"
    current.retired_at = datetime.now(UTC)
    await session.flush()


async def _insert_current_code(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    display: str,
    key: str,
    strategy: CodeStrategy,
    prefix_key: str | None,
    number: int | None,
    actor_account_id: uuid.UUID | None,
    operation_id: uuid.UUID | None,
) -> NodeCode:
    """Insert one current code inside a savepoint so a lost race stays recoverable."""

    row = NodeCode(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        node_id=node_id,
        code=display,
        code_key=key,
        state="current",
        strategy=strategy,
        prefix_key=prefix_key,
        number=number,
        assigned_at=datetime.now(UTC),
        assigned_by_account_id=actor_account_id,
        operation_id=operation_id,
    )
    async with session.begin_nested():
        session.add(row)
        await session.flush()
    return row


async def _assign_generated(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    actor_account_id: uuid.UUID | None,
    operation_id: uuid.UUID | None,
    strategy: CodeStyle,
    prefix: str | None,
    current: NodeCode | None,
    previous_code: str | None,
) -> CodeAssignment:
    prefix_key = "" if strategy == "number" else prefix_from(prefix or DEFAULT_PREFIX)
    for _attempt in range(MAX_INSERT_RACES):
        display, number = await allocate_number(
            session, workspace_id=workspace_id, prefix_key=prefix_key
        )
        await _retire_current_code(session, current)
        current = None
        try:
            row = await _insert_current_code(
                session,
                workspace_id=workspace_id,
                node_id=node_id,
                display=display,
                key=display.casefold(),
                strategy=strategy,
                prefix_key=None if prefix_key == "" else prefix_key,
                number=number,
                actor_account_id=actor_account_id,
                operation_id=operation_id,
            )
        except IntegrityError as error:
            # Another writer committed the same key between our check and the
            # insert.  Take the next number instead of failing the transaction;
            # any other integrity failure is a real error.
            if not _code_key_collision(error):
                raise
            continue
        return CodeAssignment(
            code=row.code,
            previous_code=previous_code,
            changed=True,
            requested_code=None,
        )
    raise RecordCodeError("code_exhausted", "A free code could not be reserved")


async def _assign_custom(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    actor_account_id: uuid.UUID | None,
    operation_id: uuid.UUID | None,
    normalized: NormalizedCode,
    exact: bool,
    current: NodeCode | None,
    previous_code: str | None,
) -> CodeAssignment:
    """Plan the whole custom assignment before retiring the current code.

    The node's own current key means "no change" and its own retired keys mean
    "reactivate", so repeating a request never walks past the record's own code.
    """

    own_retired = await _retired_codes_by_key(session, workspace_id=workspace_id, node_id=node_id)
    candidates = iter((normalized.display,)) if exact else suffix_candidates(normalized.display)
    for candidate in candidates:
        candidate_key = candidate.casefold()
        if current is not None and candidate_key == current.code_key:
            return CodeAssignment(
                code=current.code,
                previous_code=previous_code,
                changed=False,
                requested_code=normalized.display,
            )
        own_code = own_retired.get(candidate_key)
        if own_code is not None:
            await _retire_current_code(session, current)
            current = None
            own_code.state = "current"
            own_code.retired_at = None
            own_code.assigned_at = datetime.now(UTC)
            own_code.assigned_by_account_id = actor_account_id
            own_code.operation_id = operation_id
            await session.flush()
            return CodeAssignment(
                code=own_code.code,
                previous_code=previous_code,
                changed=True,
                requested_code=normalized.display,
            )
        if await _code_key_is_taken(session, workspace_id=workspace_id, code_key=candidate_key):
            if exact:
                raise RecordCodeError(
                    "code_taken", f"The code {normalized.display} is already in use"
                )
            continue
        await _retire_current_code(session, current)
        current = None
        try:
            row = await _insert_current_code(
                session,
                workspace_id=workspace_id,
                node_id=node_id,
                display=candidate,
                key=candidate_key,
                strategy="custom",
                prefix_key=None,
                number=None,
                actor_account_id=actor_account_id,
                operation_id=operation_id,
            )
        except IntegrityError as error:
            if not _code_key_collision(error):
                raise
            if exact:
                raise RecordCodeError(
                    "code_taken", f"The code {normalized.display} is already in use"
                ) from error
            continue
        return CodeAssignment(
            code=row.code,
            previous_code=previous_code,
            changed=True,
            requested_code=normalized.display,
        )
    if exact:
        raise RecordCodeError("code_taken", f"The code {normalized.display} is already in use")
    raise RecordCodeError("code_exhausted", "No free alternative for this code is left")


__all__ = [
    "MAX_ALLOCATION_ATTEMPTS",
    "MAX_CODE_LENGTH",
    "MAX_PREFIX_LENGTH",
    "CodeAssignment",
    "CodeStrategy",
    "CodeStyle",
    "NormalizedCode",
    "RecordCodeError",
    "RecordCodeErrorCode",
    "RecordCodeSettingsView",
    "ResolvedCode",
    "allocate_number",
    "assign_code",
    "auto_assign_if_enabled",
    "clear_code",
    "current_codes",
    "default_prefix",
    "former_codes",
    "load_settings",
    "normalize_code",
    "prefix_from",
    "resolve_code",
    "suffix_candidates",
]
