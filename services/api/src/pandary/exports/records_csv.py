"""CSV export of the records matching the catalogue's filters."""

from __future__ import annotations

import csv
import io
import json
import uuid
from collections.abc import Iterator, Sequence
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, date, datetime
from decimal import Decimal, InvalidOperation
from typing import IO

from fastapi import HTTPException, status
from sqlalchemy import ARRAY, Uuid, and_, any_, func, select, text
from sqlalchemy import cast as sql_cast
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from pandary.api.catalogue import CatalogueFilterResolution, catalogue_matching_ids
from pandary.db.models import AttributeDefinition, Node, NodeAttributeValue, Workspace
from pandary.domain.valuations import is_valuation_value_schema
from pandary.domain.value_totals import MONEY_KEYS, counted_values
from pandary.exports.formatting import format_utc, json_default, new_text_spool
from pandary.exports.reader import (
    DefinitionData,
    RecordValues,
    load_definitions,
    load_record_values,
)
from pandary.texts import phrase

CHUNK_SIZE = 500
MAX_PROPERTIES = 60
STREAM_CHUNK_BYTES = 64 * 1024
BASE_HEADINGS: tuple[str, ...] = (
    "ID",
    "Code",
    "Name",
    "Kind",
    "Description",
    "Place",
    "Category",
    "Tags",
    "Collections",
)
TRAILING_HEADINGS: tuple[str, ...] = ("Created", "Updated", "Archived", "Unreviewed")
REVIEWED_STATES = frozenset({"accepted", "edited"})
_FORMULA_PREFIXES = frozenset("=+-@\uff1d\uff0b\uff0d\uff20\t\r\n")


@dataclass(frozen=True, slots=True)
class Cell:
    text: str
    formula_guard: bool = True


@dataclass(frozen=True, slots=True)
class PropertyColumn:
    key: str
    definition: AttributeDefinition
    value_heading: str
    unit_heading: str | None
    currency_heading: str | None
    is_money: bool


@dataclass(slots=True)
class PreparedRecordsCsv:
    created_at: datetime
    workspace_slug: str
    records: int
    stream: IO[bytes]

    def close(self) -> None:
        with suppress(Exception):
            self.stream.close()


def guard_formula(value: str) -> str:
    """Keep a spreadsheet from running a text cell or heading as a formula."""

    if value and value[0] in _FORMULA_PREFIXES:
        return "'" + value
    return value


def render_cell(cell: Cell) -> str:
    return guard_formula(cell.text) if cell.formula_guard else cell.text


def format_number(value: int | float | Decimal) -> str:
    if isinstance(value, int):
        return str(value)
    decimal_value = value if isinstance(value, Decimal) else Decimal(str(value))
    if not decimal_value.is_finite():
        return str(value)
    return format(decimal_value, "f")


def format_value(value: object) -> Cell:
    if value is None:
        return Cell("")
    if isinstance(value, bool):
        return Cell("yes" if value else "no")
    if isinstance(value, int | float | Decimal):
        return Cell(format_number(value), formula_guard=False)
    if isinstance(value, datetime):
        return Cell(format_utc(value) or "")
    if isinstance(value, date):
        return Cell(value.isoformat())
    if isinstance(value, str):
        return Cell(value)
    if isinstance(value, dict | list):
        return Cell(
            json.dumps(
                value,
                ensure_ascii=False,
                separators=(",", ":"),
                default=json_default,
            )
        )
    return Cell(str(value))


def format_money_amount(amount: object) -> Cell:
    if isinstance(amount, bool):
        return Cell("yes" if amount else "no")
    if isinstance(amount, int | float | Decimal):
        return Cell(format_number(amount), formula_guard=False)
    if isinstance(amount, str):
        try:
            decimal_value = Decimal(amount)
        except InvalidOperation:
            return Cell(amount)
        if decimal_value.is_finite():
            return Cell(format(decimal_value, "f"), formula_guard=False)
        return Cell(amount)
    return format_value(amount)


def _join_cells(cells: Sequence[Cell]) -> Cell:
    nonempty = [cell for cell in cells if cell.text != ""]
    if not nonempty:
        return Cell("")
    if len(nonempty) == 1:
        return nonempty[0]
    return Cell("; ".join(cell.text for cell in nonempty))


def _unique_heading(candidate: str, key: str, used: set[str]) -> str:
    heading = candidate
    while heading in used:
        heading = f"{heading} ({key})"
    return heading


