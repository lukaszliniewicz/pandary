"""Read-only value suggestions for catalogue filter controls."""

from typing import Literal
from uuid import UUID

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import text

from pandary.dependencies import DatabaseSession, PrincipalDependency
from pandary.search.embeddings import (
    CATALOGUE_NODE_ELIGIBILITY_CTES,
    CatalogueCandidateFilters,
    CategoryState,
)
from pandary.search.property_filters import (
    is_canonical_property_key,
    normalize_tag_filter,
    parse_property_filters,
    resolve_current_property_definitions,
    resolve_property_filters,
)

router = APIRouter(tags=["catalogue"])

_STRING_PROPERTY_TYPES = {"text", "enum", "identifier", "date"}


class CatalogueFilterSuggestion(BaseModel):
    value: str
    count: int


class CatalogueFilterValuesResponse(BaseModel):
    field: Literal["property", "tag"]
    key: str | None
    suggestions: list[CatalogueFilterSuggestion]
    has_more: bool


_PROPERTY_VALUES_QUERY = text(
    f"""
    WITH RECURSIVE {CATALOGUE_NODE_ELIGIBILITY_CTES}, raw_values AS (
        SELECT document.node_id,
               document.attributes -> CAST(:suggestion_key AS text) AS value
        FROM eligible_nodes AS eligible
        JOIN catalogue_documents AS document
          ON document.workspace_id = :workspace_id
         AND document.node_id = eligible.node_id
        JOIN nodes AS node
          ON node.workspace_id = document.workspace_id
         AND node.id = document.node_id
        JOIN node_kinds AS kind
          ON kind.workspace_id = node.workspace_id
         AND kind.id = node.kind_id
        WHERE kind.stable_key = ANY(CAST(:suggestion_kind_keys AS text[]))
    ), valid_values AS (
        SELECT node_id, value #>> '{{}}' AS value
        FROM raw_values
        WHERE jsonb_typeof(value) = 'string'
          AND nullif(btrim(value #>> '{{}}'), '') IS NOT NULL
          AND char_length(value #>> '{{}}') <= 200
          AND (
              CAST(:suggestion_type AS text) <> 'date'
              OR CASE
                  WHEN value #>> '{{}}'
                       ~ '^[0-9]{{4}}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$'
                  THEN CASE
                      WHEN substring(value #>> '{{}}', 1, 4) = '0000' THEN false
                      WHEN substring(value #>> '{{}}', 6, 2) IN ('04', '06', '09', '11')
                           AND substring(value #>> '{{}}', 9, 2) = '31' THEN false
                      WHEN substring(value #>> '{{}}', 6, 2) = '02'
                           AND substring(value #>> '{{}}', 9, 2) > '29' THEN false
                      WHEN substring(value #>> '{{}}', 6, 2) = '02'
                           AND substring(value #>> '{{}}', 9, 2) = '29'
                      THEN substring(value #>> '{{}}', 1, 4)::integer % 400 = 0
                           OR (
                               substring(value #>> '{{}}', 1, 4)::integer % 4 = 0
                               AND substring(value #>> '{{}}', 1, 4)::integer % 100 <> 0
                           )
                      ELSE true
                  END
                  ELSE false
              END
          )
    ), grouped_values AS (
        SELECT value, count(DISTINCT node_id)::integer AS count
        FROM valid_values
        WHERE CAST(:suggestion_query AS text) IS NULL
           OR strpos(lower(value), lower(CAST(:suggestion_query AS text))) > 0
        GROUP BY value
    )
    SELECT value, count
    FROM grouped_values
    ORDER BY count DESC, lower(value), value
    LIMIT :suggestion_limit
    """
)

