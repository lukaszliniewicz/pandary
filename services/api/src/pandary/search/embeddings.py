import asyncio
import hashlib
import json
import threading
import time
import uuid
from array import array
from collections import OrderedDict
from collections.abc import Sequence
from contextlib import AbstractAsyncContextManager, nullcontext
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, Literal, cast

import httpx
from sqlalchemy import Table, delete, func, select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker

from pandary.ai.budgets import (
    finalize_provider_invocation,
    mark_provider_invocation_sent,
    provider_capacity_slot,
    reserve_provider_invocation,
)
from pandary.ai.embeddings import EmbeddingInput, invoke_embedding, normalize_vector
from pandary.ai.provider_probe import ProviderProbeConfig
from pandary.config import Settings
from pandary.db.models import (
    AuditEvent,
    CatalogueDocument,
    Embedding,
    EmbeddingModelRevision,
    EmbeddingProjectionBuild,
    EmbeddingProjectionBuildNode,
    MediaAsset,
    ModelEndpoint,
    Node,
    OutboxEvent,
    ProviderConnection,
)
from pandary.search.property_filters import (
    ResolvedPropertyFilter,
    serialize_resolved_property_filters,
)
from pandary.secret_vault import credential_envelope_version, decrypt_connection_credentials

EmbeddingModality = Literal["text", "image", "multimodal"]
CatalogueSearchScope = Literal["everything", "items", "places", "photos", "notes"]
CategoryState = Literal["none", "suggested"]
MAX_EMBEDDING_TEXT_CHARACTERS = 48_000
MAX_IMAGES_PER_NODE = 12
EMBEDDING_GENERATION_RETENTION = timedelta(hours=24)
QUERY_EMBEDDING_CACHE_MAX_ENTRIES = 256
QUERY_EMBEDDING_CACHE_MAX_FLOATS = 4_000_000
QUERY_EMBEDDING_CACHE_TTL_SECONDS = 300.0
_EMBEDDING_SCHEDULE_CHUNK = 500
_OUTBOX_EVENTS_TABLE = cast(Table, OutboxEvent.__table__)
_TERMINAL_BUILD_STATUSES = {"failed", "retired", "superseded"}
_MODALITY_SETS = {
    "text": {"text"},
    "image": {"image"},
    "multimodal": {"text", "image"},
}


@dataclass(frozen=True, slots=True)
class EmbeddingRevisionSnapshot:
    """The immutable revision fields needed after the request transaction ends."""

    id: uuid.UUID
    workspace_id: uuid.UUID
    endpoint_id: uuid.UUID | None
    modality: str
    dimensions: int
    normalized: bool
    distance_metric: str
    active_generation: int | None


EmbeddingRevisionSource = EmbeddingModelRevision | EmbeddingRevisionSnapshot


def snapshot_embedding_revision(revision: EmbeddingModelRevision) -> EmbeddingRevisionSnapshot:
    return EmbeddingRevisionSnapshot(
        id=revision.id,
        workspace_id=revision.workspace_id,
        endpoint_id=revision.endpoint_id,
        modality=revision.modality,
        dimensions=revision.dimensions,
        normalized=revision.normalized,
        distance_metric=revision.distance_metric,
        active_generation=revision.active_generation,
    )


@dataclass(frozen=True, slots=True)
class CatalogueCandidateFilters:
    location_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    collection_id: uuid.UUID | None = None
    kind: str | None = None
    record_state: str | None = None
    material: str | None = None
    colour: str | None = None
    condition: str | None = None
    loose_only: bool = False
    include_archived: bool = False
    scope: CatalogueSearchScope = "everything"
    property_filters: tuple[ResolvedPropertyFilter, ...] = ()
    tag: str | None = None
    code_node_id: uuid.UUID | None = None
    uncategorised: bool = False
    category_state: CategoryState | None = None

    def parameters(self) -> dict[str, object]:
        return {
            "location_id": self.location_id,
            "category_id": self.category_id,
            "collection_id": self.collection_id,
            "kind_key": self.kind,
            "record_state": self.record_state,
            "material": self.material,
            "colour": self.colour,
            "condition": self.condition,
            "loose_only": self.loose_only,
            "include_archived": self.include_archived,
            "catalogue_scope": self.scope,
            "property_filters": serialize_resolved_property_filters(self.property_filters),
            "tag": self.tag,
            "code_node_id": self.code_node_id,
            "uncategorised": self.uncategorised,
            "category_state": self.category_state,
        }


