import asyncio
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AuditEvent,
    CatalogueDocument,
    IdempotencyRecord,
    Node,
    NodeKind,
    OutboxDeliveryAttempt,
    OutboxEvent,
    Workspace,
)
from pandary.main import create_app
from pandary.outbox import OutboxDeliveryError
from pandary.outbox_dispatcher import dispatch_once
from pandary.worker import execute_outbox_delivery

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


@asynccontextmanager
async def _runtime(
    tmp_path: Path,
) -> AsyncIterator[tuple[FastAPI, httpx.AsyncClient, dict[str, str]]]:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("outbox-recovery-test-secret"),
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": f"outbox-{uuid.uuid7()}@example.test",
                        "password": "a long outbox recovery password",
                        "workspace_name": "Reliable workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                yield (
                    app,
                    client,
                    {
                        "X-CSRF-Token": bootstrap.json()["csrf_token"],
                        "workspace_id": bootstrap.json()["workspace"]["id"],
                    },
                )
    finally:
        await _truncate()


async def _add_event(
    app: FastAPI,
    *,
    workspace_id: uuid.UUID,
    state: str = "pending",
    attempts: int = 0,
    topic: str = "catalogue.project",
    locked_until: datetime | None = None,
    node_id: uuid.UUID | None = None,
) -> OutboxEvent:
    resolved_node_id = node_id or uuid.uuid7()
    event = OutboxEvent(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        event_key=f"outbox-test:{uuid.uuid7()}",
        topic=topic,
        aggregate_type="node",
        aggregate_id=resolved_node_id,
        payload={"node_id": str(resolved_node_id), "source_version": 1},
        state=state,
        attempts=attempts,
        locked_until=locked_until,
        last_error_code="old_failure" if state == "dead_letter" else None,
        last_error="A prior delivery failed." if state == "dead_letter" else None,
    )
    async with app.state.session_factory() as session:
        session.add(event)
        await session.commit()
    return event


@pytest.mark.asyncio
async def test_manual_dead_letter_retry_is_idempotent_audited_and_preserves_history(
    tmp_path: Path,
) -> None:
    async with _runtime(tmp_path) as (app, client, identity):
        workspace_id = uuid.UUID(identity["workspace_id"])
        event = await _add_event(
            app,
            workspace_id=workspace_id,
            state="dead_letter",
            attempts=10,
            topic="processing.run",
        )
        old_attempt = OutboxDeliveryAttempt(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            outbox_event_id=event.id,
            retry_generation=0,
            attempt_number=10,
            state="failed",
            failure_code="invalid_work_item",
            failure_detail="The worker rejected an invalid or unsupported work item.",
            claimed_at=datetime.now(UTC),
            completed_at=datetime.now(UTC),
        )
        async with app.state.session_factory() as session:
            session.add(old_attempt)
            await session.commit()

        missing_key = await client.post(
            f"/api/v1/jobs/{event.id}/retry",
            headers={"X-CSRF-Token": identity["X-CSRF-Token"]},
        )
        assert missing_key.status_code == 400

        retry_key = str(uuid.uuid7())
        headers = {
            "X-CSRF-Token": identity["X-CSRF-Token"],
            "Idempotency-Key": retry_key,
        }
        first = await client.post(f"/api/v1/jobs/{event.id}/retry", headers=headers)
        replay = await client.post(f"/api/v1/jobs/{event.id}/retry", headers=headers)
        conflicting = await client.post(
            f"/api/v1/jobs/{event.id}/retry",
            headers={
                "X-CSRF-Token": identity["X-CSRF-Token"],
                "Idempotency-Key": str(uuid.uuid7()),
            },
        )

        assert first.status_code == replay.status_code == 200
        assert first.json() == replay.json()
        assert first.json()["record_type"] == "outbox_event"
        assert first.json()["kind"] == "processing.run"
        assert first.json()["state"] == "pending"
        assert first.json()["retry_generation"] == 1
        assert first.json()["delivery_attempts"] == 0
        assert conflicting.status_code == 409

        history = await client.get(f"/api/v1/jobs/{event.id}/attempts")
        assert history.status_code == 200
        assert history.json()["attempts"][0]["id"] == str(old_attempt.id)

        async with app.state.session_factory() as session:
            stored = await session.get(OutboxEvent, event.id)
            assert stored is not None
            assert stored.retry_generation == 1
            assert stored.attempts == 0
            assert stored.current_delivery_attempt_id is None
            assert (
                await session.scalar(
                    select(func.count(IdempotencyRecord.id)).where(
                        IdempotencyRecord.workspace_id == workspace_id,
                        IdempotencyRecord.scope_key == f"outbox-event:{event.id}:manual-retry",
                    )
                )
                == 1
            )
            audit = await session.scalar(
                select(AuditEvent).where(
                    AuditEvent.workspace_id == workspace_id,
                    AuditEvent.subject_type == "outbox_event",
                    AuditEvent.subject_id == event.id,
                    AuditEvent.action == "outbox_event.manual_retry",
                )
            )
            assert audit is not None
            assert audit.detail["prior_attempts"] == 10


