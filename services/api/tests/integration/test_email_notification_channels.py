"""Disposable PostgreSQL acceptance for email notification channels."""

from __future__ import annotations

import json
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
from pandary.db.models import NodeFieldValue, NotificationChannel, OutboxEvent
from pandary.domain.operations import enqueue_outbox
from pandary.main import create_app
from pandary.notifications.planner import plan_notifications
from pandary.outbox_dispatcher import dispatch_once
from pandary.worker import execute_outbox_delivery

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
EMAIL = "channels@example.test"
PASSWORD = "a long email channel password"

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(
                text(
                    "TRUNCATE TABLE authentication_throttles, spent_verifications, accounts CASCADE"
                )
            )
    finally:
        await engine.dispose()


def _mail_file(tmp_path: Path) -> Path:
    path = tmp_path / "mail.json"
    path.write_text(
        json.dumps(
            {
                "host": "smtp.example.test",
                "port": 2525,
                "security": "none",
                "from": "Pandary <pandary@example.test>",
            }
        ),
        encoding="utf-8",
    )
    return path


def _app(tmp_path: Path, *, mail: bool = True) -> Any:
    assert DATABASE_URL is not None
    values: dict[str, object] = {
        "environment": "test",
        "database_url": SecretStr(DATABASE_URL),
        "media_root": tmp_path,
        "secret_key": SecretStr("email-channel-integration-secret"),
    }
    if mail:
        values["mail_file"] = _mail_file(tmp_path)
    return create_app(Settings.model_validate(values))


class Mailbox:
    def __init__(self) -> None:
        self.sent: list[dict[str, str]] = []

    async def __call__(
        self,
        config: object,
        to: str,
        subject: str,
        text: str,
        *,
        message_id: str | None = None,
    ) -> None:
        self.sent.append(
            {
                "to": to,
                "subject": subject,
                "text": text,
                "message_id": message_id or "",
            }
        )


@asynccontextmanager
async def _running(tmp_path: Path, *, mail: bool = True):
    await _truncate()
    app = _app(tmp_path, mail=mail)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app, client=("198.51.100.40", 40_000))
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            bootstrap = await client.post(
                "/api/v1/auth/bootstrap",
                json={"email": EMAIL, "password": PASSWORD, "workspace_name": "Mail home"},
            )
            assert bootstrap.status_code == 201, bootstrap.text
            body = bootstrap.json()
            yield (
                app,
                client,
                {"X-CSRF-Token": body["csrf_token"]},
                uuid.UUID(body["workspace"]["id"]),
                uuid.UUID(body["account"]["id"]),
            )


async def _create_email_channel(
    client: httpx.AsyncClient, headers: dict[str, str], **overrides: object
) -> httpx.Response:
    body: dict[str, object] = {
        "kind": "email",
        "display_name": "My mail",
        "events": ["review"],
    }
    body.update(overrides)
    return await client.post("/api/v1/notification-channels", headers=headers, json=body)


@pytest.mark.asyncio
async def test_email_channel_options_limits_test_route_and_private_fields(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mailbox = Mailbox()
    monkeypatch.setattr("pandary.notifications.webhook.send_mail", mailbox)
    async with _running(tmp_path) as (app, client, headers, _, _):
        options = await client.get("/api/v1/notification-channels/options")
        assert options.status_code == 200
        assert options.json() == {"email_available": True, "email_address": EMAIL}

        created = await _create_email_channel(client, headers)
        assert created.status_code == 201, created.text
        body = created.json()
        channel_id = body["id"]
        assert body["kind"] == "email"
        assert body["format"] is None and body["endpoint"] is None
        assert body["credential_present"] is False

        second = await _create_email_channel(client, headers, display_name="Another")
        assert second.status_code == 409
        assert second.json()["detail"]["code"] == "email_channel_exists"

        refused = [
            await _create_email_channel(client, headers, format="json"),
            await _create_email_channel(client, headers, endpoint="https://example.test"),
            await _create_email_channel(client, headers, token="a-token"),
            await client.patch(
                f"/api/v1/notification-channels/{channel_id}",
                headers=headers,
                json={"expected_version": 1, "format": "json"},
            ),
            await client.patch(
                f"/api/v1/notification-channels/{channel_id}",
                headers=headers,
                json={"expected_version": 1, "endpoint": "https://example.test"},
            ),
            await client.patch(
                f"/api/v1/notification-channels/{channel_id}",
                headers=headers,
                json={"expected_version": 1, "token": "a-token"},
            ),
        ]
        assert [response.status_code for response in refused] == [422] * 6

        renamed = await client.patch(
            f"/api/v1/notification-channels/{channel_id}",
            headers=headers,
            json={"expected_version": 1, "display_name": "Renamed mail"},
        )
        assert renamed.status_code == 200, renamed.text
        assert renamed.json()["version"] == 2

        tested = await client.post(
            f"/api/v1/notification-channels/{channel_id}/test", headers=headers
        )
        assert tested.status_code == 200, tested.text
        assert tested.json()["success"] is True
        assert mailbox.sent[-1]["to"] == EMAIL

        # The form sends every field, and pausing has to work while the server has no mail.
        monkeypatch.setitem(vars(app.state.settings), "mail_config", None)
        paused = await client.patch(
            f"/api/v1/notification-channels/{channel_id}",
            headers=headers,
            json={"expected_version": 2, "display_name": "Renamed mail", "enabled": False},
        )
        assert paused.status_code == 200, paused.text
        assert paused.json()["enabled"] is False

        deleted = await client.delete(
            f"/api/v1/notification-channels/{channel_id}", headers=headers
        )
        assert deleted.status_code == 204


@pytest.mark.asyncio
async def test_email_channel_needs_mail(tmp_path: Path) -> None:
    async with _running(tmp_path, mail=False) as (_, client, headers, _, _):
        options = await client.get("/api/v1/notification-channels/options")
        assert options.json() == {"email_available": False, "email_address": EMAIL}
        refused = await _create_email_channel(client, headers)
        assert refused.status_code == 409
        assert refused.json()["detail"]["code"] == "mail_not_configured"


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
    app: Any, *, workspace_id: uuid.UUID, channel_id: uuid.UUID
) -> tuple[uuid.UUID, uuid.UUID]:
    async with app.state.session_factory() as session:
        event = enqueue_outbox(
            session,
            workspace_id=workspace_id,
            event_key=f"email-notification-test:{uuid.uuid7()}",
            topic="notification.send",
            aggregate_type="notification_channel",
            aggregate_id=channel_id,
            payload=_payload(channel_id),
        )
        await session.commit()
        event_id = event.id
    published: list[tuple[uuid.UUID, uuid.UUID]] = []

    async def capture(event_id: str, attempt_id: str) -> None:
        published.append((uuid.UUID(event_id), uuid.UUID(attempt_id)))

    assert await dispatch_once(app.state.session_factory, publisher=capture) == 1
    return event_id, published[-1][1]


