"""Disposable PostgreSQL acceptance for typed catalogue money properties."""

from __future__ import annotations

import importlib.util
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from types import ModuleType, SimpleNamespace
from typing import Any

import httpx
import pytest
import sqlalchemy as sa
from alembic.migration import MigrationContext
from alembic.operations import Operations
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AttributeDefinition,
    Node,
    NodeAttributeValue,
    NodeKind,
    NodeKindAttribute,
    Observation,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    ProcessingStageRevision,
    StageRun,
    TaxonAttribute,
    Workspace,
    WorkspaceMember,
)
from pandary.db.models.search import CatalogueDocument
from pandary.domain.bootstrap import seed_default_valuation_properties
from pandary.domain.valuations import (
    VALUATION_APPLICABLE_KIND_KEYS,
    VALUATION_PROPERTY_DEFINITIONS,
    valuation_property_definition_id,
    valuation_property_value_schema,
)
from pandary.main import create_app
from pandary.processing.attribute_contracts import snapshot_attribute_definitions
from pandary.processing.engine import StageProposal, _apply_proposals, _instruction
from pandary.processing.passive import prepare_work_item
from pandary.processing.prompts import catalogue_proposal_schema
from pandary.processing.proposals import normalize_model_proposal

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


async def _bootstrap(
    client: httpx.AsyncClient,
    *,
    email: str = "valuation@example.test",
    workspace_name: str = "Valuation acceptance",
) -> tuple[dict[str, str], dict[str, Any]]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": email,
            "password": "a long valuation test password",
            "workspace_name": workspace_name,
        },
    )
    assert response.status_code == 201, response.text
    body = response.json()
    return {"X-CSRF-Token": body["csrf_token"]}, body


async def _create_existing_workspace(
    app: Any,
    *,
    owner_id: uuid.UUID,
    slug: str,
    custom_definitions: bool = False,
) -> uuid.UUID:
    workspace_id = uuid.uuid7()
    async with app.state.session_factory() as session:
        session.add(
            Workspace(
                id=workspace_id,
                owner_account_id=owner_id,
                name=slug,
                slug=slug,
            )
        )
        session.add(
            WorkspaceMember(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                account_id=owner_id,
                role="owner",
            )
        )
        await session.flush()
        for position, key in enumerate(VALUATION_APPLICABLE_KIND_KEYS):
            session.add(
                NodeKind(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    stable_key=key,
                    display_name=key.title(),
                    icon="shapes",
                    is_system=True,
                    sort_order=position,
                )
            )
        if custom_definitions:
            session.add_all(
                [
                    AttributeDefinition(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="purchase_price",
                        revision=1,
                        display_name="Archived custom purchase price",
                        value_type="text",
                        value_schema={"maxLength": 80},
                        facetable=True,
                        searchable=False,
                        display_priority=7,
                        is_system=False,
                        retired_at=datetime.now(UTC),
                    ),
                    AttributeDefinition(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="resale_value",
                        revision=1,
                        display_name="Custom resale note",
                        value_type="text",
                        value_schema={"maxLength": 120},
                        facetable=True,
                        searchable=True,
                        display_priority=12,
                        is_system=False,
                    ),
                ]
            )
        await session.commit()
    return workspace_id


