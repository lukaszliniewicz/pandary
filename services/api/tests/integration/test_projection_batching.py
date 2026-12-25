from __future__ import annotations

import hashlib
import importlib.util
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AttributeDefinition,
    BookContributor,
    BookEdition,
    BookEditionContributor,
    BookIdentifier,
    BookWork,
    CatalogueDocument,
    ChangeEvent,
    DocumentRevision,
    EmbeddingModelRevision,
    EmbeddingProjectionBuild,
    EmbeddingProjectionBuildNode,
    MediaAsset,
    Node,
    NodeAttributeValue,
    NodeBookBinding,
    NodeFieldValue,
    NodeKind,
    NodeLineageEvent,
    NodeLineageMember,
    NodeTag,
    NodeTaxonValue,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    OutboxEvent,
    Tag,
    Taxon,
    Workspace,
)
from pandary.documents.service import source_digest, source_manifest_for_node
from pandary.domain.projection import (
    project_catalogue_nodes,
    project_catalogue_subtree,
)
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

_LEGACY_PROJECTION_PATH = Path(__file__).parent / "support" / "legacy_projection.py"
_LEGACY_PROJECTION_SPEC = importlib.util.spec_from_file_location(
    "pandary_legacy_projection", _LEGACY_PROJECTION_PATH
)
assert _LEGACY_PROJECTION_SPEC is not None and _LEGACY_PROJECTION_SPEC.loader is not None
_LEGACY_PROJECTION = importlib.util.module_from_spec(_LEGACY_PROJECTION_SPEC)
_LEGACY_PROJECTION_SPEC.loader.exec_module(_LEGACY_PROJECTION)

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]

_DOCUMENT_FIELDS = (
    "node_id",
    "source_version",
    "parent_id",
    "kind_key",
    "title",
    "description",
    "breadcrumb",
    "taxonomy_paths",
    "attributes",
    "tags",
    "bibliographic",
    "evidence_text",
    "representative_media_id",
    "review_state",
)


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
            "email": "projection-batching@example.test",
            "password": "a long projection batching password",
            "workspace_name": "Projection batching",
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
        secret_key=SecretStr("projection-batching-secret"),
    )


def _media_asset(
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
        byte_size=128,
        status=status,
        original_asset_id=original_asset_id,
        derivation_key=derivation_key,
        derivation=derivation or {},
        available_at=datetime.now(UTC) if status == "available" else None,
    )
    if created_at is not None:
        asset.created_at = created_at
    return asset


