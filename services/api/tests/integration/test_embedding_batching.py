from __future__ import annotations

import hashlib
import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    CatalogueDocument,
    Embedding,
    EmbeddingModelRevision,
    EmbeddingProjectionBuild,
    EmbeddingProjectionBuildNode,
    MediaAsset,
    Node,
    NodeKind,
    NodeLineageEvent,
    NodeLineageMember,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    Workspace,
)
from pandary.main import create_app
from pandary.media.derivatives import parse_crop_intent
from pandary.search.embeddings import (
    CATALOGUE_NODE_ELIGIBILITY_CTES,
    CatalogueCandidateFilters,
    _maybe_cut_over_build,
    _owned_image_assets,
    _refresh_build_accounting,
    semantic_image_ranks,
)

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]

_OLD_LINEAGE_MEDIA_OWNERSHIP_CTE = """
WITH RECURSIVE split_assignments AS (
    SELECT event.id AS event_id,
           member.node_id,
           media.id AS media_asset_id
    FROM node_lineage_events AS event
    JOIN node_lineage_members AS member
      ON member.workspace_id = event.workspace_id
     AND member.event_id = event.id
     AND member.role = 'result'
    CROSS JOIN LATERAL jsonb_each(
        CASE
            WHEN jsonb_typeof(event.detail -> 'result_media_asset_ids') = 'object'
            THEN event.detail -> 'result_media_asset_ids'
            ELSE '{}'::jsonb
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
    SELECT observation_media.media_asset_id, link.node_id
    FROM observation_node_links AS link
    JOIN observation_media
      ON observation_media.workspace_id = link.workspace_id
     AND observation_media.observation_id = link.observation_id
    WHERE link.workspace_id = :workspace_id
      AND link.role IN ('origin', 'later')

    UNION

    SELECT observation_media.media_asset_id, observation.node_id
    FROM observations AS observation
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

    SELECT node.representative_media_id, node.id
    FROM nodes AS node
    WHERE node.workspace_id = :workspace_id
      AND node.representative_media_id IS NOT NULL

    UNION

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
)
"""

_OLD_OWNED_IMAGE_QUERY = f"""
{_OLD_LINEAGE_MEDIA_OWNERSHIP_CTE}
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

_OLD_SEMANTIC_IMAGE_QUERY = f"""
{_OLD_LINEAGE_MEDIA_OWNERSHIP_CTE},
{CATALOGUE_NODE_ELIGIBILITY_CTES},
media_distances AS (
    SELECT embedding.media_asset_id,
           embedding.vector <=> CAST(:vector AS vector) AS distance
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


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], uuid.UUID]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "embedding-batching@example.test",
            "password": "a long embedding batching password",
            "workspace_name": "Embedding batching",
        },
    )
    assert response.status_code == 201, response.text
    body = cast(dict[str, Any], response.json())
    return {"X-CSRF-Token": body["csrf_token"]}, uuid.UUID(body["workspace"]["id"])


def _settings(tmp_path: Path) -> Settings:
    assert DATABASE_URL is not None
    return Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("embedding-batching-secret"),
    )


def _media(
    workspace_id: uuid.UUID,
    *,
    mime_type: str = "image/jpeg",
    status: str = "available",
    original_asset_id: uuid.UUID | None = None,
    derivation_key: str | None = None,
    derivation: dict[str, object] | None = None,
    created_at: datetime | None = None,
) -> MediaAsset:
    digest = hashlib.sha256(uuid.uuid4().bytes).hexdigest()
    asset = MediaAsset(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        sha256=digest,
        storage_key=f"media/{digest}",
        mime_type=mime_type,
        byte_size=100,
        status=status,
        original_asset_id=original_asset_id,
        derivation_key=derivation_key,
        derivation=derivation or {},
        available_at=datetime.now(UTC) if status == "available" else None,
    )
    if created_at is not None:
        asset.created_at = created_at
    return asset