def build_property_columns(
    selected_keys: Sequence[str],
    definitions_by_key: dict[str, AttributeDefinition],
    unit_keys: set[str],
) -> list[PropertyColumn]:
    used = set(BASE_HEADINGS) | set(TRAILING_HEADINGS)
    columns: list[PropertyColumn] = []
    for key in selected_keys:
        definition = definitions_by_key[key]
        schema = definition.value_schema
        is_money = is_valuation_value_schema(key, definition.value_type, schema)
        value_heading = _unique_heading(definition.display_name, key, used)
        used.add(value_heading)
        unit_heading: str | None = None
        if key in unit_keys:
            unit_heading = _unique_heading(f"{definition.display_name} unit", key, used)
            used.add(unit_heading)
        currency_heading: str | None = None
        if is_money:
            currency_heading = _unique_heading(f"{definition.display_name} currency", key, used)
            used.add(currency_heading)
        columns.append(
            PropertyColumn(
                key=key,
                definition=definition,
                value_heading=value_heading,
                unit_heading=unit_heading,
                currency_heading=currency_heading,
                is_money=is_money,
            )
        )
    return columns


def _all_headings(columns: Sequence[PropertyColumn]) -> list[str]:
    headings = list(BASE_HEADINGS)
    for column in columns:
        headings.append(column.value_heading)
        if column.unit_heading is not None:
            headings.append(column.unit_heading)
        if column.currency_heading is not None:
            headings.append(column.currency_heading)
    headings.extend(TRAILING_HEADINGS)
    return headings


def _property_definitions(
    data: DefinitionData,
) -> tuple[dict[str, AttributeDefinition], dict[str, AttributeDefinition]]:
    active: dict[str, AttributeDefinition] = {}
    latest: dict[str, AttributeDefinition] = {}
    for definition in data.definitions:
        key = definition.stable_key
        current_latest = latest.get(key)
        if current_latest is None or definition.revision > current_latest.revision:
            latest[key] = definition
        if definition.retired_at is None:
            current_active = active.get(key)
            if current_active is None or definition.revision > current_active.revision:
                active[key] = definition
    return active, latest


def _requested_property_keys(
    properties: Sequence[str] | None,
    active: dict[str, AttributeDefinition],
) -> list[str] | None:
    if properties is None:
        return None
    if len(properties) > MAX_PROPERTIES:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=phrase("At most {max} properties are allowed", max=MAX_PROPERTIES),
        )
    selected: list[str] = []
    seen: set[str] = set()
    for key in properties:
        if key not in active:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=f"Unknown property: {key}",
            )
        if key not in seen:
            seen.add(key)
            selected.append(key)
    return selected


async def _property_usage(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: Sequence[uuid.UUID],
) -> tuple[set[str], set[str]]:
    if not node_ids:
        return set(), set()
    reviewed = NodeAttributeValue.review_state.in_(("accepted", "edited"))
    has_unit = and_(
        NodeAttributeValue.unit.is_not(None),
        func.btrim(NodeAttributeValue.unit) != "",
    )
    rows = (
        await session.execute(
            select(
                NodeAttributeValue.node_id,
                AttributeDefinition.stable_key,
                func.bool_or(reviewed).label("has_reviewed"),
                func.bool_or(and_(reviewed, has_unit)).label("reviewed_unit"),
                func.bool_or(and_(NodeAttributeValue.review_state == "proposed", has_unit)).label(
                    "proposed_unit"
                ),
            )
            .join(
                AttributeDefinition,
                and_(
                    AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
                    AttributeDefinition.workspace_id == workspace_id,
                ),
            )
            .where(
                NodeAttributeValue.workspace_id == workspace_id,
                NodeAttributeValue.node_id == any_(sql_cast(list(node_ids), ARRAY(Uuid))),
                NodeAttributeValue.is_current,
                NodeAttributeValue.review_state.not_in(("rejected", "superseded")),
            )
            .group_by(NodeAttributeValue.node_id, AttributeDefinition.stable_key)
        )
    ).all()
    present: set[str] = set()
    with_unit: set[str] = set()
    for _node_id, stable_key, has_reviewed, reviewed_unit, proposed_unit in rows:
        present.add(stable_key)
        if has_reviewed:
            if reviewed_unit:
                with_unit.add(stable_key)
        elif proposed_unit:
            with_unit.add(stable_key)
    return present, with_unit


def _unit_text(unit: str | None) -> str:
    return unit if isinstance(unit, str) and unit.strip() else ""