async def _seed_varied_subtree(
    session: Any,
    *,
    workspace_id: uuid.UUID,
    account_id: uuid.UUID,
) -> dict[str, Any]:
    kinds = {
        kind.stable_key: kind
        for kind in (
            await session.scalars(select(NodeKind).where(NodeKind.workspace_id == workspace_id))
        ).all()
    }
    definitions = {
        definition.stable_key: definition
        for definition in (
            await session.scalars(
                select(AttributeDefinition).where(AttributeDefinition.workspace_id == workspace_id)
            )
        ).all()
    }

    def node(
        name: str | None,
        kind_key: str,
        *,
        parent_id: uuid.UUID | None = None,
        version: int = 1,
        **extra: Any,
    ) -> Node:
        value = Node(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            kind_id=kinds[kind_key].id,
            created_by_account_id=account_id,
            provisional_name=name,
            version=version,
            parent_id=parent_id,
            **extra,
        )
        session.add(value)
        return value

    # Categories, including an archived category and a legacy one.
    category_root = Taxon(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        stable_key="cat-root",
        display_name="Root category",
        normalized_name="root category",
        sort_order=2,
        origin="user",
        governance_state="governed",
    )
    category_child = Taxon(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        stable_key="cat-child",
        display_name="Child category",
        normalized_name="child category",
        sort_order=1,
        origin="user",
        governance_state="governed",
        parent_id=category_root.id,
    )
    category_first = Taxon(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        stable_key="cat-first",
        display_name="Aardvark category",
        normalized_name="aardvark category",
        sort_order=0,
        origin="user",
        governance_state="governed",
    )
    category_archived = Taxon(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        stable_key="cat-archived",
        display_name="Archived category",
        normalized_name="archived category",
        sort_order=0,
        origin="user",
        governance_state="governed",
        archived_at=datetime.now(UTC),
    )
    category_legacy = Taxon(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        stable_key="cat-legacy",
        display_name="Legacy category",
        normalized_name="legacy category",
        sort_order=0,
        origin="legacy",
        governance_state="legacy",
    )
    session.add_all(
        [category_root, category_child, category_first, category_archived, category_legacy]
    )
    categories = [category_first, category_child, category_root, category_archived, category_legacy]

    tags = [
        Tag(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            name=name,
            normalized_name=name.casefold(),
        )
        for name in ("archive", "fragile", "metal")
    ]
    session.add_all(tags)
    await session.flush()

    root = node("Root place", "place")
    room = node("Room container", "room", parent_id=root.id)
    shelf = node("Shelf container", "shelf", parent_id=room.id)
    box = node("Box container", "box", parent_id=shelf.id)
    await session.flush()
    subtree: list[Node] = [root, room, shelf, box]

    media_counter = 0

    async def add_observation_media(
        target: Node,
        *,
        text_value: str | None = None,
        barcode: str | None = None,
        role: str = "origin",
        media: MediaAsset | None = None,
        received_at: datetime | None = None,
        legacy_only: bool = False,
    ) -> MediaAsset | None:
        nonlocal media_counter
        observation = Observation(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=target.id if legacy_only else None,
            kind="note" if media is None else "photo",
            raw_user_text=text_value,
            barcode_value=barcode,
            actor_account_id=account_id,
            client_operation_id=uuid.uuid7(),
            received_at=received_at or (datetime.now(UTC) + timedelta(seconds=media_counter)),
        )
        session.add(observation)
        await session.flush()
        if not legacy_only:
            session.add(
                ObservationNodeLink(
                    workspace_id=workspace_id,
                    observation_id=observation.id,
                    node_id=target.id,
                    role=role,
                    source_kind="capture",
                )
            )
        if media is not None:
            session.add(media)
            await session.flush()
            session.add(
                ObservationMedia(
                    workspace_id=workspace_id,
                    observation_id=observation.id,
                    media_asset_id=media.id,
                    role="original",
                    position=0,
                )
            )
        media_counter += 1
        return media

    # 50 varied items plus nested containers and special nodes.
    item_nodes: list[Node] = []
    for index in range(50):
        parent = (room, shelf, box, root)[index % 4]
        item = node(
            f"Item {index:02d}" if index % 7 else None,
            "item",
            parent_id=parent.id,
            version=1 + (index % 3),
            description=f"Description {index}" if index % 5 == 0 else None,
            record_state="ready" if index % 4 else "needs_review",
        )
        session.add(item)
        await session.flush()
        item_nodes.append(item)
        subtree.append(item)
        if index == 1:
            # Pre-existing projection newer than the incoming source version:
            # the upsert guard must keep it untouched.
            session.add(
                CatalogueDocument(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=item.id,
                    source_version=20,
                    kind_key="item",
                    title="Newer pre-existing projection",
                    review_state="ready",
                )
            )
        if index == 2:
            # Pre-existing older projection that the upsert replaces.
            session.add(
                CatalogueDocument(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=item.id,
                    source_version=1,
                    kind_key="item",
                    title="Older pre-existing projection",
                    review_state="ready",
                )
            )

        if index % 3 == 0:
            session.add(
                NodeFieldValue(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=item.id,
                    field_key="title",
                    value=f"Proposed title {index}",
                    source_kind="model",
                    review_state="accepted",
                    is_current=True,
                )
            )
        if index % 4 == 0:
            session.add(
                NodeFieldValue(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=item.id,
                    field_key="description",
                    value=f"Proposed description {index}",
                    source_kind="model",
                    review_state="edited",
                    is_current=True,
                )
            )
        if index % 6 == 0:
            session.add(
                NodeFieldValue(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=item.id,
                    field_key="title",
                    value="Rejected title",
                    source_kind="model",
                    review_state="rejected",
                    is_current=False,
                )
            )
        if index % 2 == 0:
            for key in ("material", "colour"):
                definition = definitions.get(key)
                if definition is not None:
                    session.add(
                        NodeAttributeValue(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            node_id=item.id,
                            attribute_definition_id=definition.id,
                            value=f"{key}-{index % 4}",
                            source_kind="model",
                            review_state="accepted",
                            is_current=True,
                        )
                    )
        if index % 5 == 1:
            definition = definitions.get("condition")
            if definition is not None:
                session.add(
                    NodeAttributeValue(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=item.id,
                        attribute_definition_id=definition.id,
                        value="rejected-condition",
                        source_kind="model",
                        review_state="rejected",
                        is_current=False,
                    )
                )
        if index % 3 != 2:
            chosen = categories[index % len(categories)]
            session.add(
                NodeTaxonValue(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=item.id,
                    taxon_id=chosen.id,
                    source_kind="model",
                    review_state="accepted",
                    is_current=True,
                )
            )
            if index % 6 == 0 and chosen.id != category_archived.id:
                session.add(
                    NodeTaxonValue(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=item.id,
                        taxon_id=category_archived.id,
                        source_kind="model",
                        review_state="accepted",
                        is_current=True,
                    )
                )
        if index % 2 == 1:
            session.add(
                NodeTag(
                    workspace_id=workspace_id,
                    node_id=item.id,
                    tag_id=tags[index % len(tags)].id,
                    source_kind="model",
                    review_state="accepted",
                )
            )
        if index % 2 == 0:
            await add_observation_media(
                item,
                text_value=f"Observed text {index}" if index % 4 == 0 else None,
                barcode=f"BAR-{index:03d}" if index % 4 == 2 else None,
                role="origin" if index % 8 == 0 else "later",
            )
        if index % 10 == 0:
            image = _media_asset(workspace_id)
            await add_observation_media(item, media=image, received_at=datetime.now(UTC))
            if index % 20 == 0:
                item.representative_media_id = image.id
        if index % 15 == 5:
            # Invalid representative: an available non-image asset, so the
            # fallback image search runs.
            pdf = _media_asset(workspace_id, mime_type="application/pdf")
            session.add(pdf)
            await session.flush()
            item.representative_media_id = pdf.id
        if index % 17 == 3:
            fallback_image = _media_asset(workspace_id)
            await add_observation_media(
                item,
                media=fallback_image,
                received_at=datetime.now(UTC) + timedelta(seconds=500 + index),
            )
            invalid_image = _media_asset(workspace_id, status="quarantined")
            session.add(invalid_image)
            await session.flush()
            item.representative_media_id = invalid_image.id
        if index == 11:
            await add_observation_media(
                item,
                text_value="Legacy unlinked observation",
                legacy_only=True,
            )

    # Crop-derived valid representative.
    crop_source = node("Crop source", "item", parent_id=box.id)
    session.add(crop_source)
    await session.flush()
    subtree.append(crop_source)
    source_image = _media_asset(workspace_id)
    await add_observation_media(crop_source, media=source_image)
    intent_payload = {
        "source_media_id": str(source_image.id),
        "rect": {"x": "0.1", "y": "0.1", "width": "0.5", "height": "0.5"},
        "coordinate_space": "normalized_orientation_v1",
    }
    from pandary.media.derivatives import parse_crop_intent

    intent = parse_crop_intent(intent_payload)
    derived_image = _media_asset(
        workspace_id,
        original_asset_id=source_image.id,
        derivation_key=intent.derivation_key,
        derivation=intent.derivation,
    )
    crop_event = NodeLineageEvent(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        operation_id=uuid.uuid7(),
        event_type="crop",
        actor_account_id=account_id,
        detail={"crop_intents": {str(crop_source.id): intent_payload}},
    )
    session.add(crop_event)
    session.add(derived_image)
    await session.flush()
    session.add_all(
        [
            NodeLineageMember(
                workspace_id=workspace_id,
                event_id=crop_event.id,
                node_id=crop_source.id,
                role="source",
                position=0,
            ),
            NodeLineageMember(
                workspace_id=workspace_id,
                event_id=crop_event.id,
                node_id=crop_source.id,
                role="result",
                position=0,
            ),
        ]
    )
    crop_source.representative_media_id = derived_image.id
    await session.flush()

    # Invalid derived representative: mismatched derivation falls back to a
    # linked image.
    bad_crop = node("Bad crop", "item", parent_id=box.id)
    session.add(bad_crop)
    await session.flush()
    subtree.append(bad_crop)
    bad_source_image = _media_asset(workspace_id)
    await add_observation_media(bad_crop, media=bad_source_image)
    bad_derived = _media_asset(
        workspace_id,
        original_asset_id=bad_source_image.id,
        derivation_key="crop_v1:pillow_orientation_crop_v1:other:0:0:1:1",
        derivation={"schema": "crop_v1"},
    )
    session.add(bad_derived)
    await session.flush()
    bad_crop.representative_media_id = bad_derived.id

    # Book node with work, edition, contributors and identifiers.
    book = node("Book node", "book", parent_id=room.id)
    session.add(book)
    await session.flush()
    subtree.append(book)
    work = BookWork(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        canonical_title="Canonical Work Title",
        description="Work description",
    )
    edition = BookEdition(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        work_id=work.id,
        title="Edition Title",
        subtitle="Edition Subtitle",
        publisher="Test Press",
        publication_date_text="1999",
        series="Series",
        series_volume="2",
        languages=["en"],
        subjects=["History", 7],
        cover_references=[],
        description="Edition description",
    )
    contributor = BookContributor(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        display_name="Jane Author",
    )
    session.add(work)
    session.add(contributor)
    await session.flush()
    session.add(edition)
    await session.flush()
    session.add(
        BookEditionContributor(
            workspace_id=workspace_id,
            edition_id=edition.id,
            contributor_id=contributor.id,
            role="author",
            position=0,
            credited_as="J. Author",
        )
    )
    session.add_all(
        [
            BookIdentifier(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                edition_id=edition.id,
                identifier_type="isbn",
                normalized_value="9780000000001",
                source_kind="user",
                review_state="accepted",
            ),
            BookIdentifier(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                work_id=work.id,
                identifier_type="oclc",
                normalized_value="12345",
                source_kind="model",
                review_state="accepted",
            ),
            BookIdentifier(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                edition_id=edition.id,
                identifier_type="isbn",
                normalized_value="rejected-id",
                source_kind="model",
                review_state="rejected",
            ),
        ]
    )
    session.add(
        NodeBookBinding(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=book.id,
            edition_id=edition.id,
            source_kind="model",
            review_state="accepted",
            is_current=True,
        )
    )

    # Document nodes: one matching digest, one mismatched, one archived.
    document_node = node("Document node", "document", parent_id=room.id)
    session.add(document_node)
    await session.flush()
    subtree.append(document_node)
    document_image = _media_asset(workspace_id)
    await add_observation_media(document_node, media=document_image)
    await session.flush()
    matching_manifest = await source_manifest_for_node(session, workspace_id, document_node.id)
    session.add(
        DocumentRevision(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=document_node.id,
            source_kind="user",
            created_by_account_id=account_id,
            review_state="edited",
            is_current=True,
            completeness="complete",
            source_digest=source_digest(matching_manifest),
            recipe="test-recipe",
            source_manifest=matching_manifest,
            pages=[{"html": "<p>doc</p>", "plain_text": "Document extracted text"}],
            metadata={},
            plain_text="Document extracted text",
        )
    )
    mismatched_document = node("Mismatched document", "document", parent_id=room.id)
    session.add(mismatched_document)
    await session.flush()
    subtree.append(mismatched_document)
    mismatch_image = _media_asset(workspace_id)
    await add_observation_media(mismatched_document, media=mismatch_image)
    session.add(
        DocumentRevision(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=mismatched_document.id,
            source_kind="user",
            created_by_account_id=account_id,
            review_state="edited",
            is_current=True,
            completeness="complete",
            source_digest="0" * 64,
            recipe="test-recipe",
            source_manifest=[{"page_id": "stale"}],
            pages=[{"html": "<p>stale</p>", "plain_text": "Stale text"}],
            metadata={},
            plain_text="Stale text",
        )
    )
    archived_node = node(
        "Archived document",
        "document",
        parent_id=room.id,
        archived_at=datetime.now(UTC),
        record_state="archived",
    )
    session.add(archived_node)
    await session.flush()
    subtree.append(archived_node)
    archived_image = _media_asset(workspace_id)
    await add_observation_media(archived_node, media=archived_image)
    session.add(
        DocumentRevision(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=archived_node.id,
            source_kind="user",
            created_by_account_id=account_id,
            review_state="edited",
            is_current=True,
            completeness="complete",
            source_digest="1" * 64,
            recipe="test-recipe",
            source_manifest=[{"page_id": "archived"}],
            pages=[{"html": "<p>archived</p>", "plain_text": "Archived text"}],
            metadata={},
            plain_text="Archived text",
        )
    )

    # Deleted node with a stale projection row that both paths must remove.
    deleted_node = node(
        "Deleted node",
        "item",
        parent_id=box.id,
        deleted_at=datetime.now(UTC),
    )
    session.add(deleted_node)
    await session.flush()
    subtree.append(deleted_node)
    session.add(
        CatalogueDocument(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            node_id=deleted_node.id,
            source_version=1,
            kind_key="item",
            title="Stale",
            review_state="ready",
        )
    )

    revision = EmbeddingModelRevision(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        stable_key="projection-batching",
        revision=1,
        model_identifier="mock-text",
        modality="text",
        dimensions=3,
        distance_metric="cosine",
        active_generation=1,
    )
    build = EmbeddingProjectionBuild(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        model_revision_id=revision.id,
        generation=2,
        operation="rebuild",
        status="building",
        expected_nodes=0,
        completed_nodes=0,
        failed_nodes=0,
        progress_known=True,
    )
    session.add_all([revision, build])
    await session.flush()
    for value in subtree:
        session.add(
            EmbeddingProjectionBuildNode(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                build_id=build.id,
                node_id=value.id,
                source_version=1,
                status="pending",
            )
        )
    await session.commit()
    return {
        "root_id": root.id,
        "node_ids": [value.id for value in subtree],
        "build_id": build.id,
    }


