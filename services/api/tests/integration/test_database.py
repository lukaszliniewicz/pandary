import os
import uuid
from collections.abc import AsyncIterator

import pytest
import pytest_asyncio
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from pandary.config import Settings
from pandary.db.session import create_engine

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


@pytest_asyncio.fixture
async def database() -> AsyncIterator[AsyncConnection]:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    async with engine.connect() as connection:
        transaction = await connection.begin()
        try:
            yield connection
        finally:
            if transaction.is_active:
                await transaction.rollback()
    await engine.dispose()


async def _seed_workspace(
    database: AsyncConnection, *, suffix: str = "primary"
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID]:
    account_id = uuid.uuid7()
    workspace_id = uuid.uuid7()
    kind_id = uuid.uuid7()
    await database.execute(
        text(
            """
            INSERT INTO accounts (
                id, email, normalized_email, password_hash
            ) VALUES (
                :account_id, :email, :email, 'not-a-real-password-hash'
            )
            """
        ),
        {"account_id": account_id, "email": f"{suffix}-{account_id}@example.test"},
    )
    await database.execute(
        text(
            """
            INSERT INTO workspaces (id, owner_account_id, name, slug)
            VALUES (:workspace_id, :account_id, :name, :slug)
            """
        ),
        {
            "workspace_id": workspace_id,
            "account_id": account_id,
            "name": f"Workspace {suffix}",
            "slug": f"{suffix}-{workspace_id}",
        },
    )
    await database.execute(
        text(
            """
            INSERT INTO node_kinds (
                id, workspace_id, stable_key, display_name
            ) VALUES (
                :kind_id, :workspace_id, 'anything', 'Anything'
            )
            """
        ),
        {"kind_id": kind_id, "workspace_id": workspace_id},
    )
    return account_id, workspace_id, kind_id


async def _insert_node(
    database: AsyncConnection,
    *,
    node_id: uuid.UUID,
    workspace_id: uuid.UUID,
    account_id: uuid.UUID,
    kind_id: uuid.UUID,
    name: str,
    parent_id: uuid.UUID | None = None,
) -> None:
    await database.execute(
        text(
            """
            INSERT INTO nodes (
                id, workspace_id, parent_id, kind_id, created_by_account_id,
                provisional_name
            ) VALUES (
                :node_id, :workspace_id, :parent_id, :kind_id, :account_id, :name
            )
            """
        ),
        {
            "node_id": node_id,
            "workspace_id": workspace_id,
            "parent_id": parent_id,
            "kind_id": kind_id,
            "account_id": account_id,
            "name": name,
        },
    )


@pytest.mark.asyncio
async def test_arbitrary_hierarchy_loose_items_and_cycle_prevention(
    database: AsyncConnection,
) -> None:
    account_id, workspace_id, kind_id = await _seed_workspace(database)
    house_id, room_id, shelf_id, item_id, loose_id = (uuid.uuid7() for _ in range(5))
    await _insert_node(
        database,
        node_id=house_id,
        workspace_id=workspace_id,
        account_id=account_id,
        kind_id=kind_id,
        name="House",
    )
    await _insert_node(
        database,
        node_id=room_id,
        workspace_id=workspace_id,
        account_id=account_id,
        kind_id=kind_id,
        name="Garage",
        parent_id=house_id,
    )
    await _insert_node(
        database,
        node_id=shelf_id,
        workspace_id=workspace_id,
        account_id=account_id,
        kind_id=kind_id,
        name="Shelf",
        parent_id=room_id,
    )
    await _insert_node(
        database,
        node_id=item_id,
        workspace_id=workspace_id,
        account_id=account_id,
        kind_id=kind_id,
        name="Mystery wrench",
        parent_id=shelf_id,
    )
    await _insert_node(
        database,
        node_id=loose_id,
        workspace_id=workspace_id,
        account_id=account_id,
        kind_id=kind_id,
        name="Loose thing",
    )

    breadcrumb = (
        await database.execute(
            text(
                """
                WITH RECURSIVE ancestors AS (
                    SELECT id, parent_id, provisional_name, 0 AS depth
                    FROM nodes
                    WHERE workspace_id = :workspace_id AND id = :node_id
                    UNION ALL
                    SELECT parent.id, parent.parent_id, parent.provisional_name, child.depth + 1
                    FROM nodes AS parent
                    JOIN ancestors AS child ON parent.id = child.parent_id
                    WHERE parent.workspace_id = :workspace_id
                )
                SELECT array_agg(provisional_name ORDER BY depth DESC) FROM ancestors
                """
            ),
            {"workspace_id": workspace_id, "node_id": item_id},
        )
    ).scalar_one()
    assert breadcrumb == ["House", "Garage", "Shelf", "Mystery wrench"]
    assert (
        await database.execute(text("SELECT parent_id FROM nodes WHERE id = :id"), {"id": loose_id})
    ).scalar_one_or_none() is None

    with pytest.raises(DBAPIError, match="containment cycle detected"):
        async with database.begin_nested():
            await database.execute(
                text("UPDATE nodes SET parent_id = :item_id WHERE id = :house_id"),
                {"item_id": item_id, "house_id": house_id},
            )


