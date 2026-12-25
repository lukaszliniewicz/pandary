"""Totals of purchase prices and resale values, and the records behind them."""

from __future__ import annotations

import csv
import io
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AttributeDefinition,
    Collection,
    Node,
    NodeAttributeValue,
    NodeCollectionMembership,
    NodeLineageEvent,
    NodeTaxonValue,
    Taxon,
    Workspace,
)
from pandary.domain.attributes import normalized_attribute_parts
from pandary.domain.bootstrap import seed_workspace_defaults
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.asyncio,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


@dataclass
class World:
    app: Any
    client: httpx.AsyncClient
    headers: dict[str, str]
    workspace_id: uuid.UUID
    taxons: dict[str, uuid.UUID] = field(default_factory=dict)

    async def node(
        self,
        name: str | None,
        *,
        kind: str = "item",
        inside: uuid.UUID | None = None,
        holds: bool = False,
        paid: str | None = None,
        worth: str | None = None,
    ) -> uuid.UUID:
        response = await self.client.post(
            "/api/v1/nodes",
            headers=self.headers,
            json={
                "id": str(uuid.uuid7()),
                "operation_id": str(uuid.uuid7()),
                "kind_key": kind,
                "provisional_name": name,
                "parent_id": str(inside) if inside else None,
                "holds_items": holds,
            },
        )
        assert response.status_code == 201, response.text
        node_id = uuid.UUID(response.json()["id"])
        if paid:
            await self.money(node_id, "purchase_price", paid)
        if worth:
            await self.money(node_id, "resale_value", worth, basis="estimate")
        return node_id

    async def money(
        self, node_id: uuid.UUID, key: str, value: str, *, basis: str = "user_provided", **more: Any
    ) -> None:
        amount, currency = value.split()
        await self.value(
            node_id, key, {"amount": amount, "currency": currency, "basis": basis}, **more
        )

    async def value(
        self, node_id: uuid.UUID, key: str, value: object, *, review_state: str = "accepted"
    ) -> None:
        words, number, flag, day = normalized_attribute_parts(value)
        async with self.app.state.session_factory() as session, session.begin():
            definition_id = await session.scalar(
                select(AttributeDefinition.id).where(
                    AttributeDefinition.workspace_id == self.workspace_id,
                    AttributeDefinition.stable_key == key,
                    AttributeDefinition.retired_at.is_(None),
                )
            )
            assert definition_id is not None, key
            session.add(
                NodeAttributeValue(
                    id=uuid.uuid7(),
                    workspace_id=self.workspace_id,
                    node_id=node_id,
                    attribute_definition_id=definition_id,
                    value=value,
                    normalized_text=words,
                    numeric_value=number,
                    boolean_value=flag,
                    date_value=day,
                    source_kind="user" if review_state == "accepted" else "model",
                    review_state=review_state,
                    is_current=True,
                )
            )

    async def category(self, name: str, parent: str | None = None) -> None:
        async with self.app.state.session_factory() as session, session.begin():
            taxon = Taxon(
                id=uuid.uuid7(),
                workspace_id=self.workspace_id,
                parent_id=self.taxons[parent] if parent else None,
                stable_key=f"test-{name.lower()}",
                display_name=name,
                normalized_name=f"test {name.lower()}",
                revision=1,
                sort_order=1,
                origin="user",
                governance_state="governed",
            )
            session.add(taxon)
            self.taxons[name] = taxon.id

    async def categorise(self, node_id: uuid.UUID, *names: str) -> None:
        async with self.app.state.session_factory() as session, session.begin():
            session.add_all(
                NodeTaxonValue(
                    id=uuid.uuid7(),
                    workspace_id=self.workspace_id,
                    node_id=node_id,
                    taxon_id=self.taxons[name],
                    source_kind="user",
                    review_state="accepted",
                    is_current=True,
                )
                for name in names
            )

    async def collection(self, name: str, *node_ids: uuid.UUID, archived: bool = False) -> str:
        async with self.app.state.session_factory() as session, session.begin():
            collection = Collection(
                id=uuid.uuid7(),
                workspace_id=self.workspace_id,
                display_name=name,
                normalized_name=name.lower(),
                revision=1,
                archived_at=datetime.now(UTC) if archived else None,
            )
            session.add(collection)
            await session.flush()
            session.add_all(
                NodeCollectionMembership(
                    workspace_id=self.workspace_id, node_id=node_id, collection_id=collection.id
                )
                for node_id in node_ids
            )
        return str(collection.id)

    async def rename_price(self, name: str) -> None:
        """Give the property a new revision, as editing its name does."""

        async with self.app.state.session_factory() as session, session.begin():
            price = await session.scalar(
                select(AttributeDefinition).where(
                    AttributeDefinition.workspace_id == self.workspace_id,
                    AttributeDefinition.stable_key == "purchase_price",
                    AttributeDefinition.retired_at.is_(None),
                )
            )
            assert price is not None
            price.retired_at = datetime.now(UTC)
            await session.flush()
            session.add(
                AttributeDefinition(
                    id=uuid.uuid7(),
                    workspace_id=self.workspace_id,
                    stable_key="purchase_price",
                    revision=price.revision + 1,
                    display_name=name,
                    value_type="json",
                    value_schema=price.value_schema,
                    facetable=price.facetable,
                    searchable=price.searchable,
                    display_priority=price.display_priority,
                    is_system=price.is_system,
                )
            )

    async def retire(self, key: str) -> None:
        async with self.app.state.session_factory() as session, session.begin():
            await session.execute(
                update(AttributeDefinition)
                .where(
                    AttributeDefinition.workspace_id == self.workspace_id,
                    AttributeDefinition.stable_key == key,
                )
                .values(retired_at=datetime.now(UTC))
            )

    async def csv(self, **params: Any) -> list[dict[str, str]]:
        response = await self.client.get("/api/v1/export/records.csv", params=params)
        assert response.status_code == 200, response.text
        return list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))

    async def totals(self, **params: Any) -> dict[str, Any]:
        response = await self.client.get("/api/v1/catalogue/values", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    async def records(self, **params: Any) -> dict[str, Any]:
        response = await self.client.get("/api/v1/catalogue/values/records", params=params)
        assert response.status_code == 200, response.text
        return response.json()


@asynccontextmanager
async def _world(tmp_path: Path) -> AsyncIterator[World]:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    async with engine.begin() as connection:
        await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    await engine.dispose()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("value-totals-secret-that-is-long-enough"),
        )
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="https://test"
        ) as client,
    ):
        response = await client.post(
            "/api/v1/auth/bootstrap",
            json={
                "email": "values@example.test",
                "password": "a long value totals password",
                "workspace_name": "Values",
            },
        )
        assert response.status_code == 201, response.text
        body = response.json()
        yield World(
            app=app,
            client=client,
            headers={"X-CSRF-Token": body["csrf_token"]},
            workspace_id=uuid.UUID(body["workspace"]["id"]),
        )


