"""Exclusively scheduled migration acceptance for email channels and reset tokens."""

from __future__ import annotations

import asyncio
import os
import sys
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import pytest
from alembic.config import Config
from alembic.script import ScriptDirectory
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.db.revision import EXPECTED_DATABASE_REVISION

_TEST_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
_PREVIOUS = "e5b1c7a9d302"
_CURRENT = "b7c4e1a9d302"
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
                {"id": ids["account"], "email": "migration-reset@example.test", "now": now},
            )
            await connection.execute(
                text(
                    "INSERT INTO workspaces (id, owner_account_id, name, slug, is_active, "
                    "created_at, updated_at) VALUES (:id, :owner, 'Reset migration', "
                    ":slug, true, :now, :now)"
                ),
                {
                    "id": ids["workspace"],
                    "owner": ids["account"],
                    "slug": f"reset-migration-{ids['workspace'].hex[:12]}",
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
        async with engine.begin() as connection:
            assert (
                await connection.scalar(text("SELECT version_num FROM alembic_version")) == _CURRENT
            )
            nullable = dict(
                (
                    await connection.execute(
                        text(
                            "SELECT column_name, is_nullable FROM information_schema.columns "
                            "WHERE table_schema = current_schema() "
                            "AND table_name = 'notification_channels' "
                            "AND column_name IN ('format', 'endpoint')"
                        )
                    )
                ).all()
            )
            assert nullable == {"format": "YES", "endpoint": "YES"}
            assert (
                await connection.scalar(text("SELECT to_regclass('password_reset_tokens')"))
                == "password_reset_tokens"
            )
            reset_columns = set(
                await connection.scalars(
                    text(
                        "SELECT column_name FROM information_schema.columns "
                        "WHERE table_schema = current_schema() "
                        "AND table_name = 'password_reset_tokens'"
                    )
                )
            )
            assert reset_columns == {"account_id", "digest", "created_at", "expires_at"}
            email_index = await connection.scalar(
                text(
                    "SELECT indexdef FROM pg_indexes WHERE schemaname = 'public' "
                    "AND indexname = 'uq_notification_channels_email_person'"
                )
            )
            assert email_index is not None
            assert "UNIQUE" in email_index
            assert "WHERE" in email_index

            email_channel = uuid.uuid7()
            await connection.execute(
                text(
                    "INSERT INTO notification_channels (id, workspace_id, account_id, "
                    "kind, format, display_name, endpoint, events, time_zone, cursor, send_hour) "
                    "VALUES (:id, :workspace, :account, 'email', NULL, 'Mail', NULL, "
                    "'[\"review\"]'::jsonb, 'UTC', '{}'::jsonb, 8)"
                ),
                {
                    "id": email_channel,
                    "workspace": ids["workspace"],
                    "account": ids["account"],
                },
            )
            with pytest.raises(IntegrityError):
                async with connection.begin_nested():
                    await connection.execute(
                        text(
                            "INSERT INTO notification_channels (id, workspace_id, account_id, "
                            "kind, format, display_name, endpoint, events, time_zone, cursor, "
                            "send_hour) VALUES (:id, :workspace, :account, 'email', NULL, "
                            "'Mail again', NULL, '[]'::jsonb, 'UTC', '{}'::jsonb, 8)"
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
                            "kind, format, display_name, endpoint, events, time_zone, cursor, "
                            "send_hour) VALUES (:id, :workspace, :account, 'email', 'json', "
                            "'Mail with format', 'https://example.test', '[]'::jsonb, 'UTC', "
                            "'{}'::jsonb, 8)"
                        ),
                        {
                            "id": uuid.uuid7(),
                            "workspace": ids["workspace"],
                            "account": ids["account"],
                        },
                    )
            now = datetime.now(UTC)
            digest = b"migration-reset-digest"
            await connection.execute(
                text(
                    "INSERT INTO password_reset_tokens (account_id, digest, created_at, "
                    "expires_at) VALUES (:account, :digest, :now, :expires)"
                ),
                {
                    "account": ids["account"],
                    "digest": digest,
                    "now": now,
                    "expires": now + timedelta(minutes=30),
                },
            )
            with pytest.raises(IntegrityError):
                async with connection.begin_nested():
                    await connection.execute(
                        text(
                            "INSERT INTO password_reset_tokens (account_id, digest, "
                            "created_at, expires_at) VALUES (:account, :digest, :now, :expires)"
                        ),
                        {
                            "account": ids["account"],
                            "digest": b"another-digest",
                            "now": now,
                            "expires": now + timedelta(minutes=30),
                        },
                    )
            await connection.execute(
                text("DELETE FROM workspaces WHERE id = :workspace"),
                {"workspace": ids["workspace"]},
            )
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM notification_channels WHERE id = :id"),
                    {"id": email_channel},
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
                await connection.scalar(text("SELECT to_regclass('password_reset_tokens')")) is None
            )
            assert (
                await connection.scalar(
                    text("SELECT count(*) FROM notification_channels WHERE kind = 'email'")
                )
                == 0
            )
            assert (
                await connection.scalar(
                    text(
                        "SELECT is_nullable FROM information_schema.columns "
                        "WHERE table_schema = current_schema() "
                        "AND table_name = 'notification_channels' "
                        "AND column_name = 'format'"
                    )
                )
                == "NO"
            )
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_email_channel_and_password_reset_migration_up_and_down() -> None:
    assert _TEST_URL is not None
    if os.environ.get("PANDARY_DATABASE_URL") != _TEST_URL:
        pytest.fail("API and Alembic disposable database URLs must match exactly")
    revisions = ScriptDirectory.from_config(Config(str(_ROOT / "services/api/alembic.ini")))
    assert revisions.get_revision(_CURRENT).down_revision == _PREVIOUS
    if await _revision() != EXPECTED_DATABASE_REVISION:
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
        if await _revision() != EXPECTED_DATABASE_REVISION:
            await _run_alembic("upgrade", "head")
        engine = create_async_engine(_TEST_URL)
        try:
            async with engine.begin() as connection:
                await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
        finally:
            await engine.dispose()
