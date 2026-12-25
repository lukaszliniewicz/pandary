"""What was paid for things and what they would fetch, added up per currency.

Only confirmed values count.  Amounts stay exact decimals, currencies are never
converted, and the two properties are never added to each other.
"""

from __future__ import annotations

import uuid
from collections import Counter, defaultdict
from collections.abc import Collection as AbstractCollection
from collections.abc import Iterable, Mapping
from dataclasses import dataclass, field
from decimal import Decimal
from typing import Literal

from sqlalchemy import ARRAY, TextClause, Uuid, any_, bindparam, cast, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import AttributeDefinition, Collection, Node, Taxon
from pandary.domain.containment import is_container_flags
from pandary.domain.valuations import (
    VALUATION_AMOUNT_PATTERN,
    VALUATION_CURRENCY_PATTERN,
    is_valuation_value_schema,
)
from pandary.search.embeddings import (
    CATALOGUE_NODE_ELIGIBILITY_CTES,
    CatalogueCandidateFilters,
)

ValueGrouping = Literal["place", "category", "collection"]
#: "self" is the chosen place, "rest" what belongs to none of the other rows.
ValueRowKind = Literal["group", "self", "rest"]

MoneyKey = Literal["purchase_price", "resale_value"]
MONEY_KEYS: tuple[MoneyKey, ...] = ("purchase_price", "resale_value")


@dataclass(frozen=True, slots=True)
class ValueScope:
    location_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    collection_id: uuid.UUID | None = None

    def filters(self) -> CatalogueCandidateFilters:
        return CatalogueCandidateFilters(
            location_id=self.location_id,
            category_id=self.category_id,
            collection_id=self.collection_id,
        )


@dataclass(frozen=True, slots=True)
class MoneyProperties:
    """The money properties in use, and the revisions their values may have."""

    names: dict[MoneyKey, str]
    definition_ids: tuple[uuid.UUID, ...]


@dataclass(frozen=True, slots=True)
class MoneyFact:
    amount: Decimal
    currency: str
    basis: str
    value: Mapping[str, object]


#: The confirmed values of each record, by property key.
ValuedRecords = dict[uuid.UUID, dict[str, MoneyFact]]


@dataclass(slots=True)
class MoneySum:
    """One column of one row."""

    amounts: defaultdict[str, Decimal] = field(default_factory=lambda: defaultdict(Decimal))
    uses: Counter[str] = field(default_factory=Counter)
    records: int = 0
    estimates: int = 0

    def add(self, fact: MoneyFact) -> None:
        self.amounts[fact.currency] += fact.amount
        self.uses[fact.currency] += 1
        self.records += 1
        self.estimates += fact.basis == "estimate"

    def currencies(self) -> list[str]:
        """The most used one first.  Every row follows the order of the total."""

        return sorted(self.amounts, key=lambda currency: (-self.uses[currency], currency))


@dataclass(slots=True)
class ValueRow:
    kind: ValueRowKind
    id: uuid.UUID | None
    records: int = 0
    sums: dict[str, MoneySum] = field(
        default_factory=lambda: {key: MoneySum() for key in MONEY_KEYS}
    )

    def add(self, facts: Mapping[str, MoneyFact]) -> None:
        self.records += 1
        for key, fact in facts.items():
            self.sums[key].add(fact)


@dataclass(frozen=True, slots=True)
class TrailPart:
    id: uuid.UUID
    name: str | None


async def money_properties(session: AsyncSession, workspace_id: uuid.UUID) -> MoneyProperties:
    definitions = [
        definition
        for definition in await session.scalars(
            select(AttributeDefinition)
            .where(
                AttributeDefinition.workspace_id == workspace_id,
                AttributeDefinition.stable_key.in_(MONEY_KEYS),
            )
            .order_by(AttributeDefinition.revision)
        )
        if is_valuation_value_schema(
            definition.stable_key, definition.value_type, definition.value_schema
        )
    ]
    # Later revisions overwrite earlier ones.  A retired property counts no more.
    current = {
        definition.stable_key: definition.display_name
        for definition in definitions
        if definition.retired_at is None
    }
    return MoneyProperties(
        names={key: current[key] for key in MONEY_KEYS if key in current},
        definition_ids=tuple(
            definition.id for definition in definitions if definition.stable_key in current
        ),
    )


