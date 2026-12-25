"""Disposable PostgreSQL acceptance for the manufacturer-to-brand merge migration."""

from __future__ import annotations

import importlib.util
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from pandary.db.models import (
    Account,
    AttributeDefinition,
    Node,
    NodeAttributeValue,
    NodeKind,
    NodeKindAttribute,
    Taxon,
    TaxonAttribute,
    Workspace,
    WorkspaceMember,
)
from pandary.db.models.search import CatalogueDocument
from pandary.domain.bootstrap import seed_workspace_defaults

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]

_MIGRATION_FILE = "f2b7c9d4e610_merge_manufacturer_into_brand.py"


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
    spec = importlib.util.spec_from_file_location("manufacturer_brand_merge_migration", path)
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


async def _seed_workspace(
    session: AsyncSession,
    *,
    owner_id: uuid.UUID,
    name: str,
    slug: str,
    retire_brand: bool = False,
) -> uuid.UUID:
    workspace = Workspace(
        id=uuid.uuid7(),
        owner_account_id=owner_id,
        name=name,
        slug=slug,
    )
    session.add(workspace)
    session.add(
        WorkspaceMember(
            id=uuid.uuid7(),
            workspace_id=workspace.id,
            account_id=owner_id,
            role="owner",
        )
    )
    await session.flush()
    await seed_workspace_defaults(session, workspace.id)
    existing_manufacturer = await session.scalar(
        select(AttributeDefinition.id).where(
            AttributeDefinition.workspace_id == workspace.id,
            AttributeDefinition.stable_key == "manufacturer",
        )
    )
    if existing_manufacturer is None:
        manufacturer = AttributeDefinition(
            id=uuid.uuid7(),
            workspace_id=workspace.id,
            stable_key="manufacturer",
            revision=1,
            display_name="Manufacturer",
            value_type="text",
            value_schema={},
            facetable=False,
            searchable=True,
            display_priority=60,
            is_system=True,
        )
        session.add(manufacturer)
        await session.flush()
        node_kinds = list(
            await session.scalars(
                select(NodeKind).where(
                    NodeKind.workspace_id == workspace.id,
                    NodeKind.archived_at.is_(None),
                )
            )
        )
        for node_kind in node_kinds:
            session.add(
                NodeKindAttribute(
                    workspace_id=workspace.id,
                    node_kind_id=node_kind.id,
                    attribute_definition_id=manufacturer.id,
                    required=False,
                )
            )
    if retire_brand:
        brand = await session.scalar(
            select(AttributeDefinition).where(
                AttributeDefinition.workspace_id == workspace.id,
                AttributeDefinition.stable_key == "brand",
                AttributeDefinition.retired_at.is_(None),
            )
        )
        assert brand is not None
        brand.retired_at = datetime.now(UTC)
    await session.flush()
    return workspace.id


def _document(
    *,
    workspace_id: uuid.UUID,
    node: Node,
    attributes: dict[str, object],
) -> CatalogueDocument:
    return CatalogueDocument(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        node_id=node.id,
        source_version=node.version,
        parent_id=None,
        kind_key="item",
        title=node.provisional_name,
        description="",
        breadcrumb=[],
        taxonomy_paths=[],
        attributes=attributes,
        tags=[],
        bibliographic={},
        evidence_text="",
        representative_media_id=None,
        review_state="ready",
    )


