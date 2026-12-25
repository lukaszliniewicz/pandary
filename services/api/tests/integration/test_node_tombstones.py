import asyncio
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

import pandary.api.nodes as nodes_api
from pandary.config import Settings
from pandary.db.models import (
    AuditEvent,
    CatalogueDocument,
    ChangeEvent,
    IngestionBatch,
    MediaAsset,
    Node,
    NodeLineageEvent,
    NodeLineageMember,
    NodeTombstone,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    OutboxEvent,
    PrintJob,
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


async def _bootstrap(
    client: httpx.AsyncClient,
    *,
    email: str,
    workspace_name: str,
) -> tuple[dict[str, str], uuid.UUID, uuid.UUID]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": email,
            "password": "a long tombstone integration password",
            "workspace_name": workspace_name,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return (
        {"X-CSRF-Token": body["csrf_token"]},
        uuid.UUID(body["workspace"]["id"]),
        uuid.UUID(body["account"]["id"]),
    )


async def _create_node(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    name: str,
) -> dict[str, Any]:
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
    return cast(dict[str, Any], response.json())


async def _seed_media_evidence(
    app: FastAPI,
    *,
    workspace_id: uuid.UUID,
    account_id: uuid.UUID,
    node_id: uuid.UUID,
) -> tuple[uuid.UUID, uuid.UUID]:
    observation_id = uuid.uuid7()
    media_id = uuid.uuid7()
    async with app.state.session_factory() as session:
        session.add(
            Observation(
                id=observation_id,
                workspace_id=workspace_id,
                kind="photo",
                actor_account_id=account_id,
                client_operation_id=uuid.uuid7(),
                source_metadata={},
            )
        )
        session.add(
            ObservationNodeLink(
                workspace_id=workspace_id,
                observation_id=observation_id,
                node_id=node_id,
                role="origin",
                source_kind="capture",
            )
        )
        session.add(
            MediaAsset(
                id=media_id,
                workspace_id=workspace_id,
                sha256="a" * 64,
                storage_key=f"integration/tombstone/{media_id}",
                mime_type="image/jpeg",
                byte_size=4,
                status="available",
                derivation={},
                available_at=datetime.now(UTC),
            )
        )
        session.add(
            ObservationMedia(
                workspace_id=workspace_id,
                observation_id=observation_id,
                media_asset_id=media_id,
                role="original",
                position=0,
            )
        )
        await session.commit()
    return observation_id, media_id


async def _seed_second_workspace(app: FastAPI, *, owner_id: uuid.UUID) -> uuid.UUID:
    workspace_id = uuid.uuid7()
    async with app.state.session_factory() as session:
        session.add(
            Workspace(
                id=workspace_id,
                owner_account_id=owner_id,
                name="Second tombstone workspace",
                slug="second-tombstone-workspace",
            )
        )
        await session.flush()
        session.add(
            WorkspaceMember(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                account_id=owner_id,
                role="owner",
            )
        )
        await seed_workspace_defaults(session, workspace_id)
        await session.commit()
    return workspace_id


async def _login_second_workspace(
    client: httpx.AsyncClient,
) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login",
        json={
            "email": "tombstone@example.test",
            "password": "a long tombstone integration password",
            "workspace_slug": "second-tombstone-workspace",
            "client_kind": "web",
            "device": {
                "id": str(uuid.uuid7()),
                "display_name": "Second tombstone browser",
                "platform": "web",
                "app_version": "integration-test",
                "api_version": "v1",
            },
        },
    )
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


def _lifecycle_request(
    *, expected_version: int, operation_id: uuid.UUID
) -> tuple[dict[str, str], dict[str, str | int]]:
    return (
        {"Idempotency-Key": str(operation_id)},
        {"expected_version": expected_version, "operation_id": str(operation_id)},
    )