# Keep candidate eligibility in one SQL fragment so catalogue retrieval and both
# semantic lanes cannot drift on which nodes are allowed to consume a rank slot.
CATALOGUE_NODE_ELIGIBILITY_CTES = """
eligible_subtree AS (
    SELECT id
    FROM nodes
    WHERE workspace_id = :workspace_id
      AND id = CAST(:location_id AS uuid)
    UNION ALL
    SELECT child.id
    FROM nodes AS child
    JOIN eligible_subtree AS parent ON child.parent_id = parent.id
    WHERE child.workspace_id = :workspace_id
), eligible_categories AS (
    SELECT id
    FROM taxons
    WHERE workspace_id = :workspace_id
      AND id = CAST(:category_id AS uuid)
      AND governance_state = 'governed'
      AND archived_at IS NULL
    UNION ALL
    SELECT child.id
    FROM taxons AS child
    JOIN eligible_categories AS parent ON child.parent_id = parent.id
    WHERE child.workspace_id = :workspace_id
      AND child.governance_state = 'governed'
      AND child.archived_at IS NULL
), property_filter_inputs AS (
    SELECT value.key, value.operator, value.value, value.value_type,
           value.applicable_kind_keys, value.unit
    FROM jsonb_to_recordset(CAST(:property_filters AS jsonb)) AS value(
        key text,
        operator text,
        value jsonb,
        value_type text,
        applicable_kind_keys jsonb,
        unit text
    )
), eligible_nodes AS (
    SELECT document.node_id, node.updated_at
    FROM catalogue_documents AS document
    JOIN nodes AS node
      ON node.workspace_id = document.workspace_id
     AND node.id = document.node_id
    JOIN node_kinds AS kind
      ON kind.workspace_id = node.workspace_id
     AND kind.id = node.kind_id
    WHERE document.workspace_id = :workspace_id
      AND node.deleted_at IS NULL
      AND (:include_archived OR node.archived_at IS NULL)
      AND (
          CAST(:kind_key AS text) IS NULL
          OR kind.stable_key = CAST(:kind_key AS text)
      )
      AND (
          CAST(:record_state AS text) IS NULL
          OR node.record_state = CAST(:record_state AS text)
      )
      AND (
          CAST(:location_id AS uuid) IS NULL
          OR node.id IN (SELECT id FROM eligible_subtree)
      )
      AND (
          CAST(:category_id AS uuid) IS NULL
          OR EXISTS (
              SELECT 1 FROM node_taxon_values AS category_value
              WHERE category_value.workspace_id = node.workspace_id
                AND category_value.node_id = node.id
                AND category_value.taxon_id IN (SELECT id FROM eligible_categories)
                AND category_value.is_current
                AND category_value.review_state NOT IN ('rejected', 'superseded')
              )
      )
      AND (
          CAST(:collection_id AS uuid) IS NULL
          OR EXISTS (
              SELECT 1
              FROM node_collection_memberships AS membership
              JOIN collections AS collection
                ON collection.workspace_id = membership.workspace_id
               AND collection.id = membership.collection_id
              WHERE membership.workspace_id = node.workspace_id
                AND membership.node_id = node.id
                AND collection.workspace_id = :workspace_id
                AND collection.id = CAST(:collection_id AS uuid)
                AND collection.archived_at IS NULL
          )
      )
      AND (NOT :loose_only OR node.parent_id IS NULL)
      AND (
          CAST(:code_node_id AS uuid) IS NULL
          OR node.id = CAST(:code_node_id AS uuid)
      )
      AND (
          NOT CAST(:uncategorised AS boolean)
          OR NOT EXISTS (
              SELECT 1
              FROM node_taxon_values AS accepted_category
              WHERE accepted_category.workspace_id = node.workspace_id
                AND accepted_category.node_id = node.id
                AND accepted_category.is_current
                AND accepted_category.review_state IN ('accepted', 'edited')
          )
      )
      AND (
          CAST(:category_state AS text) IS NULL
          OR CASE CAST(:category_state AS text)
              WHEN 'none' THEN NOT EXISTS (
                  SELECT 1
                  FROM node_taxon_values AS live_category
                  WHERE live_category.workspace_id = node.workspace_id
                    AND live_category.node_id = node.id
                    AND live_category.is_current
                    AND live_category.review_state NOT IN ('rejected', 'superseded')
              )
              WHEN 'suggested' THEN EXISTS (
                  SELECT 1
                  FROM node_taxon_values AS live_category
                  WHERE live_category.workspace_id = node.workspace_id
                    AND live_category.node_id = node.id
                    AND live_category.is_current
                    AND live_category.review_state NOT IN ('rejected', 'superseded')
              ) AND NOT EXISTS (
                  SELECT 1
                  FROM node_taxon_values AS accepted_category
                  WHERE accepted_category.workspace_id = node.workspace_id
                    AND accepted_category.node_id = node.id
                    AND accepted_category.is_current
                    AND accepted_category.review_state IN ('accepted', 'edited')
              )
              ELSE false
          END
      )
      AND (
          CAST(:material AS text) IS NULL
          OR document.attributes ->> 'material'
             ILIKE '%' || CAST(:material AS text) || '%'
      )
      AND (
          CAST(:colour AS text) IS NULL
          OR document.attributes ->> 'colour'
             ILIKE '%' || CAST(:colour AS text) || '%'
      )
      AND (
          CAST(:condition AS text) IS NULL
          OR document.attributes ->> 'condition'
             ILIKE '%' || CAST(:condition AS text) || '%'
      )
      AND (
          CAST(:tag AS text) IS NULL
          OR CASE
              WHEN jsonb_typeof(document.tags) = 'array' THEN EXISTS (
                  SELECT 1
                  FROM jsonb_array_elements(document.tags) AS projected_tag(value)
                  WHERE jsonb_typeof(projected_tag.value) = 'string'
                    AND lower(btrim(projected_tag.value #>> '{}')) = lower(CAST(:tag AS text))
              )
              ELSE false
          END
      )
      AND NOT EXISTS (
          SELECT 1
          FROM property_filter_inputs AS property_filter
          WHERE NOT CASE
              WHEN NOT EXISTS (
                  SELECT 1
                  FROM jsonb_array_elements_text(
                      property_filter.applicable_kind_keys
                  ) AS applicable_kind(value)
                  WHERE applicable_kind.value = kind.stable_key
              ) THEN false
              WHEN property_filter.value_type IN ('text', 'identifier', 'enum')
                   AND jsonb_typeof(document.attributes -> property_filter.key) = 'string'
              THEN CASE property_filter.operator
                  WHEN 'eq' THEN
                      document.attributes -> property_filter.key = property_filter.value
                  WHEN 'contains' THEN
                      strpos(
                          lower(document.attributes ->> property_filter.key),
                          lower(property_filter.value #>> '{}')
                      ) > 0
                  ELSE false
              END
              WHEN property_filter.value_type = 'number'
                   AND jsonb_typeof(document.attributes -> property_filter.key) = 'number'
                   AND (
                       property_filter.unit IS NULL
                       OR EXISTS (
                           SELECT 1
                           FROM node_attribute_values AS attribute_value
                           JOIN attribute_definitions AS attribute_definition
                             ON attribute_definition.workspace_id = attribute_value.workspace_id
                            AND attribute_definition.id = attribute_value.attribute_definition_id
                           WHERE attribute_value.workspace_id = node.workspace_id
                             AND attribute_value.node_id = node.id
                             AND attribute_definition.stable_key = property_filter.key
                             AND attribute_value.is_current
                             AND attribute_value.review_state NOT IN ('rejected', 'superseded')
                             AND attribute_value.unit = property_filter.unit
                       )
                   )
              THEN CASE property_filter.operator
                  WHEN 'eq' THEN
                      document.attributes -> property_filter.key = property_filter.value
                  WHEN 'gte' THEN
                      (document.attributes ->> property_filter.key)::numeric
                      >= (property_filter.value #>> '{}')::numeric
                  WHEN 'lte' THEN
                      (document.attributes ->> property_filter.key)::numeric
                      <= (property_filter.value #>> '{}')::numeric
                  ELSE false
              END
              WHEN property_filter.value_type = 'boolean'
                   AND jsonb_typeof(document.attributes -> property_filter.key) = 'boolean'
              THEN property_filter.operator = 'eq'
                   AND document.attributes -> property_filter.key = property_filter.value
              WHEN property_filter.value_type = 'date'
                   AND jsonb_typeof(document.attributes -> property_filter.key) = 'string'
                   AND CASE
                       WHEN document.attributes ->> property_filter.key
                            ~ '^[0-9]{4}-(0[1-9]|1[0-2])-(0[1-9]|[12][0-9]|3[01])$'
                       THEN CASE
                           WHEN substring(document.attributes ->> property_filter.key, 1, 4)
                                = '0000' THEN false
                           WHEN substring(document.attributes ->> property_filter.key, 6, 2)
                                IN ('04', '06', '09', '11')
                                AND substring(document.attributes ->> property_filter.key, 9, 2)
                                    = '31' THEN false
                           WHEN substring(document.attributes ->> property_filter.key, 6, 2)
                                = '02'
                                AND substring(document.attributes ->> property_filter.key, 9, 2)
                                    > '29' THEN false
                           WHEN substring(document.attributes ->> property_filter.key, 6, 2)
                                = '02'
                                AND substring(document.attributes ->> property_filter.key, 9, 2)
                                    = '29'
                           THEN (
                               substring(
                                   document.attributes ->> property_filter.key, 1, 4
                               )::integer % 400 = 0
                               OR (
                                   substring(
                                       document.attributes ->> property_filter.key, 1, 4
                                   )::integer % 4 = 0
                                   AND substring(
                                       document.attributes ->> property_filter.key, 1, 4
                                   )::integer % 100 <> 0
                               )
                           )
                           ELSE true
                       END
                       ELSE false
                   END
              THEN CASE property_filter.operator
                  WHEN 'eq' THEN
                      document.attributes ->> property_filter.key
                      = property_filter.value #>> '{}'
                  WHEN 'gte' THEN
                      document.attributes ->> property_filter.key
                      >= property_filter.value #>> '{}'
                  WHEN 'lte' THEN
                      document.attributes ->> property_filter.key
                      <= property_filter.value #>> '{}'
                  ELSE false
              END
              ELSE false
          END
      )
      AND CASE CAST(:catalogue_scope AS text)
          WHEN 'everything' THEN true
          WHEN 'items' THEN NOT kind.is_structural
          WHEN 'places' THEN kind.is_structural
          WHEN 'photos' THEN document.representative_media_id IS NOT NULL
          WHEN 'notes' THEN EXISTS (
              SELECT 1
              FROM observation_node_links AS link
              JOIN observations AS observation
                ON observation.workspace_id = link.workspace_id
               AND observation.id = link.observation_id
              WHERE link.workspace_id = node.workspace_id
                AND link.node_id = node.id
                AND (
                    observation.kind IN ('note', 'audio')
                    OR nullif(btrim(observation.raw_user_text), '') IS NOT NULL
                )
          )
          ELSE false
      END
)
"""


