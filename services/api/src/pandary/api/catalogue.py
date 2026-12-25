import base64
import binascii
import json
import logging
import uuid
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from typing import Annotated, Literal

import httpx
from fastapi import APIRouter, Query, Request
from pydantic import BaseModel, Field, field_validator
from sqlalchemy import ScalarSelect, and_, select, text
from sqlalchemy.engine import RowMapping
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from pandary.ai.embeddings import EmbeddingInput
from pandary.api.catalogue_due import router as catalogue_due_router
from pandary.api.catalogue_filter_values import router as catalogue_filter_values_router
from pandary.api.catalogue_loans import router as catalogue_loans_router
from pandary.api.catalogue_stock import router as catalogue_stock_router
from pandary.api.node_models import BreadcrumbPart, NodeKindView
from pandary.config import Settings
from pandary.db.models import (
    AttributeDefinition,
    Node,
    NodeAttributeValue,
    NodeCode,
    NodeKind,
)
from pandary.dependencies import DatabaseSession, PrincipalDependency, SettingsDependency
from pandary.domain.containment import is_container_flags
from pandary.domain.parts import LeftAs
from pandary.domain.record_codes import (
    RecordCodeError,
    normalize_code,
    resolve_code,
    typed_code,
)
from pandary.domain.stock import QUANTITY_KEY
from pandary.search.attribute_units import catalogue_attribute_units
from pandary.search.embeddings import (
    CATALOGUE_NODE_ELIGIBILITY_CTES,
    CatalogueCandidateFilters,
    CatalogueSearchScope,
    CategoryState,
    SemanticRank,
    active_embedding_revision,
    cache_query_embedding,
    cached_query_embedding,
    embed_with_revision,
    normalized_query_embedding_text,
    semantic_image_ranks,
    semantic_node_ranks,
    snapshot_embedding_revision,
)
from pandary.search.property_filters import (
    PropertyFilter,
    normalize_tag_filter,
    parse_property_filters,
    resolve_property_filters,
)
from pandary.texts import language_of, phrase, translated

logger = logging.getLogger(__name__)

router = APIRouter(prefix="/catalogue", tags=["catalogue"])

SearchMode = Literal["lexical", "hybrid", "semantic"]
SemanticSource = Literal["description", "image"]
AppliedSearchMode = Literal["lexical", "hybrid", "semantic", "image"]
SemanticState = Literal["not_requested", "ready", "unavailable", "degraded"]
MAX_IMAGE_QUERY_BYTES = 10 * 1024 * 1024
ALLOWED_IMAGE_QUERY_TYPES = frozenset(
    {"image/jpeg", "image/png", "image/webp", "image/gif", "image/heic", "image/heif"}
)
MEANING_NOT_SET_UP = phrase(
    "This server is not set up to search by meaning. These results match your words only."
)
PHOTOS_NOT_SET_UP = phrase("This server is not set up to search by what photos show.")
PHOTOS_NOT_READY = phrase("Photos can't be searched by what they show yet.")
NOTHING_READY = phrase(
    "Nothing can be searched by meaning yet. These results match your words only."
)
MEANING_FAILED = phrase("Search by meaning did not answer. These results match your words only.")


