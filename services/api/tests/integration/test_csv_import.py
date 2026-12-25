from __future__ import annotations

import asyncio
import csv
import io
import json
import logging
import os
import threading
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import event, func, select, text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlalchemy.ext.asyncio import create_async_engine

import pandary.api.imports as imports_api
import pandary.db.models  # noqa: F401
import pandary.imports.apply as imports_apply
from pandary.config import Settings
from pandary.db.base import Base
from pandary.db.models import (
    AuditEvent,
    ChangeEvent,
    Collection,
    ContainmentEvent,
    Node,
    NodeCode,
    NodeTag,
    OutboxEvent,
    RecordCodeCounter,
    Tag,
    Taxon,
)
from pandary.main import create_app
from pandary.worker import _handle_event

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
OWNER_EMAIL = "csv-import-owner@example.test"
OWNER_PASSWORD = "a long csv import owner password"
MEMBER_EMAIL = "csv-import-member@example.test"
MEMBER_PASSWORD = "a long csv import member password"
SECRET = "csv-import-integration-secret"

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


def _app(tmp_path: Path, secret: str = SECRET) -> FastAPI:
    assert DATABASE_URL is not None
    return create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr(secret),
        )
    )


def _csv(headings: list[str], rows: list[list[str]], *, delimiter: str = ",") -> str:
    stream = io.StringIO(newline="")
    writer = csv.writer(stream, delimiter=delimiter, lineterminator="\n")
    writer.writerow(headings)
    writer.writerows(rows)
    return stream.getvalue()


async def _bootstrap(
    client: httpx.AsyncClient,
    *,
    email: str = OWNER_EMAIL,
    password: str = OWNER_PASSWORD,
    workspace_name: str = "CSV import",
) -> tuple[dict[str, str], uuid.UUID, uuid.UUID]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={"email": email, "password": password, "workspace_name": workspace_name},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return (
        {"X-CSRF-Token": body["csrf_token"]},
        uuid.UUID(body["workspace"]["id"]),
        uuid.UUID(body["account"]["id"]),
    )


@asynccontextmanager
async def _workspace(
    tmp_path: Path,
    *,
    secret: str = SECRET,
    email: str = OWNER_EMAIL,
    workspace_name: str = "CSV import",
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient, dict[str, str], uuid.UUID, uuid.UUID]]:
    await _truncate()
    app = _app(tmp_path, secret)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers, workspace_id, account_id = await _bootstrap(
                client, email=email, workspace_name=workspace_name
            )
            yield app, client, headers, workspace_id, account_id


def _multipart(
    content: str | bytes,
    options: dict[str, object] | None,
    *,
    filename: str = "list.csv",
) -> tuple[dict[str, str], dict[str, tuple[str, bytes, str]]]:
    data: dict[str, str] = {}
    if options is not None:
        data["options"] = json.dumps(options)
    body = content.encode("utf-8") if isinstance(content, str) else content
    files = {"file": (filename, body, "text/csv")}
    return data, files


async def _inspect(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    content: str | bytes,
    options: dict[str, object] | None = None,
) -> httpx.Response:
    data, files = _multipart(content, options)
    return await client.post(
        "/api/v1/import/records/inspect",
        headers=headers,
        data=data,
        files=files,
    )


async def _import(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    content: str | bytes,
    options: dict[str, object] | None = None,
    *,
    dry_run: bool | None = True,
) -> httpx.Response:
    data, files = _multipart(content, options)
    params: dict[str, str] | None = None
    if dry_run is not None:
        params = {"dry_run": "true" if dry_run else "false"}
    return await client.post(
        "/api/v1/import/records",
        headers=headers,
        data=data,
        files=files,
        params=params,
    )


async def _create_node(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    name: str,
    kind_key: str = "item",
    parent_id: uuid.UUID | None = None,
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
            "parent_id": str(parent_id) if parent_id is not None else None,
            "holds_items": holds_items,
        },
    )
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json())


async def _get_node(
    client: httpx.AsyncClient, headers: dict[str, str], node_id: uuid.UUID
) -> dict[str, Any]:
    response = await client.get(f"/api/v1/nodes/{node_id}", headers=headers)
    assert response.status_code == 200, response.text
    return cast(dict[str, Any], response.json())


async def _named_node(app: FastAPI, workspace_id: uuid.UUID, name: str) -> Node:
    async with app.state.session_factory() as session:
        node = await session.scalar(
            select(Node).where(
                Node.workspace_id == workspace_id,
                Node.provisional_name == name,
            )
        )
        assert node is not None, name
        return node


async def _table_counts(app: FastAPI) -> dict[str, int]:
    counts: dict[str, int] = {}
    async with app.state.session_factory() as session:
        for table_name in sorted(Base.metadata.tables):
            value = await session.scalar(text(f'SELECT COUNT(*) FROM "{table_name}"'))
            counts[table_name] = int(value or 0)
    return counts


async def _command_response(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    commands: list[dict[str, object]],
) -> httpx.Response:
    operation_id = str(uuid.uuid7())
    body = json.dumps(
        {"operation_id": operation_id, "dry_run": False, "commands": commands},
        default=str,
    )
    return await client.post(
        "/api/v1/catalogue/commands",
        headers={
            **headers,
            "Idempotency-Key": operation_id,
            "Content-Type": "application/json",
        },
        content=body,
    )


async def _command(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    commands: list[dict[str, object]],
) -> None:
    response = await _command_response(client, headers, commands)
    assert response.status_code == 200, response.text


async def _wait_until_done_or_lock_waiter(
    app: FastAPI,
    task: asyncio.Task[httpx.Response],
    *,
    max_wait: float = 5.0,
) -> None:
    """Wait until the concurrent request finished or queued behind a lock."""

    deadline = time.monotonic() + max_wait
    while time.monotonic() < deadline:
        if task.done():
            return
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
    raise AssertionError("the concurrent request neither finished nor waited for a lock")


def _create_category(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    stable_key: str,
    display_name: str,
    parent_id: uuid.UUID | None = None,
) -> Any:
    return client.post(
        "/api/v1/metadata/categories",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "parent_id": str(parent_id) if parent_id is not None else None,
            "stable_key": stable_key,
            "display_name": display_name,
        },
    )


@pytest.mark.asyncio
async def test_inspect_detects_encoding_delimiter_samples_and_suggestions(
    tmp_path: Path,
) -> None:
    async with _workspace(tmp_path) as (_app_instance, client, headers, _ws, _account):
        content = (
            "ID;Code;Name;Name;Place;Purchase price;Purchase price currency;Created\r\n"
            "lamp-1;A-1;Żółw;Other;Łódź;12,5;PLN;2026-01-01\r\n"
        ).encode("windows-1250")
        response = await _inspect(client, headers, content)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["encoding"] == "windows-1250"
        assert body["delimiter"] == ";"
        assert body["decimal_comma"] is True
        assert body["row_count"] == 1
        columns = body["columns"]
        assert [column["index"] for column in columns] == list(range(8))
        assert columns[0]["target"] == "id"
        assert columns[2]["samples"] == ["Żółw"]
        assert columns[2]["target"] == "name"
        assert columns[3]["target"] is None
        assert columns[5]["target"] == "property:purchase_price"
        assert columns[6]["target"] == "unit:purchase_price"
        assert columns[7]["target"] is None

        chosen = await _inspect(
            client,
            headers,
            "Name,Notes\nLamp,ok\n",
            options={"encoding": "utf-8", "delimiter": ","},
        )
        assert chosen.status_code == 200, chosen.text
        assert chosen.json()["delimiter"] == ","

        invalid = await _inspect(
            client,
            headers,
            "Name\nLamp\n",
            options={"unknown": True},
        )
        assert invalid.status_code == 422


