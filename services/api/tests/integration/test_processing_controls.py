import asyncio
import hashlib
import json
import os
import uuid
from collections.abc import AsyncIterator, Callable, Coroutine
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

import pandary.api.processing_runs as processing_runs_api
import pandary.processing.engine as processing_engine
from pandary.ai.budgets import ProviderRateLimitExceeded
from pandary.config import Settings
from pandary.db.models import (
    Artifact,
    AuditEvent,
    IdempotencyRecord,
    Observation,
    OutboxEvent,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    ProcessingRunCommand,
    ProcessingRunLease,
    ProviderInvocation,
    StageRun,
    ToolRun,
    Workspace,
    WorkspaceMember,
)
from pandary.main import create_app
from pandary.processing.control import ProcessingRunBusy
from pandary.worker import _handle_event

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]

ProviderHandler = (
    Callable[[httpx.Request], httpx.Response]
    | Callable[[httpx.Request], Coroutine[None, None, httpx.Response]]
)


@dataclass(frozen=True, slots=True)
class ProcessingRuntime:
    app: FastAPI
    client: httpx.AsyncClient
    headers: dict[str, str]
    settings: Settings
    email: str


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


@asynccontextmanager
async def _runtime(
    tmp_path: Path,
    provider_handler: ProviderHandler,
) -> AsyncIterator[ProcessingRuntime]:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("processing-controls-secret"),
    )
    app = create_app(settings)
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
                email = f"controls-{uuid.uuid7()}@example.test"
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": email,
                        "password": "a long processing controls password",
                        "workspace_name": "Controlled workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                yield ProcessingRuntime(
                    app=app,
                    client=client,
                    headers={"X-CSRF-Token": bootstrap.json()["csrf_token"]},
                    settings=settings,
                    email=email,
                )
    finally:
        await _truncate()


def _is_processing_request(request: httpx.Request) -> bool:
    if not request.url.path.endswith("/chat/completions"):
        return False
    body = json.loads(request.content)
    return "Pandary inventory stage" in json.dumps(body)


def _probe_response() -> httpx.Response:
    return httpx.Response(
        200,
        json={"choices": [{"message": {"content": "OK"}}]},
    )


def _proposal_response(title: str = "Workshop object") -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "choices": [
                {
                    "message": {
                        "content": json.dumps(
                            {
                                "title": {"value": title, "confidence": 0.94},
                                "attributes": [
                                    {
                                        "key": "material",
                                        "value": "steel",
                                        "confidence": 0.9,
                                    }
                                ],
                            }
                        )
                    }
                }
            ],
            "usage": {"prompt_tokens": 100, "completion_tokens": 25},
        },
    )


async def _configure_profile(
    runtime: ProcessingRuntime,
    *,
    maximum_attempts: int,
    concurrency_limit: int,
) -> str:
    client, headers = runtime.client, runtime.headers
    roles_response = await client.get("/api/v1/model-roles")
    assert roles_response.status_code == 200, roles_response.text
    quick_role_id = next(
        role["id"] for role in roles_response.json() if role["key"] == "quick_digest"
    )
    provider = await client.post(
        "/api/v1/providers",
        headers=headers,
        json={
            "provider_type": "openai_compatible",
            "display_name": f"Controlled provider {uuid.uuid7()}",
            "base_url": "https://models.example.test/v1",
            "auth_strategy": "api_key",
            "credentials": {"api_key": "integration-secret"},
            "concurrency_limit": concurrency_limit,
        },
    )
    assert provider.status_code == 201, provider.text
    provider_id = provider.json()["id"]
    tested_provider = await client.post(
        f"/api/v1/providers/{provider_id}/test",
        headers=headers,
    )
    assert tested_provider.status_code == 200, tested_provider.text
    model = await client.post(
        "/api/v1/models",
        headers=headers,
        json={
            "connection_id": provider_id,
            "provider_model_id": "controlled-model",
            "display_alias": "Controlled model",
            "api_dialect": "openai_chat",
            "capabilities": [
                {"key": "input.text", "value": True},
                {"key": "output.text", "value": True},
                {"key": "output.structured", "value": True},
            ],
        },
    )
    assert model.status_code == 201, model.text
    model_id = model.json()["id"]
    tested_model = await client.post(f"/api/v1/models/{model_id}/test", headers=headers)
    assert tested_model.status_code == 200, tested_model.text
    activated_model = await client.post(
        f"/api/v1/models/{model_id}/activate",
        headers=headers,
    )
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
            "stable_key": f"controlled-{uuid.uuid7()}",
            "display_name": "Controlled processing",
            "execution_policy": "unified",
            # These tests count one stage's attempts: the profile is explicitly a
            # non-document profile, because document support (on by default) adds a
            # document_extract stage that would change the run's aggregate state.
            "document_support": False,
            "stages": [
                {
                    "stable_key": "digest",
                    "role_revision_id": role_revision_id,
                    "task_contract_keys": ["attribute_extraction"],
                    "maximum_attempts": maximum_attempts,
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
    return profile_revision_id


async def _create_runs(
    runtime: ProcessingRuntime,
    profile_revision_id: str,
    *,
    count: int,
) -> list[uuid.UUID]:
    entries = []
    entry_ids: list[str] = []
    for index in range(count):
        entry_id = str(uuid.uuid7())
        entry_ids.append(entry_id)
        entries.append(
            {
                "id": entry_id,
                "client_entry_id": str(uuid.uuid7()),
                "node_id": str(uuid.uuid7()),
                "observation_id": str(uuid.uuid7()),
                "kind": "note",
                "node_kind_key": "item",
                "provisional_name": f"Unclassified workshop object {index}",
                "note": "Please classify this item conservatively.",
            }
        )
    ingested = await runtime.client.post(
        "/api/v1/ingestion-batches",
        headers=runtime.headers,
        json={
            "processing_profile_revision_id": profile_revision_id,
            "mode": "batch",
            "entries": entries,
        },
    )
    assert ingested.status_code == 201, ingested.text
    runs_response = await runtime.client.get("/api/v1/processing-runs", params={"limit": 100})
    assert runs_response.status_code == 200, runs_response.text
    by_entry = {
        run["ingestion_entry_id"]: uuid.UUID(run["id"]) for run in runs_response.json()["runs"]
    }
    return [by_entry[entry_id] for entry_id in entry_ids]


async def _execute_run(runtime: ProcessingRuntime, run_id: uuid.UUID) -> object:
    app = runtime.app
    async with app.state.session_factory() as session:
        event = await session.scalar(
            select(OutboxEvent)
            .where(
                OutboxEvent.topic == "processing.run",
                OutboxEvent.aggregate_id == run_id,
            )
            .order_by(OutboxEvent.created_at.desc())
            .limit(1)
        )
        assert event is not None
        return await _handle_event(
            session,
            event,
            client=app.state.external_http,
            runtime_settings=runtime.settings,
        )


async def _seed_second_workspace_failed_run(
    runtime: ProcessingRuntime,
    *,
    source_run_id: uuid.UUID,
) -> tuple[uuid.UUID, uuid.UUID, str]:
    """Create an independently scoped failed run for retry-key isolation checks."""
    workspace_id = uuid.uuid7()
    profile_id = uuid.uuid7()
    profile_revision_id = uuid.uuid7()
    run_id = uuid.uuid7()
    workspace_slug = f"retry-isolation-{uuid.uuid7().hex[:20]}"
    async with runtime.app.state.session_factory() as session:
        source = await session.get(ProcessingRun, source_run_id)
        assert source is not None
        session.add(
            Workspace(
                id=workspace_id,
                owner_account_id=source.requested_by_account_id,
                name="Retry isolation workspace",
                slug=workspace_slug,
            )
        )
        session.add(
            WorkspaceMember(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                account_id=source.requested_by_account_id,
                role="owner",
            )
        )
        session.add(
            ProcessingProfile(
                id=profile_id,
                workspace_id=workspace_id,
                stable_key="retry-isolation",
                display_name="Retry isolation",
            )
        )
        await session.flush()
        session.add(
            ProcessingProfileRevision(
                id=profile_revision_id,
                workspace_id=workspace_id,
                profile_id=profile_id,
                revision=1,
                execution_policy="adaptive",
                lifecycle_state="active",
                resource_policy={},
            )
        )
        session.add(
            ProcessingRun(
                id=run_id,
                workspace_id=workspace_id,
                profile_revision_id=profile_revision_id,
                requested_by_account_id=source.requested_by_account_id,
                idempotency_key=f"retry-isolation:{run_id}",
                state="failed_permanent",
                priority=10,
                input_manifest={"retry_generation": 0},
                failure_code="isolation_fixture",
            )
        )
        await session.commit()
    return workspace_id, run_id, workspace_slug


@pytest.mark.asyncio
async def test_transient_provider_failure_honours_retry_after_and_succeeds(
    tmp_path: Path,
) -> None:
    stage_calls = 0
    first_failure_returned = asyncio.Event()

    def provider_handler(request: httpx.Request) -> httpx.Response:
        nonlocal stage_calls
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "controlled-model"}]})
        if not _is_processing_request(request):
            return _probe_response()
        stage_calls += 1
        if stage_calls == 1:
            first_failure_returned.set()
            return httpx.Response(
                429,
                headers={"Retry-After": "0.25"},
                json={"error": {"message": "secret provider body must not persist"}},
            )
        return _proposal_response("Retried object")

    async with _runtime(tmp_path, provider_handler) as runtime:
        retry_operation = runtime.app.openapi()["paths"]["/api/v1/processing-runs/{run_id}/retry"][
            "post"
        ]
        retry_parameter = next(
            parameter
            for parameter in retry_operation["parameters"]
            if parameter["name"] == "Idempotency-Key" and parameter["in"] == "header"
        )
        assert retry_parameter["required"] is False
        assert retry_parameter["schema"]["format"] == "uuid"

        profile_id = await _configure_profile(
            runtime,
            maximum_attempts=2,
            concurrency_limit=1,
        )
        run_id = (await _create_runs(runtime, profile_id, count=1))[0]
        execution = asyncio.create_task(_execute_run(runtime, run_id))
        await asyncio.wait_for(first_failure_returned.wait(), timeout=5)
        waiting_job: dict[str, object] | None = None
        for _ in range(20):
            jobs = await runtime.client.get("/api/v1/jobs?limit=100")
            assert jobs.status_code == 200, jobs.text
            waiting_job = next(
                (job for job in jobs.json()["jobs"] if job["id"] == str(run_id)),
                None,
            )
            if waiting_job is not None and waiting_job["available_at"] is not None:
                break
            await asyncio.sleep(0.01)
        assert waiting_job is not None
        assert waiting_job["state"] == "running"
        assert waiting_job["available_at"] is not None
        await asyncio.wait_for(execution, timeout=5)

        response = await runtime.client.get(f"/api/v1/processing-runs/{run_id}")
        assert response.status_code == 200, response.text
        run = response.json()
        assert run["state"] == "needs_review"
        assert stage_calls == 2
        assert [stage["state"] for stage in run["stages"]] == ["superseded", "succeeded"]
        assert [stage["retry_generation"] for stage in run["stages"]] == [0, 0]
        first = run["stages"][0]
        assert first["failure_code"] == "provider_http_429"
        assert first["failure_detail"] == "The provider returned HTTP 429."
        assert "secret provider body" not in json.dumps(first)