class CatalogueSearchResult(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    kind: NodeKindView
    title: str | None
    description: str | None
    record_state: str
    version: int
    breadcrumb: list[BreadcrumbPart]
    representative_media_id: uuid.UUID | None
    matched_media_id: uuid.UUID | None = None
    code: str | None = None
    is_container: bool = False
    is_part: bool = False
    left_as: LeftAs | None = None
    #: How many there are, once somebody confirmed it. ``attributes`` also has suggestions.
    quantity: int | None = None
    matched_former_code: str | None = None
    taxonomy_paths: list[object]
    attributes: dict[str, object]
    attribute_units: dict[str, str] = Field(default_factory=dict)
    tags: list[object]
    bibliographic: dict[str, object]
    score: float
    match_reasons: list[str]
    created_at: datetime
    updated_at: datetime


class CatalogueSearchResponse(BaseModel):
    query: str | None
    requested_mode: str
    applied_mode: AppliedSearchMode
    semantic_state: SemanticState
    semantic_model_revision_id: uuid.UUID | None = None
    semantic_detail: str | None = None
    results: list[CatalogueSearchResult]
    limit: int
    offset: int
    has_more: bool


class ImageSearchRequest(BaseModel):
    media_type: str = Field(min_length=1, max_length=100)
    base64_data: str = Field(min_length=1, max_length=14_500_000)
    location_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    collection_id: uuid.UUID | None = None
    kind: str | None = Field(default=None, max_length=80)
    state: str | None = Field(default=None, max_length=24)
    material: str | None = Field(default=None, max_length=160)
    colour: str | None = Field(default=None, max_length=160)
    condition: str | None = Field(default=None, max_length=160)
    loose_only: bool = False
    tag: str | None = Field(default=None, max_length=200)
    property_filters: list[PropertyFilter] | None = Field(default=None, max_length=12)
    include_archived: bool = False
    category_state: CategoryState | None = None
    scope: CatalogueSearchScope | None = None
    limit: int = Field(default=50, ge=1, le=200)
    offset: int = Field(default=0, ge=0, le=100_000)

    @field_validator("property_filters")
    @classmethod
    def reject_duplicate_property_filters(
        cls, value: list[PropertyFilter] | None
    ) -> list[PropertyFilter] | None:
        if value is None:
            return None
        identities = [(item.key, item.operator) for item in value]
        if len(identities) != len(set(identities)):
            raise ValueError("Duplicate property filter key and operator")
        return value


def _semantic_json(lanes: dict[str, list[SemanticRank]]) -> str:
    return json.dumps(
        [
            {
                "node_id": str(value.node_id),
                "rank": value.rank,
                "source": source,
                "media_asset_id": (
                    str(value.media_asset_id) if value.media_asset_id is not None else None
                ),
            }
            for source, ranks in lanes.items()
            for value in ranks
        ],
        separators=(",", ":"),
    )


# Fuzzy title matches need at least this trigram similarity. The `%` operator reads
# it from pg_trgm.similarity_threshold, set for the transaction before each search.
TITLE_SIMILARITY_THRESHOLD = 0.08

# Each match arm finds its rows through its own index or a narrow table, then ranks
# only those. Eligibility is computed once, and full document fields are read only
# for the page that is returned.
_CATALOGUE_SEARCH_CTES = f"""
WITH RECURSIVE {CATALOGUE_NODE_ELIGIBILITY_CTES},
query_input AS (
    SELECT websearch_to_tsquery('simple', :query) AS tsquery
),
semantic_input AS (
    SELECT value.node_id, value.rank, value.source, value.media_asset_id
    FROM jsonb_to_recordset(CAST(:semantic_ranks AS jsonb))
         AS value(node_id uuid, rank bigint, source text, media_asset_id uuid)
),
eligible AS MATERIALIZED (
    SELECT node_id, updated_at FROM eligible_nodes
),
exact_matches AS (
    SELECT document.node_id
    FROM catalogue_documents AS document
    WHERE :include_lexical
      AND document.workspace_id = :workspace_id
      AND lower(coalesce(document.title, '')) = lower(:query)
    UNION
    SELECT labels.node_id
    FROM labels
    WHERE :include_lexical
      AND labels.workspace_id = :workspace_id
      AND labels.status = 'active'
      AND (
          lower(labels.human_code) = lower(:query)
          OR lower(labels.token::text) = lower(:query)
      )
    UNION
    SELECT matching_code.node_id
    FROM node_codes AS matching_code
    WHERE :include_lexical
      AND matching_code.workspace_id = :workspace_id
      AND matching_code.code_key = CAST(:explicit_code_key AS text)
    UNION
    SELECT binding.node_id
    FROM node_book_bindings AS binding
    JOIN book_identifiers AS identifier
      ON identifier.workspace_id = binding.workspace_id
     AND identifier.edition_id = binding.edition_id
    WHERE :include_lexical
      AND binding.workspace_id = :workspace_id
      AND binding.is_current
      AND lower(identifier.normalized_value) = lower(:query)
),
exact_ranked AS (
    SELECT eligible.node_id,
           row_number() OVER (ORDER BY eligible.updated_at DESC, eligible.node_id) AS rank
    FROM exact_matches
    JOIN eligible ON eligible.node_id = exact_matches.node_id
),
fts_matches AS (
    SELECT document.node_id, document.search_vector
    FROM catalogue_documents AS document CROSS JOIN query_input
    WHERE :include_lexical
      AND document.workspace_id = :workspace_id
      AND document.search_vector @@ query_input.tsquery
      AND NOT document.search_vector_truncated
    UNION ALL
    SELECT document.node_id, document.search_vector
    FROM catalogue_documents AS document CROSS JOIN query_input
    WHERE :include_lexical
      AND document.workspace_id = :workspace_id
      AND document.search_vector_truncated
      AND pandary_large_text_matches(
          concat_ws(' ', document.title, document.description, document.evidence_text,
                    document.taxonomy_paths::text, document.attributes::text,
                    document.bibliographic::text,
                    pandary_breadcrumb_text(document.breadcrumb)),
          query_input.tsquery
      )
),
fts_ranked AS (
    SELECT eligible.node_id,
           row_number() OVER (
               ORDER BY ts_rank_cd(fts_matches.search_vector, query_input.tsquery) DESC,
                        eligible.updated_at DESC, eligible.node_id
           ) AS rank
    FROM fts_matches
    JOIN eligible ON eligible.node_id = fts_matches.node_id
    CROSS JOIN query_input
),
trigram_ranked AS (
    SELECT eligible.node_id,
           row_number() OVER (
               ORDER BY similarity(document.title, :query) DESC,
                        eligible.updated_at DESC, eligible.node_id
           ) AS rank
    FROM catalogue_documents AS document
    JOIN eligible ON eligible.node_id = document.node_id
    WHERE :include_lexical
      AND document.workspace_id = :workspace_id
      AND document.title % :query
),
semantic_ranked AS (
    SELECT semantic_input.node_id, semantic_input.rank, semantic_input.source,
           semantic_input.media_asset_id
    FROM semantic_input
    JOIN eligible ON eligible.node_id = semantic_input.node_id
),
ranks AS (
    SELECT node_id, 'exact'::text AS source, rank, NULL::uuid AS matched_media_id
    FROM exact_ranked
    UNION ALL
    SELECT node_id, 'full_text'::text, rank, NULL::uuid FROM fts_ranked
    UNION ALL
    SELECT node_id, 'fuzzy_title'::text, rank, NULL::uuid FROM trigram_ranked
    UNION ALL
    SELECT node_id, source, rank, media_asset_id FROM semantic_ranked
),
scores AS (
    SELECT node_id,
           sum(1.0 / (60.0 + rank)) AS score,
           array_agg(source ORDER BY source) AS reasons,
           bool_or(source = 'exact') AS exact_match,
           CAST(
               max(matched_media_id::text) FILTER (WHERE matched_media_id IS NOT NULL)
               AS uuid
           ) AS matched_media_id
    FROM ranks GROUP BY node_id
),
candidates AS (
    SELECT scores.node_id, scores.score, scores.reasons, scores.exact_match,
           scores.matched_media_id, eligible.updated_at
    FROM scores
    JOIN eligible ON eligible.node_id = scores.node_id
    WHERE :has_query
    UNION ALL
    SELECT eligible.node_id, 0.0, ARRAY[]::text[], false, NULL::uuid, eligible.updated_at
    FROM eligible
    WHERE NOT :has_query
)
"""

_CATALOGUE_SEARCH_SQL = (
    _CATALOGUE_SEARCH_CTES
    + """, page AS (
    SELECT *
    FROM candidates
    ORDER BY exact_match DESC, score DESC, updated_at DESC, node_id
    LIMIT :fetch_limit OFFSET :offset
)
SELECT document.node_id, node.parent_id, document.title,
       document.description, document.breadcrumb,
       document.representative_media_id, node.record_state,
       node.version, node.created_at, node.updated_at,
       kind.id AS kind_id, kind.stable_key AS kind_key,
       kind.display_name AS kind_name, kind.icon AS kind_icon,
       kind.suggests_children, kind.label_by_default,
       kind.usually_portable, kind.is_structural, kind.is_system,
       kind.version AS kind_version, kind.archived_at AS kind_archived_at,
       document.evidence_text, document.taxonomy_paths,
       document.attributes, document.tags, document.bibliographic,
       page.score, page.reasons, page.exact_match, page.matched_media_id
FROM page
JOIN catalogue_documents AS document
  ON document.workspace_id = :workspace_id
 AND document.node_id = page.node_id
JOIN nodes AS node
  ON node.workspace_id = :workspace_id
 AND node.id = page.node_id
JOIN node_kinds AS kind
  ON kind.workspace_id = node.workspace_id
 AND kind.id = node.kind_id
ORDER BY page.exact_match DESC, page.score DESC, page.updated_at DESC, page.node_id
"""
)

_CATALOGUE_ORDERED_IDS_SQL = (
    _CATALOGUE_SEARCH_CTES
    + """
SELECT node_id
FROM candidates
ORDER BY exact_match DESC, score DESC, updated_at DESC, node_id
"""
)


def _catalogue_parameters(
    *,
    workspace_id: uuid.UUID,
    normalized_query: str,
    has_query: bool,
    include_lexical: bool,
    explicit_code_key: str | None,
    semantic_lanes: dict[str, list[SemanticRank]],
    filters: CatalogueCandidateFilters,
) -> dict[str, object]:
    return {
        "workspace_id": workspace_id,
        "query": normalized_query,
        "has_query": has_query,
        "include_lexical": include_lexical and has_query,
        "explicit_code_key": explicit_code_key,
        "semantic_ranks": _semantic_json(semantic_lanes),
        **filters.parameters(),
    }


async def _catalogue_rows(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    normalized_query: str,
    has_query: bool,
    include_lexical: bool,
    explicit_code_key: str | None,
    semantic_lanes: dict[str, list[SemanticRank]],
    filters: CatalogueCandidateFilters,
    limit: int,
    offset: int,
) -> list[RowMapping]:
    await session.execute(
        text("SELECT set_config('pg_trgm.similarity_threshold', :threshold, true)"),
        {"threshold": str(TITLE_SIMILARITY_THRESHOLD)},
    )
    result = await session.execute(
        text(_CATALOGUE_SEARCH_SQL),
        {
            **_catalogue_parameters(
                workspace_id=workspace_id,
                normalized_query=normalized_query,
                has_query=has_query,
                include_lexical=include_lexical,
                explicit_code_key=explicit_code_key,
                semantic_lanes=semantic_lanes,
                filters=filters,
            ),
            "fetch_limit": limit + 1,
            "offset": offset,
        },
    )
    return list(result.mappings().all())


async def catalogue_matching_ids(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    normalized_query: str,
    has_query: bool,
    include_lexical: bool,
    explicit_code_key: str | None,
    filters: CatalogueCandidateFilters,
) -> list[uuid.UUID]:
    """Every matching record in catalogue order, without paging."""

    await session.execute(
        text("SELECT set_config('pg_trgm.similarity_threshold', :threshold, true)"),
        {"threshold": str(TITLE_SIMILARITY_THRESHOLD)},
    )
    result = await session.execute(
        text(_CATALOGUE_ORDERED_IDS_SQL),
        _catalogue_parameters(
            workspace_id=workspace_id,
            normalized_query=normalized_query,
            has_query=has_query,
            include_lexical=include_lexical,
            explicit_code_key=explicit_code_key,
            semantic_lanes={},
            filters=filters,
        ),
    )
    return list(result.scalars().all())


@dataclass(frozen=True, slots=True)
class CatalogueFilterResolution:
    normalized_query: str
    explicit_code_key: str | None
    filters: CatalogueCandidateFilters
    code_unresolved: bool = False


async def resolve_catalogue_filters(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    q: str | None = None,
    location_id: uuid.UUID | None = None,
    category_id: uuid.UUID | None = None,
    collection_id: uuid.UUID | None = None,
    kind: str | None = None,
    state: str | None = None,
    material: str | None = None,
    colour: str | None = None,
    condition: str | None = None,
    tag: str | None = None,
    property_filters: str | None = None,
    loose_only: bool = False,
    include_archived: bool = False,
    code: str | None = None,
    uncategorised: bool = False,
    category_state: CategoryState | None = None,
    scope: CatalogueSearchScope = "everything",
) -> CatalogueFilterResolution:
    normalized_query = q.strip() if q and q.strip() else ""
    requested_property_filters = parse_property_filters(property_filters)
    resolved_property_filters = await resolve_property_filters(
        session,
        workspace_id=workspace_id,
        items=requested_property_filters,
    )
    normalized_tag = normalize_tag_filter(tag)
    # A code filter restricts the page to the record that code resolves to.  The
    # resolution deliberately accepts former codes, and an unresolvable code is an
    # honest empty result rather than an error.
    code_node_id: uuid.UUID | None = None
    code_unresolved = False
    if code is not None:
        resolved_code = await resolve_code(session, workspace_id, code)
        if resolved_code is None:
            code_unresolved = True
        else:
            code_node_id = resolved_code.node_id
    explicit_code_key: str | None = None
    if normalized_query:
        try:
            explicit_code_key = normalize_code(typed_code(normalized_query)).key
        except RecordCodeError:
            # A query that cannot be a code simply never matches one.
            explicit_code_key = None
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
        scope=scope,
        property_filters=resolved_property_filters,
        tag=normalized_tag,
        code_node_id=code_node_id,
        uncategorised=uncategorised,
        category_state=category_state,
    )
    return CatalogueFilterResolution(
        normalized_query=normalized_query,
        explicit_code_key=explicit_code_key,
        filters=filters,
        code_unresolved=code_unresolved,
    )