async def _subtree_versions(
    session: Any, workspace_id: uuid.UUID, root_id: uuid.UUID
) -> list[tuple[uuid.UUID, int]]:
    rows = (
        await session.execute(
            text(
                """
                WITH RECURSIVE subtree AS (
                    SELECT id, version
                    FROM nodes
                    WHERE workspace_id = :workspace_id AND id = :root_node_id
                    UNION ALL
                    SELECT child.id, child.version
                    FROM nodes AS child
                    JOIN subtree AS parent ON child.parent_id = parent.id
                    WHERE child.workspace_id = :workspace_id
                )
                SELECT id, version FROM subtree
                """
            ),
            {"workspace_id": workspace_id, "root_node_id": root_id},
        )
    ).all()
    return [(row[0], row[1]) for row in rows]


async def _document_snapshot(
    session: Any, workspace_id: uuid.UUID
) -> dict[uuid.UUID, tuple[object, ...]]:
    rows = (
        await session.scalars(
            select(CatalogueDocument).where(CatalogueDocument.workspace_id == workspace_id)
        )
    ).all()
    return {row.node_id: tuple(getattr(row, field) for field in _DOCUMENT_FIELDS) for row in rows}


async def _outbox_snapshot(session: Any, workspace_id: uuid.UUID) -> list[tuple[object, ...]]:
    rows = (
        await session.scalars(select(OutboxEvent).where(OutboxEvent.workspace_id == workspace_id))
    ).all()
    return sorted(
        (
            row.event_key,
            row.topic,
            row.aggregate_type,
            row.aggregate_id,
            row.payload,
            row.state,
            row.priority,
        )
        for row in rows
    )


