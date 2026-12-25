"""An upload body streams without a transaction, a row lock or a pooled connection."""

from __future__ import annotations

import asyncio
import hashlib
import os
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from pandary.api.media import _temporary_storage_key
from pandary.config import Settings
from pandary.db.models import MediaAsset, UploadSession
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

CONTENT = b"\xff\xd8\xff" + b"streamed-upload-body" * 64
# Same length and signature, different bytes: what an orphaned writer might still send.
OTHER = (b"\xff\xd8\xff" + b"orphaned-writer-body" * 64)[: len(CONTENT)]


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


@dataclass
class _Upload:
    app: FastAPI
    client: httpx.AsyncClient
    headers: dict[str, str]
    workspace_id: uuid.UUID
    upload_id: uuid.UUID
    media_root: Path
    gates: list[_Gate] = field(default_factory=list)
    tasks: list[asyncio.Task[httpx.Response]] = field(default_factory=list)

    def gate(self, content: bytes = CONTENT) -> _Gate:
        gate = _Gate(content)
        self.gates.append(gate)
        return gate

    @property
    def url(self) -> str:
        return f"/api/v1/media/uploads/{self.upload_id}"

    @property
    def staging_path(self) -> Path:
        """The path older versions wrote to; each attempt now adds its own token."""
        return self.media_root / _temporary_storage_key(
            workspace_id=self.workspace_id,
            upload_id=self.upload_id,
            require_focus_later=False,
        )

    def staging_files(self) -> list[Path]:
        directory = self.staging_path.parent
        return sorted(directory.glob("*.part")) if directory.is_dir() else []

    @property
    def original_path(self) -> Path:
        digest = hashlib.sha256(CONTENT).hexdigest()
        return (
            self.media_root
            / "workspaces"
            / str(self.workspace_id)
            / "originals"
            / digest[:2]
            / digest
        )

    @property
    def factory(self) -> async_sessionmaker[AsyncSession]:
        factory: async_sessionmaker[AsyncSession] = self.app.state.session_factory
        return factory

    def put(self, content: bytes | AsyncIterator[bytes]) -> asyncio.Task[httpx.Response]:
        headers = {
            **self.headers,
            "Content-Type": "application/octet-stream",
            "Content-Length": str(len(CONTENT)),
        }
        task = asyncio.create_task(self.client.put(self.url, headers=headers, content=content))
        self.tasks.append(task)
        return task


class _Gate:
    """A body that sends half its bytes, then waits until the test lets it finish."""

    def __init__(self, content: bytes = CONTENT) -> None:
        self.content = content
        self.started = asyncio.Event()
        self.release = asyncio.Event()

    async def body(self) -> AsyncIterator[bytes]:
        half = len(self.content) // 2
        yield self.content[:half]
        self.started.set()
        await self.release.wait()
        yield self.content[half:]


@asynccontextmanager
async def _upload(tmp_path: Path, **overrides: Any) -> AsyncIterator[_Upload]:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("upload-streaming-locks-secret"),
            **overrides,
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "streaming-locks@example.test",
                        "password": "a long streaming locks password",
                        "workspace_name": "Streaming locks",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
                created = await client.post(
                    "/api/v1/media/uploads",
                    headers=headers,
                    json={
                        "client_upload_id": str(uuid.uuid7()),
                        "expected_sha256": hashlib.sha256(CONTENT).hexdigest(),
                        "expected_size": len(CONTENT),
                        "mime_type": "image/jpeg",
                    },
                )
                assert created.status_code == 201, created.text
                upload = _Upload(
                    app=app,
                    client=client,
                    headers=headers,
                    workspace_id=uuid.UUID(bootstrap.json()["workspace"]["id"]),
                    upload_id=uuid.UUID(created.json()["id"]),
                    media_root=tmp_path,
                )
                try:
                    yield upload
                finally:
                    # A failed assertion must not leave a request streaming: it would
                    # hold locks that block the teardown.
                    for gate in upload.gates:
                        gate.release.set()
                    await asyncio.gather(*upload.tasks, return_exceptions=True)
    finally:
        await _truncate()


async def _media_count(upload: _Upload) -> int:
    async with upload.factory() as session:
        return int(await session.scalar(select(func.count(MediaAsset.id))) or 0)


