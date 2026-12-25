import hashlib
import json
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy import inspect as sa_inspect
from sqlalchemy.ext.asyncio import AsyncSession, create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AttributeDefinition,
    AuditEvent,
    CatalogueDocument,
    ChangeEvent,
    Embedding,
    MediaAsset,
    ModelEndpoint,
    ModelRole,
    ModelRoleRevision,
    Node,
    NodeAttributeValue,
    NodeFieldValue,
    NodeReclassificationSet,
    NodeTag,
    NodeTaxonValue,
    ObservationMedia,
    OutboxEvent,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    ProcessingRunCommand,
    ProcessingStageRevision,
    ProviderConnection,
    ReviewDecision,
    StageRun,
    Tag,
    Taxon,
)
from pandary.main import create_app
from pandary.worker import _handle_event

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
            "email": "reclassification@example.test",
            "password": "a long reclassification password",
            "workspace_name": "Reclassification",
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
    client: httpx.AsyncClient, *, headers: dict[str, str]
) -> tuple[uuid.UUID, uuid.UUID]:
    node_id, observation_id = uuid.uuid7(), uuid.uuid7()
    response = await client.post(
        "/api/v1/ingestion-batches",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "client_operation_id": str(uuid.uuid7()),
            "mode": "loose_item",
            "processing_intent": "none",
            "entries": [
                {
                    "id": str(uuid.uuid7()),
                    "client_entry_id": str(uuid.uuid7()),
                    "node_id": str(node_id),
                    "observation_id": str(observation_id),
                    "kind": "photo",
                    "node_kind_key": "item",
                    "note": "A small white device with a paper slot.",
                    "expected_upload_count": 0,
                }
            ],
        },
    )
    assert response.status_code == 201, response.text
    return node_id, observation_id


async def _seed_single_stage_capture_default(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
) -> ProcessingProfileRevision:
    connection = ProviderConnection(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        provider_type="openai_compatible",
        display_name=f"reclassification-{uuid.uuid7()}",
        base_url="https://models.example.test/v1",
        auth_strategy="none",
        transport_settings={},
        budget_policy={},
        lifecycle_state="active",
        health_state="healthy",
    )
    session.add(connection)
    await session.flush()
    endpoint = ModelEndpoint(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        connection_id=connection.id,
        provider_model_id="test-catalogue-model",
        display_alias=f"reclassification-{uuid.uuid7()}",
        revision=1,
        api_dialect="openai_chat",
        lifecycle_state="active",
        pricing={},
        rate_limits={},
        reasoning_mapping={},
        default_parameters={},
    )
    role = ModelRole(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        stable_key=f"reclassification-{uuid.uuid7()}",
        display_name="Reclassification role",
    )
    role_revision = ModelRoleRevision(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        role_id=role.id,
        revision=1,
        primary_endpoint_id=endpoint.id,
        fallback_endpoint_ids=[],
        lifecycle_state="active",
    )
    profile = ProcessingProfile(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        stable_key=f"reclassification-{uuid.uuid7()}",
        display_name="Reclassification capture default",
        is_capture_default=True,
    )
    session.add_all([endpoint, role, profile])
    await session.flush()
    profile_revision = ProcessingProfileRevision(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        profile_id=profile.id,
        revision=1,
        execution_policy="unified",
        lifecycle_state="active",
        resource_policy={},
    )
    session.add_all([role_revision, profile_revision])
    await session.flush()
    stage = ProcessingStageRevision(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        profile_revision_id=profile_revision.id,
        role_revision_id=role_revision.id,
        stable_key="catalogue",
        position=0,
        prompt_revision="1",
        schema_revision="1",
        stage_policy={},
    )
    session.add(stage)
    await session.commit()
    return profile_revision


def _candidate_snapshot(
    *,
    fields: dict[str, object] | None = None,
    attributes: list[dict[str, object]] | None = None,
    taxonomy_paths: list[list[str]] | None = None,
    tags: list[str] | None = None,
) -> dict[str, object]:
    values: dict[str, object] = {}
    if fields:
        values.update(fields)
    if attributes:
        values["attributes"] = attributes
    if taxonomy_paths is not None:
        values["taxonomy_paths"] = taxonomy_paths
    if tags is not None:
        values["tags"] = tags
    return {
        "schema_version": 1,
        "removal_semantics": "not_expressed",
        "proposed_values": values,
        "present": {
            "field_keys": sorted(fields or {}),
            "attribute_keys": sorted(str(attribute["key"]) for attribute in attributes or []),
            "taxonomy_paths": taxonomy_paths or [],
            "tag_names": sorted(tag.casefold() for tag in tags or []),
        },
    }


async def _promote_reclassification_to_proposed(
    session: AsyncSession,
    *,
    reclassification_id: uuid.UUID,
    candidate_snapshot: dict[str, object],
) -> NodeReclassificationSet:
    record = await session.get(NodeReclassificationSet, reclassification_id)
    assert record is not None
    assert record.state == "generating"
    record.state = "proposed"
    record.candidate_snapshot = candidate_snapshot
    record.validation_report = {"valid": True}
    record.version += 1
    await session.commit()
    return record


async def _request_proposed_reclassification(
    client: httpx.AsyncClient,
    *,
    app: Any,
    headers: dict[str, str],
    node_id: uuid.UUID,
    observation_id: uuid.UUID,
    idempotency_key: str,
    candidate_snapshot: dict[str, object],
) -> dict[str, object]:
    response = await client.post(
        f"/api/v1/nodes/{node_id}/reclassifications",
        headers=headers,
        json={"idempotency_key": idempotency_key, "observation_id": str(observation_id)},
    )
    assert response.status_code == 201, response.text
    body = response.json()
    async with app.state.session_factory() as session:
        await _promote_reclassification_to_proposed(
            session,
            reclassification_id=uuid.UUID(body["id"]),
            candidate_snapshot=candidate_snapshot,
        )
    refreshed = await client.get(f"/api/v1/reclassifications/{body['id']}", headers=headers)
    assert refreshed.status_code == 200, refreshed.text
    return refreshed.json()


