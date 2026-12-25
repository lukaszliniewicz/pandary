"""Disposable PostgreSQL acceptance for counts, minimum levels and the shopping list."""

from __future__ import annotations

import asyncio
import importlib.util
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.domain.stock import STOCK_PROPERTY_KEYS
from pandary.main import create_app
from pandary.processing.engine import _active_attribute_snapshots, _catalogue_vocabulary

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


class World:
    """One signed-in workspace on a fresh database."""

    def __init__(self, app: Any, client: httpx.AsyncClient) -> None:
        self.app = app
        self.client = client
        self.headers: dict[str, str] = {}
        self.workspace_id = uuid.UUID(int=0)

    async def sign_up(self) -> None:
        response = await self.client.post(
            "/api/v1/auth/bootstrap",
            json={
                "email": "stock@example.test",
                "password": "a long stock test password",
                "workspace_name": "Stock",
            },
        )
        assert response.status_code == 201, response.text
        self.headers = {"X-CSRF-Token": response.json()["csrf_token"]}
        self.workspace_id = uuid.UUID(response.json()["workspace"]["id"])

    async def commands(self, *commands: dict[str, Any], status: int = 200) -> dict[str, Any]:
        response = await self.client.post(
            "/api/v1/catalogue/commands",
            headers=self.headers,
            json={"operation_id": str(uuid.uuid7()), "commands": list(commands)},
        )
        assert response.status_code == status, response.text
        return response.json()

    async def create(self, name: str, kind: str = "item", parent: str | None = None) -> str:
        receipt = await self.commands(
            {"op": "create", "name": name, "kind": kind, "parent": parent}
        )
        return receipt["results"][0]["node_id"]

    async def set(self, node: str, **values: object) -> None:
        await self.commands(
            *(
                {"op": "set_property", "node": node, "key": key, "value": value}
                for key, value in values.items()
            )
        )

    async def change(self, node: str, by: int) -> dict[str, Any]:
        receipt = await self.commands({"op": "change_quantity", "node": node, "by": by})
        return receipt["results"][0]

    async def merge(self, target: str, *sources: str) -> dict[str, Any]:
        versions = {
            node: (await self.get(f"/nodes/{node}"))["version"] for node in (target, *sources)
        }
        response = await self.client.post(
            f"/api/v1/nodes/{target}/merge",
            headers=self.headers,
            json={
                "operation_id": str(uuid.uuid7()),
                "expected_version": versions[target],
                "sources": [
                    {"id": source, "expected_version": versions[source]} for source in sources
                ],
            },
        )
        assert response.status_code in {200, 201}, response.text
        return response.json()

    async def split(self, node: str, *quantities: int) -> list[str]:
        parts = [str(uuid.uuid7()) for _ in quantities]
        response = await self.client.post(
            f"/api/v1/nodes/{node}/split",
            headers=self.headers,
            json={
                "operation_id": str(uuid.uuid7()),
                "expected_version": (await self.get(f"/nodes/{node}"))["version"],
                "inherit_source_facts": True,
                "parts": [
                    {"id": part, "provisional_name": f"Part of {quantity}", "quantity": quantity}
                    for part, quantity in zip(parts, quantities, strict=True)
                ],
            },
        )
        assert response.status_code in {200, 201}, response.text
        return parts

    async def get(self, path: str, **params: object) -> dict[str, Any]:
        response = await self.client.get(f"/api/v1{path}", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    async def stock(self) -> list[tuple[Any, ...]]:
        return [
            (item["title"], item["quantity"], item["minimum"], item["to_buy"], item["buy"])
            for item in (await self.get("/catalogue/stock"))["items"]
        ]

    async def properties(self, node: str) -> dict[str, Any]:
        return {
            value["key"]: value["value"]
            for value in (await self.get(f"/nodes/{node}"))["attributes"]
            if value["review_state"] in {"accepted", "edited"}
        }

    async def sql(self, statement: str, **params: object) -> Any:
        async with self.app.state.session_factory() as session:
            result = await session.execute(text(statement), params)
            rows = result.all() if result.returns_rows else []
            await session.commit()
        return rows


@asynccontextmanager
async def _world(tmp_path: Path) -> AsyncIterator[World]:
    assert DATABASE_URL is not None
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("stock-test-secret"),
        )
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        world = World(app, client)
        await world.sql("TRUNCATE TABLE accounts CASCADE")
        try:
            await world.sign_up()
            yield world
        finally:
            await world.sql("TRUNCATE TABLE accounts CASCADE")