async def _deliver(
    app: Any,
    event_id: uuid.UUID,
    attempt_id: uuid.UUID,
    *,
    runtime_settings: Settings | None = None,
) -> None:
    shared_client = httpx.AsyncClient(
        transport=httpx.MockTransport(lambda request: httpx.Response(500))
    )

    def factory(**kwargs: object) -> httpx.AsyncClient:
        return shared_client

    with patch("pandary.worker.outgoing_async_client", factory):
        await execute_outbox_delivery(
            app.state.session_factory,
            event_id=event_id,
            attempt_id=attempt_id,
            client=shared_client,
            runtime_settings=runtime_settings or app.state.settings,
        )


@pytest.mark.asyncio
async def test_email_delivery_goes_to_the_account_address_and_records_mail_off(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    mailbox = Mailbox()
    monkeypatch.setattr("pandary.notifications.webhook.send_mail", mailbox)
    async with _running(tmp_path) as (app, client, headers, workspace_id, _):
        created = await _create_email_channel(client, headers)
        assert created.status_code == 201, created.text
        channel_id = uuid.UUID(created.json()["id"])

        event_id, attempt_id = await _prepare_event(
            app, workspace_id=workspace_id, channel_id=channel_id
        )
        await _deliver(app, event_id, attempt_id)
        assert mailbox.sent[-1]["to"] == EMAIL
        assert mailbox.sent[-1]["subject"].startswith("Pandary: ")
        assert "/account?tab=notifications" in mailbox.sent[-1]["text"]
        assert str(event_id) in mailbox.sent[-1]["message_id"]
        async with app.state.session_factory() as session:
            channel = await session.get(NotificationChannel, channel_id)
            assert channel is not None and channel.last_success_at is not None
            assert (await session.get(OutboxEvent, event_id)).state == "completed"

        without_mail = Settings.model_validate(
            {
                "environment": "test",
                "database_url": SecretStr(DATABASE_URL),
                "media_root": tmp_path,
                "secret_key": SecretStr("email-channel-integration-secret"),
            }
        )
        next_event, next_attempt = await _prepare_event(
            app, workspace_id=workspace_id, channel_id=channel_id
        )
        await _deliver(app, next_event, next_attempt, runtime_settings=without_mail)
        async with app.state.session_factory() as session:
            channel = await session.get(NotificationChannel, channel_id)
            assert channel is not None
            assert channel.last_error == "Mail is not configured in Pandary."
            assert (await session.get(OutboxEvent, next_event)).state == "completed"


@pytest.mark.asyncio
async def test_the_planner_treats_an_email_channel_like_a_webhook(tmp_path: Path) -> None:
    async with _running(tmp_path) as (app, client, headers, workspace_id, _):
        created = await _create_email_channel(client, headers, events=["review"])
        assert created.status_code == 201, created.text
        channel_id = uuid.UUID(created.json()["id"])
        node = await client.post(
            "/api/v1/nodes",
            headers=headers,
            json={
                "id": str(uuid.uuid7()),
                "operation_id": str(uuid.uuid7()),
                "kind_key": "item",
                "provisional_name": "Shelf",
            },
        )
        assert node.status_code == 201, node.text
        async with app.state.session_factory() as session:
            session.add(
                NodeFieldValue(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=uuid.UUID(node.json()["id"]),
                    field_key="title",
                    value="Proposed title",
                    source_kind="model",
                    review_state="proposed",
                    is_current=True,
                    created_at=datetime.now(UTC),
                )
            )
            await session.commit()
        async with app.state.session_factory() as session, session.begin():
            assert (
                await plan_notifications(session, now=datetime.now(UTC) + timedelta(minutes=1)) == 1
            )
        async with app.state.session_factory() as session:
            [event] = list(
                await session.scalars(
                    select(OutboxEvent).where(OutboxEvent.topic == "notification.send")
                )
            )
            assert event.aggregate_id == channel_id
            assert event.payload["kind"] == "review"