def _amounts(row: dict[str, Any], key: str = "purchase_price") -> dict[str, str]:
    return {entry["currency"]: entry["amount"] for entry in row[key]["amounts"]}


def _rows(answer: dict[str, Any]) -> list[tuple[str, str | None, int, dict[str, str]]]:
    return [
        (group["kind"], group["name"], group["records"], _amounts(group))
        for group in answer["groups"]
    ]


async def test_totals_are_exact_per_currency_and_count_only_confirmed_values(
    tmp_path: Path,
) -> None:
    async with _world(tmp_path) as world:
        empty = await world.totals()
        assert empty["total"]["records"] == empty["missing"] == empty["suggested"] == 0
        assert empty["groups"] == []
        assert empty["columns"] == [
            {"key": "purchase_price", "name": "Purchase price"},
            {"key": "resale_value", "name": "Resale value"},
        ]

        # 0.1 + 0.2 is where a floating-point sum would go wrong.
        await world.node("Pen", paid="0.1 PLN")
        await world.node("Ink", paid="0.2 PLN", worth="0.0500 PLN")
        await world.node("Lens", paid="999999999999.9999 PLN")
        await world.node("Gift", worth="40 EUR")
        await world.node("Free", paid="0 EUR")
        # Neither a room nor a suggestion, an archived or a deleted record counts.
        await world.node("Room", kind="room")
        await world.node("Nothing known")
        waiting = await world.node("Suggested")
        await world.money(
            waiting, "resale_value", "70 PLN", basis="estimate", review_state="proposed"
        )
        both = await world.node("Paid, resale suggested", paid="5 PLN")
        await world.money(both, "resale_value", "3 PLN", basis="estimate", review_state="proposed")
        archived = await world.node("Archived", paid="1000 PLN")
        deleted = await world.node("Deleted", paid="1000 PLN")
        async with world.app.state.session_factory() as session, session.begin():
            now = datetime.now(UTC)
            await session.execute(update(Node).where(Node.id == archived).values(archived_at=now))
            await session.execute(update(Node).where(Node.id == deleted).values(deleted_at=now))

        answer = await world.totals()

        total = answer["total"]
        assert total["records"] == 6
        assert _amounts(total) == {"PLN": "1000000000005.2999", "EUR": "0"}
        assert total["purchase_price"]["amounts"][0]["currency"] == "PLN"
        assert (total["purchase_price"]["records"], total["purchase_price"]["estimates"]) == (5, 0)
        assert _amounts(total, "resale_value") == {"PLN": "0.0500", "EUR": "40"}
        assert (total["resale_value"]["records"], total["resale_value"]["estimates"]) == (2, 2)
        # A record with a price counts as suggested too while its resale value waits.
        assert (answer["missing"], answer["suggested"]) == (1, 2)
        await world.money(waiting, "purchase_price", "1 PLN", basis="evidence")
        assert (await world.totals())["suggested"] == 2
        assert [item["name"] for item in (await world.records(missing=True))["items"]] == [
            "Nothing known"
        ]


