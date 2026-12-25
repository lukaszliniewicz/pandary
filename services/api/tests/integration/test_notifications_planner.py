"""Disposable PostgreSQL acceptance for the notification planner."""

from __future__ import annotations

import os
import uuid
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AttributeDefinition,
    Node,
    NodeAttributeValue,
    NotificationChannel,
    OutboxEvent,
    PrintAttempt,
    PrintJob,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    Workspace,
    WorkspaceMember,
)
from pandary.domain.attributes import normalized_attribute_parts
from pandary.domain.projection import project_catalogue_node
from pandary.main import create_app
from pandary.notifications.planner import (
    PLANNER_ADVISORY_LOCK,
    initial_cursor,
    plan_notifications,
    plan_notifications_once,
)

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


def _app(tmp_path: Path) -> Any:
    assert DATABASE_URL is not None
    return create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("notification-planner-secret"),
        )
    )


async def _bootstrap(
    client: httpx.AsyncClient,
) -> tuple[dict[str, str], uuid.UUID, uuid.UUID]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "planner@example.test",
            "password": "a long notification planner password",
            "workspace_name": "Planner home",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return (
        {"X-CSRF-Token": body["csrf_token"]},
        uuid.UUID(body["workspace"]["id"]),
        uuid.UUID(body["account"]["id"]),
    )


async def _create_node(client: httpx.AsyncClient, headers: dict[str, str], name: str) -> uuid.UUID:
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
    return uuid.UUID(response.json()["id"])


async def _create_channel(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    events: list[str],
    send_hour: int = 0,
    time_zone: str = "UTC",
    display_name: str = "My channel",
) -> uuid.UUID:
    response = await client.post(
        "/api/v1/notification-channels",
        headers=headers,
        json={
            "format": "json",
            "display_name": display_name,
            "endpoint": "https://hooks.example.test/pandary",
            "events": events,
            "send_hour": send_hour,
            "time_zone": time_zone,
        },
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["id"])


async def _set_due_value(
    app: Any,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    stable_key: str,
    value: object,
    unit: str | None = None,
) -> None:
    async with app.state.session_factory() as session:
        definition = await session.scalar(
            select(AttributeDefinition)
            .where(
                AttributeDefinition.workspace_id == workspace_id,
                AttributeDefinition.stable_key == stable_key,
                AttributeDefinition.retired_at.is_(None),
            )
            .order_by(AttributeDefinition.revision.desc())
        )
        assert definition is not None
        normalized_text, numeric_value, boolean_value, date_value = normalized_attribute_parts(
            value
        )
        session.add(
            NodeAttributeValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=node_id,
                attribute_definition_id=definition.id,
                value=value,
                normalized_text=normalized_text,
                numeric_value=numeric_value,
                boolean_value=boolean_value,
                date_value=date_value,
                unit=unit,
                source_kind="user",
                review_state="accepted",
                is_current=True,
            )
        )
        node = await session.get(Node, node_id)
        assert node is not None
        node.version += 1
        await session.flush()
        await project_catalogue_node(
            session,
            workspace_id=workspace_id,
            node_id=node_id,
            source_version=node.version,
        )
        await session.commit()


async def _failed_run(
    app: Any,
    *,
    workspace_id: uuid.UUID,
    account_id: uuid.UUID,
    completed_at: datetime,
    failure_code: str = "document_stage_failed",
    target_node_id: uuid.UUID | None = None,
) -> uuid.UUID:
    async with app.state.session_factory() as session:
        profile = ProcessingProfile(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            stable_key=f"planner-{uuid.uuid7()}",
            display_name="Planner profile",
        )
        session.add(profile)
        await session.flush()
        revision = ProcessingProfileRevision(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            profile_id=profile.id,
            revision=1,
            execution_policy="adaptive",
            lifecycle_state="active",
            resource_policy={},
        )
        session.add(revision)
        await session.flush()
        run = ProcessingRun(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            profile_revision_id=revision.id,
            requested_by_account_id=account_id,
            idempotency_key=f"planner-run-{uuid.uuid7()}",
            state="failed_permanent",
            priority=10,
            input_manifest=(
                {"target_node_id": str(target_node_id)} if target_node_id is not None else {}
            ),
            completed_at=completed_at,
            failure_code=failure_code,
        )
        session.add(run)
        await session.commit()
        return run.id