async def _seed_lineage(
    session: Any, *, workspace_id: uuid.UUID, account_id: uuid.UUID
) -> dict[str, Any]:
    kinds = {
        kind.stable_key: kind
        for kind in (
            await session.scalars(select(NodeKind).where(NodeKind.workspace_id == workspace_id))
        ).all()
    }
    kind_id = kinds["item"].id

    catalogue_entries: list[tuple[uuid.UUID, str]] = []

    def node(name: str, *, parent_id: uuid.UUID | None = None, **extra: Any) -> Node:
        value = Node(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            kind_id=kind_id,
            created_by_account_id=account_id,
            provisional_name=name,
            record_state="ready",
            parent_id=parent_id,
            **extra,
        )
        session.add(value)
        catalogue_entries.append((value.id, name))
        return value

    a = node("A source")
    b = node("B source")
    c = node("C merge", parent_id=a.id)
    d = node("D crop", parent_id=a.id)
    e = node("E split one", parent_id=a.id)
    f = node("F split two", parent_id=a.id)
    g = node("G deleted", deleted_at=datetime.now(UTC))
    h = node("H unrelated")
    i = node("I nested merge", parent_id=a.id)
    await session.flush()
    session.add_all(
        [
            CatalogueDocument(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=node_id,
                source_version=1,
                kind_key="item",
                title=name,
                review_state="ready",
            )
            for node_id, name in catalogue_entries
        ]
    )

    m1 = _media(workspace_id, created_at=datetime(2024, 1, 1, tzinfo=UTC))
    m2 = _media(workspace_id, created_at=datetime(2024, 1, 2, tzinfo=UTC))
    m3 = _media(workspace_id, created_at=datetime(2024, 1, 3, tzinfo=UTC))
    m4 = _media(workspace_id, created_at=datetime(2024, 1, 4, tzinfo=UTC))
    m5 = _media(workspace_id, created_at=datetime(2024, 1, 5, tzinfo=UTC))
    m6 = _media(workspace_id, created_at=datetime(2024, 1, 6, tzinfo=UTC))
    m7 = _media(workspace_id, created_at=datetime(2024, 1, 7, tzinfo=UTC))
    m8 = _media(workspace_id, created_at=datetime(2024, 1, 8, tzinfo=UTC))
    m9 = _media(
        workspace_id,
        original_asset_id=m1.id,
        derivation_key=parse_crop_intent(
            {
                "source_media_id": str(m1.id),
                "rect": {"x": "0", "y": "0", "width": "0.5", "height": "0.5"},
                "coordinate_space": "normalized_orientation_v1",
            }
        ).derivation_key,
        derivation=parse_crop_intent(
            {
                "source_media_id": str(m1.id),
                "rect": {"x": "0", "y": "0", "width": "0.5", "height": "0.5"},
                "coordinate_space": "normalized_orientation_v1",
            }
        ).derivation,
        created_at=datetime(2024, 1, 9, tzinfo=UTC),
    )
    m_pdf = _media(workspace_id, mime_type="application/pdf")
    m_quarantined = _media(workspace_id, status="quarantined")
    m_g = _media(workspace_id, created_at=datetime(2024, 2, 1, tzinfo=UTC))
    m_h = _media(workspace_id, created_at=datetime(2024, 2, 2, tzinfo=UTC))
    session.add_all([m1, m2, m3, m4, m5, m6, m7, m8, m_pdf, m_quarantined, m_g, m_h])
    await session.flush()
    session.add(m9)
    await session.flush()
    a.representative_media_id = m5.id
    d.representative_media_id = m9.id
    await session.flush()

    async def observation(
        *,
        node_id: uuid.UUID | None = None,
        link_node: Node | None = None,
        role: str = "origin",
        media: list[MediaAsset] | None = None,
    ) -> Observation:
        value = Observation(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=node_id,
            kind="photo",
            actor_account_id=account_id,
            client_operation_id=uuid.uuid7(),
        )
        session.add(value)
        await session.flush()
        if link_node is not None:
            session.add(
                ObservationNodeLink(
                    workspace_id=workspace_id,
                    observation_id=value.id,
                    node_id=link_node.id,
                    role=role,
                    source_kind="capture",
                )
            )
        for position, asset in enumerate(media or []):
            session.add(
                ObservationMedia(
                    workspace_id=workspace_id,
                    observation_id=value.id,
                    media_asset_id=asset.id,
                    role="original",
                    position=position,
                )
            )
        return value

    await observation(link_node=a, media=[m1, m2, m_pdf, m_quarantined])
    await observation(link_node=b, media=[m3])
    await observation(node_id=b.id, media=[m4])
    await observation(link_node=c, role="later", media=[m8])
    await observation(link_node=g, media=[m_g])
    await observation(link_node=h, media=[m_h])

    split_event = NodeLineageEvent(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        operation_id=uuid.uuid7(),
        event_type="split",
        actor_account_id=account_id,
        detail={"result_media_asset_ids": {str(e.id): [str(m6.id)], str(f.id): [str(m7.id)]}},
    )
    merge_event = NodeLineageEvent(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        operation_id=uuid.uuid7(),
        event_type="merge",
        actor_account_id=account_id,
        detail={},
    )
    crop_intent = {
        "source_media_id": str(m1.id),
        "rect": {"x": "0", "y": "0", "width": "0.5", "height": "0.5"},
        "coordinate_space": "normalized_orientation_v1",
    }
    crop_event = NodeLineageEvent(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        operation_id=uuid.uuid7(),
        event_type="crop",
        actor_account_id=account_id,
        detail={"crop_intents": {str(d.id): crop_intent}},
    )
    nested_event = NodeLineageEvent(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        operation_id=uuid.uuid7(),
        event_type="merge",
        actor_account_id=account_id,
        detail={},
    )
    session.add_all([split_event, merge_event, crop_event, nested_event])
    await session.flush()

    def members(event: NodeLineageEvent, sources: list[Node], results: list[Node]) -> None:
        for position, source in enumerate(sources):
            session.add(
                NodeLineageMember(
                    workspace_id=workspace_id,
                    event_id=event.id,
                    node_id=source.id,
                    role="source",
                    position=position,
                )
            )
        for position, result in enumerate(results):
            session.add(
                NodeLineageMember(
                    workspace_id=workspace_id,
                    event_id=event.id,
                    node_id=result.id,
                    role="result",
                    position=position,
                )
            )

    members(split_event, [a], [e, f])
    members(merge_event, [a, b], [c])
    members(crop_event, [c], [d])
    members(nested_event, [d, h], [i])

    revision = EmbeddingModelRevision(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        stable_key="lineage-batching",
        revision=1,
        model_identifier="mock-image",
        modality="image",
        dimensions=3,
        distance_metric="cosine",
        active_generation=1,
    )
    session.add(revision)
    await session.flush()
    vectors = {
        m1.id: [1.0, 0.0, 0.0],
        m2.id: [0.9, 0.1, 0.0],
        m3.id: [0.8, 0.2, 0.0],
        m4.id: [0.7, 0.3, 0.0],
        m5.id: [0.6, 0.4, 0.0],
        m6.id: [0.5, 0.5, 0.0],
        m7.id: [0.4, 0.6, 0.0],
        m8.id: [0.3, 0.7, 0.0],
        m9.id: [0.2, 0.8, 0.0],
        m_g.id: [1.0, 0.0, 0.0],
        m_h.id: [0.1, 0.9, 0.0],
    }
    for media_id, vector in vectors.items():
        session.add(
            Embedding(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                model_revision_id=revision.id,
                media_asset_id=media_id,
                source_checksum=hashlib.sha256(str(media_id).encode()).hexdigest(),
                vector=vector,
                index_generation=1,
                is_active=True,
            )
        )
    await session.commit()
    return {
        "revision_id": revision.id,
        "nodes": {
            "a": a.id,
            "b": b.id,
            "c": c.id,
            "d": d.id,
            "e": e.id,
            "f": f.id,
            "g": g.id,
            "h": h.id,
            "i": i.id,
        },
        "representatives": {a.id: m5.id, d.id: m9.id},
    }