@pytest.mark.asyncio
async def test_manufacturer_values_policies_links_and_projection_move_to_brand() -> None:
    assert DATABASE_URL is not None
    await _truncate()
    engine = create_async_engine(DATABASE_URL)
    try:
        async with AsyncSession(engine) as session, session.begin():
            owner = Account(
                id=uuid.uuid7(),
                email="manufacturer-brand@example.test",
                normalized_email="manufacturer-brand@example.test",
                password_hash="fixture-only",
            )
            session.add(owner)
            await session.flush()
            owner_id = owner.id
            workspace_id = await _seed_workspace(
                session,
                owner_id=owner_id,
                name="Manufacturer merge",
                slug="manufacturer-merge",
            )
            untouched_workspace_id = await _seed_workspace(
                session,
                owner_id=owner_id,
                name="No active brand",
                slug="no-active-brand",
                retire_brand=True,
            )

        async with AsyncSession(engine) as session, session.begin():
            brand = await session.scalar(
                select(AttributeDefinition).where(
                    AttributeDefinition.workspace_id == workspace_id,
                    AttributeDefinition.stable_key == "brand",
                    AttributeDefinition.retired_at.is_(None),
                )
            )
            manufacturer = await session.scalar(
                select(AttributeDefinition).where(
                    AttributeDefinition.workspace_id == workspace_id,
                    AttributeDefinition.stable_key == "manufacturer",
                    AttributeDefinition.retired_at.is_(None),
                )
            )
            item_kind = await session.scalar(
                select(NodeKind).where(
                    NodeKind.workspace_id == workspace_id,
                    NodeKind.stable_key == "item",
                )
            )
            book_kind = await session.scalar(
                select(NodeKind).where(
                    NodeKind.workspace_id == workspace_id,
                    NodeKind.stable_key == "book",
                )
            )
            tools = await session.scalar(
                select(Taxon).where(
                    Taxon.workspace_id == workspace_id,
                    Taxon.stable_key == "tools",
                    Taxon.parent_id.is_(None),
                )
            )
            books = await session.scalar(
                select(Taxon).where(
                    Taxon.workspace_id == workspace_id,
                    Taxon.stable_key == "books-media",
                    Taxon.parent_id.is_(None),
                )
            )
            assert all(
                row is not None for row in (brand, manufacturer, item_kind, book_kind, tools, books)
            )
            # A legacy category field starts below the core priority and without the
            # filter control that the merge must add for a system definition.
            brand.facetable = False
            brand.display_priority = 40

            # Brand is already linked everywhere by bootstrap; drop the book link so
            # the manufacturer archetype link is the only source for that kind.
            await session.execute(
                delete(NodeKindAttribute).where(
                    NodeKindAttribute.workspace_id == workspace_id,
                    NodeKindAttribute.node_kind_id == book_kind.id,
                    NodeKindAttribute.attribute_definition_id == brand.id,
                )
            )

            tools_brand_policy = await session.scalar(
                select(TaxonAttribute).where(
                    TaxonAttribute.workspace_id == workspace_id,
                    TaxonAttribute.taxon_id == tools.id,
                    TaxonAttribute.attribute_definition_id == brand.id,
                )
            )
            assert tools_brand_policy is not None
            tools_brand_policy.importance = 40
            tools_brand_policy.inherited = False
            tools_brand_policy.required = False
            session.add_all(
                [
                    TaxonAttribute(
                        workspace_id=workspace_id,
                        taxon_id=tools.id,
                        attribute_definition_id=manufacturer.id,
                        importance=70,
                        inherited=True,
                        required=True,
                    ),
                    TaxonAttribute(
                        workspace_id=workspace_id,
                        taxon_id=books.id,
                        attribute_definition_id=manufacturer.id,
                        importance=55,
                        inherited=True,
                        required=False,
                    ),
                ]
            )
            tools_revision = tools.revision
            books_revision = books.revision

            node_a = Node(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                kind_id=item_kind.id,
                created_by_account_id=owner_id,
                provisional_name="Overlap, manufacturer stronger",
                properties={},
                record_state="ready",
            )
            node_b = Node(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                kind_id=item_kind.id,
                created_by_account_id=owner_id,
                provisional_name="Manufacturer only",
                properties={},
                record_state="ready",
            )
            node_c = Node(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                kind_id=item_kind.id,
                created_by_account_id=owner_id,
                provisional_name="Overlap, brand stronger",
                properties={},
                record_state="ready",
            )
            session.add_all([node_a, node_b, node_c])
            await session.flush()

            session.add_all(
                [
                    NodeAttributeValue(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=node_a.id,
                        attribute_definition_id=brand.id,
                        value="Brand A",
                        source_kind="model",
                        review_state="proposed",
                        is_current=True,
                    ),
                    NodeAttributeValue(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=node_a.id,
                        attribute_definition_id=manufacturer.id,
                        value="Maker A",
                        source_kind="model",
                        review_state="accepted",
                        is_current=True,
                    ),
                    NodeAttributeValue(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=node_b.id,
                        attribute_definition_id=manufacturer.id,
                        value="Maker B",
                        source_kind="model",
                        review_state="proposed",
                        is_current=True,
                    ),
                    NodeAttributeValue(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=node_c.id,
                        attribute_definition_id=brand.id,
                        value="Brand C",
                        source_kind="model",
                        review_state="accepted",
                        is_current=True,
                    ),
                    NodeAttributeValue(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=node_c.id,
                        attribute_definition_id=manufacturer.id,
                        value="Maker C",
                        source_kind="model",
                        review_state="proposed",
                        is_current=True,
                    ),
                ]
            )
            session.add_all(
                [
                    _document(
                        workspace_id=workspace_id,
                        node=node_a,
                        attributes={
                            "brand": "Brand A",
                            "manufacturer": "Maker A",
                            "colour": "red",
                        },
                    ),
                    _document(
                        workspace_id=workspace_id,
                        node=node_b,
                        attributes={"manufacturer": "Maker B", "colour": "blue"},
                    ),
                    _document(
                        workspace_id=workspace_id,
                        node=node_c,
                        attributes={"brand": "Brand C", "manufacturer": "Maker C"},
                    ),
                ]
            )
            node_a_id = node_a.id
            node_b_id = node_b.id
            node_c_id = node_c.id
            book_kind_id = book_kind.id

        # An untouched workspace has manufacturer data but no active brand.
        async with AsyncSession(engine) as session, session.begin():
            untouched_manufacturer = await session.scalar(
                select(AttributeDefinition).where(
                    AttributeDefinition.workspace_id == untouched_workspace_id,
                    AttributeDefinition.stable_key == "manufacturer",
                    AttributeDefinition.retired_at.is_(None),
                )
            )
            untouched_item = await session.scalar(
                select(NodeKind).where(
                    NodeKind.workspace_id == untouched_workspace_id,
                    NodeKind.stable_key == "item",
                )
            )
            assert untouched_manufacturer is not None and untouched_item is not None
            untouched_node = Node(
                id=uuid.uuid7(),
                workspace_id=untouched_workspace_id,
                kind_id=untouched_item.id,
                created_by_account_id=owner_id,
                provisional_name="Untouched manufacturer record",
                properties={},
                record_state="ready",
            )
            session.add(untouched_node)
            await session.flush()
            session.add(
                NodeAttributeValue(
                    id=uuid.uuid7(),
                    workspace_id=untouched_workspace_id,
                    node_id=untouched_node.id,
                    attribute_definition_id=untouched_manufacturer.id,
                    value="Legacy Maker",
                    source_kind="model",
                    review_state="proposed",
                    is_current=True,
                )
            )
            session.add(
                _document(
                    workspace_id=untouched_workspace_id,
                    node=untouched_node,
                    attributes={"manufacturer": "Legacy Maker"},
                )
            )
            untouched_node_id = untouched_node.id
            untouched_manufacturer_id = untouched_manufacturer.id

        await _run_migration()

        async with AsyncSession(engine) as session:
            brand = await session.scalar(
                select(AttributeDefinition).where(
                    AttributeDefinition.workspace_id == workspace_id,
                    AttributeDefinition.stable_key == "brand",
                    AttributeDefinition.retired_at.is_(None),
                )
            )
            manufacturer = await session.scalar(
                select(AttributeDefinition).where(
                    AttributeDefinition.workspace_id == workspace_id,
                    AttributeDefinition.stable_key == "manufacturer",
                )
            )
            assert brand is not None and manufacturer is not None
            assert manufacturer.retired_at is not None
            assert brand.facetable is True
            assert brand.display_priority >= 60

            brand_link = await session.scalar(
                select(NodeKindAttribute).where(
                    NodeKindAttribute.workspace_id == workspace_id,
                    NodeKindAttribute.node_kind_id == book_kind_id,
                    NodeKindAttribute.attribute_definition_id == brand.id,
                )
            )
            assert brand_link is not None and brand_link.required is False

            # No value row still points at the retired definition.
            assert (
                await session.scalar(
                    select(NodeAttributeValue.id).where(
                        NodeAttributeValue.workspace_id == workspace_id,
                        NodeAttributeValue.attribute_definition_id == manufacturer.id,
                    )
                )
                is None
            )

            node_a_current = list(
                await session.scalars(
                    select(NodeAttributeValue).where(
                        NodeAttributeValue.workspace_id == workspace_id,
                        NodeAttributeValue.node_id == node_a_id,
                        NodeAttributeValue.attribute_definition_id == brand.id,
                        NodeAttributeValue.is_current.is_(True),
                    )
                )
            )
            assert len(node_a_current) == 1
            assert node_a_current[0].value == "Maker A"
            assert node_a_current[0].review_state == "accepted"

            node_b_current = list(
                await session.scalars(
                    select(NodeAttributeValue).where(
                        NodeAttributeValue.workspace_id == workspace_id,
                        NodeAttributeValue.node_id == node_b_id,
                        NodeAttributeValue.attribute_definition_id == brand.id,
                        NodeAttributeValue.is_current.is_(True),
                    )
                )
            )
            assert len(node_b_current) == 1
            assert node_b_current[0].value == "Maker B"
            assert node_b_current[0].review_state == "proposed"

            node_c_values = list(
                await session.scalars(
                    select(NodeAttributeValue).where(
                        NodeAttributeValue.workspace_id == workspace_id,
                        NodeAttributeValue.node_id == node_c_id,
                        NodeAttributeValue.attribute_definition_id == brand.id,
                    )
                )
            )
            current_c = [value for value in node_c_values if value.is_current]
            assert len(current_c) == 1 and current_c[0].value == "Brand C"
            superseded_c = next(value for value in node_c_values if value.value == "Maker C")
            assert superseded_c.is_current is False
            assert superseded_c.review_state == "superseded"

            tools = await session.scalar(
                select(Taxon).where(
                    Taxon.workspace_id == workspace_id,
                    Taxon.stable_key == "tools",
                    Taxon.parent_id.is_(None),
                )
            )
            books = await session.scalar(
                select(Taxon).where(
                    Taxon.workspace_id == workspace_id,
                    Taxon.stable_key == "books-media",
                    Taxon.parent_id.is_(None),
                )
            )
            assert tools is not None and books is not None

            tools_brand = await session.scalar(
                select(TaxonAttribute).where(
                    TaxonAttribute.workspace_id == workspace_id,
                    TaxonAttribute.taxon_id == tools.id,
                    TaxonAttribute.attribute_definition_id == brand.id,
                )
            )
            assert tools_brand is not None
            assert tools_brand.importance == 70
            assert tools_brand.inherited is True
            assert tools_brand.required is True
            assert (
                await session.scalar(
                    select(TaxonAttribute.taxon_id).where(
                        TaxonAttribute.workspace_id == workspace_id,
                        TaxonAttribute.attribute_definition_id == manufacturer.id,
                    )
                )
                is None
            )

            books_brand = await session.scalar(
                select(TaxonAttribute).where(
                    TaxonAttribute.workspace_id == workspace_id,
                    TaxonAttribute.taxon_id == books.id,
                    TaxonAttribute.attribute_definition_id == brand.id,
                )
            )
            assert books_brand is not None
            assert books_brand.importance == 55
            assert books_brand.inherited is True
            assert books_brand.required is False

            assert tools.revision == tools_revision + 1
            assert books.revision == books_revision + 1

            document_a = await session.scalar(
                select(CatalogueDocument).where(
                    CatalogueDocument.workspace_id == workspace_id,
                    CatalogueDocument.node_id == node_a_id,
                )
            )
            document_b = await session.scalar(
                select(CatalogueDocument).where(
                    CatalogueDocument.workspace_id == workspace_id,
                    CatalogueDocument.node_id == node_b_id,
                )
            )
            document_c = await session.scalar(
                select(CatalogueDocument).where(
                    CatalogueDocument.workspace_id == workspace_id,
                    CatalogueDocument.node_id == node_c_id,
                )
            )
            assert document_a is not None and document_b is not None and document_c is not None
            assert document_a.attributes == {"colour": "red", "brand": "Maker A"}
            assert document_b.attributes == {"colour": "blue", "brand": "Maker B"}
            assert document_c.attributes == {"brand": "Brand C"}
            assert document_a.search_vector is not None
            assert "maker" in str(document_a.search_vector).lower()

            untouched_manufacturer = await session.scalar(
                select(AttributeDefinition).where(
                    AttributeDefinition.id == untouched_manufacturer_id,
                )
            )
            assert untouched_manufacturer is not None
            assert untouched_manufacturer.retired_at is None
            untouched_value = await session.scalar(
                select(NodeAttributeValue).where(
                    NodeAttributeValue.workspace_id == untouched_workspace_id,
                    NodeAttributeValue.node_id == untouched_node_id,
                )
            )
            assert untouched_value is not None
            assert untouched_value.attribute_definition_id == untouched_manufacturer_id
            untouched_document = await session.scalar(
                select(CatalogueDocument).where(
                    CatalogueDocument.workspace_id == untouched_workspace_id,
                    CatalogueDocument.node_id == untouched_node_id,
                )
            )
            assert untouched_document is not None
            assert untouched_document.attributes == {"manufacturer": "Legacy Maker"}
    finally:
        await engine.dispose()
        await _truncate()