@pytest.mark.asyncio
async def test_permanent_provider_failure_stops_then_manual_retry_opens_new_generation(
    tmp_path: Path,
) -> None:
    stage_calls = 0
    fail_permanently = True

    def provider_handler(request: httpx.Request) -> httpx.Response:
        nonlocal stage_calls
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "controlled-model"}]})
        if not _is_processing_request(request):
            return _probe_response()
        stage_calls += 1
        if fail_permanently:
            return httpx.Response(400, json={"error": {"message": "private upstream detail"}})
        return _proposal_response("Recovered object")

    async with _runtime(tmp_path, provider_handler) as runtime:
        profile_id = await _configure_profile(
            runtime,
            maximum_attempts=3,
            concurrency_limit=1,
        )
        run_id = (await _create_runs(runtime, profile_id, count=1))[0]
        await _execute_run(runtime, run_id)
        failed = await runtime.client.get(f"/api/v1/processing-runs/{run_id}")
        assert failed.json()["state"] == "failed_permanent"
        assert stage_calls == 1
        assert failed.json()["stages"][0]["failure_code"] == "provider_http_400"
        assert "private upstream detail" not in failed.text

        # Re-delivery can happen after the stage commit but before the worker commits
        # the parent run's terminal state. A permanent result in this retry generation
        # is authoritative and must not silently spend another provider call.
        async with runtime.app.state.session_factory() as session:
            stored_run = await session.get(ProcessingRun, run_id)
            assert stored_run is not None
            stored_run.state = "runnable"
            stored_run.completed_at = None
            await session.commit()
        await _execute_run(runtime, run_id)
        replayed = await runtime.client.get(f"/api/v1/processing-runs/{run_id}")
        assert replayed.json()["state"] == "failed_permanent"
        assert len(replayed.json()["stages"]) == 1
        assert stage_calls == 1

        fail_permanently = False
        retried = await runtime.client.post(
            f"/api/v1/processing-runs/{run_id}/retry",
            headers=runtime.headers,
        )
        assert retried.status_code == 200, retried.text
        assert retried.json()["input_manifest"]["retry_generation"] == 1
        await _execute_run(runtime, run_id)

        recovered = await runtime.client.get(f"/api/v1/processing-runs/{run_id}")
        assert recovered.json()["state"] == "needs_review"
        assert stage_calls == 2
        assert [stage["attempt"] for stage in recovered.json()["stages"]] == [1, 2]
        assert [stage["retry_generation"] for stage in recovered.json()["stages"]] == [0, 1]