@pytest.mark.asyncio
async def test_delivery_attempts_cover_success_redacted_failure_and_expired_lease(
    tmp_path: Path,
) -> None:
    async with _runtime(tmp_path) as (app, _, identity):
        workspace_id = uuid.UUID(identity["workspace_id"])
        published: list[tuple[str, str]] = []

        async def capture_publish(event_id: str, attempt_id: str) -> None:
            published.append((event_id, attempt_id))

        projected_node_id = uuid.uuid7()
        async with app.state.session_factory() as session:
            owner_id = await session.scalar(
                select(Workspace.owner_account_id).where(Workspace.id == workspace_id)
            )
            kind_id = await session.scalar(
                select(NodeKind.id).where(
                    NodeKind.workspace_id == workspace_id,
                    NodeKind.stable_key == "item",
                )
            )
            assert owner_id is not None and kind_id is not None
            session.add(
                Node(
                    id=projected_node_id,
                    workspace_id=workspace_id,
                    kind_id=kind_id,
                    created_by_account_id=owner_id,
                    provisional_name="Committed projection evidence",
                    record_state="ready",
                )
            )
            await session.commit()
        successful = await _add_event(
            app,
            workspace_id=workspace_id,
            node_id=projected_node_id,
        )
        assert await dispatch_once(app.state.session_factory, publisher=capture_publish) == 1
        assert published[0][0] == str(successful.id)
        successful_attempt_id = uuid.UUID(published[0][1])
        await execute_outbox_delivery(
            app.state.session_factory,
            event_id=successful.id,
            attempt_id=successful_attempt_id,
            client=app.state.external_http,
            runtime_settings=app.state.settings,
        )
        async with app.state.session_factory() as session:
            completed = await session.get(OutboxEvent, successful.id)
            attempt = await session.get(OutboxDeliveryAttempt, successful_attempt_id)
            assert completed is not None and completed.state == "completed"
            assert attempt is not None and attempt.state == "succeeded"
            document = await session.scalar(
                select(CatalogueDocument).where(
                    CatalogueDocument.workspace_id == workspace_id,
                    CatalogueDocument.node_id == projected_node_id,
                )
            )
            assert document is not None
            assert document.title == "Committed projection evidence"

        secret = "credential=must-never-appear"
        failed = await _add_event(
            app,
            workspace_id=workspace_id,
            topic=f"unsupported.{secret}",
        )
        published.clear()
        assert await dispatch_once(app.state.session_factory, publisher=capture_publish) == 1
        failed_attempt_id = uuid.UUID(published[0][1])
        with pytest.raises(OutboxDeliveryError, match="invalid_work_item"):
            await execute_outbox_delivery(
                app.state.session_factory,
                event_id=failed.id,
                attempt_id=failed_attempt_id,
                client=app.state.external_http,
                runtime_settings=app.state.settings,
            )
        async with app.state.session_factory() as session:
            retriable = await session.get(OutboxEvent, failed.id)
            attempt = await session.get(OutboxDeliveryAttempt, failed_attempt_id)
            assert retriable is not None and retriable.state == "retry_wait"
            assert retriable.last_error_code == "invalid_work_item"
            assert secret not in (retriable.last_error or "")
            assert attempt is not None and attempt.state == "failed"
            assert secret not in (attempt.failure_detail or "")
            retriable.available_at = datetime.now(UTC) + timedelta(hours=1)
            await session.commit()

        expired = await _add_event(
            app,
            workspace_id=workspace_id,
            state="published",
            attempts=1,
            locked_until=datetime.now(UTC) - timedelta(minutes=1),
        )
        expired_attempt = OutboxDeliveryAttempt(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            outbox_event_id=expired.id,
            retry_generation=0,
            attempt_number=1,
            state="running",
            claimed_at=datetime.now(UTC) - timedelta(minutes=10),
            started_at=datetime.now(UTC) - timedelta(minutes=9),
        )
        async with app.state.session_factory() as session:
            current = await session.get(OutboxEvent, expired.id, with_for_update=True)
            assert current is not None
            session.add(expired_attempt)
            current.current_delivery_attempt_id = expired_attempt.id
            await session.commit()

        published.clear()
        assert await dispatch_once(app.state.session_factory, publisher=capture_publish) == 1
        replacement_id = uuid.UUID(published[0][1])
        async with app.state.session_factory() as session:
            interrupted = await session.get(OutboxDeliveryAttempt, expired_attempt.id)
            replacement = await session.get(OutboxDeliveryAttempt, replacement_id)
            current = await session.get(OutboxEvent, expired.id)
            assert interrupted is not None and interrupted.state == "interrupted"
            assert interrupted.failure_code == "delivery_lease_expired"
            assert replacement is not None and replacement.state == "published"
            assert current is not None and current.current_delivery_attempt_id == replacement.id

        broker_failure = await _add_event(
            app,
            workspace_id=workspace_id,
            attempts=9,
        )

        async def reject_publish(_event_id: str, _attempt_id: str) -> None:
            raise RuntimeError(secret)

        assert await dispatch_once(app.state.session_factory, publisher=reject_publish) == 1
        async with app.state.session_factory() as session:
            dead_letter = await session.get(OutboxEvent, broker_failure.id)
            assert dead_letter is not None and dead_letter.state == "dead_letter"
            assert dead_letter.last_error_code == "broker_publish_failed"
            assert secret not in (dead_letter.last_error or "")
            broker_attempt = await session.get(
                OutboxDeliveryAttempt,
                dead_letter.current_delivery_attempt_id,
            )
            assert broker_attempt is not None and broker_attempt.state == "failed"
            assert secret not in (broker_attempt.failure_detail or "")