@pytest.mark.asyncio
async def test_complete_row_matches_node_detail_and_writes_events(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        collection = await client.post(
            "/api/v1/collections",
            headers=headers,
            json={"display_name": "Workshop"},
        )
        assert collection.status_code == 201, collection.text
        headings = [
            "ID",
            "Code",
            "Name",
            "Kind",
            "Description",
            "Place",
            "Category",
            "Tags",
            "Collections",
            "Colour",
            "Quantity",
            "Purchase price",
            "Purchase price currency",
            "Purchase date",
        ]
        rows = [
            [
                "lamp-1",
                "A-1",
                "Brass lamp",
                "Item",
                "Old brass lamp\nwith shade",
                "Home > Garage",
                "Tools",
                "red; fragile",
                "Workshop",
                "Red",
                "2",
                "12,5",
                "PLN",
                "22.12.2026",
            ]
        ]
        columns = dict(
            enumerate(
                [
                    "id",
                    "code",
                    "name",
                    "kind",
                    "description",
                    "place",
                    "category",
                    "tags",
                    "collections",
                    "property:colour",
                    "property:quantity",
                    "property:purchase_price",
                    "unit:purchase_price",
                    "property:purchase_date",
                ]
            )
        )
        content = _csv(headings, rows, delimiter=";")
        response = await _import(
            client,
            headers,
            content,
            {
                "encoding": "utf-8",
                "delimiter": ";",
                "decimal_comma": True,
                "columns": columns,
                "create_places": True,
                "create_categories": False,
                "create_collections": False,
                "tag_all": "import-batch",
            },
            dry_run=False,
        )
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["dry_run"] is False
        assert report["applied"] is True
        assert report["rows"] == 1
        assert report["created"] == 1
        assert report["failed"] == 0
        assert report["new_places"] == ["Home", "Home > Garage"]
        assert sorted(report["new_tags"], key=str.casefold) == [
            "fragile",
            "import-batch",
            "red",
        ]
        node_id = uuid.uuid5(workspace_id, "csv-id:lamp-1")
        detail = await _get_node(client, headers, node_id)
        assert detail["provisional_name"] == "Brass lamp"
        assert detail["description"] == "Old brass lamp\nwith shade"
        assert detail["kind"]["key"] == "item"
        assert detail["code"] == "A-1"
        assert detail["record_state"] == "ready"
        assert detail["version"] == 1
        assert detail["properties"] == {}
        assert [part["name"] for part in detail["breadcrumb"]] == [
            "Home",
            "Garage",
            "Brass lamp",
        ]
        assert [item["display_name"] for item in detail["collections"]] == ["Workshop"]
        assert sorted(tag["name"] for tag in detail["tags"]) == [
            "fragile",
            "import-batch",
            "red",
        ]
        assert [item["full_path"] for item in detail["taxons"]] == [["Tools"]]
        attributes = {item["key"]: item for item in detail["attributes"]}
        assert attributes["colour"]["value"] == "Red"
        assert attributes["colour"]["source_kind"] == "user"
        assert attributes["colour"]["review_state"] == "accepted"
        assert attributes["quantity"]["value"] == 2
        assert attributes["purchase_price"]["value"] == {
            "amount": "12.5",
            "currency": "PLN",
            "basis": "user_provided",
        }
        assert attributes["purchase_price"]["source_kind"] == "user"
        assert attributes["purchase_price"]["review_state"] == "accepted"
        assert attributes["purchase_date"]["value"] == "2026-12-22"

        async with app.state.session_factory() as session:
            containment = list(
                await session.scalars(
                    select(ContainmentEvent).where(
                        ContainmentEvent.workspace_id == workspace_id,
                        ContainmentEvent.node_id == node_id,
                    )
                )
            )
            assert len(containment) == 1
            assert containment[0].reason == "CSV import"
            assert containment[0].new_parent_id is not None
            created_events = list(
                await session.scalars(
                    select(ChangeEvent).where(
                        ChangeEvent.workspace_id == workspace_id,
                        ChangeEvent.entity_id == node_id,
                        ChangeEvent.operation == "created",
                    )
                )
            )
            assert len(created_events) == 1
            assert created_events[0].operation_id == containment[0].operation_id
            outbox = list(
                await session.scalars(
                    select(OutboxEvent).where(
                        OutboxEvent.workspace_id == workspace_id,
                        OutboxEvent.aggregate_id == node_id,
                        OutboxEvent.topic == "catalogue.project",
                    )
                )
            )
            assert len(outbox) == 1
            audit = await session.scalar(
                select(AuditEvent).where(
                    AuditEvent.workspace_id == workspace_id,
                    AuditEvent.action == "records.imported",
                )
            )
            assert audit is not None
            assert audit.detail["created"] == 1
            assert "Brass" not in json.dumps(audit.detail)
            assert "list.csv" not in json.dumps(audit.detail)


@pytest.mark.asyncio
async def test_dry_run_default_writes_nothing_and_report_shows_the_plan(
    tmp_path: Path,
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        content = _csv(["Name", "Place"], [["Lamp", "Attic > Loft"]])
        before = await _table_counts(app)
        response = await _import(
            client,
            headers,
            content,
            {"columns": {0: "name", 1: "place"}},
            dry_run=None,
        )
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["dry_run"] is True
        assert report["applied"] is False
        assert report["created"] == 1
        assert report["new_places"] == ["Attic", "Attic > Loft"]
        after = await _table_counts(app)
        assert after == before
        async with app.state.session_factory() as session:
            count = await session.scalar(
                select(func.count(Node.id)).where(Node.workspace_id == workspace_id)
            )
            assert count == 0


@pytest.mark.asyncio
async def test_same_file_twice_and_file_extended_by_one_row(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        options = {"columns": {0: "name", 1: "description"}, "tag_all": "batch one"}
        first = _csv(["Name", "Description"], [["Lamp", "first"], ["Chair", "second"]])
        response = await _import(client, headers, first, options, dry_run=False)
        assert response.status_code == 200, response.text
        assert response.json()["created"] == 2
        assert response.json()["new_tags"] == ["batch one"]

        again = await _import(
            client,
            headers,
            first,
            {"columns": {0: "name", 1: "description"}, "tag_all": "different tag"},
            dry_run=False,
        )
        assert again.status_code == 200, again.text
        report = again.json()
        assert report["existing"] == 2
        assert report["created"] == 0
        assert report["new_tags"] == []

        extended = _csv(
            ["Name", "Description"],
            [["Lamp", "first"], ["Chair", "second"], ["Table", "third"]],
        )
        third = await _import(client, headers, extended, options, dry_run=False)
        assert third.status_code == 200, third.text
        extended_report = third.json()
        assert extended_report["existing"] == 2
        assert extended_report["created"] == 1
        async with app.state.session_factory() as session:
            nodes = list(
                await session.scalars(select(Node).where(Node.workspace_id == workspace_id))
            )
            assert sorted(node.provisional_name or "" for node in nodes) == [
                "Chair",
                "Lamp",
                "Table",
            ]
            lamp = next(node for node in nodes if node.provisional_name == "Lamp")
            assert lamp.description == "first"


@pytest.mark.asyncio
async def test_two_equal_rows_are_two_records_and_a_deleted_record_is_reported(
    tmp_path: Path,
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        deleted = await _create_node(client, headers, name="Gone")
        tombstone = await client.post(
            f"/api/v1/nodes/{deleted['id']}/tombstone",
            headers=headers,
            params={"expected_version": 1},
        )
        assert tombstone.status_code == 200, tombstone.text
        response = await _import(
            client,
            headers,
            _csv(["ID", "Name"], [[deleted["id"], "Gone"], ["", "Twin"], ["", "Twin"]]),
            {"columns": {0: "id", 1: "name"}},
            dry_run=False,
        )
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["rows"] == 3
        assert report["deleted"] == 1
        assert report["created"] == 2
        assert report["failed"] == 0
        info = [issue for issue in report["issues"] if issue["level"] == "info"]
        assert len(info) == 1
        assert "deleted" in info[0]["message"]
        async with app.state.session_factory() as session:
            names = list(
                await session.scalars(
                    select(Node.provisional_name).where(
                        Node.workspace_id == workspace_id,
                        Node.provisional_name == "Twin",
                    )
                )
            )
            assert sorted(names) == ["Twin", "Twin"]


@pytest.mark.asyncio
async def test_places_from_file_workspace_and_new_levels(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        home = await _create_node(client, headers, name="Home", kind_key="place")
        garage = await _create_node(
            client, headers, name="Garage", kind_key="room", parent_id=uuid.UUID(home["id"])
        )
        existing = await _create_node(client, headers, name="Existing")
        content = _csv(
            ["ID", "Name", "Place"],
            [
                [existing["id"], "Existing", "Ghost"],
                ["", "Book", "Home > Garage > Shelf"],
                ["", "Shelf", "Home > Garage"],
                ["", "Lamp", "Attic > Loft"],
                ["", "Crate", "home > garage"],
            ],
        )
        response = await _import(
            client,
            headers,
            content,
            {"columns": {0: "id", 1: "name", 2: "place"}, "create_places": True},
            dry_run=False,
        )
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["existing"] == 1
        assert report["created"] == 4
        assert report["failed"] == 0
        assert report["new_places"] == ["Attic", "Attic > Loft"]
        shelf = await _named_node(app, workspace_id, "Shelf")
        book = await _named_node(app, workspace_id, "Book")
        crate = await _named_node(app, workspace_id, "Crate")
        loft = await _named_node(app, workspace_id, "Loft")
        attic = await _named_node(app, workspace_id, "Attic")
        assert shelf.holds_items is True
        assert book.parent_id == shelf.id
        assert shelf.parent_id == uuid.UUID(garage["id"])
        assert crate.parent_id == uuid.UUID(garage["id"])
        assert loft.parent_id == attic.id
        assert attic.parent_id is None
        shelf_detail = await _get_node(client, headers, shelf.id)
        assert shelf_detail["is_container"] is True
        assert shelf_detail["holds_items"] is True
        ghost_count = await session_scalar(
            app,
            select(func.count(Node.id)).where(
                Node.workspace_id == workspace_id, Node.provisional_name == "Ghost"
            ),
        )
        assert ghost_count == 0


async def session_scalar(app: FastAPI, statement: Any) -> Any:
    async with app.state.session_factory() as session:
        return await session.scalar(statement)


@pytest.mark.asyncio
async def test_ambiguous_place_and_place_that_holds_nothing_are_errors(
    tmp_path: Path,
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        await _create_node(client, headers, name="Shared", kind_key="place")
        await _create_node(client, headers, name="Shared", kind_key="place")
        await _create_node(client, headers, name="Plain", kind_key="item")
        ambiguous = await _import(
            client,
            headers,
            _csv(["Name", "Place"], [["Lamp", "Shared"]]),
            {"columns": {0: "name", 1: "place"}},
        )
        assert ambiguous.status_code == 200
        report = ambiguous.json()
        assert report["failed"] == 1
        assert any("Shared" in issue["message"] for issue in report["issues"])
        not_container = await _import(
            client,
            headers,
            _csv(["Name", "Place"], [["Lamp", "Plain"]]),
            {"columns": {0: "name", 1: "place"}},
        )
        assert not_container.status_code == 200
        assert any("holds nothing" in issue["message"] for issue in not_container.json()["issues"])
        async with app.state.session_factory() as session:
            count = await session.scalar(
                select(func.count(Node.id)).where(
                    Node.workspace_id == workspace_id, Node.provisional_name == "Lamp"
                )
            )
            assert count == 0


@pytest.mark.asyncio
async def test_every_row_error_returns_422_with_report_and_writes_nothing(
    tmp_path: Path,
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, _workspace_id, _account):
        archived_kind = await client.post(
            "/api/v1/nodes/kinds",
            headers=headers,
            json={
                "stable_key": "retired-kind",
                "display_name": "Retired kind",
                "icon": "package",
            },
        )
        assert archived_kind.status_code == 201, archived_kind.text
        archived_kind_id = archived_kind.json()["id"]
        archive_kind = await client.post(
            f"/api/v1/nodes/kinds/{archived_kind_id}/archive",
            headers=headers,
            json={"expected_version": 1},
        )
        assert archive_kind.status_code == 200, archive_kind.text

        old_category = await _create_category(
            client, headers, stable_key="old-cat", display_name="Old cat"
        )
        assert old_category.status_code == 201, old_category.text
        archive_category = await client.post(
            f"/api/v1/metadata/categories/{old_category.json()['id']}/archive",
            headers=headers,
            json={"expected_revision": 1},
        )
        assert archive_category.status_code == 200, archive_category.text

        left = await _create_category(client, headers, stable_key="left", display_name="Left")
        right = await _create_category(client, headers, stable_key="right", display_name="Right")
        assert left.status_code == 201 and right.status_code == 201
        for parent_key, parent_body in (("left", left.json()), ("right", right.json())):
            child = await _create_category(
                client,
                headers,
                stable_key=f"{parent_key}-twin",
                display_name="Twin",
                parent_id=uuid.UUID(parent_body["id"]),
            )
            assert child.status_code == 201, child.text

        old_collection = await client.post(
            "/api/v1/collections",
            headers=headers,
            json={"display_name": "Old shelf"},
        )
        assert old_collection.status_code == 201, old_collection.text
        archive_collection = await client.post(
            f"/api/v1/collections/{old_collection.json()['id']}/archive",
            headers=headers,
            json={"expected_revision": 1},
        )
        assert archive_collection.status_code == 200, archive_collection.text

        plain = await _create_node(client, headers, name="Plain item")
        await _create_node(client, headers, name="Taken code owner", kind_key="box")
        await _command(
            client,
            headers,
            [{"op": "set_code", "node": plain["id"], "code": "TAKEN"}],
        )

        headings = [
            "ID",
            "Code",
            "Name",
            "Kind",
            "Description",
            "Place",
            "Category",
            "Tags",
            "Collections",
            "Quantity",
            "Purchase price",
            "Purchase price currency",
            "Purchase date",
            "Dimensions",
        ]
        rows = [
            [
                "dup",
                "DUP",
                "One",
                "Item",
                "",
                "",
                "Old cat",
                "",
                "Old shelf",
                "many",
                "12",
                "",
                "22/12/2026",
                "{}",
            ],
            [
                "dup",
                "DUP",
                "",
                "Retired kind",
                "",
                "Plain item",
                "Twin",
                "x" * 161,
                "Missing shelf",
                "2",
                "-5",
                "US",
                "2026-12-22",
                "{}",
            ],
            [
                "",
                "TAKEN",
                "Three",
                "Item",
                "",
                "",
                "",
                "",
                "",
                "2",
                "1",
                "PLN",
                "2026-12-22",
                "{}",
            ],
            [
                "",
                "bad code!",
                "N" * 321,
                "Item",
                "",
                "",
                "",
                "",
                "",
                "2",
                "1",
                "PLN",
                "2026-12-22",
                "{}",
            ],
            [
                "",
                "",
                "Five",
                "No such kind",
                "",
                "",
                "",
                "",
                "",
                "2",
                "1",
                "PLN",
                "2026-12-22",
                "{}",
            ],
        ]
        content = _csv(headings, rows, delimiter=";")
        columns = {
            0: "id",
            1: "code",
            2: "name",
            3: "kind",
            4: "description",
            5: "place",
            6: "category",
            7: "tags",
            8: "collections",
            9: "property:quantity",
            10: "property:purchase_price",
            11: "unit:purchase_price",
            12: "property:purchase_date",
            13: "property:dimensions",
        }
        before = await _table_counts(app)
        dry = await _import(
            client,
            headers,
            content,
            {"columns": columns, "create_places": True},
            dry_run=True,
        )
        assert dry.status_code == 200, dry.text
        dry_report = dry.json()
        assert dry_report["failed"] == 5
        assert dry_report["created"] == 0
        assert dry_report["applied"] is False

        real = await _import(
            client,
            headers,
            content,
            {"columns": columns, "create_places": True},
            dry_run=False,
        )
        assert real.status_code == 422, real.text
        body = real.json()
        assert "detail" in body
        report = body["detail"]
        assert report["dry_run"] is False
        assert report["applied"] is False
        assert report["failed"] == 5
        assert report["created"] == 0
        issues = report["issues"]
        assert all(issue["level"] == "error" for issue in issues)
        assert [issue["level"] for issue in issues] == sorted(
            [issue["level"] for issue in issues], key=lambda value: {"error": 0}[value]
        )
        messages = [issue["message"] for issue in issues]
        assert sum("cannot be imported from a CSV file" in message for message in messages) == 1
        assert any(
            "22/12/2026" in message and "2026-12-22 or 22.12.2026" in message
            for message in messages
        )
        assert any("holds nothing" in message for message in messages)
        assert any("archived" in message and "Old cat" in message for message in messages)
        assert any("archived" in message and "Old shelf" in message for message in messages)
        assert any("Twin" in message and "More than one" in message for message in messages)
        assert any("not a number" in message for message in messages)
        assert any("needs a currency" in message for message in messages)
        assert any("three-letter currency" in message for message in messages)
        assert any("not a valid code" in message for message in messages)
        assert any("already in use" in message for message in messages)
        assert any("more than one row" in message for message in messages)
        assert any("archived" in message and "Retired kind" in message for message in messages)
        assert any("Unknown kind" in message for message in messages)
        assert any("longer than 320" in message for message in messages)
        assert any("161" in message or "160" in message for message in messages)
        assert any("Unknown collection" in message for message in messages)
        assert any(issue["column"] == "Dimensions" and issue["row"] == 1 for issue in issues)
        assert sum(issue["column"] == "Dimensions" for issue in issues) == 1
        row_two = [issue for issue in issues if issue["row"] == 2]
        assert len(row_two) >= 6
        after = await _table_counts(app)
        assert after == before


@pytest.mark.asyncio
async def test_codes_prices_categories_collections_and_tag_all(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        await _create_node(client, headers, name="Taken owner", kind_key="box")
        await _command(
            client,
            headers,
            [
                {
                    "op": "set_code",
                    "node": (await _named_node(app, workspace_id, "Taken owner")).id,
                    "code": "TAKEN",
                }
            ],
        )
        retire_node = await _create_node(client, headers, name="Retire owner")
        await _command(
            client,
            headers,
            [{"op": "set_code", "node": retire_node["id"], "code": "OLD"}],
        )
        await _command(client, headers, [{"op": "clear_code", "node": retire_node["id"]}])

        headings = [
            "Name",
            "Kind",
            "Code",
            "Category",
            "Collections",
            "Tags",
            "Purchase price",
            "Purchase price currency",
        ]
        rows = [
            ["Lamp A", "Item", "MY-CODE", "Garden > Seeds", "Bins", "tag one", "12,5", "EUR"],
            ["Lamp B", "Item", "", "garden", "Bins", "tag one", "0", "PLN"],
            ["Box C", "Box", "", "", "", "", "", ""],
        ]
        options = {
            "delimiter": ";",
            "decimal_comma": True,
            "columns": {
                0: "name",
                1: "kind",
                2: "code",
                3: "category",
                4: "collections",
                5: "tags",
                6: "property:purchase_price",
                7: "unit:purchase_price",
            },
            "create_categories": True,
            "create_collections": True,
            "tag_all": "imported set",
        }
        response = await _import(
            client, headers, _csv(headings, rows, delimiter=";"), options, dry_run=False
        )
        assert response.status_code == 200, response.text
        report = response.json()
        assert report["created"] == 3
        assert report["new_categories"] == ["Garden", "Garden > Seeds"]
        assert report["new_collections"] == ["Bins"]
        assert sorted(report["new_tags"], key=str.casefold) == [
            "imported set",
            "tag one",
        ]
        lamp_a = await _named_node(app, workspace_id, "Lamp A")
        lamp_b = await _named_node(app, workspace_id, "Lamp B")
        box_c = await _named_node(app, workspace_id, "Box C")
        detail_a = await _get_node(client, headers, lamp_a.id)
        detail_b = await _get_node(client, headers, lamp_b.id)
        detail_c = await _get_node(client, headers, box_c.id)
        assert detail_a["code"] == "MY-CODE"
        assert detail_b["code"] is None
        assert detail_c["code"] == "2"
        assert [item["full_path"] for item in detail_a["taxons"]] == [["Garden", "Seeds"]]
        assert [item["full_path"] for item in detail_b["taxons"]] == [["Garden"]]
        assert [item["display_name"] for item in detail_a["collections"]] == ["Bins"]
        attributes_a = {item["key"]: item for item in detail_a["attributes"]}
        assert attributes_a["purchase_price"]["value"]["amount"] == "12.5"
        assert attributes_a["purchase_price"]["value"]["currency"] == "EUR"
        assert sorted(tag["name"] for tag in detail_a["tags"]) == ["imported set", "tag one"]
        assert [tag["name"] for tag in detail_c["tags"]] == ["imported set"]

        async with app.state.session_factory() as session:
            categories = list(
                await session.scalars(select(Taxon).where(Taxon.workspace_id == workspace_id))
            )
            by_key = {item.stable_key: item for item in categories}
            assert by_key["garden"].origin == "user"
            assert by_key["garden"].revision == 1
            assert by_key["seeds"].parent_id == by_key["garden"].id
            collections = list(
                await session.scalars(
                    select(Collection).where(Collection.workspace_id == workspace_id)
                )
            )
            assert sorted(item.display_name for item in collections) == ["Bins"]
            category_audits = list(
                await session.scalars(
                    select(AuditEvent).where(
                        AuditEvent.workspace_id == workspace_id,
                        AuditEvent.action == "category.created",
                    )
                )
            )
            assert len(category_audits) == 2
            collection_audits = list(
                await session.scalars(
                    select(AuditEvent).where(
                        AuditEvent.workspace_id == workspace_id,
                        AuditEvent.action == "collection.created",
                    )
                )
            )
            assert len(collection_audits) == 1
            collection_changes = list(
                await session.scalars(
                    select(ChangeEvent).where(
                        ChangeEvent.workspace_id == workspace_id,
                        ChangeEvent.entity_type == "collection",
                        ChangeEvent.operation == "created",
                    )
                )
            )
            assert len(collection_changes) == 1
            tags = list(await session.scalars(select(Tag).where(Tag.workspace_id == workspace_id)))
            assert sorted(tag.normalized_name for tag in tags) == ["imported set", "tag one"]
            tag_links = list(
                await session.scalars(select(NodeTag).where(NodeTag.workspace_id == workspace_id))
            )
            assert len(tag_links) == 5
            counters = list(
                await session.scalars(
                    select(RecordCodeCounter).where(RecordCodeCounter.workspace_id == workspace_id)
                )
            )
            assert any(counter.prefix_key == "" and counter.next_value == 3 for counter in counters)

        error_content = _csv(
            ["Name", "Code"],
            [
                ["Invalid", "bad code!"],
                ["Taken", "TAKEN"],
                ["Retired", "OLD"],
                ["Dup one", "DUP"],
                ["Dup two", "dup"],
            ],
        )
        errors = await _import(
            client,
            headers,
            error_content,
            {"columns": {0: "name", 1: "code"}},
            dry_run=True,
        )
        assert errors.status_code == 200, errors.text
        error_report = errors.json()
        assert error_report["failed"] == 5
        assert error_report["created"] == 0
        error_messages = [issue["message"] for issue in error_report["issues"]]
        assert any("not a valid code" in message for message in error_messages)
        assert any("already in use" in message and "TAKEN" in message for message in error_messages)
        assert any("already in use" in message and "OLD" in message for message in error_messages)
        assert sum("more than one row" in message for message in error_messages) == 2


@pytest.mark.asyncio
async def test_another_workspace_is_neither_read_nor_written(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_a, _account):
        created_workspace = await client.post(
            "/api/v1/identity/workspaces",
            headers=headers,
            json={"name": "Second workspace", "slug": "second-workspace"},
        )
        assert created_workspace.status_code == 201, created_workspace.text
        workspace_b = uuid.UUID(created_workspace.json()["id"])
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as other:
            login = await other.post(
                "/api/v1/auth/login",
                json={
                    "email": OWNER_EMAIL,
                    "password": OWNER_PASSWORD,
                    "workspace_slug": "second-workspace",
                    "client_kind": "web",
                },
            )
            assert login.status_code == 200, login.text
            other_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
            b_node = await _create_node(other, other_headers, name="Secret of B", kind_key="item")
            b_place = await _create_node(other, other_headers, name="Place of B", kind_key="place")
            content = _csv(
                ["ID", "Name", "Place"],
                [
                    [b_node["id"], "Imported with B id", "Place of B"],
                    ["", "Imported plain", "Place of B"],
                ],
            )
            response = await _import(
                client,
                headers,
                content,
                {"columns": {0: "id", 1: "name", 2: "place"}, "create_places": True},
                dry_run=False,
            )
            assert response.status_code == 200, response.text
            report = response.json()
            assert report["created"] == 2
            assert report["existing"] == 0
            assert report["new_places"] == ["Place of B"]
            async with app.state.session_factory() as session:
                a_nodes = list(
                    await session.scalars(select(Node).where(Node.workspace_id == workspace_a))
                )
                b_nodes = list(
                    await session.scalars(select(Node).where(Node.workspace_id == workspace_b))
                )
                assert len(a_nodes) == 3
                assert sorted(node.provisional_name or "" for node in b_nodes) == [
                    "Place of B",
                    "Secret of B",
                ]
                b_node_row = next(
                    node for node in b_nodes if node.provisional_name == "Secret of B"
                )
                assert b_node_row.id == uuid.UUID(b_node["id"])
                assert b_node_row.id not in {node.id for node in a_nodes}
                b_place_row = next(
                    node for node in b_nodes if node.provisional_name == "Place of B"
                )
                assert b_place_row.id == uuid.UUID(b_place["id"])
                assert all(node.parent_id != b_place_row.id for node in a_nodes)


@pytest.mark.asyncio
async def test_two_identical_imports_at_the_same_time_create_each_record_once(
    tmp_path: Path,
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        content = _csv(["Name"], [["Lamp"], ["Chair"]])
        options = {"columns": {0: "name"}, "tag_all": "concurrent"}
        first, second = await asyncio.gather(
            _import(client, headers, content, options, dry_run=False),
            _import(client, headers, content, options, dry_run=False),
        )
        assert first.status_code == 200, first.text
        assert second.status_code == 200, second.text
        created = first.json()["created"] + second.json()["created"]
        existing = first.json()["existing"] + second.json()["existing"]
        assert created == 2
        assert existing == 2
        async with app.state.session_factory() as session:
            nodes = list(
                await session.scalars(select(Node).where(Node.workspace_id == workspace_id))
            )
            assert sorted(node.provisional_name or "" for node in nodes) == ["Chair", "Lamp"]
            tags = list(await session.scalars(select(Tag).where(Tag.workspace_id == workspace_id)))
            assert [tag.name for tag in tags] == ["concurrent"]


@pytest.mark.asyncio
async def test_import_authorization_requires_admin_csrf_and_browser_session(
    tmp_path: Path,
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, _workspace_id, _account):
        content = _csv(["Name"], [["Lamp"]])
        options = {"columns": {0: "name"}}
        member = await client.post(
            "/api/v1/identity/members",
            headers=headers,
            json={
                "email": MEMBER_EMAIL,
                "temporary_password": MEMBER_PASSWORD,
                "role": "member",
                "must_change_password": False,
            },
        )
        assert member.status_code == 201, member.text

        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as member_client:
            login = await member_client.post(
                "/api/v1/auth/login",
                json={
                    "email": MEMBER_EMAIL,
                    "password": MEMBER_PASSWORD,
                    "client_kind": "web",
                },
            )
            assert login.status_code == 200, login.text
            member_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
            assert (
                await _inspect(member_client, member_headers, content, options)
            ).status_code == 403
            assert (
                await _import(member_client, member_headers, content, options)
            ).status_code == 403

        created_token = await client.post(
            "/api/v1/integrations",
            headers=headers,
            json={
                "name": "Import bearer",
                "scopes": ["catalogue:read", "catalogue:write"],
            },
        )
        assert created_token.status_code == 201, created_token.text
        token = created_token.json()["access_token"]
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as bearer:
            bearer_headers = {"Authorization": f"Bearer {token}"}
            refused_inspect = await _inspect(bearer, bearer_headers, content, options)
            assert refused_inspect.status_code == 403, refused_inspect.text
            assert refused_inspect.json()["detail"]["code"] == "integration_scope_required"
            refused_import = await _import(bearer, bearer_headers, content, options)
            assert refused_import.status_code == 403, refused_import.text

        async with httpx.AsyncClient(transport=transport, base_url="http://test") as anonymous:
            assert (await _inspect(anonymous, {}, content, options)).status_code == 401
            assert (await _import(anonymous, {}, content, options)).status_code == 401

        missing_csrf = await _import(client, {}, content, options)
        assert missing_csrf.status_code == 403
        assert missing_csrf.json()["detail"] == "CSRF token required"


async def _project(app: FastAPI, workspace_id: uuid.UUID) -> None:
    """What the worker does after an import: put the new records into the search index."""

    async with app.state.session_factory() as session:
        for outbox_event in await session.scalars(
            select(OutboxEvent).where(
                OutboxEvent.workspace_id == workspace_id,
                OutboxEvent.topic == "catalogue.project",
            )
        ):
            await _handle_event(session, outbox_event)
        await session.commit()


@pytest.mark.asyncio
async def test_worker_projection_makes_an_imported_record_searchable(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        node_id = uuid.uuid5(workspace_id, "csv-id:search-1")
        content = _csv(
            ["ID", "Name", "Description"],
            [["search-1", "Unique verdigris lamp", "Workshop brass light"]],
        )
        response = await _import(
            client,
            headers,
            content,
            {"columns": {0: "id", 1: "name", 2: "description"}},
            dry_run=False,
        )
        assert response.status_code == 200, response.text
        assert response.json()["created"] == 1
        async with app.state.session_factory() as session:
            outbox_event = await session.scalar(
                select(OutboxEvent).where(
                    OutboxEvent.workspace_id == workspace_id,
                    OutboxEvent.topic == "catalogue.project",
                    OutboxEvent.aggregate_id == node_id,
                )
            )
            assert outbox_event is not None
            await _handle_event(session, outbox_event)
            await session.commit()
        search = await client.get("/api/v1/catalogue", headers=headers, params={"q": "verdigris"})
        assert search.status_code == 200, search.text
        results = search.json()["results"]
        assert node_id in {uuid.UUID(item["id"]) for item in results}


def _bulk_csv(count: int, prefix: str) -> str:
    rows = [
        [
            f"{prefix} {index}",
            "Home > Garage",
            "Tools",
            "batch",
            "Red",
            str(index + 1),
            "22.12.2026",
        ]
        for index in range(count)
    ]
    return _csv(
        [
            "Name",
            "Place",
            "Category",
            "Tags",
            "Colour",
            "Quantity",
            "Purchase date",
        ],
        rows,
    )


def _bulk_number_csv(count: int, prefix: str, property_count: int = 20) -> str:
    headings = ["Name", *[f"Metric {index:02d}" for index in range(property_count)]]
    rows = [
        [f"{prefix} {index}", *[str((index + column) % 10_000) for column in range(property_count)]]
        for index in range(count)
    ]
    return _csv(headings, rows)


@pytest.mark.asyncio
async def test_import_refuses_when_parent_locks_never_settle(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, _workspace_id, _account):
        await _create_node(client, headers, name="Home", kind_key="place")

        async def never_locks(*_args: object, **_kwargs: object) -> set[uuid.UUID]:
            return set()

        monkeypatch.setattr(imports_api, "lock_existing_parents", never_locks)
        before = await _table_counts(app)
        response = await _import(
            client,
            headers,
            _csv(["Name", "Place"], [["Lamp", "Home"]]),
            {"columns": {0: "name", 1: "place"}, "create_places": True},
            dry_run=False,
        )
        assert response.status_code == 409, response.text
        assert (
            response.json()["detail"]
            == "The catalogue is changing right now. Nothing was imported; try again."
        )
        assert await _table_counts(app) == before


@pytest.mark.asyncio
async def test_parsing_and_planning_run_off_the_event_loop(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    main_thread = threading.get_ident()
    parse_threads: list[int] = []
    plan_threads: list[int] = []
    real_parse = imports_api.parse_csv_bytes
    real_build = imports_api.build_plan

    def wrapped_parse(*args: Any, **kwargs: Any) -> Any:
        parse_threads.append(threading.get_ident())
        return real_parse(*args, **kwargs)

    def wrapped_build(*args: Any, **kwargs: Any) -> Any:
        plan_threads.append(threading.get_ident())
        return real_build(*args, **kwargs)

    monkeypatch.setattr(imports_api, "parse_csv_bytes", wrapped_parse)
    monkeypatch.setattr(imports_api, "build_plan", wrapped_build)
    async with _workspace(tmp_path) as (_app, client, headers, _ws, _account):
        content = _csv(["Name"], [["Lamp"]])
        options = {"columns": {0: "name"}}
        assert (await _inspect(client, headers, content)).status_code == 200
        assert (await _import(client, headers, content, options, dry_run=True)).status_code == 200
        assert (await _import(client, headers, content, options, dry_run=False)).status_code == 200
        assert parse_threads and all(tid != main_thread for tid in parse_threads)
        assert plan_threads and all(tid != main_thread for tid in plan_threads)


@pytest.mark.asyncio
async def test_two_thousand_row_import_speed_and_statement_count(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        options = {
            "columns": {
                0: "name",
                1: "place",
                2: "category",
                3: "tags",
                4: "property:colour",
                5: "property:quantity",
                6: "property:purchase_date",
            },
            "create_places": True,
            "tag_all": "bulk",
        }
        statements = 0

        def count_statement(*_args: object) -> None:
            nonlocal statements
            statements += 1

        sync_engine = app.state.db_engine.sync_engine
        event.listen(sync_engine, "before_cursor_execute", count_statement)
        try:
            small_content = _bulk_csv(20, "Small")
            small_started = time.perf_counter()
            small = await _import(client, headers, small_content, options, dry_run=False)
            small_elapsed = time.perf_counter() - small_started
            assert small.status_code == 200, small.text
            assert small.json()["created"] == 20
            small_statements = statements
        finally:
            event.remove(sync_engine, "before_cursor_execute", count_statement)

        statements = 0
        event.listen(sync_engine, "before_cursor_execute", count_statement)
        try:
            large_content = _bulk_csv(200, "Large")
            large_started = time.perf_counter()
            large = await _import(client, headers, large_content, options, dry_run=False)
            large_elapsed = time.perf_counter() - large_started
            assert large.status_code == 200, large.text
            assert large.json()["created"] == 200
            large_statements = statements
        finally:
            event.remove(sync_engine, "before_cursor_execute", count_statement)
        print(
            f"20 rows: {small_elapsed:.2f}s/{small_statements} statements; "
            f"200 rows: {large_elapsed:.2f}s/{large_statements} statements"
        )
        assert large_statements <= small_statements + 4

        parse_times: list[float] = []
        plan_times: list[float] = []
        markers: dict[str, float] = {}
        real_parse = imports_api.parse_csv_bytes
        real_plan = imports_api.build_plan
        real_acquire = imports_api.acquire_import_lock

        def timed_parse(*args: Any, **kwargs: Any) -> Any:
            phase_started = time.perf_counter()
            try:
                return real_parse(*args, **kwargs)
            finally:
                parse_times.append(time.perf_counter() - phase_started)

        def timed_plan(*args: Any, **kwargs: Any) -> Any:
            phase_started = time.perf_counter()
            try:
                return real_plan(*args, **kwargs)
            finally:
                plan_times.append(time.perf_counter() - phase_started)

        async def timed_acquire(*args: Any, **kwargs: Any) -> Any:
            markers["lock_started"] = time.perf_counter()
            return await real_acquire(*args, **kwargs)

        def on_commit(*_args: object) -> None:
            markers["committed"] = time.perf_counter()

        monkeypatch.setattr(imports_api, "parse_csv_bytes", timed_parse)
        monkeypatch.setattr(imports_api, "build_plan", timed_plan)
        monkeypatch.setattr(imports_api, "acquire_import_lock", timed_acquire)
        event.listen(sync_engine, "commit", on_commit)
        try:
            full_content = _bulk_csv(2_000, "Full")
            started = time.perf_counter()
            full = await _import(client, headers, full_content, options, dry_run=False)
            total = time.perf_counter() - started
        finally:
            event.remove(sync_engine, "commit", on_commit)
        parsing_and_first_plan = parse_times[0] + plan_times[0]
        locks_held = markers["committed"] - markers["lock_started"]
        print(
            f"2,000-row import: parsing and first plan {parsing_and_first_plan:.2f}s, "
            f"locks held {locks_held:.2f}s, total {total:.2f}s"
        )
        assert full.status_code == 200, full.text
        assert full.json()["created"] == 2_000
        assert full.json()["failed"] == 0
        assert total < 60
        assert locks_held < 60
        async with app.state.session_factory() as session:
            count = await session.scalar(
                select(func.count(Node.id)).where(Node.workspace_id == workspace_id)
            )
            assert count == 2_222


@pytest.mark.asyncio
async def test_two_thousand_row_import_with_twenty_number_properties_speed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        columns: dict[int, str] = {0: "name"}
        for index in range(20):
            key = f"metric_{index:02d}"
            created = await client.post(
                "/api/v1/metadata/attribute-definitions",
                headers=headers,
                json={
                    "stable_key": key,
                    "display_name": f"Metric {index:02d}",
                    "value_type": "number",
                    "value_schema": {"minimum": 0},
                    "facetable": False,
                    "searchable": True,
                    "display_priority": index,
                    "applicable_kind_keys": ["item"],
                },
            )
            assert created.status_code == 201, created.text
            columns[index + 1] = f"property:{key}"
        options = {"columns": columns}
        sync_engine = app.state.db_engine.sync_engine
        parse_times: list[float] = []
        plan_times: list[float] = []
        markers: dict[str, float] = {}
        real_parse = imports_api.parse_csv_bytes
        real_plan = imports_api.build_plan
        real_acquire = imports_api.acquire_import_lock

        def timed_parse(*args: Any, **kwargs: Any) -> Any:
            phase_started = time.perf_counter()
            try:
                return real_parse(*args, **kwargs)
            finally:
                parse_times.append(time.perf_counter() - phase_started)

        def timed_plan(*args: Any, **kwargs: Any) -> Any:
            phase_started = time.perf_counter()
            try:
                return real_plan(*args, **kwargs)
            finally:
                plan_times.append(time.perf_counter() - phase_started)

        async def timed_acquire(*args: Any, **kwargs: Any) -> Any:
            markers["lock_started"] = time.perf_counter()
            return await real_acquire(*args, **kwargs)

        def on_commit(*_args: object) -> None:
            markers["committed"] = time.perf_counter()

        monkeypatch.setattr(imports_api, "parse_csv_bytes", timed_parse)
        monkeypatch.setattr(imports_api, "build_plan", timed_plan)
        monkeypatch.setattr(imports_api, "acquire_import_lock", timed_acquire)
        event.listen(sync_engine, "commit", on_commit)
        try:
            content = _bulk_number_csv(2_000, "Twenty")
            started = time.perf_counter()
            response = await _import(client, headers, content, options, dry_run=False)
            total = time.perf_counter() - started
        finally:
            event.remove(sync_engine, "commit", on_commit)
        parsing_and_first_plan = parse_times[0] + plan_times[0]
        locks_held = markers["committed"] - markers["lock_started"]
        print(
            "2,000-row import with 20 number columns: "
            f"parsing and first plan {parsing_and_first_plan:.2f}s, "
            f"locks held {locks_held:.2f}s, total {total:.2f}s"
        )
        assert response.status_code == 200, response.text
        assert response.json()["created"] == 2_000
        assert response.json()["failed"] == 0
        assert total < 60
        assert locks_held < 60
        async with app.state.session_factory() as session:
            count = await session.scalar(
                select(func.count(Node.id)).where(Node.workspace_id == workspace_id)
            )
            assert count == 2_000


@pytest.mark.asyncio
async def test_our_own_csv_export_can_be_imported_into_another_workspace(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        headings = [
            "Name",
            "Kind",
            "Description",
            "Place",
            "Category",
            "Tags",
            "Collections",
            "Code",
            "colour",
            "quantity",
            "purchase_date",
            "purchase_price",
            "purchase_price currency",
        ]
        house = ["House", "place", *[""] * 11]
        box = ["Tool box", "", "Red, with a lid", "House", "", "", "", "BOX-7", *[""] * 5]
        drill = [
            "Bohrhammer „Żółw”",
            "",
            'First line\n- second, with "quotes"; and more',
            "House > Tool box",
            "Equipment > Tools; Gifts",
            "loud; borrowed",
            "Insured",
            "",
            "dark red",
            "3",
            "2026-02-28",
            "249.90",
            "PLN",
        ]
        formula = ["'=SUM(A1)", "", "'-5 screws", "Attic > Shelf 1", *[""] * 9]
        screw = ["Screw", *[""] * 12]
        seeded = await _import(
            client,
            headers,
            _csv(headings, [drill, house, box, formula, screw, screw]),
            {
                "columns": {
                    0: "name",
                    1: "kind",
                    2: "description",
                    3: "place",
                    4: "category",
                    5: "tags",
                    6: "collections",
                    7: "code",
                    8: "property:colour",
                    9: "property:quantity",
                    10: "property:purchase_date",
                    11: "property:purchase_price",
                    12: "unit:purchase_price",
                },
                "create_categories": True,
                "create_collections": True,
            },
            dry_run=False,
        )
        assert seeded.status_code == 200, seeded.text
        await _project(app, workspace_id)

        async def exported(source: httpx.AsyncClient) -> tuple[bytes, list[dict[str, str]]]:
            response = await source.get("/api/v1/export/records.csv")
            assert response.status_code == 200, response.text
            rows = list(csv.DictReader(io.StringIO(response.content.decode("utf-8-sig"))))
            for row in rows:
                for own in ("ID", "Created", "Updated"):
                    del row[own]
            return response.content, sorted(rows, key=lambda row: json.dumps(row))

        content, before = await exported(client)
        assert len(before) == 8
        assert {row["Name"] for row in before} >= {"'=SUM(A1)", "Bohrhammer „Żółw”"}

        created = await client.post(
            "/api/v1/identity/workspaces",
            headers=headers,
            json={"name": "Copy", "slug": "copy"},
        )
        assert created.status_code == 201, created.text
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as other:
            login = await other.post(
                "/api/v1/auth/login",
                json={
                    "email": OWNER_EMAIL,
                    "password": OWNER_PASSWORD,
                    "workspace_slug": "copy",
                    "client_kind": "web",
                },
            )
            assert login.status_code == 200, login.text
            other_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
            inspection = (await _inspect(other, other_headers, content)).json()
            # Every column is matched by itself, except the four that only describe the export.
            assert [
                column["heading"] for column in inspection["columns"] if column["target"] is None
            ] == ["Created", "Updated", "Archived", "Unreviewed"]
            options: dict[str, object] = {
                "columns": {
                    column["index"]: column["target"]
                    for column in inspection["columns"]
                    if column["target"]
                },
                "create_places": False,
                "create_categories": True,
                "create_collections": True,
            }
            copied = await _import(other, other_headers, content, options, dry_run=False)
            assert copied.status_code == 200, copied.text
            assert copied.json()["created"] == 8
            await _project(app, uuid.UUID(created.json()["id"]))
            assert (await exported(other))[1] == before

            again = await _import(other, other_headers, content, options, dry_run=False)
            assert again.status_code == 200, again.text
            assert (again.json()["created"], again.json()["existing"]) == (0, 8)


async def _settle_tasks(*tasks: asyncio.Task[httpx.Response] | None) -> None:
    pending = [task for task in tasks if task is not None and not task.done()]
    for task in pending:
        task.cancel()
    if pending:
        await asyncio.gather(*pending, return_exceptions=True)


@pytest.mark.asyncio
async def test_import_matches_decomposed_cafe_titles_and_extends_the_same_file(
    tmp_path: Path,
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        decomposed = "Cafe\u0301"
        composed = "Café"
        cafe = await _create_node(
            client, headers, name=decomposed, kind_key="place", holds_items=True
        )
        cafe_id = uuid.UUID(cafe["id"])
        options = {"columns": {0: "name", 1: "place"}, "create_places": True}
        first = await _import(
            client,
            headers,
            _csv(["Name", "Place"], [["Lamp", composed]]),
            options,
            dry_run=False,
        )
        assert first.status_code == 200, first.text
        assert first.json()["created"] == 1
        assert first.json()["new_places"] == []
        lamp = await _named_node(app, workspace_id, "Lamp")
        assert lamp.parent_id == cafe_id

        extended = await _import(
            client,
            headers,
            _csv(["Name", "Place"], [["Lamp", composed], ["Table", composed]]),
            options,
            dry_run=False,
        )
        assert extended.status_code == 200, extended.text
        assert extended.json()["existing"] == 1
        assert extended.json()["created"] == 1
        assert extended.json()["new_places"] == []
        table = await _named_node(app, workspace_id, "Table")
        assert table.parent_id == cafe_id

        by_id = await _import(
            client,
            headers,
            _csv(["ID", "Name"], [[str(cafe_id), composed]]),
            {"columns": {0: "id", 1: "name"}},
            dry_run=False,
        )
        assert by_id.status_code == 200, by_id.text
        report = by_id.json()
        assert (report["created"], report["existing"], report["warnings"]) == (0, 1, 0)
        assert any(issue["level"] == "info" for issue in report["issues"])
        assert all(issue["level"] != "warning" for issue in report["issues"])


@pytest.mark.asyncio
async def test_row_hash_ignores_empty_cells(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        first = await _import(
            client,
            headers,
            _csv(["Name", "Description", "Tags"], [["Lamp", "", "  "]]),
            {"columns": {0: "name", 1: "description", 2: "tags"}},
            dry_run=False,
        )
        assert first.status_code == 200, first.text
        assert first.json()["created"] == 1
        second = await _import(
            client,
            headers,
            _csv(["Name"], [["Lamp"]]),
            {"columns": {0: "name"}},
            dry_run=False,
        )
        assert second.status_code == 200, second.text
        assert (second.json()["created"], second.json()["existing"]) == (0, 1)
        async with app.state.session_factory() as session:
            count = await session.scalar(
                select(func.count(Node.id)).where(
                    Node.workspace_id == workspace_id,
                    Node.provisional_name == "Lamp",
                )
            )
            assert count == 1


@pytest.mark.asyncio
async def test_id_row_with_a_different_name_warns_and_leaves_the_record(
    tmp_path: Path,
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        hammer = await _create_node(client, headers, name="Hammer")
        response = await _import(
            client,
            headers,
            _csv(["ID", "Name"], [[hammer["id"], "Mallet"]]),
            {"columns": {0: "id", 1: "name"}},
            dry_run=False,
        )
        assert response.status_code == 200, response.text
        report = response.json()
        assert (report["created"], report["existing"], report["failed"], report["warnings"]) == (
            0,
            1,
            0,
            1,
        )
        warning = next(issue for issue in report["issues"] if issue["level"] == "warning")
        assert warning["message"] == (
            "This row's ID belongs to “Hammer”, which is already here, so the row was left "
            "out. If this is a different list, give its rows other IDs or leave the ID column out."
        )
        async with app.state.session_factory() as session:
            nodes = list(
                await session.scalars(select(Node).where(Node.workspace_id == workspace_id))
            )
            assert [node.provisional_name for node in nodes] == ["Hammer"]


@pytest.mark.asyncio
async def test_inspect_prefers_non_ascii_letter_samples_for_a_windows_encoding(
    tmp_path: Path,
) -> None:
    async with _workspace(tmp_path) as (_app, client, headers, _workspace_id, _account):
        content = "Name\nAlpha\nŻółw\n".encode("windows-1250")
        response = await _inspect(client, headers, content)
        assert response.status_code == 200, response.text
        body = response.json()
        assert body["encoding"] == "windows-1250"
        assert body["columns"][0]["samples"] == ["Żółw", "Alpha"]


@pytest.mark.asyncio
async def test_forced_interleaving_parent_tag_and_import_tag_both_succeed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        garage = await _create_node(
            client, headers, name="Garage", kind_key="place", holds_items=True
        )
        garage_id = uuid.UUID(garage["id"])
        import_paused = asyncio.Event()
        release_import = asyncio.Event()
        real_acquire_plan_locks = imports_api.acquire_plan_locks

        async def paused_acquire_plan_locks(*args: Any, **kwargs: Any) -> Any:
            result = await real_acquire_plan_locks(*args, **kwargs)
            import_paused.set()
            await asyncio.wait_for(release_import.wait(), timeout=10)
            return result

        monkeypatch.setattr(imports_api, "acquire_plan_locks", paused_acquire_plan_locks)
        import_task: asyncio.Task[httpx.Response] | None = None
        put_task: asyncio.Task[httpx.Response] | None = None
        try:
            import_task = asyncio.create_task(
                _import(
                    client,
                    headers,
                    _csv(["Name", "Place", "Tags"], [["Hammer", "Garage", "tools"]]),
                    {"columns": {0: "name", 1: "place", 2: "tags"}},
                    dry_run=False,
                )
            )
            await asyncio.wait_for(import_paused.wait(), timeout=5)
            put_task = asyncio.create_task(
                client.put(
                    f"/api/v1/nodes/{garage_id}/tags/tools",
                    headers=headers,
                    json={"expected_version": 1},
                )
            )
            await _wait_until_done_or_lock_waiter(app, put_task)
            release_import.set()
            import_response, put_response = await asyncio.wait_for(
                asyncio.gather(import_task, put_task), timeout=10
            )
        finally:
            release_import.set()
            await _settle_tasks(import_task, put_task)
        assert import_response.status_code == 200, import_response.text
        assert put_response.status_code == 200, put_response.text
        assert import_response.json()["created"] == 1
        hammer = await _named_node(app, workspace_id, "Hammer")
        assert hammer.parent_id == garage_id
        garage_detail = await _get_node(client, headers, garage_id)
        hammer_detail = await _get_node(client, headers, hammer.id)
        assert [tag["name"].casefold() for tag in garage_detail["tags"]] == ["tools"]
        assert [tag["name"].casefold() for tag in hammer_detail["tags"]] == ["tools"]
        async with app.state.session_factory() as session:
            tags = list(await session.scalars(select(Tag).where(Tag.workspace_id == workspace_id)))
            assert [tag.normalized_name for tag in tags] == ["tools"]


@pytest.mark.asyncio
async def test_forced_interleaving_command_create_and_tag_with_import_both_succeed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        import_paused = asyncio.Event()
        release_import = asyncio.Event()
        real_lock_keys = imports_apply._lock_keys
        paused_once = False

        async def paused_lock_keys(session: Any, *, keys: list[str], seed: int) -> Any:
            nonlocal paused_once
            result = await real_lock_keys(session, keys=keys, seed=seed)
            if seed == 5 and any(":tag:" in key for key in keys) and not paused_once:
                paused_once = True
                import_paused.set()
                await asyncio.wait_for(release_import.wait(), timeout=10)
            return result

        monkeypatch.setattr(imports_apply, "_lock_keys", paused_lock_keys)
        import_task: asyncio.Task[httpx.Response] | None = None
        batch_task: asyncio.Task[httpx.Response] | None = None
        try:
            import_task = asyncio.create_task(
                _import(
                    client,
                    headers,
                    _csv(["Name", "Tags"], [["Imported", "tools"]]),
                    {"columns": {0: "name", 1: "tags"}},
                    dry_run=False,
                )
            )
            await asyncio.wait_for(import_paused.wait(), timeout=5)
            batch_task = asyncio.create_task(
                _command_response(
                    client,
                    headers,
                    [
                        {"op": "create", "ref": "box", "name": "Batch box", "kind": "box"},
                        {"op": "add_tags", "node": "ref:box", "tags": ["tools"]},
                    ],
                )
            )
            await _wait_until_done_or_lock_waiter(app, batch_task)
            release_import.set()
            import_response, batch_response = await asyncio.wait_for(
                asyncio.gather(import_task, batch_task), timeout=10
            )
        finally:
            release_import.set()
            await _settle_tasks(import_task, batch_task)
        assert import_response.status_code == 200, import_response.text
        assert batch_response.status_code == 200, batch_response.text
        imported = await _named_node(app, workspace_id, "Imported")
        box = await _named_node(app, workspace_id, "Batch box")
        for node_id in (imported.id, box.id):
            detail = await _get_node(client, headers, node_id)
            assert [tag["name"].casefold() for tag in detail["tags"]] == ["tools"]
        async with app.state.session_factory() as session:
            tags = list(await session.scalars(select(Tag).where(Tag.workspace_id == workspace_id)))
            assert [tag.normalized_name for tag in tags] == ["tools"]


@pytest.mark.asyncio
async def test_forced_interleaving_polish_tag_batch_with_import_both_succeed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        box = await _create_node(client, headers, name="Box")
        box_id = uuid.UUID(box["id"])
        import_paused = asyncio.Event()
        release_import = asyncio.Event()
        real_lock_keys = imports_apply._lock_keys
        paused_once = False

        async def paused_lock_keys(session: Any, *, keys: list[str], seed: int) -> Any:
            nonlocal paused_once
            if seed == 5 and any(":tag:" in key for key in keys) and not paused_once:
                paused_once = True
                import_paused.set()
                await asyncio.wait_for(release_import.wait(), timeout=10)
            return await real_lock_keys(session, keys=keys, seed=seed)

        monkeypatch.setattr(imports_apply, "_lock_keys", paused_lock_keys)
        import_task: asyncio.Task[httpx.Response] | None = None
        batch_task: asyncio.Task[httpx.Response] | None = None
        try:
            import_task = asyncio.create_task(
                _import(
                    client,
                    headers,
                    _csv(["Name", "Tags"], [["Polish imported", "młot; łyżka"]]),
                    {"columns": {0: "name", 1: "tags"}},
                    dry_run=False,
                )
            )
            await asyncio.wait_for(import_paused.wait(), timeout=5)
            batch_task = asyncio.create_task(
                _command_response(
                    client,
                    headers,
                    [{"op": "add_tags", "node": str(box_id), "tags": ["młot", "łyżka"]}],
                )
            )
            batch_response = await asyncio.wait_for(batch_task, timeout=5)
            assert batch_response.status_code == 200, batch_response.text
            release_import.set()
            import_response = await asyncio.wait_for(import_task, timeout=10)
        finally:
            release_import.set()
            await _settle_tasks(import_task, batch_task)
        assert import_response.status_code == 200, import_response.text
        imported = await _named_node(app, workspace_id, "Polish imported")
        for node_id in (box_id, imported.id):
            detail = await _get_node(client, headers, node_id)
            assert sorted(tag["name"] for tag in detail["tags"]) == ["młot", "łyżka"]
        async with app.state.session_factory() as session:
            tags = list(await session.scalars(select(Tag).where(Tag.workspace_id == workspace_id)))
            assert sorted(tag.normalized_name for tag in tags) == ["młot", "łyżka"]


@pytest.mark.asyncio
async def test_forced_interleaving_node_create_past_final_snapshot_both_succeed(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _account):
        import_paused = asyncio.Event()
        release_import = asyncio.Event()
        real_apply_plan = imports_api.apply_plan

        async def paused_apply_plan(*args: Any, **kwargs: Any) -> Any:
            import_paused.set()
            await asyncio.wait_for(release_import.wait(), timeout=10)
            return await real_apply_plan(*args, **kwargs)

        monkeypatch.setattr(imports_api, "apply_plan", paused_apply_plan)
        import_task: asyncio.Task[httpx.Response] | None = None
        post_task: asyncio.Task[httpx.Response] | None = None
        try:
            import_task = asyncio.create_task(
                _import(
                    client,
                    headers,
                    _csv(["Name", "Place"], [["Lamp", "Attic"]]),
                    {"columns": {0: "name", 1: "place"}, "create_places": True},
                    dry_run=False,
                )
            )
            await asyncio.wait_for(import_paused.wait(), timeout=5)
            post_task = asyncio.create_task(
                client.post(
                    "/api/v1/nodes",
                    headers=headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "operation_id": str(uuid.uuid7()),
                        "kind_key": "place",
                        "provisional_name": "Garage",
                        "holds_items": True,
                    },
                )
            )
            await _wait_until_done_or_lock_waiter(app, post_task)
            release_import.set()
            import_response, post_response = await asyncio.wait_for(
                asyncio.gather(import_task, post_task), timeout=10
            )
        finally:
            release_import.set()
            await _settle_tasks(import_task, post_task)
        assert import_response.status_code == 200, import_response.text
        assert post_response.status_code == 201, post_response.text
        assert import_response.json()["created"] == 1
        garage = await _named_node(app, workspace_id, "Garage")
        attic = await _named_node(app, workspace_id, "Attic")
        assert garage.id == uuid.UUID(post_response.json()["id"])
        assert attic.id != garage.id
        async with app.state.session_factory() as session:
            codes = list(
                await session.scalars(
                    select(NodeCode.code).where(NodeCode.workspace_id == workspace_id)
                )
            )
            assert sorted(codes) == ["1", "2"]


@pytest.mark.asyncio
async def test_import_database_conflicts_answer_409_roll_back_and_log_safely(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, caplog: pytest.LogCaptureFixture
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, _workspace_id, _account):
        real_apply_plan = imports_api.apply_plan
        content = _csv(["Name"], [["Secret cell contents"]])

        class _Orig(Exception):
            def __init__(self, *, sqlstate: str, constraint: str | None = None) -> None:
                super().__init__("database conflict")
                self.sqlstate = sqlstate
                self.pgcode = sqlstate
                self.diag = (
                    SimpleNamespace(constraint_name=constraint) if constraint is not None else None
                )

        cases: list[tuple[Exception, str]] = [
            (
                OperationalError("SELECT 1", {}, _Orig(sqlstate="40P01")),
                "40P01",
            ),
            (
                IntegrityError(
                    "INSERT",
                    {},
                    _Orig(sqlstate="23505", constraint="uq_node_codes_workspace_id_code_key"),
                ),
                "uq_node_codes_workspace_id_code_key",
            ),
        ]
        for error, expected_label in cases:

            async def failing_apply_plan(
                *args: Any, _error: Exception = error, **kwargs: Any
            ) -> Any:
                await real_apply_plan(*args, **kwargs)
                raise _error

            monkeypatch.setattr(imports_api, "apply_plan", failing_apply_plan)
            before = await _table_counts(app)
            caplog.clear()
            with caplog.at_level(logging.WARNING, logger="pandary.api.imports"):
                response = await _import(
                    client,
                    headers,
                    content,
                    {"columns": {0: "name"}},
                    dry_run=False,
                )
            assert response.status_code == 409, response.text
            assert response.json()["detail"] == (
                "The catalogue is changing right now. Nothing was imported; try again."
            )
            assert await _table_counts(app) == before
            warnings = [
                record
                for record in caplog.records
                if record.name == "pandary.api.imports" and record.levelno == logging.WARNING
            ]
            assert warnings
            logged = "\n".join(record.getMessage() for record in warnings)
            assert expected_label in logged
            assert "Secret cell contents" not in logged
