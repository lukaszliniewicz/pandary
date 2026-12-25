import asyncio
import os
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

import pandary.api.metadata as metadata_api
from pandary.config import Settings
from pandary.db.models import (
    AuditEvent,
    CatalogueDocument,
    ChangeEvent,
    Embedding,
    EmbeddingModelRevision,
    NodeTaxonValue,
    Taxon,
)
from pandary.domain import taxonomy as taxonomy_domain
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


async def _create_node(
    client: httpx.AsyncClient,
    csrf: str,
    *,
    name: str,
) -> dict[str, object]:
    response = await client.post(
        "/api/v1/nodes",
        headers={"X-CSRF-Token": csrf},
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": "item",
            "provisional_name": name,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _bootstrap(
    client: httpx.AsyncClient,
    *,
    email: str,
    password: str,
) -> tuple[str, str]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": email,
            "password": password,
            "workspace_name": "Category acceptance",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return body["csrf_token"], body["workspace"]["id"]


@pytest.mark.asyncio
async def test_category_lifecycle_and_direct_assignment_race_serializes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Lifecycle and assignment serialize at the shared category-tree lock."""

    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("category-governance-race-secret"),
        )
    )
    original_lock = metadata_api.lock_category_tree
    lock_attempts = 0
    first_lock_attempted = asyncio.Event()
    both_attempted = asyncio.Event()

    async def synchronized_lock(session: object, workspace_id: uuid.UUID) -> None:
        nonlocal lock_attempts
        lock_attempts += 1
        first_lock_attempted.set()
        if lock_attempts >= 2:
            both_attempted.set()
        await asyncio.wait_for(both_attempted.wait(), timeout=5)
        await original_lock(session, workspace_id)  # type: ignore[arg-type]

    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with (
                httpx.AsyncClient(transport=transport, base_url="http://test") as owner,
                httpx.AsyncClient(transport=transport, base_url="http://test") as second_session,
            ):
                password = "a long category race password"
                csrf, _ = await _bootstrap(
                    owner,
                    email="category-race@example.test",
                    password=password,
                )
                login = await second_session.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "category-race@example.test",
                        "password": password,
                        "client_kind": "web",
                    },
                )
                assert login.status_code == 200, login.text
                second_csrf = login.json()["csrf_token"]

                categories = await owner.get(
                    "/api/v1/metadata/categories",
                    params={"include_legacy": False},
                )
                assert categories.status_code == 200, categories.text
                root = next(
                    category for category in categories.json() if category["stable_key"] == "tools"
                )
                category_id = uuid.uuid7()
                created = await owner.post(
                    "/api/v1/metadata/categories",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "id": str(category_id),
                        "parent_id": root["id"],
                        "stable_key": "race-category",
                        "display_name": "Race category",
                    },
                )
                assert created.status_code == 201, created.text
                item = await _create_node(owner, csrf, name="Race assignment item")
                item_id = uuid.UUID(str(item["id"]))
                archive_operation_id = uuid.uuid7()

                monkeypatch.setattr(metadata_api, "lock_category_tree", synchronized_lock)
                monkeypatch.setattr(taxonomy_domain, "lock_category_tree", synchronized_lock)
                archive_task = asyncio.create_task(
                    second_session.post(
                        f"/api/v1/metadata/categories/{category_id}/archive",
                        headers={
                            "X-CSRF-Token": second_csrf,
                            "Idempotency-Key": str(archive_operation_id),
                        },
                        json={"expected_revision": 1},
                    )
                )
                await asyncio.wait_for(first_lock_attempted.wait(), timeout=5)
                assignment_task = asyncio.create_task(
                    owner.put(
                        f"/api/v1/nodes/{item_id}/taxons/{category_id}",
                        headers={"X-CSRF-Token": csrf},
                        json={"expected_version": 1},
                    )
                )
                assignment_response, archive_response = await asyncio.wait_for(
                    asyncio.gather(assignment_task, archive_task),
                    timeout=5,
                )

                assert lock_attempts == 2
                assert archive_response.status_code == 200, archive_response.text
                assert assignment_response.status_code in {200, 422}, assignment_response.text
                assert assignment_response.status_code < 500
                assert archive_response.status_code < 500
                assert "40P01" not in assignment_response.text
                assert "40P01" not in archive_response.text

                async with app.state.session_factory() as session:
                    current_assignment = await session.scalar(
                        select(NodeTaxonValue).where(
                            NodeTaxonValue.node_id == item_id,
                            NodeTaxonValue.taxon_id == category_id,
                            NodeTaxonValue.is_current.is_(True),
                        )
                    )
                    if assignment_response.status_code == 200:
                        assert current_assignment is not None
                    else:
                        assert current_assignment is None
                    archived_category = await session.get(Taxon, category_id)
                    assert archived_category is not None
                    assert archived_category.archive_operation_id == archive_operation_id
                    archive_audit = await session.scalar(
                        select(AuditEvent).where(
                            AuditEvent.workspace_id == archived_category.workspace_id,
                            AuditEvent.subject_id == category_id,
                            AuditEvent.action == "category.archived",
                        )
                    )
                    assert archive_audit is not None
                    assert archive_audit.operation_id == archive_operation_id
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_category_descendant_filter_and_renamed_path_are_lexical(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("category-governance-search-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                csrf, workspace_id = await _bootstrap(
                    client,
                    email="category-search@example.test",
                    password="a long category search password",
                )
                headers = {"X-CSRF-Token": csrf}
                categories = await client.get(
                    "/api/v1/metadata/categories",
                    params={"include_legacy": False},
                )
                assert categories.status_code == 200, categories.text
                tools = next(
                    category for category in categories.json() if category["stable_key"] == "tools"
                )
                child_id = uuid.uuid7()
                child = await client.post(
                    "/api/v1/metadata/categories",
                    headers=headers,
                    json={
                        "id": str(child_id),
                        "parent_id": tools["id"],
                        "stable_key": "kitchen-tools",
                        "display_name": "Kitchen hardware",
                    },
                )
                assert child.status_code == 201, child.text
                assert child.json()["full_path"] == ["Tools", "Kitchen hardware"]

                item = await _create_node(client, csrf, name="Blue enamel mug")
                item_id = uuid.UUID(str(item["id"]))
                assigned = await client.put(
                    f"/api/v1/nodes/{item_id}/taxons/{child_id}",
                    headers=headers,
                    json={"expected_version": 1},
                )
                assert assigned.status_code == 200, assigned.text
                discarded = await _create_node(client, csrf, name="Chipped enamel mug")
                discarded_id = uuid.UUID(str(discarded["id"]))
                discarded_assigned = await client.put(
                    f"/api/v1/nodes/{discarded_id}/taxons/{child_id}",
                    headers=headers,
                    json={"expected_version": 1},
                )
                assert discarded_assigned.status_code == 200, discarded_assigned.text
                discard_operation = uuid.uuid7()
                tombstoned = await client.post(
                    f"/api/v1/nodes/{discarded_id}/tombstone",
                    headers={**headers, "Idempotency-Key": str(discard_operation)},
                    params={"expected_version": 2, "operation_id": str(discard_operation)},
                )
                assert tombstoned.status_code == 200, tombstoned.text

                parent_filter = await client.get(
                    "/api/v1/catalogue",
                    params={"q": "Blue enamel mug", "category_id": tools["id"]},
                )
                assert parent_filter.status_code == 200, parent_filter.text
                assert item_id in {
                    uuid.UUID(result["id"]) for result in parent_filter.json()["results"]
                }

                old_path_search = await client.get(
                    "/api/v1/catalogue",
                    params={"q": "Kitchen hardware"},
                )
                assert old_path_search.status_code == 200, old_path_search.text
                old_path_result = next(
                    result
                    for result in old_path_search.json()["results"]
                    if uuid.UUID(result["id"]) == item_id
                )
                assert old_path_result["taxonomy_paths"][0]["full_path"] == [
                    "Tools",
                    "Kitchen hardware",
                ]
                assert "full_text" in old_path_result["match_reasons"]

                renamed = await client.patch(
                    f"/api/v1/metadata/categories/{child_id}",
                    headers=headers,
                    json={"expected_revision": 1, "display_name": "Countertop essentials"},
                )
                assert renamed.status_code == 200, renamed.text
                assert renamed.json()["full_path"] == ["Tools", "Countertop essentials"]
                # Phones learn of the relabelled record through the change feed; a
                # tombstoned record is not announced.
                async with app.state.session_factory() as session:
                    relabel_events = list(
                        await session.execute(
                            select(
                                ChangeEvent.entity_id,
                                ChangeEvent.entity_version,
                                ChangeEvent.changed_fields,
                            )
                            .where(ChangeEvent.operation == "category_labels_updated")
                            .order_by(ChangeEvent.entity_version)
                        )
                    )
                assert relabel_events == [(item_id, 3, {"category_ids": [str(child_id)]})]
                # A two-category record is the only one whose own category list can
                # change order when a category sort order changes.
                child_sort_order = int(child.json()["sort_order"])
                second_category_id = uuid.uuid7()
                second_category = await client.post(
                    "/api/v1/metadata/categories",
                    headers=headers,
                    json={
                        "id": str(second_category_id),
                        "stable_key": "reorder-companion",
                        "display_name": "Reorder companion",
                        "sort_order": child_sort_order + 1,
                    },
                )
                assert second_category.status_code == 201, second_category.text
                multi = await _create_node(client, csrf, name="Two category mug")
                multi_id = uuid.UUID(str(multi["id"]))
                assigned_child = await client.put(
                    f"/api/v1/nodes/{multi_id}/taxons/{child_id}",
                    headers=headers,
                    json={"expected_version": 1},
                )
                assert assigned_child.status_code == 200, assigned_child.text
                assigned_second = await client.put(
                    f"/api/v1/nodes/{multi_id}/taxons/{second_category_id}",
                    headers=headers,
                    json={"expected_version": assigned_child.json()["version"]},
                )
                assert assigned_second.status_code == 200, assigned_second.text
                # A new sort order only reprojects records carrying two or more
                # current governed categories; the single-category record is left
                # alone.
                reordered = await client.patch(
                    f"/api/v1/metadata/categories/{child_id}",
                    headers=headers,
                    json={"expected_revision": 2, "sort_order": child_sort_order + 2},
                )
                assert reordered.status_code == 200, reordered.text
                async with app.state.session_factory() as session:
                    relabel_events = list(
                        await session.execute(
                            select(
                                ChangeEvent.entity_id,
                                ChangeEvent.entity_version,
                                ChangeEvent.changed_fields,
                            )
                            .where(ChangeEvent.operation == "category_labels_updated")
                            .order_by(ChangeEvent.entity_version)
                        )
                    )
                    item_document = await session.scalar(
                        select(CatalogueDocument).where(CatalogueDocument.node_id == item_id)
                    )
                    multi_document = await session.scalar(
                        select(CatalogueDocument).where(CatalogueDocument.node_id == multi_id)
                    )
                assert relabel_events == [
                    (item_id, 3, {"category_ids": [str(child_id)]}),
                    (multi_id, 4, {"category_ids": [str(child_id)]}),
                ]
                assert item_document is not None and item_document.source_version == 3
                assert multi_document is not None and multi_document.source_version == 4
                assert [entry["full_path"] for entry in multi_document.taxonomy_paths] == [
                    ["Reorder companion"],
                    ["Tools", "Countertop essentials"],
                ]
                feed = await client.get("/api/v1/sync/changes", params={"limit": 500})
                assert feed.status_code == 200, feed.text
                assert feed.json()["changes"][-1]["operation"] == "category_labels_updated"

                new_path_search = await client.get(
                    "/api/v1/catalogue",
                    params={"q": "Countertop essentials"},
                )
                assert new_path_search.status_code == 200, new_path_search.text
                new_path_result = next(
                    result
                    for result in new_path_search.json()["results"]
                    if uuid.UUID(result["id"]) == item_id
                )
                assert new_path_result["taxonomy_paths"][0]["full_path"] == [
                    "Tools",
                    "Countertop essentials",
                ]
                assert "full_text" in new_path_result["match_reasons"]

                other = await _create_node(client, csrf, name="Unclassified object")
                other_id = uuid.UUID(str(other["id"]))
                async with app.state.session_factory() as session:
                    revision = EmbeddingModelRevision(
                        id=uuid.uuid7(),
                        workspace_id=uuid.UUID(workspace_id),
                        stable_key="category-filter-test",
                        revision=1,
                        model_identifier="test-category-filter",
                        modality="text",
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
                                workspace_id=uuid.UUID(workspace_id),
                                model_revision_id=revision.id,
                                node_id=item_id,
                                source_checksum="1" * 64,
                                vector=[0.0, 0.0],
                                index_generation=1,
                                is_active=True,
                            ),
                            Embedding(
                                id=uuid.uuid7(),
                                workspace_id=uuid.UUID(workspace_id),
                                model_revision_id=revision.id,
                                node_id=other_id,
                                source_checksum="2" * 64,
                                vector=[0.1, 0.1],
                                index_generation=1,
                                is_active=True,
                            ),
                        ]
                    )
                    await session.flush()
                    semantic_results = await semantic_node_ranks(
                        session,
                        revision=revision,
                        vector=[0.0, 0.0],
                        filters=CatalogueCandidateFilters(category_id=uuid.UUID(tools["id"])),
                    )
                    assert [result.node_id for result in semantic_results] == [item_id]
                    await session.rollback()

                archived_child = await client.post(
                    f"/api/v1/metadata/categories/{child_id}/archive",
                    headers=headers,
                    json={"expected_revision": reordered.json()["revision"]},
                )
                assert archived_child.status_code == 200, archived_child.text
                archived_descendant_filter = await client.get(
                    "/api/v1/catalogue",
                    params={"category_id": tools["id"]},
                )
                assert archived_descendant_filter.status_code == 200, (
                    archived_descendant_filter.text
                )
                assert item_id not in {
                    uuid.UUID(result["id"])
                    for result in archived_descendant_filter.json()["results"]
                }
                archived_path_search = await client.get(
                    "/api/v1/catalogue",
                    params={"q": "Countertop essentials"},
                )
                assert archived_path_search.status_code == 200, archived_path_search.text
                assert item_id not in {
                    uuid.UUID(result["id"]) for result in archived_path_search.json()["results"]
                }
    finally:
        await _truncate()