@pytest.mark.asyncio
async def test_workspace_boundary_and_append_only_movement_history(
    database: AsyncConnection,
) -> None:
    account_id, workspace_id, kind_id = await _seed_workspace(database, suffix="one")
    other_account_id, other_workspace_id, other_kind_id = await _seed_workspace(
        database, suffix="two"
    )
    node_id, other_node_id = uuid.uuid7(), uuid.uuid7()
    await _insert_node(
        database,
        node_id=node_id,
        workspace_id=workspace_id,
        account_id=account_id,
        kind_id=kind_id,
        name="One",
    )
    await _insert_node(
        database,
        node_id=other_node_id,
        workspace_id=other_workspace_id,
        account_id=other_account_id,
        kind_id=other_kind_id,
        name="Two",
    )

    with pytest.raises(DBAPIError):
        async with database.begin_nested():
            await database.execute(
                text("UPDATE nodes SET parent_id = :parent_id WHERE id = :node_id"),
                {"parent_id": other_node_id, "node_id": node_id},
            )

    event_id = uuid.uuid7()
    await database.execute(
        text(
            """
            INSERT INTO containment_events (
                id, workspace_id, node_id, actor_account_id, operation_id,
                node_version, occurred_at
            ) VALUES (
                :id, :workspace_id, :node_id, :account_id, :operation_id,
                1, CURRENT_TIMESTAMP
            )
            """
        ),
        {
            "id": event_id,
            "workspace_id": workspace_id,
            "node_id": node_id,
            "account_id": account_id,
            "operation_id": uuid.uuid7(),
        },
    )
    with pytest.raises(DBAPIError, match="append-only"):
        async with database.begin_nested():
            await database.execute(
                text("UPDATE containment_events SET reason = 'rewritten' WHERE id = :id"),
                {"id": event_id},
            )