@dataclass(frozen=True, slots=True)
class _RecordCodeContext:
    """Per-page container capability and code facts, read in one query."""

    holds_items: bool
    suggests_children: bool
    is_structural: bool
    is_part: bool
    left_as: LeftAs | None
    quantity: int | None
    code: str | None
    former_code: str | None

    @property
    def is_container(self) -> bool:
        return is_container_flags(
            holds_items=self.holds_items,
            suggests_children=self.suggests_children,
            is_structural=self.is_structural,
        )


def _confirmed_quantity() -> ScalarSelect[Decimal | None]:
    """How many there are of the record in the outer query, once somebody confirmed it."""

    return (
        select(NodeAttributeValue.numeric_value)
        .join(
            AttributeDefinition,
            and_(
                AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
                AttributeDefinition.workspace_id == NodeAttributeValue.workspace_id,
            ),
        )
        .where(
            NodeAttributeValue.workspace_id == Node.workspace_id,
            NodeAttributeValue.node_id == Node.id,
            NodeAttributeValue.is_current,
            NodeAttributeValue.review_state.in_(("accepted", "edited")),
            AttributeDefinition.stable_key == QUANTITY_KEY,
            AttributeDefinition.value_type == "number",
        )
        .order_by(NodeAttributeValue.created_at.desc(), NodeAttributeValue.id.desc())
        .limit(1)
        .correlate(Node)
        .scalar_subquery()
    )