async def _node_tombstone_snapshot(
    app: FastAPI,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
) -> dict[str, Any]:
    async with app.state.session_factory() as session:
        node = await session.scalar(
            select(Node).where(Node.workspace_id == workspace_id, Node.id == node_id)
        )
        tombstones = list(
            (
                await session.scalars(
                    select(NodeTombstone)
                    .where(
                        NodeTombstone.workspace_id == workspace_id,
                        NodeTombstone.node_id == node_id,
                    )
                    .order_by(NodeTombstone.deletion_version)
                )
            ).all()
        )
        document = await session.scalar(
            select(CatalogueDocument).where(
                CatalogueDocument.workspace_id == workspace_id,
                CatalogueDocument.node_id == node_id,
            )
        )
        change_ids = (
            await session.scalars(
                select(ChangeEvent.sequence)
                .where(
                    ChangeEvent.workspace_id == workspace_id,
                    ChangeEvent.entity_id == node_id,
                )
                .order_by(ChangeEvent.sequence)
            )
        ).all()
        audit_ids = (
            await session.scalars(
                select(AuditEvent.id)
                .where(
                    AuditEvent.workspace_id == workspace_id,
                    AuditEvent.subject_id == node_id,
                )
                .order_by(AuditEvent.id)
            )
        ).all()
        outbox_ids = (
            await session.scalars(
                select(OutboxEvent.id)
                .where(
                    OutboxEvent.workspace_id == workspace_id,
                    OutboxEvent.aggregate_type == "node",
                    OutboxEvent.aggregate_id == node_id,
                )
                .order_by(OutboxEvent.id)
            )
        ).all()
        return {
            "node": None if node is None else (node.version, node.deleted_at),
            "tombstones": tuple(
                (
                    tombstone.id,
                    tombstone.state,
                    tombstone.deleted_at,
                    tombstone.deletion_version,
                    tombstone.restored_at,
                    tombstone.restoration_version,
                )
                for tombstone in tombstones
            ),
            "document_source_version": None if document is None else document.source_version,
            "change_ids": tuple(change_ids),
            "audit_ids": tuple(audit_ids),
            "outbox_ids": tuple(outbox_ids),
        }


