"""Exclusively scheduled migration acceptance for notification channels."""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from datetime import UTC, datetime
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

_TEST_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
_PREVIOUS = "c9a4d7e2f618"
_CURRENT = "d8b1f6a3c920"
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


async def _seed() -> dict[str, uuid.UUID]:
    assert _TEST_URL is not None
    ids = {"account": uuid.uuid7(), "workspace": uuid.uuid7()}
    now = datetime(2026, 12, 23, 12, 0, tzinfo=UTC)
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "INSERT INTO accounts (id, email, normalized_email, password_hash, "
                    "is_active, is_system_admin, must_change_password, created_at, "
                    "updated_at, password_changed_at) VALUES (:id, :email, :email, "
                    "'fixture-only', true, false, false, :now, :now, :now)"
                ),
                {"id": ids["account"], "email": "migration-channel@example.test", "now": now},
            )
            await connection.execute(
                text(
                    "INSERT INTO workspaces (id, owner_account_id, name, slug, is_active, "
                    "created_at, updated_at) VALUES (:id, :owner, 'Channel migration', "
                    ":slug, true, :now, :now)"
                ),
                {
                    "id": ids["workspace"],
                    "owner": ids["account"],
                    "slug": f"channel-migration-{ids['workspace'].hex[:12]}",
                    "now": now,
                },
            )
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
            assert (
                await connection.scalar(text("SELECT to_regclass('notification_channels')"))
                == "notification_channels"
            )
            columns = set(
                await connection.scalars(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = current_schema() "
                        "AND table_name = 'notification_channels'"
                    )
                )
            )
            assert {
                "id",
                "workspace_id",
                "account_id",
                "kind",
                "format",
                "display_name",
                "endpoint",
                "credential_ciphertext",
                "credential_key_version",
                "credential_key_id",
                "credential_envelope_version",
                "events",
                "enabled",
                "send_hour",
                "time_zone",
                "version",
                "cursor",
                "last_tested_at",
                "last_success_at",
                "last_error",
                "last_error_at",
                "created_at",
                "updated_at",
            } == columns
            indexes = set(
                await connection.scalars(
                    text(
                        "SELECT indexname FROM pg_indexes WHERE schemaname = 'public' "
                        "AND tablename = 'notification_channels'"
                    )
                )
            )
            assert {
                "ix_notification_channels_workspace_id",
                "ix_notification_channels_account_id",
                "ix_notification_channels_workspace_account",
                "ix_notification_channels_enabled",
            } <= indexes
            channel_id = uuid.uuid7()
            await connection.execute(
                text(
                    "INSERT INTO notification_channels (id, workspace_id, account_id, "
                    "format, display_name, endpoint, events, time_zone, cursor, send_hour) "
                    "VALUES (:id, :workspace, :account, 'json', 'Migration hook', "
                    "'https://hooks.example.test/pandary', '[\"due\"]'::jsonb, 'UTC', "
                    "'{}'::jsonb, 8)"
                ),
                {
                    "id": channel_id,
                    "workspace": ids["workspace"],
                    "account": ids["account"],
                },
            )
            with pytest.raises(IntegrityError):
                async with connection.begin_nested():
                    await connection.execute(
                        text(
                            "INSERT INTO notification_channels (id, workspace_id, account_id, "
                            "format, display_name, endpoint, events, time_zone, cursor, send_hour) "
                            "VALUES (:id, :workspace, :account, 'pigeon', 'Bad', "
                            "'https://hooks.example.test/pandary', '[]'::jsonb, 'UTC', "
                            "'{}'::jsonb, 8)"
                        ),
                        {
                            "id": uuid.uuid7(),
                            "workspace": ids["workspace"],
                            "account": ids["account"],
                        },
                    )
            with pytest.raises(IntegrityError):
                async with connection.begin_nested():
                    await connection.execute(
                        text(
                            "INSERT INTO notification_channels (id, workspace_id, account_id, "
                            "format, display_name, endpoint, events, time_zone, cursor, send_hour) "
                            "VALUES (:id, :workspace, :account, 'json', 'Bad hour', "
                            "'https://hooks.example.test/pandary', '[]'::jsonb, 'UTC', "
                            "'{}'::jsonb, 24)"
                        ),
                        {
                            "id": uuid.uuid7(),
                            "workspace": ids["workspace"],
                            "account": ids["account"],
                        },
                    )
            await connection.execute(
                text("DELETE FROM workspaces WHERE id = :workspace"),
                {"workspace": ids["workspace"]},
            )
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM notification_channels WHERE id = :id"),
                    {"id": channel_id},
                )
                == 0
            )
    finally:
        await engine.dispose()


async def _assert_downgraded() -> None:
    assert _TEST_URL is not None
    engine = create_async_engine(_TEST_URL)
    try:
        async with engine.connect() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version"))
                == _PREVIOUS
            )
            assert (
                await connection.scalar(text("SELECT to_regclass('notification_channels')")) is None
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_notification_channel_migration_up_and_down() -> None:
    assert _TEST_URL is not None
    if os.environ.get("PANDARY_DATABASE_URL") != _TEST_URL:
        pytest.fail("API and Alembic disposable database URLs must match exactly")
    revisions = ScriptDirectory.from_config(Config(str(_ROOT / "services/api/alembic.ini")))
    head = revisions.get_current_head()
    assert head is not None
    assert revisions.get_revision(_CURRENT).down_revision == _PREVIOUS
    assert head != _PREVIOUS
    if await _revision() != head:
        pytest.fail("The exclusive disposable database must start at the current head")
    try:
        await _run_alembic("downgrade", _PREVIOUS)
        assert await _revision() == _PREVIOUS
        ids = await _seed()
        await _run_alembic("upgrade", _CURRENT)
        await _assert_upgraded(ids)
        await _run_alembic("upgrade", "head")
        await _run_alembic("check")
        await _run_alembic("downgrade", _PREVIOUS)
        await _assert_downgraded()
        await _run_alembic("upgrade", "head")
    finally:
        if await _revision() != head:
            await _run_alembic("upgrade", "head")
        engine = create_async_engine(_TEST_URL)
        try:
            async with engine.begin() as connection:
                await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
        finally:
            await engine.dispose()