async def _record_code_contexts(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: Sequence[uuid.UUID],
    code_key: str | None,
) -> dict[uuid.UUID, _RecordCodeContext]:
    if not node_ids:
        return {}
    matched_code = aliased(NodeCode)
    rows = (
        await session.execute(
            select(
                Node.id,
                Node.holds_items,
                NodeKind.suggests_children,
                NodeKind.is_structural,
                Node.is_part,
                Node.left_as,
                _confirmed_quantity().label("quantity"),
                NodeCode.code,
                matched_code.code.label("former_code"),
            )
            .join(
                NodeKind,
                and_(
                    NodeKind.id == Node.kind_id,
                    NodeKind.workspace_id == Node.workspace_id,
                ),
            )
            .outerjoin(
                NodeCode,
                and_(
                    NodeCode.workspace_id == Node.workspace_id,
                    NodeCode.node_id == Node.id,
                    NodeCode.state == "current",
                ),
            )
            .outerjoin(
                matched_code,
                and_(
                    matched_code.workspace_id == Node.workspace_id,
                    matched_code.node_id == Node.id,
                    matched_code.state == "retired",
                    # Only a retired row whose key is the accepted query key counts;
                    # with no code key this comparison can never be true.
                    matched_code.code_key == code_key,
                ),
            )
            .where(
                Node.workspace_id == workspace_id,
                Node.id.in_(node_ids),
            )
        )
    ).all()
    return {
        row.id: _RecordCodeContext(
            holds_items=row.holds_items,
            suggests_children=row.suggests_children,
            is_structural=row.is_structural,
            is_part=row.is_part,
            left_as=row.left_as,
            quantity=None if row.quantity is None else int(row.quantity),
            code=row.code,
            former_code=row.former_code,
        )
        for row in rows
    }