def _lineage_media_ownership_ctes(
    *,
    target_nodes_sql: str,
    final_filter_sql: str = "",
) -> str:
    """Build the lineage ownership CTEs scoped to the nodes that need ownership.

    ``target_nodes_sql`` must select a ``node_id`` column from CTEs defined earlier
    in the same ``WITH RECURSIVE`` clause. ``scope_nodes`` is the backward lineage
    closure of those targets: every node whose media can flow into a target through
    merge, crop or split events. Only those nodes seed ownership, the forward
    closure is unchanged, and ``final_filter_sql`` keeps only the pairs the caller
    asks for.
    """
    return f"""
target_nodes(node_id) AS (
    {target_nodes_sql}
), scope_nodes(node_id) AS (
    SELECT node_id FROM target_nodes
    UNION
    SELECT source.node_id
    FROM scope_nodes AS current
    JOIN node_lineage_members AS result
      ON result.workspace_id = :workspace_id
     AND result.node_id = current.node_id
     AND result.role = 'result'
    JOIN node_lineage_events AS event
      ON event.workspace_id = result.workspace_id
     AND event.id = result.event_id
    JOIN node_lineage_members AS source
      ON source.workspace_id = event.workspace_id
     AND source.event_id = event.id
     AND source.role = 'source'
    WHERE event.event_type IN ('merge', 'crop', 'split')
), split_assignments AS (
    SELECT event.id AS event_id,
           member.node_id,
           media.id AS media_asset_id
    FROM node_lineage_events AS event
    JOIN node_lineage_members AS member
      ON member.workspace_id = event.workspace_id
     AND member.event_id = event.id
     AND member.role = 'result'
    JOIN scope_nodes AS scope
      ON scope.node_id = member.node_id
    CROSS JOIN LATERAL jsonb_each(
        CASE
            WHEN jsonb_typeof(event.detail -> 'result_media_asset_ids') = 'object'
            THEN event.detail -> 'result_media_asset_ids'
            ELSE '{{}}'::jsonb
        END
    ) AS assignment(node_id, media_ids)
    CROSS JOIN LATERAL jsonb_array_elements_text(
        CASE
            WHEN jsonb_typeof(assignment.media_ids) = 'array'
            THEN assignment.media_ids
            ELSE '[]'::jsonb
        END
    ) AS assigned_media(media_asset_id)
    JOIN media_assets AS media
      ON media.workspace_id = event.workspace_id
     AND media.id::text = assigned_media.media_asset_id
    WHERE event.workspace_id = :workspace_id
      AND event.event_type = 'split'
      AND member.node_id::text = assignment.node_id
), seed_ownership AS (
    -- Origin/later links are unambiguous. Split and merged links deliberately are
    -- not seeds: one observation can be shared by multiple split siblings.
    SELECT observation_media.media_asset_id, link.node_id
    FROM observation_node_links AS link
    JOIN scope_nodes AS scope
      ON scope.node_id = link.node_id
    JOIN observation_media
      ON observation_media.workspace_id = link.workspace_id
     AND observation_media.observation_id = link.observation_id
    WHERE link.workspace_id = :workspace_id
      AND link.role IN ('origin', 'later')

    UNION

    -- Compatibility for observations created before immutable node links existed.
    SELECT observation_media.media_asset_id, observation.node_id
    FROM observations AS observation
    JOIN scope_nodes AS scope
      ON scope.node_id = observation.node_id
    JOIN observation_media
      ON observation_media.workspace_id = observation.workspace_id
     AND observation_media.observation_id = observation.id
    WHERE observation.workspace_id = :workspace_id
      AND observation.node_id IS NOT NULL
      AND NOT EXISTS (
          SELECT 1
          FROM observation_node_links AS link
          WHERE link.workspace_id = observation.workspace_id
            AND link.observation_id = observation.id
            AND link.role IN ('origin', 'later')
      )

    UNION

    -- A manually pinned cover is an explicit ownership decision and must survive
    -- both old split events without a media map and the per-node indexing cap.
    SELECT node.representative_media_id, node.id
    FROM nodes AS node
    JOIN scope_nodes AS scope
      ON scope.node_id = node.id
    WHERE node.workspace_id = :workspace_id
      AND node.representative_media_id IS NOT NULL

    UNION

    -- Also seed the immutable split map so imported/legacy evidence need not have
    -- a complete origin-link chain in order to remain searchable.
    SELECT split.media_asset_id, split.node_id
    FROM split_assignments AS split
), media_ownership(media_asset_id, node_id) AS (
    SELECT seed.media_asset_id, seed.node_id
    FROM seed_ownership AS seed

    UNION

    SELECT ownership.media_asset_id, result.node_id
    FROM media_ownership AS ownership
    JOIN node_lineage_members AS source
      ON source.workspace_id = :workspace_id
     AND source.node_id = ownership.node_id
     AND source.role = 'source'
    JOIN node_lineage_events AS event
      ON event.workspace_id = source.workspace_id
     AND event.id = source.event_id
    JOIN node_lineage_members AS result
      ON result.workspace_id = event.workspace_id
     AND result.event_id = event.id
     AND result.role = 'result'
    WHERE event.event_type = 'merge'
       OR event.event_type = 'crop'
       OR (
           event.event_type = 'split'
           AND EXISTS (
               SELECT 1
               FROM split_assignments AS split
               WHERE split.event_id = event.id
                 AND split.node_id = result.node_id
                 AND split.media_asset_id = ownership.media_asset_id
           )
       )
), searchable_media_ownership AS (
    SELECT DISTINCT ownership.media_asset_id, ownership.node_id
    FROM media_ownership AS ownership
    JOIN nodes AS node
      ON node.workspace_id = :workspace_id
     AND node.id = ownership.node_id
    WHERE node.deleted_at IS NULL
    {final_filter_sql}
)
"""


@dataclass(frozen=True, slots=True)
class SemanticRank:
    node_id: uuid.UUID
    rank: int
    distance: float
    media_asset_id: uuid.UUID | None = None


def provider_config(connection: ProviderConnection, settings: Settings) -> ProviderProbeConfig:
    credentials: dict[str, Any] = {}
    if connection.credential_ciphertext is not None:
        credentials = decrypt_connection_credentials(
            connection.credential_ciphertext,
            settings=settings,
            workspace_id=connection.workspace_id,
            record_id=connection.id,
            record_type="provider_connection",
            envelope_version=credential_envelope_version(connection),
            key_id=connection.credential_key_id,
        )
    return ProviderProbeConfig(
        provider_type=connection.provider_type,
        base_url=connection.base_url,
        project=connection.project,
        location=connection.location,
        auth_strategy=connection.auth_strategy,
        credentials=credentials,
        timeout_seconds=connection.timeout_seconds,
        transport_settings=connection.transport_settings,
    )


def render_catalogue_text(document: CatalogueDocument) -> str:
    breadcrumb = " / ".join(
        str(part.get("name") or part.get("kind_key") or "")
        for part in document.breadcrumb
        if isinstance(part, dict)
    )
    sections: list[tuple[str, object]] = [
        ("Title", document.title or ""),
        ("Kind", document.kind_key),
        ("Description", document.description or ""),
        ("Location", breadcrumb),
        ("Classification", document.taxonomy_paths),
        ("Tags", document.tags),
        ("Properties", document.attributes),
        ("Book metadata", document.bibliographic),
        (
            "Captured evidence",
            (
                document.evidence_text[:4_000]
                + "\n[full evidence sha256: "
                + hashlib.sha256(document.evidence_text.encode("utf-8")).hexdigest()
                + "]"
                if len(document.evidence_text) > 4_000
                else document.evidence_text
            ),
        ),
    ]
    parts: list[str] = []
    for label, value in sections:
        if value in (None, "", [], {}):
            continue
        rendered = (
            value
            if isinstance(value, str)
            else json.dumps(value, ensure_ascii=False, sort_keys=True, separators=(",", ":"))
        )
        parts.append(f"{label}: {rendered}")
    return "\n".join(parts)[:MAX_EMBEDDING_TEXT_CHARACTERS]


async def active_embedding_revision(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    modality: EmbeddingModality,
) -> EmbeddingModelRevision | None:
    accepted_modalities = ["multimodal"] if modality == "multimodal" else [modality, "multimodal"]
    revisions = await session.scalars(
        select(EmbeddingModelRevision)
        .where(
            EmbeddingModelRevision.workspace_id == workspace_id,
            EmbeddingModelRevision.modality.in_(accepted_modalities),
            EmbeddingModelRevision.active_generation.is_not(None),
            EmbeddingModelRevision.retired_at.is_(None),
        )
        .order_by(
            EmbeddingModelRevision.activated_at.desc().nullslast(),
            EmbeddingModelRevision.created_at.desc(),
        )
        .limit(1)
    )
    return revisions.first()


async def lock_embedding_projection(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
) -> None:
    """Serialize build target changes and serving-pointer cutovers per workspace."""
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 11))"),
        {"key": f"{workspace_id}:embedding-activation"},
    )


async def _projection_document_versions(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID | None = None,
    node_ids: Sequence[uuid.UUID] | None = None,
) -> dict[uuid.UUID, int]:
    query = (
        select(CatalogueDocument.node_id, CatalogueDocument.source_version)
        .join(Node, Node.id == CatalogueDocument.node_id)
        .where(
            CatalogueDocument.workspace_id == workspace_id,
            Node.workspace_id == workspace_id,
            Node.deleted_at.is_(None),
        )
    )
    if node_id is not None:
        query = query.where(CatalogueDocument.node_id == node_id)
    if node_ids is not None:
        query = query.where(CatalogueDocument.node_id.in_(node_ids))
    return {row.node_id: row.source_version for row in (await session.execute(query)).all()}


