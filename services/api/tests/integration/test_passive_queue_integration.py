"""Database-backed lease and replay contract for the passive queue."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime, timedelta
from io import BytesIO
from pathlib import Path

import httpx
import pytest
from PIL import Image
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    Account,
    Artifact,
    MediaAsset,
    ModelEndpoint,
    NodeFieldValue,
    Observation,
    ObservationMedia,
    OutboxEvent,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    ProcessingRunCommand,
    ProcessingStageRevision,
    ProviderConnection,
    StageRun,
    TaskContractRevision,
    Workspace,
    WorkspaceMember,
)
from pandary.db.models.passive import PassiveWorkItem
from pandary.main import create_app
from pandary.media.image_derivatives import service as image_service
from pandary.media.storage import content_addressed_storage_key, safe_media_path
from pandary.processing import engine as processing_engine
from pandary.processing.passive import prepare_work_item
from pandary.worker import _handle_event

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


@asynccontextmanager
async def _runtime(
    tmp_path: Path,
) -> AsyncIterator[tuple[object, httpx.AsyncClient, dict[str, str], uuid.UUID, uuid.UUID]]:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("passive-integration-secret"),
        )
    )
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            bootstrap = await client.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "passive@example.test",
                    "password": "passive integration password",
                    "workspace_name": "Passive home",
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
            async with app.state.session_factory() as session:
                account_id = await session.scalar(
                    select(Account.id).where(Account.email == "passive@example.test")
                )
                assert account_id is not None
            yield (
                app,
                client,
                {"X-CSRF-Token": bootstrap.json()["csrf_token"]},
                workspace_id,
                account_id,
            )
    finally:
        engine = create_async_engine(DATABASE_URL)
        try:
            async with engine.begin() as connection:
                await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
        finally:
            await engine.dispose()


async def _seed_item(
    app: object,
    *,
    workspace_id: uuid.UUID,
    account_id: uuid.UUID,
) -> tuple[uuid.UUID, uuid.UUID]:
    # This compact fixture creates only the FK graph the queue actually needs.
    session_factory = app.state.session_factory  # type: ignore[attr-defined]
    async with session_factory() as session:
        connection = ProviderConnection(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            provider_type="openai_compatible",
            display_name=f"Passive fixture connection {uuid.uuid7()}",
            auth_strategy="none",
        )
        endpoint = ModelEndpoint(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            connection_id=connection.id,
            provider_model_id="fixture",
            display_alias=f"Passive fixture endpoint {uuid.uuid7()}",
            api_dialect="openai_chat",
        )
        profile = ProcessingProfile(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            stable_key=f"passive-fixture-{uuid.uuid7()}",
            display_name="Passive fixture",
        )
        revision = ProcessingProfileRevision(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            profile_id=profile.id,
            revision=1,
            execution_mode="passive",
            execution_policy="unified",
        )
        stage = ProcessingStageRevision(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            profile_revision_id=revision.id,
            stable_key="digest",
            position=0,
            prompt_revision="fixture",
            schema_revision="fixture",
        )
        run = ProcessingRun(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            profile_revision_id=revision.id,
            requested_by_account_id=account_id,
            idempotency_key=f"passive-fixture-{uuid.uuid7()}",
            state="waiting_external",
            input_manifest={},
        )
        stage_run = StageRun(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            processing_run_id=run.id,
            stage_revision_id=stage.id,
            endpoint_id=endpoint.id,
            attempt=1,
            state="waiting_external",
            idempotency_key=f"passive-fixture-{uuid.uuid7()}",
        )
        # These models use scalar FK IDs without ORM relationships, so flush each
        # dependency layer explicitly rather than relying on unit-of-work ordering.
        session.add(connection)
        await session.flush()
        session.add_all([endpoint, profile])
        await session.flush()
        session.add(revision)
        await session.flush()
        session.add_all([stage, run])
        await session.flush()
        session.add(stage_run)
        await session.flush()
        packet = {
            "instruction": "Return an item title",
            "response_schema": {
                "type": "object",
                "properties": {"title": {"type": "string"}},
                "required": ["title"],
                "additionalProperties": False,
            },
        }
        item = await prepare_work_item(session, run=run, stage_run=stage_run, packet=packet)
        same = await prepare_work_item(session, run=run, stage_run=stage_run, packet=packet)
        assert same.id == item.id
        await session.commit()
        return run.id, item.id


@pytest.mark.asyncio
async def test_claim_submit_replay_and_schema_validation(tmp_path: Path) -> None:
    async with _runtime(tmp_path) as (app, client, headers, workspace_id, account_id):
        run_id, item_id = await _seed_item(app, workspace_id=workspace_id, account_id=account_id)
        path = "/api/v1/passive-work"
        listed = await client.get(path)
        assert listed.status_code == 200, listed.text
        assert len(listed.json()["items"]) == 1
        assert "claim_token" not in listed.text
        assert listed.json()["items"][0]["packet"] is None

        second = httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test")
        try:
            login = await second.post(
                "/api/v1/auth/login",
                json={
                    "email": "passive@example.test",
                    "password": "passive integration password",
                    "workspace_slug": "passive-home",
                    "client_kind": "web",
                    "device": {
                        "id": str(uuid.uuid7()),
                        "display_name": "Second browser",
                        "platform": "web",
                    },
                },
            )
            assert login.status_code == 200, login.text
            second_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
            claims = await asyncio.gather(
                client.post(path + "/claim", headers=headers, json={"client_id": "first"}),
                second.post(path + "/claim", headers=second_headers, json={"client_id": "second"}),
            )
            assert sorted(response.status_code for response in claims) == [200, 204]
            winner = claims.index(
                next(response for response in claims if response.status_code == 200)
            )
            owner = client if winner == 0 else second
            owner_headers = headers if winner == 0 else second_headers
            token = claims[winner].json()["claim_token"]
            assert claims[winner].json()["item"]["packet"]["instruction"]
            assert claims[winner].json()["item"]["attempts"] == 1

            wrong = await owner.post(
                f"{path}/{item_id}/submit",
                headers=owner_headers,
                json={"claim_token": token, "result": {"title": 1}},
            )
            assert wrong.status_code == 422
            detail = await owner.get(f"{path}/{item_id}")
            assert detail.status_code == 200
            assert detail.json()["state"] == "claimed"
            assert "claim_token" not in detail.text

            accepted = await owner.post(
                f"{path}/{item_id}/submit",
                headers=owner_headers,
                json={"claim_token": token, "result": {"title": "Lamp"}},
            )
            assert accepted.status_code == 200, accepted.text
            assert accepted.json()["accepted_for_worker_validation"] is True
            replay = await owner.post(
                f"{path}/{item_id}/submit",
                headers=owner_headers,
                json={"claim_token": token, "result": {"title": "Lamp"}},
            )
            assert replay.status_code == 200
            changed = await owner.post(
                f"{path}/{item_id}/submit",
                headers=owner_headers,
                json={"claim_token": token, "result": {"title": "Chair"}},
            )
            assert changed.status_code == 409
            async with app.state.session_factory() as session:
                run = await session.get(ProcessingRun, run_id)
                item = await session.get(PassiveWorkItem, item_id)
                outbox = await session.scalar(
                    select(OutboxEvent.id).where(
                        OutboxEvent.event_key == f"processing:{run_id}:dispatch:passive-{item_id}"
                    )
                )
                assert run is not None and run.state == "runnable"
                assert item is not None and item.result == {"title": "Lamp"}
                assert outbox is not None
        finally:
            await second.aclose()


@pytest.mark.asyncio
async def test_expired_claim_rotates_token_and_cancel_blocks_submission(tmp_path: Path) -> None:
    async with _runtime(tmp_path) as (app, client, headers, workspace_id, account_id):
        run_id, item_id = await _seed_item(app, workspace_id=workspace_id, account_id=account_id)
        path = "/api/v1/passive-work"
        first = await client.post(path + "/claim", headers=headers, json={"client_id": "first"})
        assert first.status_code == 200, first.text
        old_token = first.json()["claim_token"]
        async with app.state.session_factory() as session:
            item = await session.get(PassiveWorkItem, item_id)
            assert item is not None
            item.lease_until = datetime.now(UTC) - timedelta(seconds=1)
            await session.commit()
        expired = await client.post(
            f"{path}/{item_id}/renew",
            headers=headers,
            json={"claim_token": old_token},
        )
        assert expired.status_code == 409
        second = await client.post(path + "/claim", headers=headers, json={"client_id": "second"})
        assert second.status_code == 200
        assert second.json()["claim_token"] != old_token
        stale = await client.post(
            f"{path}/{item_id}/submit",
            headers=headers,
            json={"claim_token": old_token, "result": {"title": "Lamp"}},
        )
        assert stale.status_code == 409
        async with app.state.session_factory() as session:
            session.add(
                ProcessingRunCommand(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    processing_run_id=run_id,
                    command_type="cancel",
                    requested_by_account_id=account_id,
                )
            )
            await session.commit()
        cancelled = await client.post(
            f"{path}/{item_id}/submit",
            headers=headers,
            json={"claim_token": second.json()["claim_token"], "result": {"title": "Lamp"}},
        )
        assert cancelled.status_code == 409


@pytest.mark.asyncio
async def test_foreign_workspace_get_and_mutation_are_hidden(tmp_path: Path) -> None:
    async with _runtime(tmp_path) as (app, client, _headers, workspace_id, account_id):
        _, item_id = await _seed_item(app, workspace_id=workspace_id, account_id=account_id)
        foreign_id = uuid.uuid7()
        foreign_slug = f"foreign-{foreign_id.hex[:12]}"
        async with app.state.session_factory() as session:
            session.add(
                Workspace(
                    id=foreign_id,
                    owner_account_id=account_id,
                    name="Foreign workspace",
                    slug=foreign_slug,
                )
            )
            await session.flush()
            session.add(
                WorkspaceMember(
                    id=uuid.uuid7(),
                    workspace_id=foreign_id,
                    account_id=account_id,
                    role="owner",
                )
            )
            await session.commit()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as foreign:
            login = await foreign.post(
                "/api/v1/auth/login",
                json={
                    "email": "passive@example.test",
                    "password": "passive integration password",
                    "workspace_slug": foreign_slug,
                    "client_kind": "web",
                    "device": {
                        "id": str(uuid.uuid7()),
                        "display_name": "Foreign browser",
                        "platform": "web",
                    },
                },
            )
            assert login.status_code == 200, login.text
            foreign_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
            assert (await foreign.get(f"/api/v1/passive-work/{item_id}")).status_code == 404
            assert (
                await foreign.post(
                    f"/api/v1/passive-work/{item_id}/release",
                    headers=foreign_headers,
                    json={"claim_token": str(uuid.uuid7())},
                )
            ).status_code == 404
            assert (await foreign.get("/api/v1/passive-work")).json()["items"] == []
        assert (await client.get(f"/api/v1/passive-work/{item_id}")).status_code == 200


@pytest.mark.asyncio
@pytest.mark.parametrize("oversized_packet", [False, True])
async def test_passive_capture_worker_round_trip_and_cancellation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, oversized_packet: bool
) -> None:
    async with _runtime(tmp_path) as (app, client, headers, _workspace_id, _account_id):
        tasks = await client.get("/api/v1/task-contracts")
        assert tasks.status_code == 200, tasks.text
        assert "attribute_extraction" in {item["key"] for item in tasks.json()}
        profile = await client.post(
            "/api/v1/processing-profiles",
            headers=headers,
            json={
                "stable_key": "passive-integration",
                "display_name": "Passive integration profile",
                "execution_mode": "passive",
                "execution_policy": "unified",
                "stages": [
                    {
                        "stable_key": "digest",
                        "task_contract_keys": ["attribute_extraction"],
                    }
                ],
            },
        )
        assert profile.status_code == 201, profile.text
        profile_id = profile.json()["id"]
        revision_id = profile.json()["revisions"][0]["id"]
        tested = await client.post(
            f"/api/v1/processing-profiles/{profile_id}/revisions/{revision_id}/test",
            headers=headers,
        )
        assert tested.status_code == 200 and tested.json()["valid"] is True, tested.text
        activated = await client.post(
            f"/api/v1/processing-profiles/{profile_id}/revisions/{revision_id}/activate",
            headers=headers,
        )
        assert activated.status_code == 200, activated.text
        default = await client.post(
            f"/api/v1/processing-profiles/{profile_id}/capture-default", headers=headers
        )
        assert default.status_code == 200, default.text

        first_entry_id, cancelled_entry_id = uuid.uuid7(), uuid.uuid7()
        first_node_id = uuid.uuid7()
        ingested = await client.post(
            "/api/v1/ingestion-batches",
            headers=headers,
            json={
                "processing_intent": "default",
                "mode": "loose_item",
                "entries": [
                    {
                        "id": str(entry_id),
                        "client_entry_id": str(uuid.uuid7()),
                        "node_id": str(first_node_id if index == 0 else uuid.uuid7()),
                        "observation_id": str(uuid.uuid7()),
                        "kind": "note",
                        "node_kind_key": "item",
                        "provisional_name": "Workshop object",
                        "note": "A blue storage cabinet.",
                        "expected_upload_count": 0,
                    }
                    for index, entry_id in enumerate((first_entry_id, cancelled_entry_id))
                ],
            },
        )
        assert ingested.status_code == 201, ingested.text
        assert ingested.json()["processing_profile_revision_id"] == revision_id
        runs = await client.get("/api/v1/processing-runs", params={"limit": 100})
        assert runs.status_code == 200, runs.text
        by_entry = {run["ingestion_entry_id"]: run for run in runs.json()["runs"]}
        first_run_id = uuid.UUID(by_entry[str(first_entry_id)]["id"])
        cancelled_run_id = uuid.UUID(by_entry[str(cancelled_entry_id)]["id"])

        for run_id in (first_run_id, cancelled_run_id):
            if oversized_packet and run_id == first_run_id:
                monkeypatch.setattr(processing_engine, "MAX_PACKET_BYTES", 1)
            async with app.state.session_factory() as session:
                event = await session.scalar(
                    select(OutboxEvent).where(
                        OutboxEvent.topic == "processing.run",
                        OutboxEvent.aggregate_id == run_id,
                        OutboxEvent.event_key.endswith(":dispatch:initial"),
                    )
                )
                assert event is not None
                await _handle_event(
                    session,
                    event,
                    client=app.state.external_http,
                    runtime_settings=app.state.settings,
                )
                await session.commit()
            detail = await client.get(f"/api/v1/processing-runs/{run_id}")
            assert detail.status_code == 200
            if oversized_packet and run_id == first_run_id:
                assert detail.json()["state"] == "failed_permanent"
                assert detail.json()["failure_code"] == "passive_preparation_failed"
                monkeypatch.undo()
                retried = await client.post(
                    f"/api/v1/processing-runs/{run_id}/retry",
                    headers={**headers, "Idempotency-Key": str(uuid.uuid7())},
                )
                assert retried.status_code == 200, retried.text
                async with app.state.session_factory() as session:
                    retry_event = await session.scalar(
                        select(OutboxEvent).where(
                            OutboxEvent.aggregate_id == run_id,
                            OutboxEvent.event_key.endswith(":dispatch:retry-1"),
                        )
                    )
                    assert retry_event is not None
                    await _handle_event(
                        session,
                        retry_event,
                        client=app.state.external_http,
                        runtime_settings=app.state.settings,
                    )
                    await session.commit()
                detail = await client.get(f"/api/v1/processing-runs/{run_id}")
            assert detail.json()["state"] == "waiting_external"
            assert detail.json()["stages"][0]["state"] == "waiting_external"

        first_claim = await client.post(
            "/api/v1/passive-work/claim",
            headers=headers,
            json={"client_id": "integration", "run_id": str(first_run_id)},
        )
        assert first_claim.status_code == 200, first_claim.text
        first_item = first_claim.json()["item"]
        assert first_item["packet"]["schema"] == "pandary.passive-work.v1"
        assert first_item["packet"]["evidence_text"]
        assert first_item["packet"]["media"] == []
        assert "title" in first_item["packet"]["response_schema"]["properties"]
        submission = await client.post(
            f"/api/v1/passive-work/{first_item['id']}/submit",
            headers=headers,
            json={
                "claim_token": first_claim.json()["claim_token"],
                "result": {"title": {"value": "Blue storage cabinet", "confidence": 0.9}},
            },
        )
        assert submission.status_code == 200, submission.text

        cancelled_claim = await client.post(
            "/api/v1/passive-work/claim",
            headers=headers,
            json={"client_id": "integration", "run_id": str(cancelled_run_id)},
        )
        assert cancelled_claim.status_code == 200, cancelled_claim.text
        cancelled = await client.post(
            f"/api/v1/processing-runs/{cancelled_run_id}/cancel",
            headers=headers,
            json={},
        )
        assert cancelled.status_code == 200, cancelled.text
        rejected = await client.post(
            f"/api/v1/passive-work/{cancelled_claim.json()['item']['id']}/submit",
            headers=headers,
            json={
                "claim_token": cancelled_claim.json()["claim_token"],
                "result": {"title": "Should not apply"},
            },
        )
        assert rejected.status_code == 409

        async with app.state.session_factory() as session:
            resume_event = await session.scalar(
                select(OutboxEvent).where(
                    OutboxEvent.event_key
                    == f"processing:{first_run_id}:dispatch:passive-{first_item['id']}"
                )
            )
            assert resume_event is not None
            await _handle_event(
                session,
                resume_event,
                client=app.state.external_http,
                runtime_settings=app.state.settings,
            )
            await session.commit()
        completed = await client.get(f"/api/v1/processing-runs/{first_run_id}")
        assert completed.status_code == 200, completed.text
        assert completed.json()["state"] == "needs_review"
        assert completed.json()["stages"][0]["state"] == "succeeded"
        targeted = await client.get(
            "/api/v1/review", params={"node_id": str(first_node_id), "limit": 1}
        )
        assert targeted.status_code == 200, targeted.text
        assert targeted.json()["affected_record_count"] == 1
        assert len(targeted.json()["proposals"]) == 1
        assert targeted.json()["proposals"][0]["node_id"] == str(first_node_id)
        absent = await client.get("/api/v1/review", params={"node_id": str(uuid.uuid7())})
        assert absent.json() == {
            "proposals": [],
            "affected_record_count": 0,
            "pending_count": 0,
            "ready_request_count": 0,
            "next_cursor": None,
            "has_more": False,
        }

        async with app.state.session_factory() as session:
            item = await session.get(PassiveWorkItem, uuid.UUID(first_item["id"]))
            assert item is not None and item.state == "consumed"
            proposals = (
                await session.scalars(
                    select(NodeFieldValue).where(
                        NodeFieldValue.node_id == first_node_id,
                        NodeFieldValue.field_key == "title",
                        NodeFieldValue.source_kind == "model",
                    )
                )
            ).all()
            assert any(proposal.value == "Blue storage cabinet" for proposal in proposals)
            artifacts_before = await session.scalar(
                select(func.count(Artifact.id)).where(Artifact.stage_run_id == item.stage_run_id)
            )
            assert artifacts_before == 1
            # Duplicate delivery of the same outbox event must be harmless.
            await _handle_event(
                session,
                resume_event,
                client=app.state.external_http,
                runtime_settings=app.state.settings,
            )
            await session.commit()
        async with app.state.session_factory() as session:
            artifacts_after = await session.scalar(
                select(func.count(Artifact.id)).where(Artifact.stage_run_id == item.stage_run_id)
            )
            assert artifacts_after == artifacts_before


@pytest.mark.asyncio
async def test_real_webp_derivative_is_reused_and_frozen_for_one_attachment(tmp_path: Path) -> None:
    async with _runtime(tmp_path) as (app, client, _, workspace_id, account_id):
        run_id, original_item_id = await _seed_item(
            app, workspace_id=workspace_id, account_id=account_id
        )
        source_buffer = BytesIO()
        exif = Image.Exif()
        exif[274] = 6
        Image.new("RGB", (4000, 2000), (30, 80, 120)).save(source_buffer, format="JPEG", exif=exif)
        original_bytes = source_buffer.getvalue()
        digest = hashlib.sha256(original_bytes).hexdigest()
        storage_key = content_addressed_storage_key(
            workspace_id=workspace_id, namespace="originals", sha256=digest
        )
        path = safe_media_path(tmp_path, storage_key)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_bytes(original_bytes)
        async with app.state.session_factory() as session:
            original_item = await session.get(PassiveWorkItem, original_item_id)
            run = await session.get(ProcessingRun, run_id)
            assert original_item is not None and run is not None
            original_stage = await session.get(StageRun, original_item.stage_run_id)
            assert original_stage is not None
            observation = Observation(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                kind="photo",
                actor_account_id=account_id,
                client_operation_id=uuid.uuid7(),
            )
            source = MediaAsset(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                sha256=digest,
                storage_key=storage_key,
                mime_type="image/jpeg",
                byte_size=len(original_bytes),
                status="available",
                width=4000,
                height=2000,
                derivation={},
            )
            session.add_all([observation, source])
            await session.flush()
            session.add(
                ObservationMedia(
                    workspace_id=workspace_id,
                    observation_id=observation.id,
                    media_asset_id=source.id,
                    position=0,
                    role="original",
                )
            )
            run.observation_id = observation.id
            await image_service.ensure_image_derivatives(session, source, app.state.settings)
            await session.commit()
            event = await session.scalar(
                select(OutboxEvent).where(
                    OutboxEvent.aggregate_id == source.id,
                    OutboxEvent.topic == "media.derive_image",
                    OutboxEvent.payload["profile"]["long_edge"].as_integer() == 3000,
                )
            )
            assert event is not None
            await _handle_event(session, event, runtime_settings=app.state.settings)
            ready = await image_service.get_ready_derivative(
                session, source, "model", app.state.settings
            )
            assert ready is not None
            ready_bytes = safe_media_path(tmp_path, ready.storage_key).read_bytes()
            assert Image.open(BytesIO(ready_bytes)).size == (1500, 3000)

            evidence = await processing_engine._stage_evidence(
                session,
                settings=app.state.settings,
                run=run,
                tasks=[TaskContractRevision(capability_requirements={"input.image": True})],
            )
            assert evidence.media[0].content == ready_bytes
            manifest = evidence.media_manifest[0]
            assert manifest["mime_type"] == "image/webp"
            assert manifest["sha256"] == hashlib.sha256(ready_bytes).hexdigest() != digest
            assert manifest["source_sha256"] == digest
            assert manifest["media_asset_id"] == str(source.id)
            assert manifest["width"] == 1500 and manifest["height"] == 3000
            stage = StageRun(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                processing_run_id=run.id,
                stage_revision_id=original_stage.stage_revision_id,
                attempt=2,
                state="waiting_external",
                idempotency_key=f"image-stage-{uuid.uuid7()}",
            )
            session.add(stage)
            await session.flush()
            packet = {
                "response_schema": {"type": "object"},
                "media_manifest": evidence.media_manifest,
                "media": [
                    {
                        "mime_type": image.mime_type,
                        "data": base64.b64encode(image.content).decode("ascii"),
                    }
                    for image in evidence.media
                ],
            }
            item = await prepare_work_item(session, run=run, stage_run=stage, packet=packet)
            await session.commit()
        frozen = await client.get(f"/api/v1/passive-work/{item.id}/media/1")
        assert frozen.status_code == 200 and frozen.headers["content-type"] == "image/webp"
        assert frozen.content == ready_bytes
        assert path.read_bytes() == original_bytes
        # Serving a new profile does not regenerate the retained passive attachment.
        app.state.settings.image_webp_quality = 70
        again = await client.get(f"/api/v1/passive-work/{item.id}/media/1")
        assert again.content == frozen.content