# A value of a definition made by hand may be shaped differently.  It cannot be
# added up, so its record is listed among those without a value.
_CONFIRMED_SQL = """
    value.is_current
    AND value.review_state IN ('accepted', 'edited')
    AND value.attribute_definition_id = ANY(:definition_ids)
    AND value.value->>'amount' ~ :amount_pattern
    AND value.value->>'currency' ~ :currency_pattern
"""

_COUNTED_SQL = f"""
SELECT DISTINCT ON (value.node_id, definition.stable_key)
       value.node_id, definition.stable_key AS key, value.id, value.value
FROM {{records}} AS eligible
JOIN node_attribute_values AS value
  ON value.workspace_id = :workspace_id AND value.node_id = eligible.node_id
JOIN attribute_definitions AS definition
  ON definition.workspace_id = :workspace_id AND definition.id = value.attribute_definition_id
WHERE {_CONFIRMED_SQL}
ORDER BY value.node_id, definition.stable_key, value.created_at DESC, value.id DESC
"""

_VALUED_SQL = f"""
WITH RECURSIVE {CATALOGUE_NODE_ELIGIBILITY_CTES}
{_COUNTED_SQL.format(records="eligible_nodes")}
"""

_COUNTED_OF_SQL = _COUNTED_SQL.format(
    records="(SELECT unnest(CAST(:node_ids AS uuid[])) AS node_id)"
)

# A finished thing is sold in one piece, so what it would fetch stands for its parts too.
# What was paid for them still adds up.
_VALUED_AS_A_WHOLE_SQL = f"""
WITH RECURSIVE above AS (
    SELECT part.id AS part_id, part.parent_id AS whole_id
    FROM nodes AS part
    WHERE part.workspace_id = :workspace_id AND part.id = ANY(:node_ids) AND part.is_part
    UNION
    SELECT above.part_id, whole.parent_id
    FROM above
    JOIN nodes AS whole ON whole.workspace_id = :workspace_id AND whole.id = above.whole_id
    WHERE whole.is_part
)
SELECT DISTINCT above.part_id
FROM above
JOIN nodes AS whole
  ON whole.workspace_id = :workspace_id AND whole.id = above.whole_id
 AND whole.archived_at IS NULL AND whole.deleted_at IS NULL
JOIN node_attribute_values AS value
  ON value.workspace_id = :workspace_id AND value.node_id = above.whole_id
JOIN attribute_definitions AS definition
  ON definition.workspace_id = :workspace_id AND definition.id = value.attribute_definition_id
WHERE definition.stable_key = 'resale_value' AND {_CONFIRMED_SQL}
"""

# Each record is judged on its own, through the index on its current values.  As a
# join the planner has to guess how many values pass the patterns above.  It guesses
# far too few, and then compares every record with every value.
_JUDGED_CTES = f"""
WITH RECURSIVE {CATALOGUE_NODE_ELIGIBILITY_CTES}, judged AS MATERIALIZED (
    SELECT eligible.node_id, eligible.updated_at,
           EXISTS (
               SELECT 1 FROM node_attribute_values AS value
               WHERE value.workspace_id = :workspace_id
                 AND value.node_id = eligible.node_id
                 AND {_CONFIRMED_SQL}
           ) AS valued,
           EXISTS (
               SELECT 1 FROM node_attribute_values AS suggestion
               JOIN attribute_definitions AS suggested
                 ON suggested.workspace_id = :workspace_id
                AND suggested.id = suggestion.attribute_definition_id
               WHERE suggestion.workspace_id = :workspace_id
                 AND suggestion.node_id = eligible.node_id
                 AND suggestion.is_current
                 AND suggestion.review_state = 'proposed'
                 AND suggestion.attribute_definition_id = ANY(:definition_ids)
                 AND NOT EXISTS (
                     SELECT 1 FROM node_attribute_values AS value
                     JOIN attribute_definitions AS definition
                       ON definition.workspace_id = :workspace_id
                      AND definition.id = value.attribute_definition_id
                     WHERE value.workspace_id = :workspace_id
                       AND value.node_id = suggestion.node_id
                       AND definition.stable_key = suggested.stable_key
                       AND {_CONFIRMED_SQL}
                 )
           ) AS suggested,
           EXISTS (
               SELECT 1 FROM nodes AS node
               JOIN node_kind_attributes AS link
                 ON link.workspace_id = node.workspace_id AND link.node_kind_id = node.kind_id
               WHERE node.workspace_id = :workspace_id
                 AND node.id = eligible.node_id
                 AND link.attribute_definition_id = ANY(:definition_ids)
           ) AS can_have_value
    FROM eligible_nodes AS eligible
)
"""