@pytest.mark.asyncio
async def test_retry_fails_closed_for_unknown_active_target_without_mutating_known_run(
    tmp_path: Path,
) -> None:
    def provider_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "controlled-model"}]})
        return _probe_response()

    async with _runtime(tmp_path, provider_handler) as runtime:
        profile_id = await _configure_profile(
            runtime,
            maximum_attempts=1,
            concurrency_limit=1,
        )
        run_id = (await _create_runs(runtime, profile_id, count=1))[0]
        async with runtime.app.state.session_factory() as session:
            retryable = await session.get(ProcessingRun, run_id)
            assert retryable is not None and retryable.observation_id is not None
            observation = await session.get(Observation, retryable.observation_id)
            assert observation is not None and observation.node_id is not None
            assert retryable.created_at is not None
            retryable.state = "failed_permanent"
            retryable.failure_code = "fixture_failure"
            retryable.failure_detail = "Retry remains eligible after another run finishes."
            observation_id = retryable.observation_id
            workspace_id = retryable.workspace_id
            profile_revision_id = retryable.profile_revision_id
            requested_by_account_id = retryable.requested_by_account_id
            node_id = observation.node_id
            retryable_created_at = retryable.created_at
            await session.commit()

        # Keep the known retryable run newest so this reproduces the node
        # detail case where the active row is not representable as the
        # canonical latest run.
        for index, input_manifest in enumerate(
            (
                {
                    "source": "legacy_unknown",
                    "target_node_id": str(node_id),
                },
                {"target_node_id": str(node_id)},
            )
        ):
            active_created_at = retryable_created_at - timedelta(seconds=1)
            unknown_id = uuid.uuid7()
            async with runtime.app.state.session_factory() as session:
                unknown_active = ProcessingRun(
                    id=unknown_id,
                    workspace_id=workspace_id,
                    profile_revision_id=profile_revision_id,
                    observation_id=observation_id,
                    requested_by_account_id=requested_by_account_id,
                    idempotency_key=f"retry-blocker-{index}-{uuid.uuid7()}",
                    state="running",
                    priority=10,
                    input_manifest=input_manifest,
                )
                unknown_active.created_at = active_created_at
                unknown_active.updated_at = active_created_at
                session.add(unknown_active)
                await session.commit()

            blocked = await runtime.client.post(
                f"/api/v1/processing-runs/{run_id}/retry",
                headers=runtime.headers,
            )
            assert blocked.status_code == 409, blocked.text

            async with runtime.app.state.session_factory() as session:
                stored_retryable = await session.get(ProcessingRun, run_id)
                assert stored_retryable is not None
                assert stored_retryable.state == "failed_permanent"
                assert stored_retryable.input_manifest["retry_generation"] == 0
                assert stored_retryable.failure_code == "fixture_failure"
                retry_dispatch_count = int(
                    await session.scalar(
                        select(func.count(OutboxEvent.id)).where(
                            OutboxEvent.workspace_id == workspace_id,
                            OutboxEvent.event_key == f"processing:{run_id}:dispatch:retry-1",
                        )
                    )
                    or 0
                )
                assert retry_dispatch_count == 0

                unknown_active = await session.get(ProcessingRun, unknown_id)
                assert unknown_active is not None
                unknown_active.state = "succeeded"
                await session.commit()


@pytest.mark.asyncio
async def test_retry_idempotency_replays_the_committed_snapshot_without_duplicate_side_effects(
    tmp_path: Path,
) -> None:
    def provider_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "controlled-model"}]})
        if not _is_processing_request(request):
            return _probe_response()
        return httpx.Response(400, json={"error": {"message": "retry fixture failure"}})

    async with _runtime(tmp_path, provider_handler) as runtime:
        profile_id = await _configure_profile(
            runtime,
            maximum_attempts=1,
            concurrency_limit=1,
        )
        first_run_id, second_run_id = await _create_runs(runtime, profile_id, count=2)
        await _execute_run(runtime, first_run_id)
        await _execute_run(runtime, second_run_id)
        initial = await runtime.client.get(f"/api/v1/processing-runs/{first_run_id}")
        assert initial.status_code == 200, initial.text
        assert initial.json()["retry_idempotency_supported"] is True

        retry_key = str(uuid.uuid7())
        idempotent_headers = {**runtime.headers, "Idempotency-Key": retry_key}
        first = await runtime.client.post(
            f"/api/v1/processing-runs/{first_run_id}/retry",
            headers=idempotent_headers,
        )
        assert first.status_code == 200, first.text
        first_body = first.json()
        assert first_body["retry_idempotency_supported"] is True
        assert first_body["input_manifest"]["retry_generation"] == 1

        # Simulate a worker advancing the run after the HTTP response was committed
        # but before a mobile client learned whether it was received.
        async with runtime.app.state.session_factory() as session:
            stored = await session.get(ProcessingRun, first_run_id)
            assert stored is not None
            stored.state = "needs_review"
            await session.commit()

        replay = await runtime.client.post(
            f"/api/v1/processing-runs/{first_run_id}/retry",
            headers=idempotent_headers,
        )
        assert replay.status_code == 200, replay.text
        assert replay.json() == first_body

        # A retry key cannot be retargeted to another run in the same workspace.
        retargeted = await runtime.client.post(
            f"/api/v1/processing-runs/{second_run_id}/retry",
            headers=idempotent_headers,
        )
        assert retargeted.status_code == 409

        # Bad durable keys fail before touching an otherwise eligible run.
        malformed = await runtime.client.post(
            f"/api/v1/processing-runs/{second_run_id}/retry",
            headers={**runtime.headers, "Idempotency-Key": "not-a-canonical-uuid"},
        )
        assert malformed.status_code == 422

        # Existing callers omit the header. The initial no-header call remains a
        # normal retry, and an immediate second call remains ineligible.
        legacy = await runtime.client.post(
            f"/api/v1/processing-runs/{second_run_id}/retry",
            headers=runtime.headers,
        )
        assert legacy.status_code == 200, legacy.text
        assert legacy.json()["input_manifest"]["retry_generation"] == 1
        legacy_repeat = await runtime.client.post(
            f"/api/v1/processing-runs/{second_run_id}/retry",
            headers=runtime.headers,
        )
        assert legacy_repeat.status_code == 409

        async with runtime.app.state.session_factory() as session:
            first_run = await session.get(ProcessingRun, first_run_id)
            second_run = await session.get(ProcessingRun, second_run_id)
            assert first_run is not None and second_run is not None
            first_retry_events = int(
                await session.scalar(
                    select(func.count(OutboxEvent.id)).where(
                        OutboxEvent.workspace_id == first_run.workspace_id,
                        OutboxEvent.event_key == f"processing:{first_run_id}:dispatch:retry-1",
                    )
                )
                or 0
            )
            second_retry_events = int(
                await session.scalar(
                    select(func.count(OutboxEvent.id)).where(
                        OutboxEvent.workspace_id == second_run.workspace_id,
                        OutboxEvent.event_key == f"processing:{second_run_id}:dispatch:retry-1",
                    )
                )
                or 0
            )
            idempotency_records = int(
                await session.scalar(
                    select(func.count(IdempotencyRecord.id)).where(
                        IdempotencyRecord.workspace_id == first_run.workspace_id,
                        IdempotencyRecord.scope_key == "workspace:processing-run-retry",
                        IdempotencyRecord.idempotency_key == retry_key,
                    )
                )
                or 0
            )
            command_count = int(
                await session.scalar(
                    select(func.count(ProcessingRunCommand.id)).where(
                        ProcessingRunCommand.workspace_id == first_run.workspace_id,
                        ProcessingRunCommand.processing_run_id.in_([first_run_id, second_run_id]),
                    )
                )
                or 0
            )
            retry_audit_count = int(
                await session.scalar(
                    select(func.count(AuditEvent.id)).where(
                        AuditEvent.workspace_id == first_run.workspace_id,
                        AuditEvent.subject_type == "processing_run",
                        AuditEvent.subject_id.in_([first_run_id, second_run_id]),
                        AuditEvent.action == "processing_run.retried",
                    )
                )
                or 0
            )
            assert first_run.input_manifest["retry_generation"] == 1
            assert second_run.input_manifest["retry_generation"] == 1
            assert first_retry_events == second_retry_events == idempotency_records == 1
            assert command_count == retry_audit_count == 0