async def _failed_print(
    app: Any,
    *,
    workspace_id: uuid.UUID,
    account_id: uuid.UUID,
    finished_at: datetime,
    job_state: str = "needs_attention",
    error_code: str = "transport_error",
) -> uuid.UUID:
    async with app.state.session_factory() as session:
        job = PrintJob(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            created_by_account_id=account_id,
            client_operation_id=uuid.uuid7(),
            kind="label",
            state=job_state,
            document_snapshot={"name": "Wrench label"},
            content_sha256="0" * 64,
        )
        session.add(job)
        await session.flush()
        session.add(
            PrintAttempt(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                job_id=job.id,
                sequence=1,
                state="failed",
                driver_key="niimbot",
                driver_version="1",
                finished_at=finished_at,
                error_code=error_code,
            )
        )
        await session.commit()
        return job.id


async def _review_item(
    app: Any,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    created_at: datetime | None = None,
) -> None:
    from pandary.db.models import NodeFieldValue

    async with app.state.session_factory() as session:
        session.add(
            NodeFieldValue(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                node_id=node_id,
                field_key="title",
                value="Proposed title",
                source_kind="model",
                review_state="proposed",
                is_current=True,
                created_at=created_at or datetime.now(UTC),
            )
        )
        await session.commit()


async def _plan(app: Any, now: datetime) -> int:
    async with app.state.session_factory() as session, session.begin():
        return await plan_notifications(session, now=now)


async def _events(app: Any) -> list[OutboxEvent]:
    async with app.state.session_factory() as session:
        return list(
            await session.scalars(
                select(OutboxEvent)
                .where(OutboxEvent.topic == "notification.send")
                .order_by(OutboxEvent.created_at, OutboxEvent.id)
            )
        )


async def _channel(app: Any, channel_id: uuid.UUID) -> NotificationChannel:
    async with app.state.session_factory() as session:
        channel = await session.get(NotificationChannel, channel_id)
        assert channel is not None
        return channel


@asynccontextmanager
async def _workspace(tmp_path: Path):
    await _truncate()
    app = _app(tmp_path)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers, workspace_id, account_id = await _bootstrap(client)
            yield app, client, headers, workspace_id, account_id


@pytest.mark.asyncio
async def test_new_channel_ignores_old_items_but_announces_due_entries(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, account_id):
        node_id = await _create_node(client, headers, "Boiler")
        await _set_due_value(
            app,
            workspace_id=workspace_id,
            node_id=node_id,
            stable_key="best_before",
            value=(datetime.now(UTC).date() + timedelta(days=1)).isoformat(),
        )
        await _review_item(app, workspace_id=workspace_id, node_id=node_id)
        await _failed_run(
            app,
            workspace_id=workspace_id,
            account_id=account_id,
            completed_at=datetime.now(UTC) - timedelta(days=1),
        )
        channel_id = await _create_channel(
            client,
            headers,
            events=["due", "review", "processing_failed", "print_failed"],
        )

        assert await _plan(app, datetime.now(UTC) + timedelta(minutes=1)) == 1
        [event] = await _events(app)
        assert event.aggregate_id == channel_id
        assert event.payload["kind"] == "due"
        assert event.payload["count"] == 1
        assert event.payload["items"][0]["name"] == "Boiler"
        assert event.payload["items"][0]["reason"] == "expiry"
        cursor = (await _channel(app, channel_id)).cursor
        assert cursor["review"]["count"] == 1
        assert cursor["due"]["announced"]


@pytest.mark.asyncio
async def test_second_pass_queues_nothing_new(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _):
        node_id = await _create_node(client, headers, "Boiler")
        await _set_due_value(
            app,
            workspace_id=workspace_id,
            node_id=node_id,
            stable_key="warranty_until",
            value=(datetime.now(UTC).date() + timedelta(days=3)).isoformat(),
        )
        await _create_channel(client, headers, events=["due", "review"])
        now = datetime.now(UTC) + timedelta(minutes=1)
        assert await _plan(app, now) == 1
        assert await _plan(app, now + timedelta(minutes=1)) == 0
        assert len(await _events(app)) == 1