@pytest.mark.asyncio
async def test_available_media_is_immutable_and_catalogue_search_is_projected(
    database: AsyncConnection,
) -> None:
    account_id, workspace_id, kind_id = await _seed_workspace(database, suffix="media")
    node_id, media_id, document_id = uuid.uuid7(), uuid.uuid7(), uuid.uuid7()
    await _insert_node(
        database,
        node_id=node_id,
        workspace_id=workspace_id,
        account_id=account_id,
        kind_id=kind_id,
        name="Red wrench",
    )
    await database.execute(
        text(
            """
            INSERT INTO media_assets (
                id, workspace_id, sha256, storage_key, mime_type, byte_size, status
            ) VALUES (
                :id, :workspace_id, :sha256, :storage_key, 'image/jpeg', 128, 'available'
            )
            """
        ),
        {
            "id": media_id,
            "workspace_id": workspace_id,
            "sha256": "a" * 64,
            "storage_key": f"sha256/aa/{'a' * 64}",
        },
    )
    with pytest.raises(DBAPIError, match="immutable"):
        async with database.begin_nested():
            await database.execute(
                text("UPDATE media_assets SET sha256 = :sha256 WHERE id = :id"),
                {"sha256": "b" * 64, "id": media_id},
            )

    await database.execute(
        text(
            """
            INSERT INTO catalogue_documents (
                id, workspace_id, node_id, source_version, kind_key, title,
                description, evidence_text, review_state
            ) VALUES (
                :id, :workspace_id, :node_id, 1, 'item', 'Red wrench',
                'Old metal hand tool', 'garage toolbox', 'accepted'
            )
            """
        ),
        {"id": document_id, "workspace_id": workspace_id, "node_id": node_id},
    )
    matches = (
        await database.execute(
            text(
                """
                SELECT search_vector @@ websearch_to_tsquery('simple', 'metal wrench')
                FROM catalogue_documents WHERE id = :id
                """
            ),
            {"id": document_id},
        )
    ).scalar_one()
    assert matches is True


@pytest.mark.asyncio
async def test_book_copies_share_an_edition_without_sharing_location(
    database: AsyncConnection,
) -> None:
    account_id, workspace_id, kind_id = await _seed_workspace(database, suffix="books")
    room_id, shelf_id, first_copy_id, second_copy_id = (uuid.uuid7() for _ in range(4))
    for node_id, name, parent_id in (
        (room_id, "Library", None),
        (shelf_id, "Bedroom shelf", None),
        (first_copy_id, "First copy", room_id),
        (second_copy_id, "Second copy", shelf_id),
    ):
        await _insert_node(
            database,
            node_id=node_id,
            workspace_id=workspace_id,
            account_id=account_id,
            kind_id=kind_id,
            name=name,
            parent_id=parent_id,
        )

    work_id, edition_id = uuid.uuid7(), uuid.uuid7()
    await database.execute(
        text(
            """
            INSERT INTO book_works (id, workspace_id, canonical_title)
            VALUES (:id, :workspace_id, 'The Left Hand of Darkness')
            """
        ),
        {"id": work_id, "workspace_id": workspace_id},
    )
    await database.execute(
        text(
            """
            INSERT INTO book_editions (id, workspace_id, work_id, title)
            VALUES (:id, :workspace_id, :work_id, 'The Left Hand of Darkness')
            """
        ),
        {"id": edition_id, "workspace_id": workspace_id, "work_id": work_id},
    )
    for copy_id in (first_copy_id, second_copy_id):
        await database.execute(
            text(
                """
                INSERT INTO node_book_bindings (
                    id, workspace_id, node_id, edition_id, source_kind,
                    review_state, is_current
                ) VALUES (
                    :id, :workspace_id, :node_id, :edition_id, 'user',
                    'accepted', true
                )
                """
            ),
            {
                "id": uuid.uuid7(),
                "workspace_id": workspace_id,
                "node_id": copy_id,
                "edition_id": edition_id,
            },
        )

    locations = (
        await database.execute(
            text(
                """
                SELECT array_agg(parent_id ORDER BY provisional_name)
                FROM nodes WHERE id IN (:first_copy_id, :second_copy_id)
                """
            ),
            {"first_copy_id": first_copy_id, "second_copy_id": second_copy_id},
        )
    ).scalar_one()
    binding_count = (
        await database.execute(
            text("SELECT count(id) FROM node_book_bindings WHERE edition_id = :edition_id"),
            {"edition_id": edition_id},
        )
    ).scalar_one()
    assert set(locations) == {room_id, shelf_id}
    assert binding_count == 2


async def test_application_connections_run_without_jit() -> None:
    assert DATABASE_URL is not None
    engine = create_engine(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            secret_key=SecretStr("jit-setting-integration-secret"),
        )
    )
    try:
        async with engine.connect() as connection:
            assert await connection.scalar(text("SHOW jit")) == "off"
    finally:
        await engine.dispose()
