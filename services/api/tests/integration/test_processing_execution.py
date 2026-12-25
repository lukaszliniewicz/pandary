import hashlib
import json
import os
import uuid
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AttributeDefinition,
    Node,
    NodeAttributeValue,
    NodeDecompositionProposal,
    NodeFieldValue,
    OutboxEvent,
    ProcessingRun,
    ReviewDecision,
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


@pytest.mark.asyncio
async def test_ingestion_waits_for_media_then_applies_reviewable_model_proposals(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("processing-execution-secret"),
    )
    app = create_app(settings)
    model_runs = 0
    observed_image_counts: list[int] = []
    observed_stage_prompts: list[str] = []

    def provider_handler(request: httpx.Request) -> httpx.Response:
        nonlocal model_runs
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "garage-vision"}]})
        if request.url.path.endswith("/chat/completions"):
            body = json.loads(request.content)
            messages = body.get("messages", [])
            encoded_messages = json.dumps(messages)
            if "Pandary inventory stage" not in encoded_messages:
                return httpx.Response(
                    200,
                    json={"choices": [{"message": {"content": "OK"}}]},
                )
            model_runs += 1
            observed_stage_prompts.append(encoded_messages)
            observed_image_counts.append(
                sum(
                    1
                    for message in messages
                    for part in (
                        message.get("content", [])
                        if isinstance(message, dict) and isinstance(message.get("content"), list)
                        else []
                    )
                    if isinstance(part, dict) and part.get("type") == "image_url"
                )
            )
            colour = "red" if model_runs == 1 else "blue"
            proposal = {
                "title": {"value": "Adjustable wrench", "confidence": 0.96},
                "description": "A metal adjustable wrench with a red handle.",
                "ocr_text": "DROP FORGED",
                "attributes": [
                    {"key": "object_type", "value": "adjustable wrench", "confidence": 0.97},
                    {"key": "colour", "value": colour, "confidence": 0.88},
                    {"key": "material", "value": "steel", "confidence": 0.91},
                    {"key": "quantity", "value": 3, "confidence": 0.99},
                ],
                "categories": [{"stable_key": "tools_wrenches", "confidence": 0.94}],
                "tags": ["repair", "garage"],
            }
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": json.dumps(proposal)}}],
                    "usage": {"total_tokens": 200},
                },
            )
        return httpx.Response(404)

    try:
        async with app.router.lifespan_context(app):
            original_http = app.state.external_http
            app.state.external_http = httpx.AsyncClient(
                transport=httpx.MockTransport(provider_handler),
                follow_redirects=False,
            )
            await original_http.aclose()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "processing@example.test",
                        "password": "a long processing password",
                        "workspace_name": "Workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}

                categories = await client.get("/api/v1/metadata/categories", headers=headers)
                assert categories.status_code == 200, categories.text
                tools_id = next(
                    item["id"] for item in categories.json() if item["stable_key"] == "tools"
                )
                hand_tools = await client.post(
                    "/api/v1/metadata/categories",
                    headers=headers,
                    json={
                        "parent_id": tools_id,
                        "stable_key": "tools_hand_tools",
                        "display_name": "Hand tools",
                        "operation_id": str(uuid.uuid7()),
                    },
                )
                assert hand_tools.status_code == 201, hand_tools.text
                wrenches = await client.post(
                    "/api/v1/metadata/categories",
                    headers=headers,
                    json={
                        "parent_id": hand_tools.json()["id"],
                        "stable_key": "tools_wrenches",
                        "display_name": "Wrenches",
                        "operation_id": str(uuid.uuid7()),
                    },
                )
                assert wrenches.status_code == 201, wrenches.text

                roles = (await client.get("/api/v1/model-roles")).json()
                quick_role_id = next(role["id"] for role in roles if role["key"] == "quick_digest")
                provider = await client.post(
                    "/api/v1/providers",
                    headers=headers,
                    json={
                        "provider_type": "openai_compatible",
                        "display_name": "Test vision",
                        "base_url": "https://models.example.test/v1",
                        "auth_strategy": "api_key",
                        "credentials": {"api_key": "secret"},
                    },
                )
                provider_id = provider.json()["id"]
                assert (
                    await client.post(f"/api/v1/providers/{provider_id}/test", headers=headers)
                ).status_code == 200
                model = await client.post(
                    "/api/v1/models",
                    headers=headers,
                    json={
                        "connection_id": provider_id,
                        "provider_model_id": "garage-vision",
                        "display_alias": "Garage vision",
                        "api_dialect": "openai_chat",
                        "capabilities": [
                            {"key": "input.text", "value": True},
                            {"key": "input.image", "value": True},
                            {"key": "input.audio", "value": True},
                            {"key": "output.text", "value": True},
                            {"key": "output.structured", "value": True},
                        ],
                    },
                )
                model_id = model.json()["id"]
                assert (
                    await client.post(f"/api/v1/models/{model_id}/test", headers=headers)
                ).status_code == 200
                assert (
                    await client.post(f"/api/v1/models/{model_id}/activate", headers=headers)
                ).status_code == 200
                role_revision = await client.post(
                    f"/api/v1/model-roles/{quick_role_id}/revisions",
                    headers=headers,
                    json={"primary_endpoint_id": model_id},
                )
                role_revision_id = role_revision.json()["id"]
                assert (
                    await client.post(
                        f"/api/v1/model-roles/{quick_role_id}/revisions/"
                        f"{role_revision_id}/activate",
                        headers=headers,
                    )
                ).status_code == 200
                profile = await client.post(
                    "/api/v1/processing-profiles",
                    headers=headers,
                    json={
                        "stable_key": "garage_digest",
                        "display_name": "Garage digest",
                        "execution_policy": "unified",
                        "stages": [
                            {
                                "stable_key": "digest",
                                "role_revision_id": role_revision_id,
                                "task_contract_keys": [
                                    "visual_identification",
                                    "ocr",
                                    "transcription",
                                    "attribute_extraction",
                                    "taxonomy_proposal",
                                ],
                            }
                        ],
                    },
                )
                assert profile.status_code == 201, profile.text
                profile_id = profile.json()["id"]
                profile_revision_id = profile.json()["revisions"][0]["id"]
                assert (
                    await client.post(
                        f"/api/v1/processing-profiles/{profile_id}/revisions/"
                        f"{profile_revision_id}/test",
                        headers=headers,
                    )
                ).json()["valid"] is True
                assert (
                    await client.post(
                        f"/api/v1/processing-profiles/{profile_id}/revisions/"
                        f"{profile_revision_id}/activate",
                        headers=headers,
                    )
                ).status_code == 200

                text_entry_id, text_node_id = uuid.uuid7(), uuid.uuid7()
                text_observation_id = uuid.uuid7()
                entry_id, node_id = uuid.uuid7(), uuid.uuid7()
                observation_id = uuid.uuid7()
                ingested = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json={
                        "processing_profile_revision_id": profile_revision_id,
                        "mode": "loose_item",
                        "entries": [
                            {
                                "id": str(text_entry_id),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(text_node_id),
                                "observation_id": str(text_observation_id),
                                "kind": "note",
                                "node_kind_key": "item",
                                "provisional_name": "A text-only workshop note",
                                "note": "The blue cabinet is missing a handle.",
                                "expected_upload_count": 0,
                            },
                            {
                                "id": str(entry_id),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(node_id),
                                "observation_id": str(observation_id),
                                "kind": "photo",
                                "node_kind_key": "item",
                                "provisional_name": "A wrench, exact type unknown",
                                "note": "Please classify; do not guess the brand.",
                                "expected_upload_count": 2,
                            },
                        ],
                    },
                )
                assert ingested.status_code == 201, ingested.text
                assert ingested.json()["status"] == "processing"
                entries_by_id = {entry["id"]: entry for entry in ingested.json()["entries"]}
                assert entries_by_id[str(text_entry_id)]["status"] == "queued"
                assert entries_by_id[str(entry_id)]["status"] == "uploading"
                batch_id = ingested.json()["id"]

                runs_before_upload = await client.get("/api/v1/processing-runs")
                assert runs_before_upload.status_code == 200
                runs_by_entry_id = {
                    run["ingestion_entry_id"]: run for run in runs_before_upload.json()["runs"]
                }
                text_run = runs_by_entry_id[str(text_entry_id)]
                assert text_run["state"] == "runnable"
                assert text_run["input_manifest"]["available_media_types"] == []
                assert "required_media_modalities" not in text_run["input_manifest"]
                run_id = runs_by_entry_id[str(entry_id)]["id"]
                assert runs_by_entry_id[str(entry_id)]["state"] == "pending"

                async with app.state.session_factory() as session:
                    text_event_count = int(
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.topic == "processing.run",
                                OutboxEvent.aggregate_id == uuid.UUID(text_run["id"]),
                            )
                        )
                        or 0
                    )
                    assert text_event_count == 1

                text_rerun = await client.post(
                    f"/api/v1/processing-runs/{text_run['id']}/rerun",
                    headers=headers,
                    json={"idempotency_key": "text-only-mixed-profile-rerun"},
                )
                assert text_rerun.status_code == 201, text_rerun.text
                assert text_rerun.json()["state"] == "runnable"
                assert "required_media_modalities" not in text_rerun.json()["input_manifest"]
                async with app.state.session_factory() as session:
                    text_rerun_event_count = int(
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.topic == "processing.run",
                                OutboxEvent.aggregate_id == uuid.UUID(text_rerun.json()["id"]),
                            )
                        )
                        or 0
                    )
                    assert text_rerun_event_count == 1

                media_bytes = b"\xff\xd8\xff" + b"wrench-image" * 100
                upload = await client.post(
                    "/api/v1/media/uploads",
                    headers=headers,
                    json={
                        "client_upload_id": str(uuid.uuid7()),
                        "ingestion_entry_id": str(entry_id),
                        "expected_sha256": hashlib.sha256(media_bytes).hexdigest(),
                        "expected_size": len(media_bytes),
                        "mime_type": "image/jpeg",
                    },
                )
                committed = await client.put(
                    f"/api/v1/media/uploads/{upload.json()['id']}",
                    headers={**headers, "Content-Type": "application/octet-stream"},
                    content=media_bytes,
                )
                assert committed.status_code == 200, committed.text
                first_media_id = committed.json()["media"]["id"]
                assert (await client.get(f"/api/v1/processing-runs/{run_id}")).json()[
                    "state"
                ] == "pending"
                async with app.state.session_factory() as session:
                    upload_event_count = int(
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.topic == "processing.run",
                                OutboxEvent.aggregate_id == uuid.UUID(run_id),
                            )
                        )
                        or 0
                    )
                    assert upload_event_count == 0
                entries_after_first_upload = {
                    entry["id"]: entry
                    for entry in (await client.get(f"/api/v1/ingestion-batches/{batch_id}")).json()[
                        "entries"
                    ]
                }
                assert entries_after_first_upload[str(entry_id)]["status"] == "uploading"

                second_media_bytes = b"\xff\xd8\xff" + b"wrench-image-second-view" * 100
                second_upload = await client.post(
                    "/api/v1/media/uploads",
                    headers=headers,
                    json={
                        "client_upload_id": str(uuid.uuid7()),
                        "ingestion_entry_id": str(entry_id),
                        "expected_sha256": hashlib.sha256(second_media_bytes).hexdigest(),
                        "expected_size": len(second_media_bytes),
                        "mime_type": "image/jpeg",
                    },
                )
                second_committed = await client.put(
                    f"/api/v1/media/uploads/{second_upload.json()['id']}",
                    headers={**headers, "Content-Type": "application/octet-stream"},
                    content=second_media_bytes,
                )
                assert second_committed.status_code == 200, second_committed.text
                second_media_id = second_committed.json()["media"]["id"]
                assert (await client.get(f"/api/v1/processing-runs/{run_id}")).json()[
                    "state"
                ] == "runnable"
                entries_after_second_upload = {
                    entry["id"]: entry
                    for entry in (await client.get(f"/api/v1/ingestion-batches/{batch_id}")).json()[
                        "entries"
                    ]
                }
                assert entries_after_second_upload[str(entry_id)]["status"] == "queued"

                async with app.state.session_factory() as session:
                    events = list(
                        (
                            await session.scalars(
                                select(OutboxEvent).where(
                                    OutboxEvent.topic == "processing.run",
                                    OutboxEvent.aggregate_id == uuid.UUID(run_id),
                                )
                            )
                        ).all()
                    )
                    assert len(events) == 1
                    await _handle_event(
                        session,
                        events[0],
                        client=app.state.external_http,
                        runtime_settings=settings,
                    )
                    await session.commit()

                completed = await client.get(f"/api/v1/processing-runs/{run_id}")
                assert completed.status_code == 200
                assert completed.json()["state"] == "needs_review"
                assert completed.json()["stages"][0]["state"] == "succeeded", completed.json()[
                    "stages"
                ][0]["validation_report"]
                assert completed.json()["stages"][0]["usage"]["total_tokens"] == 200
                assert completed.json()["stages"][0]["artifacts"][0]["is_valid"] is True
                assert observed_image_counts == [2]

                detail = await client.get(f"/api/v1/nodes/{node_id}")
                assert detail.status_code == 200, detail.text
                assert detail.json()["representative_media_id"] == first_media_id
                assert detail.json()["representative_media_source"] == "automatic"
                invalid_representative = await client.put(
                    f"/api/v1/nodes/{node_id}/representative-media",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": detail.json()["version"],
                        "media_asset_id": str(uuid.uuid7()),
                    },
                )
                assert invalid_representative.status_code == 422
                representative_operation = str(uuid.uuid7())
                representative_payload = {
                    "expected_version": detail.json()["version"],
                    "media_asset_id": second_media_id,
                }
                selected_representative = await client.put(
                    f"/api/v1/nodes/{node_id}/representative-media",
                    headers={**headers, "Idempotency-Key": representative_operation},
                    json=representative_payload,
                )
                assert selected_representative.status_code == 200, selected_representative.text
                assert selected_representative.json()["representative_media_id"] == second_media_id
                assert selected_representative.json()["representative_media_source"] == "manual"
                representative_replay = await client.put(
                    f"/api/v1/nodes/{node_id}/representative-media",
                    headers={**headers, "Idempotency-Key": representative_operation},
                    json=representative_payload,
                )
                assert representative_replay.status_code == 200, representative_replay.text
                assert representative_replay.json() == selected_representative.json()

                review = await client.get("/api/v1/review")
                assert review.status_code == 200
                proposals = review.json()["proposals"]
                assert review.json()["affected_record_count"] == 1
                assert {item["field_key"] for item in proposals} >= {
                    "title",
                    "colour",
                    "material",
                    "quantity",
                    "taxonomy",
                }
                assert {item["node_title"] for item in proposals} == {"Adjustable wrench"}
                assert {item["representative_media_id"] for item in proposals} == {second_media_id}
                assert {media["id"] for item in proposals for media in item["evidence_media"]} == {
                    first_media_id,
                    second_media_id,
                }
                title_proposal = next(item for item in proposals if item["field_key"] == "title")
                assert title_proposal["previous_value"] == "A wrench, exact type unknown"
                assert title_proposal["evidence_note"] == "Please classify; do not guess the brand."
                colour_proposal = next(
                    item
                    for item in proposals
                    if item["subject_type"] == "attribute" and item["field_key"] == "colour"
                )
                assert colour_proposal["value_type"] == "text"
                assert colour_proposal["value_schema"] == {}
                quantity_proposal = next(
                    item
                    for item in proposals
                    if item["subject_type"] == "attribute" and item["field_key"] == "quantity"
                )
                assert quantity_proposal["value_type"] == "number"
                assert quantity_proposal["value_schema"]["integer"] is True
                # A person may correct it to none; the model itself was asked for 1 or more.
                assert quantity_proposal["value_schema"]["minimum"] == 0
                invalid_typed_batch = await client.post(
                    "/api/v1/review/decisions",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "actions": [
                            {
                                "proposal_id": title_proposal["id"],
                                "subject_type": "field",
                                "decision": "accept",
                            },
                            {
                                "proposal_id": quantity_proposal["id"],
                                "subject_type": "attribute",
                                "decision": "edit",
                                "edited_value": -1,
                            },
                        ],
                    },
                )
                assert invalid_typed_batch.status_code == 422
                after_invalid_typed_batch = (await client.get("/api/v1/review?limit=500")).json()[
                    "proposals"
                ]
                assert {title_proposal["id"], quantity_proposal["id"]} <= {
                    proposal["id"] for proposal in after_invalid_typed_batch
                }
                tag_proposal = next(item for item in proposals if item["subject_type"] == "tag")
                # The record itself offers the same proposal id, so a client deciding from
                # node detail (the phone) addresses exactly the proposal the inbox lists.
                proposed_detail = await client.get(f"/api/v1/nodes/{node_id}")
                assert proposed_detail.status_code == 200, proposed_detail.text
                proposed_tag = next(
                    tag
                    for tag in proposed_detail.json()["tags"]
                    if tag["name"] == tag_proposal["value"]
                )
                assert proposed_tag["proposal_id"] == tag_proposal["id"]
                assert proposed_tag["proposal_id"] != proposed_tag["id"]
                review_operation = str(uuid.uuid7())
                review_payload = {
                    "actions": [
                        {
                            "proposal_id": colour_proposal["id"],
                            "subject_type": "attribute",
                            "decision": "edit",
                            "edited_value": "dark red",
                        },
                        {
                            "proposal_id": tag_proposal["id"],
                            "subject_type": "tag",
                            "decision": "accept",
                        },
                    ],
                }
                accepted = await client.post(
                    "/api/v1/review/decisions",
                    headers={**headers, "Idempotency-Key": review_operation},
                    json=review_payload,
                )
                assert accepted.status_code == 200, accepted.text
                assert accepted.json()["decided"] == 2
                accepted_replay = await client.post(
                    "/api/v1/review/decisions",
                    headers={**headers, "Idempotency-Key": review_operation},
                    json=review_payload,
                )
                assert accepted_replay.status_code == 200, accepted_replay.text
                assert accepted_replay.json() == accepted.json()
                accepted_detail = await client.get(f"/api/v1/nodes/{node_id}")
                assert any(
                    tag["name"] == tag_proposal["value"] and tag["review_state"] == "accepted"
                    for tag in accepted_detail.json()["tags"]
                )

                rerun = await client.post(
                    f"/api/v1/processing-runs/{run_id}/rerun",
                    headers=headers,
                    json={"idempotency_key": "reclassify-after-review"},
                )
                assert rerun.status_code == 201, rerun.text
                rerun_id = rerun.json()["id"]
                async with app.state.session_factory() as session:
                    event = await session.scalar(
                        select(OutboxEvent).where(
                            OutboxEvent.topic == "processing.run",
                            OutboxEvent.aggregate_id == uuid.UUID(rerun_id),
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

                rerun_result = await client.get(f"/api/v1/processing-runs/{rerun_id}")
                assert rerun_result.json()["state"] == "needs_review"
                assert observed_image_counts == [2, 2]
                assert (
                    rerun_result.json()["stages"][0]["artifacts"][0]["content"]["attributes"][1][
                        "value"
                    ]
                    == "blue"
                )

                search = await client.get("/api/v1/catalogue", params={"q": "wrench"})
                assert search.status_code == 200
                assert any(item["id"] == str(node_id) for item in search.json()["results"])

                async with app.state.session_factory() as session:
                    colour_definition = await session.scalar(
                        select(AttributeDefinition).where(
                            AttributeDefinition.stable_key == "colour"
                        )
                    )
                    assert colour_definition is not None
                    current_colour = await session.scalar(
                        select(NodeAttributeValue).where(
                            NodeAttributeValue.node_id == node_id,
                            NodeAttributeValue.attribute_definition_id == colour_definition.id,
                            NodeAttributeValue.is_current.is_(True),
                        )
                    )
                    assert current_colour is not None
                    assert current_colour.value == "dark red"
                    assert current_colour.review_state == "edited"
                    assert (
                        int(
                            await session.scalar(
                                select(func.count(ReviewDecision.id)).where(
                                    ReviewDecision.subject_id.in_(
                                        {
                                            uuid.UUID(colour_proposal["id"]),
                                            uuid.UUID(tag_proposal["id"]),
                                        }
                                    )
                                )
                            )
                            or 0
                        )
                        == 2
                    )
                    assert (
                        await session.scalar(
                            select(ProcessingRun.state).where(
                                ProcessingRun.id == uuid.UUID(rerun_id)
                            )
                        )
                        == "needs_review"
                    )

                remaining_review = (await client.get("/api/v1/review?limit=500")).json()[
                    "proposals"
                ]
                assert remaining_review
                rejected_batch = await client.post(
                    "/api/v1/review/decisions",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "actions": [
                            {
                                "proposal_id": remaining_review[0]["id"],
                                "subject_type": remaining_review[0]["subject_type"],
                                "decision": "accept",
                            },
                            {
                                "proposal_id": str(uuid.uuid7()),
                                "subject_type": "field",
                                "decision": "accept",
                            },
                        ],
                    },
                )
                assert rejected_batch.status_code == 404
                assert remaining_review[0]["id"] in {
                    proposal["id"]
                    for proposal in (await client.get("/api/v1/review?limit=500")).json()[
                        "proposals"
                    ]
                }
                finish_review = await client.post(
                    "/api/v1/review/decisions",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "actions": [
                            {
                                "proposal_id": proposal["id"],
                                "subject_type": proposal["subject_type"],
                                "decision": "accept",
                            }
                            for proposal in remaining_review
                        ],
                    },
                )
                assert finish_review.status_code == 200, finish_review.text
                assert finish_review.json()["decided"] == len(remaining_review)
                final_detail = await client.get(f"/api/v1/nodes/{node_id}")
                assert final_detail.json()["record_state"] == "ready"
                assert final_detail.json()["provisional_name"] == "Adjustable wrench"
                assert (
                    final_detail.json()["description"]
                    == "A metal adjustable wrench with a red handle."
                )
                assert (await client.get("/api/v1/review")).json()["proposals"] == []

                async with app.state.session_factory() as session:
                    reviewed_node = await session.get(Node, node_id)
                    assert reviewed_node is not None
                    assert reviewed_node.provisional_name == "Adjustable wrench"
                    assert (
                        reviewed_node.description == "A metal adjustable wrench with a red handle."
                    )
                    reviewed_node.provisional_name = None
                    reviewed_node.description = None
                    await session.commit()

                historical_detail = await client.get(f"/api/v1/nodes/{node_id}")
                assert historical_detail.json()["provisional_name"] == "Adjustable wrench"
                assert (
                    historical_detail.json()["description"]
                    == "A metal adjustable wrench with a red handle."
                )

                manual_update = await client.patch(
                    f"/api/v1/nodes/{node_id}",
                    headers=headers,
                    json={
                        "expected_version": historical_detail.json()["version"],
                        "provisional_name": "Workshop wrench",
                        "description": "Kept beside the red toolbox.",
                    },
                )
                assert manual_update.status_code == 200, manual_update.text
                assert manual_update.json()["provisional_name"] == "Workshop wrench"
                assert manual_update.json()["description"] == "Kept beside the red toolbox."
                final_detail = manual_update

                async with app.state.session_factory() as session:
                    user_fields = {
                        value.field_key: value
                        for value in (
                            await session.scalars(
                                select(NodeFieldValue).where(
                                    NodeFieldValue.node_id == node_id,
                                    NodeFieldValue.is_current.is_(True),
                                    NodeFieldValue.field_key.in_(["title", "description"]),
                                )
                            )
                        ).all()
                    }
                    assert user_fields["title"].value == "Workshop wrench"
                    assert user_fields["description"].value == "Kept beside the red toolbox."
                    assert {value.source_kind for value in user_fields.values()} == {"user"}
                    assert {value.review_state for value in user_fields.values()} == {"edited"}

                renamed_search = await client.get(
                    "/api/v1/catalogue",
                    params={"q": "Workshop wrench", "search_mode": "lexical"},
                )
                renamed_result = next(
                    result
                    for result in renamed_search.json()["results"]
                    if result["id"] == str(node_id)
                )
                assert renamed_result["title"] == "Workshop wrench"

                decomposition_id = uuid.uuid7()
                async with app.state.session_factory() as session:
                    source_node = await session.get(Node, node_id)
                    assert source_node is not None
                    source_node.record_state = "needs_review"
                    session.add(
                        NodeDecompositionProposal(
                            id=decomposition_id,
                            workspace_id=source_node.workspace_id,
                            node_id=source_node.id,
                            evidence_observation_id=observation_id,
                            items=[
                                {
                                    "title": "Primary adjustable wrench",
                                    "quantity": 1,
                                    "media_asset_ids": [first_media_id],
                                },
                                {
                                    "title": "Second adjustable wrench",
                                    "quantity": 2,
                                    "media_asset_ids": [second_media_id],
                                },
                            ],
                            confidence=Decimal("0.9000"),
                            source_kind="model",
                            review_state="proposed",
                            validation_report={"issues": []},
                            is_current=True,
                        )
                    )
                    await session.commit()

                primary_wrench_id = uuid.uuid7()
                second_wrench_id = uuid.uuid7()
                split = await client.post(
                    f"/api/v1/nodes/{node_id}/split",
                    headers={**headers, "Idempotency-Key": str(uuid.uuid7())},
                    json={
                        "expected_version": final_detail.json()["version"],
                        "proposal_id": str(decomposition_id),
                        "parts": [
                            {
                                "id": str(primary_wrench_id),
                                "proposal_position": 0,
                                "quantity": 1,
                                "representative_media_id": first_media_id,
                            },
                            {
                                "id": str(second_wrench_id),
                                "proposal_position": 1,
                                "quantity": 2,
                                "representative_media_id": second_media_id,
                            },
                        ],
                    },
                )
                assert split.status_code == 200, split.text

                ambiguous_rerun = await client.post(
                    f"/api/v1/processing-runs/{run_id}/rerun",
                    headers=headers,
                    json={"idempotency_key": "ambiguous-rerun-after-split"},
                )
                assert ambiguous_rerun.status_code == 409
                assert "target_node_id is required" in ambiguous_rerun.json()["detail"]

                invalid_target = await client.post(
                    f"/api/v1/processing-runs/{run_id}/rerun",
                    headers=headers,
                    json={
                        "idempotency_key": "invalid-rerun-target",
                        "target_node_id": str(uuid.uuid7()),
                    },
                )
                assert invalid_target.status_code == 422

                review_before_targeted_rerun = (
                    await client.get("/api/v1/review?limit=500")
                ).json()["proposals"]
                proposal_ids_before = {proposal["id"] for proposal in review_before_targeted_rerun}
                targeted_rerun = await client.post(
                    f"/api/v1/processing-runs/{run_id}/rerun",
                    headers=headers,
                    json={
                        "idempotency_key": "targeted-rerun-after-split",
                        "target_node_id": str(primary_wrench_id),
                    },
                )
                assert targeted_rerun.status_code == 201, targeted_rerun.text
                targeted_rerun_id = targeted_rerun.json()["id"]
                assert targeted_rerun.json()["input_manifest"]["target_node_id"] == str(
                    primary_wrench_id
                )
                replayed_rerun = await client.post(
                    f"/api/v1/processing-runs/{run_id}/rerun",
                    headers=headers,
                    json={
                        "idempotency_key": "targeted-rerun-after-split",
                        "target_node_id": str(primary_wrench_id),
                    },
                )
                assert replayed_rerun.json()["id"] == targeted_rerun_id
                # The same key for another target is a different request, not a replay.
                reused_key = await client.post(
                    f"/api/v1/processing-runs/{run_id}/rerun",
                    headers=headers,
                    json={
                        "idempotency_key": "targeted-rerun-after-split",
                        "target_node_id": str(second_wrench_id),
                    },
                )
                assert reused_key.status_code == 409, reused_key.text
                async with app.state.session_factory() as session:
                    event = await session.scalar(
                        select(OutboxEvent).where(
                            OutboxEvent.topic == "processing.run",
                            OutboxEvent.aggregate_id == uuid.UUID(targeted_rerun_id),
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

                targeted_result = await client.get(f"/api/v1/processing-runs/{targeted_rerun_id}")
                assert targeted_result.json()["state"] == "needs_review"
                assert targeted_result.json()["stages"][0]["state"] == "partially_succeeded"
                assert targeted_result.json()["input_manifest"]["available_media_types"] == [
                    "image/jpeg"
                ]
                assert observed_image_counts == [2, 2, 1]
                assert "Prior stage output" in observed_stage_prompts[1]
                assert "Prior stage output" not in observed_stage_prompts[2]
                assert "Lineage-targeted rerun" in observed_stage_prompts[2]
                assert any(
                    "Kept confirmed attribute 'quantity'" in issue
                    for issue in targeted_result.json()["stages"][0]["validation_report"]["issues"]
                )
                assert (
                    "catalogue node no longer exists"
                    not in json.dumps(
                        targeted_result.json()["stages"][0]["validation_report"]
                    ).lower()
                )
                review_after_targeted_rerun = (await client.get("/api/v1/review?limit=500")).json()[
                    "proposals"
                ]
                new_targeted_proposals = [
                    proposal
                    for proposal in review_after_targeted_rerun
                    if proposal["id"] not in proposal_ids_before
                ]
                assert new_targeted_proposals
                assert {proposal["node_id"] for proposal in new_targeted_proposals} == {
                    str(primary_wrench_id)
                }
    finally:
        await _truncate()