@pytest.mark.asyncio
async def test_review_message_is_gathered_within_the_hour(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _):
        first_node = await _create_node(client, headers, "Shelf")
        second_node = await _create_node(client, headers, "Drawer")
        await _create_channel(client, headers, events=["review"])
        now = datetime.now(UTC) + timedelta(minutes=1)
        await _review_item(app, workspace_id=workspace_id, node_id=first_node)
        assert await _plan(app, now) == 1
        await _review_item(app, workspace_id=workspace_id, node_id=second_node)
        assert await _plan(app, now + timedelta(minutes=10)) == 0
        assert await _plan(app, now + timedelta(minutes=61)) == 1
        events = await _events(app)
        assert [event.payload["count"] for event in events] == [1, 2]


@pytest.mark.asyncio
async def test_two_channels_of_one_workspace_apply_their_own_choices(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, account_id):
        calls = 0
        original = __import__(
            "pandary.notifications.planner", fromlist=["_pending_affected_record_count"]
        )._pending_affected_record_count

        async def counted(*args: object, **kwargs: object) -> int:
            nonlocal calls
            calls += 1
            return await original(*args, **kwargs)

        monkeypatch.setattr("pandary.notifications.planner._pending_affected_record_count", counted)
        first = await _create_channel(client, headers, events=["review"], display_name="One")
        second = await _create_channel(
            client, headers, events=["processing_failed"], display_name="Two"
        )
        node_id = await _create_node(client, headers, "Shelf")
        await _review_item(app, workspace_id=workspace_id, node_id=node_id)
        await _failed_run(
            app,
            workspace_id=workspace_id,
            account_id=account_id,
            completed_at=datetime.now(UTC),
        )
        assert await _plan(app, datetime.now(UTC) + timedelta(minutes=1)) == 2
        events = await _events(app)
        assert {(event.aggregate_id, event.payload["kind"]) for event in events} == {
            (first, "review"),
            (second, "processing_failed"),
        }
        assert calls == 1


@pytest.mark.asyncio
async def test_removed_member_and_disabled_account_get_nothing(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, account_id):
        node_id = await _create_node(client, headers, "Shelf")
        await _review_item(app, workspace_id=workspace_id, node_id=node_id)
        channel_id = await _create_channel(client, headers, events=["review"])
        async with app.state.session_factory() as session:
            membership = await session.scalar(
                select(WorkspaceMember).where(
                    WorkspaceMember.workspace_id == workspace_id,
                    WorkspaceMember.account_id == account_id,
                )
            )
            assert membership is not None
            membership.revoked_at = datetime.now(UTC)
            await session.commit()
        assert await _plan(app, datetime.now(UTC) + timedelta(minutes=1)) == 0
        assert await _events(app) == []
        assert (await _channel(app, channel_id)).cursor["review"]["last_message_at"] is None


@pytest.mark.asyncio
async def test_two_planners_do_not_plan_twice(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _):
        node_id = await _create_node(client, headers, "Boiler")
        await _set_due_value(
            app,
            workspace_id=workspace_id,
            node_id=node_id,
            stable_key="best_before",
            value=(datetime.now(UTC).date() + timedelta(days=1)).isoformat(),
        )
        await _create_channel(client, headers, events=["due"])
        now = datetime.now(UTC) + timedelta(minutes=1)
        async with app.state.session_factory() as holder, holder.begin():
            await holder.execute(
                text("SELECT pg_advisory_xact_lock(:key)"),
                {"key": PLANNER_ADVISORY_LOCK},
            )
            assert await plan_notifications_once(app.state.session_factory, now=now) == 0
        assert await plan_notifications_once(app.state.session_factory, now=now) == 1
        assert await plan_notifications_once(app.state.session_factory, now=now) == 0


@pytest.mark.asyncio
async def test_monday_repeats_overdue_entries(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _):
        node_id = await _create_node(client, headers, "Milk")
        await _set_due_value(
            app,
            workspace_id=workspace_id,
            node_id=node_id,
            stable_key="best_before",
            value="2026-12-20",
        )
        await _create_channel(client, headers, events=["due"])
        monday = datetime(2026, 12, 21, 9, 0, tzinfo=UTC)
        assert await _plan(app, monday) == 1
        assert await _plan(app, monday + timedelta(days=1)) == 0
        assert await _plan(app, monday + timedelta(days=7)) == 1
        events = await _events(app)
        assert [event.payload["count"] for event in events] == [1, 1]
        assert events[1].payload["items"][0]["name"] == "Milk"


