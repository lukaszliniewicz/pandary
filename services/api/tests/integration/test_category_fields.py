import importlib.util
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import httpx
import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from pydantic import SecretStr
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AttributeDefinition,
    AuditEvent,
    NodeKind,
    NodeKindAttribute,
    Taxon,
    TaxonAttribute,
    Workspace,
    WorkspaceMember,
)
from pandary.domain.bootstrap import seed_workspace_defaults
from pandary.domain.category_fields import (
    DEFAULT_CATEGORY_FIELD_DEFINITIONS,
    seed_default_category_fields,
)
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
OWNER_EMAIL = "category-fields@example.test"
OWNER_PASSWORD = "a long category fields test password"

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


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], dict[str, Any]]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": OWNER_EMAIL,
            "password": OWNER_PASSWORD,
            "workspace_name": "Category fields",
        },
    )
    assert response.status_code == 201, response.text
    body = cast(dict[str, Any], response.json())
    return {"X-CSRF-Token": body["csrf_token"]}, body


async def _login_workspace(client: httpx.AsyncClient, *, workspace_slug: str) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": OWNER_EMAIL,
            "password": OWNER_PASSWORD,
            "workspace_slug": workspace_slug,
            "client_kind": "web",
        },
    )
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


async def _seed_workspace(app: Any, *, owner_id: uuid.UUID, role: str, suffix: str) -> Workspace:
    workspace = Workspace(
        id=uuid.uuid7(),
        owner_account_id=owner_id,
        name=f"Category fields {suffix}",
        slug=f"category-fields-{suffix}",
    )
    async with app.state.session_factory() as session:
        session.add(workspace)
        session.add(
            WorkspaceMember(
                id=uuid.uuid7(),
                workspace_id=workspace.id,
                account_id=owner_id,
                role=role,
            )
        )
        await session.flush()
        await seed_workspace_defaults(session, workspace.id)
        await session.commit()
    return workspace


async def _field_policy_snapshot(
    session: Any, *, workspace_id: uuid.UUID, category_key: str
) -> tuple[int, tuple[tuple[str, int, bool, bool], ...]]:
    category = await session.scalar(
        select(Taxon).where(
            Taxon.workspace_id == workspace_id,
            Taxon.stable_key == category_key,
            Taxon.parent_id.is_(None),
        )
    )
    assert category is not None
    rows = list(
        await session.execute(
            select(
                AttributeDefinition.stable_key,
                TaxonAttribute.importance,
                TaxonAttribute.inherited,
                TaxonAttribute.required,
            )
            .join(
                AttributeDefinition,
                (AttributeDefinition.id == TaxonAttribute.attribute_definition_id)
                & (AttributeDefinition.workspace_id == TaxonAttribute.workspace_id),
            )
            .where(
                TaxonAttribute.workspace_id == workspace_id,
                TaxonAttribute.taxon_id == category.id,
            )
        )
    )
    return category.revision, tuple(sorted(tuple(row) for row in rows))


