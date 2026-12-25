import os
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AuditEvent,
    IngestionBatch,
    Node,
    OutboxEvent,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    Workspace,
    WorkspaceMember,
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


async def _seed_profile(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    stable_key: str,
    lifecycle_state: str,
    capture_default: bool = False,
) -> tuple[ProcessingProfile, ProcessingProfileRevision]:
    profile = ProcessingProfile(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        stable_key=stable_key,
        display_name=stable_key.replace("_", " ").title(),
        is_capture_default=capture_default,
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
    return profile, revision


def _capture_payload(
    *,
    intent: str | None = None,
    revision_id: uuid.UUID | None = None,
) -> dict[str, object]:
    payload: dict[str, object] = {
        "id": str(uuid.uuid7()),
        "client_operation_id": str(uuid.uuid7()),
        "mode": "loose_item",
        "entries": [
            {
                "id": str(uuid.uuid7()),
                "client_entry_id": str(uuid.uuid7()),
                "node_id": str(uuid.uuid7()),
                "observation_id": str(uuid.uuid7()),
                "kind": "note",
                "node_kind_key": "item",
                "note": "Default-capture processing regression coverage",
                "expected_upload_count": 0,
            }
        ],
    }
    if intent is not None:
        payload["processing_intent"] = intent
    if revision_id is not None:
        payload["processing_profile_revision_id"] = str(revision_id)
    return payload


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], uuid.UUID, uuid.UUID]:
    bootstrap = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "capture-defaults@example.test",
            "password": "a long capture defaults password",
            "workspace_name": "Capture defaults",
        },
    )
    assert bootstrap.status_code == 201, bootstrap.text
    return (
        {"X-CSRF-Token": bootstrap.json()["csrf_token"]},
        uuid.UUID(bootstrap.json()["workspace"]["id"]),
        uuid.UUID(bootstrap.json()["account"]["id"]),
    )