def _property_column_cells(
    entries: list[tuple[NodeAttributeValue, AttributeDefinition]],
    column: PropertyColumn,
) -> tuple[Cell, Cell | None, Cell | None, bool]:
    matching = [
        (value, definition) for value, definition in entries if definition.stable_key == column.key
    ]
    reviewed = [
        (value, definition)
        for value, definition in matching
        if value.review_state in REVIEWED_STATES
    ]
    chosen = reviewed or matching
    empty = Cell("")
    unit_cell = None if column.unit_heading is None else empty
    currency_cell = None if column.currency_heading is None else empty
    if not chosen:
        return empty, unit_cell, currency_cell, False

    value_cells: list[Cell] = []
    currency_cells: list[Cell] = []
    unit_cells: list[Cell] = []
    for value, _definition in chosen:
        if column.is_money:
            raw = value.value
            if isinstance(raw, dict):
                value_cells.append(format_money_amount(raw.get("amount")))
                currency_cells.append(format_value(raw.get("currency")))
            else:
                value_cells.append(format_value(raw))
                currency_cells.append(empty)
        else:
            value_cells.append(format_value(value.value))
        if column.unit_heading is not None:
            unit_cells.append(format_value(_unit_text(value.unit)))
    return (
        _join_cells(value_cells),
        _join_cells(unit_cells) if column.unit_heading is not None else None,
        _join_cells(currency_cells) if column.currency_heading is not None else None,
        not reviewed,
    )


def _record_row(
    node: Node,
    values: RecordValues,
    data: DefinitionData,
    columns: Sequence[PropertyColumn],
) -> list[Cell]:
    unreviewed: list[str] = []
    row: list[Cell] = [Cell(str(node.id)), Cell(values.codes.get(node.id) or "")]

    title = values.titles.get(node.id)
    row.append(Cell(title.title if title is not None and title.title is not None else ""))
    if title is not None and title.suggested:
        unreviewed.append("Name")
    kind = data.kinds_by_id.get(node.kind_id)
    row.append(Cell(kind.display_name if kind is not None else ""))
    description = values.descriptions.get(node.id)
    row.append(
        Cell(description.text if description is not None and description.text is not None else "")
    )
    if description is not None and description.suggested:
        unreviewed.append("Description")
    path = values.paths.get(node.id, [])
    row.append(Cell(" > ".join(part or "" for part in path)))
    if path and values.path_unreviewed.get(node.id):
        unreviewed.append("Place")

    # As in Find: a category or collection that is no longer in use must not stand in
    # for a current one. The workspace export still has them.
    categories = [
        (value, taxon)
        for value, taxon in values.categories.get(node.id, [])
        if taxon.archived_at is None and taxon.governance_state == "governed"
    ]
    reviewed_categories = [
        (value, taxon) for value, taxon in categories if value.review_state in REVIEWED_STATES
    ]
    chosen_categories = reviewed_categories or categories
    row.append(
        Cell(
            "; ".join(
                " > ".join(data.category_paths.get(taxon.id, (taxon.display_name,)))
                for _value, taxon in chosen_categories
            )
        )
    )
    if chosen_categories and not reviewed_categories:
        unreviewed.append("Category")

    tags = values.tags.get(node.id, [])
    reviewed_tags = [(value, tag) for value, tag in tags if value.review_state in REVIEWED_STATES]
    chosen_tags = reviewed_tags or tags
    row.append(Cell("; ".join(tag.name for _value, tag in chosen_tags)))
    if chosen_tags and not reviewed_tags:
        unreviewed.append("Tags")

    collections = [
        collection
        for collection in values.collections.get(node.id, [])
        if collection.archived_at is None
    ]
    row.append(Cell("; ".join(collection.display_name for collection in collections)))

    property_entries = values.properties.get(node.id, [])
    for column in columns:
        value_cell, unit_cell, currency_cell, property_unreviewed = _property_column_cells(
            property_entries, column
        )
        row.append(value_cell)
        if unit_cell is not None:
            row.append(unit_cell)
        if currency_cell is not None:
            row.append(currency_cell)
        if property_unreviewed:
            if value_cell.text:
                unreviewed.append(column.value_heading)
            if unit_cell is not None and unit_cell.text and column.unit_heading is not None:
                unreviewed.append(column.unit_heading)
            if (
                currency_cell is not None
                and currency_cell.text
                and column.currency_heading is not None
            ):
                unreviewed.append(column.currency_heading)

    row.extend(
        (
            Cell(format_utc(node.created_at) or ""),
            Cell(format_utc(node.updated_at) or ""),
            Cell(format_utc(node.archived_at) or ""),
            Cell("; ".join(unreviewed)),
        )
    )
    return row


def _property_sort_key(definition: AttributeDefinition, key: str) -> tuple[int, str, str, str]:
    return (
        -definition.display_priority,
        definition.display_name.casefold(),
        definition.display_name,
        key,
    )