def _result(
    row: RowMapping,
    *,
    attribute_units: dict[str, str] | None = None,
    context: _RecordCodeContext | None = None,
) -> CatalogueSearchResult:
    return CatalogueSearchResult(
        id=row["node_id"],
        parent_id=row["parent_id"],
        kind=NodeKindView(
            id=row["kind_id"],
            key=row["kind_key"],
            display_name=row["kind_name"],
            icon=row["kind_icon"],
            suggests_children=row["suggests_children"],
            label_by_default=row["label_by_default"],
            usually_portable=row["usually_portable"],
            is_structural=row["is_structural"],
            is_system=row["is_system"],
            version=row["kind_version"],
            archived_at=row["kind_archived_at"],
        ),
        title=row["title"],
        description=row["description"],
        record_state=row["record_state"],
        version=row["version"],
        breadcrumb=[BreadcrumbPart.model_validate(value) for value in row["breadcrumb"]],
        representative_media_id=row["representative_media_id"],
        matched_media_id=row["matched_media_id"],
        code=context.code if context is not None else None,
        is_container=context.is_container if context is not None else False,
        is_part=context.is_part if context is not None else False,
        left_as=context.left_as if context is not None else None,
        quantity=context.quantity if context is not None else None,
        matched_former_code=context.former_code if context is not None else None,
        taxonomy_paths=row["taxonomy_paths"],
        attributes=row["attributes"],
        attribute_units=attribute_units or {},
        tags=row["tags"],
        bibliographic=row["bibliographic"],
        score=float(row["score"]),
        match_reasons=list(row["reasons"]),
        created_at=row["created_at"],
        updated_at=row["updated_at"],
    )