@pytest.mark.asyncio
async def test_default_and_pinned_capture_intents_resolve_exact_revisions_before_writes(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("capture-defaults-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, _ = await _bootstrap(client)
                async with app.state.session_factory() as session:
                    default_profile, default_revision = await _seed_profile(
                        session,
                        workspace_id=workspace_id,
                        stable_key="fast_capture",
                        lifecycle_state="active",
                        capture_default=True,
                    )
                    _, pinned_revision = await _seed_profile(
                        session,
                        workspace_id=workspace_id,
                        stable_key="forensic_capture",
                        lifecycle_state="active",
                    )
                    await session.commit()

                default_payload = _capture_payload(intent="default")
                accepted = await client.post(
                    "/api/v1/ingestion-batches",
                    headers={**headers, "Idempotency-Key": "capture-default-replay"},
                    json=default_payload,
                )
                assert accepted.status_code == 201, accepted.text
                assert accepted.json()["processing_profile_revision_id"] == str(default_revision.id)
                replay = await client.post(
                    "/api/v1/ingestion-batches",
                    headers={**headers, "Idempotency-Key": "capture-default-replay"},
                    json=default_payload,
                )
                assert replay.status_code == 201, replay.text
                assert replay.json() == accepted.json()

                none = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json=_capture_payload(intent="none"),
                )
                assert none.status_code == 201, none.text
                assert none.json()["processing_profile_revision_id"] is None

                pinned = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json=_capture_payload(revision_id=pinned_revision.id),
                )
                assert pinned.status_code == 201, pinned.text
                assert pinned.json()["processing_profile_revision_id"] == str(pinned_revision.id)

                async with app.state.session_factory() as session:
                    runs = list(
                        (
                            await session.scalars(
                                select(ProcessingRun)
                                .where(ProcessingRun.workspace_id == workspace_id)
                                .order_by(ProcessingRun.created_at, ProcessingRun.id)
                            )
                        ).all()
                    )
                    assert [run.profile_revision_id for run in runs] == [
                        default_revision.id,
                        pinned_revision.id,
                    ]
                    processing_events = int(
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == workspace_id,
                                OutboxEvent.topic == "processing.run",
                            )
                        )
                        or 0
                    )
                    assert processing_events == 2
                    batch_count = int(
                        await session.scalar(
                            select(func.count(IngestionBatch.id)).where(
                                IngestionBatch.workspace_id == workspace_id
                            )
                        )
                        or 0
                    )
                    node_count = int(
                        await session.scalar(
                            select(func.count(Node.id)).where(Node.workspace_id == workspace_id)
                        )
                        or 0
                    )

                for intent, revision_id in [
                    ("pinned", None),
                    ("none", default_revision.id),
                    ("default", default_revision.id),
                ]:
                    invalid = await client.post(
                        "/api/v1/ingestion-batches",
                        headers=headers,
                        json=_capture_payload(intent=intent, revision_id=revision_id),
                    )
                    assert invalid.status_code == 422, invalid.text

                async with app.state.session_factory() as session:
                    assert (
                        int(
                            await session.scalar(
                                select(func.count(IngestionBatch.id)).where(
                                    IngestionBatch.workspace_id == workspace_id
                                )
                            )
                            or 0
                        )
                        == batch_count
                    )
                    assert (
                        int(
                            await session.scalar(
                                select(func.count(Node.id)).where(Node.workspace_id == workspace_id)
                            )
                            or 0
                        )
                        == node_count
                    )
                    stored_default = await session.get(ProcessingProfile, default_profile.id)
                    assert stored_default is not None
                    stored_default.is_capture_default = False
                    await session.commit()

                missing_default = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json=_capture_payload(intent="default"),
                )
                assert missing_default.status_code == 201, missing_default.text
                assert missing_default.json()["processing_profile_revision_id"] is None
                async with app.state.session_factory() as session:
                    stored_default = await session.get(ProcessingProfile, default_profile.id)
                    stored_revision = await session.get(
                        ProcessingProfileRevision, default_revision.id
                    )
                    assert stored_default is not None and stored_revision is not None
                    stored_default.is_capture_default = True
                    stored_revision.lifecycle_state = "retired"
                    await session.commit()

                inactive_default = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json=_capture_payload(intent="default"),
                )
                assert inactive_default.status_code == 422, inactive_default.text
                assert "has no active revision" in inactive_default.json()["detail"]
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_activation_selects_first_default_and_admin_switch_is_atomic_and_workspace_scoped(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("capture-default-switch-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id = await _bootstrap(client)
                async with app.state.session_factory() as session:
                    active_profile, _active_revision = await _seed_profile(
                        session,
                        workspace_id=workspace_id,
                        stable_key="first_active",
                        lifecycle_state="active",
                    )
                    tested_profile, tested_revision = await _seed_profile(
                        session,
                        workspace_id=workspace_id,
                        stable_key="candidate",
                        lifecycle_state="tested",
                    )
                    foreign_workspace = Workspace(
                        id=uuid.uuid7(),
                        owner_account_id=account_id,
                        name="Other workspace",
                        slug="other-workspace",
                    )
                    foreign_profile = ProcessingProfile(
                        id=uuid.uuid7(),
                        workspace_id=foreign_workspace.id,
                        stable_key="foreign",
                        display_name="Foreign",
                    )
                    foreign_revision = ProcessingProfileRevision(
                        id=uuid.uuid7(),
                        workspace_id=foreign_workspace.id,
                        profile_id=foreign_profile.id,
                        revision=1,
                        execution_policy="adaptive",
                        lifecycle_state="active",
                        resource_policy={},
                    )
                    member_workspace = Workspace(
                        id=uuid.uuid7(),
                        owner_account_id=account_id,
                        name="Member capture defaults",
                        slug="member-capture-defaults",
                    )
                    member_profile, _member_revision = await _seed_profile(
                        session,
                        workspace_id=member_workspace.id,
                        stable_key="member_profile",
                        lifecycle_state="active",
                    )
                    session.add_all(
                        [
                            foreign_workspace,
                            foreign_profile,
                            foreign_revision,
                            member_workspace,
                            WorkspaceMember(
                                id=uuid.uuid7(),
                                workspace_id=member_workspace.id,
                                account_id=account_id,
                                role="member",
                            ),
                        ]
                    )
                    await session.commit()

                missing_csrf = await client.post(
                    f"/api/v1/processing-profiles/{active_profile.id}/capture-default"
                )
                assert missing_csrf.status_code == 403
                activated = await client.post(
                    f"/api/v1/processing-profiles/{tested_profile.id}/revisions/{tested_revision.id}/activate",
                    headers=headers,
                )
                assert activated.status_code == 200, activated.text
                profiles_after_activation = await client.get("/api/v1/processing-profiles")
                assert profiles_after_activation.status_code == 200
                selected_after_activation = {
                    profile["id"]: profile["is_capture_default"]
                    for profile in profiles_after_activation.json()
                }
                assert selected_after_activation == {
                    str(active_profile.id): False,
                    str(tested_profile.id): True,
                }

                switched = await client.post(
                    f"/api/v1/processing-profiles/{active_profile.id}/capture-default",
                    headers=headers,
                )
                assert switched.status_code == 200, switched.text
                assert switched.json()["is_capture_default"] is True
                foreign = await client.post(
                    f"/api/v1/processing-profiles/{foreign_profile.id}/capture-default",
                    headers=headers,
                )
                assert foreign.status_code == 404
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as member:
                    login = await member.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "capture-defaults@example.test",
                            "password": "a long capture defaults password",
                            "workspace_slug": member_workspace.slug,
                        },
                    )
                    assert login.status_code == 200, login.text
                    forbidden = await member.post(
                        f"/api/v1/processing-profiles/{member_profile.id}/capture-default",
                        headers={"X-CSRF-Token": login.json()["csrf_token"]},
                    )
                    assert forbidden.status_code == 403

                async with app.state.session_factory() as session:
                    selected = list(
                        (
                            await session.scalars(
                                select(ProcessingProfile).where(
                                    ProcessingProfile.workspace_id == workspace_id,
                                    ProcessingProfile.is_capture_default.is_(True),
                                )
                            )
                        ).all()
                    )
                    assert [profile.id for profile in selected] == [active_profile.id]
                    audits = list(
                        (
                            await session.scalars(
                                select(AuditEvent).where(
                                    AuditEvent.workspace_id == workspace_id,
                                    AuditEvent.action == "processing_profile.capture_default_set",
                                )
                            )
                        ).all()
                    )
                    assert audits[-1].detail == {
                        "old_profile_id": str(tested_profile.id),
                        "new_profile_id": str(active_profile.id),
                    }
    finally:
        await _truncate()
