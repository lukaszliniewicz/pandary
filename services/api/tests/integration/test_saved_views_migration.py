"""Populated, exclusively scheduled migration acceptance for saved views and contributors."""

from __future__ import annotations

import asyncio
import json
import os
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncConnection, create_async_engine

from pandary.db.revision import EXPECTED_DATABASE_REVISION

_TEST_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
_PREVIOUS = "e4b8c2a9d713"
_CURRENT = "a7c3e1f9b204"
_ROOT = Path(__file__).resolve().parents[4]

pytestmark = [
    pytest.mark.integration,
    pytest.mark.migration_slot,
    pytest.mark.skipif(
        _TEST_URL is None
        or os.environ.get("PANDARY_DISPOSABLE_DATABASE") != "yes"
        or os.environ.get("PANDARY_MIGRATION_SLOT") != "yes",
        reason="An exclusive, marked disposable migration-slot database is required",
    ),
]


async def _run_alembic(*arguments: str) -> None:
    process = await asyncio.create_subprocess_exec(
        sys.executable,
        "-m",
        "alembic",
        "-c",
        "services/api/alembic.ini",
        *arguments,
        cwd=_ROOT,
        env=os.environ.copy(),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=120)
    except TimeoutError:
        process.kill()
        await process.communicate()
        pytest.fail(f"Alembic {' '.join(arguments)} timed out")
    assert process.returncode == 0, (
        f"Alembic {' '.join(arguments)} failed: "
        f"{(stdout + stderr).decode('utf-8', errors='replace')[-4000:]}"
    )


async def _revision() -> str:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.connect() as connection:
            result = await connection.scalar(text("SELECT version_num FROM alembic_version"))
            assert isinstance(result, str)
            return result
    finally:
        await engine.dispose()


async def _insert(connection: AsyncConnection, table: str, row: dict[str, object]) -> None:
    values = ", ".join(
        f"CAST(:{column} AS jsonb)" if isinstance(value, dict | list) else f":{column}"
        for column, value in row.items()
    )
    await connection.execute(
        text(f"INSERT INTO {table} ({', '.join(row)}) VALUES ({values})"),
        {
            column: json.dumps(value) if isinstance(value, dict | list) else value
            for column, value in row.items()
        },
    )