@pytest.mark.asyncio
async def test_scoped_lineage_closure_matches_workspace_closure(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(_settings(tmp_path))
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                _, workspace_id = await _bootstrap(client)
                async with app.state.session_factory() as session:
                    workspace = await session.get(Workspace, workspace_id)
                    assert workspace is not None
                    seeded = await _seed_lineage(
                        session,
                        workspace_id=workspace_id,
                        account_id=workspace.owner_account_id,
                    )

                async with app.state.session_factory() as session:
                    # Per-node path.
                    for node_key, node_id in seeded["nodes"].items():
                        representative = seeded["representatives"].get(node_id)
                        new_assets = await _owned_image_assets(
                            session,
                            workspace_id=workspace_id,
                            node_id=node_id,
                            representative_media_id=representative,
                            limit=100,
                        )
                        old_ids = [
                            row[0]
                            for row in (
                                await session.execute(
                                    text(_OLD_OWNED_IMAGE_QUERY),
                                    {
                                        "workspace_id": workspace_id,
                                        "node_id": node_id,
                                        "representative_media_id": representative,
                                        "limit": 100,
                                    },
                                )
                            ).all()
                        ]
                        assert [asset.id for asset in new_assets] == old_ids, node_key

                    # Search path, unfiltered and location-filtered.
                    revision = await session.get(EmbeddingModelRevision, seeded["revision_id"])
                    assert revision is not None
                    for filters in (
                        CatalogueCandidateFilters(),
                        CatalogueCandidateFilters(location_id=seeded["nodes"]["a"]),
                        CatalogueCandidateFilters(kind="item", record_state="ready"),
                    ):
                        vector = [1.0, 0.0, 0.0]
                        new_rows = await semantic_image_ranks(
                            session,
                            revision=revision,
                            vector=vector,
                            limit=100,
                            filters=filters,
                        )
                        old_rows = (
                            await session.execute(
                                text(_OLD_SEMANTIC_IMAGE_QUERY),
                                {
                                    "workspace_id": workspace_id,
                                    "revision_id": revision.id,
                                    "generation": revision.active_generation,
                                    "vector": json.dumps(vector, separators=(",", ":")),
                                    "limit": 100,
                                    **filters.parameters(),
                                },
                            )
                        ).all()
                        assert [
                            (row.node_id, row.rank, row.distance, row.media_asset_id)
                            for row in new_rows
                        ] == [(row[0], int(row[2]), float(row[3]), row[1]) for row in old_rows]
                        assert new_rows
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_build_accounting_matches_status_scan_and_cutover_waits_for_pending(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(_settings(tmp_path))
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                _, workspace_id = await _bootstrap(client)
                async with app.state.session_factory() as session:
                    workspace = await session.get(Workspace, workspace_id)
                    assert workspace is not None
                    kind = await session.scalar(
                        select(NodeKind).where(
                            NodeKind.workspace_id == workspace_id,
                            NodeKind.stable_key == "item",
                        )
                    )
                    assert kind is not None
                    nodes = [
                        Node(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            kind_id=kind.id,
                            created_by_account_id=workspace.owner_account_id,
                            provisional_name=f"Accounting {index}",
                        )
                        for index in range(23)
                    ]
                    session.add_all(nodes)
                    await session.flush()
                    revision = EmbeddingModelRevision(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="accounting",
                        revision=1,
                        model_identifier="mock-text",
                        modality="text",
                        dimensions=3,
                        distance_metric="cosine",
                        active_generation=None,
                    )
                    build = EmbeddingProjectionBuild(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        model_revision_id=revision.id,
                        generation=1,
                        operation="activate",
                        status="building",
                        expected_nodes=0,
                        completed_nodes=0,
                        failed_nodes=0,
                        progress_known=True,
                    )
                    session.add_all([revision, build])
                    await session.flush()
                    statuses = ["completed"] * 12 + ["failed"] * 2 + ["pending"] * 9
                    for node, status in zip(nodes, statuses, strict=True):
                        session.add(
                            EmbeddingProjectionBuildNode(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                build_id=build.id,
                                node_id=node.id,
                                source_version=1,
                                status=status,
                            )
                        )
                    await session.commit()
                    build_id = build.id
                    revision_id = revision.id

                async with app.state.session_factory() as session:
                    build = await session.get(EmbeddingProjectionBuild, build_id)
                    assert build is not None
                    old_statuses = list(
                        (
                            await session.scalars(
                                select(EmbeddingProjectionBuildNode.status).where(
                                    EmbeddingProjectionBuildNode.build_id == build_id,
                                    EmbeddingProjectionBuildNode.workspace_id == workspace_id,
                                )
                            )
                        ).all()
                    )
                    old_expected = len(old_statuses)
                    old_completed = old_statuses.count("completed")
                    old_failed = old_statuses.count("failed")
                    # The incomplete pre-check is read-only: it does not mutate the
                    # build row before any lock is taken.
                    await _maybe_cut_over_build(session, build_id=build_id)
                    assert build.status == "building"
                    assert (build.expected_nodes, build.completed_nodes, build.failed_nodes) == (
                        0,
                        0,
                        0,
                    )
                    await _refresh_build_accounting(session, build)
                    assert build.expected_nodes == old_expected == 23
                    assert build.completed_nodes == old_completed == 12
                    assert build.failed_nodes == old_failed == 2
                    await _maybe_cut_over_build(session, build_id=build_id)
                    assert build.status == "building"
                    revision = await session.get(EmbeddingModelRevision, revision_id)
                    assert revision is not None
                    assert revision.active_generation is None
                    await session.rollback()

                # A build whose targets are all completed reaches cutover.
                async with app.state.session_factory() as session:
                    workspace = await session.get(Workspace, workspace_id)
                    assert workspace is not None
                    kind = await session.scalar(
                        select(NodeKind).where(
                            NodeKind.workspace_id == workspace_id,
                            NodeKind.stable_key == "item",
                        )
                    )
                    assert kind is not None
                    nodes = [
                        Node(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            kind_id=kind.id,
                            created_by_account_id=workspace.owner_account_id,
                            provisional_name=f"Cutover {index}",
                        )
                        for index in range(4)
                    ]
                    session.add_all(nodes)
                    await session.flush()
                    revision = EmbeddingModelRevision(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="accounting-cutover",
                        revision=1,
                        model_identifier="mock-text",
                        modality="text",
                        dimensions=3,
                        distance_metric="cosine",
                        active_generation=None,
                    )
                    build = EmbeddingProjectionBuild(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        model_revision_id=revision.id,
                        generation=2,
                        operation="activate",
                        status="building",
                        expected_nodes=0,
                        completed_nodes=0,
                        failed_nodes=0,
                        progress_known=True,
                    )
                    session.add_all([revision, build])
                    await session.flush()
                    for node in nodes:
                        session.add(
                            EmbeddingProjectionBuildNode(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                build_id=build.id,
                                node_id=node.id,
                                source_version=1,
                                status="completed",
                            )
                        )
                    await session.commit()
                    cutover_build_id = build.id
                    cutover_revision_id = revision.id

                async with app.state.session_factory() as session:
                    await _maybe_cut_over_build(session, build_id=cutover_build_id)
                    await session.commit()
                async with app.state.session_factory() as session:
                    build = await session.get(EmbeddingProjectionBuild, cutover_build_id)
                    revision = await session.get(EmbeddingModelRevision, cutover_revision_id)
                    assert build is not None and revision is not None
                    assert build.status == "serving"
                    assert revision.active_generation == 2
    finally:
        await _truncate()
