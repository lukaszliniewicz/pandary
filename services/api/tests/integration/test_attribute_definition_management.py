from __future__ import annotations

import os
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AttributeDefinition,
    AuditEvent,
    CatalogueDocument,
    Node,
    NodeAttributeValue,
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


async def _create_node(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    kind_key: str,
) -> dict[str, object]:
    response = await client.post(
        "/api/v1/nodes",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": kind_key,
            "provisional_name": f"Custom property {kind_key}",
            "properties": {},
        },
    )
    assert response.status_code == 201, response.text
    return response.json()


@pytest.mark.asyncio
async def test_attribute_definitions_are_versioned_archetype_scoped_and_rollback_safe(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("attribute-definition-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "properties@example.test",
                        "password": "a long property management password",
                        "workspace_name": "Property workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])

                defaults = await client.get(
                    "/api/v1/metadata/attribute-definitions",
                    params={"kind_key": "item"},
                )
                assert defaults.status_code == 200, defaults.text
                assert {row["key"] for row in defaults.json()} >= {"object_type", "quantity"}
                assert all(row["is_system"] for row in defaults.json())
                assert all("item" in row["applicable_kind_keys"] for row in defaults.json())
                assert all(row["mutation_pin_supported"] is True for row in defaults.json())

                created = await client.post(
                    "/api/v1/metadata/attribute-definitions",
                    headers=headers,
                    json={
                        "stable_key": "battery_chemistry",
                        "display_name": "Battery chemistry",
                        "value_type": "enum",
                        "value_schema": {"enum": ["Li-ion", "NiMH"]},
                        "facetable": True,
                        "searchable": True,
                        "display_priority": 85,
                        "applicable_kind_keys": ["item"],
                    },
                )
                assert created.status_code == 201, created.text
                first = created.json()
                assert first["revision"] == 1
                assert first["applicable_kind_keys"] == ["item"]
                assert first["is_system"] is False
                assert first["mutation_pin_supported"] is True

                item_definitions = await client.get(
                    "/api/v1/metadata/attribute-definitions",
                    params={"kind_key": "item"},
                )
                book_definitions = await client.get(
                    "/api/v1/metadata/attribute-definitions",
                    params={"kind_key": "book"},
                )
                assert "battery_chemistry" in {row["key"] for row in item_definitions.json()}
                assert "battery_chemistry" not in {row["key"] for row in book_definitions.json()}

                item = await _create_node(client, headers, "item")
                book = await _create_node(client, headers, "book")
                item_id = uuid.UUID(str(item["id"]))
                initial_pin = {
                    "expected_definition_id": first["id"],
                    "expected_definition_revision": first["revision"],
                }
                missing_set_pin = await client.put(
                    f"/api/v1/nodes/{item['id']}/attributes/battery_chemistry",
                    headers=headers,
                    json={"expected_version": 1, "value": "Li-ion"},
                )
                assert missing_set_pin.status_code == 422
                missing_clear_pin = await client.post(
                    f"/api/v1/nodes/{item['id']}/attributes/battery_chemistry/clear",
                    headers=headers,
                    json={"expected_version": 1},
                )
                assert missing_clear_pin.status_code == 422
                wrong_kind = await client.put(
                    f"/api/v1/nodes/{book['id']}/attributes/battery_chemistry",
                    headers=headers,
                    json={"expected_version": 1, **initial_pin, "value": "Li-ion"},
                )
                assert wrong_kind.status_code == 422
                wrong_kind_clear = await client.post(
                    f"/api/v1/nodes/{book['id']}/attributes/battery_chemistry/clear",
                    headers=headers,
                    json={"expected_version": 1, **initial_pin},
                )
                assert wrong_kind_clear.status_code == 422
                invalid_enum = await client.put(
                    f"/api/v1/nodes/{item['id']}/attributes/battery_chemistry",
                    headers=headers,
                    json={"expected_version": 1, **initial_pin, "value": "Lead-acid"},
                )
                assert invalid_enum.status_code == 422
                accepted = await client.put(
                    f"/api/v1/nodes/{item['id']}/attributes/battery_chemistry",
                    headers=headers,
                    json={"expected_version": 1, **initial_pin, "value": "Li-ion"},
                )
                assert accepted.status_code == 200, accepted.text

                successor = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{first['id']}/revisions",
                    headers=headers,
                    json={
                        "expected_revision": 1,
                        "display_name": "Battery cell chemistry",
                        "value_schema": {"enum": ["Li-ion", "NiMH", "LiFePO4"]},
                    },
                )
                assert successor.status_code == 201, successor.text
                second = successor.json()
                assert second["revision"] == 2
                assert second["applicable_kind_keys"] == ["item"]
                assert second["mutation_pin_supported"] is True
                successor_pin = {
                    "expected_definition_id": second["id"],
                    "expected_definition_revision": second["revision"],
                }
                async with app.state.session_factory() as session:
                    node_audits_before_stale_mutations = await session.scalar(
                        select(func.count(AuditEvent.id)).where(
                            AuditEvent.workspace_id == workspace_id,
                            AuditEvent.subject_type == "node",
                            AuditEvent.subject_id == item_id,
                        )
                    )
                    assert node_audits_before_stale_mutations is not None

                replaced_definition = await client.put(
                    f"/api/v1/nodes/{item['id']}/attributes/battery_chemistry",
                    headers=headers,
                    json={"expected_version": 2, **initial_pin, "value": "Li-ion"},
                )
                assert replaced_definition.status_code == 409
                assert replaced_definition.json()["detail"] == {
                    "code": "attribute_definition_conflict",
                    "attribute_key": "battery_chemistry",
                    "expected_definition_id": first["id"],
                    "expected_definition_revision": 1,
                    "current_definition_id": second["id"],
                    "current_definition_revision": 2,
                }
                stale_revision = await client.put(
                    f"/api/v1/nodes/{item['id']}/attributes/battery_chemistry",
                    headers=headers,
                    json={
                        "expected_version": 2,
                        "expected_definition_id": second["id"],
                        "expected_definition_revision": 1,
                        "value": "LiFePO4",
                    },
                )
                assert stale_revision.status_code == 409
                async with app.state.session_factory() as session:
                    node_after_stale_definition = await session.get(Node, item_id)
                    assert node_after_stale_definition is not None
                    assert node_after_stale_definition.version == 2
                    current_values_after_stale_definition = list(
                        await session.scalars(
                            select(NodeAttributeValue)
                            .where(
                                NodeAttributeValue.workspace_id == workspace_id,
                                NodeAttributeValue.node_id == item_id,
                                NodeAttributeValue.is_current.is_(True),
                            )
                            .order_by(NodeAttributeValue.created_at, NodeAttributeValue.id)
                        )
                    )
                    assert [value.value for value in current_values_after_stale_definition] == [
                        "Li-ion"
                    ]
                    document_after_stale_definition = await session.scalar(
                        select(CatalogueDocument).where(
                            CatalogueDocument.workspace_id == workspace_id,
                            CatalogueDocument.node_id == item_id,
                        )
                    )
                    assert document_after_stale_definition is not None
                    assert document_after_stale_definition.source_version == 2
                    node_audits_after_stale_mutations = await session.scalar(
                        select(func.count(AuditEvent.id)).where(
                            AuditEvent.workspace_id == workspace_id,
                            AuditEvent.subject_type == "node",
                            AuditEvent.subject_id == item_id,
                        )
                    )
                    assert node_audits_after_stale_mutations == node_audits_before_stale_mutations
                updated = await client.put(
                    f"/api/v1/nodes/{item['id']}/attributes/battery_chemistry",
                    headers=headers,
                    json={"expected_version": 2, **successor_pin, "value": "LiFePO4"},
                )
                assert updated.status_code == 200, updated.text
                assert [
                    value["value"]
                    for value in updated.json()["attributes"]
                    if value["key"] == "battery_chemistry"
                    and value["review_state"] not in {"superseded", "rejected"}
                ] == ["LiFePO4"]
                async with app.state.session_factory() as session:
                    node_audits_after_update = await session.scalar(
                        select(func.count(AuditEvent.id)).where(
                            AuditEvent.workspace_id == workspace_id,
                            AuditEvent.subject_type == "node",
                            AuditEvent.subject_id == item_id,
                        )
                    )
                    assert node_audits_after_update is not None

                retired = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{second['id']}/retire",
                    headers=headers,
                    json={"expected_revision": 2},
                )
                assert retired.status_code == 200, retired.text
                assert retired.json()["retired_at"] is not None
                assert "battery_chemistry" not in {
                    row["key"]
                    for row in (await client.get("/api/v1/metadata/attribute-definitions")).json()
                }
                retired_definition_clear = await client.post(
                    f"/api/v1/nodes/{item['id']}/attributes/battery_chemistry/clear",
                    headers=headers,
                    json={"expected_version": 3, **successor_pin},
                )
                assert retired_definition_clear.status_code == 409
                assert retired_definition_clear.json()["detail"]["current_definition_id"] is None
                restored = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{first['id']}/restore",
                    headers=headers,
                    json={"expected_revision": 1},
                )
                assert restored.status_code == 200, restored.text
                assert restored.json()["revision"] == 1
                assert restored.json()["retired_at"] is None

                replaced_definition_clear = await client.post(
                    f"/api/v1/nodes/{item['id']}/attributes/battery_chemistry/clear",
                    headers=headers,
                    json={"expected_version": 3, **successor_pin},
                )
                assert replaced_definition_clear.status_code == 409
                assert (
                    replaced_definition_clear.json()["detail"]["current_definition_id"]
                    == first["id"]
                )
                async with app.state.session_factory() as session:
                    node_after_stale_clears = await session.get(Node, item_id)
                    assert node_after_stale_clears is not None
                    assert node_after_stale_clears.version == 3
                    current_after_stale_clears = list(
                        await session.scalars(
                            select(NodeAttributeValue).where(
                                NodeAttributeValue.workspace_id == workspace_id,
                                NodeAttributeValue.node_id == item_id,
                                NodeAttributeValue.is_current.is_(True),
                            )
                        )
                    )
                    assert [value.value for value in current_after_stale_clears] == ["LiFePO4"]
                    document_after_stale_clears = await session.scalar(
                        select(CatalogueDocument).where(
                            CatalogueDocument.workspace_id == workspace_id,
                            CatalogueDocument.node_id == item_id,
                        )
                    )
                    assert document_after_stale_clears is not None
                    assert document_after_stale_clears.source_version == 3
                    node_audits_after_stale_clears = await session.scalar(
                        select(func.count(AuditEvent.id)).where(
                            AuditEvent.workspace_id == workspace_id,
                            AuditEvent.subject_type == "node",
                            AuditEvent.subject_id == item_id,
                        )
                    )
                    assert node_audits_after_stale_clears == node_audits_after_update

                cleared = await client.post(
                    f"/api/v1/nodes/{item['id']}/attributes/battery_chemistry/clear",
                    headers=headers,
                    json={"expected_version": 3, **initial_pin},
                )
                assert cleared.status_code == 200, cleared.text
                assert not [
                    value
                    for value in cleared.json()["attributes"]
                    if value["key"] == "battery_chemistry"
                    and value["review_state"] not in {"superseded", "rejected"}
                ]
                clear_replay = await client.post(
                    f"/api/v1/nodes/{item['id']}/attributes/battery_chemistry/clear",
                    headers=headers,
                    json={"expected_version": 4, **initial_pin},
                )
                assert clear_replay.status_code == 200, clear_replay.text
                assert clear_replay.json()["version"] == 4

                managed = await client.get("/api/v1/metadata/attribute-definitions/manage")
                assert managed.status_code == 200, managed.text
                managed_custom = [
                    row for row in managed.json() if row["key"] == "battery_chemistry"
                ]
                assert [row["revision"] for row in managed_custom] == [2, 1]
                assert managed_custom[0]["retired_at"] is not None
                assert managed_custom[1]["retired_at"] is None

                async with app.state.session_factory() as session:
                    current_count = await session.scalar(
                        select(func.count(NodeAttributeValue.id))
                        .join(
                            AttributeDefinition,
                            AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
                        )
                        .where(
                            NodeAttributeValue.workspace_id == workspace_id,
                            AttributeDefinition.stable_key == "battery_chemistry",
                            NodeAttributeValue.is_current.is_(True),
                        )
                    )
                    assert current_count == 0
                    audit_actions = list(
                        await session.scalars(
                            select(AuditEvent.action)
                            .where(
                                AuditEvent.workspace_id == workspace_id,
                                AuditEvent.subject_type == "attribute_definition",
                            )
                            .order_by(AuditEvent.occurred_at, AuditEvent.id)
                        )
                    )
                    assert audit_actions == [
                        "attribute_definition.created",
                        "attribute_definition.revised",
                        "attribute_definition.retired",
                        "attribute_definition.restored",
                    ]
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_attribute_definition_retries_follow_current_lifecycle_state(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("attribute-definition-retry-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "property-retries@example.test",
                        "password": "a long property management password",
                        "workspace_name": "Property retry workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}

                create_body = {
                    "stable_key": "retry_contract",
                    "display_name": "Retry contract",
                    "value_type": "text",
                    "value_schema": {},
                    "facetable": True,
                    "display_priority": 9,
                    "applicable_kind_keys": ["item"],
                }
                created = await client.post(
                    "/api/v1/metadata/attribute-definitions",
                    headers=headers,
                    json=create_body,
                )
                assert created.status_code == 201, created.text
                first = created.json()
                assert first["revision"] == 1

                create_replay = await client.post(
                    "/api/v1/metadata/attribute-definitions",
                    headers=headers,
                    json=create_body,
                )
                assert create_replay.status_code == 409

                editable_fields = (
                    "display_name",
                    "value_schema",
                    "facetable",
                    "searchable",
                    "display_priority",
                    "search_weight",
                    "applicable_kind_keys",
                )
                for field in editable_fields:
                    null_only = await client.post(
                        f"/api/v1/metadata/attribute-definitions/{first['id']}/revisions",
                        headers=headers,
                        json={"expected_revision": 1, field: None},
                    )
                    assert null_only.status_code == 422, (field, null_only.text)

                all_null = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{first['id']}/revisions",
                    headers=headers,
                    json={
                        "expected_revision": 1,
                        **dict.fromkeys(editable_fields),
                    },
                )
                assert all_null.status_code == 422, all_null.text

                managed = await client.get("/api/v1/metadata/attribute-definitions/manage")
                assert managed.status_code == 200, managed.text
                history = [row for row in managed.json() if row["key"] == "retry_contract"]
                assert len(history) == 1
                assert history[0]["id"] == first["id"]
                assert history[0]["revision"] == 1
                assert history[0]["retired_at"] is None

                successor_body = {
                    "expected_revision": 1,
                    "display_name": None,
                    "applicable_kind_keys": None,
                    "facetable": False,
                    "display_priority": 0,
                }
                successor_response = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{first['id']}/revisions",
                    headers=headers,
                    json=successor_body,
                )
                assert successor_response.status_code == 201, successor_response.text
                second = successor_response.json()
                assert second["id"] != first["id"]
                assert second["revision"] == 2
                assert second["display_name"] == "Retry contract"
                assert second["applicable_kind_keys"] == ["item"]
                assert second["facetable"] is False
                assert second["display_priority"] == 0

                successor_replay = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{first['id']}/revisions",
                    headers=headers,
                    json=successor_body,
                )
                assert successor_replay.status_code == 409
                managed = await client.get("/api/v1/metadata/attribute-definitions/manage")
                assert managed.status_code == 200, managed.text
                history = [row for row in managed.json() if row["key"] == "retry_contract"]
                assert len(history) == 2

                retire_second_body = {"expected_revision": 2}
                retire_second = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{second['id']}/retire",
                    headers=headers,
                    json=retire_second_body,
                )
                assert retire_second.status_code == 200, retire_second.text
                retire_second_replay = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{second['id']}/retire",
                    headers=headers,
                    json=retire_second_body,
                )
                assert retire_second_replay.status_code == 409

                restore_first_body = {"expected_revision": 1}
                restore_first = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{first['id']}/restore",
                    headers=headers,
                    json=restore_first_body,
                )
                assert restore_first.status_code == 200, restore_first.text
                restore_first_replay = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{first['id']}/restore",
                    headers=headers,
                    json=restore_first_body,
                )
                assert restore_first_replay.status_code == 409

                managed = await client.get("/api/v1/metadata/attribute-definitions/manage")
                assert managed.status_code == 200, managed.text
                history = [row for row in managed.json() if row["key"] == "retry_contract"]
                by_id = {row["id"]: row for row in history}
                assert by_id[first["id"]]["retired_at"] is None
                assert by_id[second["id"]]["retired_at"] is not None

                successor_again = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{first['id']}/revisions",
                    headers=headers,
                    json=successor_body,
                )
                assert successor_again.status_code == 201, successor_again.text
                third = successor_again.json()
                assert third["id"] not in {first["id"], second["id"]}
                assert third["revision"] == 3

                retired_second_replay = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{second['id']}/retire",
                    headers=headers,
                    json=retire_second_body,
                )
                assert retired_second_replay.status_code == 409

                restore_second_body = {"expected_revision": 2}
                restore_second = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{second['id']}/restore",
                    headers=headers,
                    json=restore_second_body,
                )
                assert restore_second.status_code == 200, restore_second.text
                retire_second_again = await client.post(
                    f"/api/v1/metadata/attribute-definitions/{second['id']}/retire",
                    headers=headers,
                    json=retire_second_body,
                )
                assert retire_second_again.status_code == 200, retire_second_again.text

                managed = await client.get("/api/v1/metadata/attribute-definitions/manage")
                assert managed.status_code == 200, managed.text
                history = [row for row in managed.json() if row["key"] == "retry_contract"]
                assert len(history) == 3
                assert {row["id"] for row in history} == {
                    first["id"],
                    second["id"],
                    third["id"],
                }
                assert {row["revision"] for row in history} == {1, 2, 3}
                active = [row for row in history if row["retired_at"] is None]
                assert len(active) <= 1
                assert active == []

                final_create_replay = await client.post(
                    "/api/v1/metadata/attribute-definitions",
                    headers=headers,
                    json=create_body,
                )
                assert final_create_replay.status_code == 409
    finally:
        await _truncate()