@pytest.mark.asyncio
async def test_streaming_holds_no_row_lock_and_no_open_transaction(tmp_path: Path) -> None:
    async with _upload(tmp_path) as upload:
        gate = upload.gate()
        request = upload.put(gate.body())
        await asyncio.wait_for(gate.started.wait(), timeout=5)
        async with upload.factory() as session:
            # NOWAIT raises at once if the streaming request still holds the row lock.
            await session.execute(
                select(UploadSession.id)
                .where(UploadSession.id == upload.upload_id)
                .with_for_update(nowait=True)
            )
            idle = await session.scalar(
                text(
                    "SELECT count(*) FROM pg_stat_activity "
                    "WHERE datname = current_database() AND pid <> pg_backend_pid() "
                    "AND state LIKE 'idle in transaction%'"
                )
            )
            assert idle == 0
            await session.rollback()
        gate.release.set()
        response = await request
        assert response.status_code == 200, response.text
        assert response.json()["status"] == "committed"


@pytest.mark.asyncio
@pytest.mark.parametrize("change", ["expired", "rejected"])
async def test_expiry_and_rejection_during_streaming_are_honoured_at_finalise(
    tmp_path: Path, change: str
) -> None:
    async with _upload(tmp_path) as upload:
        gate = upload.gate()
        request = upload.put(gate.body())
        await asyncio.wait_for(gate.started.wait(), timeout=5)
        values = {"status": change, "failure_reason": f"{change} while streaming"}
        async with upload.factory() as session:
            # A streaming request that still holds the row lock would block this update.
            await session.execute(text("SET LOCAL lock_timeout = '3s'"))
            await session.execute(
                update(UploadSession).where(UploadSession.id == upload.upload_id).values(**values)
            )
            await session.commit()
        gate.release.set()
        response = await request
        assert response.status_code == 409, response.text
        assert await _media_count(upload) == 0
        assert upload.staging_files() == []
        async with upload.factory() as session:
            row = await session.get(UploadSession, upload.upload_id)
            assert row is not None
            assert row.status != "committed"
            assert row.media_asset_id is None


@pytest.mark.asyncio
async def test_concurrent_retry_waits_then_replays_one_media_row(tmp_path: Path) -> None:
    async with _upload(tmp_path) as upload:
        gate = upload.gate()
        first = upload.put(gate.body())
        await asyncio.wait_for(gate.started.wait(), timeout=5)
        retry = upload.put(CONTENT)
        await asyncio.sleep(0.5)
        assert not retry.done()
        gate.release.set()
        first_response, retry_response = await asyncio.gather(first, retry)
        assert first_response.status_code == 200, first_response.text
        assert retry_response.status_code == 200, retry_response.text
        assert retry_response.json()["status"] == "committed"
        assert retry_response.json()["deduplicated"] is True
        assert retry_response.json()["media"]["id"] == first_response.json()["media"]["id"]
        assert await _media_count(upload) == 1


@pytest.mark.asyncio
async def test_retry_gives_up_with_a_stable_code_when_the_first_request_never_finishes(
    tmp_path: Path,
) -> None:
    async with _upload(tmp_path, upload_lock_wait_seconds=1) as upload:
        gate = upload.gate()
        first = upload.put(gate.body())
        await asyncio.wait_for(gate.started.wait(), timeout=5)
        retry = await asyncio.wait_for(upload.put(CONTENT), timeout=10)
        # 503, not 409: mobile clients retry a 503 and surface a 409 as a conflict.
        assert retry.status_code == 503, retry.text
        assert retry.json()["detail"]["code"] == "upload_in_progress"
        assert "Retry-After" in retry.headers
        gate.release.set()
        assert (await first).status_code == 200


