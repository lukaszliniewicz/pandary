from __future__ import annotations

import hashlib
import io
import json
import os
import uuid
from pathlib import Path
from typing import cast

import httpx
import pytest
from PIL import Image
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    MediaAsset,
    Node,
    NodeDecompositionProposal,
    NodeLineageEvent,
    ObservationMedia,
    OutboxEvent,
)
from pandary.main import create_app
from pandary.media.storage import safe_media_path
from pandary.outbox import MAX_ATTEMPTS, OutboxDeliveryError
from pandary.outbox_dispatcher import dispatch_once
from pandary.worker import execute_outbox_delivery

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


def _png_bytes() -> bytes:
    """Produce actual image evidence so crop dimensions and derivation are real."""

    output = io.BytesIO()
    image = Image.new("RGB", (40, 20), "white")
    for x in range(20):
        for y in range(20):
            image.putpixel((x, y), (180, 50, 50))
    for x in range(20, 40):
        for y in range(20):
            image.putpixel((x, y), (50, 70, 180))
    image.save(output, format="PNG")
    return output.getvalue()


async def _configure_image_profile(
    client: httpx.AsyncClient,
    *,
    headers: dict[str, str],
) -> str:
    """Configure the smallest real image-capable, split-suggesting profile."""

    roles = await client.get("/api/v1/model-roles")
    assert roles.status_code == 200, roles.text
    quick_role_id = next(role["id"] for role in roles.json() if role["key"] == "quick_digest")

    provider = await client.post(
        "/api/v1/providers",
        headers=headers,
        json={
            "provider_type": "openai_compatible",
            "display_name": "Deterministic crop workflow provider",
            "base_url": "https://models.example.test/v1",
            "auth_strategy": "api_key",
            "credentials": {"api_key": "integration-secret"},
        },
    )
    assert provider.status_code == 201, provider.text
    provider_id = provider.json()["id"]
    tested_provider = await client.post(f"/api/v1/providers/{provider_id}/test", headers=headers)
    assert tested_provider.status_code == 200, tested_provider.text

    model = await client.post(
        "/api/v1/models",
        headers=headers,
        json={
            "connection_id": provider_id,
            "provider_model_id": "deterministic-vision",
            "display_alias": "Deterministic vision",
            "api_dialect": "openai_chat",
            "capabilities": [
                {"key": "input.text", "value": True},
                {"key": "input.image", "value": True},
                {"key": "output.text", "value": True},
                {"key": "output.structured", "value": True},
            ],
        },
    )
    assert model.status_code == 201, model.text
    model_id = model.json()["id"]
    tested_model = await client.post(f"/api/v1/models/{model_id}/test", headers=headers)
    assert tested_model.status_code == 200, tested_model.text
    activated_model = await client.post(f"/api/v1/models/{model_id}/activate", headers=headers)
    assert activated_model.status_code == 200, activated_model.text

    role_revision = await client.post(
        f"/api/v1/model-roles/{quick_role_id}/revisions",
        headers=headers,
        json={"primary_endpoint_id": model_id},
    )
    assert role_revision.status_code == 201, role_revision.text
    role_revision_id = role_revision.json()["id"]
    activated_role = await client.post(
        f"/api/v1/model-roles/{quick_role_id}/revisions/{role_revision_id}/activate",
        headers=headers,
    )
    assert activated_role.status_code == 200, activated_role.text

    profile = await client.post(
        "/api/v1/processing-profiles",
        headers=headers,
        json={
            "stable_key": f"crop-workflow-{uuid.uuid7()}",
            "display_name": "Crop workflow",
            "execution_policy": "unified",
            "decomposition_policy": "suggest",
            "stages": [
                {
                    "stable_key": "identify",
                    "role_revision_id": role_revision_id,
                    "task_contract_keys": ["visual_identification"],
                    "maximum_attempts": 1,
                }
            ],
        },
    )
    assert profile.status_code == 201, profile.text
    profile_id = profile.json()["id"]
    profile_revision_id = profile.json()["revisions"][0]["id"]
    tested_profile = await client.post(
        f"/api/v1/processing-profiles/{profile_id}/revisions/{profile_revision_id}/test",
        headers=headers,
    )
    assert tested_profile.status_code == 200, tested_profile.text
    assert tested_profile.json()["valid"] is True
    activated_profile = await client.post(
        f"/api/v1/processing-profiles/{profile_id}/revisions/{profile_revision_id}/activate",
        headers=headers,
    )
    assert activated_profile.status_code == 200, activated_profile.text
    return cast(str, profile_revision_id)