@pytest.mark.asyncio
async def test_retry_idempotency_key_isolated_by_workspace_and_foreign_runs_stay_hidden(
    tmp_path: Path,
) -> None:
    def provider_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "controlled-model"}]})
        if not _is_processing_request(request):
            return _probe_response()
        return httpx.Response(400, json={"error": {"message": "retry fixture failure"}})

    async with _runtime(tmp_path, provider_handler) as runtime:
        profile_id = await _configure_profile(
            runtime,
            maximum_attempts=1,
            concurrency_limit=1,
        )
        first_run_id = (await _create_runs(runtime, profile_id, count=1))[0]
        await _execute_run(runtime, first_run_id)

        shared_key = str(uuid.uuid7())
        first = await runtime.client.post(
            f"/api/v1/processing-runs/{first_run_id}/retry",
            headers={**runtime.headers, "Idempotency-Key": shared_key},
        )
        assert first.status_code == 200, first.text

        (
            second_workspace_id,
            second_run_id,
            second_workspace_slug,
        ) = await _seed_second_workspace_failed_run(runtime, source_run_id=first_run_id)
        transport = httpx.ASGITransport(app=runtime.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as second_client:
            login = await second_client.post(
                "/api/v1/auth/login",
                json={
                    "email": runtime.email,
                    "password": "a long processing controls password",
                    "workspace_slug": second_workspace_slug,
                    "client_kind": "web",
                    "device": {
                        "id": str(uuid.uuid7()),
                        "display_name": "Retry isolation browser",
                        "platform": "web",
                    },
                },
            )
            assert login.status_code == 200, login.text
            second_headers = {
                "X-CSRF-Token": login.json()["csrf_token"],
                "Idempotency-Key": shared_key,
            }

            foreign = await second_client.post(
                f"/api/v1/processing-runs/{first_run_id}/retry",
                headers=second_headers,
            )
            assert foreign.status_code == 404

            second = await second_client.post(
                f"/api/v1/processing-runs/{second_run_id}/retry",
                headers=second_headers,
            )
            assert second.status_code == 200, second.text
            assert second.json()["input_manifest"]["retry_generation"] == 1

        async with runtime.app.state.session_factory() as session:
            first_records = int(
                await session.scalar(
                    select(func.count(IdempotencyRecord.id)).where(
                        IdempotencyRecord.scope_key == "workspace:processing-run-retry",
                        IdempotencyRecord.idempotency_key == shared_key,
                        IdempotencyRecord.workspace_id != second_workspace_id,
                    )
                )
                or 0
            )
            second_records = int(
                await session.scalar(
                    select(func.count(IdempotencyRecord.id)).where(
                        IdempotencyRecord.workspace_id == second_workspace_id,
                        IdempotencyRecord.scope_key == "workspace:processing-run-retry",
                        IdempotencyRecord.idempotency_key == shared_key,
                    )
                )
                or 0
            )
            assert first_records == second_records == 1


@pytest.mark.asyncio
async def test_cancellation_aborts_provider_and_duplicate_worker_cannot_enter(
    tmp_path: Path,
) -> None:
    provider_started = asyncio.Event()
    provider_cancelled = asyncio.Event()

    async def provider_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "controlled-model"}]})
        if not _is_processing_request(request):
            return _probe_response()
        provider_started.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            provider_cancelled.set()
            raise
        raise AssertionError("unreachable")

    async with _runtime(tmp_path, provider_handler) as runtime:
        profile_id = await _configure_profile(
            runtime,
            maximum_attempts=2,
            concurrency_limit=1,
        )
        run_id = (await _create_runs(runtime, profile_id, count=1))[0]
        running = asyncio.create_task(_execute_run(runtime, run_id))
        await asyncio.wait_for(provider_started.wait(), timeout=5)

        with pytest.raises(ProcessingRunBusy):
            await _execute_run(runtime, run_id)

        cancellation = await runtime.client.post(
            f"/api/v1/processing-runs/{run_id}/cancel",
            headers=runtime.headers,
            json={"reason": "User stopped the test run"},
        )
        assert cancellation.status_code == 200, cancellation.text
        assert cancellation.json()["state"] in {"cancelled", "requested"}
        summary = await asyncio.wait_for(running, timeout=5)
        assert summary is None
        await asyncio.wait_for(provider_cancelled.wait(), timeout=2)

        cancelled = await runtime.client.get(f"/api/v1/processing-runs/{run_id}")
        assert cancelled.json()["state"] == "cancelled"
        assert [stage["state"] for stage in cancelled.json()["stages"]] == ["cancelled"]
        repeated = await runtime.client.post(
            f"/api/v1/processing-runs/{run_id}/cancel",
            headers=runtime.headers,
            json={"reason": "This must remain idempotent"},
        )
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["requested_at"] == cancellation.json()["requested_at"]

        async with runtime.app.state.session_factory() as session:
            command_count = await session.scalar(
                select(func.count(ProcessingRunCommand.id)).where(
                    ProcessingRunCommand.processing_run_id == run_id
                )
            )
            lease = await session.get(ProcessingRunLease, run_id)
            assert command_count == 1
            assert lease is None


