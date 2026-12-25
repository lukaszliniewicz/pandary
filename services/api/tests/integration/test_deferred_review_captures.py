import os
import uuid
from datetime import UTC, datetime
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    IngestionBatch,
    IngestionEntry,
    MediaAsset,
    Node,
    Observation,
    ObservationMedia,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    Workspace,
    WorkspaceMember,
)
from pandary.domain.bootstrap import seed_workspace_defaults
from pandary.main import create_app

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


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], uuid.UUID, uuid.UUID]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "deferred-review@example.test",
            "password": "a long deferred review password",
            "workspace_name": "Deferred review",
        },
    )
    assert response.status_code == 201, response.text
    return (
        {"X-CSRF-Token": response.json()["csrf_token"]},
        uuid.UUID(response.json()["workspace"]["id"]),
        uuid.UUID(response.json()["account"]["id"]),
    )


async def _capture(
    client: httpx.AsyncClient,
    *,
    headers: dict[str, str],
    name: str,
    note: str,
    captured_at: datetime,
    processing_intent: str = "none",
) -> tuple[uuid.UUID, uuid.UUID]:
    node_id = uuid.uuid7()
    observation_id = uuid.uuid7()
    response = await client.post(
        "/api/v1/ingestion-batches",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "client_operation_id": str(uuid.uuid7()),
            "mode": "loose_item",
            "processing_intent": processing_intent,
            "entries": [
                {
                    "id": str(uuid.uuid7()),
                    "client_entry_id": str(uuid.uuid7()),
                    "node_id": str(node_id),
                    "observation_id": str(observation_id),
                    "kind": "photo",
                    "node_kind_key": "item",
                    "provisional_name": name,
                    "note": note,
                    "captured_at": captured_at.isoformat(),
                    "expected_upload_count": 0,
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    return node_id, observation_id


async def _seed_node_process_profile(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    capture_default: bool = False,
) -> ProcessingProfileRevision:
    profile = ProcessingProfile(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        stable_key=f"deferred_review_{uuid.uuid7()}",
        display_name="Deferred review fixture",
        is_capture_default=capture_default,
    )
    revision = ProcessingProfileRevision(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        profile_id=profile.id,
        revision=1,
        execution_policy="adaptive",
        lifecycle_state="active",
        resource_policy={},
    )
    session.add_all([profile, revision])
    await session.flush()
    return revision


async def _add_media(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    observation_id: uuid.UUID,
    position: int,
    status: str,
    fill: str,
) -> uuid.UUID:
    media = MediaAsset(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        sha256=fill * 64,
        storage_key=f"deferred-review/{fill * 8}",
        mime_type="image/jpeg",
        byte_size=42,
        status=status,
        derivation={},
    )
    session.add(media)
    session.add(
        ObservationMedia(
            workspace_id=workspace_id,
            observation_id=observation_id,
            media_asset_id=media.id,
            role="original",
            position=position,
        )
    )
    await session.flush()
    return media.id


@pytest.mark.asyncio
async def test_deferred_review_capture_inbox_is_fifo_isolated_and_read_only(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("deferred-review-secret"),
        )
    )
    oldest_at = datetime(2026, 1, 2, tzinfo=UTC)
    later_at = datetime(2026, 1, 3, tzinfo=UTC)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id = await _bootstrap(client)
                assert (await client.get("/api/v1/review/captures")).status_code == 200
                async with app.state.session_factory() as session:
                    profile_revision = await _seed_node_process_profile(
                        session,
                        workspace_id=workspace_id,
                        capture_default=True,
                    )
                    await session.commit()
                oldest_node_id, oldest_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Oldest direct capture",
                    note="The original field note",
                    captured_at=oldest_at,
                )
                later_node_id, later_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Later capture",
                    note="Later note",
                    captured_at=later_at,
                )
                ready_node_id, _ = await _capture(
                    client,
                    headers=headers,
                    name="Already processed",
                    note="Excluded by state",
                    captured_at=datetime(2026, 1, 4, tzinfo=UTC),
                )
                review_node_id, _ = await _capture(
                    client,
                    headers=headers,
                    name="Awaiting proposal review",
                    note="Excluded needs-review node",
                    captured_at=datetime(2026, 1, 5, tzinfo=UTC),
                )
                archived_node_id, _ = await _capture(
                    client,
                    headers=headers,
                    name="Archived capture",
                    note="Excluded archived node",
                    captured_at=datetime(2026, 1, 6, tzinfo=UTC),
                )
                deleted_node_id, _ = await _capture(
                    client,
                    headers=headers,
                    name="Deleted capture",
                    note="Excluded deleted node",
                    captured_at=datetime(2026, 1, 7, tzinfo=UTC),
                )
                now_node_id, _now_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Immediate capture",
                    note="Must not appear in the deferred queue",
                    captured_at=datetime(2026, 1, 8, tzinfo=UTC),
                    processing_intent="default",
                )

                async with app.state.session_factory() as session:
                    available_media_id = await _add_media(
                        session,
                        workspace_id=workspace_id,
                        observation_id=oldest_observation_id,
                        position=1,
                        status="available",
                        fill="a",
                    )
                    await _add_media(
                        session,
                        workspace_id=workspace_id,
                        observation_id=oldest_observation_id,
                        position=0,
                        status="pending",
                        fill="b",
                    )
                    linked_observation = await session.get(Observation, later_observation_id)
                    assert linked_observation is not None
                    linked_observation.node_id = None
                    ready_node = await session.get(Node, ready_node_id)
                    assert ready_node is not None
                    ready_node.record_state = "ready"
                    review_node = await session.get(Node, review_node_id)
                    assert review_node is not None
                    review_node.record_state = "needs_review"
                    archived_node = await session.get(Node, archived_node_id)
                    assert archived_node is not None
                    archived_node.record_state = "archived"
                    archived_node.archived_at = datetime.now(UTC)
                    deleted_node = await session.get(Node, deleted_node_id)
                    assert deleted_node is not None
                    deleted_node.deleted_at = datetime.now(UTC)
                    session.add_all(
                        [
                            ProcessingRun(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                profile_revision_id=profile_revision.id,
                                observation_id=oldest_observation_id,
                                requested_by_account_id=account_id,
                                idempotency_key="deferred-review-old-match",
                                state="succeeded",
                                priority=10,
                                input_manifest={
                                    "source": "node_process",
                                    "target_node_id": str(oldest_node_id),
                                },
                            ),
                            ProcessingRun(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                profile_revision_id=profile_revision.id,
                                observation_id=oldest_observation_id,
                                requested_by_account_id=account_id,
                                idempotency_key="deferred-review-new-mismatch",
                                state="succeeded",
                                priority=10,
                                input_manifest={
                                    "source": "node_process",
                                    "target_node_id": str(later_node_id),
                                },
                            ),
                            ProcessingRun(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                profile_revision_id=profile_revision.id,
                                observation_id=oldest_observation_id,
                                requested_by_account_id=account_id,
                                idempotency_key="deferred-review-latest-match",
                                state="running",
                                priority=10,
                                input_manifest={
                                    "source": "node_process",
                                    "target_node_id": str(oldest_node_id),
                                    "context_note": "This must never be returned",
                                },
                            ),
                            ProcessingRun(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                profile_revision_id=profile_revision.id,
                                observation_id=later_observation_id,
                                requested_by_account_id=account_id,
                                idempotency_key="deferred-review-terminal-match",
                                state="succeeded",
                                priority=10,
                                input_manifest={
                                    "source": "node_process",
                                    "target_node_id": str(later_node_id),
                                },
                                completed_at=later_at,
                            ),
                        ]
                    )
                    await session.commit()

                limited = await client.get("/api/v1/review/captures", params={"limit": 1})
                assert limited.status_code == 200, limited.text
                limited_captures = limited.json()["captures"]
                assert len(limited_captures) == 1
                assert limited_captures[0]["node_id"] == str(oldest_node_id)
                assert limited_captures[0]["observation_id"] == str(oldest_observation_id)

                response = await client.get("/api/v1/review/captures", params={"limit": 50})
                assert response.status_code == 200, response.text
                captures = response.json()["captures"]
                assert captures[0]["observation_id"] == str(oldest_observation_id)
                assert [capture["node_id"] for capture in captures].count(str(oldest_node_id)) == 1
                excluded_node_ids = {
                    str(ready_node_id),
                    str(review_node_id),
                    str(archived_node_id),
                    str(deleted_node_id),
                    str(now_node_id),
                }
                assert all(capture["node_id"] not in excluded_node_ids for capture in captures)
                direct = next(
                    capture
                    for capture in captures
                    if capture["observation_id"] == str(oldest_observation_id)
                )
                assert direct["node_title"] == "Oldest direct capture"
                assert direct["raw_user_text"] == "The original field note"
                assert direct["media"] == [
                    {
                        "media_asset_id": str(available_media_id),
                        "mime_type": "image/jpeg",
                        "role": "original",
                        "position": 1,
                        "content_url": f"/api/v1/media/assets/{available_media_id}",
                    }
                ]
                assert direct["processing_run"]["state"] == "running"
                assert direct["processing_run"]["active"] is True
                assert "input_manifest" not in direct["processing_run"]
                assert "context_note" not in response.text
                assert direct["processing_run"]["finished_at"] is None

                linked = next(
                    capture
                    for capture in captures
                    if capture["node_id"] == str(later_node_id)
                    and capture["observation_id"] == str(later_observation_id)
                )
                assert linked["raw_user_text"] == "Later note"

                assert linked["processing_run"]["state"] == "succeeded"
                assert linked["processing_run"]["active"] is False

                assert (
                    await client.get("/api/v1/review/captures", params={"limit": 0})
                ).status_code == 422
                assert (
                    await client.get("/api/v1/review/captures", params={"limit": 51})
                ).status_code == 422

                async with app.state.session_factory() as session:
                    assert (
                        await session.scalar(
                            select(func.count(ProcessingRun.id)).where(
                                ProcessingRun.workspace_id == workspace_id
                            )
                        )
                        == 5
                    )
                    persisted_oldest = await session.get(Node, oldest_node_id)
                    assert persisted_oldest is not None and persisted_oldest.version == 1
                    persisted_ready = await session.get(Node, ready_node_id)
                    assert persisted_ready is not None and persisted_ready.record_state == "ready"
                    intent_rows = (
                        await session.execute(
                            select(IngestionEntry.node_id, IngestionBatch.manifest)
                            .join(IngestionBatch, IngestionBatch.id == IngestionEntry.batch_id)
                            .where(
                                IngestionEntry.workspace_id == workspace_id,
                                IngestionEntry.node_id.in_([oldest_node_id, now_node_id]),
                            )
                        )
                    ).all()
                    intents = dict(intent_rows)
                    assert intents[oldest_node_id]["processing_intent"] == "none"
                    assert intents[now_node_id]["processing_intent"] == "default"
                    assert all(
                        set(manifest) == {"request_hash", "entry_count", "processing_intent"}
                        for manifest in intents.values()
                    )
                    assert all(
                        "Must not appear" not in str(manifest) for manifest in intents.values()
                    )

                    second_workspace_id = uuid.uuid7()
                    session.add(
                        Workspace(
                            id=second_workspace_id,
                            owner_account_id=account_id,
                            name="Deferred review second workspace",
                            slug="deferred-review-second",
                        )
                    )
                    await session.flush()
                    session.add(
                        WorkspaceMember(
                            id=uuid.uuid7(),
                            workspace_id=second_workspace_id,
                            account_id=account_id,
                            role="owner",
                        )
                    )
                    await seed_workspace_defaults(session, second_workspace_id)
                    await session.commit()

                async with httpx.AsyncClient(transport=transport, base_url="http://test") as second:
                    login = await second.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "deferred-review@example.test",
                            "password": "a long deferred review password",
                            "workspace_slug": "deferred-review-second",
                            "client_kind": "web",
                            "device": {
                                "id": str(uuid.uuid7()),
                                "display_name": "Second workspace browser",
                                "platform": "web",
                                "app_version": "test",
                                "api_version": "v1",
                            },
                        },
                    )
                    assert login.status_code == 200, login.text
                    isolated = await second.get("/api/v1/review/captures")
                    assert isolated.status_code == 200, isolated.text
                    assert isolated.json() == {"captures": []}
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_deferred_review_capture_inbox_requires_authentication(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("deferred-review-unauthenticated-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                response = await client.get("/api/v1/review/captures")
                assert response.status_code == 401
    finally:
        await _truncate()
