"""Populated, exclusively scheduled migration acceptance for account lifecycle data."""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.db.revision import EXPECTED_DATABASE_REVISION

_TEST_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
_PREVIOUS = "d8b1f6a3c920"
_CURRENT = "e5b1c7a9d302"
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


async def _run_alembic(*arguments: str) -> tuple[int, str]:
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
    output = (stdout + stderr).decode("utf-8", errors="replace")
    assert process.returncode is not None
    return process.returncode, output


async def _upgrade(*arguments: str) -> None:
    code, output = await _run_alembic("upgrade", *arguments)
    assert code == 0, output[-4000:]


async def _downgrade(*arguments: str) -> None:
    code, output = await _run_alembic("downgrade", *arguments)
    assert code == 0, output[-4000:]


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


async def _scalar(query: str, parameters: dict[str, object] | None = None) -> object:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.connect() as connection:
            return await connection.scalar(text(query), parameters or {})
    finally:
        await engine.dispose()


async def _execute(query: str, parameters: dict[str, object] | None = None) -> None:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text(query), parameters or {})
    finally:
        await engine.dispose()


async def _fetch(query: str, parameters: dict[str, object] | None = None) -> list[object]:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.connect() as connection:
            result = await connection.execute(text(query), parameters or {})
            return list(result.all())
    finally:
        await engine.dispose()


async def _insert_account(account_id: uuid.UUID, email: str, *, active: bool = True) -> None:
    await _execute(
        "INSERT INTO accounts (id, email, normalized_email, password_hash, is_active) "
        "VALUES (:id, :email, :email, 'fixture-only', :active)",
        {"id": account_id, "email": email, "active": active},
    )


async def _insert_workspace(workspace_id: uuid.UUID, owner_id: uuid.UUID, slug: str) -> None:
    await _execute(
        "INSERT INTO workspaces (id, owner_account_id, name, slug) "
        "VALUES (:id, :owner_id, :slug, :slug)",
        {"id": workspace_id, "owner_id": owner_id, "slug": slug},
    )


async def _insert_membership(workspace_id: uuid.UUID, account_id: uuid.UUID, role: str) -> None:
    await _execute(
        "INSERT INTO workspace_members (id, workspace_id, account_id, role) "
        "VALUES (:id, :workspace_id, :account_id, :role)",
        {
            "id": uuid.uuid7(),
            "workspace_id": workspace_id,
            "account_id": account_id,
            "role": role,
        },
    )


async def _clean() -> None:
    await _execute("TRUNCATE TABLE accounts CASCADE")