@pytest.mark.asyncio
async def test_a_disconnect_mid_stream_leaves_the_upload_retryable_without_a_staging_file(
    tmp_path: Path,
) -> None:
    async with _upload(tmp_path) as upload:

        async def failing_body() -> AsyncIterator[bytes]:
            yield CONTENT[: len(CONTENT) // 2]
            raise RuntimeError("the client went away")

        with pytest.raises(RuntimeError, match="the client went away"):
            await upload.put(failing_body())
        assert upload.staging_files() == []
        async with upload.factory() as session:
            row = await session.get(UploadSession, upload.upload_id)
            assert row is not None
            assert row.status in {"pending", "uploading"}
        retried = await upload.put(CONTENT)
        assert retried.status_code == 200, retried.text
        assert retried.json()["status"] == "committed"
        assert await _media_count(upload) == 1


@pytest.mark.asyncio
async def test_staging_sweeper_skips_a_streaming_upload_until_its_lock_is_released(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    async with _upload(tmp_path) as upload:
        async with upload.factory() as session:
            await session.execute(
                update(UploadSession)
                .where(UploadSession.id == upload.upload_id)
                .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
            )
            await session.commit()
        upload.staging_path.parent.mkdir(parents=True, exist_ok=True)
        upload.staging_path.write_bytes(b"legacy partial")
        attempt = upload.staging_path.with_name(f"{upload.staging_path.stem}.abc123.part")
        attempt.write_bytes(b"attempt partial")

        async def sweep() -> dict[str, int]:
            async with upload.factory() as session, session.begin():
                return (
                    await expire_upload_staging(session, media_root=tmp_path, limit=10)
                ).as_dict()

        holder = create_async_engine(DATABASE_URL)
        try:
            async with holder.connect() as connection:
                await connection.execute(
                    text("SELECT pg_advisory_lock(hashtextextended(:key, 0))"),
                    {"key": f"pandary-upload:{upload.workspace_id}:{upload.upload_id}:0"},
                )
                skipped = await sweep()
                assert skipped["newly_expired"] == 0
                assert upload.staging_path.exists()
                assert attempt.exists()
                async with upload.factory() as session:
                    row = await session.get(UploadSession, upload.upload_id)
                    assert row is not None
                    assert row.status == "pending"
                await connection.execute(text("SELECT pg_advisory_unlock_all()"))
        finally:
            await holder.dispose()
        released = await sweep()
        assert released["newly_expired"] == 1
        assert upload.staging_files() == []
        async with upload.factory() as session:
            row = await session.get(UploadSession, upload.upload_id)
            assert row is not None
            assert row.status == "expired"


@pytest.mark.asyncio
async def test_clock_expiry_while_streaming_does_not_reject_the_upload(tmp_path: Path) -> None:
    async with _upload(tmp_path) as upload:
        gate = upload.gate()
        request = upload.put(gate.body())
        await asyncio.wait_for(gate.started.wait(), timeout=5)
        async with upload.factory() as session:
            await session.execute(
                update(UploadSession)
                .where(UploadSession.id == upload.upload_id)
                .values(expires_at=datetime.now(UTC) - timedelta(minutes=1))
            )
            await session.commit()
        gate.release.set()
        response = await request
        assert response.status_code == 200, response.text
        assert await _media_count(upload) == 1


async def _terminate_lock_connections(upload: _Upload) -> None:
    async with upload.factory() as session:
        await session.execute(
            text(
                "SELECT pg_terminate_backend(pid) FROM pg_locks "
                "WHERE locktype = 'advisory' AND granted AND pid <> pg_backend_pid()"
            )
        )
        for _ in range(100):
            remaining = await session.scalar(
                text(
                    "SELECT count(*) FROM pg_locks WHERE locktype = 'advisory' "
                    "AND granted AND pid <> pg_backend_pid()"
                )
            )
            if remaining == 0:
                return
            await asyncio.sleep(0.05)
    raise AssertionError("the lock connection was not terminated")


@pytest.mark.asyncio
@pytest.mark.parametrize("order", ["lost_request_first", "retry_first"])
async def test_a_lost_upload_lock_never_corrupts_the_committed_original(
    tmp_path: Path, order: str
) -> None:
    async with _upload(tmp_path) as upload:
        # The orphaned writer sends different bytes at the same offsets: if the attempts
        # shared a file or an inode, the committed original would be corrupted.
        gate = upload.gate(OTHER)
        lost = upload.put(gate.body())
        await asyncio.wait_for(gate.started.wait(), timeout=5)
        await _terminate_lock_connections(upload)
        # Two attempts now write at once, each to its own staging file.
        assert len(upload.staging_files()) == 1
        if order == "lost_request_first":
            gate.release.set()
            first = await lost
            assert first.status_code == 503, first.text
            assert first.json()["detail"]["code"] == "upload_lock_lost"
            assert await _media_count(upload) == 0
            retry = await upload.put(CONTENT)
            assert retry.status_code == 200, retry.text
        else:
            retry = await upload.put(CONTENT)
            assert retry.status_code == 200, retry.text
            gate.release.set()
            first = await lost
            assert first.status_code == 200, first.text
            assert first.json()["media"]["id"] == retry.json()["media"]["id"]
        assert upload.original_path.read_bytes() == CONTENT
        assert hashlib.sha256(upload.original_path.read_bytes()).hexdigest() == (
            hashlib.sha256(CONTENT).hexdigest()
        )
        assert await _media_count(upload) == 1
        assert upload.staging_files() == []


@pytest.mark.asyncio
async def test_an_orphaned_attempt_with_bad_bytes_cannot_reject_a_live_upload(
    tmp_path: Path,
) -> None:
    async with _upload(tmp_path) as upload:
        orphan_gate = upload.gate(OTHER)
        orphan = upload.put(orphan_gate.body())
        await asyncio.wait_for(orphan_gate.started.wait(), timeout=5)
        await _terminate_lock_connections(upload)
        live_gate = upload.gate()
        live = upload.put(live_gate.body())
        await asyncio.wait_for(live_gate.started.wait(), timeout=5)
        orphan_gate.release.set()
        orphan_response = await orphan
        assert orphan_response.status_code == 503, orphan_response.text
        async with upload.factory() as session:
            row = await session.get(UploadSession, upload.upload_id)
            assert row is not None
            assert row.status != "rejected"
        live_gate.release.set()
        live_response = await live
        assert live_response.status_code == 200, live_response.text
        assert upload.original_path.read_bytes() == CONTENT


@pytest.mark.asyncio
async def test_a_commit_removes_staging_files_left_by_dead_attempts(tmp_path: Path) -> None:
    async with _upload(tmp_path) as upload:
        upload.staging_path.parent.mkdir(parents=True, exist_ok=True)
        upload.staging_path.write_bytes(b"legacy")
        upload.staging_path.with_name(f"{upload.staging_path.stem}.dead01.part").write_bytes(b"x")
        response = await upload.put(CONTENT)
        assert response.status_code == 200, response.text
        assert upload.staging_files() == []


async def _hold_upload_lock(upload: _Upload) -> AsyncIterator[None]:
    assert DATABASE_URL is not None
    holder = create_async_engine(DATABASE_URL)
    try:
        async with holder.connect() as connection:
            await connection.execute(
                text("SELECT pg_advisory_lock(hashtextextended(:key, 0))"),
                {"key": f"pandary-upload:{upload.workspace_id}:{upload.upload_id}:0"},
            )
            yield
    finally:
        await holder.dispose()


@pytest.mark.asyncio
async def test_a_declared_length_above_the_limit_is_refused_before_waiting(
    tmp_path: Path,
) -> None:
    async with _upload(tmp_path) as upload:
        # Creating the session checks the limit too, so lower it afterwards.
        assert len(CONTENT) > 1024
        settings: Settings = upload.app.state.settings
        upload.app.state.settings = settings.model_copy(update={"maximum_upload_bytes": 1024})
        async for _ in _hold_upload_lock(upload):
            started = time.monotonic()
            response = await asyncio.wait_for(upload.put(CONTENT), timeout=5)
            assert response.status_code == 422, response.text
            assert response.json()["detail"] == "Uploaded body exceeds its manifest"
            assert time.monotonic() - started < 3


@pytest.mark.asyncio
async def test_a_client_that_leaves_during_the_lock_wait_ends_the_wait_and_holds_no_connection(
    tmp_path: Path,
) -> None:
    from pandary.db.locks import lock_engine_for

    async with _upload(tmp_path) as upload:
        cookie = "; ".join(f"{c.name}={c.value}" for c in upload.client.cookies.jar)
        scope = {
            "type": "http",
            "asgi": {"version": "3.0"},
            "http_version": "1.1",
            "method": "PUT",
            "scheme": "http",
            "path": upload.url,
            "raw_path": upload.url.encode(),
            "query_string": b"",
            "root_path": "",
            "headers": [
                (b"host", b"test"),
                (b"cookie", cookie.encode()),
                (b"x-csrf-token", upload.headers["X-CSRF-Token"].encode()),
                (b"content-type", b"application/octet-stream"),
                (b"content-length", str(len(CONTENT)).encode()),
            ],
            "client": ("127.0.0.1", 1),
            "server": ("test", 80),
            "state": {},
        }
        leave = asyncio.Event()
        sent_first = False

        async def receive() -> dict[str, Any]:
            nonlocal sent_first
            if not sent_first:
                sent_first = True
                return {"type": "http.request", "body": CONTENT[:100], "more_body": True}
            await leave.wait()
            return {"type": "http.disconnect"}

        async def send(message: dict[str, Any]) -> None:
            return None

        async for _ in _hold_upload_lock(upload):
            asyncio.get_running_loop().call_later(0.5, leave.set)
            started = time.monotonic()
            with suppress(Exception):
                await asyncio.wait_for(upload.app(scope, receive, send), timeout=10)  # type: ignore[arg-type]  # raw ASGI call
            assert time.monotonic() - started < 5
            assert lock_engine_for(upload.app.state.db_engine).pool.checkedout() == 0  # type: ignore[attr-defined]  # QueuePool API
