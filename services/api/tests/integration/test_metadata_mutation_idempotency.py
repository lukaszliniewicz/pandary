import asyncio
import os
import uuid
from pathlib import Path
from typing import Any, cast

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
    NodeAttributeValue,
    NodeTag,
    OutboxEvent,
    Tag,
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


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], dict[str, Any]]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "metadata-idempotency@example.test",
            "password": "a long metadata idempotency password",
            "workspace_name": "Metadata idempotency",
        },
    )
    assert response.status_code == 201, response.text
    body = cast(dict[str, Any], response.json())
    return {"X-CSRF-Token": body["csrf_token"]}, body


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
    return cast(dict[str, object], response.json())


async def _seed_second_workspace(
    app: FastAPI,
    *,
    owner_id: uuid.UUID,
) -> uuid.UUID:
    session_factory = app.state.session_factory
    workspace_id = uuid.uuid7()
    async with session_factory() as session:
        session.add(
            Workspace(
                id=workspace_id,
                owner_account_id=owner_id,
                name="Other metadata workspace",
                slug="other-metadata-workspace",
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


async def _node_mutation_counts(
    app: FastAPI,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    operation_id: uuid.UUID,
    action: str,
    version: int,
) -> tuple[int, int, int, int]:
    session_factory = app.state.session_factory
    async with session_factory() as session:
        values = int(
            await session.scalar(
                select(func.count(NodeAttributeValue.id)).where(
                    NodeAttributeValue.workspace_id == workspace_id,
                    NodeAttributeValue.node_id == node_id,
                )
            )
            or 0
        )
        changes = int(
            await session.scalar(
                select(func.count(ChangeEvent.sequence)).where(
                    ChangeEvent.workspace_id == workspace_id,
                    ChangeEvent.entity_id == node_id,
                    ChangeEvent.operation_id == operation_id,
                    ChangeEvent.operation == action,
                )
            )
            or 0
        )
        audits = int(
            await session.scalar(
                select(func.count(AuditEvent.id)).where(
                    AuditEvent.workspace_id == workspace_id,
                    AuditEvent.subject_id == node_id,
                    AuditEvent.operation_id == operation_id,
                    AuditEvent.action == f"node.{action}",
                )
            )
            or 0
        )
        outbox = int(
            await session.scalar(
                select(func.count(OutboxEvent.id)).where(
                    OutboxEvent.workspace_id == workspace_id,
                    OutboxEvent.event_key == f"node:{node_id}:project:{version}",
                )
            )
            or 0
        )
    return values, changes, audits, outbox


@pytest.mark.asyncio
async def test_metadata_mutations_replay_durable_snapshots_without_duplicate_side_effects(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("metadata-mutation-idempotency-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as first:
                headers, bootstrap = await _bootstrap(first)
                workspace = cast(dict[str, Any], bootstrap["workspace"])
                account = cast(dict[str, Any], bootstrap["account"])
                workspace_id = uuid.UUID(str(workspace["id"]))
                owner_id = uuid.UUID(str(account["id"]))
                node = await _create_node(first, headers, name="Replay-safe metadata")
                node_id = uuid.UUID(str(node["id"]))
                definitions = (await first.get("/api/v1/metadata/attribute-definitions")).json()
                material = next(row for row in definitions if row["key"] == "material")

                set_operation = uuid.uuid7()
                set_payload = {
                    "expected_version": 1,
                    "expected_definition_id": material["id"],
                    "expected_definition_revision": material["revision"],
                    "value": "forged steel",
                    "unit": "g",
                    "operation_id": str(set_operation),
                }
                set_headers = {**headers, "Idempotency-Key": str(set_operation)}
                first_set = await first.put(
                    f"/api/v1/nodes/{node_id}/attributes/material",
                    headers=set_headers,
                    json=set_payload,
                )
                assert first_set.status_code == 200, first_set.text
                assert first_set.json()["version"] == 2

                async with app.state.session_factory() as session:
                    document = await session.scalar(
                        select(CatalogueDocument).where(
                            CatalogueDocument.workspace_id == workspace_id,
                            CatalogueDocument.node_id == node_id,
                        )
                    )
                    assert document is not None and document.source_version == 2

                before_replay = await _node_mutation_counts(
                    app,
                    workspace_id=workspace_id,
                    node_id=node_id,
                    operation_id=set_operation,
                    action="attribute_updated",
                    version=2,
                )
                assert before_replay == (1, 1, 1, 1)

                # A fresh authorised session must receive the original snapshot,
                # without checking the node's now-mutable version first.
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as second:
                    login = await second.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "metadata-idempotency@example.test",
                            "password": "a long metadata idempotency password",
                        },
                    )
                    assert login.status_code == 200, login.text
                    replay = await second.put(
                        f"/api/v1/nodes/{node_id}/attributes/material",
                        headers={
                            "X-CSRF-Token": login.json()["csrf_token"],
                            "Idempotency-Key": str(set_operation),
                        },
                        json=set_payload,
                    )
                assert replay.status_code == 200, replay.text
                assert replay.json() == first_set.json()
                assert (
                    await _node_mutation_counts(
                        app,
                        workspace_id=workspace_id,
                        node_id=node_id,
                        operation_id=set_operation,
                        action="attribute_updated",
                        version=2,
                    )
                    == before_replay
                )

                later_change = await first.patch(
                    f"/api/v1/nodes/{node_id}",
                    headers=headers,
                    json={
                        "expected_version": 2,
                        "operation_id": str(uuid.uuid7()),
                        "description": "Changed after the attribute response was stored.",
                    },
                )
                assert later_change.status_code == 200, later_change.text
                assert later_change.json()["version"] == 3
                replay_after_later_change = await first.put(
                    f"/api/v1/nodes/{node_id}/attributes/material",
                    headers=set_headers,
                    json=set_payload,
                )
                assert replay_after_later_change.status_code == 200
                assert replay_after_later_change.json() == first_set.json()

                mismatched = await first.put(
                    f"/api/v1/nodes/{node_id}/attributes/material",
                    headers=set_headers,
                    json={**set_payload, "value": "aluminium"},
                )
                assert mismatched.status_code == 409
                stale_header_body_mismatch = await first.put(
                    f"/api/v1/nodes/{node_id}/attributes/material",
                    headers={**headers, "Idempotency-Key": str(uuid.uuid7())},
                    json={**set_payload, "operation_id": str(uuid.uuid7())},
                )
                assert stale_header_body_mismatch.status_code == 422
                stale_new_body_only = await first.put(
                    f"/api/v1/nodes/{node_id}/attributes/material",
                    headers=headers,
                    json={**set_payload, "operation_id": str(uuid.uuid7())},
                )
                assert stale_new_body_only.status_code == 409
                definition_conflict = await first.put(
                    f"/api/v1/nodes/{node_id}/attributes/material",
                    headers=headers,
                    json={
                        **set_payload,
                        "expected_version": 3,
                        "expected_definition_id": str(uuid.uuid7()),
                        "operation_id": str(uuid.uuid7()),
                    },
                )
                assert definition_conflict.status_code == 409
                assert (
                    definition_conflict.json()["detail"]["code"] == "attribute_definition_conflict"
                )

                clear_operation = uuid.uuid7()
                clear_payload = {
                    "expected_version": 3,
                    "expected_definition_id": material["id"],
                    "expected_definition_revision": material["revision"],
                    "operation_id": str(clear_operation),
                }
                clear_headers = {**headers, "Idempotency-Key": str(clear_operation)}
                cleared = await first.post(
                    f"/api/v1/nodes/{node_id}/attributes/material/clear",
                    headers=clear_headers,
                    json=clear_payload,
                )
                assert cleared.status_code == 200, cleared.text
                assert cleared.json()["version"] == 4
                clear_replay = await first.post(
                    f"/api/v1/nodes/{node_id}/attributes/material/clear",
                    headers=clear_headers,
                    json=clear_payload,
                )
                assert clear_replay.status_code == 200
                assert clear_replay.json() == cleared.json()
                assert await _node_mutation_counts(
                    app,
                    workspace_id=workspace_id,
                    node_id=node_id,
                    operation_id=clear_operation,
                    action="attribute_cleared",
                    version=4,
                ) == (1, 1, 1, 1)

                clear_noop_operation = uuid.uuid7()
                clear_noop_payload = {
                    **clear_payload,
                    "expected_version": 4,
                    "operation_id": str(clear_noop_operation),
                }
                clear_noop_headers = {**headers, "Idempotency-Key": str(clear_noop_operation)}
                clear_noop = await first.post(
                    f"/api/v1/nodes/{node_id}/attributes/material/clear",
                    headers=clear_noop_headers,
                    json=clear_noop_payload,
                )
                assert clear_noop.status_code == 200
                assert clear_noop.json()["version"] == 4
                assert (
                    await first.post(
                        f"/api/v1/nodes/{node_id}/attributes/material/clear",
                        headers=clear_noop_headers,
                        json=clear_noop_payload,
                    )
                ).json() == clear_noop.json()

                tag_operation = uuid.uuid7()
                tag_payload = {"expected_version": 4, "operation_id": str(tag_operation)}
                tag_headers = {**headers, "Idempotency-Key": str(tag_operation)}
                tagged = await first.put(
                    f"/api/v1/nodes/{node_id}/tags/Workshop",
                    headers=tag_headers,
                    json=tag_payload,
                )
                assert tagged.status_code == 200, tagged.text
                assert tagged.json()["version"] == 5
                assert (
                    await first.put(
                        f"/api/v1/nodes/{node_id}/tags/Workshop",
                        headers=tag_headers,
                        json=tag_payload,
                    )
                ).json() == tagged.json()
                assert await _node_mutation_counts(
                    app,
                    workspace_id=workspace_id,
                    node_id=node_id,
                    operation_id=tag_operation,
                    action="tag_added",
                    version=5,
                ) == (1, 1, 1, 1)
                tag_id = tagged.json()["tags"][0]["id"]

                tag_noop_operation = uuid.uuid7()
                tag_noop_payload = {
                    "expected_version": 5,
                    "operation_id": str(tag_noop_operation),
                }
                tag_noop_headers = {**headers, "Idempotency-Key": str(tag_noop_operation)}
                tag_noop = await first.put(
                    f"/api/v1/nodes/{node_id}/tags/Workshop",
                    headers=tag_noop_headers,
                    json=tag_noop_payload,
                )
                assert tag_noop.status_code == 200
                assert tag_noop.json()["version"] == 5
                assert (
                    await first.put(
                        f"/api/v1/nodes/{node_id}/tags/Workshop",
                        headers=tag_noop_headers,
                        json=tag_noop_payload,
                    )
                ).json() == tag_noop.json()

                remove_operation = uuid.uuid7()
                remove_payload = {"expected_version": 5, "operation_id": str(remove_operation)}
                remove_headers = {**headers, "Idempotency-Key": str(remove_operation)}
                removed = await first.request(
                    "DELETE",
                    f"/api/v1/nodes/{node_id}/tags/{tag_id}",
                    headers=remove_headers,
                    json=remove_payload,
                )
                assert removed.status_code == 200, removed.text
                assert removed.json()["version"] == 6
                assert (
                    await first.request(
                        "DELETE",
                        f"/api/v1/nodes/{node_id}/tags/{tag_id}",
                        headers=remove_headers,
                        json=remove_payload,
                    )
                ).json() == removed.json()
                assert await _node_mutation_counts(
                    app,
                    workspace_id=workspace_id,
                    node_id=node_id,
                    operation_id=remove_operation,
                    action="tag_removed",
                    version=6,
                ) == (1, 1, 1, 1)

                remove_noop_operation = uuid.uuid7()
                remove_noop_payload = {
                    "expected_version": 6,
                    "operation_id": str(remove_noop_operation),
                }
                remove_noop_headers = {**headers, "Idempotency-Key": str(remove_noop_operation)}
                remove_noop = await first.request(
                    "DELETE",
                    f"/api/v1/nodes/{node_id}/tags/{tag_id}",
                    headers=remove_noop_headers,
                    json=remove_noop_payload,
                )
                assert remove_noop.status_code == 200
                assert remove_noop.json()["version"] == 6
                assert (
                    await first.request(
                        "DELETE",
                        f"/api/v1/nodes/{node_id}/tags/{tag_id}",
                        headers=remove_noop_headers,
                        json=remove_noop_payload,
                    )
                ).json() == remove_noop.json()

                mismatched_header = await first.put(
                    f"/api/v1/nodes/{node_id}/tags/mismatch",
                    headers={**headers, "Idempotency-Key": str(uuid.uuid7())},
                    json={"expected_version": 6, "operation_id": str(uuid.uuid7())},
                )
                assert mismatched_header.status_code == 422
                malformed_header = await first.put(
                    f"/api/v1/nodes/{node_id}/tags/malformed",
                    headers={**headers, "Idempotency-Key": str(uuid.uuid7()).upper()},
                    json={"expected_version": 6},
                )
                assert malformed_header.status_code == 422

                second_workspace_id = await _seed_second_workspace(app, owner_id=owner_id)
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as other:
                    login = await other.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "metadata-idempotency@example.test",
                            "password": "a long metadata idempotency password",
                            "workspace_slug": "other-metadata-workspace",
                        },
                    )
                    assert login.status_code == 200, login.text
                    other_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
                    other_node = await _create_node(other, other_headers, name="Separate workspace")
                    other_definitions = (
                        await other.get("/api/v1/metadata/attribute-definitions")
                    ).json()
                    other_material = next(
                        row for row in other_definitions if row["key"] == "material"
                    )
                    same_key_other_workspace = await other.put(
                        f"/api/v1/nodes/{other_node['id']}/attributes/material",
                        headers={**other_headers, "Idempotency-Key": str(set_operation)},
                        json={
                            "expected_version": 1,
                            "expected_definition_id": other_material["id"],
                            "expected_definition_revision": other_material["revision"],
                            "value": "aluminium",
                            "operation_id": str(set_operation),
                        },
                    )
                    assert same_key_other_workspace.status_code == 200

                async with app.state.session_factory() as session:
                    assert (
                        await session.scalar(
                            select(func.count(IdempotencyRecord.id)).where(
                                IdempotencyRecord.workspace_id == workspace_id,
                                IdempotencyRecord.idempotency_key == str(set_operation),
                            )
                        )
                        == 1
                    )
                    assert (
                        await session.scalar(
                            select(func.count(IdempotencyRecord.id)).where(
                                IdempotencyRecord.workspace_id == second_workspace_id,
                                IdempotencyRecord.idempotency_key == str(set_operation),
                            )
                        )
                        == 1
                    )
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_metadata_and_review_tag_creation_share_one_normalized_tag_lock(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("metadata-tag-race-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, bootstrap = await _bootstrap(client)
                workspace = cast(dict[str, Any], bootstrap["workspace"])
                workspace_id = uuid.UUID(str(workspace["id"]))
                metadata_node = await _create_node(client, headers, name="Metadata tag race")
                review_node = await _create_node(client, headers, name="Review tag race")
                metadata_node_id = uuid.UUID(str(metadata_node["id"]))
                review_node_id = uuid.UUID(str(review_node["id"]))

                async with app.state.session_factory() as session:
                    proposed_tag = Tag(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        name="needs correction",
                        normalized_name="needs correction",
                    )
                    session.add(proposed_tag)
                    await session.flush()
                    session.add(
                        NodeTag(
                            workspace_id=workspace_id,
                            node_id=review_node_id,
                            tag_id=proposed_tag.id,
                            source_kind="model",
                            review_state="proposed",
                        )
                    )
                    await session.commit()

                review_inbox = await client.get("/api/v1/review")
                assert review_inbox.status_code == 200, review_inbox.text
                tag_proposal = next(
                    proposal
                    for proposal in review_inbox.json()["proposals"]
                    if proposal["node_id"] == str(review_node_id)
                    and proposal["subject_type"] == "tag"
                )
                shared_name = "Shared race tag"

                async def add_metadata_tag(operation_id: uuid.UUID) -> httpx.Response:
                    return await client.put(
                        f"/api/v1/nodes/{metadata_node_id}/tags/Shared%20race%20tag",
                        headers={**headers, "Idempotency-Key": str(operation_id)},
                        json={"expected_version": 1, "operation_id": str(operation_id)},
                    )

                async def edit_review_tag(operation_id: uuid.UUID) -> httpx.Response:
                    return await client.post(
                        f"/api/v1/review/{tag_proposal['id']}/decide",
                        headers={**headers, "Idempotency-Key": str(operation_id)},
                        json={
                            "operation_id": str(operation_id),
                            "subject_type": "tag",
                            "decision": "edit",
                            "edited_value": shared_name,
                        },
                    )

                metadata_response, review_response = await asyncio.gather(
                    add_metadata_tag(uuid.uuid7()),
                    edit_review_tag(uuid.uuid7()),
                )
                assert metadata_response.status_code == review_response.status_code == 200

                async with app.state.session_factory() as session:
                    shared_tag_count = int(
                        await session.scalar(
                            select(func.count(Tag.id)).where(
                                Tag.workspace_id == workspace_id,
                                Tag.normalized_name == shared_name.casefold(),
                            )
                        )
                        or 0
                    )
                    assert shared_tag_count == 1
    finally:
        await _truncate()