async def _text_semantic_lanes(
    session: AsyncSession,
    *,
    request: Request,
    settings: Settings,
    workspace_id: uuid.UUID,
    query: str,
    sources: set[SemanticSource],
    filters: CatalogueCandidateFilters,
    candidate_limit: int,
) -> tuple[dict[str, list[SemanticRank]], uuid.UUID | None, SemanticState, str | None]:
    needs_images = "image" in sources
    revision = await active_embedding_revision(
        session,
        workspace_id=workspace_id,
        modality="multimodal" if needs_images else "text",
    )
    partial_detail: str | None = None
    partial_degraded = False
    if revision is None and needs_images and "description" in sources:
        revision = await active_embedding_revision(
            session,
            workspace_id=workspace_id,
            modality="text",
        )
        if revision is not None:
            partial_detail = PHOTOS_NOT_SET_UP
            partial_degraded = True
    if revision is None:
        missing = MEANING_NOT_SET_UP if "description" in sources else PHOTOS_NOT_SET_UP
        return {}, None, "unavailable", missing
    revision_snapshot = snapshot_embedding_revision(revision)
    workspace = revision_snapshot.workspace_id
    revision_id = revision_snapshot.id
    revision_modality = revision_snapshot.modality
    embedding_query = normalized_query_embedding_text(query)
    try:
        cached = cached_query_embedding(
            workspace_id=workspace,
            revision_id=revision_id,
            query=embedding_query,
        )
        if cached is not None:
            vector = cached
        else:
            # Do not keep the request transaction idle in transaction while the
            # provider answers; every needed revision scalar is copied above.
            await session.commit()
            session.expunge_all()
            vector = await embed_with_revision(
                session,
                settings=settings,
                client=request.app.state.external_http,
                revision=revision_snapshot,
                embedding_input=EmbeddingInput(text=embedding_query, purpose="query"),
            )
            cache_query_embedding(
                workspace_id=workspace,
                revision_id=revision_id,
                query=embedding_query,
                vector=vector,
            )
        lanes: dict[str, list[SemanticRank]] = {}
        if "description" in sources:
            lanes["semantic_description"] = await semantic_node_ranks(
                session,
                revision=revision_snapshot,
                vector=vector,
                limit=candidate_limit,
                filters=filters,
            )
        if "image" in sources and revision_modality == "multimodal":
            lanes["semantic_photo"] = await semantic_image_ranks(
                session,
                revision=revision_snapshot,
                vector=vector,
                limit=candidate_limit,
                filters=filters,
            )
    except (httpx.HTTPError, ValueError) as error:
        logger.warning("Search by meaning failed: %s", type(error).__name__)
        return {}, revision_id, "degraded", MEANING_FAILED
    if not any(lanes.values()):
        unrestricted = CatalogueCandidateFilters(include_archived=True)
        projection_has_candidates = False
        if "semantic_description" in lanes:
            projection_has_candidates = bool(
                await semantic_node_ranks(
                    session,
                    revision=revision_snapshot,
                    vector=vector,
                    limit=1,
                    filters=unrestricted,
                )
            )
        if not projection_has_candidates and "semantic_photo" in lanes:
            projection_has_candidates = bool(
                await semantic_image_ranks(
                    session,
                    revision=revision_snapshot,
                    vector=vector,
                    limit=1,
                    filters=unrestricted,
                )
            )
        if not projection_has_candidates:
            return {}, revision_id, "unavailable", NOTHING_READY
        empty_state: SemanticState = "degraded" if partial_degraded else "ready"
        return (
            lanes,
            revision_id,
            empty_state,
            partial_detail or phrase("Nothing matches by meaning."),
        )
    if partial_detail is None:
        if lanes.get("semantic_description") == []:
            partial_detail = phrase("Descriptions can't be searched by meaning yet.")
        elif lanes.get("semantic_photo") == []:
            partial_detail = PHOTOS_NOT_READY
        partial_degraded = partial_detail is not None
    state: SemanticState = "degraded" if partial_degraded else "ready"
    return lanes, revision_id, state, partial_detail