@pytest.mark.asyncio
async def test_reclassification_is_ready_only_idempotent_and_does_not_mutate_current_record(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("reclassification-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, _ = await _bootstrap(client)
                node_id, observation_id = await _capture(client, headers=headers)
                payload = {
                    "idempotency_key": "reclassify-captured",
                    "observation_id": str(observation_id),
                    "correction_note": "  This is a Bluetooth receipt printer, not a power bank.  ",
                }
                captured = await client.post(
                    f"/api/v1/nodes/{node_id}/reclassifications", headers=headers, json=payload
                )
                assert captured.status_code == 409, captured.text

                async with app.state.session_factory() as session:
                    profile_revision = await _seed_single_stage_capture_default(
                        session, workspace_id=workspace_id
                    )
                    node = await session.get(Node, node_id)
                    assert node is not None
                    node.record_state = "ready"
                    node.provisional_name = "Portable Power Bank"
                    node.description = "The old current description."
                    node.properties = {"classification": "power-bank"}
                    await session.commit()

                payload["idempotency_key"] = "reclassify-ready"
                created = await client.post(
                    f"/api/v1/nodes/{node_id}/reclassifications", headers=headers, json=payload
                )
                assert created.status_code == 201, created.text
                body = created.json()
                assert body["state"] == "generating"
                assert body["reused"] is False
                assert body["profile_revision_id"] == str(profile_revision.id)
                assert (
                    body["correction_note"]
                    == "This is a Bluetooth receipt printer, not a power bank."
                )
                assert body["evidence_media"] == []
                assert body["baseline_snapshot"]["node"] == {
                    "id": str(node_id),
                    "record_state": "ready",
                    "version": 1,
                    "provisional_name": "Portable Power Bank",
                    "description": "The old current description.",
                    "properties": {"classification": "power-bank"},
                    "representative_media_id": None,
                }

                replay = await client.post(
                    f"/api/v1/nodes/{node_id}/reclassifications", headers=headers, json=payload
                )
                assert replay.status_code == 200, replay.text
                assert replay.json() == {**body, "reused": True}

                different_key = {**payload, "idempotency_key": "reclassify-ready-second-key"}
                collapsed = await client.post(
                    f"/api/v1/nodes/{node_id}/reclassifications",
                    headers=headers,
                    json=different_key,
                )
                assert collapsed.status_code == 200, collapsed.text
                assert collapsed.json() == {**body, "reused": True}

                generic_rerun = await client.post(
                    f"/api/v1/processing-runs/{body['processing_run_id']}/rerun",
                    headers=headers,
                    json={},
                )
                assert generic_rerun.status_code == 409, generic_rerun.text
                assert "cannot create ordinary reruns" in generic_rerun.json()["detail"]

                listed = await client.get("/api/v1/reclassifications", headers=headers)
                assert listed.status_code == 200, listed.text
                assert listed.json()["reclassifications"] == [{**body, "reused": False}]
                assert "sha256" not in listed.text
                assert "storage_key" not in listed.text

                async with app.state.session_factory() as session:
                    records = list(
                        (
                            await session.scalars(
                                select(NodeReclassificationSet).where(
                                    NodeReclassificationSet.workspace_id == workspace_id,
                                    NodeReclassificationSet.node_id == node_id,
                                )
                            )
                        ).all()
                    )
                    assert len(records) == 1
                    record = records[0]
                    run = await session.get(ProcessingRun, record.processing_run_id)
                    node_after = await session.get(Node, node_id)
                    dispatches = await session.scalar(
                        select(func.count(OutboxEvent.id)).where(
                            OutboxEvent.workspace_id == workspace_id,
                            OutboxEvent.topic == "processing.run",
                        )
                    )
                    assert run is not None
                    assert node_after is not None
                    assert run.input_manifest["source"] == "node_reclassification"
                    assert run.input_manifest["target_node_id"] == str(node_id)
                    assert run.input_manifest["reclassification_set_id"] == str(record.id)
                    assert run.input_manifest["context_note"] == body["correction_note"]
                    assert record.baseline_digest
                    assert dispatches == 1
                    assert (
                        node_after.record_state,
                        node_after.provisional_name,
                        node_after.description,
                        node_after.properties,
                    ) == (
                        "ready",
                        "Portable Power Bank",
                        "The old current description.",
                        {"classification": "power-bank"},
                    )
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_reclassification_requires_declared_uploads_and_all_available_attachments(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("reclassification-upload-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, _ = await _bootstrap(client)
                node_id, observation_id = uuid.uuid7(), uuid.uuid7()
                entry_id = uuid.uuid7()
                captured = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "client_operation_id": str(uuid.uuid7()),
                        "mode": "loose_item",
                        "processing_intent": "none",
                        "entries": [
                            {
                                "id": str(entry_id),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(node_id),
                                "observation_id": str(observation_id),
                                "kind": "photo",
                                "node_kind_key": "item",
                                "note": "A small receipt printer.",
                                "expected_upload_count": 1,
                            }
                        ],
                    },
                )
                assert captured.status_code == 201, captured.text
                async with app.state.session_factory() as session:
                    await _seed_single_stage_capture_default(session, workspace_id=workspace_id)
                    node = await session.get(Node, node_id)
                    assert node is not None
                    node.record_state = "ready"
                    await session.commit()

                async def request_reclassification(key: str) -> httpx.Response:
                    return await client.post(
                        f"/api/v1/nodes/{node_id}/reclassifications",
                        headers=headers,
                        json={
                            "idempotency_key": key,
                            "observation_id": str(observation_id),
                        },
                    )

                missing = await request_reclassification("missing-declared-upload")
                assert missing.status_code == 409, missing.text
                assert "upload is incomplete" in missing.json()["detail"]

                image = b"\xff\xd8\xff" + b"replacement-printer" * 32
                rejected = await client.post(
                    "/api/v1/media/uploads",
                    headers=headers,
                    json={
                        "client_upload_id": str(uuid.uuid7()),
                        "ingestion_entry_id": str(entry_id),
                        "expected_sha256": "0" * 64,
                        "expected_size": len(image),
                        "mime_type": "image/jpeg",
                    },
                )
                assert rejected.status_code == 201, rejected.text
                rejected_body = await client.put(
                    f"/api/v1/media/uploads/{rejected.json()['id']}",
                    headers={**headers, "Content-Type": "application/octet-stream"},
                    content=image,
                )
                assert rejected_body.status_code == 422, rejected_body.text

                replacement = await client.post(
                    "/api/v1/media/uploads",
                    headers=headers,
                    json={
                        "client_upload_id": str(uuid.uuid7()),
                        "ingestion_entry_id": str(entry_id),
                        "expected_sha256": hashlib.sha256(image).hexdigest(),
                        "expected_size": len(image),
                        "mime_type": "image/jpeg",
                    },
                )
                assert replacement.status_code == 201, replacement.text
                committed = await client.put(
                    f"/api/v1/media/uploads/{replacement.json()['id']}",
                    headers={**headers, "Content-Type": "application/octet-stream"},
                    content=image,
                )
                assert committed.status_code == 200, committed.text

                async with app.state.session_factory() as session:
                    unavailable = MediaAsset(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        sha256="f" * 64,
                        storage_key=f"unavailable/{uuid.uuid7()}",
                        mime_type="image/jpeg",
                        byte_size=1,
                        status="pending",
                        derivation={},
                    )
                    session.add(unavailable)
                    session.add(
                        ObservationMedia(
                            workspace_id=workspace_id,
                            observation_id=observation_id,
                            media_asset_id=unavailable.id,
                            role="original",
                            position=1,
                        )
                    )
                    await session.commit()

                unavailable_result = await request_reclassification("unavailable-attachment")
                assert unavailable_result.status_code == 409, unavailable_result.text
                assert "must be available" in unavailable_result.json()["detail"]

                async with app.state.session_factory() as session:
                    pending = await session.get(MediaAsset, unavailable.id)
                    assert pending is not None
                    pending.status = "available"
                    await session.commit()

                # The rejected historical upload cannot poison the committed replacement.
                accepted = await request_reclassification("successful-replacement")
                assert accepted.status_code == 201, accepted.text
                assert accepted.json()["evidence_media"][0]["mime_type"] == "image/jpeg"
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_worker_stores_reclassification_candidate_without_mutating_live_catalogue(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("reclassification-worker-secret"),
    )
    app = create_app(settings)
    observed_prompt = ""

    def provider_handler(request: httpx.Request) -> httpx.Response:
        nonlocal observed_prompt
        if request.url.path.endswith("/chat/completions"):
            observed_prompt = request.content.decode()
            proposal = {
                "title": "Portable Bluetooth receipt printer",
                "description": "A compact white thermal receipt printer.",
                "attributes": [{"key": "colour", "value": "white"}],
                "categories": [{"stable_key": "electronics_printers"}],
                "tags": ["thermal", "bluetooth"],
            }
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps(proposal)}}],
                    "usage": {"total_tokens": 21},
                },
            )
        return httpx.Response(404)

    try:
        async with app.router.lifespan_context(app):
            original_http = app.state.external_http
            app.state.external_http = httpx.AsyncClient(
                transport=httpx.MockTransport(provider_handler), follow_redirects=False
            )
            await original_http.aclose()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, _ = await _bootstrap(client)
                categories = await client.get("/api/v1/metadata/categories", headers=headers)
                assert categories.status_code == 200, categories.text
                electronics_id = next(
                    item["id"] for item in categories.json() if item["stable_key"] == "electronics"
                )
                printers = await client.post(
                    "/api/v1/metadata/categories",
                    headers=headers,
                    json={
                        "parent_id": electronics_id,
                        "stable_key": "electronics_printers",
                        "display_name": "Printers",
                        "operation_id": str(uuid.uuid7()),
                    },
                )
                assert printers.status_code == 201, printers.text
                node_id, observation_id = await _capture(client, headers=headers)
                async with app.state.session_factory() as session:
                    await _seed_single_stage_capture_default(session, workspace_id=workspace_id)
                    node = await session.get(Node, node_id)
                    assert node is not None
                    node.record_state = "ready"
                    node.provisional_name = "Portable power bank"
                    node.description = "An incorrect current description."

                    definition = await session.scalar(
                        select(AttributeDefinition).where(
                            AttributeDefinition.workspace_id == workspace_id,
                            AttributeDefinition.stable_key == "colour",
                        )
                    )
                    assert definition is not None
                    taxon = Taxon(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="old-power-banks",
                        display_name="Power banks",
                        localized_labels={},
                        synonyms=[],
                    )
                    tag = Tag(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        name="battery",
                        normalized_name="battery",
                    )
                    session.add_all([taxon, tag])
                    await session.flush()
                    session.add_all(
                        [
                            NodeFieldValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=node_id,
                                field_key="title",
                                value="Portable power bank",
                                source_kind="user",
                                confidence=None,
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeAttributeValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=node_id,
                                attribute_definition_id=definition.id,
                                value="black",
                                normalized_text="black",
                                numeric_value=None,
                                boolean_value=None,
                                date_value=None,
                                unit=None,
                                source_kind="user",
                                confidence=None,
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeTaxonValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=node_id,
                                taxon_id=taxon.id,
                                source_kind="user",
                                confidence=None,
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeTag(
                                workspace_id=workspace_id,
                                node_id=node_id,
                                tag_id=tag.id,
                                source_kind="user",
                                review_state="accepted",
                            ),
                        ]
                    )
                    await session.commit()

                requested = await client.post(
                    f"/api/v1/nodes/{node_id}/reclassifications",
                    headers=headers,
                    json={
                        "idempotency_key": "worker-candidate-only",
                        "observation_id": str(observation_id),
                        "correction_note": "It is a Bluetooth receipt printer, not a power bank.",
                    },
                )
                assert requested.status_code == 201, requested.text
                run_id = uuid.UUID(requested.json()["processing_run_id"])

                async with app.state.session_factory() as session:
                    before_node = await session.get(Node, node_id)
                    assert before_node is not None
                    before_node_state = (
                        before_node.version,
                        before_node.record_state,
                        before_node.provisional_name,
                        before_node.description,
                    )
                    before_counts = {
                        "fields": await session.scalar(
                            select(func.count(NodeFieldValue.id)).where(
                                NodeFieldValue.workspace_id == workspace_id,
                                NodeFieldValue.node_id == node_id,
                            )
                        ),
                        "attributes": await session.scalar(
                            select(func.count(NodeAttributeValue.id)).where(
                                NodeAttributeValue.workspace_id == workspace_id,
                                NodeAttributeValue.node_id == node_id,
                            )
                        ),
                        "taxa": await session.scalar(
                            select(func.count(NodeTaxonValue.id)).where(
                                NodeTaxonValue.workspace_id == workspace_id,
                                NodeTaxonValue.node_id == node_id,
                            )
                        ),
                        "tags": await session.scalar(
                            select(func.count(NodeTag.node_id)).where(
                                NodeTag.workspace_id == workspace_id,
                                NodeTag.node_id == node_id,
                            )
                        ),
                        "documents": await session.scalar(
                            select(func.count(CatalogueDocument.node_id)).where(
                                CatalogueDocument.workspace_id == workspace_id,
                                CatalogueDocument.node_id == node_id,
                            )
                        ),
                        "embeddings": await session.scalar(
                            select(func.count(Embedding.id)).where(
                                Embedding.workspace_id == workspace_id,
                                Embedding.node_id == node_id,
                            )
                        ),
                        "projection_events": await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == workspace_id,
                                OutboxEvent.aggregate_id == node_id,
                                OutboxEvent.topic.in_(["catalogue.project", "embedding.index"]),
                            )
                        ),
                    }
                    event = await session.scalar(
                        select(OutboxEvent).where(
                            OutboxEvent.workspace_id == workspace_id,
                            OutboxEvent.topic == "processing.run",
                            OutboxEvent.aggregate_id == run_id,
                        )
                    )
                    assert event is not None
                    await _handle_event(
                        session,
                        event,
                        client=app.state.external_http,
                        runtime_settings=settings,
                    )
                    await session.commit()

                async with app.state.session_factory() as session:
                    record = await session.scalar(
                        select(NodeReclassificationSet).where(
                            NodeReclassificationSet.workspace_id == workspace_id,
                            NodeReclassificationSet.processing_run_id == run_id,
                        )
                    )
                    node_after = await session.get(Node, node_id)
                    run = await session.get(ProcessingRun, run_id)
                    assert record is not None
                    assert node_after is not None
                    assert run is not None
                    assert record.state == "proposed"
                    assert record.candidate_snapshot["proposed_values"]["title"] == (
                        "Portable Bluetooth receipt printer"
                    )
                    assert run.state == "needs_review"
                    assert (
                        node_after.version,
                        node_after.record_state,
                        node_after.provisional_name,
                        node_after.description,
                    ) == before_node_state
                    after_counts = {
                        "fields": await session.scalar(
                            select(func.count(NodeFieldValue.id)).where(
                                NodeFieldValue.workspace_id == workspace_id,
                                NodeFieldValue.node_id == node_id,
                            )
                        ),
                        "attributes": await session.scalar(
                            select(func.count(NodeAttributeValue.id)).where(
                                NodeAttributeValue.workspace_id == workspace_id,
                                NodeAttributeValue.node_id == node_id,
                            )
                        ),
                        "taxa": await session.scalar(
                            select(func.count(NodeTaxonValue.id)).where(
                                NodeTaxonValue.workspace_id == workspace_id,
                                NodeTaxonValue.node_id == node_id,
                            )
                        ),
                        "tags": await session.scalar(
                            select(func.count(NodeTag.node_id)).where(
                                NodeTag.workspace_id == workspace_id,
                                NodeTag.node_id == node_id,
                            )
                        ),
                        "documents": await session.scalar(
                            select(func.count(CatalogueDocument.node_id)).where(
                                CatalogueDocument.workspace_id == workspace_id,
                                CatalogueDocument.node_id == node_id,
                            )
                        ),
                        "embeddings": await session.scalar(
                            select(func.count(Embedding.id)).where(
                                Embedding.workspace_id == workspace_id,
                                Embedding.node_id == node_id,
                            )
                        ),
                        "projection_events": await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == workspace_id,
                                OutboxEvent.aggregate_id == node_id,
                                OutboxEvent.topic.in_(["catalogue.project", "embedding.index"]),
                            )
                        ),
                    }
                    assert after_counts == before_counts

                candidate = await client.get(
                    f"/api/v1/reclassifications/{requested.json()['id']}", headers=headers
                )
                assert candidate.status_code == 200, candidate.text
                candidate_body = candidate.json()
                assert candidate_body["node_title"]
                assert candidate_body["node_kind"] == "item"
                assert "baseline_digest" not in candidate.text
                assert "sha256" not in candidate.text

                accepted = await client.post(
                    f"/api/v1/reclassifications/{candidate_body['id']}/decision",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": candidate_body["version"],
                        "decision": "accept",
                        "overrides": {
                            "fields": {"title": "Human-confirmed Bluetooth receipt printer"}
                        },
                        "note": "The printed receipt slot confirms this correction.",
                    },
                )
                assert accepted.status_code == 200, accepted.text
                accepted_body = accepted.json()
                assert accepted_body["state"] == "accepted"
                assert accepted_body["resolution"]["semantic_change"] is True
                assert accepted_body["resolution"]["before"] == candidate_body["baseline_snapshot"]
                assert accepted_body["resolution"]["after"]["fields"]

                async with app.state.session_factory() as session:
                    node_accepted = await session.get(Node, node_id)
                    assert node_accepted is not None
                    assert node_accepted.version == before_node_state[0] + 1
                    assert (
                        node_accepted.provisional_name
                        == "Human-confirmed Bluetooth receipt printer"
                    )
                    assert node_accepted.description == "A compact white thermal receipt printer."

                    current_fields = list(
                        (
                            await session.scalars(
                                select(NodeFieldValue)
                                .where(
                                    NodeFieldValue.workspace_id == workspace_id,
                                    NodeFieldValue.node_id == node_id,
                                    NodeFieldValue.is_current.is_(True),
                                )
                                .order_by(NodeFieldValue.field_key)
                            )
                        ).all()
                    )
                    assert {value.field_key for value in current_fields} == {"description", "title"}
                    title = next(value for value in current_fields if value.field_key == "title")
                    assert title.source_kind == "user"
                    assert title.review_state == "edited"
                    assert title.evidence_observation_id == observation_id
                    assert title.stage_run_id is not None
                    assert title.supersedes_id is not None
                    description = next(
                        value for value in current_fields if value.field_key == "description"
                    )
                    assert description.source_kind == "model"
                    assert description.review_state == "accepted"

                    current_attributes = (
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
                    ).all()
                    assert [
                        (definition.stable_key, value.value)
                        for value, definition in current_attributes
                    ] == [("colour", "white")]
                    assert current_attributes[0][0].supersedes_id is not None

                    current_taxonomy = (
                        await session.execute(
                            select(NodeTaxonValue, Taxon)
                            .join(Taxon, Taxon.id == NodeTaxonValue.taxon_id)
                            .where(
                                NodeTaxonValue.workspace_id == workspace_id,
                                NodeTaxonValue.node_id == node_id,
                                NodeTaxonValue.is_current.is_(True),
                            )
                        )
                    ).all()
                    assert [taxon.display_name for _, taxon in current_taxonomy] == ["Printers"]
                    assert current_taxonomy[0][0].supersedes_id is not None

                    current_tags = (
                        await session.execute(
                            select(NodeTag, Tag)
                            .join(Tag, Tag.id == NodeTag.tag_id)
                            .where(
                                NodeTag.workspace_id == workspace_id,
                                NodeTag.node_id == node_id,
                            )
                            .order_by(Tag.normalized_name)
                        )
                    ).all()
                    assert [tag.normalized_name for _, tag in current_tags] == [
                        "bluetooth",
                        "thermal",
                    ]
                    projection_events_after_acceptance = await session.scalar(
                        select(func.count(OutboxEvent.id)).where(
                            OutboxEvent.workspace_id == workspace_id,
                            OutboxEvent.aggregate_id == node_id,
                            OutboxEvent.topic.in_(["catalogue.project", "embedding.index"]),
                        )
                    )
                    assert projection_events_after_acceptance > before_counts["projection_events"]
                assert "Bluetooth receipt printer" in observed_prompt
                assert "Portable power bank" not in observed_prompt
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_reclassification_decisions_apply_only_explicit_intent_and_are_durable(
    tmp_path: Path,
) -> None:
    """Exercise the acceptance state machine without making a provider part of it."""

    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("reclassification-decision-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id = await _bootstrap(client)
                node_id, observation_id = await _capture(client, headers=headers)
                async with app.state.session_factory() as session:
                    await _seed_single_stage_capture_default(session, workspace_id=workspace_id)
                    node = await session.get(Node, node_id)
                    assert node is not None
                    node.record_state = "ready"
                    node.provisional_name = "Old title"
                    node.description = "Old description"
                    node.properties = {"keep": "this semantic property"}

                    definition = await session.scalar(
                        select(AttributeDefinition).where(
                            AttributeDefinition.workspace_id == workspace_id,
                            AttributeDefinition.stable_key == "colour",
                        )
                    )
                    assert definition is not None
                    old_taxon = Taxon(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        stable_key="old-taxonomy",
                        display_name="Old taxonomy",
                        localized_labels={},
                        synonyms=[],
                    )
                    old_tag = Tag(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        name="old-tag",
                        normalized_name="old-tag",
                    )
                    session.add_all([old_taxon, old_tag])
                    await session.flush()
                    session.add_all(
                        [
                            NodeFieldValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=node_id,
                                field_key="title",
                                value="Old title",
                                source_kind="user",
                                confidence=None,
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeFieldValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=node_id,
                                field_key="description",
                                value="Old description",
                                source_kind="user",
                                confidence=None,
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeFieldValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=node_id,
                                field_key="search_description",
                                value="keep this searchable wording",
                                source_kind="user",
                                confidence=None,
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeAttributeValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=node_id,
                                attribute_definition_id=definition.id,
                                value="black",
                                normalized_text="black",
                                numeric_value=None,
                                boolean_value=None,
                                date_value=None,
                                unit=None,
                                source_kind="user",
                                confidence=None,
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeTaxonValue(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                node_id=node_id,
                                taxon_id=old_taxon.id,
                                source_kind="user",
                                confidence=None,
                                review_state="accepted",
                                is_current=True,
                            ),
                            NodeTag(
                                workspace_id=workspace_id,
                                node_id=node_id,
                                tag_id=old_tag.id,
                                source_kind="user",
                                review_state="accepted",
                            ),
                        ]
                    )
                    await session.commit()

                # Auth, CSRF, and workspace-scoped lookup all fail before any
                # decision-state mutation is possible.
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as anonymous:
                    unauthenticated = await anonymous.post(
                        f"/api/v1/reclassifications/{uuid.uuid7()}/decision",
                        json={
                            "operation_id": str(uuid.uuid7()),
                            "expected_version": 1,
                            "decision": "accept",
                        },
                    )
                assert unauthenticated.status_code == 401, unauthenticated.text

                clearing = await _request_proposed_reclassification(
                    client,
                    app=app,
                    headers=headers,
                    node_id=node_id,
                    observation_id=observation_id,
                    idempotency_key="decision-clears",
                    candidate_snapshot=_candidate_snapshot(),
                )
                missing_record = await client.post(
                    f"/api/v1/reclassifications/{uuid.uuid7()}/decision",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 1,
                        "decision": "accept",
                    },
                )
                assert missing_record.status_code == 404, missing_record.text
                csrf_missing = await client.post(
                    f"/api/v1/reclassifications/{clearing['id']}/decision",
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": clearing["version"],
                        "decision": "accept",
                    },
                )
                assert csrf_missing.status_code == 403, csrf_missing.text

                async with app.state.session_factory() as session:
                    project_count_before = await session.scalar(
                        select(func.count(OutboxEvent.id)).where(
                            OutboxEvent.workspace_id == workspace_id,
                            OutboxEvent.aggregate_id == node_id,
                            OutboxEvent.topic == "catalogue.project",
                        )
                    )
                    assert project_count_before is not None

                clear_operation_id = uuid.uuid7()
                clear_payload = {
                    "operation_id": str(clear_operation_id),
                    "expected_version": clearing["version"],
                    "decision": "accept",
                    "overrides": {
                        "fields": {"description": None},
                        "taxonomy_paths": [],
                        "tags": [],
                    },
                    "note": "Remove the obsolete description and classifications.",
                }
                cleared = await client.post(
                    f"/api/v1/reclassifications/{clearing['id']}/decision",
                    headers=headers,
                    json=clear_payload,
                )
                assert cleared.status_code == 200, cleared.text
                assert cleared.json()["state"] == "accepted"
                assert cleared.json()["resolution"]["semantic_change"] is True
                assert cleared.json()["resolution"]["note"] == clear_payload["note"]

                replay = await client.post(
                    f"/api/v1/reclassifications/{clearing['id']}/decision",
                    headers=headers,
                    json=clear_payload,
                )
                assert replay.status_code == 200, replay.text
                assert replay.json()["reused"] is True
                conflicting_replay = await client.post(
                    f"/api/v1/reclassifications/{clearing['id']}/decision",
                    headers=headers,
                    json={
                        "operation_id": str(clear_operation_id),
                        "expected_version": clearing["version"],
                        "decision": "reject",
                        "note": clear_payload["note"],
                    },
                )
                assert conflicting_replay.status_code == 409, conflicting_replay.text

                async with app.state.session_factory() as session:
                    node_after_clear = await session.get(Node, node_id)
                    assert node_after_clear is not None
                    assert node_after_clear.version == 2
                    assert node_after_clear.description is None
                    assert node_after_clear.properties == {"keep": "this semantic property"}
                    current_fields = list(
                        (
                            await session.scalars(
                                select(NodeFieldValue).where(
                                    NodeFieldValue.workspace_id == workspace_id,
                                    NodeFieldValue.node_id == node_id,
                                    NodeFieldValue.is_current.is_(True),
                                )
                            )
                        ).all()
                    )
                    assert {value.field_key for value in current_fields} == {
                        "search_description",
                        "title",
                    }
                    assert (
                        next(
                            value
                            for value in current_fields
                            if value.field_key == "search_description"
                        ).value
                        == "keep this searchable wording"
                    )
                    current_attributes = list(
                        (
                            await session.scalars(
                                select(NodeAttributeValue).where(
                                    NodeAttributeValue.workspace_id == workspace_id,
                                    NodeAttributeValue.node_id == node_id,
                                    NodeAttributeValue.is_current.is_(True),
                                )
                            )
                        ).all()
                    )
                    # Candidate omission retains effective attributes; only a
                    # reviewer collection override has replacement semantics.
                    assert [(value.value, value.source_kind) for value in current_attributes] == [
                        ("black", "user")
                    ]
                    assert (
                        await session.scalar(
                            select(func.count(NodeTaxonValue.id)).where(
                                NodeTaxonValue.workspace_id == workspace_id,
                                NodeTaxonValue.node_id == node_id,
                                NodeTaxonValue.is_current.is_(True),
                            )
                        )
                        == 0
                    )
                    assert (
                        await session.scalar(
                            select(func.count(NodeTag.node_id)).where(
                                NodeTag.workspace_id == workspace_id,
                                NodeTag.node_id == node_id,
                            )
                        )
                        == 0
                    )
                    assert (
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == workspace_id,
                                OutboxEvent.aggregate_id == node_id,
                                OutboxEvent.topic == "catalogue.project",
                            )
                        )
                        == project_count_before + 1
                    )

                attribute_replacement = await _request_proposed_reclassification(
                    client,
                    app=app,
                    headers=headers,
                    node_id=node_id,
                    observation_id=observation_id,
                    idempotency_key="decision-attribute-replacement",
                    candidate_snapshot=_candidate_snapshot(),
                )
                attribute_replacement_result = await client.post(
                    f"/api/v1/reclassifications/{attribute_replacement['id']}/decision",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": attribute_replacement["version"],
                        "decision": "accept",
                        "overrides": {"attributes": [{"key": "colour", "value": "white"}]},
                    },
                )
                assert attribute_replacement_result.status_code == 200, (
                    attribute_replacement_result.text
                )
                assert attribute_replacement_result.json()["resolution"]["semantic_change"] is True
                async with app.state.session_factory() as session:
                    node_after_attribute_replacement = await session.get(Node, node_id)
                    assert node_after_attribute_replacement is not None
                    assert node_after_attribute_replacement.version == 3
                    current_attributes = list(
                        (
                            await session.scalars(
                                select(NodeAttributeValue).where(
                                    NodeAttributeValue.workspace_id == workspace_id,
                                    NodeAttributeValue.node_id == node_id,
                                    NodeAttributeValue.is_current.is_(True),
                                )
                            )
                        ).all()
                    )
                    assert len(current_attributes) == 1
                    assert current_attributes[0].value == "white"
                    assert current_attributes[0].source_kind == "user"
                    assert current_attributes[0].review_state == "edited"
                    assert current_attributes[0].supersedes_id is not None
                    assert (
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == workspace_id,
                                OutboxEvent.aggregate_id == node_id,
                                OutboxEvent.topic == "catalogue.project",
                            )
                        )
                        == project_count_before + 2
                    )

                attribute_clear = await _request_proposed_reclassification(
                    client,
                    app=app,
                    headers=headers,
                    node_id=node_id,
                    observation_id=observation_id,
                    idempotency_key="decision-attribute-clear",
                    candidate_snapshot=_candidate_snapshot(),
                )
                attribute_clear_result = await client.post(
                    f"/api/v1/reclassifications/{attribute_clear['id']}/decision",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": attribute_clear["version"],
                        "decision": "accept",
                        "overrides": {"attributes": []},
                    },
                )
                assert attribute_clear_result.status_code == 200, attribute_clear_result.text
                assert attribute_clear_result.json()["resolution"]["semantic_change"] is True
                async with app.state.session_factory() as session:
                    node_after_attribute_clear = await session.get(Node, node_id)
                    assert node_after_attribute_clear is not None
                    assert node_after_attribute_clear.version == 4
                    assert (
                        await session.scalar(
                            select(func.count(NodeAttributeValue.id)).where(
                                NodeAttributeValue.workspace_id == workspace_id,
                                NodeAttributeValue.node_id == node_id,
                                NodeAttributeValue.is_current.is_(True),
                            )
                        )
                        == 0
                    )
                    assert (
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == workspace_id,
                                OutboxEvent.aggregate_id == node_id,
                                OutboxEvent.topic == "catalogue.project",
                            )
                        )
                        == project_count_before + 3
                    )

                # A valid but empty candidate is accepted as a no-op: it records
                # review provenance without versioning or re-projecting the node.
                no_op = await _request_proposed_reclassification(
                    client,
                    app=app,
                    headers=headers,
                    node_id=node_id,
                    observation_id=observation_id,
                    idempotency_key="decision-no-op",
                    candidate_snapshot=_candidate_snapshot(),
                )
                no_op_payload = {
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": no_op["version"],
                    "decision": "accept",
                }
                no_op_result = await client.post(
                    f"/api/v1/reclassifications/{no_op['id']}/decision",
                    headers=headers,
                    json=no_op_payload,
                )
                assert no_op_result.status_code == 200, no_op_result.text
                no_op_body = no_op_result.json()
                assert no_op_body["resolution"]["semantic_change"] is False
                no_op_replay = await client.post(
                    f"/api/v1/reclassifications/{no_op['id']}/decision",
                    headers=headers,
                    json=no_op_payload,
                )
                assert no_op_replay.status_code == 200, no_op_replay.text
                no_op_get = await client.get(
                    f"/api/v1/reclassifications/{no_op['id']}", headers=headers
                )
                assert no_op_get.status_code == 200, no_op_get.text
                for key in ("updated_at", "version", "resolution"):
                    assert no_op_replay.json()[key] == no_op_body[key] == no_op_get.json()[key]
                assert no_op_replay.json()["reused"] is True
                async with app.state.session_factory() as session:
                    node_after_no_op = await session.get(Node, node_id)
                    assert node_after_no_op is not None
                    assert node_after_no_op.version == 4
                    assert (
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == workspace_id,
                                OutboxEvent.aggregate_id == node_id,
                                OutboxEvent.topic == "catalogue.project",
                            )
                        )
                        == project_count_before + 3
                    )

                rejected = await _request_proposed_reclassification(
                    client,
                    app=app,
                    headers=headers,
                    node_id=node_id,
                    observation_id=observation_id,
                    idempotency_key="decision-reject",
                    candidate_snapshot=_candidate_snapshot(fields={"title": "Never apply this"}),
                )
                rejected_payload = {
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": rejected["version"],
                    "decision": "reject",
                    "note": "The candidate is not useful.",
                }
                rejected_result = await client.post(
                    f"/api/v1/reclassifications/{rejected['id']}/decision",
                    headers=headers,
                    json=rejected_payload,
                )
                assert rejected_result.status_code == 200, rejected_result.text
                rejected_body = rejected_result.json()
                assert rejected_body["state"] == "rejected"
                assert rejected_body["resolution"]["semantic_change"] is False
                rejected_replay = await client.post(
                    f"/api/v1/reclassifications/{rejected['id']}/decision",
                    headers=headers,
                    json=rejected_payload,
                )
                assert rejected_replay.status_code == 200, rejected_replay.text
                rejected_get = await client.get(
                    f"/api/v1/reclassifications/{rejected['id']}", headers=headers
                )
                assert rejected_get.status_code == 200, rejected_get.text
                for key in ("updated_at", "version", "resolution"):
                    assert (
                        rejected_replay.json()[key]
                        == rejected_body[key]
                        == rejected_get.json()[key]
                    )
                assert rejected_replay.json()["reused"] is True
                async with app.state.session_factory() as session:
                    node_after_rejection = await session.get(Node, node_id)
                    assert node_after_rejection is not None
                    assert node_after_rejection.version == 4
                    assert (
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == workspace_id,
                                OutboxEvent.aggregate_id == node_id,
                                OutboxEvent.topic == "catalogue.project",
                            )
                        )
                        == project_count_before + 3
                    )

                stale = await _request_proposed_reclassification(
                    client,
                    app=app,
                    headers=headers,
                    node_id=node_id,
                    observation_id=observation_id,
                    idempotency_key="decision-stale",
                    candidate_snapshot=_candidate_snapshot(fields={"title": "Stale candidate"}),
                )
                async with app.state.session_factory() as session:
                    title = await session.scalar(
                        select(NodeFieldValue).where(
                            NodeFieldValue.workspace_id == workspace_id,
                            NodeFieldValue.node_id == node_id,
                            NodeFieldValue.field_key == "title",
                            NodeFieldValue.is_current.is_(True),
                        )
                    )
                    assert title is not None
                    title.value = "A separately edited semantic title"
                    await session.commit()
                    node_before_stale_decision = await session.get(Node, node_id)
                    assert node_before_stale_decision is not None
                    stale_node_version = node_before_stale_decision.version
                    stale_field_count = await session.scalar(
                        select(func.count(NodeFieldValue.id)).where(
                            NodeFieldValue.workspace_id == workspace_id,
                            NodeFieldValue.node_id == node_id,
                        )
                    )

                stale_payload = {
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": stale["version"],
                    "decision": "accept",
                }
                stale_result = await client.post(
                    f"/api/v1/reclassifications/{stale['id']}/decision",
                    headers=headers,
                    json=stale_payload,
                )
                assert stale_result.status_code == 409, stale_result.text
                stale_body = stale_result.json()
                assert stale_body["state"] == "stale"
                assert stale_body["failure_code"] == "baseline_stale"
                stale_replay = await client.post(
                    f"/api/v1/reclassifications/{stale['id']}/decision",
                    headers=headers,
                    json=stale_payload,
                )
                assert stale_replay.status_code == 409, stale_replay.text
                stale_get = await client.get(
                    f"/api/v1/reclassifications/{stale['id']}", headers=headers
                )
                assert stale_get.status_code == 200, stale_get.text
                for key in ("updated_at", "version", "resolution"):
                    assert stale_replay.json()[key] == stale_body[key] == stale_get.json()[key]
                assert stale_replay.json()["reused"] is True
                async with app.state.session_factory() as session:
                    node_after_stale = await session.get(Node, node_id)
                    assert node_after_stale is not None
                    assert node_after_stale.version == stale_node_version
                    assert (
                        await session.scalar(
                            select(func.count(NodeFieldValue.id)).where(
                                NodeFieldValue.workspace_id == workspace_id,
                                NodeFieldValue.node_id == node_id,
                            )
                        )
                        == stale_field_count
                    )

                winner = await _request_proposed_reclassification(
                    client,
                    app=app,
                    headers=headers,
                    node_id=node_id,
                    observation_id=observation_id,
                    idempotency_key="decision-winner",
                    candidate_snapshot=_candidate_snapshot(fields={"title": "Winning title"}),
                )
                competing = await _request_proposed_reclassification(
                    client,
                    app=app,
                    headers=headers,
                    node_id=node_id,
                    observation_id=observation_id,
                    idempotency_key="decision-competing",
                    candidate_snapshot=_candidate_snapshot(fields={"title": "Competing title"}),
                )
                winner_result = await client.post(
                    f"/api/v1/reclassifications/{winner['id']}/decision",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": winner["version"],
                        "decision": "accept",
                    },
                )
                assert winner_result.status_code == 200, winner_result.text
                competing_result = await client.get(
                    f"/api/v1/reclassifications/{competing['id']}", headers=headers
                )
                assert competing_result.status_code == 200, competing_result.text
                assert competing_result.json()["state"] == "stale"
                assert competing_result.json()["failure_code"] == "superseded_by_reclassification"
                assert (
                    competing_result.json()["resolution"]["winning_reclassification_id"]
                    == winner["id"]
                )

                listed = await client.get(
                    f"/api/v1/reclassifications?node_id={node_id}", headers=headers
                )
                assert listed.status_code == 200, listed.text
                assert {entry["state"] for entry in listed.json()["reclassifications"]} >= {
                    "accepted",
                    "rejected",
                    "stale",
                }
                assert all(
                    entry["node_title"] and entry["node_kind"] == "item"
                    for entry in listed.json()["reclassifications"]
                )
                assert "sha256" not in listed.text
                assert "storage_key" not in listed.text

                async with app.state.session_factory() as session:
                    node_final = await session.get(Node, node_id)
                    assert node_final is not None
                    assert node_final.version == 5
                    assert node_final.provisional_name == "Winning title"
                    assert (
                        await session.scalar(
                            select(func.count(ChangeEvent.id)).where(
                                ChangeEvent.workspace_id == workspace_id,
                                ChangeEvent.entity_id == node_id,
                                ChangeEvent.operation == "reclassification_accepted",
                            )
                        )
                        == 4
                    )
                    assert (
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == workspace_id,
                                OutboxEvent.aggregate_id == node_id,
                                OutboxEvent.topic == "catalogue.project",
                            )
                        )
                        == project_count_before + 4
                    )
                    reviews = list(
                        (
                            await session.scalars(
                                select(ReviewDecision).where(
                                    ReviewDecision.workspace_id == workspace_id,
                                    ReviewDecision.reviewer_account_id == account_id,
                                    ReviewDecision.subject_type == "node_reclassification",
                                )
                            )
                        ).all()
                    )
                    assert {review.decision for review in reviews} >= {"accept", "reject"}
                    audit_actions = list(
                        (
                            await session.scalars(
                                select(AuditEvent.action).where(
                                    AuditEvent.workspace_id == workspace_id,
                                    AuditEvent.subject_type == "node_reclassification_set",
                                )
                            )
                        ).all()
                    )
                    assert set(audit_actions) >= {
                        "node.reclassification_accepted",
                        "node.reclassification_rejected",
                        "node.reclassification_stale",
                    }
                    clear_audit = await session.scalar(
                        select(AuditEvent).where(
                            AuditEvent.workspace_id == workspace_id,
                            AuditEvent.subject_id == uuid.UUID(clearing["id"]),
                            AuditEvent.action == "node.reclassification_accepted",
                        )
                    )
                    assert clear_audit is not None
                    assert clear_audit.detail["note_present"] is True
                    assert clear_audit.detail["note_length"] == len(clear_payload["note"])
                    assert clear_payload["note"] not in json.dumps(clear_audit.detail)
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_reclassification_lifecycle_invalidates_only_the_target_decision(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("reclassification-lifecycle-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, _ = await _bootstrap(client)
                node_id, observation_id = await _capture(client, headers=headers)
                async with app.state.session_factory() as session:
                    await _seed_single_stage_capture_default(session, workspace_id=workspace_id)
                    node = await session.get(Node, node_id)
                    assert node is not None
                    node.record_state = "ready"
                    node.provisional_name = "Lifecycle test record"
                    await session.commit()

                archived_target = await _request_proposed_reclassification(
                    client,
                    app=app,
                    headers=headers,
                    node_id=node_id,
                    observation_id=observation_id,
                    idempotency_key="lifecycle-archived-target",
                    candidate_snapshot=_candidate_snapshot(fields={"title": "Never applied"}),
                )
                non_ready_competitor = await _request_proposed_reclassification(
                    client,
                    app=app,
                    headers=headers,
                    node_id=node_id,
                    observation_id=observation_id,
                    idempotency_key="lifecycle-non-ready-target",
                    candidate_snapshot=_candidate_snapshot(fields={"title": "Also never applied"}),
                )
                async with app.state.session_factory() as session:
                    node = await session.get(Node, node_id)
                    assert node is not None
                    node.archived_at = datetime.now(UTC)
                    version_before_archive_decision = node.version
                    field_count_before_archive_decision = await session.scalar(
                        select(func.count(NodeFieldValue.id)).where(
                            NodeFieldValue.workspace_id == workspace_id,
                            NodeFieldValue.node_id == node_id,
                        )
                    )
                    project_count_before_archive_decision = await session.scalar(
                        select(func.count(OutboxEvent.id)).where(
                            OutboxEvent.workspace_id == workspace_id,
                            OutboxEvent.aggregate_id == node_id,
                            OutboxEvent.topic == "catalogue.project",
                        )
                    )
                    await session.commit()

                archive_operation = uuid.uuid7()
                archive_payload = {
                    "operation_id": str(archive_operation),
                    "expected_version": archived_target["version"],
                    "decision": "accept",
                }
                archived_result = await client.post(
                    f"/api/v1/reclassifications/{archived_target['id']}/decision",
                    headers=headers,
                    json=archive_payload,
                )
                assert archived_result.status_code == 409, archived_result.text
                assert archived_result.json()["state"] == "stale"
                assert archived_result.json()["failure_code"] == "node_archived"
                assert archived_result.json()["resolution"]["lifecycle"] == {
                    "record_state": "ready",
                    "archived": True,
                }
                archived_replay = await client.post(
                    f"/api/v1/reclassifications/{archived_target['id']}/decision",
                    headers=headers,
                    json=archive_payload,
                )
                assert archived_replay.status_code == 409, archived_replay.text
                assert archived_replay.json()["reused"] is True
                competing_after_archive = await client.get(
                    f"/api/v1/reclassifications/{non_ready_competitor['id']}", headers=headers
                )
                assert competing_after_archive.status_code == 200, competing_after_archive.text
                assert competing_after_archive.json()["state"] == "proposed"

                async with app.state.session_factory() as session:
                    node = await session.get(Node, node_id)
                    assert node is not None
                    assert node.version == version_before_archive_decision
                    assert (
                        await session.scalar(
                            select(func.count(NodeFieldValue.id)).where(
                                NodeFieldValue.workspace_id == workspace_id,
                                NodeFieldValue.node_id == node_id,
                            )
                        )
                        == field_count_before_archive_decision
                    )
                    assert (
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == workspace_id,
                                OutboxEvent.aggregate_id == node_id,
                                OutboxEvent.topic == "catalogue.project",
                            )
                        )
                        == project_count_before_archive_decision
                    )
                    node.archived_at = None
                    node.record_state = "captured"
                    await session.commit()

                non_ready_operation = uuid.uuid7()
                non_ready_payload = {
                    "operation_id": str(non_ready_operation),
                    "expected_version": non_ready_competitor["version"],
                    "decision": "accept",
                }
                non_ready_result = await client.post(
                    f"/api/v1/reclassifications/{non_ready_competitor['id']}/decision",
                    headers=headers,
                    json=non_ready_payload,
                )
                assert non_ready_result.status_code == 409, non_ready_result.text
                assert non_ready_result.json()["state"] == "stale"
                assert non_ready_result.json()["failure_code"] == "node_not_ready"
                assert non_ready_result.json()["resolution"]["lifecycle"] == {
                    "record_state": "captured",
                    "archived": False,
                }
                non_ready_replay = await client.post(
                    f"/api/v1/reclassifications/{non_ready_competitor['id']}/decision",
                    headers=headers,
                    json=non_ready_payload,
                )
                assert non_ready_replay.status_code == 409, non_ready_replay.text
                assert non_ready_replay.json()["reused"] is True
                async with app.state.session_factory() as session:
                    node = await session.get(Node, node_id)
                    assert node is not None
                    assert node.version == version_before_archive_decision
                    assert (
                        await session.scalar(
                            select(func.count(NodeFieldValue.id)).where(
                                NodeFieldValue.workspace_id == workspace_id,
                                NodeFieldValue.node_id == node_id,
                            )
                        )
                        == field_count_before_archive_decision
                    )
                    assert (
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == workspace_id,
                                OutboxEvent.aggregate_id == node_id,
                                OutboxEvent.topic == "catalogue.project",
                            )
                        )
                        == project_count_before_archive_decision
                    )
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_member_cannot_author_taxonomy_paths_but_can_clear_them(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("reclassification-taxonomy-role-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
                owner_headers, workspace_id, _ = await _bootstrap(owner)
                devices = await owner.post(
                    "/api/v1/metadata/categories",
                    headers=owner_headers,
                    json={
                        "stable_key": "devices",
                        "display_name": "Devices",
                        "operation_id": str(uuid.uuid7()),
                    },
                )
                assert devices.status_code == 201, devices.text
                printers = await owner.post(
                    "/api/v1/metadata/categories",
                    headers=owner_headers,
                    json={
                        "parent_id": devices.json()["id"],
                        "stable_key": "devices_printers",
                        "display_name": "Printers",
                        "operation_id": str(uuid.uuid7()),
                    },
                )
                assert printers.status_code == 201, printers.text
                node_id, observation_id = await _capture(owner, headers=owner_headers)
                async with app.state.session_factory() as session:
                    await _seed_single_stage_capture_default(session, workspace_id=workspace_id)
                    node = await session.get(Node, node_id)
                    assert node is not None
                    node.record_state = "ready"
                    await session.commit()

                member_created = await owner.post(
                    "/api/v1/identity/members",
                    headers=owner_headers,
                    json={
                        "email": "taxonomy-member@example.test",
                        "temporary_password": "taxonomy member password",
                        "role": "member",
                        "must_change_password": False,
                    },
                )
                assert member_created.status_code == 201, member_created.text

                proposed = await _request_proposed_reclassification(
                    owner,
                    app=app,
                    headers=owner_headers,
                    node_id=node_id,
                    observation_id=observation_id,
                    idempotency_key="taxonomy-member-forbidden",
                    candidate_snapshot=_candidate_snapshot(),
                )
                async with app.state.session_factory() as session:
                    node = await session.get(Node, node_id)
                    assert node is not None
                    baseline_version = node.version
                    baseline_taxon_count = await session.scalar(
                        select(func.count(Taxon.id)).where(Taxon.workspace_id == workspace_id)
                    )
                    baseline_node_taxon_count = await session.scalar(
                        select(func.count(NodeTaxonValue.id)).where(
                            NodeTaxonValue.workspace_id == workspace_id,
                            NodeTaxonValue.node_id == node_id,
                        )
                    )
                    baseline_projection_count = await session.scalar(
                        select(func.count(OutboxEvent.id)).where(
                            OutboxEvent.workspace_id == workspace_id,
                            OutboxEvent.aggregate_id == node_id,
                            OutboxEvent.topic == "catalogue.project",
                        )
                    )

                async with httpx.AsyncClient(transport=transport, base_url="http://test") as member:
                    login = await member.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "taxonomy-member@example.test",
                            "password": "taxonomy member password",
                            "client_kind": "web",
                        },
                    )
                    assert login.status_code == 200, login.text
                    assert login.json()["role"] == "member"
                    member_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
                    forbidden = await member.post(
                        f"/api/v1/reclassifications/{proposed['id']}/decision",
                        headers=member_headers,
                        json={
                            "operation_id": str(uuid.uuid7()),
                            "expected_version": proposed["version"],
                            "decision": "accept",
                            "overrides": {"taxonomy_paths": [["Devices", "Printers"]]},
                        },
                    )
                    assert forbidden.status_code == 403, forbidden.text
                    assert "Administrator required" in forbidden.json()["detail"]

                retryable = await owner.get(
                    f"/api/v1/reclassifications/{proposed['id']}", headers=owner_headers
                )
                assert retryable.status_code == 200, retryable.text
                assert retryable.json()["state"] == "proposed"
                async with app.state.session_factory() as session:
                    node = await session.get(Node, node_id)
                    assert node is not None
                    assert node.version == baseline_version
                    assert (
                        await session.scalar(
                            select(func.count(Taxon.id)).where(Taxon.workspace_id == workspace_id)
                        )
                        == baseline_taxon_count
                    )
                    assert (
                        await session.scalar(
                            select(func.count(NodeTaxonValue.id)).where(
                                NodeTaxonValue.workspace_id == workspace_id,
                                NodeTaxonValue.node_id == node_id,
                            )
                        )
                        == baseline_node_taxon_count
                    )
                    assert (
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == workspace_id,
                                OutboxEvent.aggregate_id == node_id,
                                OutboxEvent.topic == "catalogue.project",
                            )
                        )
                        == baseline_projection_count
                    )

                owner_accept = await owner.post(
                    f"/api/v1/reclassifications/{proposed['id']}/decision",
                    headers=owner_headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": proposed["version"],
                        "decision": "accept",
                        "overrides": {"taxonomy_paths": [["Devices", "Printers"]]},
                    },
                )
                assert owner_accept.status_code == 200, owner_accept.text
                assert owner_accept.json()["state"] == "accepted"
                async with app.state.session_factory() as session:
                    node = await session.get(Node, node_id)
                    assert node is not None
                    assert node.version == baseline_version + 1
                    current_taxonomy = list(
                        (
                            await session.scalars(
                                select(NodeTaxonValue).where(
                                    NodeTaxonValue.workspace_id == workspace_id,
                                    NodeTaxonValue.node_id == node_id,
                                    NodeTaxonValue.is_current.is_(True),
                                )
                            )
                        ).all()
                    )
                    assert len(current_taxonomy) == 1
                    assert current_taxonomy[0].source_kind == "user"
                    assert current_taxonomy[0].review_state == "edited"
                    assert (
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == workspace_id,
                                OutboxEvent.aggregate_id == node_id,
                                OutboxEvent.topic == "catalogue.project",
                            )
                        )
                        == baseline_projection_count + 1
                    )

                member_clear = await _request_proposed_reclassification(
                    owner,
                    app=app,
                    headers=owner_headers,
                    node_id=node_id,
                    observation_id=observation_id,
                    idempotency_key="taxonomy-member-clear",
                    candidate_snapshot=_candidate_snapshot(),
                )
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as member:
                    login = await member.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "taxonomy-member@example.test",
                            "password": "taxonomy member password",
                            "client_kind": "web",
                        },
                    )
                    assert login.status_code == 200, login.text
                    member_clear_result = await member.post(
                        f"/api/v1/reclassifications/{member_clear['id']}/decision",
                        headers={"X-CSRF-Token": login.json()["csrf_token"]},
                        json={
                            "operation_id": str(uuid.uuid7()),
                            "expected_version": member_clear["version"],
                            "decision": "accept",
                            "overrides": {"taxonomy_paths": []},
                        },
                    )
                    assert member_clear_result.status_code == 200, member_clear_result.text
                    assert member_clear_result.json()["state"] == "accepted"
                async with app.state.session_factory() as session:
                    node = await session.get(Node, node_id)
                    assert node is not None
                    assert node.version == baseline_version + 2
                    assert (
                        await session.scalar(
                            select(func.count(NodeTaxonValue.id)).where(
                                NodeTaxonValue.workspace_id == workspace_id,
                                NodeTaxonValue.node_id == node_id,
                                NodeTaxonValue.is_current.is_(True),
                            )
                        )
                        == 0
                    )
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_tombstoned_node_reclassifications_are_not_listed_or_readable(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("reclassification-tombstone-visibility-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id = await _bootstrap(client)
                node_id, observation_id = await _capture(client, headers=headers)
                async with app.state.session_factory() as session:
                    await _seed_single_stage_capture_default(session, workspace_id=workspace_id)
                    node = await session.get(Node, node_id)
                    assert node is not None
                    node.record_state = "ready"
                    await session.commit()

                created = await client.post(
                    f"/api/v1/nodes/{node_id}/reclassifications",
                    headers=headers,
                    json={
                        "idempotency_key": "hide-after-tombstone",
                        "observation_id": str(observation_id),
                    },
                )
                assert created.status_code == 201, created.text
                created_body = created.json()
                reclassification_id = created_body["id"]
                reclassification_run_id = uuid.UUID(created_body["processing_run_id"])
                async with app.state.session_factory() as session:
                    stage = await session.scalar(
                        select(ProcessingStageRevision).where(
                            ProcessingStageRevision.workspace_id == workspace_id,
                            ProcessingStageRevision.profile_revision_id
                            == uuid.UUID(created_body["profile_revision_id"]),
                        )
                    )
                    assert stage is not None
                    role = await session.get(ModelRoleRevision, stage.role_revision_id)
                    assert role is not None
                    fallback_run = ProcessingRun(
                        id=uuid.uuid7(),
                        workspace_id=workspace_id,
                        profile_revision_id=uuid.UUID(created_body["profile_revision_id"]),
                        observation_id=observation_id,
                        ingestion_entry_id=None,
                        requested_by_account_id=account_id,
                        idempotency_key="tombstone-observation-fallback",
                        state="runnable",
                        priority=10,
                        input_manifest={"source": "ingestion"},
                    )
                    session.add_all(
                        [
                            fallback_run,
                            StageRun(
                                id=uuid.uuid7(),
                                workspace_id=workspace_id,
                                processing_run_id=reclassification_run_id,
                                stage_revision_id=stage.id,
                                endpoint_id=role.primary_endpoint_id,
                                attempt=1,
                                retry_generation=0,
                                state="runnable",
                                priority=10,
                                idempotency_key=f"tombstone-stage:{reclassification_run_id}",
                            ),
                        ]
                    )
                    fallback_run_id = fallback_run.id
                    await session.commit()

                # Paging (M2b): both runs, then both corrections, one per page.
                runs_seen: list[str] = []
                cursor: str | None = None
                while True:
                    page = await client.get(
                        "/api/v1/processing-runs",
                        params={"limit": 1, **({"cursor": cursor} if cursor else {})},
                    )
                    assert page.status_code == 200, page.text
                    runs_seen += [run["id"] for run in page.json()["runs"]]
                    cursor = page.json()["next_cursor"]
                    if cursor is None:
                        break
                assert len(set(runs_seen)) == len(runs_seen) == page.json()["total"] >= 2
                async with app.state.session_factory() as session:
                    original = await session.get(
                        NodeReclassificationSet, uuid.UUID(reclassification_id)
                    )
                    assert original is not None
                    clone = NodeReclassificationSet(
                        **{
                            attribute.key: getattr(original, attribute.key)
                            for attribute in sa_inspect(NodeReclassificationSet).column_attrs
                        }
                    )
                    clone.id = uuid.uuid7()
                    clone.idempotency_key = "paging-clone"
                    clone.processing_run_id = fallback_run_id
                    clone.state = "failed"
                    session.add(clone)
                    await session.commit()
                    clone_id = clone.id
                first_page = await client.get("/api/v1/reclassifications", params={"limit": 1})
                assert first_page.status_code == 200, first_page.text
                assert first_page.json()["total"] == 2
                assert first_page.json()["has_more"] is True
                second_page = await client.get(
                    "/api/v1/reclassifications",
                    params={"limit": 1, "cursor": first_page.json()["next_cursor"]},
                )
                assert second_page.status_code == 200, second_page.text
                assert second_page.json()["has_more"] is False
                assert {
                    first_page.json()["reclassifications"][0]["id"],
                    second_page.json()["reclassifications"][0]["id"],
                } == {reclassification_id, str(clone_id)}
                async with app.state.session_factory() as session:
                    clone = await session.get(NodeReclassificationSet, clone_id)
                    assert clone is not None
                    await session.delete(clone)
                    await session.commit()

                deleted = await client.post(
                    f"/api/v1/nodes/{node_id}/tombstone",
                    headers=headers,
                    params={"expected_version": 1},
                )
                assert deleted.status_code == 200, deleted.text
                async with app.state.session_factory() as session:
                    cancelled_runs = {
                        run.id: run
                        for run in (
                            await session.scalars(
                                select(ProcessingRun).where(
                                    ProcessingRun.workspace_id == workspace_id,
                                    ProcessingRun.id.in_(
                                        {reclassification_run_id, fallback_run_id}
                                    ),
                                )
                            )
                        ).all()
                    }
                    stage_run = await session.scalar(
                        select(StageRun).where(
                            StageRun.workspace_id == workspace_id,
                            StageRun.processing_run_id == reclassification_run_id,
                        )
                    )
                    command_count = await session.scalar(
                        select(func.count(ProcessingRunCommand.id)).where(
                            ProcessingRunCommand.workspace_id == workspace_id,
                            ProcessingRunCommand.processing_run_id.in_(
                                {reclassification_run_id, fallback_run_id}
                            ),
                            ProcessingRunCommand.command_type == "cancel",
                        )
                    )
                    record = await session.get(
                        NodeReclassificationSet, uuid.UUID(reclassification_id)
                    )
                    cancellation_audit = await session.scalar(
                        select(AuditEvent).where(
                            AuditEvent.workspace_id == workspace_id,
                            AuditEvent.subject_type == "node",
                            AuditEvent.subject_id == node_id,
                            AuditEvent.action == "node.processing_cancellation_requested",
                        )
                    )
                    assert set(cancelled_runs) == {reclassification_run_id, fallback_run_id}
                    assert {run.state for run in cancelled_runs.values()} == {"cancelled"}
                    assert stage_run is not None and stage_run.state == "cancelled"
                    assert command_count == 2
                    assert record is not None and record.state == "failed"
                    assert record.failure_code == "processing_cancelled"
                    assert cancellation_audit is not None
                    assert cancellation_audit.detail["requested_run_count"] == 2
                    assert cancellation_audit.detail["inserted_command_count"] == 2
                    assert cancellation_audit.detail["immediately_cancelled_run_count"] == 2
                    assert cancellation_audit.detail["deferred_run_count"] == 0
                    assert set(cancellation_audit.detail["run_ids"]) == {
                        str(reclassification_run_id),
                        str(fallback_run_id),
                    }
                listed = await client.get("/api/v1/reclassifications", headers=headers)
                assert listed.status_code == 200, listed.text
                assert listed.json()["reclassifications"] == []
                exact = await client.get(
                    f"/api/v1/reclassifications/{reclassification_id}", headers=headers
                )
                assert exact.status_code == 404, exact.text
                restored = await client.post(
                    f"/api/v1/nodes/{node_id}/restore-deleted",
                    headers=headers,
                    params={"expected_version": 2},
                )
                assert restored.status_code == 200, restored.text
                async with app.state.session_factory() as session:
                    restored_run_states = set(
                        (
                            await session.scalars(
                                select(ProcessingRun.state).where(
                                    ProcessingRun.workspace_id == workspace_id,
                                    ProcessingRun.id.in_(
                                        {reclassification_run_id, fallback_run_id}
                                    ),
                                )
                            )
                        ).all()
                    )
                    assert restored_run_states == {"cancelled"}
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_reclassification_list_filters_by_state_with_paging_and_workspace_scope(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("reclassification-state-filter-secret"),
        )
    )
    base_time = datetime(2026, 12, 1, 12, 0, tzinfo=UTC)
    finished_states = [
        "rejected",
        "accepted",
        "rejected",
        "rejected",
        "accepted",
        "rejected",
        "accepted",
    ]
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, workspace_id, account_id = await _bootstrap(client)
                node_id, observation_id = await _capture(client, headers=headers)
                async with app.state.session_factory() as session:
                    await _seed_single_stage_capture_default(session, workspace_id=workspace_id)
                    node = await session.get(Node, node_id)
                    assert node is not None
                    node.record_state = "ready"
                    await session.commit()

                created = await client.post(
                    f"/api/v1/nodes/{node_id}/reclassifications",
                    headers=headers,
                    json={
                        "idempotency_key": "waiting-correction",
                        "observation_id": str(observation_id),
                    },
                )
                assert created.status_code == 201, created.text
                waiting_id = uuid.UUID(created.json()["id"])
                async with app.state.session_factory() as session:
                    await _promote_reclassification_to_proposed(
                        session,
                        reclassification_id=waiting_id,
                        candidate_snapshot=_candidate_snapshot(
                            fields={"title": "Waiting correction"}
                        ),
                    )

                finished_ids: list[uuid.UUID] = []
                async with app.state.session_factory() as session:
                    waiting = await session.get(NodeReclassificationSet, waiting_id)
                    assert waiting is not None
                    template = {
                        attribute.key: getattr(waiting, attribute.key)
                        for attribute in sa_inspect(NodeReclassificationSet).column_attrs
                    }
                    waiting.created_at = base_time
                    for index, state in enumerate(finished_states, start=1):
                        run = ProcessingRun(
                            id=uuid.uuid7(),
                            workspace_id=workspace_id,
                            profile_revision_id=waiting.profile_revision_id,
                            observation_id=waiting.source_observation_id,
                            ingestion_entry_id=None,
                            requested_by_account_id=account_id,
                            idempotency_key=f"finished-run-{index}",
                            state="failed_permanent",
                            priority=10,
                            input_manifest={"source": "finished-correction-fixture"},
                        )
                        session.add(run)
                        await session.flush()
                        clone = NodeReclassificationSet(**template)
                        clone.id = uuid.uuid7()
                        clone.idempotency_key = f"finished-correction-{index}"
                        clone.processing_run_id = run.id
                        clone.state = state
                        clone.created_at = base_time + timedelta(seconds=index)
                        clone.updated_at = base_time + timedelta(seconds=index)
                        session.add(clone)
                        finished_ids.append(clone.id)
                    await session.commit()

                # A newer waiting correction in another workspace must never appear.
                foreign_workspace = await client.post(
                    "/api/v1/identity/workspaces",
                    headers=headers,
                    json={
                        "name": "Foreign reclassification workspace",
                        "slug": "foreign-reclassification-workspace",
                    },
                )
                assert foreign_workspace.status_code == 201, foreign_workspace.text
                foreign_workspace_id = uuid.UUID(foreign_workspace.json()["id"])
                async with httpx.AsyncClient(
                    transport=transport, base_url="http://test"
                ) as foreign_client:
                    login = await foreign_client.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "reclassification@example.test",
                            "password": "a long reclassification password",
                            "workspace_slug": "foreign-reclassification-workspace",
                        },
                    )
                    assert login.status_code == 200, login.text
                    foreign_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
                    foreign_node_id, foreign_observation_id = await _capture(
                        foreign_client, headers=foreign_headers
                    )
                    async with app.state.session_factory() as session:
                        await _seed_single_stage_capture_default(
                            session, workspace_id=foreign_workspace_id
                        )
                        foreign_node = await session.get(Node, foreign_node_id)
                        assert foreign_node is not None
                        foreign_node.record_state = "ready"
                        await session.commit()
                    foreign_created = await foreign_client.post(
                        f"/api/v1/nodes/{foreign_node_id}/reclassifications",
                        headers=foreign_headers,
                        json={
                            "idempotency_key": "foreign-waiting-correction",
                            "observation_id": str(foreign_observation_id),
                        },
                    )
                    assert foreign_created.status_code == 201, foreign_created.text
                    foreign_id = uuid.UUID(foreign_created.json()["id"])
                    async with app.state.session_factory() as session:
                        await _promote_reclassification_to_proposed(
                            session,
                            reclassification_id=foreign_id,
                            candidate_snapshot=_candidate_snapshot(
                                fields={"title": "Foreign waiting correction"}
                            ),
                        )
                        foreign_record = await session.get(NodeReclassificationSet, foreign_id)
                        assert foreign_record is not None
                        foreign_record.created_at = base_time + timedelta(seconds=50)
                        await session.commit()

                unfiltered = await client.get(
                    "/api/v1/reclassifications", headers=headers, params={"limit": 5}
                )
                assert unfiltered.status_code == 200, unfiltered.text
                unfiltered_body = unfiltered.json()
                assert unfiltered_body["total"] == 8
                assert unfiltered_body["has_more"] is True
                assert unfiltered_body["next_cursor"] is not None
                assert len(unfiltered_body["reclassifications"]) == 5
                assert {entry["id"] for entry in unfiltered_body["reclassifications"]}.isdisjoint(
                    {str(waiting_id), str(foreign_id)}
                )

                waiting_page = await client.get(
                    "/api/v1/reclassifications",
                    headers=headers,
                    params={"limit": 5, "state": "proposed"},
                )
                assert waiting_page.status_code == 200, waiting_page.text
                waiting_body = waiting_page.json()
                assert waiting_body["total"] == 1
                assert waiting_body["has_more"] is False
                assert waiting_body["next_cursor"] is None
                assert [entry["id"] for entry in waiting_body["reclassifications"]] == [
                    str(waiting_id)
                ]
                assert str(foreign_id) not in waiting_page.text

                combined_first = await client.get(
                    "/api/v1/reclassifications",
                    headers=headers,
                    params=[
                        ("state", "accepted"),
                        ("state", "rejected"),
                        ("limit", 5),
                    ],
                )
                assert combined_first.status_code == 200, combined_first.text
                combined_body = combined_first.json()
                assert combined_body["total"] == 7
                assert combined_body["has_more"] is True
                assert combined_body["next_cursor"] is not None
                assert len(combined_body["reclassifications"]) == 5
                combined_second = await client.get(
                    "/api/v1/reclassifications",
                    headers=headers,
                    params=[
                        ("state", "accepted"),
                        ("state", "rejected"),
                        ("limit", 5),
                        ("cursor", combined_body["next_cursor"]),
                    ],
                )
                assert combined_second.status_code == 200, combined_second.text
                second_body = combined_second.json()
                assert second_body["total"] == 7
                assert second_body["has_more"] is False
                assert second_body["next_cursor"] is None
                assert {
                    entry["id"]
                    for entry in [
                        *combined_body["reclassifications"],
                        *second_body["reclassifications"],
                    ]
                } == {str(finished_id) for finished_id in finished_ids}

                rejected_page = await client.get(
                    "/api/v1/reclassifications",
                    headers=headers,
                    params={"state": "rejected", "limit": 10},
                )
                assert rejected_page.status_code == 200, rejected_page.text
                rejected_body = rejected_page.json()
                assert rejected_body["total"] == 4
                assert rejected_body["has_more"] is False
                assert len(rejected_body["reclassifications"]) == 4
                assert {entry["state"] for entry in rejected_body["reclassifications"]} == {
                    "rejected"
                }

                scoped = await client.get(
                    "/api/v1/reclassifications",
                    headers=headers,
                    params={
                        "state": "proposed",
                        "node_id": str(node_id),
                        "limit": 5,
                    },
                )
                assert scoped.status_code == 200, scoped.text
                assert scoped.json()["total"] == 1
                assert [entry["id"] for entry in scoped.json()["reclassifications"]] == [
                    str(waiting_id)
                ]
                foreign_scope = await client.get(
                    "/api/v1/reclassifications",
                    headers=headers,
                    params={
                        "state": "proposed",
                        "node_id": str(foreign_node_id),
                        "limit": 5,
                    },
                )
                assert foreign_scope.status_code == 200, foreign_scope.text
                assert foreign_scope.json()["total"] == 0
                assert foreign_scope.json()["reclassifications"] == []

                invalid_state = await client.get(
                    "/api/v1/reclassifications",
                    headers=headers,
                    params={"state": "pending"},
                )
                assert invalid_state.status_code == 422, invalid_state.text
                mixed_invalid = await client.get(
                    "/api/v1/reclassifications",
                    headers=headers,
                    params=[("state", "proposed"), ("state", "bogus")],
                )
                assert mixed_invalid.status_code == 422, mixed_invalid.text
    finally:
        await _truncate()
