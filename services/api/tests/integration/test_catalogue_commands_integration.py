"""The catalogue command batch through the real stack: one transaction, one receipt."""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AttributeDefinition,
    AuditEvent,
    ChangeEvent,
    Collection,
    ContainmentEvent,
    NodeAttributeValue,
    NodeTag,
    NodeTaxonValue,
    OutboxEvent,
    RecordCodeCounter,
    Tag,
    Taxon,
)
from pandary.domain.attributes import normalized_attribute_parts
from pandary.domain.tags import normalized_tag_name
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
OWNER_EMAIL = "catalogue-commands@example.test"
OWNER_PASSWORD = "a long catalogue commands test password"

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


def _app(tmp_path: Path, secret: str) -> FastAPI:
    assert DATABASE_URL is not None
    return create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr(secret),
        )
    )


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], dict[str, Any]]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": OWNER_EMAIL,
            "password": OWNER_PASSWORD,
            "workspace_name": "Commands",
        },
    )
    assert response.status_code == 201, response.text
    body = cast(dict[str, Any], response.json())
    return {"X-CSRF-Token": body["csrf_token"]}, body


async def _create_node(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    name: str,
    kind_key: str = "item",
    parent_id: str | None = None,
    holds_items: bool = False,
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/nodes",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": kind_key,
            "provisional_name": name,
            "parent_id": parent_id,
            "holds_items": holds_items,
        },
    )
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json())


async def _batch(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    commands: list[dict[str, Any]],
    *,
    operation_id: uuid.UUID | None = None,
    dry_run: bool = False,
) -> httpx.Response:
    batch_operation = operation_id or uuid.uuid7()
    return await client.post(
        "/api/v1/catalogue/commands",
        headers={**headers, "Idempotency-Key": str(batch_operation)},
        json={
            "operation_id": str(batch_operation),
            "dry_run": dry_run,
            "commands": commands,
        },
    )


async def _detail(
    client: httpx.AsyncClient, headers: dict[str, str], node_id: str
) -> dict[str, Any]:
    response = await client.get(f"/api/v1/nodes/{node_id}", headers=headers)
    assert response.status_code == 200, response.text
    return cast(dict[str, Any], response.json())


async def _seed_attribute_value(
    app: FastAPI,
    *,
    workspace_id: uuid.UUID,
    node_id: str,
    value: Any,
    review_state: str,
    source_kind: str = "model",
    stable_key: str = "quantity",
    definition_id: uuid.UUID | None = None,
    unit: str | None = None,
) -> None:
    async with app.state.session_factory() as session:
        if definition_id is None:
            definition = await session.scalar(
                select(AttributeDefinition)
                .where(
                    AttributeDefinition.workspace_id == workspace_id,
                    AttributeDefinition.stable_key == stable_key,
                )
                .order_by(AttributeDefinition.revision.desc())
                .limit(1)
            )
            assert definition is not None
            definition_id = definition.id
        normalized_text, numeric_value, boolean_value, date_value = normalized_attribute_parts(
            value
        )
        session.add(
            NodeAttributeValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=uuid.UUID(node_id),
                attribute_definition_id=definition_id,
                value=value,
                normalized_text=normalized_text,
                numeric_value=numeric_value,
                boolean_value=boolean_value,
                date_value=date_value,
                unit=unit,
                source_kind=source_kind,
                review_state=review_state,
                is_current=True,
            )
        )
        await session.commit()


async def _seed_category_state(
    app: FastAPI,
    *,
    workspace_id: uuid.UUID,
    node_id: str,
    stable_key: str,
    review_state: str,
    source_kind: str = "model",
) -> None:
    async with app.state.session_factory() as session:
        taxon_id = await session.scalar(
            select(Taxon.id).where(
                Taxon.workspace_id == workspace_id,
                Taxon.stable_key == stable_key,
            )
        )
        assert taxon_id is not None
        session.add(
            NodeTaxonValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=uuid.UUID(node_id),
                taxon_id=taxon_id,
                source_kind=source_kind,
                review_state=review_state,
                is_current=True,
            )
        )
        await session.commit()


