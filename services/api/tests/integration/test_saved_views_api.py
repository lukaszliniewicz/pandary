from __future__ import annotations

import asyncio
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AttributeDefinition,
    AuditEvent,
    ChangeEvent,
    Collection,
    Node,
    NodeKind,
    NodeKindAttribute,
    SavedView,
    Taxon,
    Workspace,
)
from pandary.main import create_app

SEARCH_DEFAULTS = {"search_mode": "lexical", "scope": "everything"}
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


def _app(tmp_path: Path, secret: str) -> Any:
    assert DATABASE_URL is not None
    return create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr(secret),
        )
    )


async def _bootstrap(client: httpx.AsyncClient) -> tuple[str, uuid.UUID, uuid.UUID]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "views-owner@example.test",
            "password": "a long saved views owner password",
            "workspace_name": "Saved views acceptance",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return (
        body["csrf_token"],
        uuid.UUID(body["workspace"]["id"]),
        uuid.UUID(body["account"]["id"]),
    )


@pytest.mark.asyncio
async def test_saved_view_routes_lifecycle_audit_and_workspace_isolation(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path, secret="saved-views-routes-secret")
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                csrf, workspace_id, account_id = await _bootstrap(client)
                headers = {"X-CSRF-Token": csrf}

                view_id = uuid.uuid7()
                created = await client.post(
                    "/api/v1/catalogue/views",
                    headers=headers,
                    json={
                        "id": str(view_id),
                        "name": "  Tools   to fix ",
                        "query": {"q": "lamp", "kind": "item", "tag": None, "loose_only": False},
                    },
                )
                assert created.status_code == 201, created.text
                created_body = created.json()
                assert created_body["id"] == str(view_id)
                assert created_body["name"] == "Tools to fix"
                assert created_body["normalized_name"] == "tools to fix"
                assert created_body["query"] == {"q": "lamp", "kind": "item", **SEARCH_DEFAULTS}
                assert created_body["revision"] == 1
                assert created_body["missing"] == []
                assert created_body["created_at"].endswith("Z")
                assert created_body["updated_at"].endswith("Z")

                replay = await client.post(
                    "/api/v1/catalogue/views",
                    headers=headers,
                    json={
                        "id": str(view_id),
                        "name": " Tools  to fix",
                        "query": {"q": "lamp", "kind": "item"},
                    },
                )
                assert replay.status_code == 201, replay.text
                assert replay.json()["id"] == str(view_id)
                assert replay.json()["revision"] == 1

                conflicting_replay = await client.post(
                    "/api/v1/catalogue/views",
                    headers=headers,
                    json={
                        "id": str(view_id),
                        "name": "Tools to fix",
                        "query": {"q": "other"},
                    },
                )
                assert conflicting_replay.status_code == 409, conflicting_replay.text

                second_id = uuid.uuid7()
                second = await client.post(
                    "/api/v1/catalogue/views",
                    headers=headers,
                    json={"id": str(second_id), "name": "All items", "query": {}},
                )
                assert second.status_code == 201, second.text
                listed = await client.get("/api/v1/catalogue/views")
                assert listed.status_code == 200, listed.text
                assert listed.json()["limit"] == 50
                assert [view["name"] for view in listed.json()["views"]] == [
                    "All items",
                    "Tools to fix",
                ]

                duplicate_name = await client.post(
                    "/api/v1/catalogue/views",
                    headers=headers,
                    json={"name": " tools   TO FIX ", "query": {}},
                )
                assert duplicate_name.status_code == 409, duplicate_name.text
                assert duplicate_name.json()["detail"] == (
                    "This workspace already has a view called Tools to fix."
                )

                renamed = await client.patch(
                    f"/api/v1/catalogue/views/{view_id}",
                    headers=headers,
                    json={"expected_revision": 1, "name": "Lamps to repair"},
                )
                assert renamed.status_code == 200, renamed.text
                assert renamed.json()["revision"] == 2
                assert renamed.json()["normalized_name"] == "lamps to repair"
                assert renamed.json()["query"] == {"q": "lamp", "kind": "item", **SEARCH_DEFAULTS}

                stale = await client.patch(
                    f"/api/v1/catalogue/views/{view_id}",
                    headers=headers,
                    json={"expected_revision": 1, "query": {"q": "lamp"}},
                )
                assert stale.status_code == 409, stale.text
                assert stale.json()["detail"] == {
                    "code": "version_conflict",
                    "expected_version": 1,
                    "current_version": 2,
                }

                no_change = await client.patch(
                    f"/api/v1/catalogue/views/{view_id}",
                    headers=headers,
                    json={"expected_revision": 2},
                )
                assert no_change.status_code == 422, no_change.text

                renamed_clash = await client.patch(
                    f"/api/v1/catalogue/views/{view_id}",
                    headers=headers,
                    json={"expected_revision": 2, "name": "all items"},
                )
                assert renamed_clash.status_code == 409, renamed_clash.text
                assert renamed_clash.json()["detail"] == (
                    "This workspace already has a view called All items."
                )

                # A member may use all four routes.
                member = await client.post(
                    "/api/v1/identity/members",
                    headers=headers,
                    json={
                        "email": "views-member@example.test",
                        "temporary_password": "a long saved views member password",
                        "role": "member",
                        "must_change_password": False,
                    },
                )
                assert member.status_code == 201, member.text
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as member_client:
                    login = await member_client.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "views-member@example.test",
                            "password": "a long saved views member password",
                            "client_kind": "web",
                        },
                    )
                    assert login.status_code == 200, login.text
                    member_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
                    member_list = await member_client.get("/api/v1/catalogue/views")
                    assert member_list.status_code == 200, member_list.text
                    member_view = await member_client.post(
                        "/api/v1/catalogue/views",
                        headers=member_headers,
                        json={"name": "Member view", "query": {"q": "box"}},
                    )
                    assert member_view.status_code == 201, member_view.text
                    member_view_id = member_view.json()["id"]
                    member_patch = await member_client.patch(
                        f"/api/v1/catalogue/views/{member_view_id}",
                        headers=member_headers,
                        json={"expected_revision": 1, "query": {"q": "crate"}},
                    )
                    assert member_patch.status_code == 200, member_patch.text
                    member_delete = await member_client.delete(
                        f"/api/v1/catalogue/views/{member_view_id}",
                        headers=member_headers,
                        params={"expected_revision": 2},
                    )
                    assert member_delete.status_code == 204, member_delete.text

                stale_delete = await client.delete(
                    f"/api/v1/catalogue/views/{view_id}",
                    headers=headers,
                    params={"expected_revision": 1},
                )
                assert stale_delete.status_code == 409, stale_delete.text
                assert stale_delete.json()["detail"]["code"] == "version_conflict"
                deleted = await client.delete(
                    f"/api/v1/catalogue/views/{view_id}",
                    headers=headers,
                    params={"expected_revision": 2},
                )
                assert deleted.status_code == 204, deleted.text
                missing_delete = await client.delete(
                    f"/api/v1/catalogue/views/{view_id}",
                    headers=headers,
                    params={"expected_revision": 2},
                )
                assert missing_delete.status_code == 404, missing_delete.text

                async with app.state.session_factory() as session:
                    foreign_workspace_id = uuid.uuid7()
                    foreign_view_id = uuid.uuid7()
                    session.add(
                        Workspace(
                            id=foreign_workspace_id,
                            owner_account_id=account_id,
                            name="Foreign views workspace",
                            slug=f"foreign-views-{foreign_workspace_id.hex[:12]}",
                        )
                    )
                    await session.flush()
                    session.add(
                        SavedView(
                            id=foreign_view_id,
                            workspace_id=foreign_workspace_id,
                            name="Foreign view",
                            normalized_name="foreign view",
                            query={},
                            revision=1,
                        )
                    )
                    await session.commit()

                listed_after = await client.get("/api/v1/catalogue/views")
                assert listed_after.status_code == 200, listed_after.text
                assert [view["name"] for view in listed_after.json()["views"]] == ["All items"]
                foreign_patch = await client.patch(
                    f"/api/v1/catalogue/views/{foreign_view_id}",
                    headers=headers,
                    json={"expected_revision": 1, "name": "Stolen"},
                )
                assert foreign_patch.status_code == 404, foreign_patch.text
                foreign_delete = await client.delete(
                    f"/api/v1/catalogue/views/{foreign_view_id}",
                    headers=headers,
                    params={"expected_revision": 1},
                )
                assert foreign_delete.status_code == 404, foreign_delete.text
                foreign_id_create = await client.post(
                    "/api/v1/catalogue/views",
                    headers=headers,
                    json={"id": str(foreign_view_id), "name": "Other", "query": {}},
                )
                assert foreign_id_create.status_code == 409, foreign_id_create.text

                async with app.state.session_factory() as session:
                    audits = list(
                        (
                            await session.scalars(
                                select(AuditEvent)
                                .where(
                                    AuditEvent.workspace_id == workspace_id,
                                    AuditEvent.subject_type == "saved_view",
                                )
                                .order_by(AuditEvent.occurred_at, AuditEvent.id)
                            )
                        ).all()
                    )
                    assert [audit.action for audit in audits] == [
                        "saved_view.created",
                        "saved_view.created",
                        "saved_view.updated",
                        "saved_view.created",
                        "saved_view.updated",
                        "saved_view.deleted",
                        "saved_view.deleted",
                    ]
                    assert all(audit.subject_id is not None for audit in audits)
                    assert all(audit.detail["name"] for audit in audits)
                    changes = await session.scalar(
                        select(func.count(ChangeEvent.id)).where(
                            ChangeEvent.entity_type == "saved_view"
                        )
                    )
                    assert changes == 0
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_saved_view_name_whose_casefold_is_longer_is_accepted(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path, secret="saved-views-long-name-secret")
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                csrf, _workspace_id, _account_id = await _bootstrap(client)
                name = "ß" * 80
                created = await client.post(
                    "/api/v1/catalogue/views",
                    headers={"X-CSRF-Token": csrf},
                    json={"name": name, "query": {}},
                )
                assert created.status_code == 201, created.text
                assert created.json()["name"] == name
                assert created.json()["normalized_name"] == "ss" * 80
                listed = await client.get("/api/v1/catalogue/views")
                assert listed.status_code == 200, listed.text
                assert listed.json()["views"][0]["normalized_name"] == "ss" * 80
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_saved_view_limit_and_name_clash_races(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path, secret="saved-views-race-secret")
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                csrf, workspace_id, _account_id = await _bootstrap(client)
                headers = {"X-CSRF-Token": csrf}
                async with app.state.session_factory() as session:
                    for index in range(48):
                        name = f"View {index:02d}"
                        session.add(
                            SavedView(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                name=name,
                                normalized_name=name.casefold(),
                                query={},
                                revision=1,
                            )
                        )
                    await session.commit()

                race_name = await asyncio.gather(
                    client.post(
                        "/api/v1/catalogue/views",
                        headers=headers,
                        json={"name": "Race view", "query": {}},
                    ),
                    client.post(
                        "/api/v1/catalogue/views",
                        headers=headers,
                        json={"name": " race   VIEW ", "query": {}},
                    ),
                )
                statuses = sorted(response.status_code for response in race_name)
                assert statuses == [201, 409], [response.text for response in race_name]
                conflict = next(response for response in race_name if response.status_code == 409)
                winner = next(response for response in race_name if response.status_code == 201)
                assert conflict.json()["detail"] == (
                    f"This workspace already has a view called {winner.json()['name']}."
                )

                listed = await client.get("/api/v1/catalogue/views")
                assert listed.status_code == 200, listed.text
                assert len(listed.json()["views"]) == 49
                assert winner.json()["id"] in {view["id"] for view in listed.json()["views"]}
                deleted = await client.delete(
                    f"/api/v1/catalogue/views/{winner.json()['id']}",
                    headers=headers,
                    params={"expected_revision": 1},
                )
                assert deleted.status_code == 204, deleted.text

                filler = await client.post(
                    "/api/v1/catalogue/views",
                    headers=headers,
                    json={"name": "Filler view", "query": {}},
                )
                assert filler.status_code == 201, filler.text
                race_limit = await asyncio.gather(
                    client.post(
                        "/api/v1/catalogue/views",
                        headers=headers,
                        json={"name": "Limit A", "query": {}},
                    ),
                    client.post(
                        "/api/v1/catalogue/views",
                        headers=headers,
                        json={"name": "Limit B", "query": {}},
                    ),
                )
                assert sorted(response.status_code for response in race_limit) == [201, 409]
                limited = next(response for response in race_limit if response.status_code == 409)
                assert limited.json()["detail"] == (
                    "A workspace can have 50 saved views. Delete one first."
                )
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_saved_view_missing_references_are_reported_and_guarded(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path, secret="saved-views-missing-secret")
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                csrf, workspace_id, account_id = await _bootstrap(client)
                headers = {"X-CSRF-Token": csrf}

                category_id = uuid.uuid7()
                collection_id = uuid.uuid7()
                location_id = uuid.uuid7()
                kind_id = uuid.uuid7()
                property_id = uuid.uuid7()
                legacy_category_id = uuid.uuid7()
                async with app.state.session_factory() as session:
                    item_kind = await session.scalar(
                        select(NodeKind).where(
                            NodeKind.workspace_id == workspace_id,
                            NodeKind.stable_key == "item",
                        )
                    )
                    place_kind = await session.scalar(
                        select(NodeKind).where(
                            NodeKind.workspace_id == workspace_id,
                            NodeKind.stable_key == "place",
                        )
                    )
                    assert item_kind is not None and place_kind is not None
                    session.add_all(
                        [
                            Taxon(
                                id=category_id,
                                workspace_id=workspace_id,
                                stable_key="furniture",
                                display_name="Furniture",
                                normalized_name="furniture",
                                revision=1,
                                sort_order=1,
                                origin="user",
                                governance_state="governed",
                            ),
                            Taxon(
                                id=legacy_category_id,
                                workspace_id=workspace_id,
                                stable_key="legacy-category",
                                display_name="Legacy category",
                                normalized_name="legacy category",
                                revision=1,
                                sort_order=2,
                                origin="legacy",
                                governance_state="legacy",
                            ),
                            Collection(
                                id=collection_id,
                                workspace_id=workspace_id,
                                display_name="Workshop set",
                                normalized_name="workshop set",
                                revision=1,
                            ),
                            Node(
                                id=location_id,
                                workspace_id=workspace_id,
                                kind_id=place_kind.id,
                                created_by_account_id=account_id,
                                provisional_name="Shelf place",
                            ),
                            NodeKind(
                                id=kind_id,
                                workspace_id=workspace_id,
                                stable_key="gadget",
                                display_name="Gadget",
                            ),
                            AttributeDefinition(
                                id=property_id,
                                workspace_id=workspace_id,
                                stable_key="finish",
                                revision=1,
                                display_name="Finish",
                                value_type="text",
                                value_schema={},
                                facetable=True,
                                searchable=True,
                                is_system=False,
                            ),
                            AttributeDefinition(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                stable_key="hidden_note",
                                revision=1,
                                display_name="Hidden note",
                                value_type="text",
                                value_schema={},
                                facetable=False,
                                searchable=False,
                                is_system=False,
                            ),
                        ]
                    )
                    await session.flush()
                    session.add(
                        NodeKindAttribute(
                            workspace_id=workspace_id,
                            node_kind_id=item_kind.id,
                            attribute_definition_id=property_id,
                        )
                    )
                    await session.commit()

                query = {
                    "category_id": str(category_id),
                    "collection_id": str(collection_id),
                    "location_id": str(location_id),
                    "kind": "gadget",
                    "property_filters": [{"key": "finish", "operator": "eq", "value": "oak"}],
                }
                created = await client.post(
                    "/api/v1/catalogue/views",
                    headers=headers,
                    json={"name": "Furniture", "query": query},
                )
                assert created.status_code == 201, created.text
                assert created.json()["missing"] == []
                view_id = created.json()["id"]

                # Unknown, non-facetable and legacy references cannot be saved fresh.
                unknown_property = await client.post(
                    "/api/v1/catalogue/views",
                    headers=headers,
                    json={
                        "name": "Unknown property",
                        "query": {
                            "property_filters": [
                                {"key": "missing_property", "operator": "eq", "value": "x"}
                            ]
                        },
                    },
                )
                assert unknown_property.status_code == 422, unknown_property.text
                hidden_property = await client.post(
                    "/api/v1/catalogue/views",
                    headers=headers,
                    json={
                        "name": "Hidden property",
                        "query": {
                            "property_filters": [
                                {"key": "hidden_note", "operator": "eq", "value": "x"}
                            ]
                        },
                    },
                )
                assert hidden_property.status_code == 422, hidden_property.text
                missing_category = await client.post(
                    "/api/v1/catalogue/views",
                    headers=headers,
                    json={"name": "Missing category", "query": {"category_id": str(uuid.uuid4())}},
                )
                assert missing_category.status_code == 422, missing_category.text
                legacy_category = await client.post(
                    "/api/v1/catalogue/views",
                    headers=headers,
                    json={
                        "name": "Legacy category",
                        "query": {"category_id": str(legacy_category_id)},
                    },
                )
                assert legacy_category.status_code == 422, legacy_category.text

                now = datetime.now(UTC)
                async with app.state.session_factory() as session:
                    taxon = await session.get(Taxon, category_id)
                    collection = await session.get(Collection, collection_id)
                    location = await session.get(Node, location_id)
                    kind = await session.get(NodeKind, kind_id)
                    definition = await session.get(AttributeDefinition, property_id)
                    assert (
                        taxon is not None
                        and collection is not None
                        and location is not None
                        and kind is not None
                        and definition is not None
                    )
                    taxon.archived_at = now
                    collection.archived_at = now
                    location.deleted_at = now
                    kind.archived_at = now
                    definition.retired_at = now
                    await session.commit()

                listed = await client.get("/api/v1/catalogue/views")
                assert listed.status_code == 200, listed.text
                view = listed.json()["views"][0]
                assert view["missing"] == [
                    {"field": "category_id", "key": None, "label": "Furniture"},
                    {"field": "collection_id", "key": None, "label": "Workshop set"},
                    {"field": "location_id", "key": None, "label": "Shelf place"},
                    {"field": "kind", "key": "gadget", "label": "Gadget"},
                    {"field": "property_filters", "key": "finish", "label": "Finish"},
                ]

                renamed = await client.patch(
                    f"/api/v1/catalogue/views/{view_id}",
                    headers=headers,
                    json={"expected_revision": 1, "name": "Old furniture"},
                )
                assert renamed.status_code == 200, renamed.text
                assert renamed.json()["missing"] == view["missing"]

                unchanged_missing = await client.patch(
                    f"/api/v1/catalogue/views/{view_id}",
                    headers=headers,
                    json={"expected_revision": 2, "query": {**query, "q": "desk"}},
                )
                assert unchanged_missing.status_code == 200, unchanged_missing.text
                assert len(unchanged_missing.json()["missing"]) == 5

                # A legacy category is still a missing reference with its label.
                async with app.state.session_factory() as session:
                    taxon = await session.get(Taxon, category_id)
                    assert taxon is not None
                    taxon.archived_at = None
                    taxon.governance_state = "legacy"
                    await session.commit()
                legacy_listed = await client.get("/api/v1/catalogue/views")
                assert legacy_listed.status_code == 200, legacy_listed.text
                legacy_view = next(
                    item for item in legacy_listed.json()["views"] if item["id"] == view_id
                )
                assert legacy_view["missing"][0] == {
                    "field": "category_id",
                    "key": None,
                    "label": "Furniture",
                }

                changed_missing = await client.patch(
                    f"/api/v1/catalogue/views/{view_id}",
                    headers=headers,
                    json={
                        "expected_revision": 3,
                        "query": {**query, "q": "desk", "category_id": str(uuid.uuid4())},
                    },
                )
                assert changed_missing.status_code == 422, changed_missing.text
                assert "category" in changed_missing.json()["detail"].lower()

                cleared = await client.patch(
                    f"/api/v1/catalogue/views/{view_id}",
                    headers=headers,
                    json={"expected_revision": 3, "query": {"q": "desk"}},
                )
                assert cleared.status_code == 200, cleared.text
                assert cleared.json()["missing"] == []

                # A physically absent row has no display label, but keeps its key.
                ghost = await client.post(
                    "/api/v1/catalogue/views",
                    headers=headers,
                    json={"name": "Ghost refs", "query": {}},
                )
                assert ghost.status_code == 201, ghost.text
                async with app.state.session_factory() as session:
                    row = await session.get(SavedView, uuid.UUID(ghost.json()["id"]))
                    assert row is not None
                    row.query = {
                        "category_id": str(uuid.uuid4()),
                        "collection_id": str(uuid.uuid4()),
                        "location_id": str(uuid.uuid4()),
                        "kind": "ghost_kind",
                        "property_filters": [
                            {"key": "ghost_property", "operator": "eq", "value": "x"}
                        ],
                    }
                    await session.commit()
                ghosts = await client.get("/api/v1/catalogue/views")
                assert ghosts.status_code == 200, ghosts.text
                ghost_view = next(
                    item for item in ghosts.json()["views"] if item["name"] == "Ghost refs"
                )
                assert ghost_view["missing"] == [
                    {"field": "category_id", "key": None, "label": None},
                    {"field": "collection_id", "key": None, "label": None},
                    {"field": "location_id", "key": None, "label": None},
                    {"field": "kind", "key": "ghost_kind", "label": None},
                    {"field": "property_filters", "key": "ghost_property", "label": None},
                ]
    finally:
        await _truncate()