async def _seed_previous_schema() -> dict[str, uuid.UUID]:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    ids = {
        name: uuid.uuid7()
        for name in (
            "account",
            "workspace",
            "other_workspace",
            "keeper",
            "duplicate_one",
            "duplicate_two",
            "other_person",
            "foreign_person",
            "edition_one",
            "edition_two",
            "edition_three",
        )
    }
    base_time = datetime(2026, 1, 1, 12, 0, tzinfo=UTC)
    rows: list[tuple[str, dict[str, object]]] = [
        (
            "accounts",
            {
                "id": ids["account"],
                "email": "saved-views-migration@example.test",
                "normalized_email": "saved-views-migration@example.test",
                "password_hash": "fixture-only",
            },
        ),
        (
            "workspaces",
            {
                "id": ids["workspace"],
                "owner_account_id": ids["account"],
                "name": "Migration saved views",
                "slug": f"migration-views-{ids['workspace'].hex[:12]}",
            },
        ),
        (
            "workspaces",
            {
                "id": ids["other_workspace"],
                "owner_account_id": ids["account"],
                "name": "Migration other workspace",
                "slug": f"migration-other-{ids['other_workspace'].hex[:12]}",
            },
        ),
        (
            "book_contributors",
            {
                "id": ids["keeper"],
                "workspace_id": ids["workspace"],
                "display_name": "Ursula K. Le Guin",
                "sort_name": None,
                "external_identifiers": {},
                "created_at": base_time,
                "updated_at": base_time,
            },
        ),
        (
            "book_contributors",
            {
                "id": ids["duplicate_one"],
                "workspace_id": ids["workspace"],
                "display_name": "ursula k. le guin",
                "sort_name": "Le Guin, Ursula K.",
                "external_identifiers": {},
                "created_at": base_time + timedelta(minutes=1),
                "updated_at": base_time + timedelta(minutes=1),
            },
        ),
        (
            "book_contributors",
            {
                "id": ids["duplicate_two"],
                "workspace_id": ids["workspace"],
                "display_name": "URSULA K. LE GUIN",
                "sort_name": "Le Guin, U.",
                "external_identifiers": {"viaf": "123"},
                "created_at": base_time + timedelta(minutes=2),
                "updated_at": base_time + timedelta(minutes=2),
            },
        ),
        (
            "book_contributors",
            {
                "id": ids["other_person"],
                "workspace_id": ids["workspace"],
                "display_name": "Other Person",
                "sort_name": None,
                "external_identifiers": {},
                "created_at": base_time,
                "updated_at": base_time,
            },
        ),
        (
            "book_contributors",
            {
                "id": ids["foreign_person"],
                "workspace_id": ids["other_workspace"],
                "display_name": "Ursula K. Le Guin",
                "sort_name": None,
                "external_identifiers": {},
                "created_at": base_time,
                "updated_at": base_time,
            },
        ),
        (
            "book_editions",
            {
                "id": ids["edition_one"],
                "workspace_id": ids["workspace"],
                "title": "Edition one",
                "metadata_state": "minimal",
            },
        ),
        (
            "book_editions",
            {
                "id": ids["edition_two"],
                "workspace_id": ids["workspace"],
                "title": "Edition two",
                "metadata_state": "minimal",
            },
        ),
        (
            "book_editions",
            {
                "id": ids["edition_three"],
                "workspace_id": ids["workspace"],
                "title": "Edition three",
                "metadata_state": "minimal",
            },
        ),
        (
            "book_edition_contributors",
            {
                "workspace_id": ids["workspace"],
                "edition_id": ids["edition_one"],
                "contributor_id": ids["duplicate_one"],
                "role": "author",
                "position": 0,
                "credited_as": None,
            },
        ),
        (
            "book_edition_contributors",
            {
                "workspace_id": ids["workspace"],
                "edition_id": ids["edition_two"],
                "contributor_id": ids["keeper"],
                "role": "author",
                "position": 0,
                "credited_as": None,
            },
        ),
        (
            "book_edition_contributors",
            {
                "workspace_id": ids["workspace"],
                "edition_id": ids["edition_two"],
                "contributor_id": ids["duplicate_two"],
                "role": "author",
                "position": 0,
                "credited_as": "U. K. Le Guin",
            },
        ),
        (
            "book_edition_contributors",
            {
                "workspace_id": ids["workspace"],
                "edition_id": ids["edition_three"],
                "contributor_id": ids["keeper"],
                "role": "author",
                "position": 0,
                "credited_as": None,
            },
        ),
        (
            "book_edition_contributors",
            {
                "workspace_id": ids["workspace"],
                "edition_id": ids["edition_three"],
                "contributor_id": ids["duplicate_two"],
                "role": "author",
                "position": 1,
                "credited_as": None,
            },
        ),
    ]
    try:
        async with engine.begin() as connection:
            for table, row in rows:
                await _insert(connection, table, row)
    finally:
        await engine.dispose()
    return ids


async def _assert_upgraded(ids: dict[str, uuid.UUID]) -> None:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version")) == _CURRENT
            )
            contributors = (
                await connection.execute(
                    text(
                        "SELECT id, workspace_id, display_name, sort_name, "
                        "external_identifiers FROM book_contributors "
                        "WHERE workspace_id IN (:workspace, :other)"
                    ),
                    {"workspace": ids["workspace"], "other": ids["other_workspace"]},
                )
            ).all()
            by_id = {row.id: row for row in contributors}
            assert set(by_id) == {
                ids["keeper"],
                ids["other_person"],
                ids["foreign_person"],
            }
            keeper = by_id[ids["keeper"]]
            assert keeper.display_name == "Ursula K. Le Guin"
            assert keeper.sort_name == "Le Guin, Ursula K."
            assert keeper.external_identifiers == {"viaf": "123"}
            assert by_id[ids["foreign_person"]].display_name == "Ursula K. Le Guin"

            links = (
                await connection.execute(
                    text(
                        "SELECT edition_id, contributor_id, role, position, credited_as "
                        "FROM book_edition_contributors WHERE workspace_id = :workspace "
                        "ORDER BY edition_id, position"
                    ),
                    {"workspace": ids["workspace"]},
                )
            ).all()
            assert {row.contributor_id for row in links} == {ids["keeper"]}
            # The dropped attribution was the only one with a credited name.
            assert {row.edition_id: row.credited_as for row in links if row.credited_as} == {
                ids["edition_two"]: "U. K. Le Guin"
            }
            assert sorted(
                (row.edition_id, row.contributor_id, row.role, row.position) for row in links
            ) == sorted(
                [
                    (ids["edition_one"], ids["keeper"], "author", 0),
                    (ids["edition_two"], ids["keeper"], "author", 0),
                    (ids["edition_three"], ids["keeper"], "author", 0),
                    (ids["edition_three"], ids["keeper"], "author", 1),
                ]
            )

            indexes = {
                row.indexname: row.indexdef
                for row in (
                    await connection.execute(
                        text(
                            "SELECT indexname, indexdef FROM pg_indexes "
                            "WHERE schemaname = 'public' AND tablename = 'book_contributors'"
                        )
                    )
                ).all()
            }
            assert "ix_book_contributors_workspace_name" not in indexes
            unique_index = indexes["uq_book_contributors_workspace_lower_display_name"]
            assert "UNIQUE INDEX" in unique_index
            assert "lower(" in unique_index
            assert "display_name" in unique_index

            assert (
                await connection.scalar(text("SELECT to_regclass('saved_views')")) == "saved_views"
            )
            columns = set(
                await connection.scalars(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = current_schema() AND table_name = 'saved_views'"
                    )
                )
            )
            assert columns == {
                "id",
                "created_at",
                "updated_at",
                "workspace_id",
                "name",
                "normalized_name",
                "query",
                "revision",
            }
    finally:
        await engine.dispose()


