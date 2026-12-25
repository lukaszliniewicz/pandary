"""Populated, exclusively scheduled migration acceptance for second-factor tables."""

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

from pandary.db.base import Base
from pandary.db.models import AccountRecoveryCode, AccountSecondFactor
from pandary.db.revision import EXPECTED_DATABASE_REVISION

_TEST_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
_PREVIOUS = "c4d7e9a1f3b5"
_CURRENT = "c9a4d7e2f618"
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


async def _table_names() -> set[str]:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.connect() as connection:
            rows = await connection.scalars(
                text(
                    "SELECT tablename FROM pg_tables "
                    "WHERE schemaname = current_schema() "
                    "AND tablename IN ('account_second_factors', 'account_recovery_codes')"
                )
            )
            return set(rows)
    finally:
        await engine.dispose()


async def _table_columns(table_name: str) -> set[str]:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.connect() as connection:
            rows = await connection.scalars(
                text(
                    "SELECT column_name FROM information_schema.columns "
                    "WHERE table_schema = current_schema() AND table_name = :table_name"
                ),
                {"table_name": table_name},
            )
            return set(rows)
    finally:
        await engine.dispose()


async def _seed_previous_schema() -> uuid.UUID:
    assert _TEST_URL is not None
    account_id = uuid.uuid7()
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO accounts (id, email, normalized_email, password_hash) "
                    "VALUES (:id, :email, :normalized_email, :password_hash)"
                ),
                {
                    "id": account_id,
                    "email": "migration-second-factor@example.test",
                    "normalized_email": "migration-second-factor@example.test",
                    "password_hash": "fixture-only",
                },
            )
    finally:
        await engine.dispose()
    return account_id


async def _remove_fixture_rows() -> None:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_second_factor_migration_upgrade_downgrade_and_reupgrade() -> None:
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
    finally:
        await engine.dispose()

    try:
        await _run_alembic("downgrade", _PREVIOUS)
        assert await _revision() == _PREVIOUS
        assert await _table_names() == set()
        account_id = await _seed_previous_schema()

        await _run_alembic("upgrade", _CURRENT)
        assert await _revision() == _CURRENT
        assert await _table_names() == {
            "account_second_factors",
            "account_recovery_codes",
        }
        assert await _table_columns(AccountSecondFactor.__tablename__) == set(
            Base.metadata.tables[AccountSecondFactor.__tablename__].columns.keys()
        )
        assert await _table_columns(AccountRecoveryCode.__tablename__) == set(
            Base.metadata.tables[AccountRecoveryCode.__tablename__].columns.keys()
        )

        await _run_alembic("downgrade", _PREVIOUS)
        assert await _revision() == _PREVIOUS
        assert await _table_names() == set()
        engine = create_async_engine(_TEST_URL)
        try:
            async with engine.connect() as connection:
                assert (
                    await connection.scalar(
                        text("SELECT count(*) FROM accounts WHERE id = :id"),
                        {"id": account_id},
                    )
                    == 1
                )
        finally:
            await engine.dispose()
    finally:
        if await _revision() != head:
            await _run_alembic("upgrade", "head")
        await _remove_fixture_rows()
