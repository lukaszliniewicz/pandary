import os
import uuid
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AuditEvent,
    CatalogueDocument,
    ChangeEvent,
    IdempotencyRecord,
    Node,
    OutboxEvent,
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
            "password": "a long archive idempotency password",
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
) -> dict[str, object]:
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
    return response.json()


async def _seed_second_workspace(app: FastAPI, *, owner_id: uuid.UUID) -> uuid.UUID:
    workspace_id = uuid.uuid7()
    session_factory = app.state.session_factory
    async with session_factory() as session:
        session.add(
            Workspace(
                id=workspace_id,
                owner_account_id=owner_id,
                name="Second archive workspace",
                slug="second-archive-workspace",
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


@pytest.mark.asyncio
async def test_node_lifecycle_preserves_legacy_calls_and_strict_operation_key_contract(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("archive-idempotency-contract-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            archive_operation = app.openapi()["paths"]["/api/v1/nodes/{node_id}/archive"]["post"]
            restore_operation = app.openapi()["paths"]["/api/v1/nodes/{node_id}/restore"]["post"]
            for operation in (archive_operation, restore_operation):
                parameter_locations = {
                    (parameter["name"], parameter["in"]) for parameter in operation["parameters"]
                }
                assert parameter_locations >= {
                    ("node_id", "path"),
                    ("expected_version", "query"),
                    ("operation_id", "query"),
                    ("Idempotency-Key", "header"),
                }
                parameter_schemas = {
                    (parameter["name"], parameter["in"]): parameter["schema"]
                    for parameter in operation["parameters"]
                }
                assert parameter_schemas[("operation_id", "query")]["format"] == "uuid"
                assert parameter_schemas[("Idempotency-Key", "header")]["format"] == "uuid"
                assert "requestBody" not in operation

            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, _, _ = await _bootstrap(
                    client,
                    email="archive-contract@example.test",
                    workspace_name="Archive contract",
                )
                node = await _create_node(client, headers, name="A lifecycle-safe field case")
                node_id = str(node["id"])

                # Existing web clients send only expected_version in the query string.
                legacy_archive = await client.post(
                    f"/api/v1/nodes/{node_id}/archive",
                    headers=headers,
                    params={"expected_version": 1},
                )
                assert legacy_archive.status_code == 200, legacy_archive.text
                assert legacy_archive.json()["version"] == 2
                assert legacy_archive.json()["record_state"] == "archived"
                legacy_restore = await client.post(
                    f"/api/v1/nodes/{node_id}/restore",
                    headers=headers,
                    params={"expected_version": 2},
                )
                assert legacy_restore.status_code == 200, legacy_restore.text
                assert legacy_restore.json()["version"] == 3
                assert legacy_restore.json()["record_state"] == "ready"

                query_operation_id = str(uuid.uuid7())
                query_only = await client.post(
                    f"/api/v1/nodes/{node_id}/archive",
                    headers=headers,
                    params={"expected_version": 3, "operation_id": query_operation_id},
                )
                assert query_only.status_code == 200, query_only.text
                assert query_only.json()["version"] == 4

                header_operation_id = str(uuid.uuid7())
                header_only = await client.post(
                    f"/api/v1/nodes/{node_id}/restore",
                    headers={**headers, "Idempotency-Key": header_operation_id},
                    params={"expected_version": 4},
                )
                assert header_only.status_code == 200, header_only.text
                assert header_only.json()["version"] == 5

                shared_operation_id = str(uuid.uuid7())
                matching_both = await client.post(
                    f"/api/v1/nodes/{node_id}/archive",
                    headers={**headers, "Idempotency-Key": shared_operation_id},
                    params={"expected_version": 5, "operation_id": shared_operation_id},
                )
                assert matching_both.status_code == 200, matching_both.text
                assert matching_both.json()["version"] == 6

                mismatched = await client.post(
                    f"/api/v1/nodes/{node_id}/restore",
                    headers={**headers, "Idempotency-Key": str(uuid.uuid7())},
                    params={"expected_version": 6, "operation_id": str(uuid.uuid7())},
                )
                assert mismatched.status_code == 422
                assert "same canonical UUID" in mismatched.json()["detail"]
                malformed = await client.post(
                    f"/api/v1/nodes/{node_id}/restore",
                    headers={**headers, "Idempotency-Key": "not-a-uuid"},
                    params={"expected_version": 6},
                )
                assert malformed.status_code == 422
                noncanonical = await client.post(
                    f"/api/v1/nodes/{node_id}/restore",
                    headers=headers,
                    params={"expected_version": 6, "operation_id": str(uuid.uuid7()).upper()},
                )
                assert noncanonical.status_code == 422

                unchanged = await client.get(f"/api/v1/nodes/{node_id}")
                assert unchanged.status_code == 200, unchanged.text
                assert unchanged.json()["version"] == 6
                assert unchanged.json()["record_state"] == "archived"
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_node_lifecycle_replays_once_noops_safely_and_scopes_idempotency_to_workspace(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("archive-idempotency-replay-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as first:
                first_headers, first_workspace_id, owner_id = await _bootstrap(
                    first,
                    email="archive-replay@example.test",
                    workspace_name="Archive replay",
                )
                node = await _create_node(first, first_headers, name="Replay-safe archive")
                other_node = await _create_node(first, first_headers, name="Different record")
                node_id = uuid.UUID(str(node["id"]))
                operation_id = uuid.uuid7()
                lifecycle_headers = {**first_headers, "Idempotency-Key": str(operation_id)}
                lifecycle_params = {"expected_version": 1, "operation_id": str(operation_id)}

                first_archive = await first.post(
                    f"/api/v1/nodes/{node_id}/archive",
                    headers=lifecycle_headers,
                    params=lifecycle_params,
                )
                assert first_archive.status_code == 200, first_archive.text
                assert first_archive.json()["version"] == 2
                assert first_archive.json()["archived_at"] is not None

                replay = await first.post(
                    f"/api/v1/nodes/{node_id}/archive",
                    headers=lifecycle_headers,
                    params=lifecycle_params,
                )
                assert replay.status_code == 200, replay.text
                assert replay.json() == first_archive.json()

                async with app.state.session_factory() as session:
                    stored = await session.get(Node, node_id)
                    document = await session.scalar(
                        select(CatalogueDocument).where(
                            CatalogueDocument.workspace_id == first_workspace_id,
                            CatalogueDocument.node_id == node_id,
                        )
                    )
                    archive_changes = int(
                        await session.scalar(
                            select(func.count(ChangeEvent.sequence)).where(
                                ChangeEvent.workspace_id == first_workspace_id,
                                ChangeEvent.entity_id == node_id,
                                ChangeEvent.operation_id == operation_id,
                                ChangeEvent.operation == "archived",
                            )
                        )
                        or 0
                    )
                    archive_audits = int(
                        await session.scalar(
                            select(func.count(AuditEvent.id)).where(
                                AuditEvent.workspace_id == first_workspace_id,
                                AuditEvent.subject_id == node_id,
                                AuditEvent.operation_id == operation_id,
                                AuditEvent.action == "node.archived",
                            )
                        )
                        or 0
                    )
                    archive_outbox = int(
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == first_workspace_id,
                                OutboxEvent.event_key == f"node:{node_id}:project:2",
                            )
                        )
                        or 0
                    )
                    assert stored is not None and stored.version == 2
                    assert document is not None and document.source_version == 2
                    assert archive_changes == archive_audits == archive_outbox == 1

                # The same durable key cannot be retargeted by state, version, or node ID.
                changed_state = await first.post(
                    f"/api/v1/nodes/{node_id}/restore",
                    headers=lifecycle_headers,
                    params={"expected_version": 2, "operation_id": str(operation_id)},
                )
                assert changed_state.status_code == 409
                changed_version = await first.post(
                    f"/api/v1/nodes/{node_id}/archive",
                    headers=lifecycle_headers,
                    params={"expected_version": 2, "operation_id": str(operation_id)},
                )
                assert changed_version.status_code == 409
                changed_node = await first.post(
                    f"/api/v1/nodes/{other_node['id']}/archive",
                    headers=lifecycle_headers,
                    params={"expected_version": 1, "operation_id": str(operation_id)},
                )
                assert changed_node.status_code == 409

                stale_transition_id = str(uuid.uuid7())
                stale_transition = await first.post(
                    f"/api/v1/nodes/{node_id}/restore",
                    headers={**first_headers, "Idempotency-Key": stale_transition_id},
                    params={"expected_version": 1, "operation_id": stale_transition_id},
                )
                assert stale_transition.status_code == 409

                # A desired-state no-op deliberately wins over a stale expected version.
                no_op_id = str(uuid.uuid7())
                stale_no_op = await first.post(
                    f"/api/v1/nodes/{node_id}/archive",
                    headers={**first_headers, "Idempotency-Key": no_op_id},
                    params={"expected_version": 1, "operation_id": no_op_id},
                )
                assert stale_no_op.status_code == 200, stale_no_op.text
                assert stale_no_op.json() == first_archive.json()

                async with app.state.session_factory() as session:
                    no_op_node = await session.get(Node, node_id)
                    no_op_document = await session.scalar(
                        select(CatalogueDocument).where(
                            CatalogueDocument.workspace_id == first_workspace_id,
                            CatalogueDocument.node_id == node_id,
                        )
                    )
                    assert no_op_node is not None and no_op_node.version == 2
                    assert no_op_document is not None and no_op_document.source_version == 2
                    assert (
                        await session.scalar(
                            select(func.count(ChangeEvent.sequence)).where(
                                ChangeEvent.workspace_id == first_workspace_id,
                                ChangeEvent.entity_id == node_id,
                            )
                        )
                        == 2
                    )
                    assert (
                        await session.scalar(
                            select(func.count(AuditEvent.id)).where(
                                AuditEvent.workspace_id == first_workspace_id,
                                AuditEvent.subject_id == node_id,
                            )
                        )
                        == 2
                    )
                    assert (
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == first_workspace_id,
                                OutboxEvent.aggregate_id == node_id,
                                OutboxEvent.topic == "catalogue.project",
                            )
                        )
                        == 2
                    )

                restore_id = str(uuid.uuid7())
                restored = await first.post(
                    f"/api/v1/nodes/{node_id}/restore",
                    headers={**first_headers, "Idempotency-Key": restore_id},
                    params={"expected_version": 2, "operation_id": restore_id},
                )
                assert restored.status_code == 200, restored.text
                assert restored.json()["version"] == 3
                assert restored.json()["archived_at"] is None

                async with app.state.session_factory() as session:
                    restored_node = await session.get(Node, node_id)
                    restored_document = await session.scalar(
                        select(CatalogueDocument).where(
                            CatalogueDocument.workspace_id == first_workspace_id,
                            CatalogueDocument.node_id == node_id,
                        )
                    )
                    first_idempotency_records = int(
                        await session.scalar(
                            select(func.count(IdempotencyRecord.id)).where(
                                IdempotencyRecord.workspace_id == first_workspace_id,
                                IdempotencyRecord.scope_key == "workspace:node-lifecycle",
                            )
                        )
                        or 0
                    )
                    assert restored_node is not None and restored_node.version == 3
                    assert restored_document is not None and restored_document.source_version == 3
                    assert first_idempotency_records == 3
                    assert (
                        await session.scalar(
                            select(func.count(ChangeEvent.sequence)).where(
                                ChangeEvent.workspace_id == first_workspace_id,
                                ChangeEvent.entity_id == node_id,
                            )
                        )
                        == 3
                    )
                    assert (
                        await session.scalar(
                            select(func.count(AuditEvent.id)).where(
                                AuditEvent.workspace_id == first_workspace_id,
                                AuditEvent.subject_id == node_id,
                            )
                        )
                        == 3
                    )
                    assert (
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == first_workspace_id,
                                OutboxEvent.aggregate_id == node_id,
                                OutboxEvent.topic == "catalogue.project",
                            )
                        )
                        == 3
                    )

            second_workspace_id = await _seed_second_workspace(app, owner_id=owner_id)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as second:
                login = await second.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "archive-replay@example.test",
                        "password": "a long archive idempotency password",
                        "workspace_slug": "second-archive-workspace",
                        "client_kind": "web",
                        "device": {
                            "id": str(uuid.uuid7()),
                            "display_name": "Second archive test browser",
                            "platform": "web",
                            "app_version": "integration-test",
                            "api_version": "v1",
                        },
                    },
                )
                assert login.status_code == 200, login.text
                assert login.json()["workspace"]["id"] == str(second_workspace_id)
                second_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
                second_node = await _create_node(
                    second,
                    second_headers,
                    name="Workspace-local record",
                )
                same_key_in_second_workspace = await second.post(
                    f"/api/v1/nodes/{second_node['id']}/archive",
                    headers={**second_headers, "Idempotency-Key": str(operation_id)},
                    params={"expected_version": 1, "operation_id": str(operation_id)},
                )
                assert same_key_in_second_workspace.status_code == 200
                foreign = await second.post(
                    f"/api/v1/nodes/{node_id}/archive",
                    headers={**second_headers, "Idempotency-Key": str(uuid.uuid7())},
                    params={"expected_version": 3},
                )
                assert foreign.status_code == 404

                async with app.state.session_factory() as session:
                    assert (
                        await session.scalar(
                            select(func.count(IdempotencyRecord.id)).where(
                                IdempotencyRecord.workspace_id == first_workspace_id,
                                IdempotencyRecord.scope_key == "workspace:node-lifecycle",
                                IdempotencyRecord.idempotency_key == str(operation_id),
                            )
                        )
                        == 1
                    )
                    assert (
                        await session.scalar(
                            select(func.count(IdempotencyRecord.id)).where(
                                IdempotencyRecord.workspace_id == second_workspace_id,
                                IdempotencyRecord.scope_key == "workspace:node-lifecycle",
                                IdempotencyRecord.idempotency_key == str(operation_id),
                            )
                        )
                        == 1
                    )
    finally:
        await _truncate()