@pytest.mark.asyncio
async def test_account_lifecycle_migration_repairs_owners_and_restores_markers() -> None:
    assert _TEST_URL is not None
    if os.environ.get("PANDARY_DATABASE_URL") != _TEST_URL:
        pytest.fail("API and Alembic disposable database URLs must match exactly")
    revisions = ScriptDirectory.from_config(Config(str(_ROOT / "services/api/alembic.ini")))
    assert revisions.get_revision(_CURRENT).down_revision == _PREVIOUS
    assert revisions.get_current_head() == EXPECTED_DATABASE_REVISION
    if await _revision() != EXPECTED_DATABASE_REVISION:
        pytest.fail("The exclusive disposable database must start at the current head")
    if await _scalar("SELECT count(*) FROM accounts") != 0:
        pytest.fail("This migration test requires an empty disposable database")

    owner_id, other_owner_id = uuid.uuid7(), uuid.uuid7()
    deleted_id = uuid.uuid7()
    workspace_id = uuid.uuid7()
    try:
        await _downgrade(_PREVIOUS)
        assert await _revision() == _PREVIOUS
        assert (
            await _scalar(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'accounts' AND column_name = 'deleted_at'"
            )
            == 0
        )
        await _insert_account(owner_id, "migration-owner@example.test")
        await _insert_account(other_owner_id, "migration-other@example.test")
        await _insert_account(deleted_id, f"deleted-{deleted_id}@account.invalid", active=False)
        lookalike_id, disabled_lookalike_id = uuid.uuid7(), uuid.uuid7()
        await _insert_account(lookalike_id, f"deleted-{lookalike_id}@account.invalid")
        await _insert_account(
            disabled_lookalike_id, f"deleted-{uuid.uuid7()}@account.invalid", active=False
        )
        await _insert_workspace(workspace_id, owner_id, "migration-home")
        await _insert_membership(workspace_id, owner_id, "admin")
        await _insert_membership(workspace_id, other_owner_id, "owner")

        await _upgrade(_CURRENT)
        assert await _revision() == _CURRENT
        rows = {
            row.account_id: row
            for row in (
                await _fetch(
                    "SELECT account_id, role, revoked_at FROM workspace_members "
                    "WHERE workspace_id = :workspace_id",
                    {"workspace_id": workspace_id},
                )
            )
        }
        assert rows[owner_id].role == "owner"
        assert rows[owner_id].revoked_at is None
        assert rows[other_owner_id].role == "admin"
        assert (
            await _scalar(
                "SELECT count(*) FROM pg_indexes WHERE tablename = 'workspace_members' "
                "AND indexname = 'uq_workspace_members_active_owner'"
            )
            == 1
        )
        assert (
            await _scalar(
                "SELECT deleted_at IS NOT NULL FROM accounts WHERE id = :id",
                {"id": deleted_id},
            )
            is True
        )
        assert (
            await _scalar(
                "SELECT deleted_at IS NULL FROM accounts WHERE id = :id",
                {"id": owner_id},
            )
            is True
        )
        assert (
            await _scalar(
                "SELECT count(*) FROM accounts WHERE deleted_at IS NOT NULL AND id <> :id",
                {"id": deleted_id},
            )
            == 0
        )

        await _downgrade(_PREVIOUS)
        assert await _revision() == _PREVIOUS
        assert (
            await _scalar(
                "SELECT count(*) FROM pg_indexes WHERE tablename = 'workspace_members' "
                "AND indexname = 'uq_workspace_members_active_owner'"
            )
            == 0
        )
        assert (
            await _scalar(
                "SELECT count(*) FROM information_schema.columns "
                "WHERE table_name = 'accounts' AND column_name = 'deleted_at'"
            )
            == 0
        )

        await _upgrade(_CURRENT)
        assert (
            await _scalar(
                "SELECT deleted_at IS NOT NULL FROM accounts WHERE id = :id",
                {"id": deleted_id},
            )
            is True
        )

        await _downgrade(_PREVIOUS)
        await _clean()
        orphan_owner_id = uuid.uuid7()
        orphan_workspace_id = uuid.uuid7()
        await _insert_account(orphan_owner_id, "migration-orphan@example.test")
        await _insert_workspace(orphan_workspace_id, orphan_owner_id, "migration-orphan")
        await _upgrade(_CURRENT)
        assert await _revision() == _CURRENT
        created = await _fetch(
            "SELECT account_id, role FROM workspace_members WHERE workspace_id = :id",
            {"id": orphan_workspace_id},
        )
        assert len(created) == 1
        assert created[0].account_id == orphan_owner_id
        assert created[0].role == "owner"

        # The person who acts as owner keeps the workspace when the named one has left it.
        await _downgrade(_PREVIOUS)
        await _clean()
        named_id, acting_id, taken_over_id = uuid.uuid7(), uuid.uuid7(), uuid.uuid7()
        await _insert_account(named_id, "migration-named@example.test")
        await _insert_account(acting_id, "migration-acting@example.test")
        await _insert_workspace(taken_over_id, named_id, "migration-taken-over")
        await _insert_membership(taken_over_id, acting_id, "owner")
        await _upgrade(_CURRENT)
        assert (
            await _scalar(
                "SELECT owner_account_id FROM workspaces WHERE id = :id", {"id": taken_over_id}
            )
            == acting_id
        )
        kept = await _fetch(
            "SELECT account_id, role FROM workspace_members WHERE workspace_id = :id",
            {"id": taken_over_id},
        )
        assert [(row.account_id, row.role) for row in kept] == [(acting_id, "owner")]
    finally:
        await _clean()
        if await _revision() != EXPECTED_DATABASE_REVISION:
            await _upgrade("head")