async def test_places_include_what_is_inside_them_and_themselves(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        house = await world.node("House", kind="room", holds=True)
        study = await world.node("Study", kind="room", inside=house)
        desk = await world.node("Desk", holds=True, inside=study, paid="300 PLN")
        await world.node("Camera", inside=desk, paid="1000 PLN")
        await world.node("Clock", inside=study, paid="50 EUR")
        await world.node("Garden", kind="room", holds=True)
        loose = await world.node("Loose", paid="7 PLN")

        top = await world.totals()
        assert _rows(top) == [
            ("group", "House", 3, {"PLN": "1300", "EUR": "50"}),
            ("rest", None, 1, {"PLN": "7"}),
        ]
        assert top["groups"][0]["id"] == str(house)
        assert (top["place"], top["overlapping"]) == ([], False)

        inside = await world.totals(location_id=study)
        assert _amounts(inside["total"]) == {"PLN": "1300", "EUR": "50"}
        assert _rows(inside) == [
            ("group", "Desk", 2, {"PLN": "1300"}),
            ("rest", None, 1, {"EUR": "50"}),
        ]
        assert [part["name"] for part in inside["place"]] == ["House", "Study"]

        within = await world.totals(location_id=desk)
        assert _rows(within) == [
            ("self", "Desk", 1, {"PLN": "300"}),
            ("rest", None, 1, {"PLN": "1000"}),
        ]

        # EUR comes first in no row, as it does not in the total.
        await world.node("Radio", inside=study, paid="2 PLN")
        study_rest = (await world.totals(location_id=study))["groups"][1]
        assert list(_amounts(study_rest)) == ["PLN", "EUR"]

        assert [r["name"] for r in (await world.records(location_id=study))["items"]] == [
            "Camera",
            "Clock",
            "Desk",
            "Radio",
        ]
        rest = await world.records(rest_of="place")
        assert ([r["node_id"] for r in rest["items"]], rest["total"]) == ([str(loose)], 1)
        rest = await world.records(rest_of="place", location_id=study)
        assert [r["name"] for r in rest["items"]] == ["Clock", "Radio"]


async def test_categories_and_collections_may_share_records(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        await world.category("Photo")
        await world.category("Lenses", "Photo")
        await world.category("Filters", "Photo")
        await world.category("Retro")
        lens = await world.node("Lens", paid="100 PLN")
        kit = await world.node("Kit", paid="10 PLN")
        bag = await world.node("Bag", paid="1 PLN")
        await world.categorise(lens, "Lenses", "Retro")
        await world.categorise(kit, "Lenses", "Filters")
        shelf = await world.collection("Shelf", lens, kit)
        await world.collection("Loan", lens)
        await world.collection("Old", bag, archived=True)

        top = await world.totals(group_by="category")
        assert _amounts(top["total"]) == {"PLN": "111"}
        # The kit has two categories below the same one and counts there once.
        assert _rows(top) == [
            ("group", "Photo", 2, {"PLN": "110"}),
            ("group", "Retro", 1, {"PLN": "100"}),
            ("rest", None, 1, {"PLN": "1"}),
        ]
        assert top["overlapping"] is True

        photo = await world.totals(group_by="category", category_id=world.taxons["Photo"])
        assert _amounts(photo["total"]) == {"PLN": "110"}
        assert _rows(photo) == [
            ("group", "Filters", 1, {"PLN": "10"}),
            ("group", "Lenses", 2, {"PLN": "110"}),
        ]
        lenses = await world.totals(group_by="category", category_id=world.taxons["Lenses"])
        assert _rows(lenses) == [("rest", None, 2, {"PLN": "110"})]
        assert [part["name"] for part in lenses["category"]] == ["Photo", "Lenses"]

        by_collection = await world.totals(group_by="collection")
        assert _rows(by_collection) == [
            ("group", "Loan", 1, {"PLN": "100"}),
            ("group", "Shelf", 2, {"PLN": "110"}),
            ("rest", None, 1, {"PLN": "1"}),
        ]
        one = await world.totals(group_by="collection", collection_id=shelf)
        assert _rows(one) == [("rest", None, 2, {"PLN": "110"})]
        assert one["collection"] == {"id": shelf, "name": "Shelf"}
        # Scopes narrow each other.
        assert (await world.totals(collection_id=shelf, category_id=world.taxons["Retro"]))[
            "total"
        ]["records"] == 1


async def test_records_have_what_an_insurer_asks_for(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        room = await world.node("Study", kind="room")
        camera = await world.node("camera", inside=room)
        await world.value(
            camera,
            "purchase_price",
            {
                "amount": "1200.50",
                "currency": "PLN",
                "basis": "evidence",
                "as_of": "2024-05-01",
                "notes": "With two batteries",
            },
        )
        await world.value(camera, "purchase_date", "2024-05-01")
        await world.value(camera, "serial_number", "SN-1")
        await world.value(camera, "brand", "Suggested brand", review_state="proposed")
        await world.node("Album", paid="1 PLN")
        await world.node(None, paid="2 PLN")

        answer = await world.records()

        assert (answer["total"], [item["name"] for item in answer["items"]]) == (
            3,
            ["Album", "camera", "Unidentified item"],
        )
        assert answer["items"][1] == {
            "node_id": str(camera),
            "name": "camera",
            "kind_key": "item",
            "kind_name": "Item",
            "code": answer["items"][1]["code"],
            "place": ["Study"],
            "representative_media_id": None,
            "brand": None,
            "model": None,
            "serial_number": "SN-1",
            "purchase_date": "2024-05-01",
            "purchase_price": {
                "amount": "1200.50",
                "currency": "PLN",
                "basis": "evidence",
                "as_of": "2024-05-01",
            },
            "resale_value": None,
        }
        page = await world.records(limit=1, offset=1)
        assert (page["total"], [item["name"] for item in page["items"]]) == (3, ["camera"])

        rows = await world.csv(valued=True, location_id=room)
        assert [(row["Name"], row["Purchase price"]) for row in rows] == [("camera", "1200.50")]
        assert len(await world.csv()) == 4


async def test_the_csv_has_the_amounts_that_count_and_no_others(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        camera = await world.node("Camera", paid="10 PLN")
        await world.money(
            camera, "resale_value", "5000 PLN", basis="estimate", review_state="proposed"
        )
        await world.rename_price("Paid")
        await world.money(camera, "purchase_price", "20 EUR")
        rug = await world.node("Rug", worth="70 PLN")

        totals = (await world.totals())["total"]
        rows = {row["Name"]: row for row in await world.csv(valued=True)}

        assert _amounts(totals) == {"EUR": "20"}
        assert _amounts(totals, "resale_value") == {"PLN": "70"}
        paid = [(row["Paid"], row["Paid currency"]) for row in rows.values()]
        assert sorted(paid) == [("", ""), ("20", "EUR")]
        assert rows["Camera"]["Resale value"] == rows["Camera"]["Resale value currency"] == ""
        assert rows["Rug"]["Resale value"] == "70"

        # The full export still has everything that is stored.
        full = {row["Name"]: row for row in await world.csv()}
        assert full["Camera"]["Resale value"] == "5000"

        await world.retire("resale_value")
        rows = {row["Name"]: row for row in await world.csv(valued=True)}
        assert set(rows) == {"Camera"}
        assert "Resale value" not in rows["Camera"]
        assert [item["node_id"] for item in (await world.records(missing=True))["items"]] == [
            str(rug)
        ]


async def test_merging_keeps_one_price_after_the_property_was_renamed(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        kept = await world.node("Camera", paid="10 PLN")
        await world.rename_price("Paid")
        merged = await world.node("Camera again", paid="20 EUR")
        versions = {
            node_id: (await world.client.get(f"/api/v1/nodes/{node_id}")).json()["version"]
            for node_id in (kept, merged)
        }
        response = await world.client.post(
            f"/api/v1/nodes/{kept}/merge",
            headers=world.headers,
            json={
                "operation_id": str(uuid.uuid7()),
                "expected_version": versions[kept],
                "sources": [{"id": str(merged), "expected_version": versions[merged]}],
            },
        )
        assert response.status_code == 200, response.text

        assert _amounts((await world.totals())["total"]) == {"PLN": "10"}
        async with world.app.state.session_factory() as session:
            event = await session.get(NodeLineageEvent, uuid.UUID(response.json()["event_id"]))
            assert event is not None
            assert "purchase_price" in {conflict["key"] for conflict in event.detail["conflicts"]}


async def test_a_retired_property_and_a_value_without_an_amount_do_not_count(
    tmp_path: Path,
) -> None:
    async with _world(tmp_path) as world:
        await world.node("Sold", worth="20 PLN")
        odd = await world.node("Odd")
        await world.value(odd, "purchase_price", {"amount": "a lot", "currency": "PLN"})
        revised = await world.node("Revised", paid="5 PLN")
        await world.retire("resale_value")
        await world.rename_price("What I paid")

        answer = await world.totals()

        assert answer["columns"] == [{"key": "purchase_price", "name": "What I paid"}]
        assert answer["total"]["records"] == 1
        assert _amounts(answer["total"]) == {"PLN": "5"}
        assert answer["total"]["resale_value"]["amounts"] == []
        assert [item["node_id"] for item in (await world.records())["items"]] == [str(revised)]
        assert {item["name"] for item in (await world.records(missing=True))["items"]} == {
            "Sold",
            "Odd",
        }


async def test_values_stay_within_the_workspace(tmp_path: Path) -> None:
    async with _world(tmp_path) as world:
        await world.node("Mine", paid="1 PLN")
        async with world.app.state.session_factory() as session, session.begin():
            owner_id = await session.scalar(
                select(Workspace.owner_account_id).where(Workspace.id == world.workspace_id)
            )
            other = Workspace(
                id=uuid.uuid7(), owner_account_id=owner_id, name="Other", slug="other-values"
            )
            session.add(other)
            await session.flush()
            await seed_workspace_defaults(session, other.id)
            item = await session.scalar(
                text("SELECT id FROM node_kinds WHERE workspace_id = :w AND stable_key = 'item'"),
                {"w": other.id},
            )
            theirs = Node(
                id=uuid.uuid7(),
                workspace_id=other.id,
                kind_id=item,
                provisional_name="Theirs",
                created_by_account_id=owner_id,
            )
            session.add(theirs)
        for params in (
            {"location_id": theirs.id},
            {"category_id": uuid.uuid7()},
            {"collection_id": uuid.uuid7()},
        ):
            response = await world.client.get("/api/v1/catalogue/values", params=params)
            assert response.status_code == 404, response.text
        assert (await world.records(location_id=theirs.id))["total"] == 0
        world.client.cookies.clear()
        for path in ("values", "values/records"):
            assert (await world.client.get(f"/api/v1/catalogue/{path}")).status_code == 401
