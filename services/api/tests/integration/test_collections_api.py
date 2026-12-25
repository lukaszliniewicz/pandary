import base64
import os
import uuid
from datetime import datetime
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

import pandary.api.catalogue as catalogue_api
from pandary.config import Settings
from pandary.db.models import (
    AuditEvent,
    CatalogueDocument,
    ChangeEvent,
    Collection,
    Embedding,
    EmbeddingModelRevision,
    MediaAsset,
    Node,
    NodeCollectionMembership,
    OutboxEvent,
    Workspace,
)
from pandary.domain.projection import project_catalogue_node
from pandary.main import create_app
from pandary.search.embeddings import CatalogueCandidateFilters, semantic_node_ranks

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


async def _bootstrap(client: httpx.AsyncClient) -> tuple[str, uuid.UUID]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "collections-owner@example.test",
            "password": "a long collections owner password",
            "workspace_name": "Collections acceptance",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return body["csrf_token"], uuid.UUID(body["workspace"]["id"])


async def _create_node(client: httpx.AsyncClient, csrf: str) -> dict[str, object]:
    response = await client.post(
        "/api/v1/nodes",
        headers={"X-CSRF-Token": csrf},
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": "item",
            "provisional_name": "Collection acceptance node",
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_collection_lifecycle_membership_is_revisioned_and_node_core_stable(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("collections-acceptance-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                csrf, workspace_id = await _bootstrap(client)
                headers = {"X-CSRF-Token": csrf}
                node = await _create_node(client, csrf)
                node_id = uuid.UUID(str(node["id"]))
                original_version = node["version"]
                original_updated_at = node["updated_at"]

                first_id = uuid.uuid7()
                first_operation = uuid.uuid7()
                first = await client.post(
                    "/api/v1/collections",
                    headers=headers,
                    json={
                        "id": str(first_id),
                        "operation_id": str(first_operation),
                        "display_name": "  Workshop tools  ",
                    },
                )
                assert first.status_code == 201, first.text
                assert first.json()["display_name"] == "Workshop tools"
                assert first.json()["normalized_name"] == "workshop tools"
                assert first.json()["member_count"] == 0

                second_id = uuid.uuid7()
                second = await client.post(
                    "/api/v1/collections",
                    headers=headers,
                    json={
                        "id": str(second_id),
                        "operation_id": str(uuid.uuid7()),
                        "display_name": "Projects",
                    },
                )
                assert second.status_code == 201, second.text
                duplicate = await client.post(
                    "/api/v1/collections",
                    headers=headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "operation_id": str(uuid.uuid7()),
                        "display_name": " workshop   TOOLS ",
                    },
                )
                assert duplicate.status_code == 409, duplicate.text

                membership_operation = uuid.uuid7()
                membership = await client.put(
                    f"/api/v1/nodes/{node_id}/collections",
                    headers=headers,
                    json={
                        "operation_id": str(membership_operation),
                        "expected_membership_version": 1,
                        # Duplicate IDs are canonicalized as a desired set.
                        "collection_ids": [str(first_id), str(first_id)],
                    },
                )
                assert membership.status_code == 200, membership.text
                assert membership.json()["collection_membership_version"] == 2
                assert {row["id"] for row in membership.json()["collections"]} == {str(first_id)}
                listed = await client.get("/api/v1/collections")
                assert listed.status_code == 200, listed.text
                assert (
                    next(row for row in listed.json() if row["id"] == str(first_id))["member_count"]
                    == 1
                )
                replay = await client.put(
                    f"/api/v1/nodes/{node_id}/collections",
                    headers=headers,
                    json={
                        "operation_id": str(membership_operation),
                        "expected_membership_version": 1,
                        "collection_ids": [str(first_id)],
                    },
                )
                assert replay.status_code == 200, replay.text
                assert replay.json() == membership.json()
                mismatched_replay = await client.put(
                    f"/api/v1/nodes/{node_id}/collections",
                    headers=headers,
                    json={
                        "operation_id": str(membership_operation),
                        "expected_membership_version": 1,
                        "collection_ids": [str(second_id)],
                    },
                )
                assert mismatched_replay.status_code == 409, mismatched_replay.text

                detail = await client.get(f"/api/v1/nodes/{node_id}")
                assert detail.status_code == 200, detail.text
                assert detail.json()["version"] == original_version
                assert detail.json()["updated_at"] == original_updated_at
                assert detail.json()["collection_membership_version"] == 2
                assert {row["id"] for row in detail.json()["collections"]} == {str(first_id)}
                async with app.state.session_factory() as session:
                    baseline_projection_ids = set(
                        await session.scalars(
                            select(CatalogueDocument.id).where(
                                CatalogueDocument.workspace_id == workspace_id,
                                CatalogueDocument.node_id == node_id,
                            )
                        )
                    )
                    baseline_embedding_ids = set(
                        await session.scalars(
                            select(Embedding.id).where(
                                Embedding.workspace_id == workspace_id,
                                Embedding.node_id == node_id,
                            )
                        )
                    )
                    baseline_projection_events = await session.scalar(
                        select(func.count(OutboxEvent.id)).where(
                            OutboxEvent.workspace_id == workspace_id,
                            OutboxEvent.aggregate_type == "node",
                            OutboxEvent.aggregate_id == node_id,
                            OutboxEvent.topic == "catalogue.project",
                        )
                    )

                archive_operation = uuid.uuid7()
                archived = await client.post(
                    f"/api/v1/collections/{first_id}/archive",
                    headers=headers,
                    json={
                        "operation_id": str(archive_operation),
                        "expected_revision": 1,
                    },
                )
                assert archived.status_code == 200, archived.text
                assert archived.json()["archived_at"] is not None
                assert archived.json()["member_count"] == 1
                retained_detail = await client.get(f"/api/v1/nodes/{node_id}")
                assert retained_detail.status_code == 200, retained_detail.text
                retained = next(
                    row
                    for row in retained_detail.json()["collections"]
                    if row["id"] == str(first_id)
                )
                assert retained["archived_at"] is not None
                assert retained_detail.json()["version"] == original_version
                assert retained_detail.json()["updated_at"] == original_updated_at
                assert retained_detail.json()["collection_membership_version"] == 3
                rejected_archived = await client.put(
                    f"/api/v1/nodes/{node_id}/collections",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_membership_version": 3,
                        "collection_ids": [str(first_id)],
                    },
                )
                assert rejected_archived.status_code == 422, rejected_archived.text
                replaced = await client.put(
                    f"/api/v1/nodes/{node_id}/collections",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_membership_version": 3,
                        "collection_ids": [str(second_id)],
                    },
                )
                assert replaced.status_code == 200, replaced.text
                assert replaced.json()["collection_membership_version"] == 4
                edited_detail = await client.get(f"/api/v1/nodes/{node_id}")
                assert edited_detail.status_code == 200, edited_detail.text
                edited_collections = {row["id"]: row for row in edited_detail.json()["collections"]}
                assert edited_collections[str(first_id)]["archived_at"] is not None
                assert edited_collections[str(second_id)]["archived_at"] is None

                restore_operation = uuid.uuid7()
                restored = await client.post(
                    f"/api/v1/collections/{first_id}/restore",
                    headers=headers,
                    json={
                        "operation_id": str(restore_operation),
                        "expected_revision": 2,
                    },
                )
                assert restored.status_code == 200, restored.text
                assert restored.json()["archived_at"] is None
                assert restored.json()["member_count"] == 1
                restored_detail = await client.get(f"/api/v1/nodes/{node_id}")
                assert restored_detail.status_code == 200, restored_detail.text
                assert restored_detail.json()["version"] == original_version
                assert restored_detail.json()["updated_at"] == original_updated_at
                assert restored_detail.json()["collection_membership_version"] == 5
                restored_collections = {
                    row["id"]: row for row in restored_detail.json()["collections"]
                }
                assert restored_collections[str(first_id)]["archived_at"] is None
                assert restored_collections[str(second_id)]["archived_at"] is None
                stale = await client.put(
                    f"/api/v1/nodes/{node_id}/collections",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_membership_version": 2,
                        "collection_ids": [],
                    },
                )
                assert stale.status_code == 409, stale.text

                member = await client.post(
                    "/api/v1/identity/members",
                    headers=headers,
                    json={
                        "email": "collections-member@example.test",
                        "temporary_password": "a long collections member password",
                        "role": "member",
                        "must_change_password": False,
                    },
                )
                assert member.status_code == 201, member.text
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as member_client:
                    member_login = await member_client.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "collections-member@example.test",
                            "password": "a long collections member password",
                            "client_kind": "web",
                        },
                    )
                    assert member_login.status_code == 200, member_login.text
                    member_collection = await member_client.post(
                        "/api/v1/collections",
                        headers={"X-CSRF-Token": member_login.json()["csrf_token"]},
                        json={
                            "operation_id": str(uuid.uuid7()),
                            "display_name": "Member-managed collection",
                        },
                    )
                    assert member_collection.status_code == 201, member_collection.text

                async with app.state.session_factory() as session:
                    memberships = list(
                        await session.scalars(
                            select(NodeCollectionMembership).where(
                                NodeCollectionMembership.workspace_id == workspace_id,
                                NodeCollectionMembership.node_id == node_id,
                            )
                        )
                    )
                    assert {membership.collection_id for membership in memberships} == {
                        first_id,
                        second_id,
                    }
                    persisted_node = await session.scalar(
                        select(Node).where(Node.workspace_id == workspace_id, Node.id == node_id)
                    )
                    assert persisted_node is not None
                    assert persisted_node.version == original_version
                    assert persisted_node.updated_at == datetime.fromisoformat(
                        str(original_updated_at).replace("Z", "+00:00")
                    )
                    assert persisted_node.collection_membership_version == 5
                    assert (
                        set(
                            await session.scalars(
                                select(CatalogueDocument.id).where(
                                    CatalogueDocument.workspace_id == workspace_id,
                                    CatalogueDocument.node_id == node_id,
                                )
                            )
                        )
                        == baseline_projection_ids
                    )
                    assert (
                        set(
                            await session.scalars(
                                select(Embedding.id).where(
                                    Embedding.workspace_id == workspace_id,
                                    Embedding.node_id == node_id,
                                )
                            )
                        )
                        == baseline_embedding_ids
                    )
                    assert (
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == workspace_id,
                                OutboxEvent.aggregate_type == "node",
                                OutboxEvent.aggregate_id == node_id,
                                OutboxEvent.topic == "catalogue.project",
                            )
                        )
                        == baseline_projection_events
                    )
                    audit = await session.scalar(
                        select(AuditEvent).where(
                            AuditEvent.workspace_id == workspace_id,
                            AuditEvent.action == "node.collection_membership_replaced",
                            AuditEvent.subject_id == node_id,
                        )
                    )
                    assert audit is not None
                    assert audit.detail["collection_membership_version"] == 2
                    membership_audits = list(
                        await session.scalars(
                            select(AuditEvent)
                            .where(
                                AuditEvent.workspace_id == workspace_id,
                                AuditEvent.action == "node.collection_membership_replaced",
                                AuditEvent.subject_id == node_id,
                            )
                            .order_by(AuditEvent.occurred_at, AuditEvent.id)
                        )
                    )
                    assert len(membership_audits) == 2
                    retained_audit = membership_audits[-1]
                    assert retained_audit.detail["before_active_collection_ids"] == []
                    assert retained_audit.detail["after_active_collection_ids"] == [str(second_id)]
                    assert retained_audit.detail["retained_archived_collection_ids"] == [
                        str(first_id)
                    ]
                    collection_events = list(
                        await session.scalars(
                            select(ChangeEvent)
                            .where(
                                ChangeEvent.workspace_id == workspace_id,
                                ChangeEvent.entity_type == "collection",
                                ChangeEvent.entity_id == first_id,
                            )
                            .order_by(ChangeEvent.sequence)
                        )
                    )
                    assert [
                        (event.operation, event.entity_version) for event in collection_events
                    ] == [
                        ("created", 1),
                        ("archived", 2),
                        ("restored", 3),
                    ]
                    membership_events = list(
                        await session.scalars(
                            select(ChangeEvent)
                            .where(
                                ChangeEvent.workspace_id == workspace_id,
                                ChangeEvent.entity_type == "node_collection_membership",
                                ChangeEvent.entity_id == node_id,
                            )
                            .order_by(ChangeEvent.sequence)
                        )
                    )
                    assert [event.entity_version for event in membership_events] == [2, 3, 4, 5]
                    assert [event.operation for event in membership_events] == [
                        "replaced",
                        "collection_archived",
                        "replaced",
                        "collection_restored",
                    ]
                    assert membership_events[1].operation_id == archive_operation
                    assert membership_events[1].changed_fields["active"] is False
                    assert membership_events[3].operation_id == restore_operation
                    assert membership_events[3].changed_fields["active"] is True
                    assert not any(
                        event.entity_type == "node"
                        and event.operation_id
                        in {
                            membership_operation,
                            archive_operation,
                            restore_operation,
                        }
                        for event in await session.scalars(
                            select(ChangeEvent).where(
                                ChangeEvent.workspace_id == workspace_id,
                                ChangeEvent.entity_id == node_id,
                            )
                        )
                    )
                    assert (
                        await session.scalar(select(Collection.id).where(Collection.id == first_id))
                        == first_id
                    )
                    owner_account_id = await session.scalar(
                        select(Workspace.owner_account_id).where(Workspace.id == workspace_id)
                    )
                    assert owner_account_id is not None
                    foreign_workspace_id = uuid.uuid7()
                    session.add(
                        Workspace(
                            id=foreign_workspace_id,
                            owner_account_id=owner_account_id,
                            name="Foreign collections workspace",
                            slug=f"foreign-collections-{foreign_workspace_id.hex[:12]}",
                        )
                    )
                    await session.flush()
                    session.add(
                        NodeCollectionMembership(
                            workspace_id=foreign_workspace_id,
                            node_id=node_id,
                            collection_id=first_id,
                        )
                    )
                    with pytest.raises(IntegrityError):
                        await session.flush()
                    await session.rollback()
                change_feed = await client.get("/api/v1/sync/changes")
                assert change_feed.status_code == 200, change_feed.text
                feed_types = {change["entity_type"] for change in change_feed.json()["changes"]}
                assert {"collection", "node_collection_membership"} <= feed_types
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_collection_filter_applies_to_lexical_hybrid_and_image_candidates(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Collection membership is an eligibility filter, not catalogue projection data."""

    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("collections-search-acceptance-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                csrf, workspace_id = await _bootstrap(client)
                headers = {"X-CSRF-Token": csrf}
                first = await _create_node(client, csrf)
                second = await _create_node(client, csrf)
                first_id = uuid.UUID(str(first["id"]))
                second_id = uuid.UUID(str(second["id"]))
                collection_id = uuid.uuid7()
                created = await client.post(
                    "/api/v1/collections",
                    headers=headers,
                    json={
                        "id": str(collection_id),
                        "operation_id": str(uuid.uuid7()),
                        "display_name": "Search acceptance",
                    },
                )
                assert created.status_code == 201, created.text
                assigned = await client.put(
                    f"/api/v1/nodes/{first_id}/collections",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_membership_version": 1,
                        "collection_ids": [str(collection_id)],
                    },
                )
                assert assigned.status_code == 200, assigned.text

                async with app.state.session_factory() as session:
                    first_node = await session.scalar(
                        select(Node).where(Node.workspace_id == workspace_id, Node.id == first_id)
                    )
                    second_node = await session.scalar(
                        select(Node).where(Node.workspace_id == workspace_id, Node.id == second_id)
                    )
                    assert first_node is not None and second_node is not None
                    media_by_node: dict[uuid.UUID, uuid.UUID] = {}
                    for node, marker in ((first_node, "a"), (second_node, "b")):
                        media_id = uuid.uuid7()
                        media_by_node[node.id] = media_id
                        session.add(
                            MediaAsset(
                                id=media_id,
                                workspace_id=workspace_id,
                                sha256=marker * 64,
                                storage_key=f"test/{marker}.jpg",
                                mime_type="image/jpeg",
                                byte_size=1,
                                status="available",
                            )
                        )
                        node.representative_media_id = media_id
                    await session.flush()
                    await project_catalogue_node(
                        session,
                        workspace_id=workspace_id,
                        node_id=first_id,
                        source_version=first_node.version,
                    )
                    await project_catalogue_node(
                        session,
                        workspace_id=workspace_id,
                        node_id=second_id,
                        source_version=second_node.version,
                    )
                    revision = EmbeddingModelRevision(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="collections-search",
                        revision=1,
                        model_identifier="test-collections-search",
                        modality="multimodal",
                        dimensions=2,
                        normalized=True,
                        distance_metric="l2",
                        active_generation=1,
                    )
                    session.add(revision)
                    await session.flush()
                    session.add_all(
                        [
                            Embedding(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                model_revision_id=revision.id,
                                node_id=first_id,
                                source_checksum="1" * 64,
                                vector=[0.0, 0.0],
                                index_generation=1,
                                is_active=True,
                            ),
                            Embedding(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=second_id,
                                model_revision_id=revision.id,
                                source_checksum="2" * 64,
                                vector=[1.0, 1.0],
                                index_generation=1,
                                is_active=True,
                            ),
                            Embedding(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                media_asset_id=media_by_node[first_id],
                                model_revision_id=revision.id,
                                source_checksum="3" * 64,
                                vector=[0.0, 0.0],
                                index_generation=1,
                                is_active=True,
                            ),
                            Embedding(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                media_asset_id=media_by_node[second_id],
                                model_revision_id=revision.id,
                                source_checksum="4" * 64,
                                vector=[1.0, 1.0],
                                index_generation=1,
                                is_active=True,
                            ),
                        ]
                    )
                    await session.commit()

                lexical = await client.get(
                    "/api/v1/catalogue",
                    params={
                        "q": "Collection acceptance node",
                        "collection_id": str(collection_id),
                    },
                )
                assert lexical.status_code == 200, lexical.text
                assert [result["id"] for result in lexical.json()["results"]] == [str(first_id)]

                async def fake_embed(*args: object, **kwargs: object) -> list[float]:
                    return [0.0, 0.0]

                monkeypatch.setattr(catalogue_api, "embed_with_revision", fake_embed)
                hybrid = await client.get(
                    "/api/v1/catalogue",
                    params={
                        "q": "Collection acceptance node",
                        "search_mode": "hybrid",
                        "semantic_sources": "description",
                        "collection_id": str(collection_id),
                    },
                )
                assert hybrid.status_code == 200, hybrid.text
                assert [result["id"] for result in hybrid.json()["results"]] == [str(first_id)]

                image = await client.post(
                    "/api/v1/catalogue/image-search",
                    headers=headers,
                    json={
                        "media_type": "image/jpeg",
                        "base64_data": base64.b64encode(b"collection-filter-image").decode(),
                        "collection_id": str(collection_id),
                    },
                )
                assert image.status_code == 200, image.text
                assert [result["id"] for result in image.json()["results"]] == [str(first_id)]

                archived = await client.post(
                    f"/api/v1/collections/{collection_id}/archive",
                    headers=headers,
                    json={"operation_id": str(uuid.uuid7()), "expected_revision": 1},
                )
                assert archived.status_code == 200, archived.text
                hidden = await client.get(
                    "/api/v1/catalogue",
                    params={"collection_id": str(collection_id)},
                )
                assert hidden.status_code == 200, hidden.text
                assert hidden.json()["results"] == []

                restored = await client.post(
                    f"/api/v1/collections/{collection_id}/restore",
                    headers=headers,
                    json={"operation_id": str(uuid.uuid7()), "expected_revision": 2},
                )
                assert restored.status_code == 200, restored.text
                visible_again = await client.get(
                    "/api/v1/catalogue",
                    params={"collection_id": str(collection_id)},
                )
                assert visible_again.status_code == 200, visible_again.text
                assert [result["id"] for result in visible_again.json()["results"]] == [
                    str(first_id)
                ]

                async with app.state.session_factory() as session:
                    owner_account_id = await session.scalar(
                        select(Workspace.owner_account_id).where(Workspace.id == workspace_id)
                    )
                    assert owner_account_id is not None
                    foreign_workspace_id = uuid.uuid7()
                    foreign_collection_id = uuid.uuid7()
                    session.add(
                        Workspace(
                            id=foreign_workspace_id,
                            owner_account_id=owner_account_id,
                            name="Foreign collection search workspace",
                            slug=f"foreign-collection-search-{foreign_workspace_id.hex[:12]}",
                        )
                    )
                    await session.flush()
                    session.add(
                        Collection(
                            id=foreign_collection_id,
                            workspace_id=foreign_workspace_id,
                            display_name="Foreign search collection",
                            normalized_name="foreign search collection",
                            revision=1,
                        )
                    )
                    await session.commit()
                foreign_filter = await client.get(
                    "/api/v1/catalogue",
                    params={"collection_id": str(foreign_collection_id)},
                )
                assert foreign_filter.status_code == 200, foreign_filter.text
                assert foreign_filter.json()["results"] == []

                async with app.state.session_factory() as session:
                    revision = await session.scalar(
                        select(EmbeddingModelRevision).where(
                            EmbeddingModelRevision.workspace_id == workspace_id,
                            EmbeddingModelRevision.stable_key == "collections-search",
                        )
                    )
                    assert revision is not None
                    semantic = await semantic_node_ranks(
                        session,
                        revision=revision,
                        vector=[0.0, 0.0],
                        filters=CatalogueCandidateFilters(collection_id=collection_id),
                    )
                    assert [result.node_id for result in semantic] == [first_id]
    finally:
        await _truncate()
