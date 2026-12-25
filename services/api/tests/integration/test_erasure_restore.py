"""PostgreSQL acceptance for replaying the erasure ledger and finishing erasures.

The restore tests exercise the administration command that a controller runs
before any service starts again: a workspace that the restored copy never had
is skipped, a record created after its ledger entry is left alone, an old
backup's Trash deadlines are moved forward, and a damaged ledger does not end
the maintenance pass.  The finish tests exercise the grouped file removal: more
files than one group, a crash between groups, and two workers at once.
"""

from __future__ import annotations

import argparse
import asyncio
import hashlib
import json
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from pandary.administration import erasures as erasures_admin
from pandary.administration.erasures import execute_erasures
from pandary.config import Settings
from pandary.db.models import Erasure, Node, NodeTombstone, Workspace
from pandary.main import create_app
from pandary.media import erasure as erasure_module
from pandary.media.erasure import (
    LedgerEntry,
    finish_erasure,
    finish_stale_erasures,
    ledger_path,
    read_ledger,
)
from pandary.media.storage import safe_media_path

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
SECRET = "erasure-restore-integration-secret"
OWNER_EMAIL = "owner@erasure-restore.example.test"
OWNER_PASSWORD = "erasure restore owner password"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


def _settings(tmp_path: Path) -> Settings:
    assert DATABASE_URL is not None
    media_root = tmp_path / "media"
    media_root.mkdir(parents=True, exist_ok=True)
    return Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=media_root,
        secret_key=SecretStr(SECRET),
    )


@asynccontextmanager
async def _running(settings: Settings) -> AsyncIterator[FastAPI]:
    await _truncate()
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        yield app


@asynccontextmanager
async def _client(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    transport = httpx.ASGITransport(app=app, client=("198.51.100.62", 40_000))
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        yield client


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], dict[str, Any]]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": OWNER_EMAIL,
            "password": OWNER_PASSWORD,
            "workspace_name": "Erasure restore",
        },
    )
    assert response.status_code == 201, response.text
    body = cast(dict[str, Any], response.json())
    return {"X-CSRF-Token": body["csrf_token"]}, body


async def _create_node(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    name: str,
) -> dict[str, Any]:
    response = await client.post(
        "/api/v1/nodes",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": "item",
            "provisional_name": name,
        },
    )
    assert response.status_code == 201, response.text
    return cast(dict[str, Any], response.json())


def _entry(
    *,
    workspace_id: uuid.UUID,
    node_ids: tuple[uuid.UUID, ...],
    at: datetime | None = None,
) -> LedgerEntry:
    return LedgerEntry(
        erasure_id=uuid.uuid7(),
        workspace_id=workspace_id,
        at=at or datetime.now(UTC),
        node_ids=node_ids,
    )


def _arguments(ledger: Path, **values: object) -> argparse.Namespace:
    return argparse.Namespace(erasure_command="apply", ledger=str(ledger), **values)


def _media_file(media_root: Path, workspace_id: uuid.UUID, content: bytes) -> str:
    digest = hashlib.sha256(content).hexdigest()
    key = f"workspaces/{workspace_id}/originals/{digest[:2]}/{digest}"
    path = safe_media_path(media_root, key)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content)
    return key


async def test_apply_skips_unknown_workspaces_and_writes_no_empty_erasure(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        target = uuid.UUID((await _create_node(client, headers, name="erased"))["id"])
        async with app.state.session_factory() as session:
            workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))
        missing_workspace = uuid.uuid4()
        ledger = tmp_path / "ledger.jsonl"
        entries = (
            _entry(workspace_id=workspace_id, node_ids=(target,)),
            _entry(workspace_id=workspace_id, node_ids=(uuid.uuid4(),)),
            _entry(workspace_id=missing_workspace, node_ids=(uuid.uuid4(),)),
        )
        ledger.write_text(
            "".join(json.dumps(entry.as_json(), sort_keys=True) + "\n" for entry in entries),
            encoding="utf-8",
        )

        async with app.state.session_factory() as session:
            result = await execute_erasures(
                session, _arguments(ledger, expect_entries=3, grace_days=None)
            )

        assert result["skipped_workspaces"] == 1
        assert result["repeated"] == 1
        assert read_ledger(ledger).entries == entries
        # Replaying the same ledger again finds nothing left to erase and
        # writes no second erasures row.
        async with app.state.session_factory() as session:
            repeated = await execute_erasures(
                session, _arguments(ledger, expect_entries=3, grace_days=None)
            )
        assert repeated["repeated"] == 0
        async with app.state.session_factory() as session:
            assert (await session.get(Node, target)).purged_at is not None
            # The empty entry and the missing workspace leave no erasures row.
            assert await session.scalar(select(func.count()).select_from(Erasure)) == 1