def _embedding_event_row(
    *,
    workspace_id: uuid.UUID,
    revision_id: uuid.UUID,
    generation: int,
    node_id: uuid.UUID,
    source_version: int,
    build_id: uuid.UUID | None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "node_id": str(node_id),
        "source_version": source_version,
        "model_revision_id": str(revision_id),
        "index_generation": generation,
    }
    if build_id is not None:
        payload["projection_build_id"] = str(build_id)
    return {
        "id": uuid.uuid7(),
        "workspace_id": workspace_id,
        "event_key": f"embedding:{revision_id}:{generation}:node:{node_id}:v:{source_version}",
        "topic": "embedding.index",
        "aggregate_type": "node",
        "aggregate_id": node_id,
        "payload": payload,
        "state": "pending",
        "priority": 120,
    }


async def _enqueue_embedding_event(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    revision_id: uuid.UUID,
    generation: int,
    node_id: uuid.UUID,
    source_version: int,
    build_id: uuid.UUID | None,
) -> bool:
    event_id = await session.scalar(
        insert(OutboxEvent)
        .values(
            _embedding_event_row(
                workspace_id=workspace_id,
                revision_id=revision_id,
                generation=generation,
                node_id=node_id,
                source_version=source_version,
                build_id=build_id,
            )
        )
        .on_conflict_do_nothing(index_elements=[OutboxEvent.event_key])
        .returning(OutboxEvent.id)
    )
    return event_id is not None


async def schedule_embedding_projection_gc(
    session: AsyncSession,
    *,
    build: EmbeddingProjectionBuild,
    now: datetime | None = None,
) -> None:
    """Queue one delayed, idempotent purge after in-flight searches have drained."""
    scheduled_at = now or datetime.now(UTC)
    await session.execute(
        insert(OutboxEvent)
        .values(
            id=uuid.uuid7(),
            workspace_id=build.workspace_id,
            event_key=f"embedding-gc:{build.id}",
            topic="embedding.gc",
            aggregate_type="embedding_projection_build",
            aggregate_id=build.id,
            payload={"projection_build_id": str(build.id)},
            state="pending",
            priority=200,
            available_at=scheduled_at + EMBEDDING_GENERATION_RETENTION,
        )
        .on_conflict_do_nothing(index_elements=[OutboxEvent.event_key])
    )


