"""Things kept in stock: what to buy, and what there is enough of."""

from __future__ import annotations

import uuid
from decimal import Decimal

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import text

from pandary.api.catalogue_due import CatalogueListKind
from pandary.dependencies import DatabaseSession, PrincipalDependency

router = APIRouter(tags=["catalogue"])

# One row per live record with a minimum or a number to buy. Only confirmed values count,
# and a record without a confirmed quantity is one thing.
_STOCK_LEVELS_SQL = """
    WITH active_stock_definitions AS (
        SELECT DISTINCT stable_key
        FROM attribute_definitions
        WHERE workspace_id = :workspace_id
          AND retired_at IS NULL
          AND value_type = 'number'
          AND stable_key IN ('quantity', 'minimum_quantity', 'to_buy')
    ), stock_values AS (
        SELECT DISTINCT ON (value.node_id, definition.stable_key)
               value.node_id, definition.stable_key, value.numeric_value
        FROM node_attribute_values AS value
        JOIN attribute_definitions AS definition
          ON definition.workspace_id = value.workspace_id
         AND definition.id = value.attribute_definition_id
         AND definition.value_type = 'number'
        JOIN active_stock_definitions AS active
          ON active.stable_key = definition.stable_key
        WHERE value.workspace_id = :workspace_id
          AND value.is_current
          AND value.review_state IN ('accepted', 'edited')
        ORDER BY value.node_id, definition.stable_key, value.created_at DESC, value.id DESC
    ), counted AS (
        SELECT node_id,
               COALESCE(max(numeric_value) FILTER (WHERE stable_key = 'quantity'), 1) AS quantity,
               max(numeric_value) FILTER (WHERE stable_key = 'minimum_quantity') AS minimum,
               max(numeric_value) FILTER (WHERE stable_key = 'to_buy') AS to_buy
        FROM stock_values
        GROUP BY node_id
    ), stock_levels AS (
        SELECT counted.*,
               GREATEST(counted.minimum - counted.quantity, counted.to_buy, 0) AS buy,
               node.version AS node_revision,
               node.kind_id,
               node.parent_id
        FROM counted
        JOIN nodes AS node
          ON node.workspace_id = :workspace_id
         AND node.id = counted.node_id
         AND node.deleted_at IS NULL
         AND node.archived_at IS NULL
        WHERE counted.minimum IS NOT NULL OR counted.to_buy IS NOT NULL
    )
"""

_STOCK_SQL = text(
    _STOCK_LEVELS_SQL
    + """
    SELECT stock.node_id,
           document.title,
           kind.stable_key AS kind_key,
           kind.display_name AS kind_display_name,
           COALESCE(parent_document.title, parent.provisional_name) AS place,
           document.representative_media_id,
           stock.quantity,
           stock.minimum,
           stock.to_buy,
           stock.buy,
           stock.node_revision,
           COUNT(*) OVER () AS total,
           COUNT(*) FILTER (WHERE stock.buy > 0) OVER () AS total_to_buy
    FROM stock_levels AS stock
    JOIN catalogue_documents AS document
      ON document.workspace_id = :workspace_id
     AND document.node_id = stock.node_id
    JOIN node_kinds AS kind
      ON kind.workspace_id = :workspace_id
     AND kind.id = stock.kind_id
    LEFT JOIN nodes AS parent
      ON parent.workspace_id = :workspace_id
     AND parent.id = stock.parent_id
    LEFT JOIN catalogue_documents AS parent_document
      ON parent_document.workspace_id = :workspace_id
     AND parent_document.node_id = parent.id
    ORDER BY (stock.buy > 0) DESC,
             lower(document.title) ASC NULLS LAST,
             stock.node_id ASC
    LIMIT :limit
    """
)

# What a person put on the list needs no reminder; what ran low by itself does.
LOW_STOCK_NOTIFICATION_SQL = text(
    _STOCK_LEVELS_SQL
    + """
    SELECT stock.node_id,
           COALESCE(document.title, kind.display_name) AS name,
           stock.quantity,
           stock.minimum
    FROM stock_levels AS stock
    JOIN node_kinds AS kind
      ON kind.workspace_id = :workspace_id
     AND kind.id = stock.kind_id
    LEFT JOIN catalogue_documents AS document
      ON document.workspace_id = :workspace_id
     AND document.node_id = stock.node_id
    WHERE stock.quantity < stock.minimum
    ORDER BY lower(COALESCE(document.title, kind.display_name)) ASC, stock.node_id ASC
    """
)


class StockItem(BaseModel):
    node_id: uuid.UUID
    title: str | None
    kind: CatalogueListKind
    place: str | None
    representative_media_id: uuid.UUID | None
    quantity: int | float
    minimum: int | float | None
    to_buy: int | float | None
    """What a person put on the list, whatever the minimum says."""
    buy: int | float
    """How many to buy now; 0 when there is enough."""
    node_revision: int


class StockListResponse(BaseModel):
    items: list[StockItem]
    total: int
    total_to_buy: int


def plain_number(value: Decimal) -> int | float:
    """A count as people write it. Settings may have allowed parts of a unit."""
    return int(value) if value == value.to_integral_value() else float(value)


@router.get("/stock", response_model=StockListResponse)
async def stock(
    principal: PrincipalDependency,
    session: DatabaseSession,
    limit: int = Query(default=200, ge=1, le=500),
) -> StockListResponse:
    """Everything kept in stock or put on the shopping list, what to buy first."""
    rows = (
        (
            await session.execute(
                _STOCK_SQL, {"workspace_id": principal.workspace_id, "limit": limit}
            )
        )
        .mappings()
        .all()
    )
    return StockListResponse(
        items=[
            StockItem(
                node_id=row["node_id"],
                title=row["title"],
                kind=CatalogueListKind(
                    key=row["kind_key"],
                    display_name=row["kind_display_name"],
                ),
                place=row["place"],
                representative_media_id=row["representative_media_id"],
                quantity=plain_number(row["quantity"]),
                minimum=None if row["minimum"] is None else plain_number(row["minimum"]),
                to_buy=None if row["to_buy"] is None else plain_number(row["to_buy"]),
                buy=plain_number(row["buy"]),
                node_revision=int(row["node_revision"]),
            )
            for row in rows
        ],
        total=int(rows[0]["total"]) if rows else 0,
        total_to_buy=int(rows[0]["total_to_buy"]) if rows else 0,
    )