async def _assert_head_columns() -> None:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.connect() as connection:
            tool_columns = set(
                await connection.scalars(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = current_schema() "
                        "AND table_name = 'tool_connections'"
                    )
                )
            )
            assert "version" in tool_columns
            pack_columns = set(
                await connection.scalars(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = current_schema() "
                        "AND table_name = 'category_pack_installations'"
                    )
                )
            )
            assert {"removed_at", "removed_operation_id"} <= pack_columns
    finally:
        await engine.dispose()


async def _assert_downgraded(ids: dict[str, uuid.UUID]) -> None:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version"))
                == _PREVIOUS
            )
            assert await connection.scalar(text("SELECT to_regclass('saved_views')")) is None
            indexes = set(
                await connection.scalars(
                    text(
                        "SELECT indexname FROM pg_indexes "
                        "WHERE schemaname = 'public' AND tablename = 'book_contributors'"
                    )
                )
            )
            assert "ix_book_contributors_workspace_name" in indexes
            assert "uq_book_contributors_workspace_lower_display_name" not in indexes
            remaining = set(
                await connection.scalars(
                    text("SELECT id FROM book_contributors WHERE workspace_id = :workspace"),
                    {"workspace": ids["workspace"]},
                )
            )
            assert remaining == {ids["keeper"], ids["other_person"]}
    finally:
        await engine.dispose()


async def _remove_fixture_rows() -> None:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_populated_saved_views_migration_merges_duplicate_contributors() -> None:
    assert _TEST_URL is not None
    if os.environ.get("PANDARY_DATABASE_URL") != _TEST_URL:
        pytest.fail("API and Alembic disposable database URLs must match exactly")
    revisions = ScriptDirectory.from_config(Config(str(_ROOT / "services/api/alembic.ini")))
    assert revisions.get_revision(_CURRENT).down_revision == _PREVIOUS
    head = revisions.get_current_head()
    assert head == EXPECTED_DATABASE_REVISION
    if await _revision() != head:
        pytest.fail("The exclusive disposable database must start at the current head")
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.connect() as connection:
            if (await connection.scalar(text("SELECT count(*) FROM accounts"))) != 0:
                pytest.fail("This migration test requires an empty disposable database")
            if (await connection.scalar(text("SELECT count(*) FROM workspaces"))) != 0:
                pytest.fail("This migration test requires an empty disposable database")
    finally:
        await engine.dispose()

    try:
        await _run_alembic("downgrade", _PREVIOUS)
        assert await _revision() == _PREVIOUS
        ids = await _seed_previous_schema()
        await _run_alembic("upgrade", _CURRENT)
        await _assert_upgraded(ids)
        await _run_alembic("upgrade", head)
        await _assert_head_columns()
        await _run_alembic("check")
        await _run_alembic("downgrade", _PREVIOUS)
        await _assert_downgraded(ids)
        await _run_alembic("upgrade", _CURRENT)
        await _assert_upgraded(ids)
    finally:
        if await _revision() != head:
            await _run_alembic("upgrade", "head")
        await _remove_fixture_rows()