@router.get("", response_model=CatalogueSearchResponse)
async def search_catalogue(
    request: Request,
    principal: PrincipalDependency,
    session: DatabaseSession,
    settings: SettingsDependency,
    q: str | None = Query(default=None, max_length=500),
    search_mode: SearchMode = "lexical",
    semantic_sources: Annotated[list[SemanticSource] | None, Query()] = None,
    location_id: uuid.UUID | None = None,
    category_id: uuid.UUID | None = None,
    collection_id: uuid.UUID | None = None,
    kind: str | None = Query(default=None, max_length=80),
    state: str | None = Query(default=None, max_length=24),
    material: str | None = Query(default=None, max_length=160),
    colour: str | None = Query(default=None, max_length=160),
    condition: str | None = Query(default=None, max_length=160),
    tag: str | None = Query(default=None, max_length=200),
    property_filters: str | None = Query(default=None, max_length=8_192),
    loose_only: bool = False,
    include_archived: bool = False,
    code: str | None = Query(default=None, max_length=40),
    uncategorised: bool = False,
    category_state: CategoryState | None = None,
    scope: CatalogueSearchScope = "everything",
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100_000),
) -> CatalogueSearchResponse:
    resolution = await resolve_catalogue_filters(
        session,
        workspace_id=principal.workspace_id,
        q=q,
        location_id=location_id,
        category_id=category_id,
        collection_id=collection_id,
        kind=kind,
        state=state,
        material=material,
        colour=colour,
        condition=condition,
        tag=tag,
        property_filters=property_filters,
        loose_only=loose_only,
        include_archived=include_archived,
        code=code,
        uncategorised=uncategorised,
        category_state=category_state,
        scope=scope,
    )
    normalized_query = resolution.normalized_query
    explicit_code_key = resolution.explicit_code_key
    filters = resolution.filters
    if resolution.code_unresolved:
        # Nothing was searched, so no mode was downgraded: report the mode the
        # client asked for and keep the (correctly) empty page.
        return CatalogueSearchResponse(
            query=normalized_query or None,
            requested_mode=search_mode,
            applied_mode=search_mode,
            semantic_state="not_requested",
            results=[],
            limit=limit,
            offset=offset,
            has_more=False,
        )
    semantic_lanes: dict[str, list[SemanticRank]] = {}
    revision_id: uuid.UUID | None = None
    semantic_state: SemanticState = "not_requested"
    semantic_detail: str | None = None
    applied_mode: AppliedSearchMode = "lexical"
    if normalized_query and search_mode in {"hybrid", "semantic"}:
        semantic_lanes, revision_id, semantic_state, semantic_detail = await _text_semantic_lanes(
            session,
            request=request,
            settings=settings,
            workspace_id=principal.workspace_id,
            query=normalized_query,
            sources=set(semantic_sources or ("description", "image")),
            filters=filters,
            candidate_limit=max(1000, offset + limit + 1),
        )
        if any(semantic_lanes.values()) or (semantic_state == "ready" and semantic_lanes):
            applied_mode = search_mode
        if search_mode == "hybrid" and semantic_detail in (MEANING_NOT_SET_UP, PHOTOS_NOT_SET_UP):
            # Nobody asked for it, and there is nothing to do about it here.
            semantic_detail = None
    rows = await _catalogue_rows(
        session,
        workspace_id=principal.workspace_id,
        normalized_query=normalized_query,
        has_query=bool(normalized_query),
        include_lexical=applied_mode in {"lexical", "hybrid"},
        explicit_code_key=(explicit_code_key if applied_mode in {"lexical", "hybrid"} else None),
        semantic_lanes=semantic_lanes,
        filters=filters,
        limit=limit,
        offset=offset,
    )
    has_more = len(rows) > limit
    visible_rows = rows[:limit]
    unit_map = await catalogue_attribute_units(
        session,
        workspace_id=principal.workspace_id,
        node_ids=[row["node_id"] for row in visible_rows],
    )
    context_map = await _record_code_contexts(
        session,
        workspace_id=principal.workspace_id,
        node_ids=[row["node_id"] for row in visible_rows],
        code_key=explicit_code_key if applied_mode in {"lexical", "hybrid"} else None,
    )
    return CatalogueSearchResponse(
        query=normalized_query or None,
        requested_mode=search_mode,
        applied_mode=applied_mode,
        semantic_state=semantic_state,
        semantic_model_revision_id=revision_id,
        semantic_detail=translated(semantic_detail, language_of(request)),
        results=[
            _result(
                row,
                attribute_units=unit_map.get(row["node_id"], {}),
                context=context_map.get(row["node_id"]),
            )
            for row in visible_rows
        ],
        limit=limit,
        offset=offset,
        has_more=has_more,
    )


