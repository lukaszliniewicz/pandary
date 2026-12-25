"""Disposable PostgreSQL acceptance for notification delivery outcomes."""

from __future__ import annotations

import os
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from unittest.mock import patch

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    NotificationChannel,
    OutboxEvent,
    WorkspaceMember,
)
from pandary.domain.operations import enqueue_outbox
from pandary.main import create_app
from pandary.outbox import MAX_ATTEMPTS, OutboxDeliveryError
from pandary.outbox_dispatcher import dispatch_once
from pandary.worker import execute_outbox_delivery

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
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
async def _runtime(tmp_path: Path):
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("notification-delivery-secret"),
        outgoing_private_hosts="hooks.example.test",
    )
    app = create_app(settings)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            bootstrap = await client.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "delivery@example.test",
                    "password": "a long notification delivery password",
                    "workspace_name": "Delivery home",
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            body = bootstrap.json()
            headers = {"X-CSRF-Token": body["csrf_token"]}
            created = await client.post(
                "/api/v1/notification-channels",
                headers=headers,
                json={
                    "format": "json",
                    "display_name": "Delivery channel",
                    "endpoint": "https://hooks.example.test/pandary",
                    "token": "delivery-token",
                    "events": ["due", "review", "processing_failed", "print_failed"],
                },
            )
            assert created.status_code == 201, created.text
            yield (
                app,
                uuid.UUID(body["workspace"]["id"]),
                uuid.UUID(body["account"]["id"]),
                uuid.UUID(created.json()["id"]),
            )


def _payload(channel_id: uuid.UUID) -> dict[str, object]:
    return {
        "channel_id": str(channel_id),
        "kind": "due",
        "count": 1,
        "items": [
            {
                "record_id": str(uuid.uuid7()),
                "name": "Boiler",
                "reason": "service",
                "date": "2027-01-04",
            }
        ],
    }


async def _prepare_event(
    app: Any,
    *,
    workspace_id: uuid.UUID,
    channel_id: uuid.UUID,
    created_at: datetime | None = None,
    attempts: int = 0,
) -> tuple[uuid.UUID, uuid.UUID]:
    async with app.state.session_factory() as session:
        event = enqueue_outbox(
            session,
            workspace_id=workspace_id,
            event_key=f"notification-test:{uuid.uuid7()}",
            topic="notification.send",
            aggregate_type="notification_channel",
            aggregate_id=channel_id,
            payload=_payload(channel_id),
        )
        if created_at is not None:
            event.created_at = created_at
        event.attempts = attempts
        await session.commit()
        event_id = event.id
    published: list[tuple[uuid.UUID, uuid.UUID]] = []

    async def capture(event_id: str, attempt_id: str) -> None:
        published.append((uuid.UUID(event_id), uuid.UUID(attempt_id)))

    assert await dispatch_once(app.state.session_factory, publisher=capture) == 1
    return event_id, published[-1][1]