_NOT_COUNTED_SQL = f"""
{_JUDGED_CTES}
SELECT count(*) FILTER (WHERE can_have_value AND NOT valued AND NOT suggested) AS missing,
       count(*) FILTER (WHERE suggested) AS suggested
FROM judged
"""

_MISSING_PAGE_SQL = f"""
{_JUDGED_CTES}
SELECT node_id FROM judged
WHERE can_have_value AND NOT valued AND NOT suggested
ORDER BY updated_at DESC, node_id
LIMIT :limit OFFSET :offset
"""


def _parameters(
    workspace_id: uuid.UUID, scope: ValueScope, properties: MoneyProperties
) -> dict[str, object]:
    return {
        "workspace_id": workspace_id,
        "definition_ids": list(properties.definition_ids),
        "amount_pattern": VALUATION_AMOUNT_PATTERN,
        "currency_pattern": VALUATION_CURRENCY_PATTERN,
        **scope.filters().parameters(),
    }


def _statement(sql: str) -> TextClause:
    return text(sql).bindparams(bindparam("definition_ids", type_=ARRAY(Uuid)))


async def load_valued_records(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    scope: ValueScope,
    properties: MoneyProperties,
) -> ValuedRecords:
    rows = await session.execute(
        _statement(_VALUED_SQL), _parameters(workspace_id, scope, properties)
    )
    found = list(rows)
    replaced = await _valued_as_a_whole(
        session, workspace_id, [row[0] for row in found if row[1] == "resale_value"], properties
    )
    records: ValuedRecords = defaultdict(dict)
    for node_id, key, _value_id, value in found:
        if key == "resale_value" and node_id in replaced:
            continue
        records[node_id][key] = MoneyFact(
            amount=Decimal(value["amount"]),
            currency=value["currency"],
            basis=str(value.get("basis") or ""),
            value=value,
        )
    return dict(records)


async def _valued_as_a_whole(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    node_ids: list[uuid.UUID],
    properties: MoneyProperties,
) -> set[uuid.UUID]:
    """The parts whose resale value is contained in that of the thing they are fitted in."""

    if not node_ids:
        return set()
    rows = await session.scalars(
        _statement(_VALUED_AS_A_WHOLE_SQL).bindparams(bindparam("node_ids", type_=ARRAY(Uuid))),
        {
            "workspace_id": workspace_id,
            "node_ids": node_ids,
            "definition_ids": list(properties.definition_ids),
            "amount_pattern": VALUATION_AMOUNT_PATTERN,
            "currency_pattern": VALUATION_CURRENCY_PATTERN,
        },
    )
    return set(rows)


async def count_not_counted(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    scope: ValueScope,
    properties: MoneyProperties,
) -> tuple[int, int]:
    """Records that could have a value and have none, and those with a suggested one
    for a property whose value nobody has confirmed."""

    row = (
        await session.execute(
            _statement(_NOT_COUNTED_SQL), _parameters(workspace_id, scope, properties)
        )
    ).one()
    return int(row.missing), int(row.suggested)


async def missing_value_page(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    scope: ValueScope,
    properties: MoneyProperties,
    limit: int,
    offset: int,
) -> list[uuid.UUID]:
    rows = await session.scalars(
        _statement(_MISSING_PAGE_SQL),
        {
            **_parameters(workspace_id, scope, properties),
            "limit": limit,
            "offset": offset,
        },
    )
    return list(rows)


async def counted_values(
    session: AsyncSession, workspace_id: uuid.UUID, node_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, dict[str, uuid.UUID]]:
    """The values of the given records that the totals count, by property key."""

    properties = await money_properties(session, workspace_id)
    rows = await session.execute(
        _statement(_COUNTED_OF_SQL).bindparams(bindparam("node_ids", type_=ARRAY(Uuid))),
        {
            "workspace_id": workspace_id,
            "node_ids": list(node_ids),
            "definition_ids": list(properties.definition_ids),
            "amount_pattern": VALUATION_AMOUNT_PATTERN,
            "currency_pattern": VALUATION_CURRENCY_PATTERN,
        },
    )
    found = list(rows)
    replaced = await _valued_as_a_whole(
        session, workspace_id, [row[0] for row in found if row[1] == "resale_value"], properties
    )
    counted: dict[uuid.UUID, dict[str, uuid.UUID]] = defaultdict(dict)
    for node_id, key, value_id, _value in found:
        if key != "resale_value" or node_id not in replaced:
            counted[node_id][key] = value_id
    return dict(counted)


