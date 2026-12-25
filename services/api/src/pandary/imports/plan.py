"""Pure planning: turn parsed CSV rows and a workspace snapshot into an import plan."""

from __future__ import annotations

import json
import re
import unicodedata
import uuid
from collections.abc import Sequence
from dataclasses import dataclass, field, replace
from typing import Literal

from pandary.domain.record_codes import (
    DEFAULT_PREFIX,
    NormalizedCode,
    RecordCodeError,
    normalize_code,
    prefix_from,
)
from pandary.domain.taxonomy import normalized_category_name
from pandary.imports.csv_file import ParsedCsv
from pandary.imports.mapping import ColumnTarget
from pandary.imports.values import (
    ConversionIssue,
    PreparedProperty,
    accepts_unit,
    collapse_whitespace,
    convert_property_cell,
    is_supported_property,
    name_key,
    normalize_cell,
    prepare_property,
    quote_cell,
    split_list_cell,
    split_path_cell,
    split_tags_cell,
    validate_collection_name,
    validate_tag_name,
)
from pandary.imports.workspace import KindInfo, NodeInfo, PropertyInfo, WorkspaceSnapshot

MAX_NAME_LENGTH = 320
MAX_DESCRIPTION_LENGTH = 100_000
MAX_ISSUES = 200
MAX_PATH_LEVELS = 30
MAX_NEW_TAGS = 1_000
MAX_NEW_PLACES = 2_000


@dataclass(frozen=True, slots=True)
class PlanOptions:
    decimal_comma: bool
    columns: dict[int, ColumnTarget]
    create_places: bool = True
    create_categories: bool = False
    create_collections: bool = False
    tag_all: str | None = None


@dataclass(frozen=True, slots=True)
class ReportIssue:
    row: int
    level: Literal["error", "warning", "info"]
    column: str | None
    message: str


@dataclass(frozen=True, slots=True)
class ReportData:
    dry_run: bool
    applied: bool
    rows: int
    created: int
    existing: int
    deleted: int
    failed: int
    warnings: int
    new_places: list[str]
    new_categories: list[str]
    new_collections: list[str]
    new_tags: list[str]
    issues: list[ReportIssue]
    issues_truncated: bool


@dataclass(frozen=True, slots=True)
class PlannedCategory:
    id: uuid.UUID
    parent_id: uuid.UUID | None
    stable_key: str
    display_name: str
    normalized_name: str
    sort_order: int


@dataclass(frozen=True, slots=True)
class PlannedCollection:
    id: uuid.UUID
    display_name: str
    normalized_name: str


@dataclass(frozen=True, slots=True)
class PlannedTag:
    id: uuid.UUID
    name: str
    normalized_name: str


@dataclass(frozen=True, slots=True)
class PlannedAttribute:
    definition_id: uuid.UUID
    value: object
    unit: str | None


@dataclass(frozen=True, slots=True)
class PlannedCode:
    node_id: uuid.UUID
    code: str
    code_key: str
    strategy: str
    prefix_key: str | None
    number: int | None


@dataclass(slots=True)
class PlannedNode:
    id: uuid.UUID
    parent_id: uuid.UUID | None
    kind_id: uuid.UUID
    kind_key: str
    name: str
    description: str | None
    holds_items: bool
    is_place: bool
    row_number: int | None
    sequence: int
    attributes: list[PlannedAttribute]
    category_ids: list[uuid.UUID]
    tag_ids: list[uuid.UUID]
    collection_ids: list[uuid.UUID]


@dataclass(slots=True)
class ImportPlan:
    report: ReportData
    has_errors: bool
    new_categories: list[PlannedCategory]
    new_collections: list[PlannedCollection]
    new_tags: list[PlannedTag]
    node_levels: list[list[PlannedNode]]
    codes: list[PlannedCode]
    counter_updates: dict[str, int]
    needs_category_lock: bool
    needs_collection_lock: bool
    property_lock_keys: list[str]
    needs_code_lock: bool
    existing_parent_ids: list[uuid.UUID]

    @property
    def new_nodes(self) -> list[PlannedNode]:
        return [node for level in self.node_levels for node in level]


@dataclass(frozen=True, slots=True)
class _Issue:
    row: int
    level: Literal["error", "warning", "info"]
    column: str | None
    message: str
    column_order: int
    sequence: int


@dataclass
class _RowState:
    index: int
    row_number: int
    cells: list[str]
    mapped: dict[str, str]
    status: Literal["new", "exists", "deleted"] = "new"
    duplicate_error: bool = False
    column_failed: bool = False
    row_id: uuid.UUID | None = None
    id_cell: str | None = None
    errors: list[_Issue] = field(default_factory=list)
    warnings: list[_Issue] = field(default_factory=list)
    name: str | None = None
    description: str | None = None
    kind: KindInfo | None = None
    parent_id: uuid.UUID | None = None
    place_display_path: tuple[str, ...] = ()
    place_notes: tuple[str, ...] = ()
    place_error_message: str | None = None
    used_as_place: bool = False
    category_ids: list[uuid.UUID] = field(default_factory=list)
    tag_ids: list[uuid.UUID] = field(default_factory=list)
    collection_ids: list[uuid.UUID] = field(default_factory=list)
    attributes: list[PlannedAttribute] = field(default_factory=list)
    explicit_code: NormalizedCode | None = None


@dataclass(frozen=True, slots=True)
class _WorkspacePlace:
    id: uuid.UUID
    title: str
    is_container: bool


# Where a record is and what it is called there. A path in a file is followed level by
# level, so a record that was moved or renamed still leads to what is inside it.
type _Spot = tuple[uuid.UUID | None, str]


@dataclass(frozen=True, slots=True)
class _FilePlace:
    row_index: int
    row_id: uuid.UUID
    display_path: tuple[str, ...]
    is_container: bool
    archived: bool
    promote_row: bool
    now_called: str | None = None


@dataclass(frozen=True, slots=True)
class _PlaceSeed:
    id: uuid.UUID
    parent_id: uuid.UUID | None
    name: str
    display_path: tuple[str, ...]
    sequence: int


@dataclass(frozen=True, slots=True)
class _PlaceResolution:
    parent_id: uuid.UUID | None
    display_path: tuple[str, ...]
    error: str | None
    notes: tuple[str, ...] = ()