async def read_records_csv(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    resolution: CatalogueFilterResolution,
    properties: Sequence[str] | None,
    valued: bool = False,
    created_at: datetime | None = None,
) -> PreparedRecordsCsv:
    workspace = await session.scalar(select(Workspace).where(Workspace.id == workspace_id))
    if workspace is None:
        raise LookupError("Workspace not found")
    created = created_at or datetime.now(UTC)
    data = await load_definitions(session, workspace_id)
    active_definitions, latest_definitions = _property_definitions(data)
    requested_keys = _requested_property_keys(properties, active_definitions)

    if resolution.code_unresolved:
        matching_ids: list[uuid.UUID] = []
    else:
        matching_ids = await catalogue_matching_ids(
            session,
            workspace_id=workspace_id,
            normalized_query=resolution.normalized_query,
            has_query=bool(resolution.normalized_query),
            include_lexical=True,
            explicit_code_key=resolution.explicit_code_key,
            filters=resolution.filters,
        )
    counted = await counted_values(session, workspace_id, matching_ids) if valued else {}
    if valued:
        matching_ids = [node_id for node_id in matching_ids if node_id in counted]
    present_keys, unit_keys = await _property_usage(
        session,
        workspace_id=workspace_id,
        node_ids=matching_ids,
    )
    if valued:
        present_keys -= set(MONEY_KEYS)
        present_keys.update(key for keys in counted.values() for key in keys)
    if requested_keys is not None:
        selected_keys = requested_keys
        metadata_by_key = {key: active_definitions[key] for key in selected_keys}
    else:
        metadata_by_key = {
            key: active_definitions.get(key, latest_definitions[key])
            for key in present_keys
            if key in active_definitions or key in latest_definitions
        }
        selected_keys = sorted(
            metadata_by_key,
            key=lambda key: _property_sort_key(metadata_by_key[key], key),
        )
    columns = build_property_columns(selected_keys, metadata_by_key, unit_keys)
    headings = _all_headings(columns)

    spool = new_text_spool()
    records = 0
    try:
        text_stream = io.TextIOWrapper(spool, encoding="utf-8-sig", newline="")
        try:
            writer = csv.writer(text_stream, lineterminator="\r\n")
            writer.writerow([guard_formula(heading) for heading in headings])
            for start in range(0, len(matching_ids), CHUNK_SIZE):
                chunk_ids = matching_ids[start : start + CHUNK_SIZE]
                chunk_nodes = list(
                    (
                        await session.scalars(
                            select(Node).where(
                                Node.workspace_id == workspace_id,
                                Node.id.in_(chunk_ids),
                            )
                        )
                    ).all()
                )
                nodes_by_id = {node.id: node for node in chunk_nodes}
                ordered_nodes = [
                    nodes_by_id[node_id] for node_id in chunk_ids if node_id in nodes_by_id
                ]
                values = await load_record_values(
                    session,
                    workspace_id=workspace_id,
                    nodes=ordered_nodes,
                )
                for node in ordered_nodes:
                    if valued:
                        # The file has the amounts that the totals count, and no others.
                        values.properties[node.id] = [
                            (value, definition)
                            for value, definition in values.properties.get(node.id, [])
                            if definition.stable_key not in MONEY_KEYS
                            or counted[node.id].get(definition.stable_key) == value.id
                        ]
                    row = _record_row(node, values, data, columns)
                    writer.writerow([render_cell(cell) for cell in row])
                    records += 1
            text_stream.flush()
        finally:
            with suppress(Exception):
                text_stream.flush()
            text_stream.detach()
        spool.seek(0)
    except BaseException:
        spool.close()
        raise
    return PreparedRecordsCsv(
        created_at=created,
        workspace_slug=workspace.slug,
        records=records,
        stream=spool,
    )


async def prepare_records_csv(
    session_factory: async_sessionmaker[AsyncSession],
    *,
    workspace_id: uuid.UUID,
    resolution: CatalogueFilterResolution,
    properties: Sequence[str] | None,
    valued: bool = False,
    created_at: datetime | None = None,
) -> PreparedRecordsCsv:
    """Read one repeatable-read, read-only snapshot of matching records."""

    prepared: PreparedRecordsCsv | None = None
    try:
        async with session_factory() as session, session.begin():
            await session.execute(
                text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            )
            prepared = await read_records_csv(
                session,
                workspace_id=workspace_id,
                resolution=resolution,
                properties=properties,
                valued=valued,
                created_at=created_at,
            )
    except BaseException:
        if prepared is not None:
            prepared.close()
        raise
    assert prepared is not None
    return prepared


def stream_prepared_csv(
    prepared: PreparedRecordsCsv,
    *,
    chunk_size: int = STREAM_CHUNK_BYTES,
) -> Iterator[bytes]:
    try:
        while chunk := prepared.stream.read(chunk_size):
            yield chunk
    finally:
        prepared.close()