@dataclass(frozen=True, slots=True)
class _Place:
    parent_id: uuid.UUID | None
    is_group: bool


_PLACES_SQL = """
WITH RECURSIVE chain AS (
    SELECT id, parent_id FROM nodes
    WHERE workspace_id = :workspace_id AND id = ANY(:node_ids)
    UNION
    SELECT parent.id, parent.parent_id
    FROM nodes AS parent
    JOIN chain ON chain.parent_id = parent.id
    WHERE parent.workspace_id = :workspace_id
)
SELECT chain.id, chain.parent_id, node.holds_items, kind.suggests_children, kind.is_structural,
       EXISTS (
           SELECT 1 FROM nodes AS child
           WHERE child.workspace_id = :workspace_id
             AND child.parent_id = chain.id
             AND child.deleted_at IS NULL
       ) AS has_children
FROM chain
JOIN nodes AS node ON node.workspace_id = :workspace_id AND node.id = chain.id
JOIN node_kinds AS kind ON kind.workspace_id = :workspace_id AND kind.id = node.kind_id
"""


async def _places(
    session: AsyncSession, workspace_id: uuid.UUID, node_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, _Place]:
    rows = await session.execute(
        text(_PLACES_SQL).bindparams(bindparam("node_ids", type_=ARRAY(Uuid))),
        {"workspace_id": workspace_id, "node_ids": list(node_ids)},
    )
    return {
        row.id: _Place(
            parent_id=row.parent_id,
            is_group=row.has_children
            or is_container_flags(
                holds_items=row.holds_items,
                suggests_children=row.suggests_children,
                is_structural=row.is_structural,
            ),
        )
        for row in rows
    }


#: The rows one record counts in.
RowKey = tuple[ValueRowKind, uuid.UUID | None]
_REST: RowKey = ("rest", None)


def _place_row(
    node_id: uuid.UUID, scope_id: uuid.UUID | None, places: Mapping[uuid.UUID, _Place]
) -> RowKey:
    if node_id == scope_id:
        return ("self", node_id)
    current = node_id
    while (place := places.get(current)) is not None:
        if place.parent_id is None or place.parent_id == scope_id:
            return ("group", current) if place.is_group else _REST
        current = place.parent_id
    return _REST


async def _active_categories(
    session: AsyncSession, workspace_id: uuid.UUID
) -> dict[uuid.UUID, uuid.UUID | None]:
    """Each category in use and the one above it, if that is in use as well."""

    parents = {
        row.id: row.parent_id
        for row in await session.execute(
            select(Taxon.id, Taxon.parent_id).where(
                Taxon.workspace_id == workspace_id,
                Taxon.governance_state == "governed",
                Taxon.archived_at.is_(None),
            )
        )
    }
    return {
        taxon_id: parent_id if parent_id in parents else None
        for taxon_id, parent_id in parents.items()
    }


def _category_row(
    taxon_id: uuid.UUID,
    scope_id: uuid.UUID | None,
    parents: Mapping[uuid.UUID, uuid.UUID | None],
) -> uuid.UUID | None:
    """The category right below the chosen one, or None when there is none."""

    current: uuid.UUID | None = taxon_id
    while current is not None and current != scope_id:
        above = parents.get(current)
        if above == scope_id:
            return current
        current = above
    return None


# The same rule as the category filter in Find, which these rows open.
_NODE_CATEGORIES_SQL = """
SELECT value.node_id, value.taxon_id
FROM node_taxon_values AS value
WHERE value.workspace_id = :workspace_id
  AND value.node_id = ANY(:node_ids)
  AND value.is_current
  AND value.review_state NOT IN ('rejected', 'superseded')
"""

_NODE_COLLECTIONS_SQL = """
SELECT membership.node_id, membership.collection_id
FROM node_collection_memberships AS membership
JOIN collections AS collection
  ON collection.workspace_id = membership.workspace_id
 AND collection.id = membership.collection_id
WHERE membership.workspace_id = :workspace_id
  AND membership.node_id = ANY(:node_ids)
  AND collection.archived_at IS NULL
"""


