"""Totals of what was paid and what things would fetch, and the records behind them."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import CatalogueDocument, Collection, Node, NodeKind
from pandary.dependencies import DatabaseSession, PrincipalDependency
from pandary.domain.value_totals import (
    MONEY_KEYS,
    MoneyFact,
    MoneyKey,
    MoneySum,
    TrailPart,
    ValueGrouping,
    ValueRow,
    ValueRowKind,
    ValueScope,
    category_trail,
    count_not_counted,
    load_valued_records,
    missing_value_page,
    money_properties,
    place_trail,
    record_names,
    row_names,
    rows_by_record,
    total_rows,
)
from pandary.exports.reader import load_record_values

router = APIRouter(prefix="/catalogue", tags=["catalogue"])

#: Shown in the list for an insurer when a record has them.
_DETAIL_KEYS = ("brand", "model", "serial_number", "purchase_date")
_REVIEWED = ("accepted", "edited")


class CurrencyAmount(BaseModel):
    currency: str
    amount: str


class ValueColumn(BaseModel):
    key: MoneyKey
    name: str


class ValueSum(BaseModel):
    amounts: list[CurrencyAmount]
    records: int
    estimates: int


class ValueTotals(BaseModel):
    records: int
    purchase_price: ValueSum
    resale_value: ValueSum


class ValueGroup(ValueTotals):
    kind: ValueRowKind
    id: uuid.UUID | None
    name: str | None


class ValueTrailPart(BaseModel):
    id: uuid.UUID
    name: str | None


class CatalogueValuesResponse(BaseModel):
    columns: list[ValueColumn]
    total: ValueTotals
    groups: list[ValueGroup]
    # Some records count in more than one group, so the groups add up to more.
    overlapping: bool
    missing: int
    suggested: int
    place: list[ValueTrailPart]
    category: list[ValueTrailPart]
    collection: ValueTrailPart | None


class RecordValue(BaseModel):
    amount: str
    currency: str
    basis: str
    as_of: str | None


class ValuedRecord(BaseModel):
    node_id: uuid.UUID
    name: str | None
    kind_key: str
    kind_name: str
    code: str | None
    place: list[str | None]
    representative_media_id: uuid.UUID | None
    brand: str | None
    model: str | None
    serial_number: str | None
    purchase_date: date | None
    purchase_price: RecordValue | None
    resale_value: RecordValue | None


class ValuedRecordsResponse(BaseModel):
    items: list[ValuedRecord]
    total: int


def _value_scope(
    location_id: uuid.UUID | None = None,
    category_id: uuid.UUID | None = None,
    collection_id: uuid.UUID | None = None,
) -> ValueScope:
    return ValueScope(location_id=location_id, category_id=category_id, collection_id=collection_id)


ScopeDependency = Annotated[ValueScope, Depends(_value_scope)]


def _sum(value: MoneySum, total: MoneySum) -> ValueSum:
    return ValueSum(
        amounts=[
            CurrencyAmount(currency=currency, amount=format(value.amounts[currency], "f"))
            for currency in total.currencies()
            if currency in value.amounts
        ],
        records=value.records,
        estimates=value.estimates,
    )


def _sums(row: ValueRow, total: ValueRow) -> dict[str, ValueSum]:
    return {key: _sum(row.sums[key], total.sums[key]) for key in MONEY_KEYS}


def _trail(parts: list[TrailPart]) -> list[ValueTrailPart]:
    return [ValueTrailPart(id=part.id, name=part.name) for part in parts]


def _not_found(what: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail=f"{what} not found")


@router.get("/values", response_model=CatalogueValuesResponse)
async def catalogue_values(
    principal: PrincipalDependency,
    session: DatabaseSession,
    scope: ScopeDependency,
    group_by: ValueGrouping = "place",
) -> CatalogueValuesResponse:
    workspace_id = principal.workspace_id
    place: list[TrailPart] = []
    category: list[TrailPart] = []
    collection: ValueTrailPart | None = None
    if scope.location_id is not None:
        place = await place_trail(session, workspace_id, scope.location_id)
        if not place:
            raise _not_found("Place")
    if scope.category_id is not None:
        category = await category_trail(session, workspace_id, scope.category_id)
        if not category:
            raise _not_found("Category")
    if scope.collection_id is not None:
        name = await session.scalar(
            select(Collection.display_name).where(
                Collection.workspace_id == workspace_id,
                Collection.id == scope.collection_id,
                Collection.archived_at.is_(None),
            )
        )
        if name is None:
            raise _not_found("Collection")
        collection = ValueTrailPart(id=scope.collection_id, name=name)

    properties = await money_properties(session, workspace_id)
    records = await load_valued_records(
        session, workspace_id=workspace_id, scope=scope, properties=properties
    )
    rows = await rows_by_record(
        session, workspace_id=workspace_id, node_ids=records, scope=scope, group_by=group_by
    )
    total, groups = total_rows(records, rows)
    names = await row_names(
        session, workspace_id, group_by, [group.id for group in groups if group.id is not None]
    )
    missing, suggested = await count_not_counted(
        session, workspace_id=workspace_id, scope=scope, properties=properties
    )
    order = {"self": 0, "group": 1, "rest": 2}
    views = [
        ValueGroup(
            kind=group.kind,
            id=group.id,
            name=names.get(group.id) if group.id is not None else None,
            records=group.records,
            **_sums(group, total),
        )
        for group in groups
    ]
    views.sort(key=lambda view: (order[view.kind], (view.name or "").casefold(), str(view.id)))
    return CatalogueValuesResponse(
        columns=[ValueColumn(key=key, name=name) for key, name in properties.names.items()],
        total=ValueTotals(records=total.records, **_sums(total, total)),
        groups=views,
        overlapping=any(len(keys) > 1 for keys in rows.values()),
        missing=missing,
        suggested=suggested,
        place=_trail(place),
        category=_trail(category),
        collection=collection,
    )


def _record_value(fact: MoneyFact | None) -> RecordValue | None:
    if fact is None:
        return None
    as_of = fact.value.get("as_of")
    return RecordValue(
        amount=format(fact.amount, "f"),
        currency=fact.currency,
        basis=fact.basis,
        as_of=as_of if isinstance(as_of, str) else None,
    )


async def _record_views(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: list[uuid.UUID],
    facts: Mapping[uuid.UUID, Mapping[str, MoneyFact]],
) -> list[ValuedRecord]:
    """The records in the given order, with what an insurer asks for."""

    nodes = {
        node.id: node
        for node in await session.scalars(
            select(Node).where(Node.workspace_id == workspace_id, Node.id.in_(node_ids))
        )
    }
    kinds = {
        kind.id: kind
        for kind in await session.scalars(
            select(NodeKind).where(NodeKind.workspace_id == workspace_id)
        )
    }
    ordered = [nodes[node_id] for node_id in node_ids if node_id in nodes]
    values = await load_record_values(session, workspace_id=workspace_id, nodes=ordered)
    photos = {
        row.node_id: row.representative_media_id
        for row in await session.execute(
            select(CatalogueDocument.node_id, CatalogueDocument.representative_media_id).where(
                CatalogueDocument.workspace_id == workspace_id,
                CatalogueDocument.node_id.in_(node_ids),
            )
        )
    }
    views: list[ValuedRecord] = []
    for node in ordered:
        details: dict[str, object] = {}
        for value, definition in values.properties.get(node.id, []):
            if definition.stable_key in _DETAIL_KEYS and value.review_state in _REVIEWED:
                details[definition.stable_key] = (
                    value.date_value if definition.value_type == "date" else value.value
                )
        texts = {
            key: str(details[key]) if details.get(key) not in (None, "") else None
            for key in ("brand", "model", "serial_number")
        }
        bought = details.get("purchase_date")
        title = values.titles.get(node.id)
        money = facts.get(node.id, {})
        views.append(
            ValuedRecord(
                node_id=node.id,
                name=title.title if title is not None else None,
                kind_key=kinds[node.kind_id].stable_key,
                kind_name=kinds[node.kind_id].display_name,
                code=values.codes.get(node.id),
                place=values.paths.get(node.id, []),
                representative_media_id=photos.get(node.id),
                brand=texts["brand"],
                model=texts["model"],
                serial_number=texts["serial_number"],
                purchase_date=bought if isinstance(bought, date) else None,
                purchase_price=_record_value(money.get("purchase_price")),
                resale_value=_record_value(money.get("resale_value")),
            )
        )
    return views


@router.get("/values/records", response_model=ValuedRecordsResponse)
async def catalogue_value_records(
    principal: PrincipalDependency,
    session: DatabaseSession,
    scope: ScopeDependency,
    missing: bool = False,
    rest_of: ValueGrouping | None = None,
    limit: int = Query(default=100, ge=1, le=500),
    offset: int = Query(default=0, ge=0, le=1_000_000),
) -> ValuedRecordsResponse:
    """Records with a confirmed value by name, or with `missing` those without one.

    `rest_of` leaves only the records that belong to none of the groups which
    `GET /values` lists for that grouping.
    """

    workspace_id = principal.workspace_id
    properties = await money_properties(session, workspace_id)
    if missing:
        page = await missing_value_page(
            session,
            workspace_id=workspace_id,
            scope=scope,
            properties=properties,
            limit=limit,
            offset=offset,
        )
        total, _suggested = await count_not_counted(
            session, workspace_id=workspace_id, scope=scope, properties=properties
        )
        facts = {}
    else:
        facts = await load_valued_records(
            session, workspace_id=workspace_id, scope=scope, properties=properties
        )
        if rest_of is not None:
            rows = await rows_by_record(
                session,
                workspace_id=workspace_id,
                node_ids=facts,
                scope=scope,
                group_by=rest_of,
            )
            facts = {
                node_id: values
                for node_id, values in facts.items()
                if ("rest", None) in rows[node_id]
            }
        names = await record_names(session, workspace_id, facts)
        ordered = sorted(
            facts,
            key=lambda node_id: (
                not names.get(node_id),
                (names.get(node_id) or "").casefold(),
                node_id,
            ),
        )
        total = len(ordered)
        page = ordered[offset : offset + limit]
    return ValuedRecordsResponse(
        items=await _record_views(session, workspace_id=workspace_id, node_ids=page, facts=facts),
        total=total,
    )