@pytest.mark.asyncio
async def test_tombstone_serializes_rerun_retry_and_terminal_worker_writes(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    terminal_ready = asyncio.Event()
    release_terminal = asyncio.Event()

    async def provider_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "controlled-model"}]})
        if not _is_processing_request(request):
            return _probe_response()
        return _proposal_response("Deleted before terminal output")

    original_terminal_lock = processing_engine._lock_terminal_write_ownership

    async def pause_before_terminal_write(*args: object, **kwargs: object) -> tuple[object, object]:
        terminal_ready.set()
        await release_terminal.wait()
        return await original_terminal_lock(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(
        processing_engine,
        "_lock_terminal_write_ownership",
        pause_before_terminal_write,
    )
    async with _runtime(tmp_path, provider_handler) as runtime:
        profile_id = await _configure_profile(
            runtime,
            maximum_attempts=1,
            concurrency_limit=1,
        )
        run_id = (await _create_runs(runtime, profile_id, count=1))[0]
        async with runtime.app.state.session_factory() as session:
            run = await session.get(ProcessingRun, run_id)
            assert run is not None and run.observation_id is not None
            observation = await session.get(Observation, run.observation_id)
            assert observation is not None and observation.node_id is not None
            node_id = observation.node_id

        worker = asyncio.create_task(_execute_run(runtime, run_id))
        await asyncio.wait_for(terminal_ready.wait(), timeout=5)
        tombstone = await runtime.client.post(
            f"/api/v1/nodes/{node_id}/tombstone",
            headers=runtime.headers,
            params={"expected_version": 1},
        )
        assert tombstone.status_code == 200, tombstone.text
        release_terminal.set()
        await asyncio.wait_for(worker, timeout=5)

        detail = await runtime.client.get(f"/api/v1/processing-runs/{run_id}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["state"] == "cancelled"
        assert [stage["state"] for stage in detail.json()["stages"]] == ["cancelled"]
        async with runtime.app.state.session_factory() as session:
            assert (
                await session.scalar(
                    select(func.count(Artifact.id)).where(
                        Artifact.stage_run_id == detail.json()["stages"][0]["id"]
                    )
                )
                == 0
            )
            assert (
                await session.scalar(
                    select(func.count(StageRun.id)).where(
                        StageRun.processing_run_id == run_id,
                        StageRun.state.in_({"succeeded", "partially_succeeded", "needs_review"}),
                    )
                )
                == 0
            )


@pytest.mark.asyncio
@pytest.mark.parametrize("failure_kind", ["invalid_output", "transport"])
async def test_tombstone_prevents_error_terminal_output_after_provider_completion(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    failure_kind: str,
) -> None:
    """A tombstone between provider completion and error persistence wins the stage."""

    error_terminal_ready = asyncio.Event()
    release_error_terminal = asyncio.Event()

    async def provider_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "controlled-model"}]})
        if not _is_processing_request(request):
            return _probe_response()
        if failure_kind == "invalid_output":
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "not valid JSON; do not retain me"}}],
                    "usage": {"prompt_tokens": 100, "completion_tokens": 25},
                },
            )
        raise httpx.ConnectError("controlled transport failure", request=request)

    original_terminal_lock = processing_engine._lock_terminal_write_ownership

    async def pause_before_error_terminal_write(
        *args: object, **kwargs: object
    ) -> tuple[object, object]:
        error_terminal_ready.set()
        await release_error_terminal.wait()
        return await original_terminal_lock(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(
        processing_engine,
        "_lock_terminal_write_ownership",
        pause_before_error_terminal_write,
    )
    async with _runtime(tmp_path, provider_handler) as runtime:
        profile_id = await _configure_profile(
            runtime,
            maximum_attempts=2,
            concurrency_limit=1,
        )
        run_id = (await _create_runs(runtime, profile_id, count=1))[0]
        async with runtime.app.state.session_factory() as session:
            run = await session.get(ProcessingRun, run_id)
            assert run is not None and run.observation_id is not None
            observation = await session.get(Observation, run.observation_id)
            assert observation is not None and observation.node_id is not None
            node_id = observation.node_id

        worker = asyncio.create_task(_execute_run(runtime, run_id))
        await asyncio.wait_for(error_terminal_ready.wait(), timeout=5)
        tombstone = await runtime.client.post(
            f"/api/v1/nodes/{node_id}/tombstone",
            headers=runtime.headers,
            params={"expected_version": 1},
        )
        assert tombstone.status_code == 200, tombstone.text
        release_error_terminal.set()
        await asyncio.wait_for(worker, timeout=5)

        detail = await runtime.client.get(f"/api/v1/processing-runs/{run_id}")
        assert detail.status_code == 200, detail.text
        assert detail.json()["state"] == "cancelled"
        assert [stage["state"] for stage in detail.json()["stages"]] == ["cancelled"]
        stage_id = uuid.UUID(detail.json()["stages"][0]["id"])
        async with runtime.app.state.session_factory() as session:
            assert (
                await session.scalar(
                    select(func.count(Artifact.id)).where(
                        Artifact.stage_run_id == stage_id,
                        Artifact.artifact_type == "invalid_output.digest",
                    )
                )
                == 0
            )
            persisted_stage = await session.get(StageRun, stage_id)
            assert persisted_stage is not None
            assert persisted_stage.state == "cancelled"
            invocations = list(
                (
                    await session.scalars(
                        select(ProviderInvocation).where(
                            ProviderInvocation.stage_run_id == stage_id,
                        )
                    )
                ).all()
            )
            assert len(invocations) == 1
            if failure_kind == "invalid_output":
                assert invocations[0].actual_input_tokens == 100
                assert invocations[0].actual_output_tokens == 25


@pytest.mark.asyncio
async def test_tombstone_serializes_rerun_and_blocks_new_retry_or_rerun(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    rerun_target_locked = asyncio.Event()
    release_rerun = asyncio.Event()

    def provider_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "controlled-model"}]})
        return _probe_response()

    original_entry_media_types = processing_runs_api.entry_media_types

    async def pause_after_rerun_target_lock(*args: object, **kwargs: object) -> list[str]:
        rerun_target_locked.set()
        await release_rerun.wait()
        return await original_entry_media_types(*args, **kwargs)  # type: ignore[arg-type]

    monkeypatch.setattr(processing_runs_api, "entry_media_types", pause_after_rerun_target_lock)
    async with _runtime(tmp_path, provider_handler) as runtime:
        profile_id = await _configure_profile(
            runtime,
            maximum_attempts=1,
            concurrency_limit=1,
        )
        run_id = (await _create_runs(runtime, profile_id, count=1))[0]
        async with runtime.app.state.session_factory() as session:
            run = await session.get(ProcessingRun, run_id)
            assert run is not None and run.observation_id is not None
            run.state = "failed_permanent"
            run.failure_code = "fixture_failure"
            observation = await session.get(Observation, run.observation_id)
            assert observation is not None and observation.node_id is not None
            node_id = observation.node_id
            await session.commit()

        retry_key = str(uuid.uuid7())
        retried = await runtime.client.post(
            f"/api/v1/processing-runs/{run_id}/retry",
            headers={**runtime.headers, "Idempotency-Key": retry_key},
        )
        assert retried.status_code == 200, retried.text
        retry_snapshot = retried.json()

        rerun_task = asyncio.create_task(
            runtime.client.post(
                f"/api/v1/processing-runs/{run_id}/rerun",
                headers=runtime.headers,
                json={"idempotency_key": "rerun-before-tombstone"},
            )
        )
        await asyncio.wait_for(rerun_target_locked.wait(), timeout=5)
        tombstone_task = asyncio.create_task(
            runtime.client.post(
                f"/api/v1/nodes/{node_id}/tombstone",
                headers=runtime.headers,
                params={"expected_version": 1},
            )
        )
        await asyncio.sleep(0)
        release_rerun.set()
        rerun_response, tombstone = await asyncio.wait_for(
            asyncio.gather(rerun_task, tombstone_task),
            timeout=5,
        )
        assert rerun_response.status_code == 201, rerun_response.text
        assert tombstone.status_code == 200, tombstone.text
        rerun_id = uuid.UUID(rerun_response.json()["id"])

        retry_replay = await runtime.client.post(
            f"/api/v1/processing-runs/{run_id}/retry",
            headers={**runtime.headers, "Idempotency-Key": retry_key},
        )
        assert retry_replay.status_code == 200, retry_replay.text
        assert retry_replay.json() == retry_snapshot

        async with runtime.app.state.session_factory() as session:
            source = await session.get(ProcessingRun, run_id)
            created_rerun = await session.get(ProcessingRun, rerun_id)
            assert source is not None and created_rerun is not None
            assert source.state == created_rerun.state == "cancelled"
            source.state = "failed_permanent"
            source.failure_code = "fixture_failure_after_tombstone"
            await session.commit()
            outbox_before = int(
                await session.scalar(
                    select(func.count(OutboxEvent.id)).where(
                        OutboxEvent.workspace_id == source.workspace_id,
                        OutboxEvent.topic == "processing.run",
                    )
                )
                or 0
            )

        blocked_retry = await runtime.client.post(
            f"/api/v1/processing-runs/{run_id}/retry",
            headers={**runtime.headers, "Idempotency-Key": str(uuid.uuid7())},
        )
        assert blocked_retry.status_code == 409, blocked_retry.text
        blocked_rerun = await runtime.client.post(
            f"/api/v1/processing-runs/{run_id}/rerun",
            headers=runtime.headers,
            json={"idempotency_key": "rerun-after-tombstone"},
        )
        assert blocked_rerun.status_code == 409, blocked_rerun.text
        async with runtime.app.state.session_factory() as session:
            source = await session.get(ProcessingRun, run_id)
            assert source is not None
            outbox_after = int(
                await session.scalar(
                    select(func.count(OutboxEvent.id)).where(
                        OutboxEvent.workspace_id == source.workspace_id,
                        OutboxEvent.topic == "processing.run",
                    )
                )
                or 0
            )
            assert source.state == "failed_permanent"
            assert source.input_manifest["retry_generation"] == 1
            assert outbox_after == outbox_before


