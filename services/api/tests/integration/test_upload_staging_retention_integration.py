from __future__ import annotations

import asyncio
import hashlib
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import (
    AsyncEngine,
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from pandary.api.media import (
    UploadSessionManifest,
    _temporary_storage_key,
    create_upload_session_for_entry,
)
from pandary.config import Settings
from pandary.db.models import Account, MediaAsset, UploadSession, Workspace
from pandary.dependencies import Principal
from pandary.main import create_app
from pandary.upload_staging_retention import expire_upload_staging

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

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


async def _seed_workspace(session: AsyncSession) -> tuple[uuid.UUID, uuid.UUID]:
    account_id = uuid.uuid7()
    workspace_id = uuid.uuid7()
    session.add(
        Account(
            id=account_id,
            email=f"staging-retention-{account_id}@example.test",
            normalized_email=f"staging-retention-{account_id}@example.test",
            password_hash="not-used-by-this-test",
        )
    )
    session.add(
        Workspace(
            id=workspace_id,
            owner_account_id=account_id,
            name="Staging retention",
            slug=f"staging-retention-{workspace_id}",
        )
    )
    await session.flush()
    return account_id, workspace_id


def _upload(
    *,
    workspace_id: uuid.UUID,
    status: str,
    expires_at: datetime,
    temporary_storage_key: str | None = None,
    media_asset_id: uuid.UUID | None = None,
) -> UploadSession:
    upload_id = uuid.uuid7()
    return UploadSession(
        id=upload_id,
        workspace_id=workspace_id,
        client_upload_id=uuid.uuid7(),
        media_asset_id=media_asset_id,
        expected_sha256="a" * 64,
        expected_size=1,
        committed_size=1 if status == "committed" else 0,
        mime_type="image/jpeg",
        temporary_storage_key=temporary_storage_key
        or _temporary_storage_key(
            workspace_id=workspace_id,
            upload_id=upload_id,
            require_focus_later=False,
        ),
        status=status,
        expires_at=expires_at,
        committed_at=datetime.now(UTC) if status == "committed" else None,
    )


async def _write(media_root: Path, storage_key: str, content: bytes = b"staged") -> Path:
    path = media_root / storage_key
    await asyncio.to_thread(path.parent.mkdir, parents=True, exist_ok=True)
    await asyncio.to_thread(path.write_bytes, content)
    return path


async def _run(
    factory: async_sessionmaker[AsyncSession],
    *,
    media_root: Path,
    limit: int = 100,
    now: datetime | None = None,
) -> dict[str, int]:
    async with factory() as session, session.begin():
        return (
            await expire_upload_staging(session, media_root=media_root, limit=limit, now=now)
        ).as_dict()


async def _wait_for_transaction_lock_waiter(app: object) -> None:
    """Prove that the concurrent PUT is queued behind the replay row lock."""

    session_factory = app.state.session_factory  # type: ignore[attr-defined]
    for _ in range(100):
        async with session_factory() as session:
            waiting = await session.scalar(
                text(
                    "SELECT EXISTS (SELECT 1 FROM pg_locks "
                    "WHERE locktype = 'transactionid' AND NOT granted)"
                )
            )
        if waiting is True:
            return
        await asyncio.sleep(0.01)
    raise AssertionError("PUT did not wait for the upload replay row lock")


@pytest.mark.asyncio
async def test_expired_staging_cleanup_preserves_committed_media_and_retries_only_failures(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(UTC)
    try:
        async with factory() as session, session.begin():
            _account_id, workspace_id = await _seed_workspace(session)
            expired_pending = _upload(
                workspace_id=workspace_id,
                status="pending",
                expires_at=now - timedelta(minutes=1),
            )
            expired_missing = _upload(
                workspace_id=workspace_id,
                status="pending",
                expires_at=now - timedelta(minutes=1),
            )
            request_time_expired = _upload(
                workspace_id=workspace_id,
                status="expired",
                expires_at=now - timedelta(minutes=1),
            )
            nonexpired = _upload(
                workspace_id=workspace_id,
                status="pending",
                expires_at=now + timedelta(minutes=1),
            )
            outside_path = tmp_path.parent / f"outside-{uuid.uuid7()}.part"
            malicious = _upload(
                workspace_id=workspace_id,
                status="expired",
                expires_at=now - timedelta(minutes=1),
                temporary_storage_key=f"../{outside_path.name}",
            )
            original_storage_key = f"workspaces/{workspace_id}/originals/aa/committed-original"
            media = MediaAsset(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                sha256="b" * 64,
                storage_key=original_storage_key,
                mime_type="image/jpeg",
                byte_size=1,
                status="available",
                derivation={},
                available_at=now,
            )
            committed = _upload(
                workspace_id=workspace_id,
                status="committed",
                expires_at=now - timedelta(days=1),
                media_asset_id=media.id,
            )
            session.add_all(
                [
                    expired_pending,
                    expired_missing,
                    request_time_expired,
                    nonexpired,
                    malicious,
                    media,
                    committed,
                ]
            )

        expired_pending_path = await _write(tmp_path, expired_pending.temporary_storage_key)
        request_time_expired_path = await _write(
            tmp_path, request_time_expired.temporary_storage_key
        )
        nonexpired_path = await _write(tmp_path, nonexpired.temporary_storage_key)
        committed_staging_path = await _write(tmp_path, committed.temporary_storage_key)
        original_path = await _write(tmp_path, original_storage_key, b"original")
        await asyncio.to_thread(outside_path.write_bytes, b"do-not-delete")

        result = await _run(factory, media_root=tmp_path)
        assert result == {
            "claimed": 4,
            "newly_expired": 2,
            "files_removed": 2,
            "files_missing": 1,
            "invalid_staging_key": 1,
            "unlink_failed": 0,
            "lock_unavailable": 0,
        }
        assert not expired_pending_path.exists()
        assert not request_time_expired_path.exists()
        assert nonexpired_path.exists()
        assert committed_staging_path.exists()
        assert original_path.read_bytes() == b"original"
        assert outside_path.read_bytes() == b"do-not-delete"

        async with factory() as session:
            rows = {
                item.id: item
                for item in (
                    await session.scalars(select(UploadSession).order_by(UploadSession.id))
                ).all()
            }
            assert rows[expired_pending.id].status == "expired"
            assert rows[expired_pending.id].failure_reason == "staging_cleanup_complete"
            assert rows[expired_missing.id].failure_reason == "staging_cleanup_complete"
            assert rows[request_time_expired.id].failure_reason == "staging_cleanup_complete"
            assert rows[nonexpired.id].status == "pending"
            assert rows[nonexpired.id].failure_reason is None
            assert rows[malicious.id].failure_reason == "staging_cleanup_invalid_key"
            assert rows[committed.id].status == "committed"

        second = await _run(factory, media_root=tmp_path)
        assert second == {
            "claimed": 0,
            "newly_expired": 0,
            "files_removed": 0,
            "files_missing": 0,
            "invalid_staging_key": 0,
            "unlink_failed": 0,
            "lock_unavailable": 0,
        }
    finally:
        await _truncate()
        await engine.dispose()


@pytest.mark.asyncio
async def test_second_run_does_not_reclaim_successfully_cleaned_staging(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            _account_id, workspace_id = await _seed_workspace(session)
            upload = _upload(
                workspace_id=workspace_id,
                status="pending",
                expires_at=datetime.now(UTC) - timedelta(minutes=1),
            )
            session.add(upload)
        await _write(tmp_path, upload.temporary_storage_key)

        first = await _run(factory, media_root=tmp_path)
        second = await _run(factory, media_root=tmp_path)
        assert first["files_removed"] == 1
        assert second == {
            "claimed": 0,
            "newly_expired": 0,
            "files_removed": 0,
            "files_missing": 0,
            "invalid_staging_key": 0,
            "unlink_failed": 0,
            "lock_unavailable": 0,
        }
    finally:
        await _truncate()
        await engine.dispose()


@pytest.mark.asyncio
@pytest.mark.parametrize("root_state", ["missing", "file"])
async def test_unavailable_media_root_claims_nothing_and_retries_later(
    tmp_path: Path, root_state: str
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    media_root = tmp_path / "media"
    try:
        async with factory() as session, session.begin():
            _account_id, workspace_id = await _seed_workspace(session)
            upload = _upload(
                workspace_id=workspace_id,
                status="pending",
                expires_at=datetime.now(UTC) - timedelta(minutes=1),
            )
            session.add(upload)
        if root_state == "file":
            await asyncio.to_thread(media_root.write_bytes, b"not a directory")

        with pytest.raises(OSError):
            await _run(factory, media_root=media_root)
        async with factory() as session:
            row = await session.get(UploadSession, upload.id)
            assert row is not None
            assert row.status == "pending"
            assert row.failure_reason is None

        await asyncio.to_thread(media_root.unlink, missing_ok=True)
        staged = await _write(media_root, upload.temporary_storage_key)
        recovered = await _run(factory, media_root=media_root)
        assert recovered["files_removed"] == 1
        assert not staged.exists()
    finally:
        await _truncate()
        await engine.dispose()


@pytest.mark.asyncio
async def test_unlink_failure_remains_retryable_until_a_later_run_completes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            _account_id, workspace_id = await _seed_workspace(session)
            upload = _upload(
                workspace_id=workspace_id,
                status="pending",
                expires_at=datetime.now(UTC) - timedelta(minutes=1),
            )
            session.add(upload)
        staging_path = await _write(tmp_path, upload.temporary_storage_key)

        from pandary import upload_staging_retention

        original_unlink = upload_staging_retention._unlink_staging_path

        async def fail_unlink(_path: Path) -> str:
            return "unlink_failed"

        monkeypatch.setattr(upload_staging_retention, "_unlink_staging_path", fail_unlink)
        failed = await _run(factory, media_root=tmp_path)
        assert failed["unlink_failed"] == 1
        assert staging_path.exists()
        async with factory() as session:
            current = await session.get(UploadSession, upload.id)
            assert current is not None
            assert current.status == "expired"
            assert current.failure_reason == "staging_cleanup_pending:unlink_failed"

        monkeypatch.setattr(upload_staging_retention, "_unlink_staging_path", original_unlink)
        recovered = await _run(factory, media_root=tmp_path)
        assert recovered["files_removed"] == 1
        assert not staging_path.exists()
    finally:
        await _truncate()
        await engine.dispose()


@pytest.mark.asyncio
async def test_fresh_staging_cleanup_is_prioritized_before_a_pending_unlink_retry(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    now = datetime.now(UTC)
    try:
        async with factory() as session, session.begin():
            _account_id, workspace_id = await _seed_workspace(session)
            retry = _upload(
                workspace_id=workspace_id,
                status="expired",
                expires_at=now - timedelta(hours=2),
            )
            retry.failure_reason = "staging_cleanup_pending:unlink_failed"
            fresh = _upload(
                workspace_id=workspace_id,
                status="pending",
                expires_at=now - timedelta(minutes=1),
            )
            session.add_all([retry, fresh])
        retry_path = await _write(tmp_path, retry.temporary_storage_key)
        fresh_path = await _write(tmp_path, fresh.temporary_storage_key)

        first = await _run(factory, media_root=tmp_path, limit=1)
        assert first["claimed"] == first["files_removed"] == first["newly_expired"] == 1
        assert fresh_path.exists() is False
        assert retry_path.exists()
        async with factory() as session:
            current_retry = await session.get(UploadSession, retry.id)
            assert current_retry is not None
            assert current_retry.failure_reason == "staging_cleanup_pending:unlink_failed"

        second = await _run(factory, media_root=tmp_path, limit=1)
        assert second["claimed"] == second["files_removed"] == 1
        assert second["newly_expired"] == 0
        assert not retry_path.exists()
    finally:
        await _truncate()
        await engine.dispose()


@pytest.mark.asyncio
async def test_pending_unlink_retries_rotate_after_each_failed_attempt(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    first_now = datetime(2026, 8, 13, 12, 0, tzinfo=UTC)
    second_now = first_now + timedelta(seconds=1)
    try:
        async with factory() as session, session.begin():
            _account_id, workspace_id = await _seed_workspace(session)
            retry_a = _upload(
                workspace_id=workspace_id,
                status="expired",
                expires_at=first_now - timedelta(days=1),
            )
            retry_a.failure_reason = "staging_cleanup_pending:unlink_failed"
            retry_a.updated_at = first_now - timedelta(seconds=2)
            retry_b = _upload(
                workspace_id=workspace_id,
                status="expired",
                expires_at=first_now - timedelta(hours=23),
            )
            retry_b.failure_reason = "staging_cleanup_pending:unlink_failed"
            retry_b.updated_at = first_now - timedelta(seconds=1)
            session.add_all([retry_a, retry_b])

        from pandary import upload_staging_retention

        attempted: list[Path] = []

        async def record_unlink_failure(path: Path) -> str:
            attempted.append(path)
            return "unlink_failed"

        monkeypatch.setattr(
            upload_staging_retention,
            "_unlink_staging_path",
            record_unlink_failure,
        )
        first = await _run(factory, media_root=tmp_path, limit=1, now=first_now)
        second = await _run(factory, media_root=tmp_path, limit=1, now=second_now)

        assert first["claimed"] == first["unlink_failed"] == 1
        assert second["claimed"] == second["unlink_failed"] == 1
        assert attempted == [
            tmp_path / retry_a.temporary_storage_key,
            tmp_path / retry_b.temporary_storage_key,
        ]
        async with factory() as session:
            current_a = await session.get(UploadSession, retry_a.id)
            current_b = await session.get(UploadSession, retry_b.id)
            assert current_a is not None and current_b is not None
            assert current_a.updated_at == first_now
            assert current_b.updated_at == second_now
    finally:
        await _truncate()
        await engine.dispose()


@pytest.mark.asyncio
async def test_expired_upload_replay_cannot_overwrite_an_active_put_commit(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("upload-replay-row-lock-test-secret"),
        )
    )
    content = b"\xff\xd8\xff" + b"concurrent-replay-upload" * 16
    digest = hashlib.sha256(content).hexdigest()
    client_upload_id = uuid.uuid7()
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "upload-replay-lock@example.test",
                        "password": "a long upload replay lock password",
                        "workspace_name": "Upload replay lock",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                bootstrap_body = bootstrap.json()
                workspace_id = uuid.UUID(bootstrap_body["workspace"]["id"])
                account_id = uuid.UUID(bootstrap_body["account"]["id"])
                upload_id = uuid.uuid7()
                temporary_storage_key = _temporary_storage_key(
                    workspace_id=workspace_id,
                    upload_id=upload_id,
                    require_focus_later=False,
                )
                async with app.state.session_factory() as session:
                    session.add(
                        UploadSession(
                            id=upload_id,
                            workspace_id=workspace_id,
                            client_upload_id=client_upload_id,
                            expected_sha256=digest,
                            expected_size=len(content),
                            committed_size=0,
                            mime_type="image/jpeg",
                            temporary_storage_key=temporary_storage_key,
                            status="expired",
                            expires_at=datetime.now(UTC) - timedelta(minutes=1),
                        )
                    )
                    await session.commit()

                manifest = UploadSessionManifest(
                    client_upload_id=client_upload_id,
                    expected_sha256=digest,
                    expected_size=len(content),
                    mime_type="image/jpeg",
                )
                principal = Principal(
                    account_id=account_id,
                    workspace_id=workspace_id,
                    session_id=uuid.uuid7(),
                    device_id=None,
                    role="owner",
                    client_kind="web",
                    must_change_password=False,
                    authentication_method="cookie",
                )
                reset_commit_started = asyncio.Event()
                allow_reset_commit = asyncio.Event()
                async with app.state.session_factory() as replay_session:
                    original_commit = replay_session.commit

                    async def hold_reset_commit() -> None:
                        reset_commit_started.set()
                        await allow_reset_commit.wait()
                        await original_commit()

                    monkeypatch.setattr(replay_session, "commit", hold_reset_commit)
                    replay_task = asyncio.create_task(
                        create_upload_session_for_entry(
                            manifest,
                            principal,
                            replay_session,
                            app.state.settings,
                            entry=None,
                        )
                    )
                    await asyncio.wait_for(reset_commit_started.wait(), timeout=3)
                    put_task = asyncio.create_task(
                        client.put(
                            f"/api/v1/media/uploads/{upload_id}",
                            headers={
                                "X-CSRF-Token": bootstrap_body["csrf_token"],
                                "Content-Type": "application/octet-stream",
                            },
                            content=content,
                        )
                    )
                    await _wait_for_transaction_lock_waiter(app)
                    assert not put_task.done()
                    allow_reset_commit.set()
                    replay, committed = await asyncio.gather(replay_task, put_task)

                assert replay.status == "pending"
                assert committed.status_code == 200, committed.text
                committed_body = committed.json()
                assert committed_body["status"] == "committed"
                media_id = uuid.UUID(committed_body["media"]["id"])
                async with app.state.session_factory() as session:
                    current = await session.get(UploadSession, upload_id)
                    assert current is not None
                    assert current.status == "committed"
                    assert current.media_asset_id == media_id
                    assert current.failure_reason is None

                original_path = (
                    tmp_path / "workspaces" / str(workspace_id) / "originals" / digest[:2] / digest
                )
                staging_path = tmp_path / temporary_storage_key
                assert original_path.read_bytes() == content
                assert not staging_path.exists()
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_parallel_janitors_are_serialized_by_a_transaction_lock(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    engine: AsyncEngine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    try:
        async with factory() as session, session.begin():
            _account_id, workspace_id = await _seed_workspace(session)
            upload = _upload(
                workspace_id=workspace_id,
                status="pending",
                expires_at=datetime.now(UTC) - timedelta(minutes=1),
            )
            session.add(upload)
        await _write(tmp_path, upload.temporary_storage_key)

        from pandary import upload_staging_retention

        original_unlink = upload_staging_retention._unlink_staging_path
        first_started = asyncio.Event()
        finish_first = asyncio.Event()

        async def blocked_unlink(path: Path) -> str:
            first_started.set()
            await finish_first.wait()
            return await original_unlink(path)

        monkeypatch.setattr(upload_staging_retention, "_unlink_staging_path", blocked_unlink)
        first_task = asyncio.create_task(_run(factory, media_root=tmp_path))
        await asyncio.wait_for(first_started.wait(), timeout=2)
        second = await _run(factory, media_root=tmp_path)
        finish_first.set()
        first = await first_task

        assert first["files_removed"] == 1
        assert second == {
            "claimed": 0,
            "newly_expired": 0,
            "files_removed": 0,
            "files_missing": 0,
            "invalid_staging_key": 0,
            "unlink_failed": 0,
            "lock_unavailable": 1,
        }
    finally:
        await _truncate()
        await engine.dispose()