def _migration_module() -> ModuleType:
    path = (
        Path(__file__).parents[2]
        / "migrations"
        / "versions"
        / "d8a012b5e437_seed_valuation_properties.py"
    )
    spec = importlib.util.spec_from_file_location("valuation_seed_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


async def _run_migration(action: str) -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:

            def run(sync_connection: sa.Connection) -> None:
                migration = _migration_module()
                migration.op = Operations(MigrationContext.configure(sync_connection))
                getattr(migration, action)()

            await connection.run_sync(run)
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_new_workspace_valuation_seed_is_deterministic_and_idempotent(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("valuation-seed-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):  # noqa: SIM117
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                _headers, bootstrap = await _bootstrap(client)
                workspace_id = uuid.UUID(bootstrap["workspace"]["id"])
                async with app.state.session_factory() as session:
                    await seed_default_valuation_properties(session, workspace_id)
                    await seed_default_valuation_properties(session, workspace_id)
                    await session.commit()
                    definitions = list(
                        await session.scalars(
                            select(AttributeDefinition)
                            .where(
                                AttributeDefinition.workspace_id == workspace_id,
                                AttributeDefinition.stable_key.in_(
                                    [key for key, *_rest in VALUATION_PROPERTY_DEFINITIONS]
                                ),
                            )
                            .order_by(AttributeDefinition.stable_key)
                        )
                    )
                    assert len(definitions) == 2
                    definitions_by_key = {
                        definition.stable_key: definition for definition in definitions
                    }
                    for (
                        key,
                        display_name,
                        _basis_values,
                        priority,
                    ) in VALUATION_PROPERTY_DEFINITIONS:
                        definition = definitions_by_key[key]
                        assert definition.value_type == "json"
                        assert definition.display_name == display_name
                        assert definition.display_priority == priority
                        assert definition.value_schema == valuation_property_value_schema(key)
                        assert definition.facetable is False
                        assert definition.searchable is True
                        assert definition.is_system is True
                        assert definition.id == valuation_property_definition_id(
                            workspace_id, definition.stable_key
                        )
                    links = list(
                        await session.execute(
                            select(NodeKind.stable_key, AttributeDefinition.stable_key)
                            .join(
                                NodeKindAttribute,
                                (NodeKindAttribute.node_kind_id == NodeKind.id)
                                & (NodeKindAttribute.workspace_id == NodeKind.workspace_id),
                            )
                            .join(
                                AttributeDefinition,
                                (
                                    AttributeDefinition.id
                                    == NodeKindAttribute.attribute_definition_id
                                )
                                & (
                                    AttributeDefinition.workspace_id
                                    == NodeKindAttribute.workspace_id
                                ),
                            )
                            .where(
                                NodeKind.workspace_id == workspace_id,
                                AttributeDefinition.stable_key.in_(
                                    [key for key, *_rest in VALUATION_PROPERTY_DEFINITIONS]
                                ),
                            )
                        )
                    )
                    assert len(links) == 6
                    assert set(links) == {
                        (kind_key, property_key)
                        for kind_key in VALUATION_APPLICABLE_KIND_KEYS
                        for property_key, _name, _basis, _priority in (
                            VALUATION_PROPERTY_DEFINITIONS
                        )
                    }
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_migration_backfills_existing_and_preserves_history_across_noop_downgrade(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("valuation-migration-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):  # noqa: SIM117
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                _headers, bootstrap = await _bootstrap(client)
                owner_id = uuid.UUID(bootstrap["account"]["id"])
                workspace_id = await _create_existing_workspace(
                    app, owner_id=owner_id, slug="valuation-existing-workspace"
                )
                custom_workspace_id = await _create_existing_workspace(
                    app,
                    owner_id=owner_id,
                    slug="valuation-custom-history",
                    custom_definitions=True,
                )
                async with app.state.session_factory() as session:
                    category_policy_count = int(
                        await session.scalar(select(func.count(TaxonAttribute.taxon_id))) or 0
                    )

                await _run_migration("upgrade")
                async with app.state.session_factory() as session:
                    definitions = list(
                        await session.scalars(
                            select(AttributeDefinition).where(
                                AttributeDefinition.workspace_id == workspace_id
                            )
                        )
                    )
                    assert {row.stable_key for row in definitions} == {
                        "purchase_price",
                        "resale_value",
                    }
                    for definition in definitions:
                        assert definition.value_type == "json"
                        assert definition.value_schema == valuation_property_value_schema(
                            definition.stable_key
                        )
                    item_kind = await session.scalar(
                        select(NodeKind).where(
                            NodeKind.workspace_id == workspace_id,
                            NodeKind.stable_key == "item",
                        )
                    )
                    assert item_kind is not None
                    purchase = next(
                        row for row in definitions if row.stable_key == "purchase_price"
                    )
                    node = Node(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        kind_id=item_kind.id,
                        created_by_account_id=owner_id,
                        provisional_name="Migration value witness",
                        properties={},
                        record_state="ready",
                    )
                    session.add(node)
                    await session.flush()
                    money_value = {"amount": "0.00", "currency": "EUR", "basis": "user_provided"}
                    value = NodeAttributeValue(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=node.id,
                        attribute_definition_id=purchase.id,
                        value=money_value,
                        source_kind="user",
                        review_state="edited",
                        is_current=True,
                    )
                    session.add(value)
                    await session.commit()
                    value_id = value.id

                await _run_migration("downgrade")
                await _run_migration("upgrade")
                async with app.state.session_factory() as session:
                    seeded_count = int(
                        await session.scalar(
                            select(func.count(AttributeDefinition.id)).where(
                                AttributeDefinition.workspace_id == workspace_id,
                                AttributeDefinition.stable_key.in_(
                                    ["purchase_price", "resale_value"]
                                ),
                            )
                        )
                        or 0
                    )
                    link_count = int(
                        await session.scalar(
                            select(func.count(NodeKindAttribute.attribute_definition_id))
                            .join(
                                AttributeDefinition,
                                (
                                    AttributeDefinition.id
                                    == NodeKindAttribute.attribute_definition_id
                                )
                                & (
                                    AttributeDefinition.workspace_id
                                    == NodeKindAttribute.workspace_id
                                ),
                            )
                            .where(
                                NodeKindAttribute.workspace_id == workspace_id,
                                AttributeDefinition.stable_key.in_(
                                    ["purchase_price", "resale_value"]
                                ),
                            )
                        )
                        or 0
                    )
                    retained_value = await session.get(NodeAttributeValue, value_id)
                    assert seeded_count == 2
                    assert link_count == 6
                    assert retained_value is not None and retained_value.value == money_value

                    preserved = list(
                        await session.scalars(
                            select(AttributeDefinition)
                            .where(AttributeDefinition.workspace_id == custom_workspace_id)
                            .order_by(AttributeDefinition.stable_key)
                        )
                    )
                    preserved_contracts = [
                        (row.stable_key, row.value_type, row.value_schema) for row in preserved
                    ]
                    assert preserved_contracts == [
                        ("purchase_price", "text", {"maxLength": 80}),
                        ("resale_value", "text", {"maxLength": 120}),
                    ]
                    assert preserved[0].retired_at is not None
                    assert preserved[1].retired_at is None
                    await seed_default_valuation_properties(session, custom_workspace_id)
                    await session.commit()
                    assert (
                        int(
                            await session.scalar(
                                select(func.count(AttributeDefinition.id)).where(
                                    AttributeDefinition.workspace_id == custom_workspace_id,
                                    AttributeDefinition.stable_key.in_(
                                        ["purchase_price", "resale_value"]
                                    ),
                                )
                            )
                            or 0
                        )
                        == 2
                    )
                    assert (
                        int(await session.scalar(select(func.count(TaxonAttribute.taxon_id))) or 0)
                        == category_policy_count
                    )
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_manual_model_review_and_passive_money_values_keep_json_precision(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("valuation-path-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):  # noqa: SIM117
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client:
                headers, bootstrap = await _bootstrap(client)
                workspace_id = uuid.UUID(bootstrap["workspace"]["id"])
                account_id = uuid.UUID(bootstrap["account"]["id"])
                node_response = await client.post(
                    "/api/v1/nodes",
                    headers=headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "operation_id": str(uuid.uuid7()),
                        "kind_key": "item",
                        "provisional_name": "Valued object",
                        "properties": {},
                    },
                )
                assert node_response.status_code == 201, node_response.text
                node_id = uuid.UUID(node_response.json()["id"])
                definitions_response = await client.get(
                    "/api/v1/metadata/attribute-definitions",
                    params={"kind_key": "item"},
                )
                assert definitions_response.status_code == 200, definitions_response.text
                definitions = {
                    row["key"]: row
                    for row in definitions_response.json()
                    if row["key"] in {"purchase_price", "resale_value"}
                }
                purchase = definitions["purchase_price"]
                resale = definitions["resale_value"]
                user_price = {"amount": "249.99", "currency": "USD", "basis": "user_provided"}
                set_operation = uuid.uuid7()
                set_payload = {
                    "expected_version": 1,
                    "expected_definition_id": purchase["id"],
                    "expected_definition_revision": purchase["revision"],
                    "value": user_price,
                    "operation_id": str(set_operation),
                }
                set_headers = {**headers, "Idempotency-Key": str(set_operation)}
                first_set = await client.put(
                    f"/api/v1/nodes/{node_id}/attributes/purchase_price",
                    headers=set_headers,
                    json=set_payload,
                )
                assert first_set.status_code == 200, first_set.text
                replayed_set = await client.put(
                    f"/api/v1/nodes/{node_id}/attributes/purchase_price",
                    headers=set_headers,
                    json=set_payload,
                )
                assert replayed_set.status_code == 200
                assert replayed_set.json() == first_set.json()
                assert (
                    next(
                        row
                        for row in first_set.json()["attributes"]
                        if row["key"] == "purchase_price"
                    )["value"]
                    == user_price
                )

                clear_operation = uuid.uuid7()
                clear_payload = {
                    "expected_version": 2,
                    "expected_definition_id": purchase["id"],
                    "expected_definition_revision": purchase["revision"],
                    "operation_id": str(clear_operation),
                }
                clear_headers = {**headers, "Idempotency-Key": str(clear_operation)}
                cleared = await client.post(
                    f"/api/v1/nodes/{node_id}/attributes/purchase_price/clear",
                    headers=clear_headers,
                    json=clear_payload,
                )
                assert cleared.status_code == 200, cleared.text
                clear_replay = await client.post(
                    f"/api/v1/nodes/{node_id}/attributes/purchase_price/clear",
                    headers=clear_headers,
                    json=clear_payload,
                )
                assert clear_replay.status_code == 200
                assert clear_replay.json() == cleared.json()
                assert all(row["key"] != "purchase_price" for row in cleared.json()["attributes"])

                second_set_operation = uuid.uuid7()
                second_set_payload = {
                    **set_payload,
                    "expected_version": 3,
                    "operation_id": str(second_set_operation),
                }
                second_set = await client.put(
                    f"/api/v1/nodes/{node_id}/attributes/purchase_price",
                    headers={**headers, "Idempotency-Key": str(second_set_operation)},
                    json=second_set_payload,
                )
                assert second_set.status_code == 200, second_set.text

                async with app.state.session_factory() as session:
                    observation = Observation(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        node_id=node_id,
                        kind="note",
                        raw_user_text="Please estimate the resale value in EUR.",
                        actor_account_id=account_id,
                        client_operation_id=uuid.uuid7(),
                    )
                    profile = ProcessingProfile(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key=f"valuation-{uuid.uuid7()}",
                        display_name="Valuation fixture",
                    )
                    session.add_all([observation, profile])
                    await session.flush()
                    profile_revision = ProcessingProfileRevision(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        profile_id=profile.id,
                        revision=1,
                        execution_mode="passive",
                        execution_policy="unified",
                    )
                    session.add(profile_revision)
                    await session.flush()
                    stage = ProcessingStageRevision(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        profile_revision_id=profile_revision.id,
                        stable_key="catalogue",
                        position=0,
                        prompt_revision="valuation-fixture",
                        schema_revision="valuation-v1",
                    )
                    run = ProcessingRun(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        profile_revision_id=profile_revision.id,
                        observation_id=observation.id,
                        requested_by_account_id=account_id,
                        idempotency_key=f"valuation-run-{uuid.uuid7()}",
                        state="running",
                        input_manifest={},
                    )
                    session.add_all([stage, run])
                    await session.flush()
                    stage_run = StageRun(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        processing_run_id=run.id,
                        stage_revision_id=stage.id,
                        attempt=1,
                        state="running",
                        idempotency_key=f"valuation-stage-{uuid.uuid7()}",
                    )
                    session.add(stage_run)
                    await session.flush()
                    definition_rows = list(
                        await session.scalars(
                            select(AttributeDefinition)
                            .where(
                                AttributeDefinition.workspace_id == workspace_id,
                                AttributeDefinition.stable_key.in_(
                                    ["purchase_price", "resale_value"]
                                ),
                                AttributeDefinition.retired_at.is_(None),
                            )
                            .order_by(AttributeDefinition.stable_key)
                        )
                    )
                    frozen = snapshot_attribute_definitions(definition_rows)
                    model_resale = {
                        "amount": "300.00",
                        "currency": "EUR",
                        "basis": "estimate",
                        "notes": "Approximate model estimate; condition is uncertain.",
                    }
                    proposal = normalize_model_proposal(
                        {
                            "attributes": [
                                {
                                    "key": "purchase_price",
                                    "value": {
                                        "amount": "999.99",
                                        "currency": "USD",
                                        "basis": "user_provided",
                                    },
                                },
                                {"key": "resale_value", "value": model_resale},
                            ]
                        },
                        allowed_output_fields=frozenset({"attributes"}),
                    )
                    applied, issues = await _apply_proposals(
                        session,
                        run=run,
                        proposals=[StageProposal(stage_run, proposal, [], frozen)],
                        allow_decomposition=False,
                    )
                    assert applied == 1
                    assert any(
                        "Kept confirmed attribute 'purchase_price'" in issue for issue in issues
                    )
                    packet_run = ProcessingRun(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        profile_revision_id=profile_revision.id,
                        observation_id=observation.id,
                        requested_by_account_id=account_id,
                        idempotency_key=f"valuation-passive-run-{uuid.uuid7()}",
                        state="waiting_external",
                        input_manifest={},
                    )
                    session.add(packet_run)
                    await session.flush()
                    packet_stage = StageRun(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        processing_run_id=packet_run.id,
                        stage_revision_id=stage.id,
                        attempt=1,
                        state="waiting_external",
                        idempotency_key=f"valuation-passive-stage-{uuid.uuid7()}",
                    )
                    session.add(packet_stage)
                    run.state = "needs_review"
                    stage_run.state = "succeeded"
                    stage_run.completed_at = datetime.now(UTC)
                    await session.flush()
                    instruction = _instruction(
                        stage,
                        [SimpleNamespace(stable_key="visual_identification")],
                        "purchase_price, resale_value",
                        "item, book, document",
                        "",
                        "suggest",
                        frozenset({"attributes"}),
                        [],
                        attribute_definitions=frozen,
                    )
                    packet = {
                        "schema": "pandary.passive-work.v1",
                        "instruction": instruction,
                        "response_schema": catalogue_proposal_schema(
                            allowed_output_fields=frozenset({"attributes"}),
                            attribute_definitions=frozen,
                        ),
                        "attribute_definitions": frozen,
                    }
                    passive_item = await prepare_work_item(
                        session, run=packet_run, stage_run=packet_stage, packet=packet
                    )
                    assert passive_item.packet["response_schema"] == packet["response_schema"]
                    assert "explicitly asks for one" in passive_item.packet["instruction"]
                    entries = passive_item.packet["response_schema"]["properties"]["attributes"][
                        "items"
                    ]["oneOf"]
                    assert len(entries) == 2
                    for entry in entries:
                        properties = entry["properties"]
                        assert "unit" not in properties
                        assert properties["value"]["required"] == ["amount", "currency", "basis"]
                    current_values = list(
                        await session.execute(
                            select(NodeAttributeValue, AttributeDefinition)
                            .join(
                                AttributeDefinition,
                                AttributeDefinition.id
                                == NodeAttributeValue.attribute_definition_id,
                            )
                            .where(
                                NodeAttributeValue.workspace_id == workspace_id,
                                NodeAttributeValue.node_id == node_id,
                                NodeAttributeValue.is_current.is_(True),
                            )
                        )
                    )
                    current_by_key = {
                        definition.stable_key: value for value, definition in current_values
                    }
                    assert current_by_key["purchase_price"].value == user_price
                    assert current_by_key["purchase_price"].numeric_value is None
                    assert current_by_key["resale_value"].value == model_resale
                    assert current_by_key["resale_value"].numeric_value is None
                    projected = await session.scalar(
                        select(CatalogueDocument).where(
                            CatalogueDocument.workspace_id == workspace_id,
                            CatalogueDocument.node_id == node_id,
                        )
                    )
                    assert projected is not None
                    assert projected.attributes["purchase_price"] == user_price
                    assert projected.attributes["resale_value"] == model_resale
                    proposal_value_id = current_by_key["resale_value"].id
                    await session.commit()

                review = await client.get("/api/v1/review?limit=500", headers=headers)
                assert review.status_code == 200, review.text
                resale_proposal = next(
                    row
                    for row in review.json()["proposals"]
                    if row["subject_type"] == "attribute" and row["field_key"] == "resale_value"
                )
                invalid_edit = await client.post(
                    "/api/v1/review/decisions",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "actions": [
                            {
                                "proposal_id": resale_proposal["id"],
                                "subject_type": "attribute",
                                "decision": "edit",
                                "edited_value": {
                                    "amount": "310.00",
                                    "currency": "EUR",
                                    "basis": "estimate",
                                    "unexpected": True,
                                },
                            }
                        ],
                    },
                )
                assert invalid_edit.status_code == 422
                valid_edit = {
                    "amount": "310.00",
                    "currency": "EUR",
                    "basis": "estimate",
                    "as_of": "2026-10-10",
                    "notes": "Approximate estimate; the object's condition is uncertain.",
                }
                edited = await client.post(
                    "/api/v1/review/decisions",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "actions": [
                            {
                                "proposal_id": resale_proposal["id"],
                                "subject_type": "attribute",
                                "decision": "edit",
                                "edited_value": valid_edit,
                            }
                        ],
                    },
                )
                assert edited.status_code == 200, edited.text
                assert edited.json()["decided"] == 1
                readback = await client.get(f"/api/v1/nodes/{node_id}", headers=headers)
                assert readback.status_code == 200, readback.text
                assert (
                    next(
                        row for row in readback.json()["attributes"] if row["key"] == "resale_value"
                    )["value"]
                    == valid_edit
                )
                async with app.state.session_factory() as session:
                    edited_value = await session.get(NodeAttributeValue, proposal_value_id)
                    assert edited_value is not None and not edited_value.is_current
                    current_resale = await session.scalar(
                        select(NodeAttributeValue).where(
                            NodeAttributeValue.workspace_id == workspace_id,
                            NodeAttributeValue.node_id == node_id,
                            NodeAttributeValue.is_current.is_(True),
                            NodeAttributeValue.attribute_definition_id == uuid.UUID(resale["id"]),
                        )
                    )
                    current_purchase = await session.scalar(
                        select(NodeAttributeValue).where(
                            NodeAttributeValue.workspace_id == workspace_id,
                            NodeAttributeValue.node_id == node_id,
                            NodeAttributeValue.is_current.is_(True),
                            NodeAttributeValue.attribute_definition_id == uuid.UUID(purchase["id"]),
                        )
                    )
                    projected = await session.scalar(
                        select(CatalogueDocument).where(
                            CatalogueDocument.workspace_id == workspace_id,
                            CatalogueDocument.node_id == node_id,
                        )
                    )
                    assert current_resale is not None
                    assert current_resale.value == valid_edit
                    assert current_resale.source_kind == "user"
                    assert current_resale.review_state == "edited"
                    assert current_resale.numeric_value is None
                    assert current_resale.unit is None
                    assert current_purchase is not None and current_purchase.value == user_price
                    assert current_purchase.source_kind == "user"
                    assert projected is not None
                    assert projected.attributes["purchase_price"] == user_price
                    assert projected.attributes["resale_value"] == valid_edit
    finally:
        await _truncate()