async def _configure_audio_profile(
    runtime: ProcessingRuntime,
    *,
    primary_dialect: str,
    fallback_dialect: str | None,
    maximum_attempts: int,
    with_tool_policy: bool = False,
) -> tuple[str, str, str | None]:
    client, headers = runtime.client, runtime.headers

    async def create_endpoint(dialect: str) -> str:
        is_anthropic = dialect == "anthropic_messages"
        provider = await client.post(
            "/api/v1/providers",
            headers=headers,
            json={
                "provider_type": "anthropic" if is_anthropic else "openai_compatible",
                "display_name": f"Audio media provider {uuid.uuid7()}",
                **({} if is_anthropic else {"base_url": "https://models.example.test/v1"}),
                "auth_strategy": "api_key",
                "credentials": {"api_key": f"media-secret-{uuid.uuid7()}"},
            },
        )
        assert provider.status_code == 201, provider.text
        provider_id = provider.json()["id"]
        tested_provider = await client.post(
            f"/api/v1/providers/{provider_id}/test",
            headers=headers,
        )
        assert tested_provider.status_code == 200, tested_provider.text
        model = await client.post(
            "/api/v1/models",
            headers=headers,
            json={
                "connection_id": provider_id,
                "provider_model_id": f"audio-model-{uuid.uuid7()}",
                "display_alias": f"Audio model {uuid.uuid7()}",
                "api_dialect": dialect,
                "capabilities": [
                    {"key": "input.text", "value": True},
                    {"key": "input.audio", "value": True},
                    {"key": "output.text", "value": True},
                    {"key": "output.structured", "value": True},
                ],
            },
        )
        assert model.status_code == 201, model.text
        model_id = model.json()["id"]
        tested_model = await client.post(
            f"/api/v1/models/{model_id}/test",
            headers=headers,
        )
        assert tested_model.status_code == 200, tested_model.text
        activated_model = await client.post(
            f"/api/v1/models/{model_id}/activate",
            headers=headers,
        )
        assert activated_model.status_code == 200, activated_model.text
        return model_id

    primary_id = await create_endpoint(primary_dialect)
    fallback_id = await create_endpoint(fallback_dialect) if fallback_dialect else None
    roles = await client.get("/api/v1/model-roles")
    assert roles.status_code == 200, roles.text
    role_id = next(role["id"] for role in roles.json() if role["key"] == "quick_digest")
    role_body: dict[str, object] = {"primary_endpoint_id": primary_id}
    if fallback_id is not None:
        role_body["fallback_endpoint_ids"] = [fallback_id]
    role_revision = await client.post(
        f"/api/v1/model-roles/{role_id}/revisions",
        headers=headers,
        json=role_body,
    )
    assert role_revision.status_code == 201, role_revision.text
    role_revision_id = role_revision.json()["id"]
    activated_role = await client.post(
        f"/api/v1/model-roles/{role_id}/revisions/{role_revision_id}/activate",
        headers=headers,
    )
    assert activated_role.status_code == 200, activated_role.text
    policy_id: str | None = None
    if with_tool_policy:
        connection = await client.post(
            "/api/v1/tool-connections",
            headers=headers,
            json={
                "adapter_type": "google_books",
                "display_name": f"Audio book lookup {uuid.uuid7()}",
                "credentials": {"api_key": "books-secret"},
            },
        )
        assert connection.status_code == 201, connection.text
        connection_id = connection.json()["id"]
        tested_connection = await client.post(
            f"/api/v1/tool-connections/{connection_id}/test",
            headers=headers,
        )
        assert tested_connection.status_code == 200, tested_connection.text
        assert tested_connection.json()["success"] is True
        activated_connection = await client.post(
            f"/api/v1/tool-connections/{connection_id}/activate",
            headers=headers,
        )
        assert activated_connection.status_code == 200, activated_connection.text
        policy = await client.post(
            "/api/v1/tool-policies",
            headers=headers,
            json={
                "stable_key": f"audio-books-{uuid.uuid7()}",
                "display_name": "Audio book lookup policy",
                "maximum_calls": 2,
                "maximum_wall_time_ms": 10_000,
                "maximum_input_bytes": 5_000,
                "maximum_output_bytes": 50_000,
                "permitted_domains": ["books.example.test"],
                "privacy_rules": {"maximum_query_characters": 240},
                "grants": [
                    {
                        "tool_name": "books.lookup",
                        "tool_connection_id": connection_id,
                        "execution_mode": "automatic",
                    }
                ],
            },
        )
        assert policy.status_code == 201, policy.text
        policy_id = policy.json()["id"]
        tested_policy = await client.post(
            f"/api/v1/tool-policies/{policy_id}/test",
            headers=headers,
        )
        assert tested_policy.status_code == 200, tested_policy.text
        assert tested_policy.json()["valid"] is True
        activated_policy = await client.post(
            f"/api/v1/tool-policies/{policy_id}/activate",
            headers=headers,
        )
        assert activated_policy.status_code == 200, activated_policy.text
    stage_input: dict[str, object] = {
        "stable_key": "digest",
        "role_revision_id": role_revision_id,
        "task_contract_keys": (
            ["transcription", "book_enrichment"] if policy_id is not None else ["transcription"]
        ),
        "maximum_attempts": maximum_attempts,
    }
    if policy_id is not None:
        stage_input["tool_policy_revision_id"] = policy_id
    profile = await client.post(
        "/api/v1/processing-profiles",
        headers=headers,
        json={
            "stable_key": f"audio-media-{uuid.uuid7()}",
            "display_name": "Audio media processing",
            "execution_policy": "unified",
            "document_support": False,
            "stages": [stage_input],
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
    assert tested_profile.json()["valid"] is True, tested_profile.text
    activated_profile = await client.post(
        f"/api/v1/processing-profiles/{profile_id}/revisions/{profile_revision_id}/activate",
        headers=headers,
    )
    assert activated_profile.status_code == 200, activated_profile.text
    return profile_revision_id, primary_id, fallback_id


async def _create_audio_run(runtime: ProcessingRuntime, profile_revision_id: str) -> uuid.UUID:
    entry_id = uuid.uuid7()
    ingested = await runtime.client.post(
        "/api/v1/ingestion-batches",
        headers=runtime.headers,
        json={
            "processing_profile_revision_id": profile_revision_id,
            "mode": "loose_item",
            "entries": [
                {
                    "id": str(entry_id),
                    "client_entry_id": str(uuid.uuid7()),
                    "node_id": str(uuid.uuid7()),
                    "observation_id": str(uuid.uuid7()),
                    "kind": "audio",
                    "node_kind_key": "item",
                    "provisional_name": "Recorded workshop note",
                    "expected_upload_count": 1,
                }
            ],
        },
    )
    assert ingested.status_code == 201, ingested.text
    runs = await runtime.client.get("/api/v1/processing-runs", params={"limit": 100})
    assert runs.status_code == 200, runs.text
    run = next(item for item in runs.json()["runs"] if item["ingestion_entry_id"] == str(entry_id))
    audio = (
        b"RIFF"
        + (36).to_bytes(4, "little")
        + b"WAVEfmt "
        + (16).to_bytes(4, "little")
        + (1).to_bytes(2, "little")
        + (1).to_bytes(2, "little")
        + (8000).to_bytes(4, "little")
        + (8000).to_bytes(4, "little")
        + (1).to_bytes(2, "little")
        + (8).to_bytes(2, "little")
        + b"data"
        + (0).to_bytes(4, "little")
    )
    upload = await runtime.client.post(
        "/api/v1/media/uploads",
        headers=runtime.headers,
        json={
            "client_upload_id": str(uuid.uuid7()),
            "ingestion_entry_id": str(entry_id),
            "expected_sha256": hashlib.sha256(audio).hexdigest(),
            "expected_size": len(audio),
            "mime_type": "audio/wav",
        },
    )
    assert upload.status_code == 201, upload.text
    committed = await runtime.client.put(
        f"/api/v1/media/uploads/{upload.json()['id']}",
        headers={**runtime.headers, "Content-Type": "application/octet-stream"},
        content=audio,
    )
    assert committed.status_code == 200, committed.text
    return uuid.UUID(run["id"])


def _media_provider_handler(calls: dict[str, int]) -> ProviderHandler:
    proposal = json.dumps(
        {
            "title": {"value": "Recorded object", "confidence": 0.9},
            "attributes": [{"key": "material", "value": "steel", "confidence": 0.8}],
        }
    )

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": []})
        if request.url.host == "www.googleapis.com":
            calls["tool"] += 1
            return httpx.Response(200, json={"totalItems": 0, "items": []})
        body = json.loads(request.content) if request.content else {}
        encoded = json.dumps(body.get("messages", []))
        if request.url.path.endswith("/messages"):
            if "Pandary inventory stage" in encoded:
                calls["anthropic"] += 1
            return httpx.Response(
                200,
                json={"content": [{"type": "text", "text": "OK"}]},
            )
        if request.url.path.endswith("/chat/completions"):
            if "Pandary inventory stage" in encoded:
                calls["openai"] += 1
                return httpx.Response(
                    200,
                    json={
                        "choices": [{"message": {"content": proposal}}],
                        "usage": {"total_tokens": 100},
                    },
                )
            return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})
        return httpx.Response(404)

    return handler


