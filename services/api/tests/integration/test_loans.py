"""Disposable PostgreSQL acceptance for lending, returning and the list of loans."""

from __future__ import annotations

import importlib.util
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import date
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
from pandary.domain.loans import LOAN_PROPERTY_KEYS
from pandary.main import create_app
from pandary.processing.engine import _active_attribute_snapshots, _catalogue_vocabulary

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]

TODAY = date(2026, 12, 23)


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
                "email": "loans@example.test",
                "password": "a long loans test password",
                "workspace_name": "Loans",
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

    async def lend(self, node: str, lent_to: str, **dates: str | None) -> dict[str, Any]:
        receipt = await self.commands({"op": "lend", "node": node, "lent_to": lent_to, **dates})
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

    async def get(self, path: str, **params: object) -> dict[str, Any]:
        response = await self.client.get(f"/api/v1{path}", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    async def due(self, **params: object) -> list[dict[str, Any]]:
        return (await self.get("/catalogue/due", today=TODAY.isoformat(), **params))["items"]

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
            secret_key=SecretStr("loans-test-secret"),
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
        / "d2a6f8c1b3e7_seed_loan_properties.py"
    )
    spec = importlib.util.spec_from_file_location("loan_seed_migration", path)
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
           string_agg(kind.stable_key, ',' ORDER BY kind.stable_key) AS kinds
    FROM attribute_definitions AS definition
    LEFT JOIN node_kind_attributes AS link ON link.attribute_definition_id = definition.id
    LEFT JOIN node_kinds AS kind ON kind.id = link.node_kind_id
    WHERE definition.stable_key IN ('lent_to', 'lent_on', 'due_back')
    GROUP BY definition.id
    ORDER BY definition.stable_key
