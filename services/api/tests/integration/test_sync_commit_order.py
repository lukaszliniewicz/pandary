"""The change feed is served in commit order and never skips an event."""

import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError
from sqlalchemy.ext.asyncio import AsyncConnection, AsyncEngine, create_async_engine

from pandary.config import Settings
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]

_INSERT_EVENT = text(
    """
    INSERT INTO change_events (id, workspace_id, entity_type, entity_id, operation)
    VALUES (:id, :workspace_id, 'sync_order_test', :entity_id, 'updated')
    """
)


@asynccontextmanager
async def _feed(tmp_path: Path) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient, uuid.UUID]]:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("sync-commit-order-secret"),
        )
    )
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            response = await client.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "sync-order@example.test",
                    "password": "a long sync order owner password",
                    "workspace_name": "Sync order",
                },
            )
            assert response.status_code == 201, response.text
            yield app, client, uuid.UUID(response.json()["workspace"]["id"])


async def _insert(connection: AsyncConnection, workspace_id: uuid.UUID) -> str:
    event_id = uuid.uuid7()
    await connection.execute(
        _INSERT_EVENT,
        {"id": event_id, "workspace_id": workspace_id, "entity_id": uuid.uuid7()},
    )
    return str(event_id)


async def _page(
    client: httpx.AsyncClient, cursor: str | None, limit: int = 500
) -> tuple[list[str], str | None]:
    params: dict[str, str | int] = {"limit": limit}
    if cursor is not None:
        params["after_cursor"] = cursor
    response = await client.get("/api/v1/sync/changes", params=params)
    assert response.status_code == 200, response.text
    body = response.json()
    return [
        change["id"] for change in body["changes"] if change["entity_type"] == "sync_order_test"
    ], body["next_cursor"]


def _engine() -> AsyncEngine:
    assert DATABASE_URL is not None
    return create_async_engine(DATABASE_URL)


async def test_an_event_that_commits_late_is_still_delivered(tmp_path: Path) -> None:
    async with _feed(tmp_path) as (_, client, workspace_id):
        _, cursor = await _page(client, None)
        engine = _engine()
        try:
            async with engine.connect() as slow, engine.connect() as fast:
                # The slow writer inserts first, so it holds the lower `sequence`.
                await slow.begin()
                late = await _insert(slow, workspace_id)
                await fast.begin()
                early = await _insert(fast, workspace_id)
                await fast.commit()

                served, cursor = await _page(client, cursor)
                assert served == [early]

                await slow.commit()
                # Paging by insert order would have skipped this event for good.
                served, cursor = await _page(client, cursor)
                assert served == [late]
        finally:
            await engine.dispose()


async def test_an_open_transaction_holds_back_nothing_but_itself(tmp_path: Path) -> None:
    async with _feed(tmp_path) as (_, client, workspace_id):
        _, cursor = await _page(client, None)
        engine = _engine()
        try:
            async with engine.connect() as open_writer, engine.connect() as writer:
                await open_writer.begin()
                pending = await _insert(open_writer, workspace_id)
                committed = []
                for _ in range(3):
                    async with writer.begin():
                        committed.append(await _insert(writer, workspace_id))

                served, cursor = await _page(client, cursor)
                assert served == committed

                await open_writer.commit()
                served, cursor = await _page(client, cursor)
                assert served == [pending]
        finally:
            await engine.dispose()


async def test_rolled_back_events_are_never_served_and_block_nothing(tmp_path: Path) -> None:
    async with _feed(tmp_path) as (_, client, workspace_id):
        _, cursor = await _page(client, None)
        engine = _engine()
        try:
            async with engine.connect() as connection:
                async with connection.begin():
                    savepoint = await connection.begin_nested()
                    await _insert(connection, workspace_id)
                    await savepoint.rollback()
                    kept = await _insert(connection, workspace_id)
                transaction = await connection.begin()
                await _insert(connection, workspace_id)
                await transaction.rollback()
                async with connection.begin():
                    after_rollback = await _insert(connection, workspace_id)

            served, _ = await _page(client, cursor)
            assert served == [kept, after_rollback]
        finally:
            await engine.dispose()


async def test_cursors_page_without_resets_and_old_event_ids_are_refused(
    tmp_path: Path,
) -> None:
    async with _feed(tmp_path) as (_, client, workspace_id):
        engine = _engine()
        try:
            async with engine.begin() as connection:
                inserted = [await _insert(connection, workspace_id) for _ in range(450)]
        finally:
            await engine.dispose()

        # Before this release a cursor was the last event's id; it now resolves to
        # nothing, so a phone holding one starts again once.
        stale = await client.get("/api/v1/sync/changes", params={"after_cursor": inserted[200]})
        assert stale.status_code == 400
        assert stale.json()["detail"] == {"code": "invalid_sync_cursor"}

        # A phone pulls four pages of 100 per drain and keeps each page's cursor.
        served: list[str] = []
        cursor: str | None = None
        for _ in range(6):
            page, cursor = await _page(client, cursor, limit=100)
            served.extend(page)
        assert served == inserted


async def test_regenerated_cursors_force_one_full_pull(tmp_path: Path) -> None:
    async with _feed(tmp_path) as (_, client, workspace_id):
        engine = _engine()
        try:
            async with engine.begin() as connection:
                inserted = [await _insert(connection, workspace_id) for _ in range(3)]
            _, cursor = await _page(client, None)
            async with engine.begin() as connection:
                # What a restore runs after pg_restore.
                await connection.execute(
                    text("UPDATE change_events SET cursor_id = gen_random_uuid()")
                )
        finally:
            await engine.dispose()

        stale = await client.get("/api/v1/sync/changes", params={"after_cursor": cursor})
        assert stale.status_code == 400
        served, _ = await _page(client, None)
        assert served == inserted


async def test_change_events_stay_append_only(tmp_path: Path) -> None:
    async with _feed(tmp_path) as (_, _client, workspace_id):
        engine = _engine()
        try:
            async with engine.begin() as connection:
                event_id = await _insert(connection, workspace_id)
            for statement in (
                "UPDATE change_events SET operation = 'rewritten' WHERE id = :id",
                "UPDATE change_events SET commit_seq = commit_seq + 1000 WHERE id = :id",
                "UPDATE change_events SET commit_seq = NULL WHERE id = :id",
                "DELETE FROM change_events WHERE id = :id",
            ):
                with pytest.raises(DBAPIError, match="append-only"):
                    async with engine.begin() as connection:
                        await connection.execute(text(statement), {"id": event_id})
        finally:
            await engine.dispose()