def _normalised_id_cell(cell: str) -> tuple[str, uuid.UUID | None]:
    """Return the comparison key and parsed UUID when the cell is a UUID."""

    try:
        parsed = uuid.UUID(cell)
    except ValueError:
        return cell, None
    return str(parsed), parsed


def _place_components(cell: str) -> list[str] | None:
    if not cell.strip():
        return []
    parts = split_path_cell(cell)
    if any(not part for part in parts):
        return None
    return parts


def _category_key_base(display_name: str) -> str:
    normalized = unicodedata.normalize("NFKD", display_name)
    stripped = "".join(
        character for character in normalized if not unicodedata.combining(character)
    )
    stripped = stripped.casefold().replace("ł", "l").replace("đ", "d")
    slug = re.sub(r"[^a-z0-9]+", "-", stripped).strip("-")
    slug = slug[:160].strip("-")
    return slug or "category"


class _CategoryPlanner:
    def __init__(self, snapshot: WorkspaceSnapshot, *, create: bool) -> None:
        self.create = create
        self.existing_by_id = {item.id: item for item in snapshot.categories}
        self.existing_by_name: dict[str, list[object]] = {}
        self.existing_children: dict[tuple[uuid.UUID | None, str], list[object]] = {}
        for item in snapshot.categories:
            self.existing_by_name.setdefault(item.normalized_name, []).append(item)
            self.existing_children.setdefault((item.parent_id, item.normalized_name), []).append(
                item
            )
        self.planned_by_id: dict[uuid.UUID, PlannedCategory] = {}
        self.planned_children: dict[tuple[uuid.UUID | None, str], list[PlannedCategory]] = {}
        self.used_keys: set[str] = {item.stable_key.casefold() for item in snapshot.categories}
        self.sibling_counts: dict[uuid.UUID | None, int] = {}
        for item in snapshot.categories:
            self.sibling_counts[item.parent_id] = self.sibling_counts.get(item.parent_id, 0) + 1

    def _unique_key(self, display_name: str) -> str:
        base = _category_key_base(display_name)
        candidate = base
        suffix = 2
        while candidate.casefold() in self.used_keys:
            suffix_text = f"-{suffix}"
            trimmed = base[: 160 - len(suffix_text)].rstrip("-") or "category"
            candidate = f"{trimmed}{suffix_text}"
            suffix += 1
        self.used_keys.add(candidate.casefold())
        return candidate

    def _new_category(
        self, parent_id: uuid.UUID | None, display_name: str, normalized_name: str
    ) -> PlannedCategory:
        name = collapse_whitespace(display_name)
        sort_order = self.sibling_counts.get(parent_id, 0)
        self.sibling_counts[parent_id] = sort_order + 1
        category = PlannedCategory(
            id=uuid.uuid7(),
            parent_id=parent_id,
            stable_key=self._unique_key(name),
            display_name=name,
            normalized_name=normalized_name,
            sort_order=sort_order,
        )
        self.planned_by_id[category.id] = category
        self.planned_children.setdefault((parent_id, normalized_name), []).append(category)
        return category

    def _child_matches(self, parent_id: uuid.UUID | None, normalized_name: str) -> list[object]:
        matches: list[object] = list(self.existing_children.get((parent_id, normalized_name), []))
        matches.extend(self.planned_children.get((parent_id, normalized_name), []))
        return matches

    def _validate_existing(self, category_id: uuid.UUID, reference: str) -> str | None:
        existing = self.existing_by_id.get(category_id)
        if existing is None:
            return None
        if existing.archived:
            return f"The category {quote_cell(reference)} is archived."
        if not existing.governed:
            return f"The category {quote_cell(reference)} is not active."
        return None

    def resolve(self, reference: str) -> tuple[uuid.UUID | None, str | None]:
        text = reference.strip()
        if not text:
            return None, "A category must not be blank."
        if ">" in text:
            raw_levels = split_path_cell(text)
            if len(raw_levels) > MAX_PATH_LEVELS:
                return None, (
                    f"The category path {quote_cell(text)} has more than {MAX_PATH_LEVELS} levels."
                )
            if any(not level for level in raw_levels):
                return None, f"The category {quote_cell(text)} has an empty level."
            parent_id: uuid.UUID | None = None
            for level in raw_levels:
                try:
                    normalized = normalized_category_name(level)
                except ValueError:
                    return None, f"The category {quote_cell(text)} has an empty level."
                if max(len(collapse_whitespace(level)), len(normalized)) > 240:
                    return None, (
                        f"The category name {quote_cell(level)} is longer than 240 characters."
                    )
                matches = self._child_matches(parent_id, normalized)
                if len(matches) > 1:
                    return None, (
                        f"More than one category matches {quote_cell(text)}. Use the full path."
                    )
                if matches:
                    match = matches[0]
                    if isinstance(match, PlannedCategory):
                        parent_id = match.id
                        continue
                    category_id = match.id  # type: ignore[attr-defined]
                    error = self._validate_existing(category_id, text)
                    if error is not None:
                        return None, error
                    parent_id = category_id
                    continue
                if not self.create:
                    return None, (
                        f"Unknown category {quote_cell(text)}. Turn on creating categories or "
                        "add it first."
                    )
                created = self._new_category(parent_id, level, normalized)
                parent_id = created.id
            return parent_id, None

        try:
            normalized_name = normalized_category_name(text)
        except ValueError:
            return None, "A category must not be blank."
        if max(len(collapse_whitespace(text)), len(normalized_name)) > 240:
            return None, f"The category name {quote_cell(text)} is longer than 240 characters."
        top_matches = self._child_matches(None, normalized_name)
        if len(top_matches) > 1:
            return None, (f"More than one category matches {quote_cell(text)}. Use the full path.")
        if len(top_matches) == 1:
            top_match = top_matches[0]
            if isinstance(top_match, PlannedCategory):
                return top_match.id, None
            category_id = top_match.id  # type: ignore[attr-defined]
            error = self._validate_existing(category_id, text)
            if error is not None:
                return None, error
            return category_id, None

        # Only categories that are already here: one that this file adds inside another
        # would make the result depend on the order of the rows.
        name_matches = self.existing_by_name.get(normalized_name, [])
        if len(name_matches) > 1:
            return None, (f"More than one category matches {quote_cell(text)}. Use the full path.")
        if len(name_matches) == 1:
            category_id = name_matches[0].id  # type: ignore[attr-defined]
            error = self._validate_existing(category_id, text)
            if error is not None:
                return None, error
            return category_id, None
        if not self.create:
            return None, (
                f"Unknown category {quote_cell(text)}. Turn on creating categories or add it first."
            )
        created = self._new_category(None, text, normalized_name)
        return created.id, None

    def path_for(self, category_id: uuid.UUID) -> tuple[str, ...]:
        parts: list[str] = []
        current: uuid.UUID | None = category_id
        seen: set[uuid.UUID] = set()
        while current is not None and current not in seen:
            seen.add(current)
            existing = self.existing_by_id.get(current)
            if existing is not None:
                parts.append(existing.display_name)
                current = existing.parent_id
                continue
            planned = self.planned_by_id.get(current)
            if planned is not None:
                parts.append(planned.display_name)
                current = planned.parent_id
                continue
            break
        return tuple(reversed(parts))


