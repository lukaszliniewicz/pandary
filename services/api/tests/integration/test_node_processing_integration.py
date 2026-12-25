import asyncio
import hashlib
import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AuditEvent,
    IdempotencyRecord,
    IngestionEntry,
    MediaAsset,
    Node,
    NodeKind,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    OutboxEvent,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    UploadSession,
    Workspace,
)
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
    bootstrap = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "node-process@example.test",
            "password": "a long node processing password",
            "workspace_name": "Node processing",
        },
    )
    assert bootstrap.status_code == 201, bootstrap.text
    return (
        {"X-CSRF-Token": bootstrap.json()["csrf_token"]},
        uuid.UUID(bootstrap.json()["workspace"]["id"]),
        uuid.UUID(bootstrap.json()["account"]["id"]),
    )


async def _seed_capture_default(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    lifecycle_state: str = "active",
) -> ProcessingProfileRevision:
    profile = ProcessingProfile(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        stable_key=f"node_process_{uuid.uuid7()}",
        display_name="Node process default",
        is_capture_default=True,
    )
    revision = ProcessingProfileRevision(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        profile_id=profile.id,
        revision=1,
        execution_policy="adaptive",
        lifecycle_state=lifecycle_state,
        resource_policy={},
    )
    session.add_all([profile, revision])
    await session.commit()
    return revision


async def _capture(
    client: httpx.AsyncClient,
    *,
    headers: dict[str, str],
    note: str = "Text-only source observation",
    kind: str = "note",
    expected_upload_count: int = 0,
    processing_intent: str = "none",
) -> tuple[uuid.UUID, uuid.UUID]:
    node_id = uuid.uuid7()
    observation_id = uuid.uuid7()
    accepted = await client.post(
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
                    "kind": kind,
                    "node_kind_key": "item",
                    "note": note,
                    "expected_upload_count": expected_upload_count,
                }
            ],
        },
    )
    assert accepted.status_code == 201, accepted.text
    return node_id, observation_id


async def _run_count(session: AsyncSession, workspace_id: uuid.UUID) -> int:
    return int(
        await session.scalar(
            select(func.count(ProcessingRun.id)).where(ProcessingRun.workspace_id == workspace_id)
        )
        or 0
    )


async def _dispatch_count(session: AsyncSession, workspace_id: uuid.UUID) -> int:
    return int(
        await session.scalar(
            select(func.count(OutboxEvent.id)).where(
                OutboxEvent.workspace_id == workspace_id,
                OutboxEvent.topic == "processing.run",
            )
        )
        or 0
    )


async def _idempotency_count(session: AsyncSession, workspace_id: uuid.UUID) -> int:
    return int(
        await session.scalar(
            select(func.count(IdempotencyRecord.id)).where(
                IdempotencyRecord.workspace_id == workspace_id,
                IdempotencyRecord.scope_key == "node:process",
            )
        )
        or 0
    )


async def _entry_id_for_observation(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    observation_id: uuid.UUID,
) -> uuid.UUID:
    entry_id = await session.scalar(
        select(IngestionEntry.id).where(
            IngestionEntry.workspace_id == workspace_id,
            IngestionEntry.observation_id == observation_id,
        )
    )
    assert entry_id is not None
    return entry_id


def _process_payload(
    observation_id: uuid.UUID,
    *,
    idempotency_key: str,
    context_note: str | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "idempotency_key": idempotency_key,
        "observation_id": str(observation_id),
    }
    if context_note is not None:
        payload["context_note"] = context_note
    return payload


