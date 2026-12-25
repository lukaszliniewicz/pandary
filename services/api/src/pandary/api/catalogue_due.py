"""Catalogue records with an upcoming or overdue warranty, expiry, service or return date."""

from __future__ import annotations

import uuid
from datetime import date
from typing import Literal

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import text

from pandary.dependencies import DatabaseSession, PrincipalDependency

router = APIRouter(tags=["catalogue"])

# One row per record with its confirmed dates and loan, shared with the list of loans.
DATED_VALUES_SQL = """
    WITH active_due_definitions AS (
        SELECT DISTINCT stable_key, value_type
        FROM attribute_definitions
        WHERE workspace_id = :workspace_id
          AND retired_at IS NULL
          AND (
              (
                  stable_key IN (
                      'warranty_until', 'best_before', 'last_serviced', 'purchase_date',
                      'lent_on', 'due_back'
                  )
                  AND value_type = 'date'
              )
              OR (stable_key = 'lent_to' AND value_type = 'text')
              OR (stable_key = 'service_interval' AND value_type = 'number')
          )
    ), current_due_values AS (
        SELECT value.node_id,
               definition.stable_key,
               value.date_value,
               value.numeric_value,
               value.value #>> '{}' AS text_value,
               value.unit,
               value.created_at,
               value.id AS value_id
        FROM node_attribute_values AS value
        JOIN attribute_definitions AS definition
          ON definition.workspace_id = value.workspace_id
         AND definition.id = value.attribute_definition_id
        JOIN active_due_definitions AS active
          ON active.stable_key = definition.stable_key
         AND active.value_type = definition.value_type
        WHERE value.workspace_id = :workspace_id
          AND value.is_current
          AND value.review_state IN ('accepted', 'edited')
    ), key_values AS (
        SELECT DISTINCT ON (node_id, stable_key)
               node_id, stable_key, date_value, numeric_value, text_value, unit
        FROM current_due_values
        ORDER BY node_id, stable_key, created_at DESC, value_id DESC
    ), node_due_values AS MATERIALIZED (
        SELECT node_id,
               max(date_value) FILTER (WHERE stable_key = 'warranty_until') AS warranty_until,
               max(date_value) FILTER (WHERE stable_key = 'best_before') AS best_before,
               max(date_value) FILTER (WHERE stable_key = 'last_serviced') AS last_serviced,
               max(date_value) FILTER (WHERE stable_key = 'purchase_date') AS purchase_date,
               max(numeric_value) FILTER (
                   WHERE stable_key = 'service_interval'
               ) AS service_interval,
               max(unit) FILTER (WHERE stable_key = 'service_interval') AS service_unit,
               max(text_value) FILTER (WHERE stable_key = 'lent_to') AS lent_to,
               max(date_value) FILTER (WHERE stable_key = 'lent_on') AS lent_on,
               max(date_value) FILTER (WHERE stable_key = 'due_back') AS due_back
        FROM key_values
        GROUP BY node_id
    )
"""

_DUE_RULES_SQL = (
    DATED_VALUES_SQL
    + """
    , date_reasons AS (
        SELECT node_id, 'warranty'::text AS reason, warranty_until AS due_on
        FROM node_due_values
        WHERE warranty_until IS NOT NULL
          AND warranty_until >= CAST(:today AS date)
          AND warranty_until <= CAST(:today AS date) + CAST(:within_days AS integer)
        UNION ALL
        SELECT node_id, 'expiry'::text, best_before
        FROM node_due_values
        WHERE best_before IS NOT NULL
          AND best_before <= CAST(:today AS date) + CAST(:within_days AS integer)
        UNION ALL
        SELECT node_id, 'loan'::text, due_back
        FROM node_due_values
        WHERE due_back IS NOT NULL
          AND due_back <= CAST(:today AS date) + CAST(:within_days AS integer)
    ), service_bases AS (
        SELECT node_id,
               COALESCE(last_serviced, purchase_date) AS base_date,
               service_interval AS interval_value,
               service_unit AS unit
        FROM node_due_values
        WHERE service_interval IS NOT NULL
          AND COALESCE(last_serviced, purchase_date) IS NOT NULL
    ), service_filtered AS MATERIALIZED (
        SELECT node_id, base_date, unit, interval_value
        FROM service_bases
        WHERE unit IN ('days', 'weeks', 'months', 'years')
          AND interval_value >= 1
          AND interval_value = trunc(interval_value)
          AND (
              (unit = 'days' AND interval_value <= 3700000)
              OR (unit = 'weeks' AND interval_value <= 530000)
              OR (unit = 'months' AND interval_value <= 120000)
              OR (unit = 'years' AND interval_value <= 10000)
          )
    ), service_inputs AS (
        SELECT node_id, base_date, unit, interval_value::integer AS amount
        FROM service_filtered
    ), service_due AS (
        SELECT node_id,
               CASE unit
                   WHEN 'days' THEN (base_date + make_interval(days => amount))::date
                   WHEN 'weeks' THEN (base_date + make_interval(weeks => amount))::date
                   WHEN 'months' THEN (base_date + make_interval(months => amount))::date
                   WHEN 'years' THEN (base_date + make_interval(years => amount))::date
               END AS due_on
        FROM service_inputs
    ), service_reasons AS (
        SELECT node_id, 'service'::text AS reason, due_on
        FROM service_due
        WHERE due_on IS NOT NULL
          AND due_on <= CAST(:today AS date) + CAST(:within_days AS integer)
          AND EXTRACT(YEAR FROM due_on) <= 9999
    ), due_reasons AS (
        SELECT node_id, reason, due_on FROM date_reasons
        UNION ALL
        SELECT node_id, reason, due_on FROM service_reasons
    )
"""
)