@pytest.mark.asyncio
async def test_due_check_runs_once_a_day_and_forgets_gone_entries(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _):
        node_id = await _create_node(client, headers, "Lamp")
        await _set_due_value(
            app,
            workspace_id=workspace_id,
            node_id=node_id,
            stable_key="warranty_until",
            value="2026-12-26",
        )
        channel_id = await _create_channel(client, headers, events=["due"])
        morning = datetime(2026, 12, 23, 9, 0, tzinfo=UTC)
        assert await _plan(app, morning) == 1
        assert await _plan(app, morning + timedelta(hours=2)) == 0
        async with app.state.session_factory() as session:
            value = await session.scalar(
                select(NodeAttributeValue).where(
                    NodeAttributeValue.workspace_id == workspace_id,
                    NodeAttributeValue.node_id == node_id,
                    NodeAttributeValue.is_current,
                )
            )
            assert value is not None
            value.is_current = False
            await session.commit()
        assert await _plan(app, morning + timedelta(days=1)) == 0
        cursor = (await _channel(app, channel_id)).cursor
        assert cursor["due"]["announced"] == []
        assert cursor["due"]["last_check_date"] == "2026-12-24"


@pytest.mark.asyncio
async def test_print_failure_is_skipped_while_queued(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, account_id):
        await _create_channel(client, headers, events=["print_failed"])
        now = datetime.now(UTC) + timedelta(minutes=1)
        job_id = await _failed_print(
            app,
            workspace_id=workspace_id,
            account_id=account_id,
            finished_at=now,
            job_state="queued",
        )
        assert await _plan(app, now + timedelta(minutes=1)) == 0
        async with app.state.session_factory() as session:
            job = await session.get(PrintJob, job_id)
            assert job is not None
            job.state = "needs_attention"
            await session.commit()
        assert await _plan(app, now + timedelta(minutes=2)) == 1
        [event] = await _events(app)
        assert event.payload["kind"] == "print_failed"
        assert event.payload["items"][0]["name"] == "Wrench label"


async def _set_cursor(app: Any, channel_id: uuid.UUID, cursor: dict[str, object]) -> None:
    async with app.state.session_factory() as session:
        channel = await session.get(NotificationChannel, channel_id)
        assert channel is not None
        channel.cursor = cursor
        await session.commit()


async def _second_workspace_channel(
    app: Any,
    *,
    account_id: uuid.UUID,
    events: list[str],
    now: datetime,
) -> tuple[uuid.UUID, uuid.UUID]:
    async with app.state.session_factory() as session:
        workspace = Workspace(
            id=uuid.uuid7(),
            owner_account_id=account_id,
            name="Second home",
            slug=f"second-{uuid.uuid7().hex[:10]}",
        )
        session.add(workspace)
        await session.flush()
        session.add(
            WorkspaceMember(
                id=uuid.uuid7(),
                workspace_id=workspace.id,
                account_id=account_id,
                role="owner",
            )
        )
        channel = NotificationChannel(
            id=uuid.uuid7(),
            workspace_id=workspace.id,
            account_id=account_id,
            kind="webhook",
            format="json",
            display_name="Second channel",
            endpoint="https://hooks.example.test/second",
            events=events,
            enabled=True,
            send_hour=0,
            time_zone="UTC",
            version=1,
            cursor=initial_cursor(review_count=0, now=now),
        )
        session.add(channel)
        await session.commit()
        return workspace.id, channel.id


