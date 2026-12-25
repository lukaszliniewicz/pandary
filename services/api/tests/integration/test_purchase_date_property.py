"""Disposable PostgreSQL acceptance for the seeded purchase-date property."""

from __future__ import annotations

import importlib.util
import os
import uuid
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from sqlalchemy import delete, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from pandary.db.models import (
    Account,
    AttributeDefinition,
    NodeKind,
    NodeKindAttribute,
    Workspace,
    WorkspaceMember,
)
from pandary.domain.bootstrap import seed_default_purchase_date_property, seed_workspace_defaults
from pandary.domain.valuations import (
    PURCHASE_DATE_PROPERTY,
    VALUATION_APPLICABLE_KIND_KEYS,
    valuation_property_definition_id,
)

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]

_MIGRATION_FILE = "6c4e1a9d7b35_seed_purchase_date_property.py"
_KEY = PURCHASE_DATE_PROPERTY[0]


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
    spec = importlib.util.spec_from_file_location("purchase_date_seed_migration", path)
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


async def _definitions(session: AsyncSession, workspace_id: uuid.UUID) -> list[AttributeDefinition]:
    return list(
        await session.scalars(
            select(AttributeDefinition).where(
                AttributeDefinition.workspace_id == workspace_id,
                AttributeDefinition.stable_key == _KEY,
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


@pytest.mark.asyncio
async def test_seed_and_migration_add_one_filterable_date_and_respect_existing_keys() -> None:
    assert DATABASE_URL is not None
    await _truncate()
    engine = create_async_engine(DATABASE_URL)
    sessions = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with sessions() as session:
            owner = Account(
                id=uuid.uuid7(),
                email="purchase-date@example.test",
                normalized_email="purchase-date@example.test",
                password_hash="fixture-only",
            )
            session.add(owner)
            await session.flush()

            # A new workspace gets the property from bootstrap, and seeding again is a no-op.
            fresh = await _workspace(session, owner.id, "purchase-date-fresh")
            await seed_default_purchase_date_property(session, fresh)
            await session.flush()
            [seeded] = await _definitions(session, fresh)
            assert seeded.id == valuation_property_definition_id(fresh, _KEY)
            assert (seeded.value_type, seeded.display_name, seeded.display_priority) == (
                "date",
                PURCHASE_DATE_PROPERTY[1],
                PURCHASE_DATE_PROPERTY[2],
            )
            assert seeded.facetable and seeded.searchable and seeded.is_system
            assert seeded.retired_at is None
            assert await _linked_kinds(session, seeded.id) == set(VALUATION_APPLICABLE_KIND_KEYS)

            # An existing workspace from before this release has no purchase date yet.
            older = await _workspace(session, owner.id, "purchase-date-older")
            [older_definition] = await _definitions(session, older)
            await session.execute(
                delete(NodeKindAttribute).where(
                    NodeKindAttribute.attribute_definition_id == older_definition.id
                )
            )
            await session.execute(
                delete(AttributeDefinition).where(AttributeDefinition.id == older_definition.id)
            )

            # An administrator already made their own property under the same key.
            custom = await _workspace(session, owner.id, "purchase-date-custom")
            [custom_seeded] = await _definitions(session, custom)
            await session.execute(
                delete(NodeKindAttribute).where(
                    NodeKindAttribute.attribute_definition_id == custom_seeded.id
                )
            )
            await session.execute(
                delete(AttributeDefinition).where(AttributeDefinition.id == custom_seeded.id)
            )
            own = AttributeDefinition(
                id=uuid.uuid7(),
                workspace_id=custom,
                stable_key=_KEY,
                revision=1,
                display_name="Bought on",
                value_type="text",
                value_schema={},
                facetable=False,
                searchable=True,
                display_priority=5,
                is_system=False,
            )
            session.add(own)
            await session.commit()

        await _run_migration()
        await _run_migration()

        async with sessions() as session:
            [migrated] = await _definitions(session, older)
            assert migrated.id == valuation_property_definition_id(older, _KEY)
            assert (migrated.value_type, migrated.revision) == ("date", 1)
            assert migrated.facetable and migrated.searchable and migrated.is_system
            assert await _linked_kinds(session, migrated.id) == set(VALUATION_APPLICABLE_KIND_KEYS)

            [kept] = await _definitions(session, custom)
            assert (kept.id, kept.value_type, kept.display_name, kept.is_system) == (
                own.id,
                "text",
                "Bought on",
                False,
            )
            assert await _linked_kinds(session, kept.id) == set()

            [untouched] = await _definitions(session, fresh)
            assert untouched.id == seeded.id
    finally:
        await engine.dispose()
        await _truncate()