_DUE_CATALOGUE_SQL = text(
    _DUE_RULES_SQL
    + """
    SELECT due.node_id,
           document.title,
           kind.stable_key AS kind_key,
           kind.display_name AS kind_display_name,
           COALESCE(parent_document.title, parent.provisional_name) AS place,
           document.representative_media_id,
           due.reason,
           due.due_on,
           CASE WHEN due.reason = 'loan' THEN dated.lent_to END AS lent_to,
           CASE WHEN due.reason = 'loan' THEN dated.lent_on END AS lent_on,
           node.version AS node_revision,
           COUNT(*) OVER () AS total,
           COUNT(*) FILTER (
               WHERE due.due_on < CAST(:today AS date)
           ) OVER () AS overdue
    FROM due_reasons AS due
    JOIN node_due_values AS dated
      ON dated.node_id = due.node_id
    JOIN catalogue_documents AS document
      ON document.workspace_id = :workspace_id
     AND document.node_id = due.node_id
    JOIN nodes AS node
      ON node.workspace_id = :workspace_id
     AND node.id = due.node_id
    JOIN node_kinds AS kind
      ON kind.workspace_id = node.workspace_id
     AND kind.id = node.kind_id
    LEFT JOIN nodes AS parent
      ON parent.workspace_id = node.workspace_id
     AND parent.id = node.parent_id
    LEFT JOIN catalogue_documents AS parent_document
      ON parent_document.workspace_id = :workspace_id
     AND parent_document.node_id = parent.id
    WHERE node.deleted_at IS NULL
      AND node.archived_at IS NULL
    ORDER BY due.due_on ASC,
             document.title ASC NULLS LAST,
             due.node_id ASC,
             due.reason ASC
    LIMIT :limit
    """
)

# The same rules as the page, with no LIMIT: a long history of expired entries
# must not hide a newer one. Names are needed only for the first ten rows.
_DUE_NOTIFICATION_SQL = text(
    _DUE_RULES_SQL
    + """
    SELECT due.node_id,
           due.reason,
           due.due_on,
           CASE
               WHEN row_number() OVER (
                   ORDER BY due.due_on ASC, due.node_id ASC, due.reason ASC
               ) <= 10
               THEN COALESCE(document.title, kind.display_name)
           END AS name,
           COUNT(*) OVER () AS total,
           COUNT(*) FILTER (
               WHERE due.due_on < CAST(:today AS date)
           ) OVER () AS overdue
    FROM due_reasons AS due
    JOIN catalogue_documents AS document
      ON document.workspace_id = :workspace_id
     AND document.node_id = due.node_id
    JOIN nodes AS node
      ON node.workspace_id = :workspace_id
     AND node.id = due.node_id
    JOIN node_kinds AS kind
      ON kind.workspace_id = node.workspace_id
     AND kind.id = node.kind_id
    WHERE node.deleted_at IS NULL
      AND node.archived_at IS NULL
    ORDER BY due.due_on ASC,
             due.node_id ASC,
             due.reason ASC
    """
)


class CatalogueListKind(BaseModel):
    key: str
    display_name: str


class DueCatalogueItem(BaseModel):
    node_id: uuid.UUID
    title: str | None
    kind: CatalogueListKind
    place: str | None
    representative_media_id: uuid.UUID | None
    reason: Literal["warranty", "expiry", "service", "loan"]
    due_on: date
    # The loan that is due back, only with that reason.
    lent_to: str | None = None
    lent_on: date | None = None
    node_revision: int


class DueCatalogueResponse(BaseModel):
    items: list[DueCatalogueItem]
    total: int
    overdue: int


@router.get("/due", response_model=DueCatalogueResponse)
async def due_catalogue(
    principal: PrincipalDependency,
    session: DatabaseSession,
    today: date,
    within_days: int = Query(default=60, ge=0, le=3660),
    limit: int = Query(default=100, ge=1, le=200),
) -> DueCatalogueResponse:
    rows = (
        (
            await session.execute(
                _DUE_CATALOGUE_SQL,
                {
                    "workspace_id": principal.workspace_id,
                    "today": today,
                    "within_days": within_days,
                    "limit": limit,
                },
            )
        )
        .mappings()
        .all()
    )
    items = [
        DueCatalogueItem(
            node_id=row["node_id"],
            title=row["title"],
            kind=CatalogueListKind(
                key=row["kind_key"],
                display_name=row["kind_display_name"],
            ),
            place=row["place"],
            representative_media_id=row["representative_media_id"],
            reason=row["reason"],
            due_on=row["due_on"],
            lent_to=row["lent_to"],
            lent_on=row["lent_on"],
            node_revision=int(row["node_revision"]),
        )
        for row in rows
    ]
    return DueCatalogueResponse(
        items=items,
        total=int(rows[0]["total"]) if rows else 0,
        overdue=int(rows[0]["overdue"]) if rows else 0,
    )