@pytest.mark.asyncio
async def test_reactivating_events_does_not_replay_the_pause(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, account_id):
        now = datetime.now(UTC)
        node_id = await _create_node(client, headers, "Boiler")
        await _set_due_value(
            app,
            workspace_id=workspace_id,
            node_id=node_id,
            stable_key="warranty_until",
            value=(now.date() + timedelta(days=3)).isoformat(),
        )
        channel_id = await _create_channel(
            client, headers, events=["due", "review", "print_failed"]
        )
        await _review_item(app, workspace_id=workspace_id, node_id=node_id)
        assert await _plan(app, now) == 2

        disabled = await client.patch(
            f"/api/v1/notification-channels/{channel_id}",
            headers=headers,
            json={"expected_version": 1, "enabled": False},
        )
        assert disabled.status_code == 200, disabled.text
        assert disabled.json()["version"] == 2

        await _failed_print(
            app,
            workspace_id=workspace_id,
            account_id=account_id,
            finished_at=datetime.now(UTC),
        )
        second_node = await _create_node(client, headers, "Drawer")
        await _review_item(app, workspace_id=workspace_id, node_id=second_node)
        assert await _plan(app, now + timedelta(minutes=10)) == 0

        enabled = await client.patch(
            f"/api/v1/notification-channels/{channel_id}",
            headers=headers,
            json={"expected_version": 2, "enabled": True},
        )
        assert enabled.status_code == 200, enabled.text
        assert enabled.json()["version"] == 3
        assert await _plan(app, now + timedelta(hours=2)) == 0