def _migration_module() -> ModuleType:
    path = (
        Path(__file__).parents[2]
        / "migrations"
        / "versions"
        / "e3b7c2a4d901_seed_category_fields.py"
    )
    spec = importlib.util.spec_from_file_location("category_fields_seed_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _run_seed_migration_again() -> None:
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


@pytest.mark.asyncio
async def test_category_properties_defaults_inheritance_permissions_and_backfill(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("category-fields-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
                owner_headers, bootstrap = await _bootstrap(owner)
                workspace_id = uuid.UUID(str(bootstrap["workspace"]["id"]))
                owner_id = uuid.UUID(str(bootstrap["account"]["id"]))
                member_workspace = await _seed_workspace(
                    app, owner_id=owner_id, role="member", suffix="member"
                )
                async with app.state.session_factory() as session:
                    field_keys = [item.stable_key for item in DEFAULT_CATEGORY_FIELD_DEFINITIONS]
                    member_tools_id = await session.scalar(
                        select(Taxon.id).where(
                            Taxon.workspace_id == member_workspace.id,
                            Taxon.stable_key == "tools",
                            Taxon.parent_id.is_(None),
                        )
                    )
                    member_brand = await session.scalar(
                        select(AttributeDefinition).where(
                            AttributeDefinition.workspace_id == member_workspace.id,
                            AttributeDefinition.stable_key == "brand",
                            AttributeDefinition.retired_at.is_(None),
                        )
                    )
                    assert member_tools_id is not None and member_brand is not None
                    member_brand_link = await session.scalar(
                        select(TaxonAttribute).where(
                            TaxonAttribute.workspace_id == member_workspace.id,
                            TaxonAttribute.taxon_id == member_tools_id,
                            TaxonAttribute.attribute_definition_id == member_brand.id,
                        )
                    )
                    assert member_brand_link is not None
                    member_brand_link.importance = 6
                    member_brand_link.inherited = False
                    member_brand_link.required = True
                    definitions_before = int(
                        await session.scalar(
                            sa.select(sa.func.count(AttributeDefinition.id)).where(
                                AttributeDefinition.workspace_id == member_workspace.id,
                                AttributeDefinition.stable_key.in_(field_keys),
                            )
                        )
                        or 0
                    )
                    links_before = int(
                        await session.scalar(
                            sa.select(sa.func.count(TaxonAttribute.taxon_id))
                            .join(
                                AttributeDefinition,
                                AttributeDefinition.id == TaxonAttribute.attribute_definition_id,
                            )
                            .where(
                                TaxonAttribute.workspace_id == member_workspace.id,
                                AttributeDefinition.stable_key.in_(field_keys),
                            )
                        )
                        or 0
                    )
                    await session.commit()
                    await seed_default_category_fields(session, member_workspace.id)
                    await session.commit()
                    definitions_after = int(
                        await session.scalar(
                            sa.select(sa.func.count(AttributeDefinition.id)).where(
                                AttributeDefinition.workspace_id == member_workspace.id,
                                AttributeDefinition.stable_key.in_(field_keys),
                            )
                        )
                        or 0
                    )
                    links_after = int(
                        await session.scalar(
                            sa.select(sa.func.count(TaxonAttribute.taxon_id))
                            .join(
                                AttributeDefinition,
                                AttributeDefinition.id == TaxonAttribute.attribute_definition_id,
                            )
                            .where(
                                TaxonAttribute.workspace_id == member_workspace.id,
                                AttributeDefinition.stable_key.in_(field_keys),
                            )
                        )
                        or 0
                    )
                    preserved_seed_link = await session.scalar(
                        select(TaxonAttribute).where(
                            TaxonAttribute.workspace_id == member_workspace.id,
                            TaxonAttribute.taxon_id == member_tools_id,
                            TaxonAttribute.attribute_definition_id == member_brand.id,
                        )
                    )
                    assert definitions_after == definitions_before
                    assert links_after == links_before
                    assert preserved_seed_link is not None
                    assert preserved_seed_link.importance == 6
                    assert preserved_seed_link.inherited is False
                    assert preserved_seed_link.required is True

                preservation_workspace = await _seed_workspace(
                    app, owner_id=owner_id, role="admin", suffix="preservation"
                )
                async with app.state.session_factory() as session:
                    retired_brand = await session.scalar(
                        select(AttributeDefinition).where(
                            AttributeDefinition.workspace_id == preservation_workspace.id,
                            AttributeDefinition.stable_key == "brand",
                        )
                    )
                    tools_category = await session.scalar(
                        select(Taxon).where(
                            Taxon.workspace_id == preservation_workspace.id,
                            Taxon.stable_key == "tools",
                            Taxon.parent_id.is_(None),
                        )
                    )
                    books_category = await session.scalar(
                        select(Taxon).where(
                            Taxon.workspace_id == preservation_workspace.id,
                            Taxon.stable_key == "books-media",
                            Taxon.parent_id.is_(None),
                        )
                    )
                    quantity_definition = await session.scalar(
                        select(AttributeDefinition).where(
                            AttributeDefinition.workspace_id == preservation_workspace.id,
                            AttributeDefinition.stable_key == "quantity",
                            AttributeDefinition.retired_at.is_(None),
                        )
                    )
                    assert (
                        retired_brand is not None
                        and tools_category is not None
                        and books_category is not None
                        and quantity_definition is not None
                    )
                    retired_brand.retired_at = datetime.now(UTC)
                    tools_links = list(
                        await session.scalars(
                            select(TaxonAttribute).where(
                                TaxonAttribute.workspace_id == preservation_workspace.id,
                                TaxonAttribute.taxon_id == tools_category.id,
                            )
                        )
                    )
                    quantity_link = next(
                        link
                        for link in tools_links
                        if link.attribute_definition_id == quantity_definition.id
                    )
                    for link in tools_links:
                        if link.attribute_definition_id != quantity_definition.id:
                            await session.delete(link)
                    quantity_link.importance = 13
                    quantity_link.inherited = False
                    quantity_link.required = True
                    tools_category.revision = 3
                    await session.execute(
                        delete(TaxonAttribute).where(
                            TaxonAttribute.workspace_id == preservation_workspace.id,
                            TaxonAttribute.taxon_id == books_category.id,
                        )
                    )
                    books_category.revision = 2
                    await session.commit()

                    tools_policy_before = await _field_policy_snapshot(
                        session,
                        workspace_id=preservation_workspace.id,
                        category_key="tools",
                    )
                    empty_policy_before = await _field_policy_snapshot(
                        session,
                        workspace_id=preservation_workspace.id,
                        category_key="books-media",
                    )
                    await seed_default_category_fields(session, preservation_workspace.id)
                    await session.commit()
                    assert (
                        await _field_policy_snapshot(
                            session,
                            workspace_id=preservation_workspace.id,
                            category_key="tools",
                        )
                        == tools_policy_before
                    )
                    assert (
                        await _field_policy_snapshot(
                            session,
                            workspace_id=preservation_workspace.id,
                            category_key="books-media",
                        )
                        == empty_policy_before
                    )
                    retired_brand_history = list(
                        await session.scalars(
                            select(AttributeDefinition).where(
                                AttributeDefinition.workspace_id == preservation_workspace.id,
                                AttributeDefinition.stable_key == "brand",
                            )
                        )
                    )
                    assert len(retired_brand_history) == 1
                    assert retired_brand_history[0].retired_at is not None

                categories = await owner.get(
                    "/api/v1/metadata/categories", params={"include_legacy": False}
                )
                assert categories.status_code == 200, categories.text
                tools = next(
                    category for category in categories.json() if category["stable_key"] == "tools"
                )
                root_id = uuid.UUID(tools["id"])
                defaults = await owner.get(f"/api/v1/metadata/categories/{root_id}/properties")
                assert defaults.status_code == 200, defaults.text
                assert defaults.json()["category_revision"] == 1
                default_properties = defaults.json()["properties"]
                assert [field["key"] for field in default_properties] == [
                    "quantity",
                    "colour",
                    "material",
                    "condition",
                    "brand",
                    "model",
                    "part_number",
                    "serial_number",
                    "size",
                    "power",
                    "voltage",
                ]
                assert [field["importance"] for field in default_properties] == list(
                    range(100, 89, -1)
                )
                assert all(field["inherited"] is True for field in default_properties)

                async with app.state.session_factory() as session:
                    definitions = list(
                        await session.scalars(
                            select(AttributeDefinition).where(
                                AttributeDefinition.workspace_id == workspace_id,
                                AttributeDefinition.stable_key.in_(
                                    [item.stable_key for item in DEFAULT_CATEGORY_FIELD_DEFINITIONS]
                                ),
                            )
                        )
                    )
                    assert len(definitions) == len(DEFAULT_CATEGORY_FIELD_DEFINITIONS)
                    assert all(
                        definition.searchable
                        and definition.display_priority == 40
                        and definition.is_system
                        for definition in definitions
                    )
                    kind_links = list(
                        await session.execute(
                            select(NodeKind.stable_key, NodeKindAttribute.attribute_definition_id)
                            .join(
                                NodeKindAttribute,
                                (NodeKindAttribute.node_kind_id == NodeKind.id)
                                & (NodeKindAttribute.workspace_id == NodeKind.workspace_id),
                            )
                            .where(
                                NodeKind.workspace_id == workspace_id,
                                NodeKindAttribute.attribute_definition_id.in_(
                                    {definition.id for definition in definitions}
                                ),
                            )
                        )
                    )
                    assert {kind_key for kind_key, _definition_id in kind_links} == {
                        "item",
                        "book",
                        "document",
                    }

                child_id = uuid.uuid7()
                created_child = await owner.post(
                    "/api/v1/metadata/categories",
                    headers=owner_headers,
                    json={
                        "id": str(child_id),
                        "parent_id": str(root_id),
                        "stable_key": "category-fields-child",
                        "display_name": "Category fields child",
                    },
                )
                assert created_child.status_code == 201, created_child.text
                inherited = await owner.get(f"/api/v1/metadata/categories/{child_id}/properties")
                assert inherited.status_code == 200, inherited.text
                root_brand = next(
                    field for field in inherited.json()["properties"] if field["key"] == "brand"
                )
                assert root_brand["from_category_id"] == str(root_id)

                operation_id = uuid.uuid7()
                replace_payload = {
                    "expected_revision": 1,
                    "operation_id": str(operation_id),
                    "properties": [
                        {
                            "definition_id": root_brand["definition_id"],
                            "importance": 8,
                            "inherited": True,
                        }
                    ],
                }
                replaced = await owner.put(
                    f"/api/v1/metadata/categories/{child_id}/properties",
                    headers=owner_headers,
                    json=replace_payload,
                )
                assert replaced.status_code == 200, replaced.text
                assert replaced.json()["category_revision"] == 2
                assert replaced.json()["properties"][0]["from_category_id"] == str(child_id)
                direct = await owner.get(
                    f"/api/v1/metadata/categories/{child_id}/properties",
                    params={"inherited": False},
                )
                assert [field["key"] for field in direct.json()["properties"]] == ["brand"]

                replay = await owner.put(
                    f"/api/v1/metadata/categories/{child_id}/properties",
                    headers=owner_headers,
                    json=replace_payload,
                )
                assert replay.status_code == 200, replay.text
                assert replay.json() == replaced.json()
                stale = await owner.put(
                    f"/api/v1/metadata/categories/{child_id}/properties",
                    headers=owner_headers,
                    json={
                        "expected_revision": 1,
                        "operation_id": str(uuid.uuid7()),
                        "properties": [],
                    },
                )
                assert stale.status_code == 409, stale.text
                async with app.state.session_factory() as session:
                    audit_count = int(
                        await session.scalar(
                            sa.select(sa.func.count(AuditEvent.id)).where(
                                AuditEvent.workspace_id == workspace_id,
                                AuditEvent.action == "category.properties.updated",
                                AuditEvent.operation_id == operation_id,
                            )
                        )
                        or 0
                    )
                    assert audit_count == 1

                other_brand_id: uuid.UUID
                async with app.state.session_factory() as session:
                    other_brand_id = await session.scalar(
                        select(AttributeDefinition.id).where(
                            AttributeDefinition.workspace_id == member_workspace.id,
                            AttributeDefinition.stable_key == "brand",
                            AttributeDefinition.retired_at.is_(None),
                        )
                    )
                cross_workspace = await owner.put(
                    f"/api/v1/metadata/categories/{child_id}/properties",
                    headers=owner_headers,
                    json={
                        "expected_revision": 2,
                        "operation_id": str(uuid.uuid7()),
                        "properties": [{"definition_id": str(other_brand_id)}],
                    },
                )
                assert cross_workspace.status_code == 404, cross_workspace.text

                old_brand_id = uuid.UUID(root_brand["definition_id"])
                new_brand_id = uuid.uuid7()
                async with app.state.session_factory() as session:
                    old_brand = await session.get(AttributeDefinition, old_brand_id)
                    assert old_brand is not None
                    old_brand.retired_at = datetime.now(UTC)
                    session.add(
                        AttributeDefinition(
                            id=new_brand_id,
                            workspace_id=workspace_id,
                            stable_key="brand",
                            revision=old_brand.revision + 1,
                            display_name="Brand successor",
                            value_type="text",
                            value_schema={},
                            facetable=True,
                            searchable=True,
                            display_priority=40,
                            is_system=True,
                        )
                    )
                    await session.commit()
                resolved = await owner.get(f"/api/v1/metadata/categories/{child_id}/properties")
                resolved_brand = next(
                    field for field in resolved.json()["properties"] if field["key"] == "brand"
                )
                assert resolved_brand["definition_id"] == str(new_brand_id)
                assert resolved_brand["display_name"] == "Brand successor"
                retired_assignment = await owner.put(
                    f"/api/v1/metadata/categories/{child_id}/properties",
                    headers=owner_headers,
                    json={
                        "expected_revision": 2,
                        "operation_id": str(uuid.uuid7()),
                        "properties": [{"definition_id": str(old_brand_id)}],
                    },
                )
                assert retired_assignment.status_code == 422, retired_assignment.text

            async with httpx.AsyncClient(transport=transport, base_url="http://test") as member:
                member_headers = await _login_workspace(
                    member, workspace_slug=member_workspace.slug
                )
                member_categories = await member.get(
                    "/api/v1/metadata/categories", params={"include_legacy": False}
                )
                member_tools = next(
                    category
                    for category in member_categories.json()
                    if category["stable_key"] == "tools"
                )
                read_response = await member.get(
                    f"/api/v1/metadata/categories/{member_tools['id']}/properties"
                )
                assert read_response.status_code == 200, read_response.text
                denied = await member.put(
                    f"/api/v1/metadata/categories/{member_tools['id']}/properties",
                    headers=member_headers,
                    json={
                        "expected_revision": 1,
                        "operation_id": str(uuid.uuid7()),
                        "properties": [],
                    },
                )
                assert denied.status_code == 403, denied.text

            async with app.state.session_factory() as session:
                active_brand = await session.scalar(
                    select(AttributeDefinition).where(
                        AttributeDefinition.workspace_id == workspace_id,
                        AttributeDefinition.stable_key == "brand",
                        AttributeDefinition.retired_at.is_(None),
                    )
                )
                assert active_brand is not None
                active_brand.display_name = "User customized brand"
                root_brand_link = await session.scalar(
                    select(TaxonAttribute).where(
                        TaxonAttribute.workspace_id == workspace_id,
                        TaxonAttribute.taxon_id == root_id,
                        TaxonAttribute.attribute_definition_id == old_brand_id,
                    )
                )
                assert root_brand_link is not None
                root_brand_link.importance = 7
                root_brand_link.inherited = False
                root_brand_link.required = True
                await session.execute(
                    delete(TaxonAttribute).where(TaxonAttribute.workspace_id == member_workspace.id)
                )
                await session.execute(
                    delete(NodeKindAttribute).where(
                        NodeKindAttribute.workspace_id == member_workspace.id,
                        NodeKindAttribute.attribute_definition_id.in_(
                            select(AttributeDefinition.id).where(
                                AttributeDefinition.workspace_id == member_workspace.id,
                                AttributeDefinition.stable_key.in_(
                                    [item.stable_key for item in DEFAULT_CATEGORY_FIELD_DEFINITIONS]
                                ),
                            )
                        ),
                    )
                )
                await session.execute(
                    delete(AttributeDefinition).where(
                        AttributeDefinition.workspace_id == member_workspace.id,
                        AttributeDefinition.stable_key.in_(
                            [item.stable_key for item in DEFAULT_CATEGORY_FIELD_DEFINITIONS]
                        ),
                    )
                )
                await session.commit()

            await _run_seed_migration_again()

            async with app.state.session_factory() as session:
                preserved_definition = await session.scalar(
                    select(AttributeDefinition).where(
                        AttributeDefinition.workspace_id == workspace_id,
                        AttributeDefinition.stable_key == "brand",
                        AttributeDefinition.retired_at.is_(None),
                    )
                )
                preserved_link = await session.scalar(
                    select(TaxonAttribute).where(
                        TaxonAttribute.workspace_id == workspace_id,
                        TaxonAttribute.taxon_id == root_id,
                        TaxonAttribute.attribute_definition_id == old_brand_id,
                    )
                )
                assert preserved_definition is not None
                assert preserved_definition.display_name == "User customized brand"
                assert preserved_link is not None
                assert preserved_link.importance == 7
                assert preserved_link.inherited is False
                assert preserved_link.required is True

                retired_brand_history = list(
                    await session.scalars(
                        select(AttributeDefinition).where(
                            AttributeDefinition.workspace_id == preservation_workspace.id,
                            AttributeDefinition.stable_key == "brand",
                        )
                    )
                )
                assert len(retired_brand_history) == 1
                assert retired_brand_history[0].retired_at is not None
                assert (
                    await _field_policy_snapshot(
                        session,
                        workspace_id=preservation_workspace.id,
                        category_key="tools",
                    )
                    == tools_policy_before
                )
                assert (
                    await _field_policy_snapshot(
                        session,
                        workspace_id=preservation_workspace.id,
                        category_key="books-media",
                    )
                    == empty_policy_before
                )

                backfilled_definitions = list(
                    await session.scalars(
                        select(AttributeDefinition).where(
                            AttributeDefinition.workspace_id == member_workspace.id,
                            AttributeDefinition.stable_key.in_(
                                [item.stable_key for item in DEFAULT_CATEGORY_FIELD_DEFINITIONS]
                            ),
                            AttributeDefinition.retired_at.is_(None),
                        )
                    )
                )
                backfilled_keys = {definition.stable_key for definition in backfilled_definitions}
                assert backfilled_keys == {
                    "model",
                    "part_number",
                    "serial_number",
                    "storage_capacity",
                    "battery_capacity",
                    "voltage",
                    "power",
                    "volume_capacity",
                    "size",
                    "care_instructions",
                    "connectors",
                }
                assert backfilled_keys.isdisjoint(
                    {
                        "document_date",
                        "issuer",
                        "reference",
                        "invoice_number",
                        "due_date",
                        "total",
                        "currency",
                    }
                )
                member_tools_id = await session.scalar(
                    select(Taxon.id).where(
                        Taxon.workspace_id == member_workspace.id,
                        Taxon.stable_key == "tools",
                        Taxon.parent_id.is_(None),
                    )
                )
                member_tools_properties = list(
                    await session.execute(
                        select(TaxonAttribute, AttributeDefinition)
                        .join(
                            AttributeDefinition,
                            AttributeDefinition.id == TaxonAttribute.attribute_definition_id,
                        )
                        .where(
                            TaxonAttribute.workspace_id == member_workspace.id,
                            TaxonAttribute.taxon_id == member_tools_id,
                        )
                    )
                )
                assert {definition.stable_key for _link, definition in member_tools_properties} >= {
                    "brand",
                    "model",
                    "part_number",
                    "serial_number",
                    "size",
                    "power",
                    "voltage",
                }
    finally:
        await _truncate()