async def test_apply_erases_only_records_created_at_or_before_the_entry(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        older = uuid.UUID((await _create_node(client, headers, name="older record"))["id"])
        later = uuid.UUID((await _create_node(client, headers, name="later record"))["id"])
        async with app.state.session_factory() as session:
            workspace_id = cast(uuid.UUID, await session.scalar(select(Workspace.id)))
        ledger = tmp_path / "ledger.jsonl"
        ledger.write_text(
            "".join(
                json.dumps(entry.as_json(), sort_keys=True) + "\n"
                for entry in (
                    _entry(
                        workspace_id=workspace_id,
                        node_ids=(older,),
                        at=datetime.now(UTC) - timedelta(days=1),
                    ),
                    _entry(
                        workspace_id=workspace_id,
                        node_ids=(later,),
                        at=datetime.now(UTC) + timedelta(hours=1),
                    ),
                )
            ),
            encoding="utf-8",
        )

        async with app.state.session_factory() as session:
            result = await execute_erasures(
                session, _arguments(ledger, expect_entries=2, grace_days=None)
            )

        assert result["repeated"] == 1
        assert result["kept_newer"] == 1
        assert any("created after their entry" in warning for warning in result["warnings"])
        async with app.state.session_factory() as session:
            assert (await session.get(Node, older)).purged_at is None
            assert (await session.get(Node, later)).purged_at is not None


async def test_apply_grace_days_moves_active_deadlines_only_forward(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        due = await _create_node(client, headers, name="due")
        far = await _create_node(client, headers, name="far")
        for node in (due, far):
            response = await client.post(
                f"/api/v1/nodes/{node['id']}/tombstone?expected_version={node['version']}",
                headers=headers,
            )
            assert response.status_code == 200, response.text
        now = datetime.now(UTC)
        async with app.state.session_factory() as session, session.begin():
            await session.execute(
                update(NodeTombstone)
                .where(NodeTombstone.node_id == uuid.UUID(due["id"]))
                .values(deleted_at=now - timedelta(days=10), purge_after=now - timedelta(minutes=1))
            )
            await session.execute(
                update(NodeTombstone)
                .where(NodeTombstone.node_id == uuid.UUID(far["id"]))
                .values(deleted_at=now - timedelta(days=10), purge_after=now + timedelta(days=30))
            )
        ledger = tmp_path / "ledger.jsonl"
        ledger.write_text("", encoding="utf-8")

        async with app.state.session_factory() as session:
            result = await execute_erasures(
                session, _arguments(ledger, expect_entries=0, grace_days=7)
            )

        assert result["ledger_entries"] == 0
        async with app.state.session_factory() as session:
            due_after = await session.scalar(
                select(NodeTombstone.purge_after).where(
                    NodeTombstone.node_id == uuid.UUID(due["id"])
                )
            )
            far_after = await session.scalar(
                select(NodeTombstone.purge_after).where(
                    NodeTombstone.node_id == uuid.UUID(far["id"])
                )
            )
        assert due_after is not None and due_after >= now + timedelta(days=7)
        assert far_after == now + timedelta(days=30)


async def test_apply_refuses_a_missing_ledger_or_a_wrong_entry_count(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with app.state.session_factory() as session:
            with pytest.raises(SystemExit, match="missing"):
                await execute_erasures(
                    session,
                    _arguments(tmp_path / "absent.jsonl", expect_entries=0, grace_days=None),
                )
        ledger = tmp_path / "ledger.jsonl"
        ledger.write_text("", encoding="utf-8")
        async with app.state.session_factory() as session:
            with pytest.raises(SystemExit, match="0 entries, expected 1"):
                await execute_erasures(
                    session, _arguments(ledger, expect_entries=1, grace_days=None)
                )


async def test_finish_removes_more_than_one_group_and_repeats_safely(
    tmp_path: Path,
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with app.state.session_factory() as session:
            workspace_id = await _workspace(session)
            keys = [
                _media_file(settings.media_root, workspace_id, f"file-{index}".encode())
                for index in range(60)
            ]
            erasure = Erasure(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_ids=[],
                media_keys=list(reversed(keys)),
                state="pending",
            )
            session.add(erasure)
            await session.commit()
            erasure_id = erasure.id

        real_factory = app.state.session_factory
        sessions = 0

        def counting_factory():
            nonlocal sessions
            sessions += 1
            return real_factory()

        assert (
            await finish_erasure(
                None,
                media_root=settings.media_root,
                erasure_id=erasure_id,
                session_factory=counting_factory,
            )
            is True
        )
        # The ledger line, three groups of 25 keys and the final mark each get
        # their own transaction instead of one holding every lock.
        assert sessions >= 4
        for key in keys:
            assert not safe_media_path(settings.media_root, key).exists()
        ledger = read_ledger(ledger_path(settings.media_root))
        assert [entry.erasure_id for entry in ledger.entries] == [erasure_id]
        # A second run has nothing left to do and writes no second line.
        assert (
            await finish_erasure(
                None,
                media_root=settings.media_root,
                erasure_id=erasure_id,
                session_factory=app.state.session_factory,
            )
            is False
        )
        assert len(read_ledger(ledger_path(settings.media_root)).entries) == 1


async def _workspace(session: AsyncSession) -> uuid.UUID:
    from pandary.db.models import Account

    account = Account(
        id=uuid.uuid7(),
        email=f"owner-{uuid.uuid4().hex[:8]}@example.test",
        normalized_email=f"owner-{uuid.uuid4().hex[:8]}@example.test",
        password_hash="unusable",
    )
    session.add(account)
    await session.flush()
    workspace = Workspace(
        id=uuid.uuid7(),
        owner_account_id=account.id,
        name="Files",
        slug=f"files-{uuid.uuid4().hex[:8]}",
    )
    session.add(workspace)
    await session.flush()
    return workspace.id


async def test_finish_survives_a_crash_between_groups(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with app.state.session_factory() as session:
            workspace_id = await _workspace(session)
            keys = [
                _media_file(settings.media_root, workspace_id, f"crash-{index}".encode())
                for index in range(30)
            ]
            erasure = Erasure(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_ids=[],
                media_keys=keys,
                state="pending",
            )
            session.add(erasure)
            await session.commit()
            erasure_id = erasure.id

        real_remove = erasure_module.remove_unreferenced_media
        calls = 0

        async def crashing_remove(
            session: AsyncSession, *, media_root: Path, storage_key: str
        ) -> bool:
            nonlocal calls
            calls += 1
            if calls == 26:
                raise RuntimeError("simulated crash in the second group")
            return await real_remove(session, media_root=media_root, storage_key=storage_key)

        monkeypatch.setattr(erasure_module, "remove_unreferenced_media", crashing_remove)
        assert (
            await finish_erasure(
                None,
                media_root=settings.media_root,
                erasure_id=erasure_id,
                session_factory=app.state.session_factory,
            )
            is False
        )
        monkeypatch.setattr(erasure_module, "remove_unreferenced_media", real_remove)
        # One file failed, but the later files of its group were still tried.
        remaining = [key for key in keys if safe_media_path(settings.media_root, key).exists()]
        assert len(remaining) == 1
        async with app.state.session_factory() as session:
            stuck = await session.get(Erasure, erasure_id)
        assert stuck is not None and stuck.state == "pending"

        assert (
            await finish_erasure(
                None,
                media_root=settings.media_root,
                erasure_id=erasure_id,
                session_factory=app.state.session_factory,
            )
            is True
        )
        for key in keys:
            assert not safe_media_path(settings.media_root, key).exists()
        assert len(read_ledger(ledger_path(settings.media_root)).entries) == 1


async def test_two_workers_finish_the_same_erasure_once(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with app.state.session_factory() as session:
            workspace_id = await _workspace(session)
            keys = [
                _media_file(settings.media_root, workspace_id, f"pair-{index}".encode())
                for index in range(40)
            ]
            erasure = Erasure(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_ids=[],
                media_keys=keys,
                state="pending",
            )
            session.add(erasure)
            await session.commit()
            erasure_id = erasure.id

        async def finish() -> bool:
            return await finish_erasure(
                None,
                media_root=settings.media_root,
                erasure_id=erasure_id,
                session_factory=app.state.session_factory,
            )

        results = await asyncio.gather(finish(), finish())

        assert sorted(results) == [False, True]
        for key in keys:
            assert not safe_media_path(settings.media_root, key).exists()
        assert len(read_ledger(ledger_path(settings.media_root)).entries) == 1


async def test_stale_finish_keeps_going_after_a_damaged_ledger(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with app.state.session_factory() as session:
            workspace_id = await _workspace(session)
            keys = [
                _media_file(settings.media_root, workspace_id, f"stale-{index}".encode())
                for index in range(2)
            ]
            for key in keys:
                session.add(
                    Erasure(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_ids=[],
                        media_keys=[key],
                        state="pending",
                        created_at=datetime.now(UTC) - timedelta(hours=2),
                    )
                )
            await session.commit()
        ledger = ledger_path(settings.media_root)
        ledger.parent.mkdir(parents=True)
        ledger.write_text(
            "not json\n"
            + json.dumps(
                _entry(workspace_id=workspace_id, node_ids=(uuid.uuid4(),)).as_json(),
                sort_keys=True,
            )
            + "\n",
            encoding="utf-8",
        )

        finished = await finish_stale_erasures(
            app.state.session_factory,
            media_root=settings.media_root,
            now=datetime.now(UTC),
        )

        assert finished == 0
        for key in keys:
            assert safe_media_path(settings.media_root, key).is_file()
        async with app.state.session_factory() as session:
            assert await session.scalar(select(func.count()).select_from(Erasure)) == 2

        ledger.unlink()
        finished = await finish_stale_erasures(
            app.state.session_factory,
            media_root=settings.media_root,
            now=datetime.now(UTC),
        )
        assert finished == 2
        for key in keys:
            assert not safe_media_path(settings.media_root, key).exists()


async def test_finish_pending_cleans_a_fresh_erasure(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with app.state.session_factory() as session:
            workspace_id = await _workspace(session)
            key = _media_file(settings.media_root, workspace_id, b"fresh")
            session.add(
                Erasure(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_ids=[],
                    media_keys=[key],
                    state="pending",
                )
            )
            await session.commit()
        monkeypatch.setattr(erasures_admin, "get_settings", lambda: settings)

        async with app.state.session_factory() as session:
            result = await execute_erasures(
                session, argparse.Namespace(erasure_command="finish-pending")
            )

        assert result == {"finished": 1, "pending": 0}
        assert not safe_media_path(settings.media_root, key).exists()


async def test_finish_pending_exits_non_zero_while_work_remains(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with app.state.session_factory() as session:
            workspace_id = await _workspace(session)
            key = _media_file(settings.media_root, workspace_id, b"stuck")
            # A directory where the file should be cannot be unlinked.
            path = safe_media_path(settings.media_root, key)
            path.unlink()
            path.mkdir()
            session.add(
                Erasure(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_ids=[],
                    media_keys=[key],
                    state="pending",
                )
            )
            await session.commit()
        monkeypatch.setattr(erasures_admin, "get_settings", lambda: settings)

        async with app.state.session_factory() as session:
            with pytest.raises(SystemExit):
                await execute_erasures(
                    session, argparse.Namespace(erasure_command="finish-pending")
                )

        printed = capsys.readouterr().out
        assert '"pending": 1' in printed


async def test_apply_handles_more_ids_than_the_in_list_limit(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app, _client(app) as client:
        headers, _body = await _bootstrap(client)
        await _create_node(client, headers, name="unrelated")
        count = 66_000
        ledger = tmp_path / "ledger.jsonl"
        ledger.write_text(
            "".join(
                json.dumps(
                    LedgerEntry(
                        erasure_id=uuid.uuid4(),
                        workspace_id=uuid.uuid4(),
                        at=datetime.now(UTC),
                        node_ids=(uuid.uuid4(),),
                    ).as_json(),
                    sort_keys=True,
                )
                + "\n"
                for _ in range(count)
            ),
            encoding="utf-8",
        )

        async with app.state.session_factory() as session:
            result = await execute_erasures(
                session, _arguments(ledger, expect_entries=count, grace_days=None)
            )

        assert result["batches"] == 0
        async with app.state.session_factory() as session:
            assert await session.scalar(select(func.count()).select_from(Erasure)) == 0


async def test_finish_continues_after_one_undeletable_file(tmp_path: Path) -> None:
    settings = _settings(tmp_path)
    async with _running(settings) as app:
        async with app.state.session_factory() as session:
            workspace_id = await _workspace(session)
            keys = [
                _media_file(settings.media_root, workspace_id, f"block-{index}".encode())
                for index in range(30)
            ]
            blocked = safe_media_path(settings.media_root, keys[5])
            blocked.unlink()
            blocked.mkdir()
            erasure = Erasure(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_ids=[],
                media_keys=keys,
                state="pending",
            )
            session.add(erasure)
            await session.commit()
            erasure_id = erasure.id

        assert (
            await finish_erasure(
                None,
                media_root=settings.media_root,
                erasure_id=erasure_id,
                session_factory=app.state.session_factory,
            )
            is False
        )
        async with app.state.session_factory() as session:
            stuck = await session.get(Erasure, erasure_id)
        assert stuck is not None and stuck.state == "pending" and stuck.media_keys
        for key in keys[6:]:
            assert not safe_media_path(settings.media_root, key).exists()

        blocked.rmdir()
        assert (
            await finish_erasure(
                None,
                media_root=settings.media_root,
                erasure_id=erasure_id,
                session_factory=app.state.session_factory,
            )
            is True
        )
        async with app.state.session_factory() as session:
            done = await session.get(Erasure, erasure_id)
        assert done is not None and done.state == "finished" and done.media_keys == []