@pytest.mark.asyncio
async def test_one_failing_workspace_does_not_stop_the_next(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pandary.notifications.planner as planner_module

    async with _workspace(tmp_path) as (app, client, headers, first_workspace_id, account_id):
        anchor = datetime.now(UTC)
        await _create_channel(client, headers, events=["processing_failed"])
        second_workspace_id, second_channel_id = await _second_workspace_channel(
            app, account_id=account_id, events=["processing_failed"], now=anchor
        )
        await _failed_run(
            app,
            workspace_id=second_workspace_id,
            account_id=account_id,
            completed_at=anchor + timedelta(seconds=10),
        )
        original = planner_module._workspace_facts

        async def failing(
            session: AsyncSession,
            *,
            workspace_id: uuid.UUID,
            channels: list[NotificationChannel],
            now: datetime,
        ) -> Any:
            if workspace_id == first_workspace_id:
                raise RuntimeError("workspace fixture failure")
            return await original(session, workspace_id=workspace_id, channels=channels, now=now)

        monkeypatch.setattr(planner_module, "_workspace_facts", failing)
        assert await _plan(app, anchor + timedelta(minutes=1)) == 1
        [event] = await _events(app)
        assert event.workspace_id == second_workspace_id
        async with app.state.session_factory() as session:
            second = await session.get(NotificationChannel, second_channel_id)
            assert second is not None
            assert second.cursor["failed_runs"]["position_id"] != str(uuid.UUID(int=0))


@pytest.mark.asyncio
async def test_a_young_failure_waits_so_a_late_commit_is_not_lost(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, account_id):
        channel_id = await _create_channel(client, headers, events=["processing_failed"])
        anchor = datetime.now(UTC)
        channel = await _channel(app, channel_id)
        await _set_cursor(
            app,
            channel_id,
            {
                **channel.cursor,
                "failed_runs": {
                    "position_at": anchor.isoformat(),
                    "position_id": str(uuid.UUID(int=0)),
                },
            },
        )
        first = await _failed_run(
            app,
            workspace_id=workspace_id,
            account_id=account_id,
            completed_at=anchor + timedelta(seconds=10),
        )
        assert await _plan(app, anchor + timedelta(seconds=15)) == 0
        late = await _failed_run(
            app,
            workspace_id=workspace_id,
            account_id=account_id,
            completed_at=anchor + timedelta(seconds=5),
        )
        assert await _plan(app, anchor + timedelta(seconds=40)) == 1
        [event] = await _events(app)
        assert {item["record_id"] for item in event.payload["items"]} == {
            str(first),
            str(late),
        }


@pytest.mark.asyncio
async def test_due_message_can_be_queued_again_on_the_same_day(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _):
        today = datetime.now(UTC).date()
        first_node = await _create_node(client, headers, "Boiler")
        await _set_due_value(
            app,
            workspace_id=workspace_id,
            node_id=first_node,
            stable_key="warranty_until",
            value=(today + timedelta(days=2)).isoformat(),
        )
        channel_id = await _create_channel(client, headers, events=["due"])
        now = datetime.now(UTC)
        assert await _plan(app, now) == 1

        channel = await _channel(app, channel_id)
        await _set_cursor(
            app,
            channel_id,
            {**channel.cursor, "due": {**channel.cursor["due"], "last_check_date": None}},
        )
        second_node = await _create_node(client, headers, "Lamp")
        await _set_due_value(
            app,
            workspace_id=workspace_id,
            node_id=second_node,
            stable_key="warranty_until",
            value=(today + timedelta(days=3)).isoformat(),
        )
        assert await _plan(app, now + timedelta(minutes=1)) == 1
        assert len(await _events(app)) == 2


@pytest.mark.asyncio
async def test_a_failed_run_retried_under_the_same_id_is_announced_again(
    tmp_path: Path,
) -> None:
    async with _workspace(tmp_path) as (app, client, headers, workspace_id, account_id):
        await _create_channel(client, headers, events=["processing_failed"])
        anchor = datetime.now(UTC)
        run_id = await _failed_run(
            app,
            workspace_id=workspace_id,
            account_id=account_id,
            completed_at=anchor + timedelta(seconds=10),
        )
        first_pass = anchor + timedelta(minutes=1)
        assert await _plan(app, first_pass) == 1
        async with app.state.session_factory() as session:
            run = await session.get(ProcessingRun, run_id)
            assert run is not None
            run.state = "running"
            run.completed_at = None
            run.updated_at = first_pass + timedelta(minutes=1)
            await session.commit()
        async with app.state.session_factory() as session:
            run = await session.get(ProcessingRun, run_id)
            assert run is not None
            run.state = "failed_permanent"
            run.completed_at = first_pass + timedelta(minutes=2)
            await session.commit()
        assert await _plan(app, first_pass + timedelta(minutes=3)) == 1
        assert len(await _events(app)) == 2


@pytest.mark.asyncio
async def test_one_failing_channel_does_not_stop_another(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import pandary.notifications.planner as planner_module

    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _):
        node_id = await _create_node(client, headers, "Boiler")
        await _set_due_value(
            app,
            workspace_id=workspace_id,
            node_id=node_id,
            stable_key="warranty_until",
            value=(datetime.now(UTC).date() + timedelta(days=2)).isoformat(),
        )
        first = await _create_channel(client, headers, events=["due"], display_name="One")
        second = await _create_channel(client, headers, events=["due"], display_name="Two")
        original = planner_module._plan_due

        async def failing(
            session: AsyncSession,
            channel: NotificationChannel,
            facts: Any,
            cursor: dict[str, object],
            *,
            now: datetime,
        ) -> int:
            if channel.id == first:
                raise RuntimeError("channel fixture failure")
            return await original(session, channel, facts, cursor, now=now)

        monkeypatch.setattr(planner_module, "_plan_due", failing)
        assert await _plan(app, datetime.now(UTC)) == 1
        [event] = await _events(app)
        assert event.aggregate_id == second


@pytest.mark.asyncio
async def test_a_locked_channel_is_skipped_without_waiting(tmp_path: Path) -> None:
    import asyncio

    async with _workspace(tmp_path) as (app, client, headers, workspace_id, _):
        node_id = await _create_node(client, headers, "Boiler")
        await _set_due_value(
            app,
            workspace_id=workspace_id,
            node_id=node_id,
            stable_key="warranty_until",
            value=(datetime.now(UTC).date() + timedelta(days=2)).isoformat(),
        )
        locked_channel = await _create_channel(
            client, headers, events=["due"], display_name="Locked"
        )
        free_channel = await _create_channel(client, headers, events=["due"], display_name="Free")
        async with app.state.session_factory() as holder, holder.begin():
            locked = await holder.scalar(
                select(NotificationChannel)
                .where(NotificationChannel.id == locked_channel)
                .with_for_update()
            )
            assert locked is not None
            planned = await asyncio.wait_for(_plan(app, datetime.now(UTC)), timeout=5)
        assert planned == 1
        [event] = await _events(app)
        assert event.aggregate_id == free_channel


@pytest.mark.asyncio
async def test_a_long_expired_history_does_not_hide_a_new_due_entry(tmp_path: Path) -> None:
    from pandary.db.models import CatalogueDocument, NodeKind

    async with _workspace(tmp_path) as (app, client, headers, workspace_id, account_id):
        now = datetime.now(UTC)
        today = now.date()
        newest_node_id = uuid.uuid7()
        async with app.state.session_factory() as session:
            kind_id = await session.scalar(
                select(NodeKind.id).where(
                    NodeKind.workspace_id == workspace_id,
                    NodeKind.stable_key == "item",
                )
            )
            definition = await session.scalar(
                select(AttributeDefinition)
                .where(
                    AttributeDefinition.workspace_id == workspace_id,
                    AttributeDefinition.stable_key == "best_before",
                    AttributeDefinition.retired_at.is_(None),
                )
                .order_by(AttributeDefinition.revision.desc())
            )
            assert kind_id is not None and definition is not None
            for index in range(201):
                node_id = uuid.uuid7()
                expired = today - timedelta(days=365 + index)
                session.add(
                    Node(
                        id=node_id,
                        workspace_id=workspace_id,
                        kind_id=kind_id,
                        created_by_account_id=account_id,
                        provisional_name=f"Expired {index}",
                        record_state="ready",
                    )
                )
                session.add(
                    CatalogueDocument(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=node_id,
                        source_version=1,
                        kind_key="item",
                        title=f"Expired {index}",
                        review_state="accepted",
                    )
                )
                session.add(
                    NodeAttributeValue(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=node_id,
                        attribute_definition_id=definition.id,
                        value=expired.isoformat(),
                        date_value=expired,
                        source_kind="user",
                        review_state="accepted",
                        is_current=True,
                    )
                )
            session.add(
                Node(
                    id=newest_node_id,
                    workspace_id=workspace_id,
                    kind_id=kind_id,
                    created_by_account_id=account_id,
                    provisional_name="Fresh lamp",
                    record_state="ready",
                )
            )
            session.add(
                CatalogueDocument(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=newest_node_id,
                    source_version=1,
                    kind_key="item",
                    title="Fresh lamp",
                    review_state="accepted",
                )
            )
            session.add(
                NodeAttributeValue(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=newest_node_id,
                    attribute_definition_id=definition.id,
                    value=(today + timedelta(days=1)).isoformat(),
                    date_value=today + timedelta(days=1),
                    source_kind="user",
                    review_state="accepted",
                    is_current=True,
                )
            )
            await session.commit()
        channel_id = await _create_channel(client, headers, events=["due"])
        assert await _plan(app, now) == 1
        cursor = (await _channel(app, channel_id)).cursor
        assert (
            f"{newest_node_id}:expiry:{(today + timedelta(days=1)).isoformat()}"
            in cursor["due"]["announced"]
        )


@pytest.mark.asyncio
async def test_running_low_is_announced_once_until_there_is_enough_again(tmp_path: Path) -> None:
    async with _workspace(tmp_path) as (app, client, headers, _workspace_id, _):
        tape = str(await _create_node(client, headers, "Tape"))
        glue = str(await _create_node(client, headers, "Glue"))

        async def run(*commands: dict[str, object]) -> None:
            response = await client.post(
                "/api/v1/catalogue/commands",
                headers=headers,
                json={"operation_id": str(uuid.uuid7()), "commands": list(commands)},
            )
            assert response.status_code == 200, response.text

        await run(
            {"op": "set_property", "node": tape, "key": "minimum_quantity", "value": 3},
            {"op": "set_property", "node": glue, "key": "to_buy", "value": 2},
        )
        await _create_channel(client, headers, events=["low_stock"])
        await _create_channel(client, headers, events=["due"], display_name="Dates only")
        day = datetime.now(UTC) + timedelta(minutes=1)
        assert await _plan(app, day) == 1
        [event] = await _events(app)
        assert (event.payload["kind"], event.payload["count"]) == ("low_stock", 1)
        assert event.payload["items"] == [
            {
                "record_id": tape,
                "name": "Tape",
                "reason": "low_stock",
                "quantity": 1,
                "minimum": 3,
            }
        ]

        assert await _plan(app, day + timedelta(days=1)) == 0
        await run({"op": "change_quantity", "node": tape, "by": 5})
        assert await _plan(app, day + timedelta(days=2)) == 0
        await run({"op": "change_quantity", "node": tape, "by": -4})
        assert await _plan(app, day + timedelta(days=3)) == 1
        assert len(await _events(app)) == 2