class _TagPlanner:
    def __init__(self, snapshot: WorkspaceSnapshot) -> None:
        self.existing = {item.normalized_name: item for item in snapshot.tags}
        self.planned: dict[str, PlannedTag] = {}

    def resolve(self, name: str) -> tuple[uuid.UUID | None, str | None]:
        display = name.strip()
        normalized = validate_tag_name(display)
        if normalized is None:
            return None, f"The tag {quote_cell(display)} must be 1 to 160 characters."
        existing = self.existing.get(normalized)
        if existing is not None:
            return existing.id, None
        planned = self.planned.get(normalized)
        if planned is None:
            planned = PlannedTag(id=uuid.uuid7(), name=display, normalized_name=normalized)
            self.planned[normalized] = planned
        return planned.id, None


class _CollectionPlanner:
    def __init__(self, snapshot: WorkspaceSnapshot, *, create: bool) -> None:
        self.create = create
        # By the same key as the names in the file; some were stored before accents and
        # spaces were normalised.
        self.existing = {name_key(item.display_name): item for item in snapshot.collections}
        self.planned: dict[str, PlannedCollection] = {}

    def resolve(self, name: str) -> tuple[uuid.UUID | None, str | None]:
        validated = validate_collection_name(name)
        if validated is None:
            return None, (
                f"The collection name {quote_cell(name.strip())} must be 1 to 240 characters."
            )
        display, normalized = validated
        existing = self.existing.get(normalized)
        if existing is not None:
            if existing.archived:
                return None, f"The collection {quote_cell(display)} is archived."
            return existing.id, None
        planned = self.planned.get(normalized)
        if planned is not None:
            return planned.id, None
        if not self.create:
            return None, (
                f"Unknown collection {quote_cell(display)}. Turn on creating collections or "
                "add it first."
            )
        created = PlannedCollection(
            id=uuid.uuid7(), display_name=display, normalized_name=normalized
        )
        self.planned[normalized] = created
        return created.id, None


def _categories_needed(
    planner: _CategoryPlanner, category_ids: Sequence[uuid.UUID]
) -> set[uuid.UUID]:
    needed: set[uuid.UUID] = set()
    for category_id in category_ids:
        current: uuid.UUID | None = category_id
        while current is not None and current in planner.planned_by_id and current not in needed:
            needed.add(current)
            current = planner.planned_by_id[current].parent_id
    return needed


def _build_workspace_index(snapshot: WorkspaceSnapshot) -> dict[_Spot, list[_WorkspacePlace]]:
    index: dict[_Spot, list[_WorkspacePlace]] = {}
    for node in snapshot.nodes.values():
        if node.deleted or node.archived:
            continue
        title = _shown_title(node)
        if title:
            index.setdefault((node.parent_id, name_key(title)), []).append(
                _WorkspacePlace(id=node.id, title=title, is_container=node.is_container)
            )
    return index


def _shown_title(node: NodeInfo) -> str:
    return (node.display_title or "").strip() or (node.provisional_name or "").strip()


def _other_name(node: NodeInfo, name: str) -> str | None:
    """What the record is called here, if that is not the name the file has for it."""

    known = {name_key(node.display_title or ""), name_key(node.provisional_name or "")}
    return None if name_key(name) in known else _shown_title(node) or str(node.id)


def _row_file_path(row: _RowState) -> tuple[tuple[str, ...], tuple[str, ...]] | None:
    components = _place_components(row.mapped.get("place", ""))
    if components is None or len(components) > MAX_PATH_LEVELS:
        return None
    name_cell = collapse_whitespace(row.mapped.get("name", ""))
    if not name_cell:
        return None
    display_path = (*components, name_cell)
    return tuple(name_key(part) for part in display_path), display_path