async def purge_embedding_projection_build(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    build_id: uuid.UUID,
) -> datetime | None:
    """Purge an obsolete generation, or return when its durable event should run again."""
    await lock_embedding_projection(session, workspace_id=workspace_id)
    build = await session.scalar(
        select(EmbeddingProjectionBuild)
        .where(
            EmbeddingProjectionBuild.id == build_id,
            EmbeddingProjectionBuild.workspace_id == workspace_id,
        )
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    if build is None or build.purged_at is not None:
        return None
    now = datetime.now(UTC)
    if build.status not in _TERMINAL_BUILD_STATUSES or build.completed_at is None:
        return now + EMBEDDING_GENERATION_RETENTION
    retention_deadline = build.completed_at + EMBEDDING_GENERATION_RETENTION
    if now < retention_deadline:
        return retention_deadline
    revision = await session.scalar(
        select(EmbeddingModelRevision)
        .where(
            EmbeddingModelRevision.id == build.model_revision_id,
            EmbeddingModelRevision.workspace_id == workspace_id,
        )
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    if (
        revision is not None
        and revision.active_generation == build.generation
        and revision.retired_at is None
    ):
        return now + EMBEDDING_GENERATION_RETENTION
    await session.execute(
        delete(Embedding).where(
            Embedding.workspace_id == workspace_id,
            Embedding.model_revision_id == build.model_revision_id,
            Embedding.index_generation == build.generation,
        )
    )
    await session.execute(
        delete(EmbeddingProjectionBuildNode).where(
            EmbeddingProjectionBuildNode.workspace_id == workspace_id,
            EmbeddingProjectionBuildNode.build_id == build.id,
        )
    )
    build.purged_at = now
    return None


async def _build_accounting_counts(
    session: AsyncSession,
    build: EmbeddingProjectionBuild,
) -> tuple[int, int, int]:
    expected_nodes, completed_nodes, failed_nodes = (
        await session.execute(
            select(
                func.count(),
                func.count().filter(EmbeddingProjectionBuildNode.status == "completed"),
                func.count().filter(EmbeddingProjectionBuildNode.status == "failed"),
            ).where(
                EmbeddingProjectionBuildNode.build_id == build.id,
                EmbeddingProjectionBuildNode.workspace_id == build.workspace_id,
            )
        )
    ).one()
    return int(expected_nodes), int(completed_nodes), int(failed_nodes)


async def _refresh_build_accounting(
    session: AsyncSession,
    build: EmbeddingProjectionBuild,
) -> None:
    expected_nodes, completed_nodes, failed_nodes = await _build_accounting_counts(session, build)
    build.expected_nodes = expected_nodes
    build.completed_nodes = completed_nodes
    build.failed_nodes = failed_nodes


async def _synchronize_build_targets(
    session: AsyncSession,
    *,
    build: EmbeddingProjectionBuild,
) -> int:
    """Reconcile the final target set against searchable documents under the workspace lock."""
    current = await _projection_document_versions(
        session,
        workspace_id=build.workspace_id,
    )
    targets = {
        target.node_id: target
        for target in (
            await session.scalars(
                select(EmbeddingProjectionBuildNode).where(
                    EmbeddingProjectionBuildNode.build_id == build.id,
                    EmbeddingProjectionBuildNode.workspace_id == build.workspace_id,
                )
            )
        ).all()
    }
    for node_id, obsolete_target in targets.items():
        if node_id not in current:
            await session.delete(obsolete_target)

    scheduled = 0
    for node_id, source_version in current.items():
        target = targets.get(node_id)
        if target is None:
            target = EmbeddingProjectionBuildNode(
                id=uuid.uuid7(),
                workspace_id=build.workspace_id,
                build_id=build.id,
                node_id=node_id,
                source_version=source_version,
                status="pending",
            )
            session.add(target)
        elif target.source_version != source_version:
            target.source_version = source_version
            target.status = "pending"
            target.completed_at = None
            target.failure_detail = None
        else:
            continue
        scheduled += int(
            await _enqueue_embedding_event(
                session,
                workspace_id=build.workspace_id,
                revision_id=build.model_revision_id,
                generation=build.generation,
                node_id=node_id,
                source_version=source_version,
                build_id=build.id,
            )
        )
    await session.flush()
    await _refresh_build_accounting(session, build)
    return scheduled


async def _cut_over_build(
    session: AsyncSession,
    *,
    build: EmbeddingProjectionBuild,
) -> None:
    revision = await session.scalar(
        select(EmbeddingModelRevision)
        .where(
            EmbeddingModelRevision.id == build.model_revision_id,
            EmbeddingModelRevision.workspace_id == build.workspace_id,
        )
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    if revision is None or revision.retired_at is not None:
        build.status = "superseded"
        now = datetime.now(UTC)
        build.completed_at = now
        await schedule_embedding_projection_gc(session, build=build, now=now)
        return

    now = datetime.now(UTC)
    previous_generation = revision.active_generation
    replaced_revision_ids: list[str] = []
    serving_revisions = list(
        (
            await session.scalars(
                select(EmbeddingModelRevision)
                .where(
                    EmbeddingModelRevision.workspace_id == build.workspace_id,
                    EmbeddingModelRevision.active_generation.is_not(None),
                    EmbeddingModelRevision.retired_at.is_(None),
                )
                .execution_options(populate_existing=True)
                .with_for_update()
            )
        ).all()
    )
    for previous in serving_revisions:
        if previous.id == revision.id or (
            _MODALITY_SETS[previous.modality] & _MODALITY_SETS[revision.modality]
        ):
            if previous.active_generation is not None:
                previous_build = await session.scalar(
                    select(EmbeddingProjectionBuild)
                    .where(
                        EmbeddingProjectionBuild.workspace_id == build.workspace_id,
                        EmbeddingProjectionBuild.model_revision_id == previous.id,
                        EmbeddingProjectionBuild.generation == previous.active_generation,
                        EmbeddingProjectionBuild.status == "serving",
                    )
                    .with_for_update()
                )
                if previous_build is not None:
                    previous_build.status = "retired"
                    previous_build.completed_at = now
                    await schedule_embedding_projection_gc(
                        session,
                        build=previous_build,
                        now=now,
                    )
            if previous.id != revision.id:
                previous.retired_at = now
                replaced_revision_ids.append(str(previous.id))

    revision.active_generation = build.generation
    revision.activated_at = now
    revision.retired_at = None
    build.status = "serving"
    build.completed_at = now
    build.failure_detail = None
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=build.workspace_id,
            actor_account_id=None,
            device_id=None,
            action="embedding_model.activated",
            subject_type="embedding_model_revision",
            subject_id=revision.id,
            detail={
                "build_id": str(build.id),
                "generation": build.generation,
                "operation": build.operation,
                "previous_generation": previous_generation,
                "replaced_revision_ids": replaced_revision_ids,
            },
            occurred_at=now,
        )
    )


async def _maybe_cut_over_build(
    session: AsyncSession,
    *,
    build_id: uuid.UUID,
) -> None:
    await session.flush()
    build = await session.scalar(
        select(EmbeddingProjectionBuild).where(EmbeddingProjectionBuild.id == build_id)
    )
    if build is None or build.status != "building":
        return
    # Read-only pre-check: mutate the build row only after taking the projection
    # lock so an autoflush cannot update it ahead of the advisory lock.
    expected_nodes, completed_nodes, failed_nodes = await _build_accounting_counts(session, build)
    if failed_nodes or completed_nodes != expected_nodes:
        return
    await lock_embedding_projection(session, workspace_id=build.workspace_id)
    build = await session.scalar(
        select(EmbeddingProjectionBuild)
        .where(EmbeddingProjectionBuild.id == build_id)
        .execution_options(populate_existing=True)
        .with_for_update()
    )
    if build is None or build.status != "building":
        return
    await _refresh_build_accounting(session, build)
    if build.failed_nodes or build.completed_nodes != build.expected_nodes:
        return
    await _synchronize_build_targets(session, build=build)
    if build.failed_nodes or build.completed_nodes != build.expected_nodes:
        return
    await _cut_over_build(session, build=build)


async def start_embedding_projection_build(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    revision: EmbeddingModelRevision,
    operation: Literal["activate", "rebuild"],
) -> tuple[EmbeddingProjectionBuild, int, bool]:
    """Create an idempotent shadow generation and its immutable initial target set."""
    await lock_embedding_projection(session, workspace_id=workspace_id)
    existing = await session.scalar(
        select(EmbeddingProjectionBuild)
        .where(
            EmbeddingProjectionBuild.workspace_id == workspace_id,
            EmbeddingProjectionBuild.model_revision_id == revision.id,
            EmbeddingProjectionBuild.status == "building",
        )
        .with_for_update()
    )
    if existing is not None:
        return existing, 0, False

    if operation == "activate":
        building_rows = list(
            (
                await session.execute(
                    select(EmbeddingProjectionBuild, EmbeddingModelRevision)
                    .join(
                        EmbeddingModelRevision,
                        EmbeddingModelRevision.id == EmbeddingProjectionBuild.model_revision_id,
                    )
                    .where(
                        EmbeddingProjectionBuild.workspace_id == workspace_id,
                        EmbeddingProjectionBuild.status == "building",
                    )
                    .with_for_update()
                )
            ).all()
        )
        now = datetime.now(UTC)
        for previous_build, previous_revision in building_rows:
            if _MODALITY_SETS[previous_revision.modality] & _MODALITY_SETS[revision.modality]:
                previous_build.status = "superseded"
                previous_build.completed_at = now
                await schedule_embedding_projection_gc(
                    session,
                    build=previous_build,
                    now=now,
                )

    maximum_generation = int(
        await session.scalar(
            select(func.max(EmbeddingProjectionBuild.generation)).where(
                EmbeddingProjectionBuild.workspace_id == workspace_id
            )
        )
        or 0
    )
    build = EmbeddingProjectionBuild(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        model_revision_id=revision.id,
        generation=maximum_generation + 1,
        operation=operation,
        status="building",
        expected_nodes=0,
        completed_nodes=0,
        failed_nodes=0,
        progress_known=True,
    )
    session.add(build)
    await session.flush()

    documents = await _projection_document_versions(session, workspace_id=workspace_id)
    for node_id, source_version in documents.items():
        session.add(
            EmbeddingProjectionBuildNode(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                build_id=build.id,
                node_id=node_id,
                source_version=source_version,
                status="pending",
            )
        )
    await session.flush()
    scheduled = 0
    for node_id, source_version in documents.items():
        scheduled += int(
            await _enqueue_embedding_event(
                session,
                workspace_id=workspace_id,
                revision_id=revision.id,
                generation=build.generation,
                node_id=node_id,
                source_version=source_version,
                build_id=build.id,
            )
        )
    await _refresh_build_accounting(session, build)
    if not documents:
        await _maybe_cut_over_build(session, build_id=build.id)
    return build, scheduled, True


async def schedule_nodes_embeddings(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: Sequence[uuid.UUID],
    revision_ids: list[uuid.UUID] | None = None,
) -> int:
    """Schedule embedding events and build targets for a batch of nodes once."""

    ordered_node_ids = sorted(set(node_ids))
    if not ordered_node_ids:
        return 0
    await lock_embedding_projection(session, workspace_id=workspace_id)
    documents: dict[uuid.UUID, int] = {}
    for offset in range(0, len(ordered_node_ids), _EMBEDDING_SCHEDULE_CHUNK):
        chunk = ordered_node_ids[offset : offset + _EMBEDDING_SCHEDULE_CHUNK]
        documents.update(
            await _projection_document_versions(
                session,
                workspace_id=workspace_id,
                node_ids=chunk,
            )
        )
    query = select(EmbeddingModelRevision).where(
        EmbeddingModelRevision.workspace_id == workspace_id,
        EmbeddingModelRevision.active_generation.is_not(None),
        EmbeddingModelRevision.retired_at.is_(None),
    )
    if revision_ids is not None:
        query = query.where(EmbeddingModelRevision.id.in_(revision_ids))
    revisions = list((await session.scalars(query.order_by(EmbeddingModelRevision.id))).all())
    active_event_rows: list[dict[str, object]] = []
    for node_id in ordered_node_ids:
        current_version = documents.get(node_id)
        if current_version is None:
            continue
        for revision in revisions:
            if revision.active_generation is None:
                continue
            active_event_rows.append(
                _embedding_event_row(
                    workspace_id=workspace_id,
                    revision_id=revision.id,
                    generation=revision.active_generation,
                    node_id=node_id,
                    source_version=current_version,
                    build_id=None,
                )
            )
    scheduled = 0
    for offset in range(0, len(active_event_rows), _EMBEDDING_SCHEDULE_CHUNK):
        chunk_rows = active_event_rows[offset : offset + _EMBEDDING_SCHEDULE_CHUNK]
        inserted = (
            (
                await session.execute(
                    insert(_OUTBOX_EVENTS_TABLE)
                    .values(chunk_rows)
                    .on_conflict_do_nothing(index_elements=[_OUTBOX_EVENTS_TABLE.c.event_key])
                    .returning(_OUTBOX_EVENTS_TABLE.c.id)
                )
            )
            .scalars()
            .all()
        )
        scheduled += len(inserted)

    build_query = (
        select(EmbeddingProjectionBuild)
        .where(
            EmbeddingProjectionBuild.workspace_id == workspace_id,
            EmbeddingProjectionBuild.status == "building",
        )
        .order_by(EmbeddingProjectionBuild.id)
        .with_for_update()
    )
    if revision_ids is not None:
        build_query = build_query.where(
            EmbeddingProjectionBuild.model_revision_id.in_(revision_ids)
        )
    builds = list((await session.scalars(build_query)).all())
    for build in builds:
        targets: dict[uuid.UUID, EmbeddingProjectionBuildNode] = {}
        for offset in range(0, len(ordered_node_ids), _EMBEDDING_SCHEDULE_CHUNK):
            chunk = ordered_node_ids[offset : offset + _EMBEDDING_SCHEDULE_CHUNK]
            for stored_target in (
                await session.scalars(
                    select(EmbeddingProjectionBuildNode).where(
                        EmbeddingProjectionBuildNode.build_id == build.id,
                        EmbeddingProjectionBuildNode.workspace_id == workspace_id,
                        EmbeddingProjectionBuildNode.node_id.in_(chunk),
                    )
                )
            ).all():
                targets[stored_target.node_id] = stored_target
        build_event_rows: list[dict[str, object]] = []
        for node_id in ordered_node_ids:
            current_version = documents.get(node_id)
            target: EmbeddingProjectionBuildNode | None = targets.get(node_id)
            if current_version is None:
                if target is not None:
                    await session.delete(target)
                continue
            if target is None:
                target = EmbeddingProjectionBuildNode(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    build_id=build.id,
                    node_id=node_id,
                    source_version=current_version,
                    status="pending",
                )
                session.add(target)
            elif target.source_version != current_version:
                target.source_version = current_version
                target.status = "pending"
                target.completed_at = None
                target.failure_detail = None
            if target.status == "pending":
                build_event_rows.append(
                    _embedding_event_row(
                        workspace_id=workspace_id,
                        revision_id=build.model_revision_id,
                        generation=build.generation,
                        node_id=node_id,
                        source_version=current_version,
                        build_id=build.id,
                    )
                )
        for offset in range(0, len(build_event_rows), _EMBEDDING_SCHEDULE_CHUNK):
            chunk_rows = build_event_rows[offset : offset + _EMBEDDING_SCHEDULE_CHUNK]
            inserted = (
                (
                    await session.execute(
                        insert(_OUTBOX_EVENTS_TABLE)
                        .values(chunk_rows)
                        .on_conflict_do_nothing(index_elements=[_OUTBOX_EVENTS_TABLE.c.event_key])
                        .returning(_OUTBOX_EVENTS_TABLE.c.id)
                    )
                )
                .scalars()
                .all()
            )
            scheduled += len(inserted)
        await session.flush()
        await _refresh_build_accounting(session, build)
        if not build.failed_nodes and build.completed_nodes == build.expected_nodes:
            await _maybe_cut_over_build(session, build_id=build.id)
    return scheduled


async def schedule_node_embeddings(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    source_version: int,
    rebuild_key: str | None = None,
    revision_ids: list[uuid.UUID] | None = None,
) -> int:
    del source_version, rebuild_key
    return await schedule_nodes_embeddings(
        session,
        workspace_id=workspace_id,
        node_ids=[node_id],
        revision_ids=revision_ids,
    )


async def _load_runtime(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    revision_id: uuid.UUID,
) -> tuple[EmbeddingModelRevision, ModelEndpoint, ProviderConnection]:
    row = (
        await session.execute(
            select(EmbeddingModelRevision, ModelEndpoint, ProviderConnection)
            .join(ModelEndpoint, ModelEndpoint.id == EmbeddingModelRevision.endpoint_id)
            .join(ProviderConnection, ProviderConnection.id == ModelEndpoint.connection_id)
            .where(
                EmbeddingModelRevision.id == revision_id,
                EmbeddingModelRevision.workspace_id == workspace_id,
                ModelEndpoint.workspace_id == workspace_id,
                ProviderConnection.workspace_id == workspace_id,
            )
        )
    ).one_or_none()
    if row is None:
        raise ValueError("Embedding model revision or its endpoint no longer exists")
    revision, endpoint, connection = row
    return revision, endpoint, connection


@dataclass(frozen=True, slots=True)
class _QueryEmbeddingCacheEntry:
    vector: array[float]
    expires_at: float


_QUERY_EMBEDDING_CACHE: OrderedDict[tuple[uuid.UUID, uuid.UUID, str], _QueryEmbeddingCacheEntry] = (
    OrderedDict()
)
_QUERY_EMBEDDING_CACHE_FLOAT_COUNT = 0
_QUERY_EMBEDDING_CACHE_LOCK = threading.Lock()


def normalized_query_embedding_text(text: str) -> str:
    """Collapse whitespace only; provider input and cache key must match exactly."""

    return " ".join(text.split())


def cached_query_embedding(
    *,
    workspace_id: uuid.UUID,
    revision_id: uuid.UUID,
    query: str,
    now: float | None = None,
) -> list[float] | None:
    global _QUERY_EMBEDDING_CACHE_FLOAT_COUNT
    timestamp = time.monotonic() if now is None else now
    key = (workspace_id, revision_id, normalized_query_embedding_text(query))
    with _QUERY_EMBEDDING_CACHE_LOCK:
        entry = _QUERY_EMBEDDING_CACHE.get(key)
        if entry is None:
            return None
        if entry.expires_at <= timestamp:
            del _QUERY_EMBEDDING_CACHE[key]
            _QUERY_EMBEDDING_CACHE_FLOAT_COUNT -= len(entry.vector)
            return None
        _QUERY_EMBEDDING_CACHE.move_to_end(key)
        return list(entry.vector)


def cache_query_embedding(
    *,
    workspace_id: uuid.UUID,
    revision_id: uuid.UUID,
    query: str,
    vector: Sequence[float],
    now: float | None = None,
) -> None:
    global _QUERY_EMBEDDING_CACHE_FLOAT_COUNT
    timestamp = time.monotonic() if now is None else now
    key = (workspace_id, revision_id, normalized_query_embedding_text(query))
    packed = array("f", (float(value) for value in vector))
    with _QUERY_EMBEDDING_CACHE_LOCK:
        expired = [
            existing_key
            for existing_key, existing in _QUERY_EMBEDDING_CACHE.items()
            if existing.expires_at <= timestamp
        ]
        for expired_key in expired:
            entry = _QUERY_EMBEDDING_CACHE.pop(expired_key)
            _QUERY_EMBEDDING_CACHE_FLOAT_COUNT -= len(entry.vector)
        previous = _QUERY_EMBEDDING_CACHE.pop(key, None)
        if previous is not None:
            _QUERY_EMBEDDING_CACHE_FLOAT_COUNT -= len(previous.vector)
        if len(packed) > QUERY_EMBEDDING_CACHE_MAX_FLOATS:
            return
        _QUERY_EMBEDDING_CACHE[key] = _QueryEmbeddingCacheEntry(
            vector=packed,
            expires_at=timestamp + QUERY_EMBEDDING_CACHE_TTL_SECONDS,
        )
        _QUERY_EMBEDDING_CACHE_FLOAT_COUNT += len(packed)
        while _QUERY_EMBEDDING_CACHE and (
            len(_QUERY_EMBEDDING_CACHE) > QUERY_EMBEDDING_CACHE_MAX_ENTRIES
            or _QUERY_EMBEDDING_CACHE_FLOAT_COUNT > QUERY_EMBEDDING_CACHE_MAX_FLOATS
        ):
            _, evicted = _QUERY_EMBEDDING_CACHE.popitem(last=False)
            _QUERY_EMBEDDING_CACHE_FLOAT_COUNT -= len(evicted.vector)


def clear_query_embedding_cache() -> None:
    global _QUERY_EMBEDDING_CACHE_FLOAT_COUNT
    with _QUERY_EMBEDDING_CACHE_LOCK:
        _QUERY_EMBEDDING_CACHE.clear()
        _QUERY_EMBEDDING_CACHE_FLOAT_COUNT = 0


async def embed_with_revision(
    session: AsyncSession,
    *,
    settings: Settings,
    client: httpx.AsyncClient,
    revision: EmbeddingRevisionSource,
    embedding_input: EmbeddingInput,
    idempotency_key: str | None = None,
    provider_slot_held: bool = False,
) -> list[float]:
    """Embed one input. Pass provider_slot_held when the caller already holds a slot.

    Runtime rows are read in a short-lived session that closes before the provider
    call, so the caller's request transaction must be ended first when it is not
    meant to stay open across external I/O.
    """
    if revision.endpoint_id is None:
        raise ValueError("Embedding model revision has no endpoint")
    workspace_id = revision.workspace_id
    revision_id = revision.id
    dimensions = revision.dimensions
    normalized = revision.normalized
    engine = session.bind
    if not isinstance(engine, AsyncEngine):
        raise TypeError("Embedding execution requires an async database engine")
    factory = async_sessionmaker(engine, expire_on_commit=False)
    async with factory() as runtime_session:
        _, endpoint, connection = await _load_runtime(
            runtime_session,
            workspace_id=workspace_id,
            revision_id=revision_id,
        )
        resolved_provider_config = provider_config(connection, settings)
        endpoint_id = endpoint.id
        provider_model_id = endpoint.provider_model_id
        api_dialect = endpoint.api_dialect
        default_parameters = endpoint.default_parameters
        pricing = endpoint.pricing
        connection_id = connection.id
        concurrency_limit = connection.concurrency_limit
        timeout_seconds = connection.timeout_seconds
    slot: AbstractAsyncContextManager[object] = (
        nullcontext()
        if provider_slot_held
        else provider_capacity_slot(
            engine,
            workspace_id=workspace_id,
            provider_id=connection_id,
            concurrency_limit=concurrency_limit,
        )
    )
    async with slot:
        reservation = await reserve_provider_invocation(
            factory,
            workspace_id=workspace_id,
            connection_id=connection_id,
            endpoint_id=endpoint_id,
            stage_run_id=None,
            purpose=f"embedding_{embedding_input.purpose}",
            idempotency_key=idempotency_key,
            text_characters=(len(embedding_input.text or "") + len(embedding_input.title or "")),
            media_byte_sizes=(
                [len(embedding_input.media)] if embedding_input.media is not None else []
            ),
            generation=False,
            reservation_ttl_seconds=timeout_seconds + 120,
        )
        await mark_provider_invocation_sent(factory, reservation.invocation_id)
        try:
            result = await invoke_embedding(
                client,
                resolved_provider_config,
                provider_model_id=provider_model_id,
                api_dialect=api_dialect,
                default_parameters=default_parameters,
                embedding_input=embedding_input,
                idempotency_key=idempotency_key,
            )
        except BaseException as error:
            await finalize_provider_invocation(
                factory,
                invocation_id=reservation.invocation_id,
                provider_usage={},
                pricing=pricing,
                failure=error,
            )
            raise
        await finalize_provider_invocation(
            factory,
            invocation_id=reservation.invocation_id,
            provider_usage=result.usage,
            pricing=pricing,
            failure=None,
        )
    vector = result.vector
    if len(vector) != dimensions:
        raise ValueError(
            f"Embedding dimension mismatch: configured {dimensions}, received {len(vector)}"
        )
    return normalize_vector(vector) if normalized else vector


async def _store_embedding(
    session: AsyncSession,
    *,
    revision: EmbeddingModelRevision,
    generation: int,
    vector: list[float],
    source_checksum: str,
    node_id: uuid.UUID | None = None,
    media_asset_id: uuid.UUID | None = None,
) -> None:
    subject_filters = (
        [Embedding.node_id == node_id, Embedding.media_asset_id.is_(None)]
        if node_id is not None
        else [Embedding.media_asset_id == media_asset_id, Embedding.node_id.is_(None)]
    )
    existing = await session.scalar(
        select(Embedding).where(
            Embedding.workspace_id == revision.workspace_id,
            Embedding.model_revision_id == revision.id,
            Embedding.index_generation == generation,
            *subject_filters,
        )
    )
    if existing is not None:
        existing.source_checksum = source_checksum
        existing.vector = vector
        existing.is_active = True
        return
    session.add(
        Embedding(
            id=uuid.uuid7(),
            workspace_id=revision.workspace_id,
            model_revision_id=revision.id,
            node_id=node_id,
            media_asset_id=media_asset_id,
            source_checksum=source_checksum,
            vector=vector,
            index_generation=generation,
            is_active=True,
        )
    )


def _safe_media_path(root: Path, relative_key: str) -> Path:
    resolved_root = root.resolve()
    candidate = (resolved_root / Path(relative_key)).resolve()
    if candidate != resolved_root and resolved_root not in candidate.parents:
        raise ValueError("Media storage key escaped its configured root")
    return candidate


async def _owned_image_assets(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    representative_media_id: uuid.UUID | None,
    limit: int,
) -> list[MediaAsset]:
    rows = (
        (
            await session.execute(
                text(
                    f"""
                    WITH RECURSIVE
                    {
                        _lineage_media_ownership_ctes(
                            target_nodes_sql="SELECT CAST(:node_id AS uuid) AS node_id",
                            final_filter_sql="AND ownership.node_id = CAST(:node_id AS uuid)",
                        )
                    }
                    SELECT media.id
                    FROM media_assets AS media
                    JOIN searchable_media_ownership AS ownership
                      ON ownership.media_asset_id = media.id
                     AND ownership.node_id = :node_id
                    WHERE media.workspace_id = :workspace_id
                      AND media.status = 'available'
                      AND media.mime_type LIKE 'image/%'
                    ORDER BY (
                                 media.id = CAST(:representative_media_id AS uuid)
                             ) DESC NULLS LAST,
                             media.created_at DESC,
                             media.id
                    LIMIT :limit
                    """
                ),
                {
                    "workspace_id": workspace_id,
                    "node_id": node_id,
                    "representative_media_id": representative_media_id,
                    "limit": limit,
                },
            )
        )
        .scalars()
        .all()
    )
    asset_ids = [uuid.UUID(str(value)) for value in rows]
    if not asset_ids:
        return []
    assets = list(
        (
            await session.scalars(
                select(MediaAsset).where(
                    MediaAsset.workspace_id == workspace_id,
                    MediaAsset.id.in_(asset_ids),
                )
            )
        ).all()
    )
    assets_by_id = {asset.id: asset for asset in assets}
    return [assets_by_id[asset_id] for asset_id in asset_ids if asset_id in assets_by_id]


async def index_node_embeddings(
    session: AsyncSession,
    *,
    settings: Settings,
    client: httpx.AsyncClient,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    source_version: int,
    revision_id: uuid.UUID,
    index_generation: int,
    projection_build_id: uuid.UUID | None = None,
) -> int:
    revision, _, provider = await _load_runtime(
        session,
        workspace_id=workspace_id,
        revision_id=revision_id,
    )
    build: EmbeddingProjectionBuild | None = None
    target: EmbeddingProjectionBuildNode | None = None
    if projection_build_id is not None:
        build = await session.scalar(
            select(EmbeddingProjectionBuild).where(
                EmbeddingProjectionBuild.id == projection_build_id,
                EmbeddingProjectionBuild.workspace_id == workspace_id,
                EmbeddingProjectionBuild.model_revision_id == revision_id,
                EmbeddingProjectionBuild.generation == index_generation,
            )
        )
        if build is None or build.status != "building":
            return 0
        target = await session.scalar(
            select(EmbeddingProjectionBuildNode).where(
                EmbeddingProjectionBuildNode.build_id == build.id,
                EmbeddingProjectionBuildNode.workspace_id == workspace_id,
                EmbeddingProjectionBuildNode.node_id == node_id,
            )
        )
        if target is None or target.source_version != source_version:
            return 0
    elif revision.active_generation != index_generation or revision.retired_at is not None:
        return 0
    document = await session.scalar(
        select(CatalogueDocument).where(
            CatalogueDocument.workspace_id == workspace_id,
            CatalogueDocument.node_id == node_id,
        )
    )
    if document is None or document.source_version != source_version:
        if build is not None:
            await _maybe_cut_over_build(session, build_id=build.id)
        return 0

    pending_embeddings: list[tuple[list[float], str, uuid.UUID | None, uuid.UUID | None]] = []
    engine = session.bind
    if not isinstance(engine, AsyncEngine):
        raise TypeError("Embedding execution requires an async database engine")
    # Hold one provider slot for all of this node's calls. Releasing it between the text
    # and each image lets another node take it, and a node refused mid-way loses the
    # calls it already made; under load nodes then restart forever and nothing finishes.
    async with provider_capacity_slot(
        engine,
        workspace_id=workspace_id,
        provider_id=provider.id,
        concurrency_limit=provider.concurrency_limit,
    ):
        if revision.modality in {"text", "multimodal"}:
            text_content = render_catalogue_text(document)
            checksum = hashlib.sha256(text_content.encode()).hexdigest()
            vector = await embed_with_revision(
                session,
                settings=settings,
                client=client,
                revision=revision,
                embedding_input=EmbeddingInput(
                    text=text_content,
                    purpose="document",
                    title=document.title,
                ),
                idempotency_key=(
                    f"pandary-embedding-{revision.id}-{index_generation}-{node_id}-{checksum}"
                ),
                provider_slot_held=True,
            )
            pending_embeddings.append((vector, checksum, node_id, None))

        if revision.modality in {"image", "multimodal"}:
            assets = await _owned_image_assets(
                session,
                workspace_id=workspace_id,
                node_id=node_id,
                representative_media_id=document.representative_media_id,
                limit=MAX_IMAGES_PER_NODE,
            )
            for asset in assets:
                path = _safe_media_path(settings.media_root, asset.storage_key)
                if not await asyncio.to_thread(path.is_file):
                    raise ValueError(f"Media asset {asset.id} is unavailable on disk")
                image_content = await asyncio.to_thread(path.read_bytes)
                if hashlib.sha256(image_content).hexdigest() != asset.sha256:
                    raise ValueError(f"Media asset {asset.id} failed its integrity check")
                vector = await embed_with_revision(
                    session,
                    settings=settings,
                    client=client,
                    revision=revision,
                    embedding_input=EmbeddingInput(media_type=asset.mime_type, media=image_content),
                    idempotency_key=(
                        f"pandary-embedding-{revision.id}-{index_generation}-{asset.id}-{asset.sha256}"
                    ),
                    provider_slot_held=True,
                )
                pending_embeddings.append((vector, asset.sha256, None, asset.id))

    # Provider calls run without the workspace lock. Revalidate after acquiring it so
    # a concurrent edit either becomes part of this build or schedules a serving update.
    await lock_embedding_projection(session, workspace_id=workspace_id)
    current_versions = await _projection_document_versions(
        session,
        workspace_id=workspace_id,
        node_id=node_id,
    )
    if current_versions.get(node_id) != source_version:
        if build is not None:
            await _refresh_build_accounting(session, build)
            await _maybe_cut_over_build(session, build_id=build.id)
        return 0
    await session.refresh(revision)
    if projection_build_id is not None:
        build = await session.scalar(
            select(EmbeddingProjectionBuild)
            .where(
                EmbeddingProjectionBuild.id == projection_build_id,
                EmbeddingProjectionBuild.workspace_id == workspace_id,
                EmbeddingProjectionBuild.model_revision_id == revision_id,
                EmbeddingProjectionBuild.generation == index_generation,
            )
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if build is None or build.status != "building":
            return 0
        target = await session.scalar(
            select(EmbeddingProjectionBuildNode)
            .where(
                EmbeddingProjectionBuildNode.build_id == build.id,
                EmbeddingProjectionBuildNode.workspace_id == workspace_id,
                EmbeddingProjectionBuildNode.node_id == node_id,
            )
            .execution_options(populate_existing=True)
            .with_for_update()
        )
        if target is None or target.source_version != source_version:
            return 0
    elif revision.active_generation != index_generation or revision.retired_at is not None:
        return 0

    for vector, checksum, embedding_node_id, media_asset_id in pending_embeddings:
        await _store_embedding(
            session,
            revision=revision,
            generation=index_generation,
            vector=vector,
            source_checksum=checksum,
            node_id=embedding_node_id,
            media_asset_id=media_asset_id,
        )
    if build is not None and target is not None:
        target.status = "completed"
        target.completed_at = datetime.now(UTC)
        target.failure_detail = None
        await _refresh_build_accounting(session, build)
        await _maybe_cut_over_build(session, build_id=build.id)
    return len(pending_embeddings)


async def fail_embedding_projection_event(
    session: AsyncSession,
    *,
    event: OutboxEvent,
    failure_detail: str,
) -> None:
    """Make a terminal shadow-event failure visible and permanently block cutover."""
    build_value = event.payload.get("projection_build_id")
    if not isinstance(build_value, str):
        return
    try:
        build_id = uuid.UUID(build_value)
        node_id = uuid.UUID(str(event.payload["node_id"]))
        source_version = int(event.payload["source_version"])
    except KeyError, TypeError, ValueError:
        return
    await lock_embedding_projection(session, workspace_id=event.workspace_id)
    build = await session.scalar(
        select(EmbeddingProjectionBuild)
        .where(
            EmbeddingProjectionBuild.id == build_id,
            EmbeddingProjectionBuild.workspace_id == event.workspace_id,
        )
        .with_for_update()
    )
    if build is None or build.status != "building":
        return
    target = await session.scalar(
        select(EmbeddingProjectionBuildNode)
        .where(
            EmbeddingProjectionBuildNode.build_id == build.id,
            EmbeddingProjectionBuildNode.node_id == node_id,
        )
        .with_for_update()
    )
    if target is None or target.source_version != source_version:
        return
    target.status = "failed"
    target.completed_at = datetime.now(UTC)
    target.failure_detail = failure_detail
    await session.flush()
    await _refresh_build_accounting(session, build)
    build.status = "failed"
    build.completed_at = datetime.now(UTC)
    build.failure_detail = failure_detail
    await schedule_embedding_projection_gc(session, build=build, now=build.completed_at)


def _distance_operator(metric: str) -> str:
    return {"cosine": "<=>", "inner_product": "<#>", "l2": "<->"}[metric]


async def semantic_node_ranks(
    session: AsyncSession,
    *,
    revision: EmbeddingRevisionSource,
    vector: list[float],
    limit: int = 1000,
    filters: CatalogueCandidateFilters | None = None,
) -> list[SemanticRank]:
    candidate_filters = filters or CatalogueCandidateFilters()
    operator = _distance_operator(revision.distance_metric)
    rows = (
        (
            await session.execute(
                text(
                    f"""
                    WITH RECURSIVE {CATALOGUE_NODE_ELIGIBILITY_CTES}
                    SELECT embedding.node_id,
                           row_number() OVER (
                               ORDER BY embedding.vector {operator} CAST(:vector AS vector),
                                        embedding.id
                           ) AS rank,
                           embedding.vector {operator} CAST(:vector AS vector) AS distance
                    FROM embeddings AS embedding
                    JOIN eligible_nodes AS eligible ON eligible.node_id = embedding.node_id
                    WHERE embedding.workspace_id = :workspace_id
                      AND embedding.model_revision_id = :revision_id
                      AND embedding.index_generation = :generation
                      AND embedding.is_active
                      AND embedding.node_id IS NOT NULL
                    ORDER BY embedding.vector {operator} CAST(:vector AS vector), embedding.id
                    LIMIT :limit
                    """
                ),
                {
                    "workspace_id": revision.workspace_id,
                    "revision_id": revision.id,
                    "generation": revision.active_generation,
                    "vector": json.dumps(vector, separators=(",", ":")),
                    "limit": limit,
                    **candidate_filters.parameters(),
                },
            )
        )
        .mappings()
        .all()
    )
    return [
        SemanticRank(node_id=row["node_id"], rank=int(row["rank"]), distance=float(row["distance"]))
        for row in rows
    ]


async def semantic_image_ranks(
    session: AsyncSession,
    *,
    revision: EmbeddingRevisionSource,
    vector: list[float],
    limit: int = 200,
    filters: CatalogueCandidateFilters | None = None,
) -> list[SemanticRank]:
    candidate_filters = filters or CatalogueCandidateFilters()
    operator = _distance_operator(revision.distance_metric)
    rows = (
        (
            await session.execute(
                text(
                    f"""
                    WITH RECURSIVE
                    {CATALOGUE_NODE_ELIGIBILITY_CTES},
                    {
                        _lineage_media_ownership_ctes(
                            target_nodes_sql=(
                                "SELECT eligible.node_id FROM eligible_nodes AS eligible"
                            ),
                            final_filter_sql=(
                                "AND ownership.node_id IN (SELECT node_id FROM eligible_nodes)"
                            ),
                        )
                    },
                    media_distances AS (
                        SELECT embedding.media_asset_id,
                               embedding.vector {operator} CAST(:vector AS vector) AS distance
                        FROM embeddings AS embedding
                        JOIN media_assets AS media
                          ON media.workspace_id = embedding.workspace_id
                         AND media.id = embedding.media_asset_id
                        WHERE embedding.workspace_id = :workspace_id
                          AND embedding.model_revision_id = :revision_id
                          AND embedding.index_generation = :generation
                          AND embedding.is_active
                          AND embedding.media_asset_id IS NOT NULL
                          AND media.status = 'available'
                    ), node_media AS (
                        SELECT ownership.node_id, media_distances.media_asset_id,
                               min(media_distances.distance) AS distance
                        FROM media_distances
                        JOIN searchable_media_ownership AS ownership
                          ON ownership.media_asset_id = media_distances.media_asset_id
                        JOIN eligible_nodes AS eligible ON eligible.node_id = ownership.node_id
                        GROUP BY ownership.node_id, media_distances.media_asset_id
                    ), best_media AS (
                        SELECT node_id, media_asset_id, distance,
                               row_number() OVER (
                                   PARTITION BY node_id
                                   ORDER BY distance, media_asset_id
                               ) AS media_rank
                        FROM node_media
                    ), node_distances AS (
                        SELECT node_id, media_asset_id, distance
                        FROM best_media
                        WHERE media_rank = 1
                    )
                    SELECT node_id, media_asset_id,
                           row_number() OVER (ORDER BY distance, node_id) AS rank,
                           distance
                    FROM node_distances
                    ORDER BY distance, node_id
                    LIMIT :limit
                    """
                ),
                {
                    "workspace_id": revision.workspace_id,
                    "revision_id": revision.id,
                    "generation": revision.active_generation,
                    "vector": json.dumps(vector, separators=(",", ":")),
                    "limit": limit,
                    **candidate_filters.parameters(),
                },
            )
        )
        .mappings()
        .all()
    )
    return [
        SemanticRank(
            node_id=row["node_id"],
            rank=int(row["rank"]),
            distance=float(row["distance"]),
            media_asset_id=row["media_asset_id"],
        )
        for row in rows
    ]