@router.post("/image-search", response_model=CatalogueSearchResponse)
async def search_catalogue_by_image(
    payload: ImageSearchRequest,
    request: Request,
    principal: PrincipalDependency,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> CatalogueSearchResponse:
    resolved_property_filters = await resolve_property_filters(
        session,
        workspace_id=principal.workspace_id,
        items=payload.property_filters or (),
    )
    normalized_tag = normalize_tag_filter(payload.tag)
    media_type = payload.media_type.split(";", 1)[0].strip().lower()
    if media_type not in ALLOWED_IMAGE_QUERY_TYPES:
        return CatalogueSearchResponse(
            query=None,
            requested_mode="image",
            applied_mode="image",
            semantic_state="unavailable",
            semantic_detail=translated(
                phrase("Pandary can't search with this type of picture."), language_of(request)
            ),
            results=[],
            limit=payload.limit,
            offset=payload.offset,
            has_more=False,
        )
    try:
        content = base64.b64decode(payload.base64_data, validate=True)
    except binascii.Error, ValueError:
        content = b""
    if not content or len(content) > MAX_IMAGE_QUERY_BYTES:
        return CatalogueSearchResponse(
            query=None,
            requested_mode="image",
            applied_mode="image",
            semantic_state="unavailable",
            semantic_detail=translated(
                phrase("This picture is empty, damaged or larger than 10 MB."), language_of(request)
            ),
            results=[],
            limit=payload.limit,
            offset=payload.offset,
            has_more=False,
        )
    revision = await active_embedding_revision(
        session,
        workspace_id=principal.workspace_id,
        modality="image",
    )
    revision_snapshot = snapshot_embedding_revision(revision) if revision is not None else None
    ranks: list[SemanticRank] = []
    semantic_state: SemanticState = "unavailable"
    detail: str | None = phrase("This server is not set up to search by photo.")
    filters = CatalogueCandidateFilters(
        location_id=payload.location_id,
        category_id=payload.category_id,
        collection_id=payload.collection_id,
        kind=payload.kind,
        record_state=payload.state,
        material=payload.material,
        colour=payload.colour,
        condition=payload.condition,
        loose_only=payload.loose_only,
        include_archived=payload.include_archived,
        category_state=payload.category_state,
        scope=payload.scope or "everything",
        property_filters=resolved_property_filters,
        tag=normalized_tag,
    )
    if revision_snapshot is not None:
        # End the request transaction before the image embedding provider call.
        await session.commit()
        session.expunge_all()
        try:
            vector = await embed_with_revision(
                session,
                settings=settings,
                client=request.app.state.external_http,
                revision=revision_snapshot,
                embedding_input=EmbeddingInput(media_type=media_type, media=content),
            )
            ranks = await semantic_image_ranks(
                session,
                revision=revision_snapshot,
                vector=vector,
                limit=max(payload.offset + payload.limit + 1, 200),
                filters=filters,
            )
            if ranks:
                semantic_state = "ready"
                detail = None
            else:
                projection_has_candidates = bool(
                    await semantic_image_ranks(
                        session,
                        revision=revision_snapshot,
                        vector=vector,
                        limit=1,
                        filters=CatalogueCandidateFilters(include_archived=True),
                    )
                )
                semantic_state = "ready" if projection_has_candidates else "unavailable"
                detail = (
                    phrase("Nothing similar was found. Fewer filters may help.")
                    if projection_has_candidates
                    else PHOTOS_NOT_READY
                )
        except (httpx.HTTPError, ValueError) as error:
            semantic_state = "degraded"
            logger.warning("Search by photo failed: %s", type(error).__name__)
            detail = phrase("Search by photo did not answer. Try again in a moment.")
    rows = (
        await _catalogue_rows(
            session,
            workspace_id=principal.workspace_id,
            normalized_query="",
            has_query=True,
            include_lexical=False,
            explicit_code_key=None,
            semantic_lanes={"similar_photo": ranks},
            filters=filters,
            limit=payload.limit,
            offset=payload.offset,
        )
        if ranks
        else []
    )
    has_more = len(rows) > payload.limit
    visible_rows = rows[: payload.limit]
    unit_map = await catalogue_attribute_units(
        session,
        workspace_id=principal.workspace_id,
        node_ids=[row["node_id"] for row in visible_rows],
    )
    context_map = await _record_code_contexts(
        session,
        workspace_id=principal.workspace_id,
        node_ids=[row["node_id"] for row in visible_rows],
        code_key=None,
    )
    return CatalogueSearchResponse(
        query=None,
        requested_mode="image",
        applied_mode="image",
        semantic_state=semantic_state,
        semantic_model_revision_id=(
            revision_snapshot.id if revision_snapshot is not None else None
        ),
        semantic_detail=translated(detail, language_of(request)),
        results=[
            _result(
                row,
                attribute_units=unit_map.get(row["node_id"], {}),
                context=context_map.get(row["node_id"]),
            )
            for row in visible_rows
        ],
        limit=payload.limit,
        offset=payload.offset,
        has_more=has_more,
    )


router.include_router(catalogue_due_router)
router.include_router(catalogue_loans_router)
router.include_router(catalogue_stock_router)
router.include_router(catalogue_filter_values_router)