async def _dispatch_attempts(app: object) -> dict[uuid.UUID, uuid.UUID]:
    """Use the production dispatcher while retaining delivery IDs for this test."""

    published: dict[uuid.UUID, uuid.UUID] = {}

    async def capture_publish(event_id: str, attempt_id: str) -> None:
        published[uuid.UUID(event_id)] = uuid.UUID(attempt_id)

    # FastAPI keeps the application state untyped.  This helper deliberately
    # uses the same production dispatcher/delivery boundary as a real worker.
    state = app.state  # type: ignore[attr-defined]
    dispatched = await dispatch_once(state.session_factory, publisher=capture_publish)
    assert dispatched == len(published)
    return published


@pytest.mark.asyncio
async def test_model_crop_proposal_survives_review_split_delivery_and_dead_letter_retry(
    tmp_path: Path,
) -> None:
    """Exercise one model split from image evidence through two divergent crop outcomes."""

    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("processing-crop-workflow-integration-secret"),
    )
    app = create_app(settings)
    model_calls = 0

    model_crop_left = {
        "source_media_id": None,
        "rect": {"x": "0", "y": "0", "width": "0.5", "height": "1"},
        "coordinate_space": "normalized_orientation_v1",
    }
    model_crop_right = {
        "source_media_id": None,
        "rect": {"x": "0.5", "y": "0", "width": "0.5", "height": "1"},
        "coordinate_space": "normalized_orientation_v1",
    }

    def provider_handler(request: httpx.Request) -> httpx.Response:
        nonlocal model_calls
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "deterministic-vision"}]})
        if not request.url.path.endswith("/chat/completions"):
            return httpx.Response(404)
        messages = json.loads(request.content).get("messages", [])
        if "Pandary inventory stage" not in json.dumps(messages):
            return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})
        model_calls += 1
        proposal = {
            "title": {"value": "Two objects in one photograph", "confidence": 0.99},
            "items": [
                {
                    "title": "Left red object",
                    "confidence": 0.97,
                    "media_indices": [1],
                    "crop": {
                        "media_index": 1,
                        "rect": {"x": 0, "y": 0, "width": 0.5, "height": 1},
                        "coordinate_space": "normalized_orientation_v1",
                    },
                },
                {
                    "title": "Right blue object",
                    "confidence": 0.96,
                    "media_indices": [1],
                    "crop": {
                        "media_index": 1,
                        "rect": {"x": 0.5, "y": 0, "width": 0.5, "height": 1},
                        "coordinate_space": "normalized_orientation_v1",
                    },
                },
            ],
        }
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(proposal)}}],
                "usage": {"total_tokens": 23},
            },
        )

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
                        "email": "processing-crop-workflow@example.test",
                        "password": "a long processing crop workflow password",
                        "workspace_name": "Crop workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
                profile_revision_id = await _configure_image_profile(client, headers=headers)

                entry_id = uuid.uuid7()
                source_node_id = uuid.uuid7()
                observation_id = uuid.uuid7()
                ingested = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json={
                        "processing_profile_revision_id": profile_revision_id,
                        "mode": "loose_item",
                        "entries": [
                            {
                                "id": str(entry_id),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(source_node_id),
                                "observation_id": str(observation_id),
                                "kind": "photo",
                                "node_kind_key": "item",
                                "provisional_name": "Two unknown objects",
                                "note": "Please split this photograph into its two objects.",
                                "expected_upload_count": 1,
                            }
                        ],
                    },
                )
                assert ingested.status_code == 201, ingested.text

                source_bytes = _png_bytes()
                upload = await client.post(
                    "/api/v1/media/uploads",
                    headers=headers,
                    json={
                        "client_upload_id": str(uuid.uuid7()),
                        "ingestion_entry_id": str(entry_id),
                        "expected_sha256": hashlib.sha256(source_bytes).hexdigest(),
                        "expected_size": len(source_bytes),
                        "mime_type": "image/png",
                    },
                )
                assert upload.status_code == 201, upload.text
                committed = await client.put(
                    f"/api/v1/media/uploads/{upload.json()['id']}",
                    headers={**headers, "Content-Type": "application/octet-stream"},
                    content=source_bytes,
                )
                assert committed.status_code == 200, committed.text
                source_media = committed.json()["media"]
                source_media_id = uuid.UUID(source_media["id"])
                assert (source_media["width"], source_media["height"]) == (40, 20)
                model_crop_left["source_media_id"] = str(source_media_id)
                model_crop_right["source_media_id"] = str(source_media_id)

                runs = await client.get("/api/v1/processing-runs", params={"limit": 20})
                assert runs.status_code == 200, runs.text
                run = next(
                    item
                    for item in runs.json()["runs"]
                    if item["ingestion_entry_id"] == str(entry_id)
                )
                run_id = uuid.UUID(run["id"])
                assert run["state"] == "runnable"

                # Process the actual outbox delivery, rather than invoking a stage
                # helper directly, so delivery state is covered too.
                processing_attempts = await _dispatch_attempts(app)
                async with app.state.session_factory() as session:
                    processing_event = await session.scalar(
                        select(OutboxEvent).where(
                            OutboxEvent.topic == "processing.run",
                            OutboxEvent.aggregate_id == run_id,
                        )
                    )
                    assert processing_event is not None
                processing_attempt_id = processing_attempts[processing_event.id]
                await execute_outbox_delivery(
                    app.state.session_factory,
                    event_id=processing_event.id,
                    attempt_id=processing_attempt_id,
                    client=app.state.external_http,
                    runtime_settings=settings,
                )
                assert model_calls == 1

                processed = await client.get(f"/api/v1/processing-runs/{run_id}")
                assert processed.status_code == 200, processed.text
                assert processed.json()["state"] == "needs_review"
                source_detail = await client.get(f"/api/v1/nodes/{source_node_id}")
                assert source_detail.status_code == 200, source_detail.text
                assert source_detail.json()["record_state"] == "needs_review"
                source_version = source_detail.json()["version"]

                expected_stored_items = [
                    {
                        "title": "Left red object",
                        "media_indices": [1],
                        "media_asset_ids": [str(source_media_id)],
                        "crop": model_crop_left,
                    },
                    {
                        "title": "Right blue object",
                        "media_indices": [1],
                        "media_asset_ids": [str(source_media_id)],
                        "crop": model_crop_right,
                    },
                ]
                async with app.state.session_factory() as session:
                    proposal = await session.scalar(
                        select(NodeDecompositionProposal).where(
                            NodeDecompositionProposal.workspace_id == workspace_id,
                            NodeDecompositionProposal.node_id == source_node_id,
                            NodeDecompositionProposal.is_current.is_(True),
                        )
                    )
                    assert proposal is not None
                    assert proposal.review_state == "proposed"
                    assert proposal.items == expected_stored_items
                    stored_proposal_id = proposal.id

                review = await client.get("/api/v1/review")
                assert review.status_code == 200, review.text
                review_split = next(
                    proposal
                    for proposal in review.json()["proposals"]
                    if proposal["subject_type"] == "decomposition"
                )
                assert review_split["id"] == str(stored_proposal_id)
                assert review_split["value"] == expected_stored_items
                assert review_split["evidence_media"] == [
                    {"id": str(source_media_id), "mime_type": "image/png"}
                ]

                focus = await client.get(
                    "/api/v1/review/focus",
                    params={"filter": "needs_review", "limit": 20},
                )
                assert focus.status_code == 200, focus.text
                focus_slide = next(
                    slide
                    for slide in focus.json()["slides"]
                    if slide["node_id"] == str(source_node_id)
                )
                expected_focus_items = [
                    {
                        "title": "Left red object",
                        "media_asset_ids": [str(source_media_id)],
                        "crop": model_crop_left,
                    },
                    {
                        "title": "Right blue object",
                        "media_asset_ids": [str(source_media_id)],
                        "crop": model_crop_right,
                    },
                ]
                assert focus_slide["decomposition_proposal"] is not None
                assert focus_slide["decomposition_proposal"]["id"] == str(stored_proposal_id)
                assert focus_slide["decomposition_proposal"]["items"] == expected_focus_items
                assert focus_slide["decomposition_proposal"]["evidence_media_ids"] == [
                    str(source_media_id)
                ]

                left_result_id, right_result_id = uuid.uuid7(), uuid.uuid7()
                edited_left_crop = {
                    "source_media_id": str(source_media_id),
                    "rect": {"x": "0.05", "y": "0", "width": "0.4", "height": "1"},
                    "coordinate_space": "normalized_orientation_v1",
                }
                split_payload = {
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": source_version,
                    "proposal_id": str(stored_proposal_id),
                    "parts": [
                        {
                            "id": str(left_result_id),
                            "proposal_position": 0,
                            "crop": edited_left_crop,
                        },
                        {
                            "id": str(right_result_id),
                            "proposal_position": 1,
                            "crop": model_crop_right,
                        },
                    ],
                }
                split_key = str(uuid.uuid7())
                split_headers = {**headers, "Idempotency-Key": split_key}
                split = await client.post(
                    f"/api/v1/nodes/{source_node_id}/split",
                    headers=split_headers,
                    json=split_payload,
                )
                assert split.status_code == 200, split.text
                replay = await client.post(
                    f"/api/v1/nodes/{source_node_id}/split",
                    headers=split_headers,
                    json=split_payload,
                )
                assert replay.status_code == 200, replay.text
                assert replay.json() == split.json()

                async with app.state.session_factory() as session:
                    lineage_count = int(
                        await session.scalar(
                            select(func.count(NodeLineageEvent.id)).where(
                                NodeLineageEvent.workspace_id == workspace_id
                            )
                        )
                        or 0
                    )
                    assert lineage_count == 1
                    crop_events = list(
                        (
                            await session.scalars(
                                select(OutboxEvent).where(
                                    OutboxEvent.workspace_id == workspace_id,
                                    OutboxEvent.topic == "media.derive_crop",
                                )
                            )
                        ).all()
                    )
                    assert len(crop_events) == 2
                    events_by_result = {
                        uuid.UUID(str(event.payload["result_node_id"])): event
                        for event in crop_events
                    }
                    assert set(events_by_result) == {left_result_id, right_result_id}
                    # One real missing-file delivery is sufficient to prove the
                    # dead-letter/retry contract.  Start it at attempt nine to avoid
                    # a ten-cycle timing fixture while still using the production
                    # dispatcher and worker for the transition to dead_letter.
                    events_by_result[right_result_id].attempts = MAX_ATTEMPTS - 1
                    source_asset = await session.get(MediaAsset, source_media_id)
                    assert source_asset is not None
                    source_path = safe_media_path(tmp_path, source_asset.storage_key)
                    assert source_path.exists()
                    assert (
                        await session.scalar(
                            select(func.count(ObservationMedia.media_asset_id)).where(
                                ObservationMedia.workspace_id == workspace_id,
                                ObservationMedia.observation_id == observation_id,
                                ObservationMedia.media_asset_id == source_media_id,
                            )
                        )
                        == 1
                    )
                    await session.commit()

                split_attempts = await _dispatch_attempts(app)
                left_event = events_by_result[left_result_id]
                right_event = events_by_result[right_result_id]
                await execute_outbox_delivery(
                    app.state.session_factory,
                    event_id=left_event.id,
                    attempt_id=split_attempts[left_event.id],
                    client=app.state.external_http,
                    runtime_settings=settings,
                )

                hidden_source_path = tmp_path / "temporarily-hidden-crop-source.png"
                moved_source = False
                try:
                    source_path.replace(hidden_source_path)
                    moved_source = True
                    with pytest.raises(OutboxDeliveryError):
                        await execute_outbox_delivery(
                            app.state.session_factory,
                            event_id=right_event.id,
                            attempt_id=split_attempts[right_event.id],
                            client=app.state.external_http,
                            runtime_settings=settings,
                        )
                finally:
                    if moved_source and hidden_source_path.exists():
                        hidden_source_path.replace(source_path)

                left_detail = await client.get(f"/api/v1/nodes/{left_result_id}")
                right_detail = await client.get(f"/api/v1/nodes/{right_result_id}")
                assert left_detail.status_code == right_detail.status_code == 200
                left_crop_status = left_detail.json()["crop_derivative_status"]
                right_crop_status = right_detail.json()["crop_derivative_status"]
                assert left_crop_status["state"] == "ready"
                assert left_crop_status["outbox_state"] == "completed"
                assert left_crop_status["active_representative"] is True
                assert left_crop_status["derivative_media_id"] is not None
                assert right_crop_status["state"] == "fallback"
                assert right_crop_status["outbox_state"] == "dead_letter"
                assert right_crop_status["retryable"] is True
                assert right_crop_status["derivative_media_id"] is None
                assert (
                    left_detail.json()["representative_media_id"]
                    == left_crop_status["derivative_media_id"]
                )
                # Until its derivative is available, the result keeps the original
                # evidence as its automatic representative rather than borrowing
                # the sibling's successful crop.
                assert right_detail.json()["representative_media_id"] == str(source_media_id)
                # Derivatives are representatives only. Both results retain the
                # original observation media and must not expose their sibling's crop.
                assert [
                    media["id"]
                    for observation in left_detail.json()["observations"]
                    for media in observation["media"]
                ] == [str(source_media_id)]
                assert [
                    media["id"]
                    for observation in right_detail.json()["observations"]
                    for media in observation["media"]
                ] == [str(source_media_id)]
                assert left_crop_status["derivative_media_id"] not in {
                    media["id"]
                    for observation in right_detail.json()["observations"]
                    for media in observation["media"]
                }

                retry_key = str(uuid.uuid7())
                retry_headers = {**headers, "Idempotency-Key": retry_key}
                first_retry = await client.post(
                    f"/api/v1/jobs/{right_event.id}/retry",
                    headers=retry_headers,
                )
                replay_retry = await client.post(
                    f"/api/v1/jobs/{right_event.id}/retry",
                    headers=retry_headers,
                )
                assert first_retry.status_code == replay_retry.status_code == 200
                assert first_retry.json() == replay_retry.json()
                assert first_retry.json()["state"] == "pending"
                assert first_retry.json()["retry_generation"] == 1
                assert first_retry.json()["delivery_attempts"] == 0

                retry_attempts = await _dispatch_attempts(app)
                # Applying a ready crop queues a normal catalogue projection too;
                # this retry must nevertheless create exactly one new delivery for
                # the same crop event rather than a second crop outbox row.
                assert right_event.id in retry_attempts
                await execute_outbox_delivery(
                    app.state.session_factory,
                    event_id=right_event.id,
                    attempt_id=retry_attempts[right_event.id],
                    client=app.state.external_http,
                    runtime_settings=settings,
                )

                retried_detail = await client.get(f"/api/v1/nodes/{right_result_id}")
                assert retried_detail.status_code == 200, retried_detail.text
                retried_crop_status = retried_detail.json()["crop_derivative_status"]
                assert retried_crop_status["state"] == "ready"
                assert retried_crop_status["outbox_state"] == "completed"
                assert retried_crop_status["retry_generation"] == 1
                assert retried_crop_status["active_representative"] is True
                assert retried_crop_status["derivative_media_id"] is not None
                assert (
                    retried_crop_status["derivative_media_id"]
                    != left_crop_status["derivative_media_id"]
                )
                assert [
                    media["id"]
                    for observation in retried_detail.json()["observations"]
                    for media in observation["media"]
                ] == [str(source_media_id)]

                async with app.state.session_factory() as session:
                    assert (
                        await session.scalar(
                            select(func.count(OutboxEvent.id)).where(
                                OutboxEvent.workspace_id == workspace_id,
                                OutboxEvent.topic == "media.derive_crop",
                            )
                        )
                        == 2
                    )
                    retained_source = await session.get(MediaAsset, source_media_id)
                    assert retained_source is not None
                    assert retained_source.status == "available"
                    assert safe_media_path(tmp_path, retained_source.storage_key).is_file()
                    source = await session.get(Node, source_node_id)
                    left_result = await session.get(Node, left_result_id)
                    right_result = await session.get(Node, right_result_id)
                    assert source is not None and source.archived_at is not None
                    assert left_result is not None and right_result is not None
                    assert (
                        left_result.representative_media_id != right_result.representative_media_id
                    )
    finally:
        await _truncate()