@pytest.mark.asyncio
async def test_tombstone_hides_node_preserves_evidence_and_replays_exactly(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-tombstone-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            tombstone_operation = app.openapi()["paths"]["/api/v1/nodes/{node_id}/tombstone"][
                "post"
            ]
            restore_operation = app.openapi()["paths"]["/api/v1/nodes/{node_id}/restore-deleted"][
                "post"
            ]
            for operation in (tombstone_operation, restore_operation):
                parameter_locations = {
                    (parameter["name"], parameter["in"]) for parameter in operation["parameters"]
                }
                assert parameter_locations >= {
                    ("node_id", "path"),
                    ("expected_version", "query"),
                    ("operation_id", "query"),
                    ("Idempotency-Key", "header"),
                }
                assert operation["responses"]["200"]["content"]["application/json"]["schema"][
                    "$ref"
                ].endswith("/TombstoneReceipt")
                assert "requestBody" not in operation

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, owner_id = await _bootstrap(
                    client,
                    email="tombstone@example.test",
                    workspace_name="Tombstone contract",
                )
                node = await _create_node(client, headers, name="Evidence survives tombstoning")
                node_id = uuid.UUID(str(node["id"]))
                observation_id, media_id = await _seed_media_evidence(
                    app,
                    workspace_id=workspace_id,
                    account_id=owner_id,
                    node_id=node_id,
                )

                unauthenticated = await client.post(
                    f"/api/v1/nodes/{node_id}/tombstone",
                    params={"expected_version": 1},
                )
                assert unauthenticated.status_code == 403

                operation_id = uuid.uuid7()
                operation_headers, operation_params = _lifecycle_request(
                    expected_version=1,
                    operation_id=operation_id,
                )
                deleted = await client.post(
                    f"/api/v1/nodes/{node_id}/tombstone",
                    headers={**headers, **operation_headers},
                    params=operation_params,
                )
                assert deleted.status_code == 200, deleted.text
                deleted_body = deleted.json()
                assert set(deleted_body) == {
                    "tombstone_id",
                    "node_id",
                    "state",
                    "deleted_at",
                    "deletion_version",
                    "purge_after",
                    "restored_at",
                    "restoration_version",
                }
                assert deleted_body["node_id"] == str(node_id)
                assert deleted_body["state"] == "active"
                assert deleted_body["deletion_version"] == 2
                assert deleted_body["restored_at"] is None
                assert deleted_body["restoration_version"] is None

                replay = await client.post(
                    f"/api/v1/nodes/{node_id}/tombstone",
                    headers={**headers, **operation_headers},
                    params=operation_params,
                )
                assert replay.status_code == 200, replay.text
                assert replay.json() == deleted_body

                different_payload = await client.post(
                    f"/api/v1/nodes/{node_id}/tombstone",
                    headers={**headers, **operation_headers},
                    params={"expected_version": 2, "operation_id": str(operation_id)},
                )
                assert different_payload.status_code == 409

                hidden = await client.get(f"/api/v1/nodes/{node_id}")
                assert hidden.status_code == 404

                changes = await client.get("/api/v1/sync/changes", headers=headers)
                assert changes.status_code == 200, changes.text
                deletion_change = next(
                    change
                    for change in changes.json()["changes"]
                    if change["entity_id"] == str(node_id) and change["operation"] == "deleted"
                )
                assert deletion_change["entity_version"] == 2
                assert deletion_change["tombstone"] == deleted_body
                created_change = next(
                    change
                    for change in changes.json()["changes"]
                    if change["entity_id"] == str(node_id) and change["operation"] == "created"
                )
                assert created_change["tombstone"] is None

                async with app.state.session_factory() as session:
                    stored_node = await session.get(Node, node_id)
                    tombstones = list(
                        (
                            await session.scalars(
                                select(NodeTombstone).where(
                                    NodeTombstone.workspace_id == workspace_id,
                                    NodeTombstone.node_id == node_id,
                                )
                            )
                        ).all()
                    )
                    document = await session.scalar(
                        select(CatalogueDocument).where(
                            CatalogueDocument.workspace_id == workspace_id,
                            CatalogueDocument.node_id == node_id,
                        )
                    )
                    linked_observation = await session.scalar(
                        select(ObservationNodeLink).where(
                            ObservationNodeLink.workspace_id == workspace_id,
                            ObservationNodeLink.observation_id == observation_id,
                            ObservationNodeLink.node_id == node_id,
                        )
                    )
                    linked_media = await session.scalar(
                        select(ObservationMedia).where(
                            ObservationMedia.workspace_id == workspace_id,
                            ObservationMedia.observation_id == observation_id,
                            ObservationMedia.media_asset_id == media_id,
                        )
                    )
                    media = await session.get(MediaAsset, media_id)
                    change_count = await session.scalar(
                        select(func.count(ChangeEvent.sequence)).where(
                            ChangeEvent.workspace_id == workspace_id,
                            ChangeEvent.entity_id == node_id,
                            ChangeEvent.operation_id == operation_id,
                            ChangeEvent.operation == "deleted",
                        )
                    )
                    audit_count = await session.scalar(
                        select(func.count(AuditEvent.id)).where(
                            AuditEvent.workspace_id == workspace_id,
                            AuditEvent.subject_id == node_id,
                            AuditEvent.operation_id == operation_id,
                            AuditEvent.action == "node.deleted",
                        )
                    )
                    projection_count = await session.scalar(
                        select(func.count(OutboxEvent.id)).where(
                            OutboxEvent.workspace_id == workspace_id,
                            OutboxEvent.event_key == f"node:{node_id}:project:2",
                        )
                    )
                    assert stored_node is not None and stored_node.deleted_at is not None
                    assert len(tombstones) == 1 and tombstones[0].state == "active"
                    assert document is None
                    assert linked_observation is not None
                    assert linked_media is not None
                    assert media is not None and media.status == "available"
                    assert change_count == audit_count == projection_count == 1

                restore_id = uuid.uuid7()
                restore_headers, restore_params = _lifecycle_request(
                    expected_version=2,
                    operation_id=restore_id,
                )
                restored = await client.post(
                    f"/api/v1/nodes/{node_id}/restore-deleted",
                    headers={**headers, **restore_headers},
                    params=restore_params,
                )
                assert restored.status_code == 200, restored.text
                restored_body = restored.json()
                assert restored_body["tombstone_id"] == deleted_body["tombstone_id"]
                assert restored_body["state"] == "restored"
                assert restored_body["restoration_version"] == 3
                assert restored_body["restored_at"] is not None

                restored_node = await client.get(f"/api/v1/nodes/{node_id}")
                assert restored_node.status_code == 200, restored_node.text
                assert restored_node.json()["version"] == 3

                async with app.state.session_factory() as session:
                    restored_document = await session.scalar(
                        select(CatalogueDocument).where(
                            CatalogueDocument.workspace_id == workspace_id,
                            CatalogueDocument.node_id == node_id,
                        )
                    )
                    restore_change_count = await session.scalar(
                        select(func.count(ChangeEvent.sequence)).where(
                            ChangeEvent.workspace_id == workspace_id,
                            ChangeEvent.entity_id == node_id,
                            ChangeEvent.operation_id == restore_id,
                            ChangeEvent.operation == "restored",
                        )
                    )
                    restore_audit_count = await session.scalar(
                        select(func.count(AuditEvent.id)).where(
                            AuditEvent.workspace_id == workspace_id,
                            AuditEvent.subject_id == node_id,
                            AuditEvent.operation_id == restore_id,
                            AuditEvent.action == "node.restored",
                        )
                    )
                    restore_projection_count = await session.scalar(
                        select(func.count(OutboxEvent.id)).where(
                            OutboxEvent.workspace_id == workspace_id,
                            OutboxEvent.event_key == f"node:{node_id}:project:3",
                        )
                    )
                    assert restored_document is not None and restored_document.source_version == 3
                    assert (
                        restore_change_count == restore_audit_count == restore_projection_count == 1
                    )

                restored_changes = await client.get("/api/v1/sync/changes", headers=headers)
                assert restored_changes.status_code == 200
                restoration_change = next(
                    change
                    for change in restored_changes.json()["changes"]
                    if change["entity_id"] == str(node_id)
                    and change["operation"] == "restored"
                    and change["operation_id"] == str(restore_id)
                )
                assert restoration_change["tombstone"] == restored_body

                restored_snapshot = await _node_tombstone_snapshot(
                    app,
                    workspace_id=workspace_id,
                    node_id=node_id,
                )
                assert restored_snapshot["node"] == (3, None)
                assert restored_snapshot["tombstones"][0][1] == "restored"
                assert restored_snapshot["document_source_version"] == 3

                restore_replay = await client.post(
                    f"/api/v1/nodes/{node_id}/restore-deleted",
                    headers={**headers, **restore_headers},
                    params=restore_params,
                )
                assert restore_replay.status_code == 200, restore_replay.text
                assert restore_replay.json() == restored_body
                assert (
                    await _node_tombstone_snapshot(
                        app,
                        workspace_id=workspace_id,
                        node_id=node_id,
                    )
                    == restored_snapshot
                )

                changed_restore = await client.post(
                    f"/api/v1/nodes/{node_id}/restore-deleted",
                    headers={**headers, **restore_headers},
                    params={"expected_version": 3, "operation_id": str(restore_id)},
                )
                assert changed_restore.status_code == 409

                reused_for_tombstone = await client.post(
                    f"/api/v1/nodes/{node_id}/tombstone",
                    headers={**headers, **restore_headers},
                    params={"expected_version": 3, "operation_id": str(restore_id)},
                )
                assert reused_for_tombstone.status_code == 409
                assert (
                    await _node_tombstone_snapshot(
                        app,
                        workspace_id=workspace_id,
                        node_id=node_id,
                    )
                    == restored_snapshot
                )

                second_delete_id = uuid.uuid7()
                second_headers, second_params = _lifecycle_request(
                    expected_version=3,
                    operation_id=second_delete_id,
                )
                second_deleted = await client.post(
                    f"/api/v1/nodes/{node_id}/tombstone",
                    headers={**headers, **second_headers},
                    params=second_params,
                )
                assert second_deleted.status_code == 200, second_deleted.text
                second_deleted_body = second_deleted.json()
                assert second_deleted_body["tombstone_id"] != deleted_body["tombstone_id"]
                assert second_deleted_body["deletion_version"] == 4

                second_deleted_snapshot = await _node_tombstone_snapshot(
                    app,
                    workspace_id=workspace_id,
                    node_id=node_id,
                )
                assert second_deleted_snapshot["node"] is not None
                assert second_deleted_snapshot["node"][0] == 4
                assert second_deleted_snapshot["node"][1] is not None
                assert [row[1] for row in second_deleted_snapshot["tombstones"]] == [
                    "restored",
                    "active",
                ]
                assert second_deleted_snapshot["tombstones"][1][0] == uuid.UUID(
                    second_deleted_body["tombstone_id"]
                )
                assert second_deleted_snapshot["document_source_version"] is None

                old_restore_replay = await client.post(
                    f"/api/v1/nodes/{node_id}/restore-deleted",
                    headers={**headers, **restore_headers},
                    params=restore_params,
                )
                assert old_restore_replay.status_code == 200, old_restore_replay.text
                assert old_restore_replay.json() == restored_body
                assert (
                    await _node_tombstone_snapshot(
                        app,
                        workspace_id=workspace_id,
                        node_id=node_id,
                    )
                    == second_deleted_snapshot
                )

                deleted_nodes = await client.get("/api/v1/nodes/deleted", headers=headers)
                assert deleted_nodes.status_code == 200, deleted_nodes.text
                assert any(
                    entry["node_id"] == str(node_id) and entry["version"] == 4
                    for entry in deleted_nodes.json()["items"]
                )

                async with app.state.session_factory() as session:
                    tombstones = list(
                        (
                            await session.scalars(
                                select(NodeTombstone)
                                .where(
                                    NodeTombstone.workspace_id == workspace_id,
                                    NodeTombstone.node_id == node_id,
                                )
                                .order_by(NodeTombstone.deletion_version)
                            )
                        ).all()
                    )
                    assert [tombstone.state for tombstone in tombstones] == ["restored", "active"]

                second_workspace_id = await _seed_second_workspace(app, owner_id=owner_id)
                assert second_workspace_id != workspace_id
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as other_client:
                    other_headers = await _login_second_workspace(other_client)
                    other_deleted_nodes = await other_client.get(
                        "/api/v1/nodes/deleted",
                        headers=other_headers,
                    )
                    assert other_deleted_nodes.status_code == 200, other_deleted_nodes.text
                    assert other_deleted_nodes.json()["items"] == []

                    before_foreign_restore = await _node_tombstone_snapshot(
                        app,
                        workspace_id=workspace_id,
                        node_id=node_id,
                    )
                    foreign_restore_id = uuid.uuid7()
                    foreign_restore_headers, foreign_restore_params = _lifecycle_request(
                        expected_version=4,
                        operation_id=foreign_restore_id,
                    )
                    foreign_restore = await other_client.post(
                        f"/api/v1/nodes/{node_id}/restore-deleted",
                        headers={**other_headers, **foreign_restore_headers},
                        params=foreign_restore_params,
                    )
                    assert foreign_restore.status_code == 404
                    assert (
                        await _node_tombstone_snapshot(
                            app,
                            workspace_id=workspace_id,
                            node_id=node_id,
                        )
                        == before_foreign_restore
                    )

                    foreign = await other_client.post(
                        f"/api/v1/nodes/{node_id}/tombstone",
                        headers=other_headers,
                        params={"expected_version": 4},
                    )
                    assert foreign.status_code == 404
                    assert (
                        await _node_tombstone_snapshot(
                            app,
                            workspace_id=workspace_id,
                            node_id=node_id,
                        )
                        == before_foreign_restore
                    )
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_tombstone_requires_current_version_serializes_and_respects_grace(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-tombstone-concurrency-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, _ = await _bootstrap(
                    client,
                    email="concurrent-tombstone@example.test",
                    workspace_name="Tombstone concurrency",
                )
                node = await _create_node(client, headers, name="Concurrent tombstone")
                node_id = uuid.UUID(str(node["id"]))

                stale = await client.post(
                    f"/api/v1/nodes/{node_id}/tombstone",
                    headers=headers,
                    params={"expected_version": 2},
                )
                assert stale.status_code == 409

                first_operation, second_operation = uuid.uuid7(), uuid.uuid7()
                first_headers, first_params = _lifecycle_request(
                    expected_version=1,
                    operation_id=first_operation,
                )
                second_headers, second_params = _lifecycle_request(
                    expected_version=1,
                    operation_id=second_operation,
                )

                async def tombstone_once(
                    operation_headers: dict[str, str],
                    operation_params: dict[str, str | int],
                ) -> httpx.Response:
                    return await client.post(
                        f"/api/v1/nodes/{node_id}/tombstone",
                        headers={**headers, **operation_headers},
                        params=operation_params,
                    )

                first, second = await asyncio.gather(
                    tombstone_once(first_headers, first_params),
                    tombstone_once(second_headers, second_params),
                )
                assert sorted((first.status_code, second.status_code)) == [200, 409]

                async with app.state.session_factory() as session:
                    tombstone = await session.scalar(
                        select(NodeTombstone).where(
                            NodeTombstone.workspace_id == workspace_id,
                            NodeTombstone.node_id == node_id,
                            NodeTombstone.state == "active",
                        )
                    )
                    assert tombstone is not None
                    tombstone.purge_after = tombstone.deleted_at + timedelta(microseconds=1)
                    await session.commit()

                restore_id = uuid.uuid7()
                restore_headers, restore_params = _lifecycle_request(
                    expected_version=2,
                    operation_id=restore_id,
                )
                expired = await client.post(
                    f"/api/v1/nodes/{node_id}/restore-deleted",
                    headers={**headers, **restore_headers},
                    params=restore_params,
                )
                assert expired.status_code == 409
                assert "grace period has expired" in expired.json()["detail"]
                assert (await client.get(f"/api/v1/nodes/{node_id}")).status_code == 404
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_reciprocal_moves_lock_nodes_in_canonical_order_without_a_database_deadlock(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-tombstone-reciprocal-move-secret"),
        )
    )
    original_lock = nodes_api._lock_live_move_nodes
    lock_attempts = 0
    both_attempted = asyncio.Event()

    async def synchronized_lock(
        session: AsyncSession,
        *,
        workspace_id: uuid.UUID,
        node_id: uuid.UUID,
        new_parent_id: uuid.UUID | None,
    ) -> tuple[Node, Node | None]:
        nonlocal lock_attempts
        lock_attempts += 1
        if lock_attempts == 2:
            both_attempted.set()
        await both_attempted.wait()
        return await original_lock(
            session,
            workspace_id=workspace_id,
            node_id=node_id,
            new_parent_id=new_parent_id,
        )

    monkeypatch.setattr(nodes_api, "_lock_live_move_nodes", synchronized_lock)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, _, _ = await _bootstrap(
                    client,
                    email="reciprocal-move@example.test",
                    workspace_name="Reciprocal move locking",
                )
                first = await _create_node(client, headers, name="First reciprocal record")
                second = await _create_node(client, headers, name="Second reciprocal record")
                first_id, second_id = uuid.UUID(first["id"]), uuid.UUID(second["id"])

                move_first = client.post(
                    f"/api/v1/nodes/{first_id}/move",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 1,
                        "new_parent_id": str(second_id),
                    },
                )
                move_second = client.post(
                    f"/api/v1/nodes/{second_id}/move",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 1,
                        "new_parent_id": str(first_id),
                    },
                )
                first_result, second_result = await asyncio.wait_for(
                    asyncio.gather(move_first, move_second),
                    timeout=5,
                )
                assert {first_result.status_code, second_result.status_code} <= {200, 409}
                assert 500 not in {first_result.status_code, second_result.status_code}
                assert 200 in {first_result.status_code, second_result.status_code}

                async with app.state.session_factory() as session:
                    stored_first = await session.get(Node, first_id)
                    stored_second = await session.get(Node, second_id)
                    assert stored_first is not None and stored_second is not None
                    assert not (
                        stored_first.parent_id == second_id and stored_second.parent_id == first_id
                    )
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_tombstone_is_leaf_only_and_serializes_capture_and_print_queue(
    tmp_path: Path,
) -> None:
    """A destination lock yields one valid result for the capture/delete race."""

    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-tombstone-containment-and-print-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, _ = await _bootstrap(
                    client,
                    email="containment-tombstone@example.test",
                    workspace_name="Tombstone containment",
                )

                parent = await _create_node(client, headers, name="Parent place")
                parent_id = uuid.UUID(str(parent["id"]))
                child = await client.post(
                    "/api/v1/nodes",
                    headers=headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "operation_id": str(uuid.uuid7()),
                        "parent_id": str(parent_id),
                        "kind_key": "item",
                        "provisional_name": "Child record",
                    },
                )
                assert child.status_code == 201, child.text
                rejected_parent = await client.post(
                    f"/api/v1/nodes/{parent_id}/tombstone",
                    headers=headers,
                    params={"expected_version": 1},
                )
                assert rejected_parent.status_code == 409, rejected_parent.text
                assert "without live children" in rejected_parent.json()["detail"]

                deleted_destination = await _create_node(
                    client, headers, name="Deleted destination"
                )
                deleted_destination_id = uuid.UUID(str(deleted_destination["id"]))
                tombstoned_destination = await client.post(
                    f"/api/v1/nodes/{deleted_destination_id}/tombstone",
                    headers=headers,
                    params={"expected_version": 1},
                )
                assert tombstoned_destination.status_code == 200, tombstoned_destination.text
                create_under_deleted = await client.post(
                    "/api/v1/nodes",
                    headers=headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "operation_id": str(uuid.uuid7()),
                        "parent_id": str(deleted_destination_id),
                        "kind_key": "item",
                    },
                )
                assert create_under_deleted.status_code == 404, create_under_deleted.text
                movable = await _create_node(client, headers, name="Move candidate")
                moved_under_deleted = await client.post(
                    f"/api/v1/nodes/{movable['id']}/move",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 1,
                        "new_parent_id": str(deleted_destination_id),
                    },
                )
                assert moved_under_deleted.status_code == 404, moved_under_deleted.text

                race_parent = await _create_node(client, headers, name="Concurrent destination")
                race_parent_id = uuid.UUID(str(race_parent["id"]))
                race_operation = uuid.uuid7()

                async def tombstone_destination() -> httpx.Response:
                    return await client.post(
                        f"/api/v1/nodes/{race_parent_id}/tombstone",
                        headers={**headers, "Idempotency-Key": str(race_operation)},
                        params={"expected_version": 1, "operation_id": str(race_operation)},
                    )

                async def capture_into_destination() -> httpx.Response:
                    return await client.post(
                        "/api/v1/ingestion-batches",
                        headers=headers,
                        json={
                            "id": str(uuid.uuid7()),
                            "client_operation_id": str(uuid.uuid7()),
                            "destination_node_id": str(race_parent_id),
                            "mode": "single",
                            "entries": [
                                {
                                    "id": str(uuid.uuid7()),
                                    "client_entry_id": str(uuid.uuid7()),
                                    "node_id": str(uuid.uuid7()),
                                    "observation_id": str(uuid.uuid7()),
                                    "kind": "note",
                                    "note": "A simultaneous capture",
                                }
                            ],
                        },
                    )

                tombstone_result, capture_result = await asyncio.gather(
                    tombstone_destination(), capture_into_destination()
                )
                assert (tombstone_result.status_code, capture_result.status_code) in {
                    (200, 422),
                    (409, 201),
                }, (tombstone_result.text, capture_result.text)
                async with app.state.session_factory() as session:
                    race_parent_row = await session.get(Node, race_parent_id)
                    live_children = int(
                        await session.scalar(
                            select(func.count(Node.id)).where(
                                Node.workspace_id == workspace_id,
                                Node.parent_id == race_parent_id,
                                Node.deleted_at.is_(None),
                            )
                        )
                        or 0
                    )
                    assert race_parent_row is not None
                    assert (race_parent_row.deleted_at is None) == (live_children == 1)

                captured = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "client_operation_id": str(uuid.uuid7()),
                        "mode": "single",
                        "entries": [
                            {
                                "id": str(uuid.uuid7()),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(uuid.uuid7()),
                                "observation_id": str(uuid.uuid7()),
                                "kind": "note",
                                "provisional_name": "History-hidden capture",
                            }
                        ],
                    },
                )
                assert captured.status_code == 201, captured.text
                batch_id = uuid.UUID(captured.json()["id"])
                captured_node_id = uuid.UUID(captured.json()["entries"][0]["node_id"])
                deleted_capture = await client.post(
                    f"/api/v1/nodes/{captured_node_id}/tombstone",
                    headers=headers,
                    params={"expected_version": 1},
                )
                assert deleted_capture.status_code == 200, deleted_capture.text
                batch_history = await client.get(
                    f"/api/v1/ingestion-batches/{batch_id}", headers=headers
                )
                assert batch_history.status_code == 200, batch_history.text
                assert batch_history.json()["entries"] == []
                async with app.state.session_factory() as session:
                    assert await session.get(IngestionBatch, batch_id) is not None

                printable = await _create_node(client, headers, name="Queued label record")
                printable_id = uuid.UUID(str(printable["id"]))
                label = await client.post(
                    "/api/v1/labels",
                    headers=headers,
                    json={"node_id": str(printable_id), "print_mode": "queue"},
                )
                assert label.status_code == 201, label.text
                label_id = uuid.UUID(label.json()[0]["id"])
                async with app.state.session_factory() as session:
                    queued_job = await session.scalar(
                        select(PrintJob).where(
                            PrintJob.workspace_id == workspace_id,
                            PrintJob.label_id == label_id,
                        )
                    )
                    assert queued_job is not None
                    # The no-printer default creates waiting work; exercise the
                    # ordinary queued path that a configured agent would use.
                    queued_job.state = "queued"
                    await session.commit()
                    queued_job_id = queued_job.id

                deleted_printable = await client.post(
                    f"/api/v1/nodes/{printable_id}/tombstone",
                    headers=headers,
                    params={"expected_version": 2},
                )
                assert deleted_printable.status_code == 200, deleted_printable.text
                print_after_delete = await client.post(
                    "/api/v1/print-jobs",
                    headers=headers,
                    json={
                        "client_operation_id": str(uuid.uuid7()),
                        "label_id": str(label_id),
                    },
                )
                assert print_after_delete.status_code == 409, print_after_delete.text
                restored_printable = await client.post(
                    f"/api/v1/nodes/{printable_id}/restore-deleted",
                    headers=headers,
                    params={"expected_version": 3},
                )
                assert restored_printable.status_code == 200, restored_printable.text
                async with app.state.session_factory() as session:
                    cancelled_job = await session.get(PrintJob, queued_job_id)
                    cancelled_audit_count = await session.scalar(
                        select(func.count(AuditEvent.id)).where(
                            AuditEvent.workspace_id == workspace_id,
                            AuditEvent.subject_id == queued_job_id,
                            AuditEvent.action == "print_job.cancelled_for_tombstone",
                        )
                    )
                    assert cancelled_job is not None
                    assert cancelled_job.state == "cancelled"
                    assert cancelled_job.last_error_code == "node_tombstoned"
                    assert cancelled_audit_count == 1
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_tombstoned_lineage_member_snapshot_is_redacted_but_retained(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("node-tombstone-lineage-redaction-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id = await _bootstrap(
                    client,
                    email="lineage-tombstone@example.test",
                    workspace_name="Tombstone lineage",
                )
                live = await _create_node(client, headers, name="Live lineage member")
                deleted = await _create_node(client, headers, name="Sensitive lineage member")
                live_id, deleted_id = uuid.UUID(live["id"]), uuid.UUID(deleted["id"])
                event_id = uuid.uuid7()
                stored_snapshot = {
                    "provisional_name": "Sensitive lineage member",
                    "description": "Do not show this after deletion",
                }
                async with app.state.session_factory() as session:
                    session.add(
                        NodeLineageEvent(
                            id=event_id,
                            workspace_id=workspace_id,
                            operation_id=uuid.uuid7(),
                            event_type="merge",
                            actor_account_id=account_id,
                            occurred_at=datetime.now(UTC),
                            detail={},
                        )
                    )
                    session.add_all(
                        [
                            NodeLineageMember(
                                workspace_id=workspace_id,
                                event_id=event_id,
                                node_id=live_id,
                                role="result",
                                position=0,
                                snapshot={"provisional_name": "Live lineage member"},
                            ),
                            NodeLineageMember(
                                workspace_id=workspace_id,
                                event_id=event_id,
                                node_id=deleted_id,
                                role="source",
                                position=0,
                                snapshot=stored_snapshot,
                            ),
                        ]
                    )
                    await session.commit()

                deleted_response = await client.post(
                    f"/api/v1/nodes/{deleted_id}/tombstone",
                    headers=headers,
                    params={"expected_version": 1},
                )
                assert deleted_response.status_code == 200, deleted_response.text
                live_detail = await client.get(f"/api/v1/nodes/{live_id}", headers=headers)
                assert live_detail.status_code == 200, live_detail.text
                members = live_detail.json()["lineage_events"][0]["members"]
                redacted = next(
                    member for member in members if member["node_id"] == str(deleted_id)
                )
                assert redacted["snapshot"] == {}
                async with app.state.session_factory() as session:
                    retained = await session.get(
                        NodeLineageMember,
                        {"event_id": event_id, "node_id": deleted_id, "role": "source"},
                    )
                    assert retained is not None
                    assert retained.snapshot == stored_snapshot
                    # The presentation gate deliberately comes from the durable
                    # ledger, not Node.deleted_at.  That is the same condition a
                    # future hard purge will leave behind with the snapshot.
                    counterpart = await session.get(Node, deleted_id)
                    assert counterpart is not None
                    counterpart.deleted_at = None
                    await session.commit()

                still_redacted = await client.get(f"/api/v1/nodes/{live_id}", headers=headers)
                assert still_redacted.status_code == 200, still_redacted.text
                member_after_node_clear = next(
                    member
                    for member in still_redacted.json()["lineage_events"][0]["members"]
                    if member["node_id"] == str(deleted_id)
                )
                assert member_after_node_clear["snapshot"] == {}

                async with app.state.session_factory() as session:
                    tombstone = await session.scalar(
                        select(NodeTombstone).where(
                            NodeTombstone.workspace_id == workspace_id,
                            NodeTombstone.node_id == deleted_id,
                            NodeTombstone.state == "active",
                        )
                    )
                    assert tombstone is not None
                    tombstone.state = "restored"
                    tombstone.restored_at = datetime.now(UTC)
                    tombstone.restoration_version = tombstone.deletion_version + 1
                    tombstone.restoration_operation_id = uuid.uuid7()
                    tombstone.restored_by_account_id = account_id
                    await session.commit()

                restored_ledger = await client.get(f"/api/v1/nodes/{live_id}", headers=headers)
                assert restored_ledger.status_code == 200, restored_ledger.text
                member_after_restore = next(
                    member
                    for member in restored_ledger.json()["lineage_events"][0]["members"]
                    if member["node_id"] == str(deleted_id)
                )
                assert member_after_restore["snapshot"] == stored_snapshot
    finally:
        await _truncate()