@pytest.mark.asyncio
async def test_unsupported_media_moves_to_the_next_fallback_endpoint(
    tmp_path: Path,
) -> None:
    calls = {"anthropic": 0, "openai": 0, "tool": 0}
    async with _runtime(tmp_path, _media_provider_handler(calls)) as runtime:
        profile_revision_id, primary_id, fallback_id = await _configure_audio_profile(
            runtime,
            primary_dialect="anthropic_messages",
            fallback_dialect="openai_chat",
            maximum_attempts=1,
        )
        assert fallback_id is not None
        run_id = await _create_audio_run(runtime, profile_revision_id)
        await _execute_run(runtime, run_id)

        detail = await runtime.client.get(f"/api/v1/processing-runs/{run_id}")
        assert detail.status_code == 200, detail.text
        run = detail.json()
        assert run["state"] == "needs_review", run
        assert [stage["state"] for stage in run["stages"]] == ["succeeded"]
        assert calls == {"anthropic": 0, "openai": 1, "tool": 0}
        stage_id = uuid.UUID(run["stages"][0]["id"])
        async with runtime.app.state.session_factory() as session:
            invocations = list(
                (
                    await session.scalars(
                        select(ProviderInvocation).where(
                            ProviderInvocation.stage_run_id == stage_id
                        )
                    )
                ).all()
            )
            assert [str(item.endpoint_id) for item in invocations] == [fallback_id]
            assert [item.state for item in invocations] == ["succeeded"]
            assert primary_id not in {str(item.endpoint_id) for item in invocations}
            artifacts = list(
                (
                    await session.scalars(select(Artifact).where(Artifact.stage_run_id == stage_id))
                ).all()
            )
            assert not any(
                artifact.artifact_type.startswith("invalid_output") for artifact in artifacts
            )


@pytest.mark.asyncio
async def test_unsupported_media_fails_permanently_without_artifact_or_reservation(
    tmp_path: Path,
) -> None:
    calls = {"anthropic": 0, "openai": 0, "tool": 0}
    async with _runtime(tmp_path, _media_provider_handler(calls)) as runtime:
        profile_revision_id, _, _ = await _configure_audio_profile(
            runtime,
            primary_dialect="anthropic_messages",
            fallback_dialect="anthropic_messages",
            maximum_attempts=1,
            with_tool_policy=True,
        )
        calls["tool"] = 0
        run_id = await _create_audio_run(runtime, profile_revision_id)
        await _execute_run(runtime, run_id)

        detail = await runtime.client.get(f"/api/v1/processing-runs/{run_id}")
        assert detail.status_code == 200, detail.text
        run = detail.json()
        assert run["state"] == "failed_permanent", run
        assert len(run["stages"]) == 1
        stage = run["stages"][0]
        assert stage["state"] == "failed_permanent"
        assert stage["failure_code"] == "unsupported_media_type"
        assert stage["endpoint_id"] is None
        assert calls == {"anthropic": 0, "openai": 0, "tool": 0}
        stage_id = uuid.UUID(stage["id"])
        async with runtime.app.state.session_factory() as session:
            assert (
                await session.scalar(
                    select(func.count(Artifact.id)).where(Artifact.stage_run_id == stage_id)
                )
                == 0
            )
            assert (
                await session.scalar(
                    select(func.count(ProviderInvocation.id)).where(
                        ProviderInvocation.stage_run_id == stage_id
                    )
                )
                == 0
            )
            assert (
                await session.scalar(
                    select(func.count(ToolRun.id)).where(ToolRun.stage_run_id == stage_id)
                )
                == 0
            )


@pytest.mark.asyncio
async def test_provider_concurrency_limit_serializes_independent_runs(tmp_path: Path) -> None:
    active = 0
    maximum_active = 0
    stage_calls = 0

    async def provider_handler(request: httpx.Request) -> httpx.Response:
        nonlocal active, maximum_active, stage_calls
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "controlled-model"}]})
        if not _is_processing_request(request):
            return _probe_response()
        stage_calls += 1
        active += 1
        maximum_active = max(maximum_active, active)
        try:
            await asyncio.sleep(0.15)
            return _proposal_response(f"Serialized object {stage_calls}")
        finally:
            active -= 1

    async with _runtime(tmp_path, provider_handler) as runtime:
        profile_id = await _configure_profile(
            runtime,
            maximum_attempts=1,
            concurrency_limit=1,
        )
        run_ids = await _create_runs(runtime, profile_id, count=2)
        await asyncio.gather(*(_execute_run(runtime, run_id) for run_id in run_ids))

        assert stage_calls == 2
        assert maximum_active == 1
        for run_id in run_ids:
            response = await runtime.client.get(f"/api/v1/processing-runs/{run_id}")
            assert response.json()["state"] == "needs_review"
            assert response.json()["stages"][0]["state"] == "succeeded"


@pytest.mark.asyncio
async def test_provider_capacity_wait_releases_execution_slot(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    capacity_waiting = asyncio.Event()
    provider_started = asyncio.Event()
    blocked_stage_run_id: uuid.UUID | None = None
    stage_calls = 0

    async def provider_handler(request: httpx.Request) -> httpx.Response:
        nonlocal stage_calls
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "controlled-model"}]})
        if not _is_processing_request(request):
            return _probe_response()
        stage_calls += 1
        provider_started.set()
        return _proposal_response(f"Capacity object {stage_calls}")

    original_reserve = processing_engine.reserve_provider_invocation

    async def reserve_with_one_capacity_wait(*args: Any, **kwargs: Any) -> Any:
        nonlocal blocked_stage_run_id
        stage_run_id = kwargs.get("stage_run_id")
        assert isinstance(stage_run_id, uuid.UUID)
        if blocked_stage_run_id is None:
            blocked_stage_run_id = stage_run_id
            capacity_waiting.set()
            raise ProviderRateLimitExceeded(
                "provider_request_capacity_exceeded",
                "The local provider request window is full.",
                retry_after_seconds=1.5,
            )
        return await original_reserve(*args, **kwargs)

    monkeypatch.setattr(
        processing_engine,
        "reserve_provider_invocation",
        reserve_with_one_capacity_wait,
    )

    async with _runtime(tmp_path, provider_handler) as runtime:
        profile_id = await _configure_profile(
            runtime,
            maximum_attempts=1,
            concurrency_limit=1,
        )
        first_run_id, second_run_id = await _create_runs(runtime, profile_id, count=2)
        first = asyncio.create_task(_execute_run(runtime, first_run_id))
        await asyncio.wait_for(capacity_waiting.wait(), timeout=5)
        second = asyncio.create_task(_execute_run(runtime, second_run_id))
        try:
            # The second run can enter the single provider slot while the first run is
            # waiting for local rate capacity. Holding the slot would make this time out.
            await asyncio.wait_for(provider_started.wait(), timeout=0.75)
        finally:
            await asyncio.wait_for(asyncio.gather(first, second), timeout=5)

        assert stage_calls == 2
        for run_id in (first_run_id, second_run_id):
            response = await runtime.client.get(f"/api/v1/processing-runs/{run_id}")
            assert response.json()["state"] == "needs_review"