@pytest.mark.asyncio
async def test_node_process_pins_default_is_idempotent_and_preserves_the_node(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-process-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id = await _bootstrap(client)
                node_id, observation_id = await _capture(client, headers=headers)
                async with app.state.session_factory() as session:
                    default_revision = await _seed_capture_default(
                        session, workspace_id=workspace_id
                    )
                    node_before = await session.get(Node, node_id)
                    assert node_before is not None
                    before = (
                        node_before.record_state,
                        node_before.version,
                        node_before.provisional_name,
                        node_before.archived_at,
                        node_before.deleted_at,
                    )

                note = "  Handle cafe\u0301 specimens as one catalogue record.  "
                payload = _process_payload(
                    observation_id,
                    idempotency_key="process-text-observation",
                    context_note=note,
                )
                created = await client.post(
                    f"/api/v1/nodes/{node_id}/process", headers=headers, json=payload
                )
                assert created.status_code == 201, created.text
                body = created.json()
                assert body == {
                    "run_id": body["run_id"],
                    "state": "runnable",
                    "profile_revision_id": str(default_revision.id),
                    "observation_id": str(observation_id),
                    "reused": False,
                }

                replay = await client.post(
                    f"/api/v1/nodes/{node_id}/process", headers=headers, json=payload
                )
                assert replay.status_code == 200, replay.text
                assert replay.json() == {**body, "reused": True}

                changed_key_payload = _process_payload(
                    observation_id,
                    idempotency_key="process-text-observation",
                    context_note="Treat each specimen separately.",
                )
                changed = await client.post(
                    f"/api/v1/nodes/{node_id}/process",
                    headers=headers,
                    json=changed_key_payload,
                )
                assert changed.status_code == 409, changed.text

                active_context_conflict = await client.post(
                    f"/api/v1/nodes/{node_id}/process",
                    headers=headers,
                    json=_process_payload(
                        observation_id,
                        idempotency_key="different-key-different-active-context",
                        context_note="Treat each specimen separately.",
                    ),
                )
                assert active_context_conflict.status_code == 409, active_context_conflict.text
                assert active_context_conflict.json()["detail"] == (
                    "Processing is already active for this record; the new context was not added."
                )
                async with app.state.session_factory() as session:
                    assert await _run_count(session, workspace_id) == 1
                    assert await _dispatch_count(session, workspace_id) == 1
                    assert await _idempotency_count(session, workspace_id) == 1

                active_reuse = await client.post(
                    f"/api/v1/nodes/{node_id}/process",
                    headers=headers,
                    json=_process_payload(
                        observation_id,
                        idempotency_key="different-key-same-active-observation",
                        context_note="Handle café specimens as one catalogue record.",
                    ),
                )
                assert active_reuse.status_code == 200, active_reuse.text
                assert active_reuse.json() == {**body, "reused": True}

                async with app.state.session_factory() as session:
                    profile = await session.get(ProcessingProfile, default_revision.profile_id)
                    assert profile is not None
                    profile.is_capture_default = False
                    await session.commit()

                active_reuse_without_default = await client.post(
                    f"/api/v1/nodes/{node_id}/process",
                    headers=headers,
                    json=_process_payload(
                        observation_id,
                        idempotency_key="different-key-after-default-removed",
                        context_note="Handle café specimens as one catalogue record.",
                    ),
                )
                assert active_reuse_without_default.status_code == 200, (
                    active_reuse_without_default.text
                )
                assert active_reuse_without_default.json() == {**body, "reused": True}

                async with app.state.session_factory() as session:
                    run = await session.get(ProcessingRun, uuid.UUID(body["run_id"]))
                    node_after = await session.get(Node, node_id)
                    assert run is not None and node_after is not None
                    assert run.ingestion_entry_id is None
                    assert run.requested_by_account_id == account_id
                    assert run.input_manifest == {
                        "source": "node_process",
                        "target_node_id": str(node_id),
                        "available_media_types": [],
                        "retry_generation": 0,
                        "context_note": "Handle café specimens as one catalogue record.",
                    }
                    assert (
                        node_after.record_state,
                        node_after.version,
                        node_after.provisional_name,
                        node_after.archived_at,
                        node_after.deleted_at,
                    ) == before
                    assert await _run_count(session, workspace_id) == 1
                    assert await _dispatch_count(session, workspace_id) == 1
                    audits = list(
                        (
                            await session.scalars(
                                select(AuditEvent).where(
                                    AuditEvent.workspace_id == workspace_id,
                                    AuditEvent.action == "node.processing_requested",
                                )
                            )
                        ).all()
                    )
                    assert len(audits) == 1
                    assert audits[0].actor_account_id == account_id
                    assert audits[0].detail == {
                        "target_node_id": str(node_id),
                        "observation_id": str(observation_id),
                        "profile_revision_id": str(default_revision.id),
                        "context_note_present": True,
                        "context_note_length": len(
                            "Handle café specimens as one catalogue record."
                        ),
                    }
                    assert "Handle café specimens" not in json.dumps(audits[0].detail)
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_node_detail_exposes_active_and_latest_server_processing_runs(
    tmp_path: Path,
) -> None:
    """Node detail makes automatic and subsequent manual runs unambiguous."""

    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-detail-processing-summary-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, _ = await _bootstrap(client)
                async with app.state.session_factory() as session:
                    await _seed_capture_default(session, workspace_id=workspace_id)
                node_id, observation_id = await _capture(
                    client,
                    headers=headers,
                    processing_intent="default",
                )

                automatic_detail = await client.get(f"/api/v1/nodes/{node_id}")
                assert automatic_detail.status_code == 200, automatic_detail.text
                automatic_summary = automatic_detail.json()["processing_summary"]
                automatic_active = automatic_summary["active_run"]
                assert automatic_active is not None
                assert automatic_summary["latest_run"] == automatic_active
                assert automatic_active["observation_id"] == str(observation_id)
                assert automatic_active["source"] == "ingestion"
                assert automatic_active["origin"] == "automatic"
                assert automatic_active["state"] == "runnable"
                assert automatic_active["retry_allowed"] is False
                assert automatic_active["requested_at"]
                assert automatic_active["updated_at"]

                automatic_run_id = uuid.UUID(automatic_active["id"])
                async with app.state.session_factory() as session:
                    automatic_run = await session.get(ProcessingRun, automatic_run_id)
                    assert automatic_run is not None
                    terminal_runs = [
                        ProcessingRun(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            profile_revision_id=automatic_run.profile_revision_id,
                            observation_id=observation_id,
                            requested_by_account_id=automatic_run.requested_by_account_id,
                            idempotency_key=f"summary-terminal-{index}-{uuid.uuid7()}",
                            state="failed_permanent" if index == 54 else "succeeded",
                            input_manifest={
                                "source": "rerun",
                                "target_node_id": str(node_id),
                                "source_run_id": str(automatic_run.id),
                            },
                            created_at=datetime.now(UTC) + timedelta(seconds=index + 1),
                            completed_at=datetime.now(UTC) + timedelta(seconds=index + 1),
                        )
                        for index in range(55)
                    ]
                    session.add_all(terminal_runs)
                    await session.commit()

                crowded_detail = await client.get(f"/api/v1/nodes/{node_id}")
                crowded_summary = crowded_detail.json()["processing_summary"]
                assert crowded_summary["active_run"]["id"] == str(automatic_run_id)
                assert crowded_summary["latest_run"]["id"] == str(terminal_runs[-1].id)
                assert crowded_summary["latest_run"]["state"] == "failed_permanent"
                assert crowded_summary["latest_run"]["retry_allowed"] is True

                async with app.state.session_factory() as session:
                    automatic_run = await session.get(ProcessingRun, automatic_run_id)
                    assert automatic_run is not None
                    automatic_run.state = "failed_permanent"
                    automatic_run.completed_at = datetime.now(UTC)
                    automatic_run.failure_code = "test_terminal"
                    await session.commit()

                terminal_detail = await client.get(f"/api/v1/nodes/{node_id}")
                terminal_summary = terminal_detail.json()["processing_summary"]
                assert terminal_summary["active_run"] is None
                assert terminal_summary["latest_run"]["id"] == str(terminal_runs[-1].id)
                assert terminal_summary["latest_run"]["state"] == "failed_permanent"
                assert terminal_summary["latest_run"]["retry_allowed"] is True

                manual = await client.post(
                    f"/api/v1/nodes/{node_id}/process",
                    headers=headers,
                    json=_process_payload(
                        observation_id,
                        idempotency_key="node-detail-manual-processing",
                        context_note="A deliberate manual retry context.",
                    ),
                )
                assert manual.status_code == 201, manual.text
                manual_run_id = manual.json()["run_id"]

                manual_detail = await client.get(f"/api/v1/nodes/{node_id}")
                manual_summary = manual_detail.json()["processing_summary"]
                assert manual_summary["active_run"]["id"] == manual_run_id
                assert manual_summary["latest_run"]["id"] == str(terminal_runs[-1].id)
                assert manual_summary["active_run"]["source"] == "node_process"
                assert manual_summary["active_run"]["origin"] == "manual"
                assert manual_summary["active_run"]["observation_id"] == str(observation_id)
                assert manual_summary["active_run"]["retry_allowed"] is False
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_node_detail_fail_closed_for_active_unrepresented_processing_runs(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-detail-unknown-processing-summary-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id = await _bootstrap(client)
                async with app.state.session_factory() as session:
                    default_revision = await _seed_capture_default(
                        session, workspace_id=workspace_id
                    )
                node_id, observation_id = await _capture(client, headers=headers)

                clean = await client.get(f"/api/v1/nodes/{node_id}")
                assert clean.status_code == 200, clean.text
                clean_summary = clean.json()["processing_summary"]
                assert clean_summary["active_run"] is None
                assert clean_summary["latest_run"] is None
                assert clean_summary["has_unrepresented_active_run"] is False

                async with app.state.session_factory() as session:
                    unknown_run = ProcessingRun(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        profile_revision_id=default_revision.id,
                        observation_id=observation_id,
                        requested_by_account_id=account_id,
                        idempotency_key=f"unknown-source-{uuid.uuid7()}",
                        state="running",
                        input_manifest={
                            "source": "legacy_unknown",
                            "target_node_id": str(node_id),
                        },
                    )
                    session.add(unknown_run)
                    await session.commit()

                unknown_blocked = await client.post(
                    f"/api/v1/nodes/{node_id}/process",
                    headers=headers,
                    json=_process_payload(
                        observation_id,
                        idempotency_key="unknown-source-process-block",
                    ),
                )
                assert unknown_blocked.status_code == 409, unknown_blocked.text
                unknown_detail = await client.get(f"/api/v1/nodes/{node_id}")
                assert unknown_detail.status_code == 200, unknown_detail.text
                unknown_summary = unknown_detail.json()["processing_summary"]
                assert unknown_summary["active_run"] is None
                assert unknown_summary["latest_run"] is None
                assert unknown_summary["has_unrepresented_active_run"] is True

                async with app.state.session_factory() as session:
                    unknown_run = await session.get(ProcessingRun, unknown_run.id)
                    assert unknown_run is not None
                    unknown_run.state = "succeeded"
                    await session.commit()
                    missing_run = ProcessingRun(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        profile_revision_id=default_revision.id,
                        observation_id=observation_id,
                        requested_by_account_id=account_id,
                        idempotency_key=f"missing-source-{uuid.uuid7()}",
                        state="running",
                        input_manifest={"target_node_id": str(node_id)},
                    )
                    session.add(missing_run)
                    await session.commit()

                missing_blocked = await client.post(
                    f"/api/v1/nodes/{node_id}/process",
                    headers=headers,
                    json=_process_payload(
                        observation_id,
                        idempotency_key="missing-source-process-block",
                    ),
                )
                assert missing_blocked.status_code == 409, missing_blocked.text
                missing_detail = await client.get(f"/api/v1/nodes/{node_id}")
                assert missing_detail.status_code == 200, missing_detail.text
                missing_summary = missing_detail.json()["processing_summary"]
                assert missing_summary["active_run"] is None
                assert missing_summary["latest_run"] is None
                assert missing_summary["has_unrepresented_active_run"] is True

                async with app.state.session_factory() as session:
                    missing_run = await session.get(ProcessingRun, missing_run.id)
                    assert missing_run is not None
                    missing_run.state = "succeeded"
                    await session.commit()

                known = await client.post(
                    f"/api/v1/nodes/{node_id}/process",
                    headers=headers,
                    json=_process_payload(
                        observation_id,
                        idempotency_key="known-source-process-allowed",
                    ),
                )
                assert known.status_code == 201, known.text
                known_detail = await client.get(f"/api/v1/nodes/{node_id}")
                assert known_detail.status_code == 200, known_detail.text
                known_summary = known_detail.json()["processing_summary"]
                assert known_summary["active_run"] is not None
                assert known_summary["active_run"]["source"] == "node_process"
                assert known_summary["has_unrepresented_active_run"] is False
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_node_process_rejects_active_ingestion_work_without_persisting_context(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-process-active-ingestion-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id = await _bootstrap(client)
                node_id, observation_id = await _capture(client, headers=headers)
                async with app.state.session_factory() as session:
                    default_revision = await _seed_capture_default(
                        session, workspace_id=workspace_id
                    )
                    entry_id = await _entry_id_for_observation(
                        session,
                        workspace_id=workspace_id,
                        observation_id=observation_id,
                    )
                    session.add(
                        ProcessingRun(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            profile_revision_id=default_revision.id,
                            observation_id=observation_id,
                            ingestion_entry_id=entry_id,
                            requested_by_account_id=account_id,
                            idempotency_key=f"ingestion-active-{uuid.uuid7()}",
                            state="runnable",
                            priority=10,
                            input_manifest={
                                "source": "ingestion",
                                "available_media_types": [],
                                "retry_generation": 0,
                            },
                        )
                    )
                    await session.commit()

                blocked = await client.post(
                    f"/api/v1/nodes/{node_id}/process",
                    headers=headers,
                    json=_process_payload(
                        observation_id,
                        idempotency_key="active-ingestion-new-context",
                        context_note="A new note that must not be attached.",
                    ),
                )
                assert blocked.status_code == 409, blocked.text
                assert blocked.json()["detail"] == (
                    "Processing is already active for this record; the new context was not added."
                )

                async with app.state.session_factory() as session:
                    active_run = await session.scalar(
                        select(ProcessingRun).where(
                            ProcessingRun.workspace_id == workspace_id,
                            ProcessingRun.ingestion_entry_id == entry_id,
                        )
                    )
                    assert active_run is not None
                    assert active_run.input_manifest == {
                        "source": "ingestion",
                        "available_media_types": [],
                        "retry_generation": 0,
                    }
                    assert await _run_count(session, workspace_id) == 1
                    assert await _dispatch_count(session, workspace_id) == 0
                    assert await _idempotency_count(session, workspace_id) == 0
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_node_process_rejects_missing_or_invalid_defaults_without_creating_work(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-process-no-default-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, _ = await _bootstrap(client)
                node_id, observation_id = await _capture(client, headers=headers)

                missing = await client.post(
                    f"/api/v1/nodes/{node_id}/process",
                    headers=headers,
                    json=_process_payload(observation_id, idempotency_key="no-default"),
                )
                assert missing.status_code == 422, missing.text
                assert "No workspace capture default" in missing.json()["detail"]

                async with app.state.session_factory() as session:
                    await _seed_capture_default(
                        session,
                        workspace_id=workspace_id,
                        lifecycle_state="retired",
                    )

                invalid = await client.post(
                    f"/api/v1/nodes/{node_id}/process",
                    headers=headers,
                    json=_process_payload(observation_id, idempotency_key="invalid-default"),
                )
                assert invalid.status_code == 422, invalid.text
                assert "has no active revision" in invalid.json()["detail"]

                async with app.state.session_factory() as session:
                    assert await _run_count(session, workspace_id) == 0
                    assert await _dispatch_count(session, workspace_id) == 0
                    assert await _idempotency_count(session, workspace_id) == 0
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_node_process_requires_declared_upload_coverage(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-process-upload-readiness-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, _ = await _bootstrap(client)
                async with app.state.session_factory() as session:
                    await _seed_capture_default(session, workspace_id=workspace_id)

                missing_node_id, missing_observation_id = await _capture(
                    client,
                    headers=headers,
                    kind="photo",
                    expected_upload_count=1,
                )
                missing_upload = await client.post(
                    f"/api/v1/nodes/{missing_node_id}/process",
                    headers=headers,
                    json=_process_payload(
                        missing_observation_id,
                        idempotency_key="declared-upload-not-created",
                    ),
                )
                assert missing_upload.status_code == 409, missing_upload.text
                assert "Re-upload declared media" in missing_upload.json()["detail"]

                rejected_node_id, rejected_observation_id = await _capture(
                    client,
                    headers=headers,
                    kind="photo",
                    expected_upload_count=1,
                )
                async with app.state.session_factory() as session:
                    rejected_entry_id = await _entry_id_for_observation(
                        session,
                        workspace_id=workspace_id,
                        observation_id=rejected_observation_id,
                    )
                expected_content = b"expected image bytes"
                upload_created = await client.post(
                    "/api/v1/media/uploads",
                    headers=headers,
                    json={
                        "client_upload_id": str(uuid.uuid7()),
                        "ingestion_entry_id": str(rejected_entry_id),
                        "expected_sha256": hashlib.sha256(expected_content).hexdigest(),
                        "expected_size": len(expected_content),
                        "mime_type": "image/jpeg",
                    },
                )
                assert upload_created.status_code == 201, upload_created.text
                rejected_upload_id = uuid.UUID(upload_created.json()["id"])
                bad_content = b"x" * len(expected_content)
                bad_upload = await client.put(
                    upload_created.json()["upload_url"],
                    headers={**headers, "content-length": str(len(bad_content))},
                    content=bad_content,
                )
                assert bad_upload.status_code == 422, bad_upload.text
                async with app.state.session_factory() as session:
                    rejected_session = await session.get(UploadSession, rejected_upload_id)
                    assert rejected_session is not None
                    assert rejected_session.status == "rejected"
                rejected_upload = await client.post(
                    f"/api/v1/nodes/{rejected_node_id}/process",
                    headers=headers,
                    json=_process_payload(
                        rejected_observation_id,
                        idempotency_key="declared-upload-rejected",
                    ),
                )
                assert rejected_upload.status_code == 409, rejected_upload.text
                assert "Re-upload declared media" in rejected_upload.json()["detail"]
                async with app.state.session_factory() as session:
                    assert await _run_count(session, workspace_id) == 0
                    assert await _dispatch_count(session, workspace_id) == 0
                    assert await _idempotency_count(session, workspace_id) == 0

                replacement_content = b"\xff\xd8\xffreplacement image bytes"
                replacement_upload = await client.post(
                    "/api/v1/media/uploads",
                    headers=headers,
                    json={
                        "client_upload_id": str(uuid.uuid7()),
                        "ingestion_entry_id": str(rejected_entry_id),
                        "expected_sha256": hashlib.sha256(replacement_content).hexdigest(),
                        "expected_size": len(replacement_content),
                        "mime_type": "image/jpeg",
                    },
                )
                assert replacement_upload.status_code == 201, replacement_upload.text
                replacement_committed = await client.put(
                    replacement_upload.json()["upload_url"],
                    headers={**headers, "content-length": str(len(replacement_content))},
                    content=replacement_content,
                )
                assert replacement_committed.status_code == 200, replacement_committed.text
                replacement_process = await client.post(
                    f"/api/v1/nodes/{rejected_node_id}/process",
                    headers=headers,
                    json=_process_payload(
                        rejected_observation_id,
                        idempotency_key="declared-upload-replacement",
                    ),
                )
                assert replacement_process.status_code == 201, replacement_process.text
                async with app.state.session_factory() as session:
                    assert await _run_count(session, workspace_id) == 1
                    assert await _dispatch_count(session, workspace_id) == 1
                    assert await _idempotency_count(session, workspace_id) == 1

                expired_node_id, expired_observation_id = await _capture(
                    client,
                    headers=headers,
                    kind="photo",
                    expected_upload_count=1,
                )
                async with app.state.session_factory() as session:
                    expired_entry_id = await _entry_id_for_observation(
                        session,
                        workspace_id=workspace_id,
                        observation_id=expired_observation_id,
                    )
                    session.add(
                        UploadSession(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            client_upload_id=uuid.uuid7(),
                            ingestion_entry_id=expired_entry_id,
                            expected_sha256="b" * 64,
                            expected_size=1,
                            committed_size=0,
                            mime_type="image/jpeg",
                            temporary_storage_key=f"expired-node-process-{uuid.uuid7()}",
                            status="expired",
                            expires_at=datetime.now(UTC) - timedelta(seconds=1),
                        )
                    )
                    await session.commit()
                expired_upload = await client.post(
                    f"/api/v1/nodes/{expired_node_id}/process",
                    headers=headers,
                    json=_process_payload(
                        expired_observation_id,
                        idempotency_key="declared-upload-expired",
                    ),
                )
                assert expired_upload.status_code == 409, expired_upload.text
                assert "Re-upload declared media" in expired_upload.json()["detail"]

                async with app.state.session_factory() as session:
                    assert await _run_count(session, workspace_id) == 1
                    assert await _dispatch_count(session, workspace_id) == 1
                    assert await _idempotency_count(session, workspace_id) == 1
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_node_process_validates_lineage_workspace_and_media_before_creating_a_run(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-process-validation-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id = await _bootstrap(client)
                direct_node_id, direct_observation_id = await _capture(client, headers=headers)
                _other_node_id, other_observation_id = await _capture(client, headers=headers)
                media_node_id, media_observation_id = await _capture(client, headers=headers)
                async with app.state.session_factory() as session:
                    await _seed_capture_default(session, workspace_id=workspace_id)
                    direct_node = await session.get(Node, direct_node_id)
                    assert direct_node is not None
                    other_workspace = Workspace(
                        id=uuid.uuid7(),
                        owner_account_id=account_id,
                        name="Other node-process workspace",
                        slug=f"other-node-process-{uuid.uuid7()}",
                    )
                    other_kind = NodeKind(
                        id=uuid.uuid7(),
                        workspace_id=other_workspace.id,
                        stable_key="item",
                        display_name="Item",
                        settings={},
                    )
                    session.add(other_workspace)
                    await session.flush()
                    session.add(other_kind)
                    await session.flush()
                    other_workspace_node = Node(
                        id=uuid.uuid7(),
                        workspace_id=other_workspace.id,
                        kind_id=other_kind.id,
                        created_by_account_id=account_id,
                        properties={},
                        record_state="captured",
                    )
                    linked_node = Node(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        kind_id=direct_node.kind_id,
                        created_by_account_id=account_id,
                        properties={},
                        record_state="captured",
                    )
                    pending_media = MediaAsset(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        sha256="a" * 64,
                        storage_key=f"pending-node-process-{uuid.uuid7()}",
                        mime_type="image/jpeg",
                        byte_size=1,
                        status="pending",
                        derivation={},
                    )
                    session.add_all(
                        [
                            other_workspace_node,
                            linked_node,
                            ObservationNodeLink(
                                workspace_id=workspace_id,
                                observation_id=direct_observation_id,
                                node_id=linked_node.id,
                                role="later",
                                source_kind="user",
                            ),
                            pending_media,
                            ObservationMedia(
                                workspace_id=workspace_id,
                                observation_id=media_observation_id,
                                media_asset_id=pending_media.id,
                                role="original",
                                position=0,
                            ),
                        ]
                    )
                    await session.commit()

                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as anonymous_client:
                    unauthenticated = await anonymous_client.post(
                        f"/api/v1/nodes/{direct_node_id}/process",
                        json=_process_payload(
                            direct_observation_id,
                            idempotency_key="unauthenticated-node-process",
                        ),
                    )
                assert unauthenticated.status_code == 401, unauthenticated.text
                missing_csrf = await client.post(
                    f"/api/v1/nodes/{direct_node_id}/process",
                    json=_process_payload(
                        direct_observation_id,
                        idempotency_key="missing-node-process-csrf",
                    ),
                )
                assert missing_csrf.status_code == 403, missing_csrf.text
                other_workspace_node_result = await client.post(
                    f"/api/v1/nodes/{other_workspace_node.id}/process",
                    headers=headers,
                    json=_process_payload(
                        direct_observation_id,
                        idempotency_key="other-workspace-node",
                    ),
                )
                assert other_workspace_node_result.status_code == 404, (
                    other_workspace_node_result.text
                )

                wrong_lineage = await client.post(
                    f"/api/v1/nodes/{direct_node_id}/process",
                    headers=headers,
                    json=_process_payload(
                        other_observation_id, idempotency_key="wrong-observation-lineage"
                    ),
                )
                assert wrong_lineage.status_code == 422, wrong_lineage.text
                hidden_workspace = await client.post(
                    f"/api/v1/nodes/{uuid.uuid7()}/process",
                    headers=headers,
                    json=_process_payload(
                        direct_observation_id, idempotency_key="unknown-workspace-node"
                    ),
                )
                assert hidden_workspace.status_code == 404, hidden_workspace.text
                pending_media_result = await client.post(
                    f"/api/v1/nodes/{media_node_id}/process",
                    headers=headers,
                    json=_process_payload(
                        media_observation_id, idempotency_key="pending-observation-media"
                    ),
                )
                assert pending_media_result.status_code == 409, pending_media_result.text

                linked = await client.post(
                    f"/api/v1/nodes/{linked_node.id}/process",
                    headers=headers,
                    json=_process_payload(
                        direct_observation_id, idempotency_key="active-lineage-link"
                    ),
                )
                assert linked.status_code == 201, linked.text

                async with app.state.session_factory() as session:
                    linked_run = await session.get(
                        ProcessingRun, uuid.UUID(linked.json()["run_id"])
                    )
                    assert linked_run is not None
                    linked_run.state = "needs_review"
                    await session.commit()

                reprocessed_captured_node = await client.post(
                    f"/api/v1/nodes/{linked_node.id}/process",
                    headers=headers,
                    json=_process_payload(
                        direct_observation_id, idempotency_key="captured-after-terminal-run"
                    ),
                )
                assert reprocessed_captured_node.status_code == 201, reprocessed_captured_node.text

                async with app.state.session_factory() as session:
                    reprocessed_run = await session.get(
                        ProcessingRun,
                        uuid.UUID(reprocessed_captured_node.json()["run_id"]),
                    )
                    linked_node_after = await session.get(Node, linked_node.id)
                    assert reprocessed_run is not None and linked_node_after is not None
                    reprocessed_run.state = "needs_review"
                    linked_node_after.record_state = "needs_review"
                    await session.commit()

                completed_node = await client.post(
                    f"/api/v1/nodes/{linked_node.id}/process",
                    headers=headers,
                    json=_process_payload(
                        direct_observation_id, idempotency_key="needs-review-node"
                    ),
                )
                assert completed_node.status_code == 409, completed_node.text

                async with app.state.session_factory() as session:
                    assert await _run_count(session, workspace_id) == 2
                    assert await _dispatch_count(session, workspace_id) == 2
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_node_process_allows_only_direct_later_user_observations_for_reviewable_nodes(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-process-later-evidence-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id = await _bootstrap(client)
                async with app.state.session_factory() as session:
                    await _seed_capture_default(session, workspace_id=workspace_id)

                ready_node_id, ready_origin_id = await _capture(client, headers=headers)
                review_node_id, review_origin_id = await _capture(client, headers=headers)
                _sibling_node_id, sibling_observation_id = await _capture(client, headers=headers)

                ready_later_id = uuid.uuid7()
                ready_append = await client.post(
                    f"/api/v1/nodes/{ready_node_id}/observations",
                    headers=headers,
                    json={
                        "observation_id": str(ready_later_id),
                        "client_operation_id": str(uuid.uuid7()),
                        "raw_user_text": "A later user observation for a ready record.",
                    },
                )
                assert ready_append.status_code == 200, ready_append.text

                captured_ready_detail = await client.get(
                    f"/api/v1/nodes/{ready_node_id}", headers=headers
                )
                assert captured_ready_detail.status_code == 200, captured_ready_detail.text
                captured_flags = {
                    item["id"]: item["processing_eligible"]
                    for item in captured_ready_detail.json()["observations"]
                }
                assert captured_flags[str(ready_origin_id)] is True
                assert captured_flags[str(ready_later_id)] is True

                review_later_id = uuid.uuid7()
                review_append = await client.post(
                    f"/api/v1/nodes/{review_node_id}/observations",
                    headers=headers,
                    json={
                        "observation_id": str(review_later_id),
                        "client_operation_id": str(uuid.uuid7()),
                        "raw_user_text": "A later user observation for a record in review.",
                    },
                )
                assert review_append.status_code == 200, review_append.text

                foreign_workspace_id = uuid.uuid7()
                foreign_observation_id = uuid.uuid7()
                foreign_operation_id = uuid.uuid7()
                structural_node_id = uuid.uuid7()
                structural_observation_id = uuid.uuid7()
                shared_observation_id = uuid.uuid7()
                wrong_source_observation_id = uuid.uuid7()
                archived_node_id, archived_observation_id = await _capture(client, headers=headers)
                deleted_node_id, deleted_observation_id = await _capture(client, headers=headers)
                now = datetime.now(UTC)
                async with app.state.session_factory() as session:
                    ready_node = await session.get(Node, ready_node_id)
                    review_node = await session.get(Node, review_node_id)
                    archived_node = await session.get(Node, archived_node_id)
                    deleted_node = await session.get(Node, deleted_node_id)
                    assert ready_node is not None
                    assert review_node is not None
                    assert archived_node is not None
                    assert deleted_node is not None
                    ready_node.record_state = "ready"
                    review_node.record_state = "needs_review"
                    archived_node.record_state = "ready"
                    archived_node.archived_at = now
                    deleted_node.record_state = "ready"
                    deleted_node.deleted_at = now

                    session.add(
                        Workspace(
                            id=foreign_workspace_id,
                            owner_account_id=account_id,
                            name="Foreign observation workspace",
                            slug=f"foreign-observation-{foreign_workspace_id.hex}",
                        )
                    )
                    await session.flush()
                    session.add(
                        ObservationNodeLink(
                            workspace_id=workspace_id,
                            observation_id=sibling_observation_id,
                            node_id=ready_node_id,
                            role="later",
                            source_kind="user",
                        )
                    )
                    session.add_all(
                        [
                            Observation(
                                id=wrong_source_observation_id,
                                workspace_id=workspace_id,
                                node_id=ready_node_id,
                                kind="note",
                                raw_user_text="Later link from a non-user source.",
                                barcode_value=None,
                                actor_account_id=account_id,
                                client_operation_id=uuid.uuid7(),
                                captured_at=None,
                                received_at=now,
                            ),
                            ObservationNodeLink(
                                workspace_id=workspace_id,
                                observation_id=wrong_source_observation_id,
                                node_id=ready_node_id,
                                role="later",
                                source_kind="capture",
                            ),
                            Observation(
                                id=shared_observation_id,
                                workspace_id=workspace_id,
                                node_id=ready_node_id,
                                kind="note",
                                raw_user_text="A merged observation is not a later user source.",
                                barcode_value=None,
                                actor_account_id=account_id,
                                client_operation_id=uuid.uuid7(),
                                captured_at=None,
                                received_at=now,
                            ),
                            ObservationNodeLink(
                                workspace_id=workspace_id,
                                observation_id=shared_observation_id,
                                node_id=ready_node_id,
                                role="merged",
                                source_kind="lineage",
                            ),
                            Observation(
                                id=foreign_observation_id,
                                workspace_id=foreign_workspace_id,
                                node_id=None,
                                kind="note",
                                raw_user_text="Foreign workspace observation.",
                                barcode_value=None,
                                actor_account_id=account_id,
                                client_operation_id=foreign_operation_id,
                                captured_at=None,
                                received_at=now,
                            ),
                        ]
                    )
                    structural_kind = NodeKind(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="node_process_structural_test",
                        display_name="Structural test node",
                        is_structural=True,
                        settings={},
                    )
                    session.add(structural_kind)
                    await session.flush()
                    structural_node = Node(
                        id=structural_node_id,
                        workspace_id=workspace_id,
                        kind_id=structural_kind.id,
                        created_by_account_id=account_id,
                        record_state="ready",
                        properties={},
                    )
                    session.add_all(
                        [
                            structural_node,
                            Observation(
                                id=structural_observation_id,
                                workspace_id=workspace_id,
                                node_id=structural_node_id,
                                kind="note",
                                raw_user_text="Direct later observation for a structural node.",
                                barcode_value=None,
                                actor_account_id=account_id,
                                client_operation_id=uuid.uuid7(),
                                captured_at=None,
                                received_at=now,
                            ),
                            ObservationNodeLink(
                                workspace_id=workspace_id,
                                observation_id=structural_observation_id,
                                node_id=structural_node_id,
                                role="later",
                                source_kind="user",
                            ),
                        ]
                    )
                    await session.commit()

                async def observation_processing_flags(node_id: uuid.UUID) -> dict[str, bool]:
                    detail = await client.get(f"/api/v1/nodes/{node_id}", headers=headers)
                    assert detail.status_code == 200, detail.text
                    return {
                        item["id"]: item["processing_eligible"]
                        for item in detail.json()["observations"]
                    }

                ready_flags = await observation_processing_flags(ready_node_id)
                assert ready_flags[str(ready_later_id)] is True
                assert ready_flags[str(ready_origin_id)] is False
                assert ready_flags[str(shared_observation_id)] is False
                assert ready_flags[str(sibling_observation_id)] is False
                assert ready_flags[str(wrong_source_observation_id)] is False
                review_flags = await observation_processing_flags(review_node_id)
                assert review_flags[str(review_later_id)] is True
                assert review_flags[str(review_origin_id)] is False
                # A place's own later evidence is processable like any record's.
                structural_flags = await observation_processing_flags(structural_node_id)
                assert structural_flags[str(structural_observation_id)] is True
                archived_flags = await observation_processing_flags(archived_node_id)
                assert archived_flags[str(archived_observation_id)] is False

                for node_id, observation_id, idempotency_key in (
                    (ready_node_id, ready_later_id, "ready-later-user-observation"),
                    (review_node_id, review_later_id, "review-later-user-observation"),
                    (structural_node_id, structural_observation_id, "ready-structural-node"),
                ):
                    queued = await client.post(
                        f"/api/v1/nodes/{node_id}/process",
                        headers=headers,
                        json=_process_payload(
                            observation_id,
                            idempotency_key=idempotency_key,
                        ),
                    )
                    assert queued.status_code == 201, queued.text
                    assert queued.json()["observation_id"] == str(observation_id)
                    async with app.state.session_factory() as session:
                        run = await session.get(ProcessingRun, uuid.UUID(queued.json()["run_id"]))
                        assert run is not None
                        assert run.observation_id == observation_id
                        assert run.input_manifest["target_node_id"] == str(node_id)

                denied_cases = (
                    (ready_node_id, ready_origin_id, "ready-origin-observation", 409),
                    (ready_node_id, shared_observation_id, "ready-shared-observation", 409),
                    (ready_node_id, sibling_observation_id, "ready-sibling-link", 409),
                    (ready_node_id, wrong_source_observation_id, "ready-non-user-link", 409),
                    (archived_node_id, archived_observation_id, "ready-archived-node", 409),
                    (deleted_node_id, deleted_observation_id, "ready-deleted-node", 409),
                    (ready_node_id, foreign_observation_id, "ready-foreign-observation", 422),
                )
                for node_id, observation_id, idempotency_key, expected_status in denied_cases:
                    denied = await client.post(
                        f"/api/v1/nodes/{node_id}/process",
                        headers=headers,
                        json=_process_payload(
                            observation_id,
                            idempotency_key=idempotency_key,
                        ),
                    )
                    assert denied.status_code == expected_status, denied.text

                async with app.state.session_factory() as session:
                    assert await _run_count(session, workspace_id) == 3
                    assert await _dispatch_count(session, workspace_id) == 3
                    ready_node = await session.get(Node, ready_node_id)
                    review_node = await session.get(Node, review_node_id)
                    assert ready_node is not None and ready_node.record_state == "ready"
                    assert review_node is not None and review_node.record_state == "needs_review"
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_node_process_concurrent_keys_reuse_one_active_run_and_one_dispatch(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-process-concurrency-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, _ = await _bootstrap(client)
                node_id, observation_id = await _capture(client, headers=headers)
                async with app.state.session_factory() as session:
                    await _seed_capture_default(session, workspace_id=workspace_id)

                responses = await asyncio.gather(
                    *(
                        client.post(
                            f"/api/v1/nodes/{node_id}/process",
                            headers=headers,
                            json=_process_payload(observation_id, idempotency_key=idempotency_key),
                        )
                        for idempotency_key in ("concurrent-key-a", "concurrent-key-b")
                    )
                )
                assert sorted(response.status_code for response in responses) == [200, 201]
                assert len({response.json()["run_id"] for response in responses}) == 1
                assert sorted(response.json()["reused"] for response in responses) == [False, True]

                async with app.state.session_factory() as session:
                    assert await _run_count(session, workspace_id) == 1
                    assert await _dispatch_count(session, workspace_id) == 1
    finally:
        await _truncate()