async def _run_migration() -> None:
    path = (
        Path(__file__).parents[2]
        / "migrations"
        / "versions"
        / "f4c9a1d7e2b6_seed_stock_properties.py"
    )
    spec = importlib.util.spec_from_file_location("stock_seed_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)

    def run(connection: sa.Connection) -> None:
        migration.op = Operations(MigrationContext.configure(connection))
        migration.upgrade()

    try:
        async with engine.begin() as connection:
            await connection.run_sync(run)
    finally:
        await engine.dispose()


_DEFINITIONS_SQL = """
    SELECT definition.stable_key, definition.display_name, definition.value_type,
           definition.value_schema ->> 'minimum' AS minimum,
           string_agg(kind.stable_key, ',' ORDER BY kind.stable_key) AS kinds
    FROM attribute_definitions AS definition
    LEFT JOIN node_kind_attributes AS link ON link.attribute_definition_id = definition.id
    LEFT JOIN node_kinds AS kind ON kind.id = link.node_kind_id
    WHERE definition.stable_key IN ('minimum_quantity', 'to_buy')
    GROUP BY definition.id
    ORDER BY definition.stable_key
"""
_QUANTITY_SQL = """
    SELECT value_schema ->> 'minimum' FROM attribute_definitions WHERE stable_key = 'quantity'
"""


@pytest.mark.asyncio
async def test_the_migration_gives_an_older_workspace_the_same_and_keeps_its_own_rules(
    tmp_path: Path,
) -> None:
    async with _world(tmp_path) as world:
        seeded = [
            ("minimum_quantity", "Keep at least", "number", "1", "item"),
            ("to_buy", "To buy", "number", "1", "item"),
        ]
        assert [tuple(row) for row in await world.sql(_DEFINITIONS_SQL)] == seeded
        assert await world.sql(_QUANTITY_SQL) == [("0",)]

        lower = (
            "UPDATE attribute_definitions SET value_schema = "
            "jsonb_set(value_schema, '{minimum}', to_jsonb(CAST(:minimum AS integer))) "
            "WHERE stable_key = 'quantity'"
        )
        await world.sql(lower, minimum=1)
        await world.sql("DELETE FROM attribute_definitions WHERE stable_key = 'to_buy'")
        await world.sql(
            "UPDATE attribute_definitions SET display_name = 'My own', value_type = 'text' "
            "WHERE stable_key = 'minimum_quantity'"
        )
        await _run_migration()
        assert [tuple(row) for row in await world.sql(_DEFINITIONS_SQL)] == [
            ("minimum_quantity", "My own", "text", "1", "item"),
            seeded[1],
        ]
        assert await world.sql(_QUANTITY_SQL) == [("0",)]

        # Renamed in the settings: the marker is gone, the rule is still the ready-made one.
        await world.sql(lower, minimum=1)
        await world.sql(
            "UPDATE attribute_definitions SET value_schema = value_schema - 'pandary_default' "
            "WHERE stable_key = 'quantity'"
        )
        await _run_migration()
        assert await world.sql(_QUANTITY_SQL) == [("0",)]

        await world.sql(lower, minimum=5)
        await _run_migration()
        assert await world.sql(_QUANTITY_SQL) == [("5",)]


@pytest.mark.asyncio
async def test_what_runs_low_or_was_put_on_the_list_is_to_buy(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        shed = await world.create("Shed", kind="room")
        batteries = await world.create("batteries", parent=shed)
        await world.set(batteries, quantity=2, minimum_quantity=4)
        await world.set(await world.create("Candles"), quantity=4, minimum_quantity=4)
        await world.set(await world.create("Drill"), to_buy=2)
        await world.set(await world.create("Filters"), quantity=1, minimum_quantity=3, to_buy=1)
        await world.set(await world.create("Glue"), minimum_quantity=2)
        await world.set(await world.create("Only counted"), quantity=9)
        for name, op in (("Archived", "archive"), ("Deleted", "delete")):
            gone = await world.create(name)
            await world.set(gone, minimum_quantity=4)
            await world.commands({"op": op, "node": gone})

        assert await world.stock() == [
            ("batteries", 2, 4, None, 2),
            ("Drill", 1, None, 2, 2),
            ("Filters", 1, 3, 1, 2),
            ("Glue", 1, 2, None, 1),
            ("Candles", 4, 4, None, 0),
        ]
        whole = await world.get("/catalogue/stock")
        assert (whole["total"], whole["total_to_buy"]) == (5, 4)
        assert whole["items"][0]["place"] == "Shed"
        short = await world.get("/catalogue/stock", limit=1)
        assert (len(short["items"]), short["total"], short["total_to_buy"]) == (1, 5, 4)


@pytest.mark.asyncio
async def test_using_up_and_buying_more_change_the_count_and_the_list(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        tape = await world.create("Tape")
        await world.set(tape, minimum_quantity=2, to_buy=5)
        # Nobody counted it yet, so there is one.
        used = await world.change(tape, -1)
        assert (used["changed"], used["summary"]) == (True, "Quantity 1 → 0")
        assert await world.stock() == [("Tape", 0, 2, 5, 5)]
        again = await world.change(tape, -1)
        assert (again["changed"], again["summary"]) == (False, "No change: there is none left")

        await world.change(tape, 3)
        assert await world.properties(tape) == {"quantity": 3, "minimum_quantity": 2, "to_buy": 2}
        await world.change(tape, 4)
        assert await world.properties(tape) == {"quantity": 7, "minimum_quantity": 2}
        assert await world.stock() == [("Tape", 7, 2, None, 0)]
        await world.change(tape, -50)
        assert (await world.properties(tape))["quantity"] == 0


@pytest.mark.asyncio
async def test_two_changes_at_the_same_time_both_count_and_a_repeat_does_not(
    tmp_path: Path,
) -> None:
    async with _world(tmp_path) as world:
        eggs = await world.create("Eggs")
        await world.set(eggs, quantity=10)
        await asyncio.gather(*(world.change(eggs, -1) for _ in range(4)))
        assert (await world.properties(eggs))["quantity"] == 6

        body = {
            "operation_id": str(uuid.uuid7()),
            "commands": [{"op": "change_quantity", "node": eggs, "by": 6}],
        }
        for _ in range(2):
            response = await world.client.post(
                "/api/v1/catalogue/commands", headers=world.headers, json=body
            )
            assert response.status_code == 200, response.text
        assert (await world.properties(eggs))["quantity"] == 12


@pytest.mark.asyncio
async def test_none_left_adds_nothing_when_records_are_merged(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        empty = await world.create("Screws")
        full = await world.create("Screws in the shed")
        uncounted = await world.create("A screw")
        await world.set(empty, quantity=0, minimum_quantity=5)
        await world.set(full, quantity=3)
        await world.merge(empty, full, uncounted)
        assert await world.properties(empty) == {"quantity": 4, "minimum_quantity": 5}


@pytest.mark.asyncio
async def test_counts_from_before_the_property_was_edited_still_add_up(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        screws = await world.create("Screws")
        shed = await world.create("Screws in the shed")
        await world.set(screws, quantity=20)
        await world.set(shed, quantity=30)
        definitions = await world.get("/metadata/attribute-definitions")
        quantity = next(item for item in definitions if item["key"] == "quantity")
        response = await world.client.post(
            f"/api/v1/metadata/attribute-definitions/{quantity['id']}/revisions",
            headers=world.headers,
            json={"expected_revision": quantity["revision"], "display_name": "How many"},
        )
        assert response.status_code == 201, response.text
        await world.merge(screws, shed)
        counts = [
            value["value"]
            for value in (await world.get(f"/nodes/{screws}"))["attributes"]
            if value["key"] == "quantity" and value["review_state"] != "superseded"
        ]
        assert counts == [50]


@pytest.mark.asyncio
async def test_one_part_takes_over_what_to_keep_and_to_buy(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        batteries = await world.create("Batteries")
        await world.set(batteries, quantity=12, minimum_quantity=3, to_buy=2)
        first, second = await world.split(batteries, 4, 8)
        assert await world.properties(first) == {
            "quantity": 4,
            "minimum_quantity": 3,
            "to_buy": 2,
        }
        assert await world.properties(second) == {"quantity": 8}

        # An own text property under the same key: its value is not copied to a part that
        # gets a number of its own.
        await world.sql(
            "UPDATE attribute_definitions SET value_type = 'text', value_schema = '{}' "
            "WHERE stable_key = 'quantity'"
        )
        nails = await world.create("Nails")
        await world.set(nails, quantity="a dozen")
        first, _ = await world.split(nails, 4, 8)
        assert (await world.get(f"/nodes/{first}"))["version"] >= 1


@pytest.mark.asyncio
async def test_a_property_that_means_something_else_here_is_left_alone(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        tape = await world.create("Tape")
        await world.sql(
            "UPDATE attribute_definitions SET value_type = 'text', value_schema = '{}' "
            "WHERE stable_key = 'to_buy'"
        )
        await world.set(tape, to_buy="the blue one", quantity=1)
        await world.change(tape, 1)
        assert await world.properties(tape) == {"to_buy": "the blue one", "quantity": 2}
        assert await world.stock() == []


@pytest.mark.asyncio
async def test_a_retired_property_takes_no_part(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        tape = await world.create("Tape")
        await world.set(tape, quantity=1, minimum_quantity=3, to_buy=9)
        await world.sql(
            "UPDATE attribute_definitions SET retired_at = now() WHERE stable_key = 'to_buy'"
        )
        assert await world.stock() == [("Tape", 1, 3, None, 2)]
        await world.change(tape, 1)
        assert await world.properties(tape) == {"quantity": 2, "minimum_quantity": 3}


@pytest.mark.asyncio
async def test_models_suggest_a_count_of_one_or_more_and_no_minimum(tmp_path: Path) -> None:
    async with _world(tmp_path) as world, world.app.state.session_factory() as session:
        item_kind = await session.scalar(
            text("SELECT id FROM node_kinds WHERE workspace_id = :id AND stable_key = 'item'"),
            {"id": world.workspace_id},
        )
        named, _kinds, _categories = await _catalogue_vocabulary(
            session, world.workspace_id, item_kind
        )
        offered = {
            item["key"]: item
            for item in await _active_attribute_snapshots(session, world.workspace_id, item_kind)
        }
        assert STOCK_PROPERTY_KEYS.isdisjoint(named.split(", "))
        assert STOCK_PROPERTY_KEYS.isdisjoint(offered)
        assert offered["quantity"]["value_schema"]["minimum"] == 1
