import os
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import NodeKind, OutboxEvent
from pandary.main import create_app
from pandary.worker import _handle_event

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
    kind: str,
    parent_id: str | None = None,
) -> dict[str, object]:
    response = await client.post(
        "/api/v1/nodes",
        headers={"X-CSRF-Token": csrf},
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "parent_id": parent_id,
            "kind_key": kind,
            "provisional_name": name,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_manual_hierarchy_moves_and_rank_fused_catalogue(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("catalogue-test-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "catalogue@example.test",
                        "password": "a long catalogue password",
                        "workspace_name": "Home",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                csrf = bootstrap.json()["csrf_token"]

                house = await _create_node(client, csrf, name="House", kind="place")
                garage = await _create_node(
                    client, csrf, name="Garage", kind="room", parent_id=str(house["id"])
                )
                shelf = await _create_node(
                    client,
                    csrf,
                    name="Workbench shelf",
                    kind="shelf",
                    parent_id=str(garage["id"]),
                )
                item = await _create_node(client, csrf, name="Old red metal wrench", kind="item")
                unnamed = await _create_node(client, csrf, name=None, kind="item")
                assert unnamed["provisional_name"] is None

                unassigned = await client.get("/api/v1/locations/unassigned")
                assert {node["id"] for node in unassigned.json()} == {
                    item["id"],
                    unnamed["id"],
                }

                move_operation = str(uuid.uuid7())
                move_payload = {
                    "operation_id": move_operation,
                    "expected_version": 1,
                    "new_parent_id": shelf["id"],
                    "reason": "Put away after capture",
                }
                moved = await client.post(
                    f"/api/v1/nodes/{item['id']}/move",
                    headers={"X-CSRF-Token": csrf},
                    json=move_payload,
                )
                assert moved.status_code == 200, moved.text
                assert moved.json()["version"] == 2
                assert [part["name"] for part in moved.json()["breadcrumb"]] == [
                    "House",
                    "Garage",
                    "Workbench shelf",
                    "Old red metal wrench",
                ]
                replay = await client.post(
                    f"/api/v1/nodes/{item['id']}/move",
                    headers={"X-CSRF-Token": csrf},
                    json=move_payload,
                )
                assert replay.status_code == 200
                assert replay.json()["version"] == 2

                cycle = await client.post(
                    f"/api/v1/nodes/{house['id']}/move",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 1,
                        "new_parent_id": item["id"],
                    },
                )
                assert cycle.status_code == 409

                contents = await client.get(f"/api/v1/nodes/{house['id']}/contents")
                assert contents.status_code == 200, contents.text
                contents_body = contents.json()
                assert {node["id"] for node in contents_body["nodes"]} == {garage["id"]}
                assert contents_body["total"] == 1
                assert contents_body["limit"] == 50
                assert contents_body["offset"] == 0
                assert contents_body["has_more"] is False
                assert "recursive" not in contents_body

                fuzzy = await client.get("/api/v1/catalogue", params={"q": "wrnch"})
                assert fuzzy.status_code == 200, fuzzy.text
                assert fuzzy.json()["results"][0]["id"] == item["id"]
                assert "fuzzy_title" in fuzzy.json()["results"][0]["match_reasons"]

                constrained = await client.get(
                    "/api/v1/catalogue",
                    params={"q": "red metal wrench", "location_id": str(house["id"])},
                )
                assert constrained.status_code == 200, constrained.text
                assert constrained.json()["results"][0]["id"] == item["id"]
                assert "full_text" in constrained.json()["results"][0]["match_reasons"]

                updated = await client.patch(
                    f"/api/v1/nodes/{item['id']}",
                    headers={"X-CSRF-Token": csrf},
                    json={"expected_version": 2, "description": "Probably a combination wrench"},
                )
                assert updated.status_code == 200
                assert updated.json()["version"] == 3
                stale = await client.patch(
                    f"/api/v1/nodes/{item['id']}",
                    headers={"X-CSRF-Token": csrf},
                    json={"expected_version": 2, "description": "Stale edit"},
                )
                assert stale.status_code == 409

                archived = await client.post(
                    f"/api/v1/nodes/{item['id']}/archive",
                    params={"expected_version": 3},
                    headers={"X-CSRF-Token": csrf},
                )
                assert archived.status_code == 200
                assert archived.json()["record_state"] == "archived"
                restored = await client.post(
                    f"/api/v1/nodes/{item['id']}/restore",
                    params={"expected_version": 4},
                    headers={"X-CSRF-Token": csrf},
                )
                assert restored.status_code == 200
                assert restored.json()["version"] == 5

                tree = await client.get("/api/v1/locations/tree")
                assert tree.status_code == 200
                assert {node["id"] for node in tree.json()["nodes"]} == {
                    house["id"],
                    garage["id"],
                    shelf["id"],
                }

                cottage = await _create_node(client, csrf, name="Cottage", kind="place")
                moved_container = await client.post(
                    f"/api/v1/nodes/{garage['id']}/move",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 1,
                        "new_parent_id": cottage["id"],
                    },
                )
                assert moved_container.status_code == 200, moved_container.text
                async with app.state.session_factory() as session:
                    subtree_event = await session.scalar(
                        select(OutboxEvent).where(
                            OutboxEvent.topic == "catalogue.project_subtree",
                            OutboxEvent.aggregate_id == uuid.UUID(str(garage["id"])),
                        )
                    )
                    assert subtree_event is not None
                    await _handle_event(session, subtree_event)
                    await session.commit()
                refreshed = await client.get("/api/v1/catalogue", params={"q": "wrnch"})
                assert refreshed.status_code == 200
                assert refreshed.json()["results"][0]["breadcrumb"][0]["name"] == "Cottage"
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_catalogue_scope_uses_kind_structure_instead_of_builtin_keys(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("catalogue-custom-scope-test-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "catalogue-scope@example.test",
                        "password": "a long catalogue scope password",
                        "workspace_name": "Custom kinds",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                csrf = bootstrap.json()["csrf_token"]
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
                async with app.state.session_factory() as session:
                    session.add_all(
                        [
                            NodeKind(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                stable_key="installation",
                                display_name="Installation",
                                suggests_children=False,
                                label_by_default=False,
                                usually_portable=False,
                                is_structural=True,
                            ),
                            NodeKind(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                stable_key="collectible",
                                display_name="Collectible",
                                suggests_children=False,
                                label_by_default=False,
                                usually_portable=False,
                                is_structural=False,
                            ),
                        ]
                    )
                    await session.commit()

                structural = await _create_node(
                    client,
                    csrf,
                    name="Wall-mounted tool board",
                    kind="installation",
                )
                nonstructural = await _create_node(
                    client,
                    csrf,
                    name="Custom commemorative token",
                    kind="collectible",
                )

                items = await client.get("/api/v1/catalogue", params={"scope": "items"})
                places = await client.get("/api/v1/catalogue", params={"scope": "places"})
                everything = await client.get("/api/v1/catalogue", params={"scope": "everything"})
                assert items.status_code == 200, items.text
                assert places.status_code == 200, places.text
                assert everything.status_code == 200, everything.text
                assert [result["id"] for result in items.json()["results"]] == [nonstructural["id"]]
                assert [result["id"] for result in places.json()["results"]] == [structural["id"]]
                assert {result["id"] for result in everything.json()["results"]} == {
                    structural["id"],
                    nonstructural["id"],
                }
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_patch_with_a_null_name_clears_the_title_field(tmp_path: Path) -> None:
    """A null name stores NULL and supersedes the accepted title, not an empty one."""

    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL or ""),
            media_root=tmp_path,
            secret_key=SecretStr("catalogue-null-name-secret"),
        )
    )
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            bootstrap = await client.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "null-name@example.test",
                    "password": "a long null name password",
                    "workspace_name": "Null names",
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            csrf = bootstrap.json()["csrf_token"]
            node = await _create_node(client, csrf, name="Named record", kind="item")
            named = await client.patch(
                f"/api/v1/nodes/{node['id']}",
                headers={"X-CSRF-Token": csrf},
                json={"expected_version": 1, "provisional_name": "Named again"},
            )
            assert named.status_code == 200, named.text
            cleared = await client.patch(
                f"/api/v1/nodes/{node['id']}",
                headers={"X-CSRF-Token": csrf},
                json={"expected_version": 2, "provisional_name": None},
            )
            assert cleared.status_code == 200, cleared.text
            assert cleared.json()["provisional_name"] is None
            assert cleared.json()["version"] == 3
            current_titles = [
                value
                for value in cleared.json()["field_values"]
                if value["field_key"] == "title" and value["is_current"] is True
            ]
            assert current_titles == []
    finally:
        await app.state.db_engine.dispose()
        await _truncate()