async def _seed_job_summary_state(
    runtime: ProcessingRuntime,
    *,
    workspace_id: uuid.UUID,
) -> dict[str, object]:
    """Seed processing runs and outbox events in every summary-counted state."""
    async with runtime.app.state.session_factory() as session:
        workspace = await session.get(Workspace, workspace_id)
        assert workspace is not None
        account_id = workspace.owner_account_id
        profiles: dict[str, tuple[uuid.UUID, uuid.UUID]] = {}
        for key, display_name, execution_mode in (
            ("alpha", "Summary alpha", "provider"),
            ("beta", "Summary beta", "passive"),
        ):
            profile_id = uuid.uuid7()
            revision_id = uuid.uuid7()
            session.add(
                ProcessingProfile(
                    id=profile_id,
                    workspace_id=workspace_id,
                    stable_key=f"summary-{key}",
                    display_name=display_name,
                )
            )
            await session.flush()
            session.add(
                ProcessingProfileRevision(
                    id=revision_id,
                    workspace_id=workspace_id,
                    profile_id=profile_id,
                    revision=1,
                    execution_mode=execution_mode,
                    execution_policy="adaptive",
                    lifecycle_state="active",
                    resource_policy={},
                )
            )
            profiles[key] = (profile_id, revision_id)
        await session.flush()

        run_ids: dict[str, uuid.UUID] = {}
        for key, profile_key, state, created_at in (
            ("alpha_waiting", "alpha", "waiting_external", datetime(2026, 1, 1, tzinfo=UTC)),
            ("beta_waiting_new", "beta", "waiting_external", datetime(2026, 1, 3, tzinfo=UTC)),
            ("beta_waiting_old", "beta", "waiting_external", datetime(2025, 12, 31, tzinfo=UTC)),
            ("pending", "alpha", "pending", datetime(2026, 1, 4, tzinfo=UTC)),
            ("runnable", "beta", "runnable", datetime(2026, 1, 4, tzinfo=UTC)),
            ("running", "alpha", "running", datetime(2026, 1, 4, tzinfo=UTC)),
            ("retry_wait", "beta", "retry_wait", datetime(2026, 1, 4, tzinfo=UTC)),
            (
                "failed",
                "alpha",
                "failed_permanent",
                datetime(2025, 12, 30, tzinfo=UTC),
            ),
        ):
            run_id = uuid.uuid7()
            run_ids[key] = run_id
            session.add(
                ProcessingRun(
                    id=run_id,
                    workspace_id=workspace_id,
                    profile_revision_id=profiles[profile_key][1],
                    requested_by_account_id=account_id,
                    idempotency_key=f"summary:{key}:{run_id}",
                    state=state,
                    priority=100,
                    input_manifest={},
                    created_at=created_at,
                    updated_at=created_at,
                )
            )
        session.add(
            OutboxEvent(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                event_key=f"summary-dead-letter:{uuid.uuid7()}",
                topic="summary.fixture",
                aggregate_type="fixture",
                aggregate_id=uuid.uuid7(),
                payload={},
                state="dead_letter",
                priority=100,
                available_at=datetime(2026, 1, 1, tzinfo=UTC),
                created_at=datetime(2026, 1, 1, tzinfo=UTC),
            )
        )

        foreign_workspace_id = uuid.uuid7()
        foreign_profile_id = uuid.uuid7()
        foreign_revision_id = uuid.uuid7()
        session.add(
            Workspace(
                id=foreign_workspace_id,
                owner_account_id=account_id,
                name="Foreign summary workspace",
                slug=f"foreign-summary-{uuid.uuid7().hex[:20]}",
            )
        )
        await session.flush()
        session.add(
            ProcessingProfile(
                id=foreign_profile_id,
                workspace_id=foreign_workspace_id,
                stable_key="summary-foreign",
                display_name="Summary foreign",
            )
        )
        await session.flush()
        session.add(
            ProcessingProfileRevision(
                id=foreign_revision_id,
                workspace_id=foreign_workspace_id,
                profile_id=foreign_profile_id,
                revision=1,
                execution_mode="passive",
                execution_policy="adaptive",
                lifecycle_state="active",
                resource_policy={},
            )
        )
        await session.flush()
        session.add_all(
            [
                ProcessingRun(
                    id=uuid.uuid7(),
                    workspace_id=foreign_workspace_id,
                    profile_revision_id=foreign_revision_id,
                    requested_by_account_id=account_id,
                    idempotency_key=f"summary:foreign:{uuid.uuid7()}",
                    state="waiting_external",
                    priority=100,
                    input_manifest={},
                ),
                ProcessingRun(
                    id=uuid.uuid7(),
                    workspace_id=foreign_workspace_id,
                    profile_revision_id=foreign_revision_id,
                    requested_by_account_id=account_id,
                    idempotency_key=f"summary:foreign-active:{uuid.uuid7()}",
                    state="running",
                    priority=100,
                    input_manifest={},
                ),
                OutboxEvent(
                    id=uuid.uuid7(),
                    workspace_id=foreign_workspace_id,
                    event_key=f"summary-foreign-dead-letter:{uuid.uuid7()}",
                    topic="summary.fixture",
                    aggregate_type="fixture",
                    aggregate_id=uuid.uuid7(),
                    payload={},
                    state="dead_letter",
                    priority=100,
                    available_at=datetime(2026, 1, 1, tzinfo=UTC),
                ),
            ]
        )
        await session.commit()
        return run_ids


def _as_utc(value: str) -> datetime:
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


@pytest.mark.asyncio
async def test_job_summary_counts_waiting_external_runs_and_groups_profiles(
    tmp_path: Path,
) -> None:
    async with _runtime(tmp_path, lambda request: _probe_response()) as runtime:
        workspaces = await runtime.client.get("/api/v1/identity/workspaces")
        assert workspaces.status_code == 200, workspaces.text
        workspace_id = uuid.UUID(
            next(workspace["id"] for workspace in workspaces.json() if workspace["current"])
        )
        run_ids = await _seed_job_summary_state(runtime, workspace_id=workspace_id)

        response = await runtime.client.get("/api/v1/jobs/summary")
        assert response.status_code == 200, response.text
        summary = response.json()
        assert summary["active"] == 4
        assert summary["waiting_external"] == 3
        assert summary["failed"] == 2
        assert _as_utc(summary["oldest_waiting_external_at"]) == datetime(2025, 12, 31, tzinfo=UTC)
        assert [profile["profile_name"] for profile in summary["waiting_external_profiles"]] == [
            "Summary beta",
            "Summary alpha",
        ]
        beta, alpha = summary["waiting_external_profiles"]
        assert beta["count"] == 2
        assert _as_utc(beta["oldest_at"]) == datetime(2025, 12, 31, tzinfo=UTC)
        assert alpha["count"] == 1
        assert _as_utc(alpha["oldest_at"]) == datetime(2026, 1, 1, tzinfo=UTC)

        jobs = await runtime.client.get("/api/v1/jobs", params={"limit": 100})
        assert jobs.status_code == 200, jobs.text
        listed = {job["id"]: job for job in jobs.json()["jobs"]}
        alpha_job = listed[str(run_ids["alpha_waiting"])]
        assert alpha_job["profile_name"] == "Summary alpha"
        assert alpha_job["execution_mode"] == "provider"
        beta_job = listed[str(run_ids["beta_waiting_old"])]
        assert beta_job["profile_name"] == "Summary beta"
        assert beta_job["execution_mode"] == "passive"
        dead_letter = next(
            job for job in jobs.json()["jobs"] if job["record_type"] == "outbox_event"
        )
        assert dead_letter["profile_name"] is None
        assert dead_letter["execution_mode"] is None
