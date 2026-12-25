"""Disposable PostgreSQL acceptance for seeded due dates and GET /catalogue/due."""

from __future__ import annotations

import importlib.util
import os
import uuid
from datetime import UTC, date, datetime
from pathlib import Path
from types import ModuleType
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from pydantic import SecretStr
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    Account,
    AttributeDefinition,
    Node,
    NodeAttributeValue,
    NodeKind,
    NodeKindAttribute,
    Workspace,
    WorkspaceMember,
)
from pandary.domain.attributes import normalized_attribute_parts
from pandary.domain.bootstrap import (
    seed_default_due_date_properties,
    seed_workspace_defaults,
)
from pandary.domain.due_dates import (
    DUE_DATE_PROPERTY_DEFINITIONS,
    due_date_property_definition_id,
)
from pandary.domain.projection import project_catalogue_node
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]

_DUE_KEYS = (
    "warranty_until",
    "best_before",
    "service_interval",
    "last_serviced",
    "purchase_date",
)
_MIGRATION_FILE = "b3d4e6f8a1c2_seed_due_date_properties.py"


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


def _migration_module() -> ModuleType:
    path = Path(__file__).parents[2] / "migrations" / "versions" / _MIGRATION_FILE
    spec = importlib.util.spec_from_file_location("due_date_seed_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _run_migration() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:

            def run(sync_connection: sa.Connection) -> None:
                migration = _migration_module()
                migration.op = Operations(MigrationContext.configure(sync_connection))
                migration.upgrade()

            await connection.run_sync(run)
    finally:
        await engine.dispose()


async def _workspace(session: AsyncSession, owner_id: uuid.UUID, slug: str) -> uuid.UUID:
    workspace = Workspace(id=uuid.uuid7(), owner_account_id=owner_id, name=slug, slug=slug)
    session.add(workspace)
    session.add(
        WorkspaceMember(
            id=uuid.uuid7(), workspace_id=workspace.id, account_id=owner_id, role="owner"
        )
    )
    await session.flush()
    await seed_workspace_defaults(session, workspace.id)
    await session.flush()
    return workspace.id


async def _definitions_for_key(
    session: AsyncSession, workspace_id: uuid.UUID, key: str
) -> list[AttributeDefinition]:
    return list(
        await session.scalars(
            select(AttributeDefinition).where(
                AttributeDefinition.workspace_id == workspace_id,
                AttributeDefinition.stable_key == key,
            )
        )
    )


async def _linked_kinds(session: AsyncSession, definition_id: uuid.UUID) -> set[str]:
    return set(
        await session.scalars(
            select(NodeKind.stable_key)
            .join(
                NodeKindAttribute,
                (NodeKindAttribute.node_kind_id == NodeKind.id)
                & (NodeKindAttribute.workspace_id == NodeKind.workspace_id),
            )
            .where(NodeKindAttribute.attribute_definition_id == definition_id)
        )
    )


async def _delete_due_definitions(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    definitions = list(
        await session.scalars(
            select(AttributeDefinition).where(
                AttributeDefinition.workspace_id == workspace_id,
                AttributeDefinition.stable_key.in_(
                    [item.stable_key for item in DUE_DATE_PROPERTY_DEFINITIONS]
                ),
            )
        )
    )
    if not definitions:
        return
    await session.execute(
        delete(NodeKindAttribute).where(
            NodeKindAttribute.attribute_definition_id.in_([item.id for item in definitions])
        )
    )
    await session.execute(
        delete(AttributeDefinition).where(
            AttributeDefinition.id.in_([item.id for item in definitions])
        )
    )


async def _bootstrap(
    client: httpx.AsyncClient, *, email: str, workspace_name: str
) -> tuple[dict[str, str], dict[str, Any]]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": email,
            "password": "a long due date test password",
            "workspace_name": workspace_name,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return {"X-CSRF-Token": body["csrf_token"]}, body


async def _create_node(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    name: str,
    kind: str = "item",
    parent_id: str | None = None,
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/nodes",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": kind,
            "provisional_name": name,
            "parent_id": parent_id,
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


async def _active_definitions(
    app: Any, workspace_id: uuid.UUID, keys: tuple[str, ...] = _DUE_KEYS
) -> dict[str, AttributeDefinition]:
    async with app.state.session_factory() as session:
        rows = list(
            await session.scalars(
                select(AttributeDefinition)
                .where(
                    AttributeDefinition.workspace_id == workspace_id,
                    AttributeDefinition.retired_at.is_(None),
                    AttributeDefinition.stable_key.in_(keys),
                )
                .order_by(AttributeDefinition.stable_key, AttributeDefinition.revision.desc())
            )
        )
    definitions: dict[str, AttributeDefinition] = {}
    for row in rows:
        definitions.setdefault(row.stable_key, row)
    return definitions


async def _set_value(
    app: Any,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    definition: AttributeDefinition,
    value: object,
    unit: str | None = None,
    review_state: str = "accepted",
) -> None:
    async with app.state.session_factory() as session:
        existing = list(
            await session.scalars(
                select(NodeAttributeValue)
                .join(
                    AttributeDefinition,
                    (AttributeDefinition.workspace_id == NodeAttributeValue.workspace_id)
                    & (AttributeDefinition.id == NodeAttributeValue.attribute_definition_id),
                )
                .where(
                    NodeAttributeValue.workspace_id == workspace_id,
                    NodeAttributeValue.node_id == node_id,
                    NodeAttributeValue.is_current,
                    AttributeDefinition.workspace_id == workspace_id,
                    AttributeDefinition.stable_key == definition.stable_key,
                )
            )
        )
        for row in existing:
            row.is_current = False
            row.review_state = "superseded"
        normalized_text, numeric_value, boolean_value, date_value = normalized_attribute_parts(
            value
        )
        session.add(
            NodeAttributeValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=node_id,
                attribute_definition_id=definition.id,
                value=value,
                normalized_text=normalized_text,
                numeric_value=numeric_value,
                boolean_value=boolean_value,
                date_value=date_value,
                unit=unit,
                source_kind="user" if review_state in {"accepted", "edited"} else "model",
                review_state=review_state,
                is_current=True,
            )
        )
        node = await session.get(Node, node_id)
        assert node is not None
        node.version += 1
        await session.flush()
        await project_catalogue_node(
            session,
            workspace_id=workspace_id,
            node_id=node_id,
            source_version=node.version,
        )
        await session.commit()


async def _query_due(
    client: httpx.AsyncClient,
    today: date,
    *,
    within_days: int = 60,
    limit: int = 100,
) -> dict[str, Any]:
    response = await client.get(
        "/api/v1/catalogue/due",
        params={
            "today": today.isoformat(),
            "within_days": within_days,
            "limit": limit,
        },
    )
    assert response.status_code == 200, response.text
    return response.json()


@pytest.mark.asyncio
async def test_seed_and_migration_add_due_properties_and_respect_existing_keys() -> None:
    assert DATABASE_URL is not None
    await _truncate()
    engine = create_async_engine(DATABASE_URL)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as session:
            owner = Account(
                id=uuid.uuid7(),
                email="due-dates@example.test",
                normalized_email="due-dates@example.test",
                password_hash="fixture-only",
            )
            session.add(owner)
            await session.flush()

            fresh = await _workspace(session, owner.id, "due-fresh")
            await seed_default_due_date_properties(session, fresh)
            await session.flush()
            for definition in DUE_DATE_PROPERTY_DEFINITIONS:
                [seeded] = await _definitions_for_key(session, fresh, definition.stable_key)
                assert seeded.id == due_date_property_definition_id(fresh, definition.stable_key)
                assert (
                    seeded.value_type,
                    seeded.display_name,
                    seeded.display_priority,
                    seeded.value_schema,
                ) == (
                    definition.value_type,
                    definition.display_name,
                    definition.display_priority,
                    definition.value_schema,
                )
                assert seeded.facetable and seeded.searchable and seeded.is_system
                assert seeded.retired_at is None
                assert await _linked_kinds(session, seeded.id) == set(
                    definition.applicable_kind_keys
                )

            older = await _workspace(session, owner.id, "due-older")
            await _delete_due_definitions(session, older)

            custom = await _workspace(session, owner.id, "due-custom")
            await _delete_due_definitions(session, custom)
            own = AttributeDefinition(
                id=uuid.uuid7(),
                workspace_id=custom,
                stable_key="warranty_until",
                revision=1,
                display_name="Warranty note",
                value_type="text",
                value_schema={},
                facetable=False,
                searchable=True,
                display_priority=5,
                is_system=False,
            )
            session.add(own)
            await session.flush()
            await seed_default_due_date_properties(session, custom)
            await session.flush()
            [kept] = await _definitions_for_key(session, custom, "warranty_until")
            assert (kept.id, kept.value_type, kept.display_name, kept.is_system) == (
                own.id,
                "text",
                "Warranty note",
                False,
            )
            assert await _linked_kinds(session, kept.id) == set()
            for key in ("best_before", "service_interval", "last_serviced"):
                [seeded] = await _definitions_for_key(session, custom, key)
                assert seeded.id == due_date_property_definition_id(custom, key)
                await session.execute(
                    delete(NodeKindAttribute).where(
                        NodeKindAttribute.attribute_definition_id == seeded.id
                    )
                )
                await session.execute(
                    delete(AttributeDefinition).where(AttributeDefinition.id == seeded.id)
                )
            await session.commit()

        await _run_migration()
        await _run_migration()

        async with sessions() as session:
            for definition in DUE_DATE_PROPERTY_DEFINITIONS:
                [migrated] = await _definitions_for_key(session, older, definition.stable_key)
                assert migrated.id == due_date_property_definition_id(older, definition.stable_key)
                assert (
                    migrated.value_type,
                    migrated.revision,
                    migrated.display_name,
                    migrated.display_priority,
                    migrated.value_schema,
                ) == (
                    definition.value_type,
                    1,
                    definition.display_name,
                    definition.display_priority,
                    definition.value_schema,
                )
                assert migrated.facetable and migrated.searchable and migrated.is_system
                assert await _linked_kinds(session, migrated.id) == set(
                    definition.applicable_kind_keys
                )

            [kept] = await _definitions_for_key(session, custom, "warranty_until")
            assert (kept.id, kept.value_type, kept.display_name, kept.is_system) == (
                own.id,
                "text",
                "Warranty note",
                False,
            )
            assert await _linked_kinds(session, kept.id) == set()
            for key in ("best_before", "service_interval", "last_serviced"):
                [migrated] = await _definitions_for_key(session, custom, key)
                assert migrated.id == due_date_property_definition_id(custom, key)

            for definition in DUE_DATE_PROPERTY_DEFINITIONS:
                [untouched] = await _definitions_for_key(session, fresh, definition.stable_key)
                assert untouched.id == due_date_property_definition_id(fresh, definition.stable_key)
    finally:
        await engine.dispose()
        await _truncate()


@pytest.mark.asyncio
async def test_due_catalogue_endpoint_reports_reasons_visibility_and_limits(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    today = date(2026, 6, 1)
    within_days = 10
    horizon = date(2026, 6, 11)
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("due-dates-endpoint-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, bootstrap = await _bootstrap(
                    client, email="due-main@example.test", workspace_name="Due main"
                )
                workspace_id = uuid.UUID(bootstrap["workspace"]["id"])
                definitions = await _active_definitions(app, workspace_id)
                parent = await _create_node(client, headers, name="Kitchen", kind="place")

                names = (
                    "warranty_today",
                    "warranty_last",
                    "warranty_ended",
                    "warranty_after",
                    "expiry_last",
                    "expiry_overdue",
                    "expiry_after",
                    "proposed",
                    "edited",
                    "archived",
                    "deleted",
                    "service_today",
                    "service_last",
                    "service_after",
                    "service_overdue",
                    "multi",
                )
                nodes = {
                    name: await _create_node(
                        client,
                        headers,
                        name=name.replace("_", " ").title(),
                        parent_id=parent["id"] if name == "warranty_today" else None,
                    )
                    for name in names
                }
                ids = {name: uuid.UUID(str(node["id"])) for name, node in nodes.items()}

                async def value(
                    name: str,
                    key: str,
                    raw: object,
                    *,
                    unit: str | None = None,
                    review_state: str = "accepted",
                ) -> None:
                    await _set_value(
                        app,
                        workspace_id=workspace_id,
                        node_id=ids[name],
                        definition=definitions[key],
                        value=raw,
                        unit=unit,
                        review_state=review_state,
                    )

                await value("warranty_today", "warranty_until", today.isoformat())
                await value("warranty_last", "warranty_until", horizon.isoformat())
                await value("warranty_ended", "warranty_until", date(2026, 5, 31).isoformat())
                await value("warranty_after", "warranty_until", date(2026, 6, 12).isoformat())
                await value("expiry_last", "best_before", horizon.isoformat())
                await value("expiry_overdue", "best_before", date(2026, 5, 31).isoformat())
                await value("expiry_after", "best_before", date(2026, 6, 12).isoformat())
                await value("proposed", "best_before", today.isoformat(), review_state="proposed")
                await value("edited", "best_before", today.isoformat(), review_state="edited")
                await value("archived", "best_before", today.isoformat())
                await value("deleted", "best_before", today.isoformat())
                await value("service_today", "last_serviced", date(2026, 5, 31).isoformat())
                await value("service_today", "service_interval", 1, unit="days")
                await value("service_last", "last_serviced", today.isoformat())
                await value("service_last", "service_interval", 10, unit="days")
                await value("service_after", "last_serviced", date(2026, 6, 2).isoformat())
                await value("service_after", "service_interval", 10, unit="days")
                await value("service_overdue", "last_serviced", date(2026, 5, 30).isoformat())
                await value("service_overdue", "service_interval", 1, unit="days")
                await value("multi", "warranty_until", today.isoformat())
                await value("multi", "best_before", today.isoformat())
                await value("multi", "last_serviced", date(2026, 5, 31).isoformat())
                await value("multi", "service_interval", 1, unit="days")

                async with app.state.session_factory() as session:
                    archived = await session.get(Node, ids["archived"])
                    assert archived is not None
                    archived.archived_at = datetime.now(UTC)
                    archived.record_state = "archived"
                    deleted = await session.get(Node, ids["deleted"])
                    assert deleted is not None
                    deleted.deleted_at = datetime.now(UTC)
                    await session.commit()
                    versions = {
                        name: int(
                            await session.scalar(select(Node.version).where(Node.id == node_id))
                            or 0
                        )
                        for name, node_id in ids.items()
                    }

                created_other = await client.post(
                    "/api/v1/identity/workspaces",
                    headers=headers,
                    json={"name": "Due other", "slug": "due-other"},
                )
                assert created_other.status_code == 201, created_other.text
                other_workspace_id = uuid.UUID(created_other.json()["id"])
                switched = await client.post(
                    "/api/v1/auth/switch-workspace",
                    headers=headers,
                    json={"workspace_id": str(other_workspace_id)},
                )
                assert switched.status_code == 200, switched.text
                other_headers = {"X-CSRF-Token": switched.json()["csrf_token"]}
                other_definitions = await _active_definitions(app, other_workspace_id)
                foreign = await _create_node(client, other_headers, name="Foreign due")
                await _set_value(
                    app,
                    workspace_id=other_workspace_id,
                    node_id=uuid.UUID(str(foreign["id"])),
                    definition=other_definitions["best_before"],
                    value=today.isoformat(),
                )
                custom = await _create_node(client, other_headers, name="Custom warranty")
                async with app.state.session_factory() as session:
                    await session.execute(
                        sa.update(AttributeDefinition)
                        .where(
                            AttributeDefinition.workspace_id == other_workspace_id,
                            AttributeDefinition.stable_key == "warranty_until",
                            AttributeDefinition.retired_at.is_(None),
                        )
                        .values(retired_at=datetime.now(UTC))
                    )
                    session.add(
                        AttributeDefinition(
                            id=uuid.uuid7(),
                            workspace_id=other_workspace_id,
                            stable_key="warranty_until",
                            revision=2,
                            display_name="Warranty note",
                            value_type="text",
                            value_schema={},
                            facetable=True,
                            searchable=True,
                            display_priority=45,
                            is_system=False,
                        )
                    )
                    await session.commit()
                custom_definition = (await _active_definitions(app, other_workspace_id))[
                    "warranty_until"
                ]
                await _set_value(
                    app,
                    workspace_id=other_workspace_id,
                    node_id=uuid.UUID(str(custom["id"])),
                    definition=custom_definition,
                    value=today.isoformat(),
                )
                other_due = await _query_due(client, today, within_days=within_days, limit=200)
                assert {(item["node_id"], item["reason"]) for item in other_due["items"]} == {
                    (str(foreign["id"]), "expiry")
                }
                switched_back = await client.post(
                    "/api/v1/auth/switch-workspace",
                    headers=other_headers,
                    json={"workspace_id": str(workspace_id)},
                )
                assert switched_back.status_code == 200, switched_back.text

                response = await _query_due(client, today, within_days=within_days, limit=200)
                items = response["items"]
                expected = {
                    (str(ids["warranty_today"]), "warranty"),
                    (str(ids["warranty_last"]), "warranty"),
                    (str(ids["expiry_last"]), "expiry"),
                    (str(ids["expiry_overdue"]), "expiry"),
                    (str(ids["edited"]), "expiry"),
                    (str(ids["service_today"]), "service"),
                    (str(ids["service_last"]), "service"),
                    (str(ids["service_overdue"]), "service"),
                    (str(ids["multi"]), "warranty"),
                    (str(ids["multi"]), "expiry"),
                    (str(ids["multi"]), "service"),
                }
                assert {(item["node_id"], item["reason"]) for item in items} == expected
                assert response["total"] == len(items) == len(expected)
                assert response["overdue"] == 2
                assert (
                    sum(1 for item in items if item["due_on"] < today.isoformat())
                    == response["overdue"]
                )
                assert [
                    (
                        item["due_on"],
                        item["title"] or "",
                        item["node_id"],
                        item["reason"],
                    )
                    for item in items
                ] == sorted(
                    (
                        item["due_on"],
                        item["title"] or "",
                        item["node_id"],
                        item["reason"],
                    )
                    for item in items
                )

                warranty_today = next(
                    item
                    for item in items
                    if item["node_id"] == str(ids["warranty_today"])
                    and item["reason"] == "warranty"
                )
                assert warranty_today["title"] == "Warranty Today"
                assert warranty_today["kind"] == {"key": "item", "display_name": "Item"}
                assert warranty_today["place"] == "Kitchen"
                assert warranty_today["representative_media_id"] is None
                assert warranty_today["due_on"] == today.isoformat()
                assert warranty_today["node_revision"] == versions["warranty_today"]
                expiry_last = next(
                    item for item in items if item["node_id"] == str(ids["expiry_last"])
                )
                assert expiry_last["place"] is None
                assert expiry_last["due_on"] == horizon.isoformat()
                multi_items = [item for item in items if item["node_id"] == str(ids["multi"])]
                assert {item["reason"] for item in multi_items} == {
                    "warranty",
                    "expiry",
                    "service",
                }
                assert {item["due_on"] for item in multi_items} == {today.isoformat()}

                limited = await _query_due(client, today, within_days=within_days, limit=1)
                assert len(limited["items"]) == 1
                assert limited["items"][0] == items[0]
                assert limited["total"] == response["total"]
                assert limited["overdue"] == response["overdue"] == 2

                async with app.state.session_factory() as session:
                    await session.execute(
                        sa.update(AttributeDefinition)
                        .where(
                            AttributeDefinition.workspace_id == workspace_id,
                            AttributeDefinition.stable_key == "warranty_until",
                            AttributeDefinition.retired_at.is_(None),
                        )
                        .values(retired_at=datetime.now(UTC))
                    )
                    session.add(
                        AttributeDefinition(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            stable_key="warranty_until",
                            revision=2,
                            display_name="Warranty until",
                            value_type="date",
                            value_schema={},
                            facetable=True,
                            searchable=True,
                            display_priority=45,
                            is_system=True,
                        )
                    )
                    await session.commit()
                revised = await _query_due(client, today, within_days=within_days, limit=200)
                assert sum(1 for item in revised["items"] if item["reason"] == "warranty") == 3

                async with app.state.session_factory() as session:
                    await session.execute(
                        sa.update(AttributeDefinition)
                        .where(
                            AttributeDefinition.workspace_id == workspace_id,
                            AttributeDefinition.stable_key == "warranty_until",
                            AttributeDefinition.retired_at.is_(None),
                        )
                        .values(retired_at=datetime.now(UTC))
                    )
                    await session.commit()
                retired = await _query_due(client, today, within_days=within_days, limit=200)
                assert all(item["reason"] != "warranty" for item in retired["items"])
                assert retired["total"] == response["total"] - 3
                assert retired["overdue"] == response["overdue"]
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_due_catalogue_endpoint_computes_service_intervals_and_ignores_invalid_inputs(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("due-service-endpoint-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, bootstrap = await _bootstrap(
                    client, email="due-service@example.test", workspace_name="Due service"
                )
                workspace_id = uuid.UUID(bootstrap["workspace"]["id"])
                definitions = await _active_definitions(app, workspace_id)
                names = (
                    "month_end",
                    "leap_month",
                    "leap_year",
                    "purchase_fallback",
                    "last_override",
                    "days_unit",
                    "weeks_unit",
                    "unknown_unit",
                    "zero_interval",
                    "beyond_year",
                    "huge_interval",
                    "no_base",
                    "fractional_interval",
                    "service_last",
                    "service_after",
                )
                nodes = {
                    name: await _create_node(client, headers, name=name.replace("_", " ").title())
                    for name in names
                }
                ids = {name: uuid.UUID(str(node["id"])) for name, node in nodes.items()}

                async def value(
                    name: str,
                    key: str,
                    raw: object,
                    *,
                    unit: str | None = None,
                ) -> None:
                    await _set_value(
                        app,
                        workspace_id=workspace_id,
                        node_id=ids[name],
                        definition=definitions[key],
                        value=raw,
                        unit=unit,
                    )

                await value("month_end", "last_serviced", date(2026, 1, 31).isoformat())
                await value("month_end", "service_interval", 1, unit="months")
                await value("leap_month", "last_serviced", date(2024, 1, 31).isoformat())
                await value("leap_month", "service_interval", 1, unit="months")
                await value("leap_year", "last_serviced", date(2024, 2, 29).isoformat())
                await value("leap_year", "service_interval", 1, unit="years")
                await value("purchase_fallback", "purchase_date", date(2026, 5, 1).isoformat())
                await value("purchase_fallback", "service_interval", 1, unit="months")
                await value("last_override", "purchase_date", date(2020, 1, 1).isoformat())
                await value("last_override", "last_serviced", date(2026, 4, 1).isoformat())
                await value("last_override", "service_interval", 2, unit="months")
                await value("days_unit", "last_serviced", date(2026, 5, 1).isoformat())
                await value("days_unit", "service_interval", 10, unit="days")
                await value("weeks_unit", "last_serviced", date(2026, 5, 1).isoformat())
                await value("weeks_unit", "service_interval", 2, unit="weeks")
                await value("unknown_unit", "last_serviced", date(2026, 5, 1).isoformat())
                await value("unknown_unit", "service_interval", 1, unit="fortnights")
                await value("zero_interval", "last_serviced", date(2026, 5, 1).isoformat())
                await value("zero_interval", "service_interval", 0, unit="months")
                await value("beyond_year", "last_serviced", date(9999, 12, 1).isoformat())
                await value("beyond_year", "service_interval", 1, unit="months")
                await value("huge_interval", "last_serviced", date(2026, 1, 1).isoformat())
                await value("huge_interval", "service_interval", 999_999_999, unit="months")
                await value("no_base", "service_interval", 1, unit="months")
                await value("fractional_interval", "last_serviced", date(2026, 5, 1).isoformat())
                await value("fractional_interval", "service_interval", 1.5, unit="months")
                await value("service_last", "last_serviced", date(2026, 6, 4).isoformat())
                await value("service_last", "service_interval", 10, unit="days")
                await value("service_after", "last_serviced", date(2026, 6, 5).isoformat())
                await value("service_after", "service_interval", 10, unit="days")

                async def due_on_for(today: date, within_days: int, name: str) -> str | None:
                    result = await _query_due(client, today, within_days=within_days, limit=200)
                    matches = [
                        item
                        for item in result["items"]
                        if item["node_id"] == str(ids[name]) and item["reason"] == "service"
                    ]
                    if not matches:
                        return None
                    assert len(matches) == 1
                    return matches[0]["due_on"]

                assert await due_on_for(date(2026, 2, 1), 60, "month_end") == "2026-02-28"
                assert await due_on_for(date(2024, 2, 1), 60, "leap_month") == "2024-02-29"
                assert await due_on_for(date(2025, 2, 1), 60, "leap_year") == "2025-02-28"

                result = await _query_due(client, date(2026, 5, 15), within_days=30, limit=200)
                items = result["items"]
                by_name = {
                    name: [
                        item
                        for item in items
                        if item["node_id"] == str(node_id) and item["reason"] == "service"
                    ]
                    for name, node_id in ids.items()
                }
                assert len(by_name["purchase_fallback"]) == 1
                assert by_name["purchase_fallback"][0]["due_on"] == "2026-06-01"
                assert len(by_name["last_override"]) == 1
                assert by_name["last_override"][0]["due_on"] == "2026-06-01"
                assert by_name["days_unit"][0]["due_on"] == "2026-05-11"
                assert by_name["weeks_unit"][0]["due_on"] == "2026-05-15"
                assert by_name["service_last"][0]["due_on"] == "2026-06-14"
                assert by_name["service_after"] == []
                for name in (
                    "unknown_unit",
                    "zero_interval",
                    "beyond_year",
                    "huge_interval",
                    "no_base",
                    "fractional_interval",
                ):
                    assert by_name[name] == []
                assert result["total"] == 8
                assert result["overdue"] == 4
    finally:
        await _truncate()