"""


@pytest.mark.asyncio
async def test_the_migration_gives_an_older_workspace_the_same_and_keeps_a_taken_key(
    tmp_path: Path,
) -> None:
    async with _world(tmp_path) as world:
        kinds = "book,box,document,item"
        seeded = [
            ("due_back", "Due back", "date", kinds),
            ("lent_on", "Lent on", "date", kinds),
            ("lent_to", "Lent to", "text", kinds),
        ]
        assert [tuple(row) for row in await world.sql(_DEFINITIONS_SQL)] == seeded
        await _run_migration()
        assert [tuple(row) for row in await world.sql(_DEFINITIONS_SQL)] == seeded

        await world.sql("DELETE FROM attribute_definitions WHERE stable_key IN ('lent_on')")
        await world.sql(
            "UPDATE attribute_definitions SET display_name = 'My own', value_type = 'number' "
            "WHERE stable_key = 'due_back'"
        )
        await _run_migration()
        assert [tuple(row) for row in await world.sql(_DEFINITIONS_SQL)] == [
            ("due_back", "My own", "number", kinds),
            *seeded[1:],
        ]


@pytest.mark.asyncio
async def test_a_loan_is_listed_reminded_of_and_gone_once_returned(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        shed = await world.create("Shed", kind="room")
        drill = await world.create("Drill", parent=shed)
        novel = await world.create("Novel", kind="book")
        toolbox = await world.create("Toolbox", kind="box")
        await world.create("At home")

        lent = await world.lend(drill, "Anna", lent_on="2026-12-01", due_back="2026-12-20")
        assert (lent["changed"], lent["summary"]) == (True, "Lent to Anna")
        again = await world.lend(drill, "Anna", lent_on="2026-12-01", due_back="2026-12-20")
        assert again["changed"] is False
        await world.lend(novel, "anna", lent_on="2026-11-05")
        await world.lend(toolbox, "Tom", lent_on="2026-12-02", due_back="2027-01-10")

        loans = await world.get("/catalogue/loans")
        assert [
            (item["title"], item["lent_to"], item["lent_on"], item["due_back"], item["place"])
            for item in loans["items"]
        ] == [
            ("Drill", "Anna", "2026-12-01", "2026-12-20", "Shed"),
            ("Novel", "anna", "2026-11-05", None, None),
            ("Toolbox", "Tom", "2026-12-02", "2027-01-10", None),
        ]
        assert loans["total"] == 3
        assert loans["borrowers"] == ["Tom", "anna"]
        short = await world.get("/catalogue/loans", limit=1)
        assert (len(short["items"]), short["total"]) == (1, 3)

        assert [
            (item["title"], item["reason"], item["due_on"], item["lent_to"], item["lent_on"])
            for item in await world.due()
        ] == [
            ("Drill", "loan", "2026-12-20", "Anna", "2026-12-01"),
            ("Toolbox", "loan", "2027-01-10", "Tom", "2026-12-02"),
        ]
        assert [item["title"] for item in await world.due(within_days=5)] == ["Drill"]

        back = await world.commands({"op": "return", "node": drill})
        assert back["results"][0]["summary"] == "Returned"
        assert LOAN_PROPERTY_KEYS.isdisjoint(await world.properties(drill))
        assert [item["title"] for item in await world.due()] == ["Toolbox"]
        twice = await world.commands({"op": "return", "node": drill})
        assert twice["results"][0]["changed"] is False
        # The name of someone who gave everything back is still offered.
        await world.commands({"op": "return", "node": toolbox})
        assert (await world.get("/catalogue/loans"))["borrowers"] == ["Tom", "anna"]


@pytest.mark.asyncio
async def test_a_new_loan_keeps_nothing_of_the_one_before(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        drill = await world.create("Drill")
        await world.lend(drill, "Anna", lent_on="2026-12-01", due_back="2026-12-20")
        lent = await world.lend(drill, "Tom")
        assert lent["replaced_confirmed"] is True
        assert await world.properties(drill) == {"lent_to": "Tom"}
        assert await world.due() == []


@pytest.mark.asyncio
async def test_what_cannot_be_lent_changes_nothing(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        drill = await world.create("Drill")
        shed = await world.create("Shed", kind="room")
        backwards = await world.commands(
            {
                "op": "lend",
                "node": drill,
                "lent_to": "Anna",
                "lent_on": "2026-12-20",
                "due_back": "2026-12-01",
            },
            status=422,
        )
        assert "before the day it was lent" in backwards["detail"]
        await world.commands(
            {"op": "lend", "node": drill, "lent_to": "Anna"},
            {"op": "lend", "node": shed, "lent_to": "Anna"},
            status=422,
        )
        assert await world.properties(drill) == {}


@pytest.mark.asyncio
async def test_a_retired_property_does_not_stand_in_the_way(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        drill = await world.create("Drill")
        saw = await world.create("Saw")
        await world.lend(drill, "Anna", lent_on="2026-12-01", due_back="2026-12-20")
        retire = "UPDATE attribute_definitions SET retired_at = now() WHERE stable_key = :key"
        await world.sql(retire, key="lent_on")
        await world.lend(saw, "Tom", lent_on="2026-12-01")
        assert await world.properties(saw) == {"lent_to": "Tom"}

        await world.sql(retire, key="due_back")
        # Someone counts on a reminder that would never come.
        await world.commands(
            {"op": "lend", "node": saw, "lent_to": "Tom", "due_back": "2027-01-10"}, status=404
        )
        assert [
            (item["title"], item["lent_on"], item["due_back"])
            for item in (await world.get("/catalogue/loans"))["items"]
        ] == [("Drill", None, None), ("Saw", None, None)]
        await world.commands({"op": "return", "node": drill})
        assert await world.properties(drill) == {}


@pytest.mark.asyncio
async def test_a_return_date_reminds_without_a_borrower_and_hidden_records_do_not(
    tmp_path: Path,
) -> None:
    async with _world(tmp_path) as world:
        library = await world.create("Library book", kind="book")
        archived = await world.create("Archived")
        deleted = await world.create("Deleted")
        suggested = await world.create("Suggested")
        await world.commands(
            {"op": "set_property", "node": library, "key": "due_back", "value": "2026-12-30"}
        )
        for node in (archived, deleted, suggested):
            await world.lend(node, "Anna", due_back="2026-12-30")
        await world.commands({"op": "archive", "node": archived})
        await world.commands({"op": "delete", "node": deleted})
        await world.sql(
            "UPDATE node_attribute_values SET review_state = 'proposed' WHERE node_id = :node",
            node=uuid.UUID(suggested),
        )
        assert [(item["title"], item["reason"], item["lent_to"]) for item in await world.due()] == [
            ("Library book", "loan", None)
        ]
        assert (await world.get("/catalogue/loans"))["items"] == []


@pytest.mark.asyncio
async def test_merging_never_mixes_two_loans(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:

        async def loan(node: str) -> dict[str, Any]:
            return {
                key: value
                for key, value in (await world.properties(node)).items()
                if key in LOAN_PROPERTY_KEYS
            }

        kept, other = await world.create("Drill"), await world.create("Drill again")
        await world.lend(kept, "Anna", lent_on="2026-12-01")
        await world.lend(other, "Tom", lent_on="2026-12-05", due_back="2027-01-10")
        await world.merge(kept, other)
        assert await loan(kept) == {"lent_to": "Anna", "lent_on": "2026-12-01"}

        kept, other = await world.create("Saw"), await world.create("Saw again")
        await world.lend(other, "Tom", lent_on="2026-12-05", due_back="2027-01-10")
        await world.merge(kept, other)
        assert await loan(kept) == {
            "lent_to": "Tom",
            "lent_on": "2026-12-05",
            "due_back": "2027-01-10",
        }

        # Neither of two loans may vanish because the kept record had none.
        kept = await world.create("Tent")
        first, last = await world.create("Tent again"), await world.create("Tent once more")
        await world.lend(first, "Tom", lent_on="2026-12-05", due_back="2027-01-10")
        await world.lend(last, "Anna", lent_on="2026-12-06")
        await world.merge(kept, first, last)
        assert await loan(kept) == {"lent_to": "Anna", "lent_on": "2026-12-06"}
        titles = [item["title"] for item in (await world.get("/catalogue/loans"))["items"]]
        assert titles.count("Tent") == 1


@pytest.mark.asyncio
async def test_one_property_alone_cannot_change_whose_dates_they_are(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        drill = await world.create("Drill")
        await world.lend(drill, "Anna", lent_on="2026-12-01", due_back="2026-12-20")
        lent = await world.properties(drill)

        refused = await world.commands(
            {"op": "set_property", "node": drill, "key": "lent_to", "value": "Tom"}, status=422
        )
        assert "Use lend" in refused["detail"]
        await world.commands({"op": "clear_property", "node": drill, "key": "lent_to"}, status=422)
        definitions = (await world.client.get("/api/v1/metadata/attribute-definitions")).json()
        definition = next(item for item in definitions if item["key"] == "lent_to")
        version = (await world.get(f"/nodes/{drill}"))["version"]
        pinned = {
            "expected_version": version,
            "expected_definition_id": definition["id"],
            "expected_definition_revision": definition["revision"],
        }
        path = f"/api/v1/nodes/{drill}/attributes/lent_to"
        put = await world.client.put(path, headers=world.headers, json={**pinned, "value": "Tom"})
        clear = await world.client.post(f"{path}/clear", headers=world.headers, json=pinned)
        assert (put.status_code, clear.status_code) == (422, 422), put.text + clear.text
        assert await world.properties(drill) == lent

        # Filling gaps keeps the name that is there, so it is not refused.
        filled = await world.commands(
            {
                "op": "set_property",
                "node": drill,
                "key": "lent_to",
                "value": "Tom",
                "only_if_empty": True,
            }
        )
        assert filled["results"][0]["kept_confirmed"] is True

        # A new date for the same person, and a borrower without any dates, mix nothing up.
        await world.commands(
            {"op": "set_property", "node": drill, "key": "due_back", "value": "2027-01-20"},
            {"op": "set_property", "node": drill, "key": "lent_to", "value": "Anna"},
        )
        await world.lend(drill, "Anna")
        await world.commands(
            {"op": "set_property", "node": drill, "key": "lent_to", "value": "Tom"},
        )
        assert await world.properties(drill) == {"lent_to": "Tom"}


@pytest.mark.asyncio
async def test_a_property_that_means_something_else_here_is_left_alone(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        await world.sql(
            "UPDATE attribute_definitions SET value_type = 'text' WHERE stable_key = 'due_back'"
        )
        drill = await world.create("Drill")
        await world.commands(
            {"op": "set_property", "node": drill, "key": "due_back", "value": "after the holidays"}
        )
        await world.commands(
            {"op": "lend", "node": drill, "lent_to": "Anna", "due_back": "2027-01-10"}, status=422
        )
        await world.lend(drill, "Anna")
        await world.commands({"op": "return", "node": drill})
        assert await world.properties(drill) == {"due_back": "after the holidays"}

        saw = await world.create("Saw")
        await world.lend(saw, "Anna", lent_on="2026-12-01")
        await world.merge(drill, saw)
        merged = await world.properties(drill)
        assert {key: merged.get(key) for key in LOAN_PROPERTY_KEYS} == {
            "due_back": "after the holidays",
            "lent_to": "Anna",
            "lent_on": "2026-12-01",
        }


@pytest.mark.asyncio
async def test_models_are_not_offered_the_loan(tmp_path: Path) -> None:
    async with _world(tmp_path) as world, world.app.state.session_factory() as session:
        item_kind = await session.scalar(
            text("SELECT id FROM node_kinds WHERE workspace_id = :id AND stable_key = 'item'"),
            {"id": world.workspace_id},
        )
        offered = {
            definition["key"]
            for definition in await _active_attribute_snapshots(
                session, world.workspace_id, item_kind
            )
        }
        named, _kinds, _categories = await _catalogue_vocabulary(
            session, world.workspace_id, item_kind
        )
        assert "warranty_until" in offered
        assert LOAN_PROPERTY_KEYS.isdisjoint(offered)
        assert LOAN_PROPERTY_KEYS.isdisjoint(named.split(", "))