async def _build_snapshot(session: Any, build_id: uuid.UUID) -> tuple[object, ...]:
    build = await session.get(EmbeddingProjectionBuild, build_id)
    assert build is not None
    targets = (
        await session.scalars(
            select(EmbeddingProjectionBuildNode).where(
                EmbeddingProjectionBuildNode.build_id == build_id
            )
        )
    ).all()
    return (
        build.status,
        build.expected_nodes,
        build.completed_nodes,
        build.failed_nodes,
        sorted((target.node_id, target.source_version, target.status) for target in targets),
    )


async def _run_old_per_node_subtree(
    session: Any, workspace_id: uuid.UUID, root_id: uuid.UUID
) -> None:
    for node_id, source_version in await _subtree_versions(session, workspace_id, root_id):
        await _LEGACY_PROJECTION.project_catalogue_node(
            session,
            workspace_id=workspace_id,
            node_id=node_id,
            source_version=source_version,
        )


@pytest.mark.asyncio
async def test_batched_projection_matches_per_node_projection(tmp_path: Path) -> None:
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
                    account_id = workspace.owner_account_id
                    seeded = await _seed_varied_subtree(
                        session,
                        workspace_id=workspace_id,
                        account_id=account_id,
                    )

                root_id = seeded["root_id"]
                build_id = seeded["build_id"]
                assert len(seeded["node_ids"]) >= 50

                # Old per-node loop in a rolled-back transaction.
                async with app.state.session_factory() as session:
                    await _run_old_per_node_subtree(session, workspace_id, root_id)
                    old_documents = await _document_snapshot(session, workspace_id)
                    old_outbox = await _outbox_snapshot(session, workspace_id)
                    old_build = await _build_snapshot(session, build_id)
                    await session.rollback()

                # Batched implementation in another rolled-back transaction.
                async with app.state.session_factory() as session:
                    versions = dict(await _subtree_versions(session, workspace_id, root_id))
                    await project_catalogue_nodes(
                        session,
                        workspace_id=workspace_id,
                        node_ids=list(versions),
                        source_versions=versions,
                    )
                    new_documents = await _document_snapshot(session, workspace_id)
                    new_outbox = await _outbox_snapshot(session, workspace_id)
                    new_build = await _build_snapshot(session, build_id)
                    await session.rollback()

                assert len(new_documents) >= 50
                assert new_documents == old_documents
                assert new_outbox == old_outbox
                assert new_outbox
                assert new_build == old_build

                # Small chunks across several transactions-in-one-call give the
                # same rows and schedules.
                async with app.state.session_factory() as session:
                    versions = dict(await _subtree_versions(session, workspace_id, root_id))
                    await project_catalogue_nodes(
                        session,
                        workspace_id=workspace_id,
                        node_ids=list(versions),
                        source_versions=versions,
                        chunk_size=7,
                    )
                    chunked_documents = await _document_snapshot(session, workspace_id)
                    chunked_outbox = await _outbox_snapshot(session, workspace_id)
                    chunked_build = await _build_snapshot(session, build_id)
                    await session.rollback()
                assert chunked_documents == old_documents
                assert chunked_outbox == old_outbox
                assert chunked_build == old_build
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_batched_projection_crosses_schedule_chunk_boundary(tmp_path: Path) -> None:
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
                    root = Node(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        kind_id=kind.id,
                        created_by_account_id=workspace.owner_account_id,
                        provisional_name="Large batch root",
                    )
                    session.add(root)
                    await session.flush()
                    children = [
                        Node(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            kind_id=kind.id,
                            created_by_account_id=workspace.owner_account_id,
                            parent_id=root.id,
                            provisional_name=f"Large batch item {index:03d}",
                        )
                        for index in range(504)
                    ]
                    session.add_all(children)
                    await session.flush()
                    revision = EmbeddingModelRevision(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="projection-batching-large",
                        revision=1,
                        model_identifier="mock-text",
                        modality="text",
                        dimensions=3,
                        distance_metric="cosine",
                        active_generation=1,
                    )
                    build = EmbeddingProjectionBuild(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        model_revision_id=revision.id,
                        generation=2,
                        operation="rebuild",
                        status="building",
                        expected_nodes=0,
                        completed_nodes=0,
                        failed_nodes=0,
                        progress_known=True,
                    )
                    session.add_all([revision, build])
                    await session.flush()
                    all_ids = [root.id] + [child.id for child in children]
                    session.add_all(
                        [
                            EmbeddingProjectionBuildNode(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                build_id=build.id,
                                node_id=node_id,
                                source_version=1,
                                status="pending",
                            )
                            for node_id in all_ids
                        ]
                    )
                    await session.commit()
                    root_id = root.id
                    build_id = build.id
                    assert len(all_ids) == 505

                async with app.state.session_factory() as session:
                    await _run_old_per_node_subtree(session, workspace_id, root_id)
                    old_documents = await _document_snapshot(session, workspace_id)
                    old_outbox = await _outbox_snapshot(session, workspace_id)
                    old_build = await _build_snapshot(session, build_id)
                    await session.rollback()

                async with app.state.session_factory() as session:
                    projected = await project_catalogue_subtree(
                        session,
                        workspace_id=workspace_id,
                        root_node_id=root_id,
                    )
                    new_documents = await _document_snapshot(session, workspace_id)
                    new_outbox = await _outbox_snapshot(session, workspace_id)
                    new_build = await _build_snapshot(session, build_id)
                    await session.rollback()

                assert projected == 505
                assert len(new_documents) == 505
                assert new_documents == old_documents
                assert len(new_outbox) == 1010
                assert new_outbox == old_outbox
                assert new_build == old_build
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_category_patch_reprojects_only_rendered_changes(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(_settings(tmp_path))
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, _workspace_id = await _bootstrap(client)

                async def create_category(key: str, name: str, sort_order: int) -> uuid.UUID:
                    category_id = uuid.uuid7()
                    response = await client.post(
                        "/api/v1/metadata/categories",
                        headers=headers,
                        json={
                            "id": str(category_id),
                            "stable_key": key,
                            "display_name": name,
                            "sort_order": sort_order,
                        },
                    )
                    assert response.status_code == 201, response.text
                    return category_id

                category_a = await create_category("cat-a", "Alpha", 5)
                category_b = await create_category("cat-b", "Beta", 1)
                parent_category = await create_category("cat-parent", "Parent", 0)
                node_id = uuid.uuid7()
                created = await client.post(
                    "/api/v1/nodes",
                    headers=headers,
                    json={
                        "id": str(node_id),
                        "operation_id": str(uuid.uuid7()),
                        "kind_key": "item",
                        "provisional_name": "Patched widget",
                    },
                )
                assert created.status_code == 201, created.text
                added_a = await client.put(
                    f"/api/v1/nodes/{node_id}/taxons/{category_a}",
                    headers=headers,
                    json={"expected_version": 1},
                )
                assert added_a.status_code == 200, added_a.text
                added_b = await client.put(
                    f"/api/v1/nodes/{node_id}/taxons/{category_b}",
                    headers=headers,
                    json={"expected_version": added_a.json()["version"]},
                )
                assert added_b.status_code == 200, added_b.text

                async def state() -> tuple[int, int, tuple[object, ...], int]:
                    async with app.state.session_factory() as session:
                        node = await session.get(Node, node_id)
                        document = await session.scalar(
                            select(CatalogueDocument).where(CatalogueDocument.node_id == node_id)
                        )
                        assert node is not None and document is not None
                        relabel_events = await session.scalar(
                            select(func.count())
                            .select_from(ChangeEvent)
                            .where(
                                ChangeEvent.entity_id == node_id,
                                ChangeEvent.operation == "category_labels_updated",
                            )
                        )
                        return (
                            node.version,
                            document.source_version,
                            tuple(
                                (entry["full_path"], entry["id"])
                                for entry in document.taxonomy_paths
                            ),
                            int(relabel_events or 0),
                        )

                before = await state()
                node_version, doc_version, paths, relabels = before
                assert [path for path, _ in paths] == [["Beta"], ["Alpha"]]
                assert node_version == doc_version

                # A patch that changes no rendered field performs no reprojection.
                same_name = await client.patch(
                    f"/api/v1/metadata/categories/{category_a}",
                    headers=headers,
                    json={"expected_revision": 1, "display_name": "Alpha"},
                )
                assert same_name.status_code == 200, same_name.text
                assert await state() == before

                same_order = await client.patch(
                    f"/api/v1/metadata/categories/{category_a}",
                    headers=headers,
                    json={"expected_revision": 2, "sort_order": 5},
                )
                assert same_order.status_code == 200, same_order.text
                assert await state() == before

                # Sort order is rendered in taxonomy_paths order.
                reordered = await client.patch(
                    f"/api/v1/metadata/categories/{category_b}",
                    headers=headers,
                    json={"expected_revision": 1, "sort_order": 9},
                )
                assert reordered.status_code == 200, reordered.text
                after_sort = await state()
                assert after_sort[0] == node_version + 1
                assert after_sort[1] == node_version + 1
                assert [path for path, _ in after_sort[2]] == [["Alpha"], ["Beta"]]
                assert after_sort[3] == relabels + 1

                # A rename updates the rendered path.
                renamed = await client.patch(
                    f"/api/v1/metadata/categories/{category_a}",
                    headers=headers,
                    json={"expected_revision": 3, "display_name": "Alpha renamed"},
                )
                assert renamed.status_code == 200, renamed.text
                after_rename = await state()
                assert after_rename[0] == after_sort[0] + 1
                assert after_rename[1] == after_sort[1] + 1
                assert [path for path, _ in after_rename[2]] == [["Alpha renamed"], ["Beta"]]
                assert after_rename[3] == after_sort[3] + 1

                # A parent move changes every descendant path.
                moved = await client.patch(
                    f"/api/v1/metadata/categories/{category_a}",
                    headers=headers,
                    json={"expected_revision": 4, "parent_id": str(parent_category)},
                )
                assert moved.status_code == 200, moved.text
                after_move = await state()
                assert after_move[0] == after_rename[0] + 1
                assert [path for path, _ in after_move[2]] == [
                    ["Parent", "Alpha renamed"],
                    ["Beta"],
                ]
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_subtree_reprojection_query_counts(tmp_path: Path) -> None:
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
                    account_id = workspace.owner_account_id
                    kinds = {
                        kind.stable_key: kind
                        for kind in (
                            await session.scalars(
                                select(NodeKind).where(NodeKind.workspace_id == workspace_id)
                            )
                        ).all()
                    }
                    root = Node(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        kind_id=kinds["place"].id,
                        created_by_account_id=account_id,
                        provisional_name="Query count root",
                    )
                    session.add(root)
                    await session.flush()
                    for index in range(199):
                        session.add(
                            Node(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                kind_id=kinds["item"].id,
                                created_by_account_id=account_id,
                                parent_id=root.id,
                                provisional_name=f"Query item {index:03d}",
                            )
                        )
                    await session.commit()
                    root_id = root.id

                statements: list[str] = []

                def count_statement(*args: Any, **kwargs: Any) -> None:
                    statements.append(str(args[2]))

                engine = app.state.db_engine.sync_engine
                from sqlalchemy import event

                event.listen(engine, "before_cursor_execute", count_statement)
                try:
                    # Per-node loop as the single-node caller sees it.
                    async with app.state.session_factory() as session:
                        statements.clear()
                        await _run_old_per_node_subtree(session, workspace_id, root_id)
                        per_node_count = len(statements)
                        await session.rollback()
                    # Batched subtree call.
                    async with app.state.session_factory() as session:
                        statements.clear()
                        projected = await project_catalogue_subtree(
                            session,
                            workspace_id=workspace_id,
                            root_node_id=root_id,
                        )
                        batched_count = len(statements)
                        await session.rollback()
                finally:
                    event.remove(engine, "before_cursor_execute", count_statement)
                assert projected == 200
                assert batched_count < 80
                assert batched_count * 10 < per_node_count
                print(
                    f"subtree reprojection of 200 nodes: per-node loop "
                    f"{per_node_count} statements, batched {batched_count} statements"
                )
    finally:
        await _truncate()
