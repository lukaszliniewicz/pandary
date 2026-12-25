from __future__ import annotations

import os
import uuid
from datetime import UTC, datetime, timedelta
from decimal import Decimal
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
    NodeDecompositionProposal,
    NodeKind,
    NodeReclassificationSet,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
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
            "email": "focus-review@example.test",
            "password": "a long focus review password",
            "workspace_name": "Focus review",
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return (
        {"X-CSRF-Token": body["csrf_token"]},
        uuid.UUID(body["workspace"]["id"]),
        uuid.UUID(body["account"]["id"]),
    )


async def _capture(
    client: httpx.AsyncClient,
    *,
    headers: dict[str, str],
    name: str,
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
                    "note": f"raw note for {name}",
                    "captured_at": captured_at.isoformat(),
                    "expected_upload_count": 0,
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    return node_id, observation_id


async def _insert_uncommitted_deferred_capture(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    account_id: uuid.UUID,
    item_kind_id: uuid.UUID,
    name: str,
    captured_at: datetime,
) -> tuple[uuid.UUID, uuid.UUID]:
    """Insert a Later capture without committing its transaction.

    The Focus endpoint runs on a separate connection.  Keeping this transaction
    open while page one is created forces the resulting full-width XID into that
    page's PG17 snapshot xip list; committing afterward proves the cursor does
    not fall back to ambient READ COMMITTED visibility.
    """

    node_id = uuid.uuid7()
    observation_id = uuid.uuid7()
    batch = IngestionBatch(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        client_operation_id=uuid.uuid7(),
        created_by_account_id=account_id,
        mode="loose_item",
        status="accepted",
        manifest={"processing_intent": "none"},
    )
    node = Node(
        id=node_id,
        workspace_id=workspace_id,
        kind_id=item_kind_id,
        created_by_account_id=account_id,
        provisional_name=name,
        record_state="captured",
        properties={},
    )
    observation = Observation(
        id=observation_id,
        workspace_id=workspace_id,
        node_id=node_id,
        kind="photo",
        actor_account_id=account_id,
        client_operation_id=uuid.uuid7(),
        captured_at=captured_at,
        source_metadata={},
    )
    entry = IngestionEntry(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        batch_id=batch.id,
        client_entry_id=uuid.uuid7(),
        position=0,
        entry_type="photo",
        status="accepted",
        node_id=node_id,
        observation_id=observation_id,
        source_manifest={},
    )
    link = ObservationNodeLink(
        workspace_id=workspace_id,
        observation_id=observation_id,
        node_id=node_id,
        role="origin",
        source_kind="capture",
    )
    session.add_all([batch, node, observation, entry, link])
    await session.flush()
    assert observation.insert_xid is not None
    assert link.insert_xid is not None
    return node_id, observation_id


async def _profile_revision(
    session: AsyncSession, *, workspace_id: uuid.UUID
) -> ProcessingProfileRevision:
    profile = ProcessingProfile(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        stable_key=f"focus-review-{uuid.uuid7()}",
        display_name="Focus review fixture",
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
    status: str = "available",
    mime_type: str = "image/jpeg",
    width: int | None = None,
    height: int | None = None,
) -> uuid.UUID:
    media = MediaAsset(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        sha256=uuid.uuid4().hex * 2,
        storage_key=f"focus-review/{uuid.uuid7()}",
        mime_type=mime_type,
        byte_size=42 + position,
        width=width,
        height=height,
        status=status,
        derivation={},
    )
    session.add_all(
        [
            media,
            ObservationMedia(
                workspace_id=workspace_id,
                observation_id=observation_id,
                media_asset_id=media.id,
                role="original",
                position=position,
            ),
        ]
    )
    await session.flush()
    return media.id


@pytest.mark.asyncio
async def test_focus_review_filters_page_stably_and_exposes_only_bounded_projection(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("focus-review-secret"),
        )
    )
    first_at = datetime(2026, 1, 2, tzinfo=UTC)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id = await _bootstrap(client)
                first_node_id, first_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="First deferred",
                    captured_at=first_at,
                )
                second_node_id, second_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Second deferred",
                    captured_at=first_at + timedelta(minutes=1),
                )
                third_node_id, third_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Third deferred",
                    captured_at=first_at + timedelta(minutes=2),
                )
                immediate_node_id, _ = await _capture(
                    client,
                    headers=headers,
                    name="Immediate only",
                    captured_at=first_at + timedelta(minutes=3),
                    processing_intent="default",
                )
                needs_node_id, needs_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Needs review",
                    captured_at=first_at + timedelta(minutes=4),
                )
                correction_node_id, correction_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Correction stays separate",
                    captured_at=first_at + timedelta(minutes=5),
                )
                structural_node_id, structural_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Structural capture",
                    captured_at=first_at + timedelta(minutes=6),
                )
                archived_node_id, _ = await _capture(
                    client,
                    headers=headers,
                    name="Archived capture",
                    captured_at=first_at + timedelta(minutes=7),
                )
                deleted_node_id, _ = await _capture(
                    client,
                    headers=headers,
                    name="Deleted capture",
                    captured_at=first_at + timedelta(minutes=8),
                )

                async with app.state.session_factory() as session:
                    revision = await _profile_revision(session, workspace_id=workspace_id)
                    item_kind = await session.scalar(
                        select(NodeKind).where(
                            NodeKind.workspace_id == workspace_id,
                            NodeKind.stable_key == "item",
                        )
                    )
                    place_kind = await session.scalar(
                        select(NodeKind).where(
                            NodeKind.workspace_id == workspace_id,
                            NodeKind.stable_key == "place",
                        )
                    )
                    assert item_kind is not None and place_kind is not None
                    item_kind_id = item_kind.id
                    needs_node = await session.get(Node, needs_node_id)
                    correction_node = await session.get(Node, correction_node_id)
                    structural_node = await session.get(Node, structural_node_id)
                    archived_node = await session.get(Node, archived_node_id)
                    deleted_node = await session.get(Node, deleted_node_id)
                    first_node = await session.get(Node, first_node_id)
                    needs_observation = await session.get(Observation, needs_observation_id)
                    needs_entry = await session.scalar(
                        select(IngestionEntry).where(
                            IngestionEntry.workspace_id == workspace_id,
                            IngestionEntry.node_id == needs_node_id,
                            IngestionEntry.observation_id == needs_observation_id,
                        )
                    )
                    assert all(
                        value is not None
                        for value in (
                            needs_node,
                            correction_node,
                            structural_node,
                            archived_node,
                            deleted_node,
                            first_node,
                            needs_observation,
                            needs_entry,
                        )
                    )
                    assert needs_node is not None
                    assert correction_node is not None
                    assert structural_node is not None
                    assert archived_node is not None
                    assert deleted_node is not None
                    assert first_node is not None
                    assert needs_observation is not None
                    assert needs_entry is not None
                    needs_node.record_state = "needs_review"
                    correction_node.record_state = "ready"
                    structural_node.kind_id = place_kind.id
                    archived_node.archived_at = datetime.now(UTC)
                    archived_node.record_state = "archived"
                    deleted_node.deleted_at = datetime.now(UTC)
                    first_node.description = "A bounded description"
                    first_node.properties = {"colour": "purple"}
                    first_node.parent_id = correction_node.id
                    media_ids = [
                        await _add_media(
                            session,
                            workspace_id=workspace_id,
                            observation_id=first_observation_id,
                            position=position,
                            width=640 if position == 0 else None,
                            height=480 if position == 0 else None,
                        )
                        for position in range(5)
                    ]
                    await _add_media(
                        session,
                        workspace_id=workspace_id,
                        observation_id=first_observation_id,
                        position=5,
                        status="pending",
                    )
                    first_node.representative_media_id = media_ids[0]
                    source_run = ProcessingRun(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        profile_revision_id=revision.id,
                        observation_id=first_observation_id,
                        requested_by_account_id=account_id,
                        idempotency_key="focus-run-old",
                        state="succeeded",
                        priority=10,
                        input_manifest={
                            "source": "node_process",
                            "target_node_id": str(first_node_id),
                            "context_note": "never expose this",
                        },
                        completed_at=first_at,
                    )
                    latest_run = ProcessingRun(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        profile_revision_id=revision.id,
                        observation_id=first_observation_id,
                        requested_by_account_id=account_id,
                        idempotency_key="focus-run-latest",
                        state="running",
                        priority=10,
                        input_manifest={
                            "source": "node_process",
                            "target_node_id": str(first_node_id),
                            "context_note": "also never expose this",
                        },
                    )
                    correction_run = ProcessingRun(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        profile_revision_id=revision.id,
                        observation_id=correction_observation_id,
                        requested_by_account_id=account_id,
                        idempotency_key="focus-correction-run",
                        state="needs_review",
                        priority=10,
                        input_manifest={
                            "source": "node_reclassification",
                            "target_node_id": str(correction_node_id),
                            "context_note": "correction note must not be exposed",
                        },
                    )
                    ingestion_run = ProcessingRun(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        profile_revision_id=revision.id,
                        observation_id=needs_observation.id,
                        ingestion_entry_id=needs_entry.id,
                        requested_by_account_id=account_id,
                        idempotency_key="focus-needs-ingestion-run",
                        state="needs_review",
                        priority=10,
                        input_manifest={"source": "ingestion", "retry_generation": 0},
                    )
                    session.add_all([source_run, latest_run, correction_run, ingestion_run])
                    await session.flush()
                    session.add(
                        NodeReclassificationSet(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            node_id=correction_node_id,
                            source_observation_id=correction_observation_id,
                            source_processing_run_id=None,
                            processing_run_id=correction_run.id,
                            profile_revision_id=revision.id,
                            requested_by_account_id=account_id,
                            idempotency_key="focus-correction-set",
                            state="proposed",
                            correction_note="Must remain a correction, not a Focus need",
                            evidence_manifest={},
                            baseline_node_version=1,
                            baseline_snapshot={},
                            baseline_digest="a" * 64,
                            candidate_snapshot={},
                            validation_report={},
                            resolution={},
                        )
                    )
                    session.add(
                        Node(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            kind_id=item_kind.id,
                            created_by_account_id=account_id,
                            provisional_name="Manual only",
                            record_state="ready",
                            properties={},
                        )
                    )
                    await session.commit()

                async with app.state.session_factory() as late_capture_session:
                    (
                        late_sync_node_id,
                        late_sync_observation_id,
                    ) = await _insert_uncommitted_deferred_capture(
                        late_capture_session,
                        workspace_id=workspace_id,
                        account_id=account_id,
                        item_kind_id=item_kind_id,
                        name="Late synced older capture",
                        captured_at=first_at - timedelta(days=1),
                    )
                    linked_node_id = uuid.uuid7()
                    late_link = ObservationNodeLink(
                        workspace_id=workspace_id,
                        observation_id=first_observation_id,
                        node_id=linked_node_id,
                        role="later",
                        source_kind="user",
                    )
                    late_capture_session.add_all(
                        [
                            Node(
                                id=linked_node_id,
                                workspace_id=workspace_id,
                                kind_id=item_kind_id,
                                created_by_account_id=account_id,
                                provisional_name="Later linked evidence",
                                record_state="captured",
                                properties={},
                            ),
                            late_link,
                        ]
                    )
                    await late_capture_session.flush()
                    assert late_link.insert_xid is not None
                    before = await client.get(
                        "/api/v1/review/focus", params={"filter": "later", "limit": 2}
                    )
                    assert before.status_code == 200, before.text
                    first_page = before.json()
                    first_page_ids = [slide["slide_id"] for slide in first_page["slides"]]
                    assert first_page_ids == [
                        f"{first_node_id}:{first_observation_id}",
                        f"{second_node_id}:{second_observation_id}",
                    ]
                    assert first_page["next_cursor"]
                    assert first_page["total"] == 4
                    editable_before = await client.get(
                        "/api/v1/review/focus",
                        params={"filter": "all_editable", "limit": 1},
                    )
                    assert editable_before.status_code == 200, editable_before.text
                    assert editable_before.json()["slides"][0]["slide_id"] == (
                        f"{first_node_id}:{first_observation_id}"
                    )
                    assert editable_before.json()["next_cursor"]
                    assert editable_before.json()["total"] == 6
                    await late_capture_session.commit()
                first_slide = first_page["slides"][0]
                assert first_slide["node_description"] == "A bounded description"
                assert first_slide["node_properties"] == {"colour": "purple"}
                assert first_slide["parent_id"] == str(correction_node_id)
                assert first_slide["available_media_count"] == 5
                assert first_slide["available_media_truncated"] is True
                assert len(first_slide["media"]) == 4
                assert first_slide["media"][0]["width"] == 640
                assert first_slide["media"][0]["height"] == 480
                assert first_slide["representative_media_id"] == str(media_ids[0])
                assert first_slide["processing_run"] == {
                    "run_id": str(latest_run.id),
                    "state": "running",
                    "active": True,
                    "terminal": False,
                    "requested_at": first_slide["processing_run"]["requested_at"],
                    "finished_at": None,
                }
                assert "context_note" not in before.text
                assert "input_manifest" not in before.text
                assert str(correction_run.id) not in before.text

                second_page = await client.get(
                    "/api/v1/review/focus",
                    params={"filter": "later", "limit": 50, "cursor": first_page["next_cursor"]},
                )
                assert second_page.status_code == 200, second_page.text
                assert second_page.json()["total"] is None
                second_page_ids = [slide["slide_id"] for slide in second_page.json()["slides"]]
                assert second_page_ids == [
                    f"{third_node_id}:{third_observation_id}",
                    f"{structural_node_id}:{structural_observation_id}",
                ]
                assert f"{late_sync_node_id}:{late_sync_observation_id}" not in second_page_ids
                assert f"{immediate_node_id}:" not in " ".join(second_page_ids)
                assert f"{archived_node_id}:" not in " ".join(second_page_ids)
                assert f"{deleted_node_id}:" not in " ".join(second_page_ids)

                linked_second_page = await client.get(
                    "/api/v1/review/focus",
                    params={
                        "filter": "all_editable",
                        "limit": 50,
                        "cursor": editable_before.json()["next_cursor"],
                    },
                )
                assert linked_second_page.status_code == 200, linked_second_page.text
                assert linked_second_page.json()["total"] is None
                assert f"{linked_node_id}:{first_observation_id}" not in [
                    slide["slide_id"] for slide in linked_second_page.json()["slides"]
                ]

                needs = await client.get("/api/v1/review/focus", params={"filter": "needs_review"})
                assert needs.status_code == 200, needs.text
                assert needs.json()["total"] == 1
                assert [slide["node_id"] for slide in needs.json()["slides"]] == [
                    str(needs_node_id)
                ]
                assert needs.json()["slides"][0]["processing_run"] == {
                    "run_id": str(ingestion_run.id),
                    "state": "needs_review",
                    "active": False,
                    "terminal": True,
                    "requested_at": needs.json()["slides"][0]["processing_run"]["requested_at"],
                    "finished_at": None,
                }
                editable = await client.get(
                    "/api/v1/review/focus", params={"filter": "all_editable"}
                )
                assert editable.status_code == 200, editable.text
                editable_ids = {slide["node_id"] for slide in editable.json()["slides"]}
                assert str(structural_node_id) not in editable_ids
                assert str(correction_node_id) in editable_ids
                assert str(immediate_node_id) in editable_ids
                assert str(linked_node_id) in editable_ids
                assert str(archived_node_id) not in editable_ids
                assert str(deleted_node_id) not in editable_ids
                correction_slide = next(
                    slide
                    for slide in editable.json()["slides"]
                    if slide["node_id"] == str(correction_node_id)
                )
                assert correction_slide["processing_run"] is None

                fresh_traversal = await client.get(
                    "/api/v1/review/focus",
                    params={"filter": "later", "limit": 50},
                )
                assert fresh_traversal.status_code == 200, fresh_traversal.text
                assert fresh_traversal.json()["total"] == 5
                assert [slide["slide_id"] for slide in fresh_traversal.json()["slides"]] == [
                    f"{late_sync_node_id}:{late_sync_observation_id}",
                    f"{first_node_id}:{first_observation_id}",
                    f"{second_node_id}:{second_observation_id}",
                    f"{third_node_id}:{third_observation_id}",
                    f"{structural_node_id}:{structural_observation_id}",
                ]

                tampered = await client.get(
                    "/api/v1/review/focus",
                    params={"filter": "later", "cursor": f"{first_page['next_cursor']}x"},
                )
                assert tampered.status_code == 422
                mismatched = await client.get(
                    "/api/v1/review/focus",
                    params={"filter": "all_editable", "cursor": first_page["next_cursor"]},
                )
                assert mismatched.status_code == 422
                assert (
                    await client.get("/api/v1/review/focus", params={"filter": "nope"})
                ).status_code == 422

                async with app.state.session_factory() as session:
                    assert (
                        await session.scalar(select(Node.version).where(Node.id == first_node_id))
                    ) == 1
                    assert (
                        await session.scalar(
                            select(func.count(ProcessingRun.id)).where(
                                ProcessingRun.workspace_id == workspace_id
                            )
                        )
                    ) == 4
                    second_workspace_id = uuid.uuid7()
                    session.add(
                        Workspace(
                            id=second_workspace_id,
                            owner_account_id=account_id,
                            name="Focus review second workspace",
                            slug="focus-review-second",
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
                            "email": "focus-review@example.test",
                            "password": "a long focus review password",
                            "workspace_slug": "focus-review-second",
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
                    isolated = await second.get(
                        "/api/v1/review/focus",
                        params={"filter": "later", "cursor": first_page["next_cursor"]},
                    )
                    assert isolated.status_code == 422
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_focus_review_projects_only_exact_safe_decomposition_hints(
    tmp_path: Path,
) -> None:
    """Proposal enrichment must not alter the durable Focus page stream."""

    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("focus-review-decomposition-secret"),
        )
    )
    captured_at = datetime(2026, 2, 1, tzinfo=UTC)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id = await _bootstrap(client)
                target_node_id, target_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Exact proposal",
                    captured_at=captured_at,
                )
                needs_node_id, needs_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Needs review proposal",
                    captured_at=captured_at + timedelta(minutes=1),
                )
                child_parent_id, _child_parent_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Has a child",
                    captured_at=captured_at + timedelta(minutes=2),
                )
                captured_node_id, captured_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Still captured",
                    captured_at=captured_at + timedelta(minutes=3),
                )
                wrong_pair_node_id, _wrong_pair_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Wrong observation proposal",
                    captured_at=captured_at + timedelta(minutes=4),
                )
                _unrelated_node_id, unrelated_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Unrelated evidence",
                    captured_at=captured_at + timedelta(minutes=5),
                )
                malformed_node_id, malformed_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Malformed proposal",
                    captured_at=captured_at + timedelta(minutes=6),
                )
                structural_node_id, structural_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Structural capture",
                    captured_at=captured_at + timedelta(minutes=7),
                )

                before = await client.get(
                    "/api/v1/review/focus",
                    params={"filter": "all_editable", "limit": 1},
                )
                assert before.status_code == 200, before.text
                first_page = before.json()
                assert first_page["next_cursor"]
                first_slide_id = first_page["slides"][0]["slide_id"]

                async with app.state.session_factory() as session:
                    item_kind = await session.scalar(
                        select(NodeKind).where(
                            NodeKind.workspace_id == workspace_id,
                            NodeKind.stable_key == "item",
                        )
                    )
                    place_kind = await session.scalar(
                        select(NodeKind).where(
                            NodeKind.workspace_id == workspace_id,
                            NodeKind.stable_key == "place",
                        )
                    )
                    assert item_kind is not None and place_kind is not None
                    target = await session.get(Node, target_node_id)
                    needs = await session.get(Node, needs_node_id)
                    child_parent = await session.get(Node, child_parent_id)
                    wrong_pair = await session.get(Node, wrong_pair_node_id)
                    malformed = await session.get(Node, malformed_node_id)
                    structural = await session.get(Node, structural_node_id)
                    assert all(
                        value is not None
                        for value in (
                            target,
                            needs,
                            child_parent,
                            wrong_pair,
                            malformed,
                            structural,
                        )
                    )
                    assert target is not None
                    assert needs is not None
                    assert child_parent is not None
                    assert wrong_pair is not None
                    assert malformed is not None
                    assert structural is not None
                    target.record_state = "ready"
                    needs.record_state = "needs_review"
                    child_parent.record_state = "ready"
                    wrong_pair.record_state = "ready"
                    malformed.record_state = "ready"
                    structural.kind_id = place_kind.id

                    child = Node(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        parent_id=child_parent.id,
                        kind_id=item_kind.id,
                        created_by_account_id=account_id,
                        provisional_name="Existing child",
                        record_state="ready",
                        properties={},
                    )
                    available_image_id = await _add_media(
                        session,
                        workspace_id=workspace_id,
                        observation_id=target_observation_id,
                        position=0,
                    )
                    available_audio_id = await _add_media(
                        session,
                        workspace_id=workspace_id,
                        observation_id=target_observation_id,
                        position=1,
                        mime_type="audio/ogg",
                    )
                    pending_image_id = await _add_media(
                        session,
                        workspace_id=workspace_id,
                        observation_id=target_observation_id,
                        position=2,
                        status="pending",
                    )
                    unrelated_image_id = await _add_media(
                        session,
                        workspace_id=workspace_id,
                        observation_id=unrelated_observation_id,
                        position=0,
                    )
                    exact_proposal_id = uuid.uuid7()
                    other_workspace_proposal_id = uuid.uuid7()
                    session.add_all(
                        [
                            child,
                            NodeDecompositionProposal(
                                id=exact_proposal_id,
                                workspace_id=workspace_id,
                                node_id=target_node_id,
                                evidence_observation_id=target_observation_id,
                                items=[
                                    {
                                        "title": "First exact item",
                                        "media_asset_ids": [
                                            str(available_image_id),
                                            str(available_audio_id),
                                            str(pending_image_id),
                                            str(unrelated_image_id),
                                            str(uuid.uuid7()),
                                        ],
                                    },
                                    {"title": "Second exact item"},
                                ],
                                confidence=Decimal("0.9000"),
                                source_kind="model",
                                review_state="proposed",
                                validation_report={
                                    "secret": "must-not-leak",
                                    "manifest": {"not": "a focus field"},
                                },
                                is_current=True,
                            ),
                            NodeDecompositionProposal(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=needs_node_id,
                                evidence_observation_id=needs_observation_id,
                                items=[
                                    {"title": "Needs one"},
                                    {"title": "Needs two"},
                                ],
                                confidence=None,
                                source_kind="model",
                                review_state="proposed",
                                validation_report={},
                                is_current=True,
                            ),
                            NodeDecompositionProposal(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=captured_node_id,
                                evidence_observation_id=captured_observation_id,
                                items=[
                                    {"title": "Captured one"},
                                    {"title": "Captured two"},
                                ],
                                confidence=None,
                                source_kind="model",
                                review_state="proposed",
                                validation_report={},
                                is_current=True,
                            ),
                            NodeDecompositionProposal(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=wrong_pair_node_id,
                                evidence_observation_id=unrelated_observation_id,
                                items=[
                                    {"title": "Wrong evidence one"},
                                    {"title": "Wrong evidence two"},
                                ],
                                confidence=None,
                                source_kind="model",
                                review_state="proposed",
                                validation_report={},
                                is_current=True,
                            ),
                            NodeDecompositionProposal(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=malformed_node_id,
                                evidence_observation_id=malformed_observation_id,
                                items=[{"title": "Valid"}, {"not_title": "Invalid"}],
                                confidence=None,
                                source_kind="model",
                                review_state="proposed",
                                validation_report={},
                                is_current=True,
                            ),
                            NodeDecompositionProposal(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=structural_node_id,
                                evidence_observation_id=structural_observation_id,
                                items=[
                                    {"title": "Structural one"},
                                    {"title": "Structural two"},
                                ],
                                confidence=None,
                                source_kind="model",
                                review_state="proposed",
                                validation_report={},
                                is_current=True,
                            ),
                        ]
                    )

                    other_workspace_id = uuid.uuid7()
                    session.add(
                        Workspace(
                            id=other_workspace_id,
                            owner_account_id=account_id,
                            name="Other Focus workspace",
                            slug="other-focus-workspace",
                        )
                    )
                    await session.flush()
                    await seed_workspace_defaults(session, other_workspace_id)
                    other_item_kind = await session.scalar(
                        select(NodeKind).where(
                            NodeKind.workspace_id == other_workspace_id,
                            NodeKind.stable_key == "item",
                        )
                    )
                    assert other_item_kind is not None
                    other_node_id = uuid.uuid7()
                    other_observation_id = uuid.uuid7()
                    session.add(
                        Node(
                            id=other_node_id,
                            workspace_id=other_workspace_id,
                            kind_id=other_item_kind.id,
                            created_by_account_id=account_id,
                            provisional_name="Other workspace record",
                            record_state="ready",
                            properties={},
                        )
                    )
                    await session.flush()
                    session.add(
                        Observation(
                            id=other_observation_id,
                            workspace_id=other_workspace_id,
                            node_id=other_node_id,
                            kind="photo",
                            actor_account_id=account_id,
                            client_operation_id=uuid.uuid7(),
                            captured_at=captured_at,
                            source_metadata={},
                        )
                    )
                    await session.flush()
                    session.add(
                        NodeDecompositionProposal(
                            id=other_workspace_proposal_id,
                            workspace_id=other_workspace_id,
                            node_id=other_node_id,
                            evidence_observation_id=other_observation_id,
                            items=[
                                {"title": "Other one"},
                                {"title": "Other two"},
                            ],
                            confidence=None,
                            source_kind="model",
                            review_state="proposed",
                            validation_report={},
                            is_current=True,
                        )
                    )
                    await session.commit()

                continuation = await client.get(
                    "/api/v1/review/focus",
                    params={
                        "filter": "all_editable",
                        "limit": 50,
                        "cursor": first_page["next_cursor"],
                    },
                )
                assert continuation.status_code == 200, continuation.text
                assert first_slide_id not in {
                    slide["slide_id"] for slide in continuation.json()["slides"]
                }

                editable = await client.get(
                    "/api/v1/review/focus",
                    params={"filter": "all_editable", "limit": 50},
                )
                assert editable.status_code == 200, editable.text
                slides = {slide["node_id"]: slide for slide in editable.json()["slides"]}
                target_slide = slides[str(target_node_id)]
                proposal = target_slide["decomposition_proposal"]
                assert proposal == {
                    "id": str(exact_proposal_id),
                    "evidence_observation_id": str(target_observation_id),
                    "items": [
                        {
                            "title": "First exact item",
                            "media_asset_ids": [str(available_image_id)],
                        },
                        {"title": "Second exact item"},
                    ],
                    "evidence_media_ids": [str(available_image_id)],
                    "confidence": 0.9,
                    "source_kind": "model",
                    "created_at": proposal["created_at"],
                }
                assert target_slide["manual_split_allowed"] is True
                assert slides[str(needs_node_id)]["decomposition_proposal"] is not None
                assert slides[str(needs_node_id)]["manual_split_allowed"] is True
                assert slides[str(child_parent_id)]["manual_split_allowed"] is False
                assert slides[str(wrong_pair_node_id)]["decomposition_proposal"] is None
                assert slides[str(wrong_pair_node_id)]["manual_split_allowed"] is True
                assert slides[str(malformed_node_id)]["decomposition_proposal"] is None
                assert str(other_workspace_proposal_id) not in editable.text
                assert "must-not-leak" not in editable.text
                assert "validation_report" not in editable.text
                assert "stage_run_id" not in editable.text
                assert "supersedes_id" not in editable.text

                later = await client.get(
                    "/api/v1/review/focus",
                    params={"filter": "later", "limit": 50},
                )
                assert later.status_code == 200, later.text
                later_slides = {slide["node_id"]: slide for slide in later.json()["slides"]}
                assert later_slides[str(captured_node_id)]["decomposition_proposal"] is None
                assert later_slides[str(captured_node_id)]["manual_split_allowed"] is False
                assert later_slides[str(structural_node_id)]["decomposition_proposal"] is None
                assert later_slides[str(structural_node_id)]["manual_split_allowed"] is False
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_focus_review_nodes_returns_one_slide_per_record_in_request_order(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("focus-review-nodes-secret"),
        )
    )
    captured_at = datetime(2026, 3, 1, tzinfo=UTC)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id = await _bootstrap(client)
                representative_node_id, representative_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Representative evidence",
                    captured_at=captured_at,
                )
                newest_node_id, newest_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Newest evidence",
                    captured_at=captured_at + timedelta(minutes=1),
                )
                structural_node_id, structural_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Structural evidence",
                    captured_at=captured_at + timedelta(minutes=2),
                )
                deleted_node_id, _deleted_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Deleted evidence",
                    captured_at=captured_at + timedelta(minutes=3),
                )
                archived_node_id, _archived_observation_id = await _capture(
                    client,
                    headers=headers,
                    name="Archived evidence",
                    captured_at=captured_at + timedelta(minutes=4),
                )

                async with app.state.session_factory() as session:
                    item_kind = await session.scalar(
                        select(NodeKind).where(
                            NodeKind.workspace_id == workspace_id,
                            NodeKind.stable_key == "item",
                        )
                    )
                    place_kind = await session.scalar(
                        select(NodeKind).where(
                            NodeKind.workspace_id == workspace_id,
                            NodeKind.stable_key == "place",
                        )
                    )
                    assert item_kind is not None and place_kind is not None
                    representative_node = await session.get(Node, representative_node_id)
                    structural_node = await session.get(Node, structural_node_id)
                    archived_node = await session.get(Node, archived_node_id)
                    deleted_node = await session.get(Node, deleted_node_id)
                    assert representative_node is not None
                    assert structural_node is not None
                    assert archived_node is not None
                    assert deleted_node is not None
                    # A structural kind is still a valid Find result.
                    structural_node.kind_id = place_kind.id
                    # Archived records leave Focus, as they leave the queues.
                    archived_node.archived_at = datetime.now(UTC)
                    deleted_node.deleted_at = datetime.now(UTC)
                    representative_media_id = await _add_media(
                        session,
                        workspace_id=workspace_id,
                        observation_id=representative_observation_id,
                        position=0,
                    )
                    representative_node.representative_media_id = representative_media_id
                    # This newer observation must lose to the representative media.
                    session.add(
                        Observation(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            node_id=representative_node_id,
                            kind="photo",
                            actor_account_id=account_id,
                            client_operation_id=uuid.uuid7(),
                            captured_at=captured_at + timedelta(minutes=30),
                            source_metadata={},
                        )
                    )
                    evidence_less_node_id = uuid.uuid7()
                    session.add(
                        Node(
                            id=evidence_less_node_id,
                            workspace_id=workspace_id,
                            kind_id=item_kind.id,
                            created_by_account_id=account_id,
                            provisional_name="No evidence",
                            record_state="ready",
                            properties={},
                        )
                    )

                    other_workspace_id = uuid.uuid7()
                    session.add(
                        Workspace(
                            id=other_workspace_id,
                            owner_account_id=account_id,
                            name="Other Focus nodes workspace",
                            slug="other-focus-nodes-workspace",
                        )
                    )
                    await session.flush()
                    await seed_workspace_defaults(session, other_workspace_id)
                    other_item_kind = await session.scalar(
                        select(NodeKind).where(
                            NodeKind.workspace_id == other_workspace_id,
                            NodeKind.stable_key == "item",
                        )
                    )
                    assert other_item_kind is not None
                    other_node_id = uuid.uuid7()
                    other_observation_id = uuid.uuid7()
                    session.add(
                        Node(
                            id=other_node_id,
                            workspace_id=other_workspace_id,
                            kind_id=other_item_kind.id,
                            created_by_account_id=account_id,
                            provisional_name="Other workspace record",
                            record_state="ready",
                            properties={},
                        )
                    )
                    await session.flush()
                    session.add(
                        Observation(
                            id=other_observation_id,
                            workspace_id=other_workspace_id,
                            node_id=other_node_id,
                            kind="photo",
                            actor_account_id=account_id,
                            client_operation_id=uuid.uuid7(),
                            captured_at=captured_at,
                            source_metadata={},
                        )
                    )
                    await session.commit()

                response = await client.get(
                    "/api/v1/review/focus/nodes",
                    params=[
                        ("node_id", str(newest_node_id)),
                        ("node_id", str(representative_node_id)),
                        ("node_id", str(evidence_less_node_id)),
                        ("node_id", str(structural_node_id)),
                        ("node_id", str(archived_node_id)),
                        ("node_id", str(other_node_id)),
                        ("node_id", str(deleted_node_id)),
                        ("node_id", str(newest_node_id)),
                    ],
                )
                assert response.status_code == 200, response.text
                body = response.json()
                assert body["next_cursor"] is None
                assert body["total"] == 3
                assert [slide["node_id"] for slide in body["slides"]] == [
                    str(newest_node_id),
                    str(representative_node_id),
                    str(structural_node_id),
                ]
                assert body["slides"][0]["observation_id"] == str(newest_observation_id)
                assert body["slides"][1]["observation_id"] == str(representative_observation_id)
                assert body["slides"][1]["representative_media_id"] == str(representative_media_id)
                assert body["slides"][2]["observation_id"] == str(structural_observation_id)
                assert body["slides"][2]["node_kind"] == "place"
                assert body["skipped_node_ids"] == [
                    str(evidence_less_node_id),
                    str(archived_node_id),
                    str(other_node_id),
                    str(deleted_node_id),
                ]

                assert (await client.get("/api/v1/review/focus/nodes")).status_code == 422
                too_many = await client.get(
                    "/api/v1/review/focus/nodes",
                    params=[("node_id", str(uuid.uuid4())) for _ in range(51)],
                )
                assert too_many.status_code == 422
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_focus_review_requires_member_authentication(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("focus-review-unauthenticated-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                response = await client.get("/api/v1/review/focus")
                assert response.status_code == 401
    finally:
        await _truncate()