_TAG_VALUES_QUERY = text(
    f"""
    WITH RECURSIVE {CATALOGUE_NODE_ELIGIBILITY_CTES}, raw_values AS (
        SELECT document.node_id, projected_tag.value
        FROM eligible_nodes AS eligible
        JOIN catalogue_documents AS document
          ON document.workspace_id = :workspace_id
         AND document.node_id = eligible.node_id
        CROSS JOIN LATERAL jsonb_array_elements(
            CASE
                WHEN jsonb_typeof(document.tags) = 'array' THEN document.tags
                ELSE '[]'::jsonb
            END
        ) AS projected_tag(value)
        WHERE jsonb_typeof(projected_tag.value) = 'string'
    ), valid_values AS (
        SELECT node_id, value #>> '{{}}' AS value
        FROM raw_values
        WHERE nullif(btrim(value #>> '{{}}'), '') IS NOT NULL
          AND char_length(value #>> '{{}}') <= 200
    ), grouped_values AS (
        SELECT value, count(DISTINCT node_id)::integer AS count
        FROM valid_values
        WHERE CAST(:suggestion_query AS text) IS NULL
           OR strpos(lower(value), lower(CAST(:suggestion_query AS text))) > 0
        GROUP BY value
    )
    SELECT value, count
    FROM grouped_values
    ORDER BY count DESC, lower(value), value
    LIMIT :suggestion_limit
    """
)


def _invalid(message: str) -> HTTPException:
    return HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=message)


@router.get("/filter-values", response_model=CatalogueFilterValuesResponse)
async def catalogue_filter_values(
    principal: PrincipalDependency,
    session: DatabaseSession,
    field: Literal["property", "tag"] = "property",
    key: str | None = Query(default=None, min_length=1, max_length=80),
    q: str | None = Query(default=None, max_length=200),
    limit: int = Query(default=20, ge=1, le=50),
    location_id: UUID | None = None,
    category_id: UUID | None = None,
    collection_id: UUID | None = None,
    kind: str | None = Query(default=None, max_length=80),
    state: str | None = Query(default=None, max_length=24),
    material: str | None = Query(default=None, max_length=160),
    colour: str | None = Query(default=None, max_length=160),
    condition: str | None = Query(default=None, max_length=160),
    tag: str | None = Query(default=None, max_length=200),
    property_filters: str | None = Query(default=None, max_length=8_192),
    loose_only: bool = False,
    include_archived: bool = False,
    category_state: CategoryState | None = None,
    scope: Literal["everything", "items", "places", "photos", "notes"] = "everything",
) -> CatalogueFilterValuesResponse:
    if field == "property":
        if key is None or not is_canonical_property_key(key):
            raise _invalid("A canonical property key is required for property suggestions")
    elif key is not None:
        raise _invalid("key is only valid for property suggestions")

    parsed_filters = parse_property_filters(property_filters)
    resolved_filters = await resolve_property_filters(
        session,
        workspace_id=principal.workspace_id,
        items=parsed_filters,
    )
    normalized_tag = normalize_tag_filter(tag)
    filters = CatalogueCandidateFilters(
        location_id=location_id,
        category_id=category_id,
        collection_id=collection_id,
        kind=kind,
        record_state=state,
        material=material,
        colour=colour,
        condition=condition,
        loose_only=loose_only,
        include_archived=include_archived,
        category_state=category_state,
        scope=scope,
        property_filters=resolved_filters,
        tag=normalized_tag,
    )

    if field == "property":
        assert key is not None
        definition = (
            await resolve_current_property_definitions(
                session,
                workspace_id=principal.workspace_id,
                keys=[key],
            )
        ).get(key)
        if definition is None or not definition.facetable or not definition.applicable_kind_keys:
            raise _invalid(f"The {key!r} property is not available for suggestions")
        if definition.value_type not in _STRING_PROPERTY_TYPES:
            raise _invalid("Only string properties support value suggestions")
        query = _PROPERTY_VALUES_QUERY
        query_parameters = {
            "suggestion_key": key,
            "suggestion_kind_keys": list(definition.applicable_kind_keys),
            "suggestion_type": definition.value_type,
        }
    else:
        query = _TAG_VALUES_QUERY
        query_parameters = {}

    result = await session.execute(
        query,
        {
            "workspace_id": principal.workspace_id,
            "suggestion_query": q,
            "suggestion_limit": limit + 1,
            **filters.parameters(),
            **query_parameters,
        },
    )
    rows = result.mappings().all()
    has_more = len(rows) > limit
    return CatalogueFilterValuesResponse(
        field=field,
        key=key,
        suggestions=[
            CatalogueFilterSuggestion(value=row["value"], count=int(row["count"]))
            for row in rows[:limit]
        ],
        has_more=has_more,
    )