async def rows_by_record(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: AbstractCollection[uuid.UUID],
    scope: ValueScope,
    group_by: ValueGrouping,
) -> dict[uuid.UUID, set[RowKey]]:
    if group_by == "place":
        places = await _places(session, workspace_id, node_ids)
        return {node_id: {_place_row(node_id, scope.location_id, places)} for node_id in node_ids}
    found: dict[uuid.UUID, set[RowKey]] = {node_id: set() for node_id in node_ids}
    statement = text(
        _NODE_CATEGORIES_SQL if group_by == "category" else _NODE_COLLECTIONS_SQL
    ).bindparams(bindparam("node_ids", type_=ARRAY(Uuid)))
    links = await session.execute(
        statement, {"workspace_id": workspace_id, "node_ids": list(node_ids)}
    )
    if group_by == "category":
        parents = await _active_categories(session, workspace_id)
        for node_id, taxon_id in links:
            row = _category_row(taxon_id, scope.category_id, parents)
            if row is not None and taxon_id in parents:
                found[node_id].add(("group", row))
    elif scope.collection_id is None:
        for node_id, collection_id in links:
            found[node_id].add(("group", collection_id))
    return {node_id: rows or {_REST} for node_id, rows in found.items()}


def total_rows(
    records: ValuedRecords, rows: Mapping[uuid.UUID, set[RowKey]]
) -> tuple[ValueRow, list[ValueRow]]:
    """The total, which counts each record once, and one row per group."""

    total = ValueRow(kind="rest", id=None)
    groups: dict[RowKey, ValueRow] = {}
    for node_id, facts in records.items():
        total.add(facts)
        for key in rows[node_id]:
            groups.setdefault(key, ValueRow(kind=key[0], id=key[1])).add(facts)
    return total, list(groups.values())


async def record_names(
    session: AsyncSession, workspace_id: uuid.UUID, node_ids: Iterable[uuid.UUID]
) -> dict[uuid.UUID, str | None]:
    """Names as Find shows them."""

    rows = await session.execute(
        text(
            """
            SELECT node.id, COALESCE(document.title, node.provisional_name) AS name
            FROM nodes AS node
            LEFT JOIN catalogue_documents AS document
              ON document.workspace_id = node.workspace_id AND document.node_id = node.id
            WHERE node.workspace_id = :workspace_id AND node.id = ANY(:node_ids)
            """
        ).bindparams(bindparam("node_ids", type_=ARRAY(Uuid))),
        {"workspace_id": workspace_id, "node_ids": list(node_ids)},
    )
    return {row.id: row.name for row in rows}


async def row_names(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    group_by: ValueGrouping,
    ids: list[uuid.UUID],
) -> dict[uuid.UUID, str | None]:
    if group_by == "place":
        return await record_names(session, workspace_id, ids)
    model = Taxon if group_by == "category" else Collection
    rows = await session.execute(
        select(model.id, model.display_name).where(
            model.workspace_id == workspace_id, model.id == any_(cast(ids, ARRAY(Uuid)))
        )
    )
    return {row.id: row.display_name for row in rows}


async def place_trail(
    session: AsyncSession, workspace_id: uuid.UUID, node_id: uuid.UUID
) -> list[TrailPart]:
    """The chosen place and those around it, outermost first.  Empty if it is gone."""

    deleted = await session.scalar(
        select(Node.deleted_at.is_not(None)).where(
            Node.workspace_id == workspace_id, Node.id == node_id
        )
    )
    if deleted is not False:
        return []
    places = await _places(session, workspace_id, [node_id])
    names = await record_names(session, workspace_id, places)
    trail: list[TrailPart] = []
    current: uuid.UUID | None = node_id
    while current is not None and (place := places.get(current)) is not None:
        trail.append(TrailPart(id=current, name=names.get(current)))
        current = place.parent_id
    return trail[::-1]


async def category_trail(
    session: AsyncSession, workspace_id: uuid.UUID, category_id: uuid.UUID
) -> list[TrailPart]:
    parents = await _active_categories(session, workspace_id)
    if category_id not in parents:
        return []
    ids: list[uuid.UUID] = []
    current: uuid.UUID | None = category_id
    while current is not None:
        ids.append(current)
        current = parents[current]
    names = await row_names(session, workspace_id, "category", ids)
    return [TrailPart(id=taxon_id, name=names.get(taxon_id)) for taxon_id in reversed(ids)]
