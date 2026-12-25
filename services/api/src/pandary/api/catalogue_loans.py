"""Who has what: catalogue records that are lent out."""

from __future__ import annotations

import uuid
from datetime import date

from fastapi import APIRouter, Query
from pydantic import BaseModel
from sqlalchemy import text

from pandary.api.catalogue_due import DATED_VALUES_SQL, CatalogueListKind
from pandary.dependencies import DatabaseSession, PrincipalDependency

router = APIRouter(tags=["catalogue"])

_LOANS_SQL = text(
    DATED_VALUES_SQL
    + """
    SELECT node.id AS node_id,
           document.title,
           kind.stable_key AS kind_key,
           kind.display_name AS kind_display_name,
           COALESCE(parent_document.title, parent.provisional_name) AS place,
           document.representative_media_id,
           loan.lent_to,
           loan.lent_on,
           loan.due_back,
           node.version AS node_revision,
           COUNT(*) OVER () AS total
    FROM node_due_values AS loan
    JOIN catalogue_documents AS document
      ON document.workspace_id = :workspace_id
     AND document.node_id = loan.node_id
    JOIN nodes AS node
      ON node.workspace_id = :workspace_id
     AND node.id = loan.node_id
    JOIN node_kinds AS kind
      ON kind.workspace_id = node.workspace_id
     AND kind.id = node.kind_id
    LEFT JOIN nodes AS parent
      ON parent.workspace_id = node.workspace_id
     AND parent.id = node.parent_id
    LEFT JOIN catalogue_documents AS parent_document
      ON parent_document.workspace_id = :workspace_id
     AND parent_document.node_id = parent.id
    WHERE loan.lent_to IS NOT NULL
      AND node.deleted_at IS NULL
      AND node.archived_at IS NULL
    ORDER BY lower(btrim(loan.lent_to)) ASC,
             loan.due_back ASC NULLS LAST,
             loan.lent_on ASC NULLS LAST,
             document.title ASC NULLS LAST,
             node.id ASC
    LIMIT :limit
    """
)

# Offered while a name is typed. Loans that ended count too, so nobody is spelled anew.
_BORROWERS_SQL = text(
    """
    SELECT name
    FROM (
        SELECT DISTINCT ON (lower(btrim(value.value #>> '{}')))
               btrim(value.value #>> '{}') AS name,
               value.created_at
        FROM node_attribute_values AS value
        JOIN attribute_definitions AS definition
          ON definition.workspace_id = value.workspace_id
         AND definition.id = value.attribute_definition_id
        WHERE value.workspace_id = :workspace_id
          AND definition.stable_key = 'lent_to'
          AND definition.value_type = 'text'
          AND value.review_state NOT IN ('proposed', 'rejected')
        ORDER BY lower(btrim(value.value #>> '{}')), value.created_at DESC
    ) AS latest
    ORDER BY created_at DESC, name ASC
    LIMIT 50
    """
)


class LoanItem(BaseModel):
    node_id: uuid.UUID
    title: str | None
    kind: CatalogueListKind
    place: str | None
    representative_media_id: uuid.UUID | None
    lent_to: str
    lent_on: date | None
    due_back: date | None
    node_revision: int


class LoanListResponse(BaseModel):
    items: list[LoanItem]
    total: int
    borrowers: list[str]


@router.get("/loans", response_model=LoanListResponse)
async def loans(
    principal: PrincipalDependency,
    session: DatabaseSession,
    limit: int = Query(default=200, ge=1, le=500),
) -> LoanListResponse:
    """Everything lent out, by borrower, with the names used for loans so far."""
    workspace = {"workspace_id": principal.workspace_id}
    rows = (await session.execute(_LOANS_SQL, {**workspace, "limit": limit})).mappings().all()
    borrowers = (await session.execute(_BORROWERS_SQL, workspace)).scalars().all()
    return LoanListResponse(
        items=[
            LoanItem(
                node_id=row["node_id"],
                title=row["title"],
                kind=CatalogueListKind(
                    key=row["kind_key"],
                    display_name=row["kind_display_name"],
                ),
                place=row["place"],
                representative_media_id=row["representative_media_id"],
                lent_to=row["lent_to"],
                lent_on=row["lent_on"],
                due_back=row["due_back"],
                node_revision=int(row["node_revision"]),
            )
            for row in rows
        ],
        total=int(rows[0]["total"]) if rows else 0,
        borrowers=list(borrowers),
    )