def _resolve_place(
    *,
    row: _RowState,
    row_path_index: dict[tuple[str, ...], list[_FilePlace]],
    workspace_index: dict[_Spot, list[_WorkspacePlace]],
    planned_places: dict[_Spot, _PlaceSeed],
    used_place_rows: set[int],
    place_kind: KindInfo | None,
    create_places: bool,
    allow_create: bool,
) -> _PlaceResolution:
    cell = row.mapped.get("place", "")
    if not cell.strip():
        return _PlaceResolution(None, (), None)
    components = _place_components(cell)
    if components is None:
        return _PlaceResolution(None, (), f"The place {quote_cell(cell)} has an empty level.")
    if len(components) > MAX_PATH_LEVELS:
        return _PlaceResolution(
            None,
            (),
            f"The place path {quote_cell(cell)} has more than {MAX_PATH_LEVELS} levels.",
        )
    current_key: tuple[str, ...] = ()
    display_path: list[str] = []
    notes: list[str] = []
    parent_id: uuid.UUID | None = None
    for level in components:
        normalized = name_key(level)
        prefix = (*current_key, normalized)
        file_matches = row_path_index.get(prefix, [])
        if len(file_matches) > 1:
            return _PlaceResolution(
                None, (), f"More than one record matches the place {quote_cell(cell)}."
            )
        if file_matches:
            file_match = file_matches[0]
            if file_match.archived:
                return _PlaceResolution(None, (), f"The place {quote_cell(cell)} is archived.")
            if not file_match.is_container:
                return _PlaceResolution(
                    None, (), f"The place {quote_cell(cell)} is a record that holds nothing."
                )
            if file_match.promote_row:
                used_place_rows.add(file_match.row_index)
            if file_match.now_called is not None:
                notes.append(
                    f"{quote_cell(level)} in this list is {quote_cell(file_match.now_called)} "
                    "here, so this row goes there."
                )
            parent_id = file_match.row_id
            display_path = list(file_match.display_path)
            current_key = prefix
            continue
        spot = (parent_id, normalized)
        workspace_matches = workspace_index.get(spot, [])
        if len(workspace_matches) > 1:
            return _PlaceResolution(
                None, (), f"More than one record matches the place {quote_cell(cell)}."
            )
        if workspace_matches:
            workspace_match = workspace_matches[0]
            if not workspace_match.is_container:
                return _PlaceResolution(
                    None, (), f"The place {quote_cell(cell)} is a record that holds nothing."
                )
            parent_id = workspace_match.id
            display_path = [*display_path, workspace_match.title]
            current_key = prefix
            continue
        planned = planned_places.get(spot)
        if planned is not None:
            parent_id = planned.id
            display_path = list(planned.display_path)
            current_key = prefix
            continue
        if not allow_create:
            if not create_places:
                return _PlaceResolution(
                    None,
                    (),
                    f"The place {quote_cell(cell)} does not exist. Turn on creating places or "
                    "add it first.",
                )
            # The row is not created, so a place needed only by it is not created either.
            return _PlaceResolution(parent_id, tuple(display_path), None)
        if not create_places:
            return _PlaceResolution(
                None,
                (),
                f"The place {quote_cell(cell)} does not exist. Turn on creating places or add it "
                "first.",
            )
        if place_kind is None:
            return _PlaceResolution(
                None,
                (),
                "New places cannot be created because the “place” kind is unavailable.",
            )
        place_name = collapse_whitespace(level)
        if len(place_name) > MAX_NAME_LENGTH:
            return _PlaceResolution(
                None,
                (),
                f"The place name {quote_cell(level)} is longer than {MAX_NAME_LENGTH} characters.",
            )
        seed = _PlaceSeed(
            id=uuid.uuid7(),
            parent_id=parent_id,
            name=place_name,
            display_path=(*display_path, place_name),
            sequence=row.row_number,
        )
        planned_places[spot] = seed
        parent_id = seed.id
        display_path = list(seed.display_path)
        current_key = prefix
    return _PlaceResolution(parent_id, tuple(display_path), None, tuple(notes))


def _match_kind(snapshot: WorkspaceSnapshot, cell: str) -> tuple[KindInfo | None, str | None]:
    if not cell:
        for kind in snapshot.kinds:
            if kind.stable_key == "item" and not kind.archived:
                return kind, None
        return None, "The default kind “item” is unavailable."
    lowered = cell.strip().casefold()
    active_display = [
        k for k in snapshot.kinds if k.display_name.casefold() == lowered and not k.archived
    ]
    if len(active_display) == 1:
        return active_display[0], None
    if len(active_display) > 1:
        return None, f"More than one kind is called {quote_cell(cell)}. Use the kind key instead."
    active_key = [
        k for k in snapshot.kinds if k.stable_key.casefold() == lowered and not k.archived
    ]
    if len(active_key) == 1:
        return active_key[0], None
    if len(active_key) > 1:
        return None, f"More than one kind is called {quote_cell(cell)}. Use the kind key instead."
    archived_display = [
        k for k in snapshot.kinds if k.display_name.casefold() == lowered and k.archived
    ]
    archived_key = [k for k in snapshot.kinds if k.stable_key.casefold() == lowered and k.archived]
    if archived_display or archived_key:
        return None, f"The kind {quote_cell(cell)} is archived. Choose another kind."
    return None, f"Unknown kind {quote_cell(cell)}. Use a kind key or display name such as Item."


