"""Exclusively scheduled round trip of the permanent-erasure migration."""

from __future__ import annotations

import asyncio
import os
import sys
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.db.revision import EXPECTED_DATABASE_REVISION

_TEST_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
_PREVIOUS = "b7c4e1a9d302"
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
    stdout, stderr = await asyncio.wait_for(process.communicate(), timeout=120)
    return process.returncode or 0, (stdout + stderr).decode("utf-8", errors="replace")


async def _scalar(query: str, parameters: dict[str, object] | None = None) -> object:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.connect() as connection:
            return await connection.scalar(text(query), parameters or {})
    finally:
        await engine.dispose()


async def _revision() -> str:
    value = await _scalar("SELECT version_num FROM alembic_version")
    assert isinstance(value, str)
    return value


async def test_erasure_migration_upgrades_and_downgrades() -> None:
    assert await _revision() == EXPECTED_DATABASE_REVISION

    code, output = await _run_alembic("downgrade", _PREVIOUS)
    assert code == 0, output[-4000:]
    assert await _revision() == _PREVIOUS
    assert (
        await _scalar(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'nodes' AND column_name = 'purged_at'"
        )
        == 0
    )
    assert (
        await _scalar(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'workspaces' AND column_name = 'trash_auto_empty'"
        )
        == 0
    )
    assert (
        await _scalar(
            "SELECT count(*) FROM information_schema.tables WHERE table_name = 'erasures'"
        )
        == 0
    )

    code, output = await _run_alembic("upgrade", "head")
    assert code == 0, output[-4000:]
    assert await _revision() == EXPECTED_DATABASE_REVISION
    assert (
        await _scalar(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'nodes' AND column_name = 'purged_at'"
        )
        == 1
    )
    assert (
        await _scalar(
            "SELECT count(*) FROM information_schema.columns "
            "WHERE table_name = 'workspaces' AND column_name = 'trash_auto_empty'"
        )
        == 1
    )
    assert (
        await _scalar(
            "SELECT count(*) FROM information_schema.tables WHERE table_name = 'erasures'"
        )
        == 1
    )
    assert (
        await _scalar(
            "SELECT count(*) FROM information_schema.tables WHERE table_name = 'erasure_jobs'"
        )
        == 1
    )