async def _seed_tag_state(
    app: FastAPI,
    *,
    workspace_id: uuid.UUID,
    node_id: str,
    name: str,
    review_state: str,
    source_kind: str = "model",
) -> None:
    async with app.state.session_factory() as session:
        normalized = normalized_tag_name(name)
        tag_id = await session.scalar(
            select(Tag.id).where(
                Tag.workspace_id == workspace_id,
                Tag.normalized_name == normalized,
            )
        )
        if tag_id is None:
            tag = Tag(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                name=name,
                normalized_name=normalized,
            )
            session.add(tag)
            await session.flush()
            tag_id = tag.id
        session.add(
            NodeTag(
                workspace_id=workspace_id,
                node_id=uuid.UUID(node_id),
                tag_id=tag_id,
                source_kind=source_kind,
                review_state=review_state,
            )
        )
        await session.commit()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_batch_creates_moves_tags_and_renames_in_one_receipt(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-receipt-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, _bootstrap_body = await _bootstrap(client)
            room = await _create_node(client, headers, name="Garage", kind_key="room")
            assert room["code"] == "1"

            batch = await _batch(
                client,
                headers,
                [
                    {
                        "op": "create",
                        "ref": "pets",
                        "name": "Pets",
                        "kind": "box",
                        "parent": room["id"],
                    },
                    {"op": "create", "ref": "cat", "name": "Amber (cat)"},
                    {"op": "move", "node": "ref:cat", "to": "ref:pets"},
                    {"op": "add_tags", "node": "ref:cat", "tags": ["cat", "soft"]},
                    {"op": "rename", "node": room["id"], "name": "Pets room"},
                ],
            )
            assert batch.status_code == 200, batch.text
            receipt = batch.json()
            assert receipt["applied"] is True
            assert receipt["dry_run"] is False
            assert [row["index"] for row in receipt["results"]] == [0, 1, 2, 3, 4]
            assert [row["op"] for row in receipt["results"]] == [
                "create",
                "create",
                "move",
                "add_tags",
                "rename",
            ]
            assert receipt["results"][0]["ref"] == "pets"
            assert receipt["results"][0]["code"] == "2"
            assert receipt["results"][1]["ref"] == "cat"
            assert receipt["results"][1]["code"] is None
            assert receipt["results"][3]["changed"] is True
            assert receipt["results"][4]["summary"] == "Renamed 'Pets room'"

            states = {row["id"]: row for row in receipt["nodes"]}
            pets_id = receipt["results"][0]["node_id"]
            cat_id = receipt["results"][1]["node_id"]
            assert states[pets_id]["code"] == "2"
            assert states[pets_id]["previous_version"] is None
            assert states[pets_id]["is_container"] is True
            assert states[pets_id]["parent_id"] == room["id"]
            assert states[room["id"]]["version"] == 2
            assert states[room["id"]]["previous_version"] == 1
            assert states[room["id"]]["title"] == "Pets room"
            assert states[cat_id]["parent_id"] == pets_id

            cat = await _detail(client, headers, cat_id)
            assert cat["parent_id"] == pets_id
            assert cat["version"] == 3
            assert {tag["name"] for tag in cat["tags"]} == {"cat", "soft"}
            assert [part["name"] for part in cat["breadcrumb"]] == [
                "Pets room",
                "Pets",
                "Amber (cat)",
            ]
            assert [part["code"] for part in cat["breadcrumb"]] == ["1", "2", None]

            async with app.state.session_factory() as session:
                subtree_events = list(
                    await session.scalars(
                        select(OutboxEvent).where(
                            OutboxEvent.topic == "catalogue.project_subtree",
                            OutboxEvent.aggregate_id == uuid.UUID(room["id"]),
                        )
                    )
                )
            assert subtree_events
            assert all(event.payload["root_node_id"] == room["id"] for event in subtree_events)
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_batch_replay_is_exact_and_dry_run_changes_nothing(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-replay-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, _bootstrap_body = await _bootstrap(client)
            node = await _create_node(client, headers, name="Original name")
            operation_id = uuid.uuid7()
            commands = [
                {"op": "rename", "node": node["id"], "name": "Renamed once"},
                {"op": "assign_code", "node": node["id"]},
            ]
            first = await _batch(client, headers, commands, operation_id=operation_id)
            assert first.status_code == 200, first.text
            assert first.json()["results"][1]["code"] == "1"

            replay = await _batch(client, headers, commands, operation_id=operation_id)
            assert replay.status_code == 200, replay.text
            assert replay.json() == first.json()
            detail = await _detail(client, headers, node["id"])
            assert detail["version"] == first.json()["nodes"][0]["version"]

            conflicting = await _batch(
                client,
                headers,
                [{"op": "rename", "node": node["id"], "name": "Different body"}],
                operation_id=operation_id,
            )
            assert conflicting.status_code == 409

            dry_operation = uuid.uuid7()
            dry_id = str(uuid.uuid7())
            dry = await _batch(
                client,
                headers,
                [
                    {"op": "create", "id": dry_id, "name": "Never stored", "kind": "box"},
                    {"op": "rename", "node": node["id"], "name": "Also not stored"},
                ],
                operation_id=dry_operation,
                dry_run=True,
            )
            assert dry.status_code == 200, dry.text
            body = dry.json()
            assert body["applied"] is False
            assert body["dry_run"] is True
            assert body["results"][0]["code"] == "2"
            assert (await client.get(f"/api/v1/nodes/{dry_id}", headers=headers)).status_code == 404
            assert (await _detail(client, headers, node["id"]))[
                "provisional_name"
            ] == "Renamed once"
            assert (await _detail(client, headers, node["id"]))["version"] == detail["version"]
            async with app.state.session_factory() as session:
                counters = list(
                    await session.scalars(
                        select(RecordCodeCounter).where(RecordCodeCounter.prefix_key == "")
                    )
                )
            assert [counter.next_value for counter in counters] == [2]
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_batch_failure_rolls_back_and_names_index_and_reason(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-failure-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, _bootstrap_body = await _bootstrap(client)
            node = await _create_node(client, headers, name="Kept intact")
            created_id = str(uuid.uuid7())
            failed = await _batch(
                client,
                headers,
                [
                    {"op": "rename", "node": node["id"], "name": "Should be rolled back"},
                    {"op": "create", "id": created_id, "name": "Gone", "kind": "item"},
                    {"op": "set_kind", "node": node["id"], "kind": "book"},
                    {"op": "archive", "node": node["id"]},
                ],
            )
            assert failed.status_code == 422, failed.text
            detail = failed.json()["detail"]
            assert detail == (
                "Command 2 (set_kind) failed: Books and documents change kind through review"
            )
            after = await _detail(client, headers, node["id"])
            assert after["provisional_name"] == "Kept intact"
            assert after["version"] == 1
            assert (
                await client.get(f"/api/v1/nodes/{created_id}", headers=headers)
            ).status_code == 404

            stale = await _batch(
                client,
                headers,
                [
                    {
                        "op": "rename",
                        "node": node["id"],
                        "name": "Stale",
                        "expected_version": 99,
                    }
                ],
            )
            assert stale.status_code == 409, stale.text
            assert stale.json()["detail"] == (
                f"Command 0 (rename) failed: version conflict on {node['id']}: "
                "expected 99, current 1"
            )
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_batch_references_and_container_rules(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-reference-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, _bootstrap_body = await _bootstrap(client)
            plain = await _create_node(client, headers, name="Plain parent")
            loose = await _create_node(client, headers, name="Loose gadget")
            coded = await _create_node(client, headers, name="Coded gadget")

            assigned = await _batch(
                client,
                headers,
                [{"op": "set_code", "node": coded["id"], "code": "crate_9"}],
            )
            assert assigned.status_code == 200, assigned.text
            assert assigned.json()["results"][0]["code"] == "crate_9", assigned.json()
            by_code = await _batch(
                client,
                headers,
                [{"op": "rename", "node": "code:crate_9", "name": "Coded gadget renamed"}],
            )
            assert by_code.status_code == 200, by_code.text
            assert by_code.json()["results"][0]["node_id"] == coded["id"]

            refused = await _batch(
                client,
                headers,
                [{"op": "move", "node": loose["id"], "to": plain["id"]}],
            )
            assert refused.status_code == 422, refused.text
            assert refused.json()["detail"] == (
                "Command 0 (move) failed: Destination is not a container; "
                "promote it first or pass promote_destination"
            )
            promoted = await _batch(
                client,
                headers,
                [
                    {
                        "op": "move",
                        "node": loose["id"],
                        "to": plain["id"],
                        "promote_destination": True,
                    }
                ],
            )
            assert promoted.status_code == 200, promoted.text
            states = {row["id"]: row for row in promoted.json()["nodes"]}
            assert states[plain["id"]]["is_container"] is True
            assert states[plain["id"]]["version"] == 2
            assert states[loose["id"]]["parent_id"] == plain["id"]

            outer = await _create_node(client, headers, name="Outer", holds_items=True)
            inner = await _create_node(
                client, headers, name="Inner", parent_id=outer["id"], holds_items=True
            )
            cycle = await _batch(
                client,
                headers,
                [{"op": "move", "node": outer["id"], "to": inner["id"]}],
            )
            assert cycle.status_code == 409, cycle.text
            assert cycle.json()["detail"] == (
                "Command 0 (move) failed: the move would put a record inside itself"
            )

            demotable = await _create_node(client, headers, name="Demotable")
            await _create_node(client, headers, name="Demotable leaf", parent_id=demotable["id"])
            holds = await _batch(
                client,
                headers,
                [{"op": "set_container", "node": demotable["id"], "value": True}],
            )
            assert holds.status_code == 200, holds.text
            assert {row["id"]: row for row in holds.json()["nodes"]}[demotable["id"]][
                "is_container"
            ] is True
            demoted = await _batch(
                client,
                headers,
                [{"op": "set_container", "node": demotable["id"], "value": False}],
            )
            assert demoted.status_code == 409, demoted.text
            assert demoted.json()["detail"] == (
                "Command 0 (set_container) failed: Record still holds 1 records; "
                "move them out first"
            )

            book = await _batch(
                client,
                headers,
                [{"op": "set_kind", "node": loose["id"], "kind": "book"}],
            )
            assert book.status_code == 422, book.text

            unknown = await _batch(
                client, headers, [{"op": "rename", "node": "code:nope", "name": "x"}]
            )
            assert unknown.status_code == 422, unknown.text
            assert unknown.json()["detail"].startswith("Command 0 (rename) failed:")

            undefined_ref = await _batch(
                client,
                headers,
                [{"op": "move", "node": loose["id"], "to": "ref:later"}],
            )
            assert undefined_ref.status_code == 422, undefined_ref.text
            assert "Unknown record reference: ref:later" in undefined_ref.json()["detail"]
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_batch_properties_tags_categories_collections_and_lifecycle(
    tmp_path: Path,
) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-metadata-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, _bootstrap_body = await _bootstrap(client)
            node = await _create_node(client, headers, name="Metadata subject")

            async with app.state.session_factory() as session:
                tools_id = await session.scalar(select(Taxon.id).where(Taxon.stable_key == "tools"))
                assert tools_id is not None
                workspace_id = await session.scalar(
                    select(Taxon.workspace_id).where(Taxon.id == tools_id)
                )
                assert workspace_id is not None
                session.add(
                    NodeTaxonValue(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=uuid.UUID(node["id"]),
                        taxon_id=tools_id,
                        source_kind="model",
                        review_state="proposed",
                        is_current=True,
                    )
                )
                await session.commit()

            metadata = await _batch(
                client,
                headers,
                [
                    {"op": "set_property", "node": node["id"], "key": "quantity", "value": 5},
                    {"op": "add_tags", "node": node["id"], "tags": ["cat", "soft"]},
                    {"op": "remove_tags", "node": node["id"], "tags": ["soft"]},
                    {
                        "op": "set_categories",
                        "node": node["id"],
                        "categories": ["tools", "electronics"],
                    },
                    {
                        "op": "set_property",
                        "node": node["id"],
                        "key": "quantity",
                        "value": 5,
                        "unit": "kg",
                    },
                ],
            )
            assert metadata.status_code == 200, metadata.text
            detail = await _detail(client, headers, node["id"])
            quantity = next(row for row in detail["attributes"] if row["key"] == "quantity")
            assert quantity["value"] == 5
            assert quantity["unit"] == "kg"
            assert {tag["name"] for tag in detail["tags"]} == {"cat"}
            assert {row["display_name"] for row in detail["taxons"]} == {"Tools", "Electronics"}

            invalid = await _batch(
                client,
                headers,
                [{"op": "set_property", "node": node["id"], "key": "quantity", "value": "many"}],
            )
            assert invalid.status_code == 422, invalid.text
            assert invalid.json()["detail"] == (
                "Command 0 (set_property) failed: Value does not match attribute type number"
            )

            removed = await _batch(
                client,
                headers,
                [
                    {"op": "remove_category", "node": node["id"], "category": "electronics"},
                    {"op": "clear_property", "node": node["id"], "key": "quantity"},
                ],
            )
            assert removed.status_code == 200, removed.text
            after = await _detail(client, headers, node["id"])
            assert {row["display_name"] for row in after["taxons"]} == {"Tools"}
            assert not [row for row in after["attributes"] if row["key"] == "quantity"]

            camping = await client.post(
                "/api/v1/collections", headers=headers, json={"display_name": "Camping"}
            )
            assert camping.status_code == 201, camping.text
            crates = await client.post(
                "/api/v1/collections", headers=headers, json={"display_name": "Crates"}
            )
            assert crates.status_code == 201, crates.text
            collections = await _batch(
                client,
                headers,
                [
                    {"op": "add_to_collection", "node": node["id"], "collection": "camping"},
                    {
                        "op": "set_collections",
                        "node": node["id"],
                        "collections": ["Crates"],
                    },
                ],
            )
            assert collections.status_code == 200, collections.text
            with_collections = await _detail(client, headers, node["id"])
            assert [row["display_name"] for row in with_collections["collections"]] == ["Crates"]
            assert with_collections["collection_membership_version"] == 3
            assert with_collections["version"] == after["version"]
            cleared = await _batch(
                client,
                headers,
                [
                    {"op": "remove_from_collection", "node": node["id"], "collection": "camping"},
                    {"op": "set_collections", "node": node["id"], "collections": []},
                ],
            )
            assert cleared.status_code == 200, cleared.text
            assert cleared.json()["results"][0]["changed"] is False
            assert (await _detail(client, headers, node["id"]))["collections"] == []

            archived = await _batch(client, headers, [{"op": "archive", "node": node["id"]}])
            assert archived.status_code == 200, archived.text
            assert (await _detail(client, headers, node["id"]))["archived_at"] is not None
            unarchived = await _batch(client, headers, [{"op": "unarchive", "node": node["id"]}])
            assert unarchived.status_code == 200, unarchived.text
            assert (await _detail(client, headers, node["id"]))["archived_at"] is None

            parent = await _create_node(client, headers, name="Delete parent")
            child = await _create_node(client, headers, name="Delete child", parent_id=parent["id"])
            refused_delete = await _batch(client, headers, [{"op": "delete", "node": parent["id"]}])
            assert refused_delete.status_code == 409, refused_delete.text
            deleted = await _batch(client, headers, [{"op": "delete", "node": child["id"]}])
            assert deleted.status_code == 200, deleted.text
            assert deleted.json()["results"][0]["changed"] is True
            assert (
                await client.get(f"/api/v1/nodes/{child['id']}", headers=headers)
            ).status_code == 404
            restored = await _batch(
                client, headers, [{"op": "restore_deleted", "node": child["id"]}]
            )
            assert restored.status_code == 200, restored.text
            assert (
                await client.get(f"/api/v1/nodes/{child['id']}", headers=headers)
            ).status_code == 200

            unlabelled = await _batch(
                client,
                headers,
                [{"op": "set_label_marking", "node": node["id"], "marking": "printed"}],
            )
            assert unlabelled.status_code == 422, unlabelled.text
            label = await client.post(
                "/api/v1/labels",
                headers=headers,
                json={"node_id": node["id"], "print_mode": "skip"},
            )
            assert label.status_code == 201, label.text
            marked = await _batch(
                client,
                headers,
                [{"op": "set_label_marking", "node": node["id"], "marking": "printed"}],
            )
            assert marked.status_code == 200, marked.text
            labels = (await _detail(client, headers, node["id"]))["labels"]
            assert [row["marking_method"] for row in labels] == ["printed"]
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_integration_scopes_cover_the_command_batch_and_new_reads(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-scope-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as browser,
        ):
            headers, _bootstrap_body = await _bootstrap(browser)
            node = await _create_node(browser, headers, name="Integration subject")

            writable = await browser.post(
                "/api/v1/integrations",
                headers=headers,
                json={
                    "name": "MCP catalogue writer",
                    "scopes": ["catalogue:read", "catalogue:write"],
                },
            )
            assert writable.status_code == 201, writable.text
            write_token = writable.json()["access_token"]
            reader = await browser.post(
                "/api/v1/integrations",
                headers=headers,
                json={"name": "MCP catalogue reader", "scopes": ["catalogue:read"]},
            )
            assert reader.status_code == 201, reader.text
            read_token = reader.json()["access_token"]

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as writer:
            bearer = {"Authorization": f"Bearer {write_token}"}
            batch = await _batch(
                writer,
                bearer,
                [{"op": "rename", "node": node["id"], "name": "Renamed by MCP"}],
            )
            assert batch.status_code == 200, batch.text
            for path in [
                "/api/v1/locations/tree",
                "/api/v1/nodes/kinds",
                "/api/v1/metadata/categories",
                "/api/v1/collections",
            ]:
                response = await writer.get(path, headers=bearer)
                assert response.status_code == 200, (path, response.text)

        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as reader_client:
            denied = await _batch(
                reader_client,
                {"Authorization": f"Bearer {read_token}"},
                [{"op": "rename", "node": node["id"], "name": "Should be denied"}],
            )
            assert denied.status_code == 403, denied.text
            assert denied.json()["detail"]["code"] == "integration_scope_required"
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_rest_taxon_removal_route_is_idempotent(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-taxon-route-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, _bootstrap_body = await _bootstrap(client)
            node = await _create_node(client, headers, name="Categorised")
            categories = await client.get("/api/v1/metadata/categories", headers=headers)
            tools = next(row for row in categories.json() if row["stable_key"] == "tools")
            added = await client.put(
                f"/api/v1/nodes/{node['id']}/taxons/{tools['id']}",
                headers=headers,
                json={"expected_version": 1, "operation_id": str(uuid.uuid7())},
            )
            assert added.status_code == 200, added.text
            assert added.json()["version"] == 2
            removed = await client.post(
                f"/api/v1/nodes/{node['id']}/taxons/{tools['id']}/remove",
                headers=headers,
                json={"expected_version": 2, "operation_id": str(uuid.uuid7())},
            )
            assert removed.status_code == 200, removed.text
            assert removed.json()["version"] == 3
            assert removed.json()["taxons"] == []
            again = await client.post(
                f"/api/v1/nodes/{node['id']}/taxons/{tools['id']}/remove",
                headers=headers,
                json={"expected_version": 3, "operation_id": str(uuid.uuid7())},
            )
            assert again.status_code == 200, again.text
            assert again.json()["version"] == 3
            stale = await client.post(
                f"/api/v1/nodes/{node['id']}/taxons/{tools['id']}/remove",
                headers=headers,
                json={"expected_version": 1, "operation_id": str(uuid.uuid7())},
            )
            assert stale.status_code == 409
    finally:
        await app.state.db_engine.dispose()


async def _wait_until_advisory_waiter(app: FastAPI) -> None:
    deadline = time.monotonic() + 5.0
    while time.monotonic() < deadline:
        async with app.state.session_factory() as session:
            waiting = await session.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_locks "
                    "WHERE locktype = 'advisory' AND NOT granted)"
                )
            )
        if waiting:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("the batch never waited for an advisory lock")


@pytest.mark.integration
@pytest.mark.asyncio
async def test_batch_add_tags_then_move_takes_containment_before_tag_locks(
    tmp_path: Path,
) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-tag-move-lock-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, body = await _bootstrap(client)
            workspace_id = uuid.UUID(body["workspace"]["id"])
            item = await _create_node(client, headers, name="Tagged move")
            destination = await _create_node(
                client,
                headers,
                name="Destination",
                kind_key="box",
                holds_items=True,
            )
            batch_task: asyncio.Task[httpx.Response] | None = None
            async with app.state.session_factory() as holder:
                await holder.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                    {"key": str(workspace_id)},
                )
                batch_task = asyncio.create_task(
                    _batch(
                        client,
                        headers,
                        [
                            {
                                "op": "add_tags",
                                "node": item["id"],
                                "tags": ["tools"],
                            },
                            {
                                "op": "move",
                                "node": item["id"],
                                "to": destination["id"],
                            },
                        ],
                    )
                )
                try:
                    await _wait_until_advisory_waiter(app)
                    assert not batch_task.done()
                    # On the old order the batch already held this tag lock and was
                    # waiting for containment, so this request deadlocked with it.
                    await asyncio.wait_for(
                        holder.execute(
                            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 5))"),
                            {"key": f"{workspace_id}:tag:tools"},
                        ),
                        timeout=3,
                    )
                    await holder.commit()
                    response = await asyncio.wait_for(batch_task, timeout=10)
                finally:
                    if not batch_task.done():
                        batch_task.cancel()
                    await asyncio.gather(batch_task, return_exceptions=True)
                    await holder.rollback()
            assert response.status_code == 200, response.text
            detail = await _detail(client, headers, item["id"])
            assert detail["parent_id"] == destination["id"]
            assert [tag["name"].casefold() for tag in detail["tags"]] == ["tools"]
    finally:
        await app.state.db_engine.dispose()
        await _truncate()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_batch_without_a_trigger_command_does_not_take_the_containment_lock(
    tmp_path: Path,
) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-no-containment-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, body = await _bootstrap(client)
            workspace_id = uuid.UUID(body["workspace"]["id"])
            item = await _create_node(client, headers, name="Independent tag")
            async with app.state.session_factory() as holder:
                await holder.execute(
                    text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
                    {"key": str(workspace_id)},
                )
                response = await asyncio.wait_for(
                    _batch(
                        client,
                        headers,
                        [{"op": "add_tags", "node": item["id"], "tags": ["tools"]}],
                    ),
                    timeout=5,
                )
                await holder.rollback()
            assert response.status_code == 200, response.text
            detail = await _detail(client, headers, item["id"])
            assert [tag["name"].casefold() for tag in detail["tags"]] == ["tools"]
    finally:
        await app.state.db_engine.dispose()
        await _truncate()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_one_subtree_event_per_record_and_no_lazy_reads(tmp_path: Path) -> None:
    """Two reprojecting commands on one record enqueue one event, not two."""

    await _truncate()
    app = _app(tmp_path, "catalogue-commands-locks-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, _bootstrap_body = await _bootstrap(client)
            parent = await _create_node(client, headers, name="Mixed", holds_items=True)
            child = await _create_node(client, headers, name="Mixed child", parent_id=parent["id"])
            destination = await _create_node(
                client, headers, name="Mixed destination", holds_items=True
            )
            # A record with a live child and two reprojecting commands: the outbox
            # key is (node, version), so a duplicate enqueue would fail the batch.
            moved = await _batch(
                client,
                headers,
                [
                    {"op": "rename", "node": parent["id"], "name": "Mixed renamed"},
                    {"op": "move", "node": parent["id"], "to": destination["id"]},
                ],
            )
            assert moved.status_code == 200, moved.text
            assert [row["changed"] for row in moved.json()["results"]] == [True, True]
            async with app.state.session_factory() as session:
                subtree_events = list(
                    await session.scalars(
                        select(OutboxEvent).where(
                            OutboxEvent.topic == "catalogue.project_subtree",
                            OutboxEvent.aggregate_id == uuid.UUID(parent["id"]),
                        )
                    )
                )
            assert len(subtree_events) == 1
            assert (await _detail(client, headers, child["id"]))["parent_id"] == parent["id"]
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_collection_commands_after_a_flush_do_not_lazy_load(tmp_path: Path) -> None:
    """The membership edit reads no server-generated column after a flush."""

    await _truncate()
    app = _app(tmp_path, "catalogue-commands-membership-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, _bootstrap_body = await _bootstrap(client)
            camping = await client.post(
                "/api/v1/collections", headers=headers, json={"display_name": "Camping"}
            )
            assert camping.status_code == 201, camping.text
            node = await _create_node(client, headers, name="Membership subject")

            # A freshly created record: its INSERT leaves updated_at expired.
            created = await _batch(
                client,
                headers,
                [
                    {"op": "create", "ref": "bag", "name": "Fresh bag", "kind": "box"},
                    {"op": "add_tags", "node": "ref:bag", "tags": ["camping"]},
                    {
                        "op": "add_to_collection",
                        "node": "ref:bag",
                        "collection": "Camping",
                    },
                ],
            )
            assert created.status_code == 200, created.text
            fresh_id = created.json()["results"][0]["node_id"]

            # An existing record edited earlier in the same batch.
            edited = await _batch(
                client,
                headers,
                [
                    {"op": "rename", "node": node["id"], "name": "Membership renamed"},
                    {
                        "op": "add_to_collection",
                        "node": node["id"],
                        "collection": "Camping",
                    },
                ],
            )
            assert edited.status_code == 200, edited.text
            for node_id in (fresh_id, node["id"]):
                detail = await _detail(client, headers, node_id)
                assert [row["display_name"] for row in detail["collections"]] == ["Camping"]
                assert detail["collection_membership_version"] == 2
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_set_categories_bumps_once_and_collections_are_unambiguous(
    tmp_path: Path,
) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-categories-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, _bootstrap_body = await _bootstrap(client)
            node = await _create_node(client, headers, name="Categorised subject")
            categories = await _batch(
                client,
                headers,
                [
                    {
                        "op": "set_categories",
                        "node": node["id"],
                        "categories": ["tools", "electronics"],
                    }
                ],
            )
            assert categories.status_code == 200, categories.text
            detail = await _detail(client, headers, node["id"])
            assert detail["version"] == 2
            assert {row["display_name"] for row in detail["taxons"]} == {
                "Tools",
                "Electronics",
            }
            async with app.state.session_factory() as session:
                taxon_events = list(
                    await session.scalars(
                        select(ChangeEvent).where(
                            ChangeEvent.entity_id == uuid.UUID(node["id"]),
                            ChangeEvent.operation == "taxa_replaced",
                        )
                    )
                )
            assert len(taxon_events) == 1

            first = await client.post(
                "/api/v1/collections", headers=headers, json={"display_name": "Twin"}
            )
            assert first.status_code == 201, first.text
            # The REST route keeps names unique, so the defensive ambiguity guard
            # is exercised with a second row that only differs in case.
            async with app.state.session_factory() as session:
                workspace_id = await session.scalar(
                    select(Collection.workspace_id).where(
                        Collection.id == uuid.UUID(first.json()["id"])
                    )
                )
                assert workspace_id is not None
                session.add(
                    Collection(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        display_name="TWIN",
                        normalized_name="twin-legacy",
                    )
                )
                await session.commit()
            ambiguous = await _batch(
                client,
                headers,
                [
                    {
                        "op": "add_to_collection",
                        "node": node["id"],
                        "collection": "Twin",
                    }
                ],
            )
            assert ambiguous.status_code == 422, ambiguous.text
            assert ambiguous.json()["detail"] == (
                "Command 0 (add_to_collection) failed: "
                "Several collections are named 'Twin'; use the collection id"
            )
            wildcard = await _batch(
                client,
                headers,
                [
                    {
                        "op": "add_to_collection",
                        "node": node["id"],
                        "collection": "T_in",
                    }
                ],
            )
            assert wildcard.status_code == 422, wildcard.text
            exact = await _batch(
                client,
                headers,
                [
                    {
                        "op": "add_to_collection",
                        "node": node["id"],
                        "collection": str(first.json()["id"]),
                    }
                ],
            )
            assert exact.status_code == 200, exact.text
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_promotion_reports_the_destination_without_stealing_its_code(
    tmp_path: Path,
) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-promotion-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, _bootstrap_body = await _bootstrap(client)
            bag = await _create_node(client, headers, name="Zip bag")
            item = await _create_node(client, headers, name="Amber")
            promoted = await _batch(
                client,
                headers,
                [
                    {
                        "op": "move",
                        "node": item["id"],
                        "to": bag["id"],
                        "promote_destination": True,
                    }
                ],
            )
            assert promoted.status_code == 200, promoted.text
            receipt = promoted.json()
            result = receipt["results"][0]
            assert result["code"] is None
            assert result["previous_code"] is None
            assert result["summary"] == (
                "Moved 'Amber' into 'Zip bag', which now holds items (code 1)"
            )
            states = {row["id"]: row for row in receipt["nodes"]}
            assert states[bag["id"]]["is_container"] is True
            assert states[bag["id"]]["code"] == "1"
            assert states[item["id"]]["parent_id"] == bag["id"]

            # A repeated move is a no-op and must not promote or bump again.
            bag_version = states[bag["id"]]["version"]
            repeated = await _batch(
                client,
                headers,
                [
                    {
                        "op": "move",
                        "node": item["id"],
                        "to": bag["id"],
                        "promote_destination": True,
                    }
                ],
            )
            assert repeated.status_code == 200, repeated.text
            assert repeated.json()["results"][0]["changed"] is False
            assert (await _detail(client, headers, bag["id"]))["version"] == bag_version

            existing_id = str(uuid.uuid7())
            first = await _batch(
                client,
                headers,
                [{"op": "create", "id": existing_id, "name": "Only once"}],
            )
            assert first.status_code == 200, first.text
            conflict = await _batch(
                client,
                headers,
                [{"op": "create", "id": existing_id, "name": "Again"}],
            )
            assert conflict.status_code == 409, conflict.text
            assert conflict.json()["detail"] == (
                f"Command 0 (create) failed: A record with id {existing_id} already exists"
            )
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_rest_replays_stay_permissive_while_the_batch_refuses_archived(
    tmp_path: Path,
) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-archived-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, _bootstrap_body = await _bootstrap(client)
            archived_box = await _create_node(client, headers, name="Archived box", kind_key="box")
            archived = await client.post(
                f"/api/v1/nodes/{archived_box['id']}/archive",
                headers=headers,
                params={"expected_version": 1},
            )
            assert archived.status_code == 200, archived.text

            offline_item = await _create_node(client, headers, name="Offline item")
            occurred_at = "2026-11-01T09:00:00+00:00"
            replayed = await client.post(
                f"/api/v1/nodes/{offline_item['id']}/move",
                headers=headers,
                json={
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": 1,
                    "new_parent_id": archived_box["id"],
                    "occurred_at": occurred_at,
                },
            )
            assert replayed.status_code == 200, replayed.text
            assert replayed.json()["parent_id"] == archived_box["id"]

            # The offline capture time belongs to the containment event; the audit
            # and change events keep the server clock.
            async with app.state.session_factory() as session:
                containment_at = await session.scalar(
                    select(ContainmentEvent.occurred_at).where(
                        ContainmentEvent.node_id == uuid.UUID(offline_item["id"]),
                        ContainmentEvent.new_parent_id == uuid.UUID(archived_box["id"]),
                    )
                )
                audit_at = await session.scalar(
                    select(AuditEvent.occurred_at).where(
                        AuditEvent.subject_id == uuid.UUID(offline_item["id"]),
                        AuditEvent.action == "node.moved",
                    )
                )
            assert containment_at is not None and audit_at is not None
            assert containment_at.year == 2026 and containment_at.month == 11
            assert audit_at > containment_at.replace(month=12, day=1)

            offline_child = await _create_node(client, headers, name="Offline child")
            created = await client.post(
                "/api/v1/nodes",
                headers=headers,
                json={
                    "id": str(uuid.uuid7()),
                    "operation_id": str(uuid.uuid7()),
                    "kind_key": "item",
                    "provisional_name": "Created under an archived parent",
                    "parent_id": archived_box["id"],
                },
            )
            assert created.status_code == 201, created.text

            batch_move = await _batch(
                client,
                headers,
                [{"op": "move", "node": offline_child["id"], "to": archived_box["id"]}],
            )
            assert batch_move.status_code == 422, batch_move.text
            assert batch_move.json()["detail"] == (
                "Command 0 (move) failed: The destination record is archived"
            )
            batch_create = await _batch(
                client,
                headers,
                [
                    {
                        "op": "create",
                        "name": "Batch child",
                        "kind": "item",
                        "parent": archived_box["id"],
                    }
                ],
            )
            assert batch_create.status_code == 422, batch_create.text
            assert batch_create.json()["detail"] == (
                "Command 0 (create) failed: The parent record is archived"
            )
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_receipt_titles_follow_the_projection_including_proposed_titles(
    tmp_path: Path,
) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-titles-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, _bootstrap_body = await _bootstrap(client)
            unnamed = await client.post(
                "/api/v1/nodes",
                headers=headers,
                json={
                    "id": str(uuid.uuid7()),
                    "operation_id": str(uuid.uuid7()),
                    "kind_key": "item",
                    "provisional_name": None,
                },
            )
            assert unnamed.status_code == 201, unnamed.text
            bag_id = unnamed.json()["id"]
            named = await _create_node(client, headers, name="Named shelf", kind_key="shelf")

            # A capture's model-proposed title is what the catalogue shows, even unreviewed.
            assert DATABASE_URL is not None
            engine = create_async_engine(DATABASE_URL)
            try:
                async with engine.begin() as connection:
                    await connection.execute(
                        text(
                            "INSERT INTO node_field_values (id, workspace_id, node_id, "
                            "field_key, value, source_kind, review_state, is_current) "
                            "SELECT gen_random_uuid(), workspace_id, id, 'title', "
                            "'\"Proposed zip bag\"'::jsonb, 'model', 'proposed', true "
                            "FROM nodes WHERE id = :node_id"
                        ),
                        {"node_id": bag_id},
                    )
            finally:
                await engine.dispose()

            receipt = await _batch(
                client,
                headers,
                [
                    {"op": "set_container", "node": bag_id, "value": True},
                    {"op": "move", "node": bag_id, "to": named["id"]},
                ],
                dry_run=True,
            )
            assert receipt.status_code == 200, receipt.text
            body = receipt.json()
            titles = {node["id"]: node["title"] for node in body["nodes"]}
            assert titles[bag_id] == "Proposed zip bag"
            assert body["results"][1]["summary"] == "Moved 'Proposed zip bag' to 'Named shelf'"

            applied = await _batch(
                client, headers, [{"op": "set_container", "node": bag_id, "value": True}]
            )
            assert applied.status_code == 200, applied.text
            tree = await client.get("/api/v1/locations/tree", headers=headers)
            assert tree.status_code == 200, tree.text
            names = {node["id"]: node["name"] for node in tree.json()["nodes"]}
            # A promoted capture appears under the title the catalogue shows.
            assert names[bag_id] == "Proposed zip bag"
            assert names[named["id"]] == "Named shelf"
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_only_if_empty_keeps_confirmed_values_and_supersedes_suggestions(
    tmp_path: Path,
) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-only-if-empty-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, body = await _bootstrap(client)
            workspace_id = uuid.UUID(body["workspace"]["id"])
            empty = await _create_node(client, headers, name="Empty")
            suggested = await _create_node(client, headers, name="Suggested")
            equal = await _create_node(client, headers, name="Equal confirmed")
            different = await _create_node(client, headers, name="Different confirmed")
            without_flag = await _create_node(client, headers, name="AI equal no flag")
            await _seed_attribute_value(
                app,
                workspace_id=workspace_id,
                node_id=suggested["id"],
                value=1,
                review_state="proposed",
            )
            await _seed_attribute_value(
                app,
                workspace_id=workspace_id,
                node_id=equal["id"],
                value=5,
                review_state="accepted",
            )
            await _seed_attribute_value(
                app,
                workspace_id=workspace_id,
                node_id=different["id"],
                value=7,
                review_state="accepted",
            )
            await _seed_attribute_value(
                app,
                workspace_id=workspace_id,
                node_id=without_flag["id"],
                value=5,
                review_state="accepted",
            )

            response = await _batch(
                client,
                headers,
                [
                    {
                        "op": "set_property",
                        "node": empty["id"],
                        "key": "quantity",
                        "value": 5,
                        "only_if_empty": True,
                    },
                    {
                        "op": "set_property",
                        "node": suggested["id"],
                        "key": "quantity",
                        "value": 5,
                        "only_if_empty": True,
                    },
                    {
                        "op": "set_property",
                        "node": equal["id"],
                        "key": "quantity",
                        "value": 5,
                        "only_if_empty": True,
                    },
                    {
                        "op": "set_property",
                        "node": different["id"],
                        "key": "quantity",
                        "value": 5,
                        "only_if_empty": True,
                    },
                    {
                        "op": "set_property",
                        "node": without_flag["id"],
                        "key": "quantity",
                        "value": 5,
                    },
                ],
            )
            assert response.status_code == 200, response.text
            results = response.json()["results"]
            assert [
                (
                    row["changed"],
                    row["kept_confirmed"],
                    row["replaced_confirmed"],
                    row["replaced_suggestion"],
                )
                for row in results
            ] == [
                (True, False, False, False),
                (True, False, False, True),
                (False, False, False, False),
                (False, True, False, False),
                (True, False, False, False),
            ]

            empty_detail = await _detail(client, headers, empty["id"])
            assert empty_detail["version"] == 2
            assert (
                next(row for row in empty_detail["attributes"] if row["key"] == "quantity")["value"]
                == 5
            )

            suggested_detail = await _detail(client, headers, suggested["id"])
            assert suggested_detail["version"] == 2
            assert (
                next(row for row in suggested_detail["attributes"] if row["key"] == "quantity")[
                    "value"
                ]
                == 5
            )
            async with app.state.session_factory() as session:
                suggested_rows = list(
                    await session.scalars(
                        select(NodeAttributeValue).where(
                            NodeAttributeValue.node_id == uuid.UUID(suggested["id"])
                        )
                    )
                )
                kept_events = {
                    "equal": list(
                        await session.scalars(
                            select(ChangeEvent).where(
                                ChangeEvent.entity_id == uuid.UUID(equal["id"]),
                                ChangeEvent.operation == "attribute_updated",
                            )
                        )
                    ),
                    "different": list(
                        await session.scalars(
                            select(ChangeEvent).where(
                                ChangeEvent.entity_id == uuid.UUID(different["id"]),
                                ChangeEvent.operation == "attribute_updated",
                            )
                        )
                    ),
                }
            assert sorted((row.review_state, row.source_kind) for row in suggested_rows) == [
                ("accepted", "user"),
                ("superseded", "model"),
            ]
            assert not kept_events["equal"]
            assert not kept_events["different"]

            equal_detail = await _detail(client, headers, equal["id"])
            assert equal_detail["version"] == 1
            assert (
                next(row for row in equal_detail["attributes"] if row["key"] == "quantity")["value"]
                == 5
            )
            async with app.state.session_factory() as session:
                equal_rows = list(
                    await session.scalars(
                        select(NodeAttributeValue).where(
                            NodeAttributeValue.node_id == uuid.UUID(equal["id"])
                        )
                    )
                )
            assert [(row.source_kind, row.review_state, row.is_current) for row in equal_rows] == [
                ("model", "accepted", True)
            ]

            different_detail = await _detail(client, headers, different["id"])
            assert different_detail["version"] == 1
            assert (
                next(row for row in different_detail["attributes"] if row["key"] == "quantity")[
                    "value"
                ]
                == 7
            )

            # Without the flag, an equal confirmed AI value is still rewritten as the user's.
            without_flag_detail = await _detail(client, headers, without_flag["id"])
            assert without_flag_detail["version"] == 2
            async with app.state.session_factory() as session:
                without_flag_rows = list(
                    await session.scalars(
                        select(NodeAttributeValue).where(
                            NodeAttributeValue.node_id == uuid.UUID(without_flag["id"])
                        )
                    )
                )
            assert sorted(
                (row.source_kind, row.review_state, row.is_current) for row in without_flag_rows
            ) == [("model", "superseded", False), ("user", "accepted", True)]
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_only_if_empty_validates_before_keeping_confirmed_values(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-only-if-empty-validation-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, body = await _bootstrap(client)
            workspace_id = uuid.UUID(body["workspace"]["id"])
            item = await _create_node(client, headers, name="Validated item")
            book = await _create_node(client, headers, name="Validated book", kind_key="book")
            await _seed_attribute_value(
                app,
                workspace_id=workspace_id,
                node_id=item["id"],
                value=7,
                review_state="accepted",
            )
            created = await client.post(
                "/api/v1/metadata/attribute-definitions",
                headers=headers,
                json={
                    "stable_key": "battery_chemistry",
                    "display_name": "Battery chemistry",
                    "value_type": "enum",
                    "value_schema": {"enum": ["Li-ion", "NiMH"]},
                    "facetable": True,
                    "searchable": True,
                    "display_priority": 85,
                    "applicable_kind_keys": ["item"],
                },
            )
            assert created.status_code == 201, created.text
            definition_id = uuid.UUID(created.json()["id"])
            await _seed_attribute_value(
                app,
                workspace_id=workspace_id,
                node_id=book["id"],
                value="Li-ion",
                review_state="accepted",
                stable_key="battery_chemistry",
                definition_id=definition_id,
            )

            invalid_value = await _batch(
                client,
                headers,
                [
                    {
                        "op": "set_property",
                        "node": item["id"],
                        "key": "quantity",
                        "value": "many",
                        "only_if_empty": True,
                    }
                ],
            )
            assert invalid_value.status_code == 422, invalid_value.text
            assert invalid_value.json()["detail"] == (
                "Command 0 (set_property) failed: Value does not match attribute type number"
            )
            item_detail = await _detail(client, headers, item["id"])
            assert item_detail["version"] == 1
            assert (
                next(row for row in item_detail["attributes"] if row["key"] == "quantity")["value"]
                == 7
            )

            inapplicable = await _batch(
                client,
                headers,
                [
                    {
                        "op": "set_property",
                        "node": book["id"],
                        "key": "battery_chemistry",
                        "value": "NiMH",
                        "only_if_empty": True,
                    }
                ],
            )
            assert inapplicable.status_code == 422, inapplicable.text
            assert inapplicable.json()["detail"] == (
                "Command 0 (set_property) failed: Property does not apply to this "
                "record's archetype"
            )
            book_detail = await _detail(client, headers, book["id"])
            assert book_detail["version"] == 1
            assert (
                next(row for row in book_detail["attributes"] if row["key"] == "battery_chemistry")[
                    "value"
                ]
                == "Li-ion"
            )
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_only_if_empty_keeps_confirmed_value_from_earlier_definition_revision(
    tmp_path: Path,
) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-only-if-empty-revision-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, _body = await _bootstrap(client)
            created = await client.post(
                "/api/v1/metadata/attribute-definitions",
                headers=headers,
                json={
                    "stable_key": "battery_chemistry",
                    "display_name": "Battery chemistry",
                    "value_type": "enum",
                    "value_schema": {"enum": ["Li-ion", "NiMH"]},
                    "facetable": True,
                    "searchable": True,
                    "display_priority": 85,
                    "applicable_kind_keys": ["item"],
                },
            )
            assert created.status_code == 201, created.text
            definition = created.json()
            node = await _create_node(client, headers, name="Revision subject")
            first = await _batch(
                client,
                headers,
                [
                    {
                        "op": "set_property",
                        "node": node["id"],
                        "key": "battery_chemistry",
                        "value": "Li-ion",
                        "only_if_empty": True,
                    }
                ],
            )
            assert first.status_code == 200, first.text
            assert first.json()["results"][0]["changed"] is True
            successor = await client.post(
                f"/api/v1/metadata/attribute-definitions/{definition['id']}/revisions",
                headers=headers,
                json={
                    "expected_revision": 1,
                    "display_name": "Battery chemistry",
                    "value_schema": {"enum": ["Li-ion", "NiMH"]},
                },
            )
            assert successor.status_code == 201, successor.text
            second = await _batch(
                client,
                headers,
                [
                    {
                        "op": "set_property",
                        "node": node["id"],
                        "key": "battery_chemistry",
                        "value": "NiMH",
                        "only_if_empty": True,
                    }
                ],
            )
            assert second.status_code == 200, second.text
            result = second.json()["results"][0]
            assert (
                result["changed"],
                result["kept_confirmed"],
                result["replaced_confirmed"],
                result["replaced_suggestion"],
            ) == (False, True, False, False)
            detail = await _detail(client, headers, node["id"])
            assert detail["version"] == 2
            assert (
                next(row for row in detail["attributes"] if row["key"] == "battery_chemistry")[
                    "value"
                ]
                == "Li-ion"
            )
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_receipt_flags_cover_properties_categories_tags_and_collections(
    tmp_path: Path,
) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-flags-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, body = await _bootstrap(client)
            workspace_id = uuid.UUID(body["workspace"]["id"])
            names = [
                "prop_overwrite",
                "prop_suggestion",
                "prop_equal_ai",
                "prop_clear_confirmed",
                "prop_clear_suggestion",
                "cat_set_mixed",
                "cat_set_drop_suggestion",
                "cat_set_keep_confirmed",
                "cat_add_suggestion",
                "cat_add_confirmed",
                "cat_remove_confirmed",
                "cat_remove_suggestion",
                "tag_add_suggestion",
                "tag_add_confirmed",
                "tag_remove_confirmed",
                "tag_remove_suggestion",
                "collection_subject",
            ]
            nodes = {name: await _create_node(client, headers, name=name) for name in names}
            await _seed_attribute_value(
                app,
                workspace_id=workspace_id,
                node_id=nodes["prop_overwrite"]["id"],
                value=7,
                review_state="accepted",
            )
            await _seed_attribute_value(
                app,
                workspace_id=workspace_id,
                node_id=nodes["prop_suggestion"]["id"],
                value=1,
                review_state="proposed",
            )
            await _seed_attribute_value(
                app,
                workspace_id=workspace_id,
                node_id=nodes["prop_equal_ai"]["id"],
                value=5,
                review_state="accepted",
            )
            await _seed_attribute_value(
                app,
                workspace_id=workspace_id,
                node_id=nodes["prop_clear_confirmed"]["id"],
                value=7,
                review_state="accepted",
            )
            await _seed_attribute_value(
                app,
                workspace_id=workspace_id,
                node_id=nodes["prop_clear_suggestion"]["id"],
                value=1,
                review_state="proposed",
            )
            await _seed_category_state(
                app,
                workspace_id=workspace_id,
                node_id=nodes["cat_set_mixed"]["id"],
                stable_key="tools",
                review_state="accepted",
            )
            await _seed_category_state(
                app,
                workspace_id=workspace_id,
                node_id=nodes["cat_set_mixed"]["id"],
                stable_key="electronics",
                review_state="proposed",
            )
            await _seed_category_state(
                app,
                workspace_id=workspace_id,
                node_id=nodes["cat_set_drop_suggestion"]["id"],
                stable_key="tools",
                review_state="accepted",
            )
            await _seed_category_state(
                app,
                workspace_id=workspace_id,
                node_id=nodes["cat_set_drop_suggestion"]["id"],
                stable_key="electronics",
                review_state="proposed",
            )
            await _seed_category_state(
                app,
                workspace_id=workspace_id,
                node_id=nodes["cat_set_keep_confirmed"]["id"],
                stable_key="tools",
                review_state="accepted",
            )
            await _seed_category_state(
                app,
                workspace_id=workspace_id,
                node_id=nodes["cat_add_suggestion"]["id"],
                stable_key="tools",
                review_state="proposed",
            )
            await _seed_category_state(
                app,
                workspace_id=workspace_id,
                node_id=nodes["cat_add_confirmed"]["id"],
                stable_key="tools",
                review_state="accepted",
            )
            await _seed_category_state(
                app,
                workspace_id=workspace_id,
                node_id=nodes["cat_remove_confirmed"]["id"],
                stable_key="electronics",
                review_state="accepted",
            )
            await _seed_category_state(
                app,
                workspace_id=workspace_id,
                node_id=nodes["cat_remove_suggestion"]["id"],
                stable_key="electronics",
                review_state="proposed",
            )
            await _seed_tag_state(
                app,
                workspace_id=workspace_id,
                node_id=nodes["tag_add_suggestion"]["id"],
                name="soft",
                review_state="proposed",
            )
            await _seed_tag_state(
                app,
                workspace_id=workspace_id,
                node_id=nodes["tag_add_confirmed"]["id"],
                name="hard",
                review_state="accepted",
            )
            await _seed_tag_state(
                app,
                workspace_id=workspace_id,
                node_id=nodes["tag_remove_confirmed"]["id"],
                name="old",
                review_state="accepted",
            )
            await _seed_tag_state(
                app,
                workspace_id=workspace_id,
                node_id=nodes["tag_remove_suggestion"]["id"],
                name="maybe",
                review_state="proposed",
            )
            camping = await client.post(
                "/api/v1/collections", headers=headers, json={"display_name": "Camping"}
            )
            assert camping.status_code == 201, camping.text

            cases: list[tuple[str, str, dict[str, Any], tuple[bool, bool, bool, bool]]] = [
                (
                    "prop_overwrite",
                    "set_property",
                    {
                        "op": "set_property",
                        "node": nodes["prop_overwrite"]["id"],
                        "key": "quantity",
                        "value": 5,
                    },
                    (True, False, True, False),
                ),
                (
                    "prop_suggestion",
                    "set_property",
                    {
                        "op": "set_property",
                        "node": nodes["prop_suggestion"]["id"],
                        "key": "quantity",
                        "value": 5,
                    },
                    (True, False, False, True),
                ),
                (
                    "prop_equal_ai",
                    "set_property",
                    {
                        "op": "set_property",
                        "node": nodes["prop_equal_ai"]["id"],
                        "key": "quantity",
                        "value": 5,
                    },
                    (True, False, False, False),
                ),
                (
                    "prop_clear_confirmed",
                    "clear_property",
                    {
                        "op": "clear_property",
                        "node": nodes["prop_clear_confirmed"]["id"],
                        "key": "quantity",
                    },
                    (True, False, True, False),
                ),
                (
                    "prop_clear_suggestion",
                    "clear_property",
                    {
                        "op": "clear_property",
                        "node": nodes["prop_clear_suggestion"]["id"],
                        "key": "quantity",
                    },
                    (True, False, False, True),
                ),
                (
                    "cat_set_mixed",
                    "set_categories",
                    {
                        "op": "set_categories",
                        "node": nodes["cat_set_mixed"]["id"],
                        "categories": ["electronics"],
                    },
                    (True, False, True, True),
                ),
                (
                    "cat_set_drop_suggestion",
                    "set_categories",
                    {
                        "op": "set_categories",
                        "node": nodes["cat_set_drop_suggestion"]["id"],
                        "categories": ["tools"],
                    },
                    (True, False, False, True),
                ),
                (
                    "cat_set_keep_confirmed",
                    "set_categories",
                    {
                        "op": "set_categories",
                        "node": nodes["cat_set_keep_confirmed"]["id"],
                        "categories": ["tools"],
                    },
                    (False, False, False, False),
                ),
                (
                    "cat_add_suggestion",
                    "add_category",
                    {
                        "op": "add_category",
                        "node": nodes["cat_add_suggestion"]["id"],
                        "category": "tools",
                    },
                    (True, False, False, True),
                ),
                (
                    "cat_add_confirmed",
                    "add_category",
                    {
                        "op": "add_category",
                        "node": nodes["cat_add_confirmed"]["id"],
                        "category": "tools",
                    },
                    (False, False, False, False),
                ),
                (
                    "cat_remove_confirmed",
                    "remove_category",
                    {
                        "op": "remove_category",
                        "node": nodes["cat_remove_confirmed"]["id"],
                        "category": "electronics",
                    },
                    (True, False, True, False),
                ),
                (
                    "cat_remove_suggestion",
                    "remove_category",
                    {
                        "op": "remove_category",
                        "node": nodes["cat_remove_suggestion"]["id"],
                        "category": "electronics",
                    },
                    (True, False, False, True),
                ),
                (
                    "tag_add_suggestion",
                    "add_tags",
                    {
                        "op": "add_tags",
                        "node": nodes["tag_add_suggestion"]["id"],
                        "tags": ["soft"],
                    },
                    (True, False, False, True),
                ),
                (
                    "tag_add_confirmed",
                    "add_tags",
                    {
                        "op": "add_tags",
                        "node": nodes["tag_add_confirmed"]["id"],
                        "tags": ["hard"],
                    },
                    (False, False, False, False),
                ),
                (
                    "tag_remove_confirmed",
                    "remove_tags",
                    {
                        "op": "remove_tags",
                        "node": nodes["tag_remove_confirmed"]["id"],
                        "tags": ["old"],
                    },
                    (True, False, True, False),
                ),
                (
                    "tag_remove_suggestion",
                    "remove_tags",
                    {
                        "op": "remove_tags",
                        "node": nodes["tag_remove_suggestion"]["id"],
                        "tags": ["maybe"],
                    },
                    (True, False, False, True),
                ),
                (
                    "collection_subject",
                    "add_to_collection",
                    {
                        "op": "add_to_collection",
                        "node": nodes["collection_subject"]["id"],
                        "collection": "Camping",
                    },
                    (True, False, False, False),
                ),
            ]
            response = await _batch(client, headers, [command for _, _, command, _ in cases])
            assert response.status_code == 200, response.text
            results = response.json()["results"]
            assert len(results) == len(cases)
            for row, (label, op, _command, expected) in zip(results, cases, strict=True):
                assert row["op"] == op, label
                assert (
                    row["changed"],
                    row["kept_confirmed"],
                    row["replaced_confirmed"],
                    row["replaced_suggestion"],
                ) == expected, label
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_dry_run_and_real_run_return_the_same_results(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-preview-match-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, body = await _bootstrap(client)
            workspace_id = uuid.UUID(body["workspace"]["id"])
            first = await _create_node(client, headers, name="Empty")
            second = await _create_node(client, headers, name="Suggested")
            await _seed_attribute_value(
                app,
                workspace_id=workspace_id,
                node_id=second["id"],
                value=1,
                review_state="proposed",
            )
            commands = [
                {
                    "op": "set_property",
                    "node": first["id"],
                    "key": "quantity",
                    "value": 5,
                    "only_if_empty": True,
                },
                {
                    "op": "set_property",
                    "node": second["id"],
                    "key": "quantity",
                    "value": 5,
                    "only_if_empty": True,
                },
                {"op": "add_tags", "node": first["id"], "tags": ["cat"]},
            ]
            preview = await _batch(client, headers, commands, dry_run=True)
            assert preview.status_code == 200, preview.text
            preview_body = preview.json()
            assert preview_body["applied"] is False
            assert (await _detail(client, headers, first["id"]))["version"] == 1
            assert (await _detail(client, headers, first["id"]))["attributes"] == []

            real = await _batch(client, headers, commands)
            assert real.status_code == 200, real.text
            real_body = real.json()
            assert real_body["applied"] is True
            assert real_body["results"] == preview_body["results"]
            assert real_body["nodes"] == preview_body["nodes"]
            assert all(node["previous_version"] == 1 for node in preview_body["nodes"])
    finally:
        await app.state.db_engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
async def test_preview_previous_version_guard_accepts_preview_and_refuses_stale_change(
    tmp_path: Path,
) -> None:
    await _truncate()
    app = _app(tmp_path, "catalogue-commands-guard-secret")
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            headers, _body = await _bootstrap(client)
            first = await _create_node(client, headers, name="First")
            second = await _create_node(client, headers, name="Second")
            commands = [
                {
                    "op": "set_property",
                    "node": first["id"],
                    "key": "quantity",
                    "value": 5,
                    "only_if_empty": True,
                },
                {"op": "rename", "node": second["id"], "name": "Previewed rename"},
            ]
            preview = await _batch(client, headers, commands, dry_run=True)
            assert preview.status_code == 200, preview.text
            preview_nodes = {row["id"]: row for row in preview.json()["nodes"]}
            assert preview_nodes[first["id"]]["previous_version"] == 1
            assert preview_nodes[first["id"]]["version"] == 2
            assert preview_nodes[second["id"]]["previous_version"] == 1
            assert preview_nodes[second["id"]]["version"] == 2

            guarded = [
                {**command, "expected_version": preview_nodes[node_id]["previous_version"]}
                for command, node_id in zip(commands, (first["id"], second["id"]), strict=True)
            ]
            applied = await _batch(client, headers, guarded)
            assert applied.status_code == 200, applied.text
            assert (await _detail(client, headers, first["id"]))["version"] == 2
            assert (await _detail(client, headers, second["id"]))["provisional_name"] == (
                "Previewed rename"
            )

            changing = await _create_node(client, headers, name="Changing")
            stale = await _create_node(client, headers, name="Stale")
            stale_commands = [
                {
                    "op": "set_property",
                    "node": changing["id"],
                    "key": "quantity",
                    "value": 7,
                    "only_if_empty": True,
                },
                {"op": "rename", "node": stale["id"], "name": "Should not apply"},
            ]
            stale_preview = await _batch(client, headers, stale_commands, dry_run=True)
            assert stale_preview.status_code == 200, stale_preview.text
            preview_versions = {
                row["id"]: row["previous_version"] for row in stale_preview.json()["nodes"]
            }
            assert preview_versions == {changing["id"]: 1, stale["id"]: 1}

            interleaved = await _batch(
                client,
                headers,
                [{"op": "rename", "node": stale["id"], "name": "Changed meanwhile"}],
            )
            assert interleaved.status_code == 200, interleaved.text
            refused = await _batch(
                client,
                headers,
                [
                    {**command, "expected_version": preview_versions[node_id]}
                    for command, node_id in zip(
                        stale_commands, (changing["id"], stale["id"]), strict=True
                    )
                ],
            )
            assert refused.status_code == 409, refused.text
            assert refused.json()["detail"] == (
                f"Command 1 (rename) failed: version conflict on {stale['id']}: "
                "expected 1, current 2"
            )
            unchanged = await _detail(client, headers, changing["id"])
            assert unchanged["version"] == 1
            assert unchanged["attributes"] == []
            assert (await _detail(client, headers, stale["id"]))["provisional_name"] == (
                "Changed meanwhile"
            )
    finally:
        await app.state.db_engine.dispose()