def _notification_client(
    requests: list[httpx.Request], *, status_code: int = 200
) -> httpx.AsyncClient:
    def handle(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(status_code, json={"ok": True})

    return httpx.AsyncClient(transport=httpx.MockTransport(handle))


async def _deliver(
    app: Any,
    event_id: uuid.UUID,
    attempt_id: uuid.UUID,
    requests: list[httpx.Request],
    *,
    status_code: int = 200,
) -> dict[str, object]:
    """Deliver through the notification client while the shared client stays unused."""

    notification_client = _notification_client(requests, status_code=status_code)

    def no_shared_traffic(request: httpx.Request) -> httpx.Response:
        raise AssertionError("The shared worker client must not carry notification traffic")

    shared_client = httpx.AsyncClient(transport=httpx.MockTransport(no_shared_traffic))
    recorded: dict[str, object] = {}

    def factory(**kwargs: object) -> httpx.AsyncClient:
        recorded.update(kwargs)
        return notification_client

    try:
        with patch("pandary.worker.outgoing_async_client", factory):
            await execute_outbox_delivery(
                app.state.session_factory,
                event_id=event_id,
                attempt_id=attempt_id,
                client=shared_client,
                runtime_settings=app.state.settings,
            )
    finally:
        await shared_client.aclose()
    return recorded


async def _channel(app: Any, channel_id: uuid.UUID) -> NotificationChannel:
    async with app.state.session_factory() as session:
        channel = await session.get(NotificationChannel, channel_id)
        assert channel is not None
        return channel


async def _event(app: Any, event_id: uuid.UUID) -> OutboxEvent:
    async with app.state.session_factory() as session:
        event = await session.get(OutboxEvent, event_id)
        assert event is not None
        return event


@pytest.mark.asyncio
async def test_successful_delivery_records_the_success(tmp_path: Path) -> None:
    async with _runtime(tmp_path) as (app, workspace_id, _, channel_id):
        event_id, attempt_id = await _prepare_event(
            app, workspace_id=workspace_id, channel_id=channel_id
        )
        requests: list[httpx.Request] = []
        recorded = await _deliver(app, event_id, attempt_id, requests)
        assert len(requests) == 1
        assert recorded["allowlist"] == app.state.settings.outgoing_private_allowlist
        assert (await _event(app, event_id)).state == "completed"
        channel = await _channel(app, channel_id)
        assert channel.last_success_at is not None
        assert channel.last_error is None


@pytest.mark.asyncio
async def test_transient_answer_leaves_the_event_for_retry(tmp_path: Path) -> None:
    async with _runtime(tmp_path) as (app, workspace_id, _, channel_id):
        event_id, attempt_id = await _prepare_event(
            app, workspace_id=workspace_id, channel_id=channel_id
        )
        requests: list[httpx.Request] = []
        with pytest.raises(OutboxDeliveryError, match="downstream_http_error"):
            await _deliver(app, event_id, attempt_id, requests, status_code=503)
        event = await _event(app, event_id)
        assert event.state == "retry_wait"
        assert event.last_error_code == "downstream_http_error"
        channel = await _channel(app, channel_id)
        assert channel.last_error is None
        assert channel.last_success_at is None


@pytest.mark.asyncio
async def test_final_refusal_is_recorded_and_completes(tmp_path: Path) -> None:
    async with _runtime(tmp_path) as (app, workspace_id, _, channel_id):
        event_id, attempt_id = await _prepare_event(
            app, workspace_id=workspace_id, channel_id=channel_id
        )
        requests: list[httpx.Request] = []
        await _deliver(app, event_id, attempt_id, requests, status_code=404)
        assert (await _event(app, event_id)).state == "completed"
        channel = await _channel(app, channel_id)
        assert channel.last_error == "The webhook refused the message with HTTP 404."
        assert "hooks.example.test" not in (channel.last_error or "")
        assert "delivery-token" not in (channel.last_error or "")


@pytest.mark.asyncio
async def test_exhausted_retries_record_an_error_on_the_channel(tmp_path: Path) -> None:
    async with _runtime(tmp_path) as (app, workspace_id, _, channel_id):
        event_id, attempt_id = await _prepare_event(
            app,
            workspace_id=workspace_id,
            channel_id=channel_id,
            attempts=MAX_ATTEMPTS - 1,
        )
        with pytest.raises(OutboxDeliveryError):
            await _deliver(app, event_id, attempt_id, [], status_code=503)
        assert (await _event(app, event_id)).state == "dead_letter"
        channel = await _channel(app, channel_id)
        assert channel.last_error == "Delivery failed after every attempt."
        assert channel.last_error_at is not None


@pytest.mark.asyncio
async def test_deleted_channel_and_old_message_send_nothing(tmp_path: Path) -> None:
    async with _runtime(tmp_path) as (app, workspace_id, _, channel_id):
        old_event, old_attempt = await _prepare_event(
            app,
            workspace_id=workspace_id,
            channel_id=channel_id,
            created_at=datetime.now(UTC) - timedelta(days=2),
        )
        requests: list[httpx.Request] = []
        await _deliver(app, old_event, old_attempt, requests)
        assert requests == []
        assert (await _event(app, old_event)).state == "completed"

        async with app.state.session_factory() as session:
            channel = await session.get(NotificationChannel, channel_id)
            assert channel is not None
            await session.delete(channel)
            await session.commit()
        deleted_event, deleted_attempt = await _prepare_event(
            app, workspace_id=workspace_id, channel_id=channel_id
        )
        await _deliver(app, deleted_event, deleted_attempt, requests)
        assert requests == []
        assert (await _event(app, deleted_event)).state == "completed"


@pytest.mark.asyncio
async def test_disabled_channel_and_removed_member_send_nothing(tmp_path: Path) -> None:
    async with _runtime(tmp_path) as (app, workspace_id, account_id, channel_id):
        async with app.state.session_factory() as session:
            channel = await session.get(NotificationChannel, channel_id)
            assert channel is not None
            channel.enabled = False
            await session.commit()
        disabled_event, disabled_attempt = await _prepare_event(
            app, workspace_id=workspace_id, channel_id=channel_id
        )
        requests: list[httpx.Request] = []
        await _deliver(app, disabled_event, disabled_attempt, requests)
        assert requests == []

        async with app.state.session_factory() as session:
            channel = await session.get(NotificationChannel, channel_id)
            assert channel is not None
            channel.enabled = True
            membership = await session.scalar(
                select(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == workspace_id,
                    WorkspaceMember.account_id == account_id,
                )
            )
            assert membership is not None
            membership.revoked_at = datetime.now(UTC)
            await session.commit()
        removed_event, removed_attempt = await _prepare_event(
            app, workspace_id=workspace_id, channel_id=channel_id
        )
        await _deliver(app, removed_event, removed_attempt, requests)
        assert requests == []