@pytest.mark.asyncio
async def test_worker_cancellation_is_recorded_as_an_interrupted_retry(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async with _runtime(tmp_path) as (app, _, identity):
        workspace_id = uuid.UUID(identity["workspace_id"])
        event = await _add_event(app, workspace_id=workspace_id)
        published: list[tuple[str, str]] = []

        async def capture_publish(event_id: str, attempt_id: str) -> None:
            published.append((event_id, attempt_id))

        assert await dispatch_once(app.state.session_factory, publisher=capture_publish) == 1
        attempt_id = uuid.UUID(published[0][1])
        entered = asyncio.Event()

        async def blocked_handler(
            _session: AsyncSession,
            _event: OutboxEvent,
            *,
            client: httpx.AsyncClient | None = None,
            runtime_settings: Settings | None = None,
            session_factory: async_sessionmaker[AsyncSession] | None = None,
        ) -> None:
            assert client is not None and runtime_settings is not None
            assert session_factory is not None
            entered.set()
            await asyncio.Event().wait()

        monkeypatch.setattr("pandary.worker._handle_event", blocked_handler)
        execution = asyncio.create_task(
            execute_outbox_delivery(
                app.state.session_factory,
                event_id=event.id,
                attempt_id=attempt_id,
                client=app.state.external_http,
                runtime_settings=app.state.settings,
            )
        )
        await asyncio.wait_for(entered.wait(), timeout=2)
        await execute_outbox_delivery(
            app.state.session_factory,
            event_id=event.id,
            attempt_id=attempt_id,
            client=app.state.external_http,
            runtime_settings=app.state.settings,
        )
        assert not execution.done()
        execution.cancel()
        with pytest.raises(asyncio.CancelledError):
            await execution

        async with app.state.session_factory() as session:
            retrying = await session.get(OutboxEvent, event.id)
            attempt = await session.get(OutboxDeliveryAttempt, attempt_id)
            assert retrying is not None and retrying.state == "retry_wait"
            assert retrying.last_error_code == "worker_interrupted"
            assert attempt is not None and attempt.state == "interrupted"
            assert attempt.failure_code == "worker_interrupted"