def build_plan(
    snapshot: WorkspaceSnapshot,
    parsed: ParsedCsv,
    options: PlanOptions,
    *,
    dry_run: bool,
) -> ImportPlan:
    """Build a complete import plan without touching the database."""

    headings = list(parsed.headings)
    heading_count = len(headings)

    target_columns: dict[str, tuple[int, ColumnTarget]] = {}
    for index, target in sorted(options.columns.items()):
        if index < 0 or index >= heading_count:
            raise ValueError(
                f"Column {index + 1} does not exist; the file has {heading_count} columns."
            )
        target_columns[target.canonical] = (index, target)

    def heading_for(index: int | None) -> str | None:
        if index is None or index < 0 or index >= heading_count:
            return None
        heading = headings[index].strip()
        return heading or None

    def column_label(index: int) -> str:
        return heading_for(index) or f"Column {index + 1}"

    issue_sequence = 0
    all_issues: list[_Issue] = []

    def make_issue(
        row_number: int,
        level: Literal["error", "warning", "info"],
        column_index: int | None,
        message: str,
    ) -> _Issue:
        nonlocal issue_sequence
        issue_sequence += 1
        return _Issue(
            row=row_number,
            level=level,
            column=heading_for(column_index),
            message=message,
            column_order=column_index if column_index is not None else -1,
            sequence=issue_sequence,
        )

    rows: list[_RowState] = []
    for parsed_row in parsed.rows:
        cells = [normalize_cell(cell) for cell in parsed_row.cells]
        mapped: dict[str, str] = {}
        for canonical, (index, _target) in target_columns.items():
            mapped[canonical] = cells[index] if index < len(cells) else ""
        rows.append(
            _RowState(
                index=len(rows),
                row_number=parsed_row.row_number,
                cells=cells,
                mapped=mapped,
            )
        )

    # Identity: ID cells and deterministic hashes for rows without an ID.
    id_column = target_columns.get("id")
    id_column_index = id_column[0] if id_column is not None else None
    id_groups: dict[str, list[int]] = {}
    for row in rows:
        id_cell = row.mapped.get("id", "")
        row.id_cell = id_cell or None
        if not id_cell:
            continue
        id_key, _parsed_uuid = _normalised_id_cell(id_cell)
        id_groups.setdefault(id_key, []).append(row.index)
    duplicate_id_rows: set[int] = set()
    for indices in id_groups.values():
        if len(indices) <= 1:
            continue
        for index in indices:
            row = rows[index]
            row.duplicate_error = True
            duplicate_id_rows.add(index)
            row.errors.append(
                make_issue(
                    row.row_number,
                    "error",
                    id_column_index,
                    f"The ID {quote_cell(row.id_cell or '')} is used in more than one row. "
                    "Use each ID once.",
                )
            )

    occurrence_counts: dict[str, int] = {}
    for row in rows:
        if row.index in duplicate_id_rows:
            continue
        raw_id_cell = row.id_cell
        if raw_id_cell:
            id_key, node_id = _normalised_id_cell(raw_id_cell)
            if node_id is not None and node_id in snapshot.nodes:
                row.row_id = node_id
            else:
                row.row_id = uuid.uuid5(snapshot.workspace_id, f"csv-id:{id_key}")
        else:
            canonical = json.dumps(
                {key: value for key, value in row.mapped.items() if value},
                ensure_ascii=False,
                separators=(",", ":"),
                sort_keys=True,
            )
            count = occurrence_counts.get(canonical, 0) + 1
            occurrence_counts[canonical] = count
            row.row_id = uuid.uuid5(snapshot.workspace_id, f"csv-row:{count}:{canonical}")
        existing_node = snapshot.nodes.get(row.row_id)
        if existing_node is not None:
            if existing_node.deleted:
                row.status = "deleted"
                all_issues.append(
                    make_issue(
                        row.row_number,
                        "info",
                        id_column_index,
                        "This record was deleted and was left unchanged.",
                    )
                )
            else:
                row.status = "exists"
                other_name = (
                    _other_name(existing_node, row.mapped.get("name", "")) if raw_id_cell else None
                )
                warning_message = (
                    f"This row's ID belongs to {quote_cell(other_name)}, which is already "
                    "here, so the row was left out. If this is a different list, give its "
                    "rows other IDs or leave the ID column out."
                    if other_name is not None
                    else None
                )
                if warning_message is not None:
                    all_issues.append(
                        make_issue(row.row_number, "warning", id_column_index, warning_message)
                    )
                else:
                    all_issues.append(
                        make_issue(
                            row.row_number,
                            "info",
                            id_column_index,
                            "This record already exists and was left unchanged.",
                        )
                    )

    # Properties: resolve columns once and reject whole-column problems once.
    property_columns: list[tuple[int, PropertyInfo, PreparedProperty]] = []
    unit_columns: dict[str, tuple[int, PropertyInfo | None]] = {}
    bad_column_indexes: set[int] = set()
    mapped_property_keys = {
        target.key
        for _canonical, (_index, target) in target_columns.items()
        if target.kind == "property" and target.key is not None
    }
    for _canonical, (index, target) in sorted(target_columns.items(), key=lambda item: item[1][0]):
        if target.kind == "property":
            assert target.key is not None
            definition = snapshot.active_property(target.key)
            if definition is None:
                bad_column_indexes.add(index)
                all_issues.append(
                    make_issue(
                        1,
                        "error",
                        index,
                        f"Property {quote_cell(target.key)} was not found or is retired.",
                    )
                )
                continue
            if not is_supported_property(definition):
                bad_column_indexes.add(index)
                all_issues.append(
                    make_issue(
                        1,
                        "error",
                        index,
                        f"The property {quote_cell(definition.display_name)} has a type that "
                        "cannot be imported from a CSV file.",
                    )
                )
                continue
            property_columns.append((index, definition, prepare_property(definition)))
        elif target.kind == "unit":
            assert target.key is not None
            definition = snapshot.active_property(target.key)
            if target.key not in mapped_property_keys:
                bad_column_indexes.add(index)
                property_name = definition.display_name if definition is not None else target.key
                all_issues.append(
                    make_issue(
                        1,
                        "error",
                        index,
                        f"Property {quote_cell(property_name)} has a unit column but no value "
                        "column. Match its value column too or leave the unit column out.",
                    )
                )
                continue
            if definition is None:
                bad_column_indexes.add(index)
                all_issues.append(
                    make_issue(
                        1,
                        "error",
                        index,
                        f"Property {quote_cell(target.key)} was not found or is retired.",
                    )
                )
                continue
            if not accepts_unit(definition):
                bad_column_indexes.add(index)
                all_issues.append(
                    make_issue(
                        1,
                        "error",
                        index,
                        f"The property {quote_cell(definition.display_name)} does not take a "
                        "unit or currency.",
                    )
                )
                continue
            unit_columns[target.key] = (index, definition)
    for row in rows:
        if row.status != "new":
            continue
        if any(index < len(row.cells) and row.cells[index] for index in bad_column_indexes):
            row.column_failed = True

    # Code syntax, existing codes and duplicate codes in this file.
    code_column = target_columns.get("code")
    code_column_index = code_column[0] if code_column is not None else None
    code_column_label = column_label(code_column_index) if code_column_index is not None else "code"
    code_candidates: dict[int, NormalizedCode] = {}
    for row in rows:
        if row.status != "new":
            continue
        cell = row.mapped.get("code", "")
        if not cell:
            continue
        try:
            normalized = normalize_code(cell)
        except RecordCodeError as error:
            row.errors.append(
                make_issue(
                    row.row_number,
                    "error",
                    code_column_index,
                    f"{quote_cell(cell)} is not a valid code: {error.message}",
                )
            )
            continue
        if normalized.key in snapshot.code_keys:
            row.errors.append(
                make_issue(
                    row.row_number,
                    "error",
                    code_column_index,
                    f"The code {quote_cell(normalized.display)} is already in use.",
                )
            )
            continue
        code_candidates[row.index] = normalized
    by_code_key: dict[str, list[int]] = {}
    for row_index, normalized in code_candidates.items():
        by_code_key.setdefault(normalized.key, []).append(row_index)
    duplicate_code_rows: set[int] = set()
    for indices in by_code_key.values():
        if len(indices) <= 1:
            continue
        for row_index in indices:
            duplicate_code_rows.add(row_index)
            row = rows[row_index]
            row.errors.append(
                make_issue(
                    row.row_number,
                    "error",
                    code_column_index,
                    f"The code {quote_cell(row.mapped.get('code', '').strip())} is used in more "
                    f"than one row in the {code_column_label} column. Use each code once.",
                )
            )
    for row_index, normalized in code_candidates.items():
        if row_index not in duplicate_code_rows:
            rows[row_index].explicit_code = normalized

    category_planner = _CategoryPlanner(snapshot, create=options.create_categories)
    tag_planner = _TagPlanner(snapshot)
    collection_planner = _CollectionPlanner(snapshot, create=options.create_collections)

    name_column = target_columns.get("name")
    name_column_index = name_column[0] if name_column is not None else None
    description_column = target_columns.get("description")
    description_column_index = description_column[0] if description_column is not None else None
    kind_column = target_columns.get("kind")
    kind_column_index = kind_column[0] if kind_column is not None else None
    place_column = target_columns.get("place")
    place_column_index = place_column[0] if place_column is not None else None
    category_column = target_columns.get("category")
    category_column_index = category_column[0] if category_column is not None else None
    tags_column = target_columns.get("tags")
    tags_column_index = tags_column[0] if tags_column is not None else None
    collections_column = target_columns.get("collections")
    collections_column_index = collections_column[0] if collections_column is not None else None

    # Row validation for everything except place resolution.
    for row in rows:
        if row.status != "new":
            continue

        name = row.mapped.get("name", "")
        if not name:
            row.errors.append(
                make_issue(
                    row.row_number,
                    "error",
                    name_column_index,
                    "A name is required.",
                )
            )
        elif len(name) > MAX_NAME_LENGTH:
            row.errors.append(
                make_issue(
                    row.row_number,
                    "error",
                    name_column_index,
                    f"The name {quote_cell(name)} is longer than {MAX_NAME_LENGTH} characters.",
                )
            )
        else:
            row.name = name

        description_cell = row.mapped.get("description", "")
        if len(description_cell) > MAX_DESCRIPTION_LENGTH:
            row.errors.append(
                make_issue(
                    row.row_number,
                    "error",
                    description_column_index,
                    f"The description is longer than {MAX_DESCRIPTION_LENGTH:,} characters.",
                )
            )
        else:
            row.description = description_cell or None

        kind, kind_error = _match_kind(snapshot, row.mapped.get("kind", ""))
        if kind_error is not None:
            row.errors.append(make_issue(row.row_number, "error", kind_column_index, kind_error))
        else:
            row.kind = kind

        for token in split_list_cell(row.mapped.get("category", "")):
            category_id, category_error = category_planner.resolve(token)
            if category_error is not None:
                row.errors.append(
                    make_issue(row.row_number, "error", category_column_index, category_error)
                )
            elif category_id is not None and category_id not in row.category_ids:
                row.category_ids.append(category_id)

        for token in split_tags_cell(row.mapped.get("tags", "")):
            tag_id, tag_error = tag_planner.resolve(token)
            if tag_error is not None:
                row.errors.append(make_issue(row.row_number, "error", tags_column_index, tag_error))
            elif tag_id is not None and tag_id not in row.tag_ids:
                row.tag_ids.append(tag_id)

        for token in split_list_cell(row.mapped.get("collections", "")):
            collection_id, collection_error = collection_planner.resolve(token)
            if collection_error is not None:
                row.errors.append(
                    make_issue(
                        row.row_number,
                        "error",
                        collections_column_index,
                        collection_error,
                    )
                )
            elif collection_id is not None and collection_id not in row.collection_ids:
                row.collection_ids.append(collection_id)

        for column_index, definition, prepared in property_columns:
            cell = row.cells[column_index] if column_index < len(row.cells) else ""
            if not cell:
                continue
            if row.kind is not None and row.kind.id not in definition.applicable_kind_ids:
                row.errors.append(
                    make_issue(
                        row.row_number,
                        "error",
                        column_index,
                        f"Property {quote_cell(definition.display_name)} does not apply to kind "
                        f"{quote_cell(row.kind.display_name)}.",
                    )
                )
            unit_info = unit_columns.get(definition.stable_key)
            if unit_info is None:
                unit_cell = ""
            else:
                unit_index = unit_info[0]
                unit_cell = row.cells[unit_index] if unit_index < len(row.cells) else ""
            converted = convert_property_cell(
                definition,
                cell,
                unit_cell,
                decimal_comma=options.decimal_comma,
                prepared=prepared,
            )
            issue: ConversionIssue
            for issue in converted.issues:
                if issue.target == "unit" and unit_info is not None:
                    target_index: int | None = unit_info[0]
                else:
                    target_index = column_index
                row.errors.append(make_issue(row.row_number, "error", target_index, issue.message))
            if converted.value is not None and not converted.issues:
                row.attributes.append(
                    PlannedAttribute(
                        definition_id=definition.id,
                        value=converted.value,
                        unit=converted.unit,
                    )
                )

    # Place resolution against file rows (first) and live workspace records.
    workspace_index = _build_workspace_index(snapshot)
    place_kind = snapshot.active_kind_by_key("place")
    candidate_indices: set[int] = {
        row.index
        for row in rows
        if row.status == "new"
        and not row.duplicate_error
        and not row.errors
        and not row.column_failed
    }
    final_planned_places: dict[_Spot, _PlaceSeed] = {}
    final_row_path_index: dict[tuple[str, ...], list[_FilePlace]] = {}

    while True:
        row_path_index: dict[tuple[str, ...], list[_FilePlace]] = {}
        for row in rows:
            if row.index in candidate_indices:
                if row.name is None or row.row_id is None:
                    continue
                file_path = _row_file_path(row)
                if file_path is None:
                    continue
                path, display_path = file_path
                row_path_index.setdefault(path, []).append(
                    _FilePlace(
                        row_index=row.index,
                        row_id=row.row_id,
                        display_path=display_path,
                        is_container=True,
                        archived=False,
                        promote_row=True,
                    )
                )
                continue
            if row.status != "exists" or row.row_id is None:
                continue
            existing_node = snapshot.nodes.get(row.row_id)
            if existing_node is None:
                continue
            file_path = _row_file_path(row)
            if file_path is None:
                continue
            path, display_path = file_path
            row_path_index.setdefault(path, []).append(
                _FilePlace(
                    row_index=row.index,
                    row_id=row.row_id,
                    display_path=display_path,
                    is_container=existing_node.is_container,
                    archived=existing_node.archived,
                    promote_row=False,
                    now_called=_other_name(existing_node, row.mapped.get("name", "")),
                )
            )
        planned_places: dict[_Spot, _PlaceSeed] = {}
        used_place_rows: set[int] = set()
        resolutions: dict[int, _PlaceResolution] = {}
        failures: dict[int, str] = {}
        for index in sorted(candidate_indices):
            row = rows[index]
            resolution = _resolve_place(
                row=row,
                row_path_index=row_path_index,
                workspace_index=workspace_index,
                planned_places=planned_places,
                used_place_rows=used_place_rows,
                place_kind=place_kind,
                create_places=options.create_places,
                allow_create=True,
            )
            if resolution.error is not None:
                failures[index] = resolution.error
            else:
                resolutions[index] = resolution
        if failures:
            for index, message in failures.items():
                rows[index].place_error_message = message
            candidate_indices -= set(failures)
            continue
        for index, resolution in resolutions.items():
            rows[index].parent_id = resolution.parent_id
            rows[index].place_display_path = resolution.display_path
            rows[index].place_notes = resolution.notes
        for index in used_place_rows:
            rows[index].used_as_place = True
        final_planned_places = planned_places
        final_row_path_index = row_path_index
        break

    for row in rows:
        if (
            row.status == "new"
            and row.index not in candidate_indices
            and row.place_error_message is None
        ):
            resolution = _resolve_place(
                row=row,
                row_path_index=final_row_path_index,
                workspace_index=workspace_index,
                planned_places=final_planned_places,
                used_place_rows=set(),
                place_kind=place_kind,
                create_places=options.create_places,
                allow_create=False,
            )
            if resolution.error is not None:
                row.place_error_message = resolution.error

    for row in rows:
        if row.place_error_message is not None:
            row.errors.append(
                make_issue(
                    row.row_number,
                    "error",
                    place_column_index,
                    row.place_error_message,
                )
            )

    valid_rows = [rows[index] for index in sorted(candidate_indices)]

    # Warnings for new rows that go into a renamed place, or beside a record of that name.
    for row in valid_rows:
        assert row.name is not None
        for note in row.place_notes:
            row.warnings.append(make_issue(row.row_number, "warning", place_column_index, note))
        if (row.parent_id, name_key(row.name)) in workspace_index:
            place_label = " > ".join(row.place_display_path)
            if place_label:
                message = (
                    f"A record named {quote_cell(row.name)} already exists in "
                    f"{quote_cell(place_label)}. This row will still be added as a new record."
                )
            else:
                message = (
                    f"A record named {quote_cell(row.name)} already exists at the top level. "
                    "This row will still be added as a new record."
                )
            row.warnings.append(make_issue(row.row_number, "warning", name_column_index, message))

    # Prune planned dictionaries only after all rows have been resolved; valid rows
    # now determine which new tags, categories and collections are actually needed.
    tag_all_id: uuid.UUID | None = None
    if options.tag_all and (valid_rows or final_planned_places):
        tag_all_id, tag_error = tag_planner.resolve(options.tag_all)
        if tag_error is not None:
            all_issues.append(make_issue(1, "error", None, tag_error))
            tag_all_id = None

    needed_category_ids: set[uuid.UUID] = set()
    for row in valid_rows:
        needed_category_ids |= _categories_needed(category_planner, row.category_ids)
    new_categories = sorted(
        (category_planner.planned_by_id[category_id] for category_id in needed_category_ids),
        key=lambda category: (
            len(category_planner.path_for(category.id)),
            category_planner.path_for(category.id),
        ),
    )
    new_category_paths = sorted(
        " > ".join(category_planner.path_for(category.id)) for category in new_categories
    )

    needed_collection_ids: set[uuid.UUID] = set()
    tag_ids_needed: set[uuid.UUID] = set()
    for row in valid_rows:
        needed_collection_ids.update(row.collection_ids)
        tag_ids_needed.update(row.tag_ids)
    new_collections = sorted(
        (
            collection
            for collection in collection_planner.planned.values()
            if collection.id in needed_collection_ids
        ),
        key=lambda collection: collection.normalized_name,
    )
    new_collections_report = sorted(
        (collection.display_name for collection in new_collections), key=str.casefold
    )

    if len(final_planned_places) > MAX_NEW_PLACES:
        all_issues.append(
            make_issue(
                1,
                "error",
                place_column_index,
                f"This file would create {len(final_planned_places):,} new places; "
                f"the limit is {MAX_NEW_PLACES:,}.",
            )
        )
    # New places are needed only by rows that will be created.
    new_places_sorted = sorted(
        final_planned_places.items(),
        key=lambda item: (
            len(item[1].display_path),
            " > ".join(item[1].display_path),
        ),
    )
    new_places_report = sorted(" > ".join(seed.display_path) for _, seed in new_places_sorted)

    planned_nodes: list[PlannedNode] = []
    if place_kind is not None:
        for _prefix, seed in new_places_sorted:
            planned_nodes.append(
                PlannedNode(
                    id=seed.id,
                    parent_id=seed.parent_id,
                    kind_id=place_kind.id,
                    kind_key=place_kind.stable_key,
                    name=seed.name,
                    description=None,
                    holds_items=True,
                    is_place=True,
                    row_number=None,
                    sequence=seed.sequence,
                    attributes=[],
                    category_ids=[],
                    tag_ids=[tag_all_id] if tag_all_id is not None else [],
                    collection_ids=[],
                )
            )
    for row in valid_rows:
        assert row.kind is not None and row.row_id is not None
        row_tag_ids = list(row.tag_ids)
        if tag_all_id is not None and tag_all_id not in row_tag_ids:
            row_tag_ids.append(tag_all_id)
        planned_nodes.append(
            PlannedNode(
                id=row.row_id,
                parent_id=row.parent_id,
                kind_id=row.kind.id,
                kind_key=row.kind.stable_key,
                name=row.name or "",
                description=row.description,
                holds_items=row.used_as_place,
                is_place=False,
                row_number=row.row_number,
                sequence=row.row_number,
                attributes=list(row.attributes),
                category_ids=list(row.category_ids),
                tag_ids=row_tag_ids,
                collection_ids=list(row.collection_ids),
            )
        )

    all_tag_ids: set[uuid.UUID] = set()
    for node in planned_nodes:
        all_tag_ids.update(node.tag_ids)
    new_tags = sorted(
        (tag for tag in tag_planner.planned.values() if tag.id in all_tag_ids),
        key=lambda tag: tag.normalized_name,
    )
    new_tags_report = sorted((tag.name for tag in new_tags), key=str.casefold)
    if len(new_tags) > MAX_NEW_TAGS:
        all_issues.append(
            make_issue(
                1,
                "error",
                tags_column_index,
                f"This file would create {len(new_tags):,} new tags; "
                f"the limit is {MAX_NEW_TAGS:,}.",
            )
        )
        for row in valid_rows:
            if row.mapped.get("tags", ""):
                row.column_failed = True

    # Insert nodes in dependency levels so parents are flushed before children.
    node_by_id = {node.id: node for node in planned_nodes}
    new_node_ids = set(node_by_id)
    depth_cache: dict[uuid.UUID, int] = {}

    def node_depth(node_id: uuid.UUID, seen: set[uuid.UUID]) -> int:
        if node_id in depth_cache:
            return depth_cache[node_id]
        if node_id in seen:
            return 0
        node = node_by_id[node_id]
        seen.add(node_id)
        if node.parent_id is not None and node.parent_id in new_node_ids:
            depth = node_depth(node.parent_id, seen) + 1
        else:
            depth = 0
        depth_cache[node_id] = depth
        return depth

    for node in planned_nodes:
        node_depth(node.id, set())
    max_depth = max(depth_cache.values(), default=-1)
    node_levels: list[list[PlannedNode]] = []
    for depth in range(max_depth + 1):
        level = sorted(
            (node for node in planned_nodes if depth_cache[node.id] == depth),
            key=lambda node: (node.sequence, node.is_place, str(node.id)),
        )
        if level:
            node_levels.append(level)

    # Explicit codes, then automatic codes for new containers without one.
    explicit_by_node: dict[uuid.UUID, NormalizedCode] = {}
    for row in valid_rows:
        assert row.row_id is not None
        if row.explicit_code is not None:
            explicit_by_node[row.row_id] = row.explicit_code
    taken_code_keys: set[str] = set(snapshot.code_keys)
    taken_code_keys.update(code.key for code in explicit_by_node.values())
    working_counters = dict(snapshot.counters)
    allocated_prefixes: set[str] = set()
    planned_codes: list[PlannedCode] = []
    for level in node_levels:
        for node in level:
            explicit = explicit_by_node.get(node.id)
            if explicit is not None:
                planned_codes.append(
                    PlannedCode(
                        node_id=node.id,
                        code=explicit.display,
                        code_key=explicit.key,
                        strategy="custom",
                        prefix_key=None,
                        number=None,
                    )
                )
                continue
            if not snapshot.code_settings.auto_assign_containers:
                continue
            kind = snapshot.kind_by_id(node.kind_id)
            if kind is None:
                continue
            is_container = node.holds_items or kind.suggests_children or kind.is_structural
            if not is_container:
                continue
            style = snapshot.code_settings.default_style
            if style == "prefixed":
                prefix_key = (
                    prefix_from(kind.stable_key)
                    if kind.suggests_children or kind.is_structural
                    else DEFAULT_PREFIX
                )
            else:
                prefix_key = ""
            number = working_counters.get(prefix_key, 1)
            display = str(number) if prefix_key == "" else f"{prefix_key}_{number}"
            attempts = 0
            while display.casefold() in taken_code_keys:
                number += 1
                display = str(number) if prefix_key == "" else f"{prefix_key}_{number}"
                attempts += 1
                if attempts > 100_000:
                    break
            if display.casefold() in taken_code_keys:
                continue
            taken_code_keys.add(display.casefold())
            working_counters[prefix_key] = number + 1
            allocated_prefixes.add(prefix_key)
            planned_codes.append(
                PlannedCode(
                    node_id=node.id,
                    code=display,
                    code_key=display.casefold(),
                    strategy=style,
                    prefix_key=None if prefix_key == "" else prefix_key,
                    number=number,
                )
            )
    counter_updates = {
        prefix: working_counters[prefix]
        for prefix in sorted(allocated_prefixes)
        if working_counters[prefix] != snapshot.counters.get(prefix, 1)
    }

    existing_parent_ids = sorted(
        {
            node.parent_id
            for node in planned_nodes
            if node.parent_id is not None and node.parent_id in snapshot.nodes
        }
    )

    # Lock hints: only what a plan with these rows can touch.
    new_row_states = [row for row in rows if row.status == "new"]
    needs_category_lock = any(row.mapped.get("category", "") for row in new_row_states)
    needs_collection_lock = any(row.mapped.get("collections", "") for row in new_row_states)
    property_keys: set[str] = set()
    for _canonical, (index, target) in target_columns.items():
        if target.kind not in {"property", "unit"} or target.key is None:
            continue
        if any(index < len(row.cells) and row.cells[index] for row in new_row_states):
            property_keys.add(target.key)
    needs_code_lock = bool(new_row_states)

    # Collect issues: row errors, row warnings, existing/deleted info and column errors.
    all_errors: list[_Issue] = list(all_issues)
    for row in rows:
        all_errors.extend(row.errors)
        all_errors.extend(row.warnings)
    level_rank = {"error": 0, "warning": 1, "info": 2}
    all_errors.sort(
        key=lambda issue: (
            level_rank[issue.level],
            issue.row,
            issue.column_order,
            issue.sequence,
        )
    )
    warning_count = sum(1 for issue in all_errors if issue.level == "warning")
    has_errors = any(issue.level == "error" for issue in all_errors)
    issues_truncated = len(all_errors) > MAX_ISSUES
    report_issues = [
        ReportIssue(row=issue.row, level=issue.level, column=issue.column, message=issue.message)
        for issue in all_errors[:MAX_ISSUES]
    ]
    existing_count = sum(1 for row in rows if row.status == "exists")
    deleted_count = sum(1 for row in rows if row.status == "deleted")
    failed_count = sum(
        1
        for row in rows
        if row.status == "new"
        and (
            row.errors
            or row.duplicate_error
            or row.column_failed
            or row.place_error_message is not None
        )
    )

    report = ReportData(
        dry_run=dry_run,
        applied=False,
        rows=len(rows),
        created=len(valid_rows),
        existing=existing_count,
        deleted=deleted_count,
        failed=failed_count,
        warnings=warning_count,
        new_places=new_places_report,
        new_categories=new_category_paths,
        new_collections=new_collections_report,
        new_tags=new_tags_report,
        issues=report_issues,
        issues_truncated=issues_truncated,
    )
    return ImportPlan(
        report=report,
        has_errors=has_errors,
        new_categories=new_categories,
        new_collections=new_collections,
        new_tags=new_tags,
        node_levels=node_levels,
        codes=planned_codes,
        counter_updates=counter_updates,
        needs_category_lock=needs_category_lock,
        needs_collection_lock=needs_collection_lock,
        property_lock_keys=sorted(property_keys),
        needs_code_lock=needs_code_lock,
        existing_parent_ids=existing_parent_ids,
    )


def report_with_applied(report: ReportData, *, applied: bool) -> ReportData:
    return replace(report, applied=applied)


__all__ = [
    "ImportPlan",
    "PlanOptions",
    "PlannedAttribute",
    "PlannedCategory",
    "PlannedCode",
    "PlannedCollection",
    "PlannedNode",
    "PlannedTag",
    "ReportData",
    "ReportIssue",
    "build_plan",
    "report_with_applied",
]
