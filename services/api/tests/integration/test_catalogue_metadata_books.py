import os
import uuid
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import NodeFieldValue
from pandary.main import create_app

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
    name: str | None,
    kind: str = "item",
) -> dict[str, object]:
    response = await client.post(
        "/api/v1/nodes",
        headers={"X-CSRF-Token": csrf},
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": kind,
            "provisional_name": name,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_metadata_labels_review_sync_and_shared_book_edition(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("metadata-book-test-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "metadata@example.test",
                        "password": "a long metadata password",
                        "workspace_name": "Home",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                csrf = bootstrap.json()["csrf_token"]
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
                headers = {"X-CSRF-Token": csrf}

                item = await _create_node(client, csrf, name="Mystery workshop tool")
                item_id = str(item["id"])

                definitions = await client.get("/api/v1/metadata/attribute-definitions")
                assert definitions.status_code == 200
                assert "material" in {value["key"] for value in definitions.json()}
                material_definition = next(
                    value for value in definitions.json() if value["key"] == "material"
                )

                attributed = await client.put(
                    f"/api/v1/nodes/{item_id}/attributes/material",
                    headers=headers,
                    json={
                        "expected_version": 1,
                        "expected_definition_id": material_definition["id"],
                        "expected_definition_revision": material_definition["revision"],
                        "value": "forged steel",
                    },
                )
                assert attributed.status_code == 200, attributed.text
                assert attributed.json()["version"] == 2

                taxon_id = str(uuid.uuid7())
                taxon = await client.post(
                    "/api/v1/metadata/categories",
                    headers=headers,
                    json={
                        "id": taxon_id,
                        "stable_key": "tools_wrench",
                        "display_name": "Wrench",
                        "operation_id": str(uuid.uuid7()),
                    },
                )
                assert taxon.status_code == 201, taxon.text
                classified = await client.put(
                    f"/api/v1/nodes/{item_id}/taxons/{taxon_id}",
                    headers=headers,
                    json={"expected_version": 2},
                )
                assert classified.status_code == 200, classified.text
                tagged = await client.put(
                    f"/api/v1/nodes/{item_id}/tags/needs-cleaning",
                    headers=headers,
                    json={"expected_version": 3},
                )
                assert tagged.status_code == 200, tagged.text
                assert tagged.json()["version"] == 4

                label_batch = await client.post(
                    "/api/v1/labels",
                    headers=headers,
                    json={"count": 2, "template_revision": "thermal-50x30-v1"},
                )
                assert label_batch.status_code == 201, label_batch.text
                labels = label_batch.json()
                assert len(labels) == 2
                assert labels[0]["node_id"] is None
                bound = await client.post(
                    f"/api/v1/labels/{labels[0]['id']}/bind",
                    headers=headers,
                    json={"node_id": item_id, "expected_node_version": 4},
                )
                assert bound.status_code == 200, bound.text
                resolved = await client.get(f"/api/v1/labels/{labels[0]['payload']}")
                assert resolved.status_code == 200
                assert resolved.json()["node_id"] == item_id

                proposal_id = uuid.uuid7()
                async with app.state.session_factory() as session:
                    session.add(
                        NodeFieldValue(
                            id=proposal_id,
                            workspace_id=workspace_id,
                            node_id=uuid.UUID(item_id),
                            field_key="title",
                            value="Adjustable wrench",
                            source_kind="model",
                            confidence=Decimal("0.72"),
                            review_state="proposed",
                            is_current=True,
                        )
                    )
                    await session.commit()
                inbox = await client.get("/api/v1/review")
                assert inbox.status_code == 200, inbox.text
                assert {proposal["id"] for proposal in inbox.json()["proposals"]} == {
                    str(proposal_id)
                }
                accepted = await client.post(
                    f"/api/v1/review/{proposal_id}/decide",
                    headers=headers,
                    json={"subject_type": "field", "decision": "good_enough"},
                )
                assert accepted.status_code == 200, accepted.text
                assert accepted.json()["version"] == 6

                copy_one = await _create_node(client, csrf, name=None, kind="book")
                copy_two = await _create_node(client, csrf, name="Second copy", kind="book")
                edition = await client.post(
                    "/api/v1/books/editions",
                    headers=headers,
                    json={
                        "title": "The Left Hand of Darkness",
                        "publisher": "Ace Books",
                        "publication_date_text": "1969",
                        "contributors": [{"name": "Ursula K. Le Guin", "role": "author"}],
                        "identifiers": [{"scheme": "isbn_13", "value": "9780441478125"}],
                    },
                )
                assert edition.status_code == 201, edition.text
                edition_id = edition.json()["id"]
                # A replayed client id is a conflict, not a server error (C63-F02).
                replayed = await client.post(
                    "/api/v1/books/editions",
                    headers=headers,
                    json={"id": edition_id, "title": "The Left Hand of Darkness"},
                )
                assert replayed.status_code == 409, replayed.text
                assert replayed.json()["detail"]["code"] == "duplicate_id"
                for copy in (copy_one, copy_two):
                    binding = await client.post(
                        f"/api/v1/nodes/{copy['id']}/book-binding",
                        headers=headers,
                        json={"edition_id": edition_id, "expected_node_version": 1},
                    )
                    assert binding.status_code == 200, binding.text

                copies = await client.get(f"/api/v1/books/editions/{edition_id}/copies")
                assert copies.status_code == 200
                assert {copy["node_id"] for copy in copies.json()} == {
                    copy_one["id"],
                    copy_two["id"],
                }
                edition_detail = await client.get(f"/api/v1/books/editions/{edition_id}")
                assert edition_detail.json()["copy_count"] == 2
                assert edition_detail.json()["version"] == 1
                updated_edition = await client.patch(
                    f"/api/v1/books/editions/{edition_id}",
                    headers=headers,
                    json={"expected_version": 1, "description": "A shared edition record"},
                )
                assert updated_edition.status_code == 200, updated_edition.text
                assert updated_edition.json()["version"] == 2
                stale_edition = await client.patch(
                    f"/api/v1/books/editions/{edition_id}",
                    headers=headers,
                    json={"expected_version": 1, "description": "A stale overwrite"},
                )
                assert stale_edition.status_code == 409
                assert stale_edition.json()["detail"] == {
                    "code": "version_conflict",
                    "expected_version": 1,
                    "current_version": 2,
                }

                work_id = updated_edition.json()["work_id"]
                updated_work = await client.patch(
                    f"/api/v1/books/works/{work_id}",
                    headers=headers,
                    json={"expected_version": 1, "description": "A shared work record"},
                )
                assert updated_work.status_code == 200, updated_work.text
                assert updated_work.json()["version"] == 2
                stale_work = await client.patch(
                    f"/api/v1/books/works/{work_id}",
                    headers=headers,
                    json={"expected_version": 1, "description": "A stale overwrite"},
                )
                assert stale_work.status_code == 409
                assert stale_work.json()["detail"]["code"] == "version_conflict"
                # Lists that cannot be null refuse one, so the record stays readable (C63-F05).
                null_subjects = await client.patch(
                    f"/api/v1/books/works/{work_id}",
                    headers=headers,
                    json={"expected_version": 2, "subjects": None},
                )
                assert null_subjects.status_code == 422, null_subjects.text
                null_languages = await client.patch(
                    f"/api/v1/books/editions/{edition_id}",
                    headers=headers,
                    json={"expected_version": 2, "languages": None},
                )
                assert null_languages.status_code == 422, null_languages.text
                assert (await client.get(f"/api/v1/books/editions/{edition_id}")).status_code == 200

                by_isbn = await client.get("/api/v1/catalogue", params={"q": "9780441478125"})
                assert by_isbn.status_code == 200, by_isbn.text
                assert {result["id"] for result in by_isbn.json()["results"]} == {
                    copy_one["id"],
                    copy_two["id"],
                }
                by_author = await client.get("/api/v1/catalogue", params={"q": "Ursula Le Guin"})
                assert by_author.status_code == 200, by_author.text
                assert len(by_author.json()["results"]) == 2
                assert all(
                    result["bibliographic"]["edition_id"] == edition_id
                    for result in by_author.json()["results"]
                )

                filtered = await client.get(
                    "/api/v1/catalogue",
                    params={"material": "steel", "q": "Adjustable wrench"},
                )
                assert filtered.status_code == 200
                assert filtered.json()["results"][0]["id"] == item_id

                activity = await client.get("/api/v1/activity")
                assert activity.status_code == 200
                assert any(
                    event["action"] == "node.book_bound" for event in activity.json()["events"]
                )
                changes = await client.get("/api/v1/sync/changes")
                assert changes.status_code == 200
                assert changes.json()["contract_version"] == "pandary.sync.v1"
                change_ids = [change["id"] for change in changes.json()["changes"]]
                assert len(change_ids) == len(set(change_ids))
                assert all("sequence" not in change for change in changes.json()["changes"])
                # The cursor is an opaque alias, not an event id.
                assert changes.json()["next_cursor"] not in {None, *change_ids}

                first_page = await client.get("/api/v1/sync/changes", params={"limit": 1})
                assert first_page.status_code == 200
                assert first_page.json()["has_more"] is True
                second_page = await client.get(
                    "/api/v1/sync/changes",
                    params={"after_cursor": first_page.json()["next_cursor"]},
                )
                assert second_page.status_code == 200
                assert second_page.json()["changes"][0]["id"] == change_ids[1]
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_category_governance_lifecycle_and_legacy_taxon_write_retirement(
    tmp_path: Path,
) -> None:
    """The governed tree rejects ambiguity and restores only its own archive cascade."""

    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("category-governance-test-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "categories@example.test",
                        "password": "a long category governance password",
                        "workspace_name": "Categories",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}

                seeded = await client.get("/api/v1/metadata/categories", headers=headers)
                assert seeded.status_code == 200, seeded.text
                categories = seeded.json()
                assert len(categories) == 15
                assert [
                    (value["stable_key"], value["display_name"])
                    for value in categories
                    if value["parent_id"] is None
                    and value["stable_key"] != "pack-documents-documents"
                ] == [
                    ("household", "Household"),
                    ("tools", "Tools"),
                    ("electronics", "Electronics"),
                    ("books-media", "Books & media"),
                    ("clothing-accessories", "Clothing & accessories"),
                ]
                document_categories = {
                    value["stable_key"]: value
                    for value in categories
                    if value["stable_key"].startswith("pack-documents-")
                }
                assert {
                    key: value["display_name"] for key, value in document_categories.items()
                } == {
                    "pack-documents-documents": "Documents",
                    "pack-documents-personal-records": "Personal records",
                    "pack-documents-bills": "Bills",
                    "pack-documents-manuals": "Manuals",
                    "pack-documents-warranties": "Warranties",
                    "pack-documents-photographs": "Photographs",
                    "pack-documents-letters": "Letters",
                    "pack-documents-receipts": "Receipts",
                    "pack-documents-invoices": "Invoices",
                    "pack-documents-contracts-and-agreements": "Contracts and agreements",
                }
                documents_root = document_categories["pack-documents-documents"]
                assert documents_root["parent_id"] is None
                assert all(
                    value["parent_id"] == documents_root["id"]
                    for key, value in document_categories.items()
                    if key != "pack-documents-documents"
                )
                legacy_before = await client.get("/api/v1/metadata/taxons", headers=headers)
                retired = await client.post(
                    "/api/v1/metadata/taxons",
                    headers=headers,
                    json={"stable_key": "not_allowed", "display_name": "Not allowed"},
                )
                assert retired.status_code == 410, retired.text
                legacy_after = await client.get("/api/v1/metadata/taxons", headers=headers)
                assert legacy_after.json() == legacy_before.json()

                parent = await client.post(
                    "/api/v1/metadata/categories",
                    headers=headers,
                    json={
                        "stable_key": "electrical_test",
                        "display_name": "Electrical test",
                        "operation_id": str(uuid.uuid7()),
                    },
                )
                assert parent.status_code == 201, parent.text
                parent_body = parent.json()
                child = await client.post(
                    "/api/v1/metadata/categories",
                    headers=headers,
                    json={
                        "parent_id": parent_body["id"],
                        "stable_key": "electrical_test_cable",
                        "display_name": "Cable",
                        "operation_id": str(uuid.uuid7()),
                    },
                )
                assert child.status_code == 201, child.text
                child_body = child.json()
                duplicate = await client.post(
                    "/api/v1/metadata/categories",
                    headers=headers,
                    json={
                        "stable_key": "electrical_test_duplicate",
                        "display_name": "  electrical   test ",
                        "operation_id": str(uuid.uuid7()),
                    },
                )
                assert duplicate.status_code == 409, duplicate.text
                self_cycle = await client.patch(
                    f"/api/v1/metadata/categories/{child_body['id']}",
                    headers=headers,
                    json={
                        "expected_revision": child_body["revision"],
                        "parent_id": child_body["id"],
                    },
                )
                assert self_cycle.status_code == 422, self_cycle.text
                indirect_cycle = await client.patch(
                    f"/api/v1/metadata/categories/{parent_body['id']}",
                    headers=headers,
                    json={
                        "expected_revision": parent_body["revision"],
                        "parent_id": child_body["id"],
                    },
                )
                assert indirect_cycle.status_code == 422, indirect_cycle.text

                child_archived = await client.post(
                    f"/api/v1/metadata/categories/{child_body['id']}/archive",
                    headers=headers,
                    json={
                        "expected_revision": child_body["revision"],
                        "operation_id": str(uuid.uuid7()),
                    },
                )
                assert child_archived.status_code == 200, child_archived.text
                parent_archive_operation = str(uuid.uuid7())
                archive_payload = {
                    "expected_revision": parent_body["revision"],
                    "operation_id": parent_archive_operation,
                }
                archived_parent = await client.post(
                    f"/api/v1/metadata/categories/{parent_body['id']}/archive",
                    headers={**headers, "Idempotency-Key": parent_archive_operation},
                    json=archive_payload,
                )
                assert archived_parent.status_code == 200, archived_parent.text
                archive_replay = await client.post(
                    f"/api/v1/metadata/categories/{parent_body['id']}/archive",
                    headers={**headers, "Idempotency-Key": parent_archive_operation},
                    json=archive_payload,
                )
                assert archive_replay.json() == archived_parent.json()
                restored_parent = await client.post(
                    f"/api/v1/metadata/categories/{parent_body['id']}/restore",
                    headers=headers,
                    json={
                        "expected_revision": archived_parent.json()["revision"],
                        "operation_id": str(uuid.uuid7()),
                    },
                )
                assert restored_parent.status_code == 200, restored_parent.text
                categories = await client.get(
                    "/api/v1/metadata/categories?include_archived=true", headers=headers
                )
                by_id = {value["id"]: value for value in categories.json()}
                assert by_id[parent_body["id"]]["archived_at"] is None
                assert by_id[child_body["id"]]["archived_at"] is not None
    finally:
        await _truncate()
