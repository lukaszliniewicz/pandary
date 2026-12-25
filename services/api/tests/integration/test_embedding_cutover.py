import asyncio
import hashlib
import json
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AuditEvent,
    CatalogueDocument,
    Embedding,
    EmbeddingModelRevision,
    EmbeddingProjectionBuild,
    EmbeddingProjectionBuildNode,
    OutboxDeliveryAttempt,
    OutboxEvent,
    Workspace,
    WorkspaceMember,
)
from pandary.main import create_app
from pandary.outbox import MAX_ATTEMPTS, OutboxDeliveryError
from pandary.search.embeddings import render_catalogue_text
from pandary.worker import _handle_event, execute_outbox_delivery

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


class EmbeddingHandler:
    fail_documents = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": []})
        if request.method != "POST" or not request.url.path.endswith("/embeddings"):
            return httpx.Response(404)
        payload = json.loads(request.content)
        embedding_input = payload["input"]
        first = embedding_input[0] if isinstance(embedding_input, list) else embedding_input
        content = str(first.get("text", "")) if isinstance(first, dict) else str(first)
        if self.fail_documents and "Title:" in content:
            return httpx.Response(503, json={"error": {"message": "provider unavailable"}})
        vector = [0.0, 1.0, 0.0] if "concurrent update" in content else [1.0, 0.0, 0.0]
        return httpx.Response(200, json={"data": [{"embedding": vector}]})


class BarrierEmbeddingTransport(httpx.AsyncBaseTransport):
    def __init__(self, handler: EmbeddingHandler) -> None:
        self.handler = handler
        self.pause_documents = False
        self.document_started = asyncio.Event()
        self.release_document = asyncio.Event()

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        if self.pause_documents and request.method == "POST":
            payload = json.loads(request.content)
            embedding_input = payload.get("input")
            first = embedding_input[0] if isinstance(embedding_input, list) else embedding_input
            content = str(first.get("text", "")) if isinstance(first, dict) else str(first)
            if "Title:" in content:
                self.document_started.set()
                await self.release_document.wait()
        return self.handler(request)


@dataclass(slots=True)
class Harness:
    app: Any
    client: httpx.AsyncClient
    csrf: str
    workspace_id: uuid.UUID
    owner_id: uuid.UUID
    owner_email: str
    owner_password: str
    settings: Settings
    model_client: httpx.AsyncClient
    handler: EmbeddingHandler
    embedding_transport: BarrierEmbeddingTransport
    endpoint_id: uuid.UUID


@asynccontextmanager
async def _harness(tmp_path: Path) -> AsyncIterator[Harness]:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("atomic-embedding-cutover-test-secret"),
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            await app.state.external_http.aclose()
            handler = EmbeddingHandler()
            embedding_transport = BarrierEmbeddingTransport(handler)
            model_client = httpx.AsyncClient(transport=embedding_transport)
            app.state.external_http = model_client
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                owner_email = "embedding-cutover@example.test"
                owner_password = "a long atomic embedding cutover password"
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": owner_email,
                        "password": owner_password,
                        "workspace_name": "Atomic embedding workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                csrf = bootstrap.json()["csrf_token"]
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
                owner_id = uuid.UUID(bootstrap.json()["account"]["id"])
                provider = await client.post(
                    "/api/v1/providers",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "id": str(uuid.uuid7()),
                        "provider_type": "openai_compatible",
                        "display_name": "Atomic mock embeddings",
                        "base_url": "https://embedding.test/v1",
                        "auth_strategy": "none",
                    },
                )
                assert provider.status_code == 201, provider.text
                tested_provider = await client.post(
                    f"/api/v1/providers/{provider.json()['id']}/test",
                    headers={"X-CSRF-Token": csrf},
                )
                assert tested_provider.status_code == 200, tested_provider.text
                assert tested_provider.json()["success"]
                endpoint = await client.post(
                    "/api/v1/models",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "id": str(uuid.uuid7()),
                        "connection_id": provider.json()["id"],
                        "provider_model_id": "mock-atomic-text",
                        "display_alias": "Mock atomic text embeddings",
                        "revision": 1,
                        "api_dialect": "openai_embeddings",
                        "capabilities": [{"key": "embedding.text", "value": True}],
                    },
                )
                assert endpoint.status_code == 201, endpoint.text
                endpoint_id = uuid.UUID(endpoint.json()["id"])
                tested_endpoint = await client.post(
                    f"/api/v1/models/{endpoint_id}/test",
                    headers={"X-CSRF-Token": csrf},
                )
                assert tested_endpoint.status_code == 200, tested_endpoint.text
                assert tested_endpoint.json()["success"]
                activated_endpoint = await client.post(
                    f"/api/v1/models/{endpoint_id}/activate",
                    headers={"X-CSRF-Token": csrf},
                )
                assert activated_endpoint.status_code == 200, activated_endpoint.text
                yield Harness(
                    app=app,
                    client=client,
                    csrf=csrf,
                    workspace_id=workspace_id,
                    owner_id=owner_id,
                    owner_email=owner_email,
                    owner_password=owner_password,
                    settings=settings,
                    model_client=model_client,
                    handler=handler,
                    embedding_transport=embedding_transport,
                    endpoint_id=endpoint_id,
                )
    finally:
        await _truncate()


async def _create_node(harness: Harness, name: str) -> dict[str, object]:
    response = await harness.client.post(
        "/api/v1/nodes",
        headers={"X-CSRF-Token": harness.csrf},
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": "item",
            "provisional_name": name,
        },
    )
    assert response.status_code == 201, response.text
    return cast(dict[str, object], response.json())


async def _create_tested_revision(harness: Harness, revision_number: int) -> uuid.UUID:
    response = await harness.client.post(
        "/api/v1/embedding-models",
        headers={"X-CSRF-Token": harness.csrf},
        json={
            "id": str(uuid.uuid7()),
            "stable_key": "atomic-catalogue-search",
            "revision": revision_number,
            "endpoint_id": str(harness.endpoint_id),
            "modality": "text",
            "dimensions": 3,
            "normalized": True,
            "distance_metric": "cosine",
        },
    )
    assert response.status_code == 201, response.text
    revision_id = uuid.UUID(response.json()["id"])
    tested = await harness.client.post(
        f"/api/v1/embedding-models/{revision_id}/test",
        headers={"X-CSRF-Token": harness.csrf},
    )
    assert tested.status_code == 200, tested.text
    assert tested.json()["success"]
    return revision_id


async def _activate(harness: Harness, revision_id: uuid.UUID) -> dict[str, object]:
    response = await harness.client.post(
        f"/api/v1/embedding-models/{revision_id}/activate",
        headers={"X-CSRF-Token": harness.csrf},
    )
    assert response.status_code == 200, response.text
    return cast(dict[str, object], response.json())


async def _build_events(harness: Harness, build_id: uuid.UUID) -> list[OutboxEvent]:
    async with harness.app.state.session_factory() as session:
        events = list(
            (
                await session.scalars(
                    select(OutboxEvent)
                    .where(OutboxEvent.topic == "embedding.index")
                    .order_by(OutboxEvent.created_at, OutboxEvent.id)
                )
            ).all()
        )
        return [
            event for event in events if event.payload.get("projection_build_id") == str(build_id)
        ]


async def _process_event(harness: Harness, event_id: uuid.UUID) -> None:
    async with harness.app.state.session_factory() as session:
        event = await session.get(OutboxEvent, event_id)
        assert event is not None
        await _handle_event(
            session,
            event,
            client=harness.model_client,
            runtime_settings=harness.settings,
        )
        await session.commit()


async def _revision_and_build(
    harness: Harness,
    *,
    revision_id: uuid.UUID,
    build_id: uuid.UUID,
) -> tuple[EmbeddingModelRevision, EmbeddingProjectionBuild]:
    async with harness.app.state.session_factory() as session:
        revision = await session.get(EmbeddingModelRevision, revision_id)
        build = await session.get(EmbeddingProjectionBuild, build_id)
        assert revision is not None and build is not None
        session.expunge(revision)
        session.expunge(build)
        return revision, build


@pytest.mark.asyncio
async def test_embedding_revision_conflicts_roll_back_and_allow_recovery(
    tmp_path: Path,
) -> None:
    async with _harness(tmp_path) as harness:
        revision_id = uuid.uuid7()
        payload: dict[str, object] = {
            "id": str(revision_id),
            "stable_key": "conflict-cutover-model",
            "revision": 1,
            "endpoint_id": str(harness.endpoint_id),
            "modality": "text",
            "dimensions": 3,
            "normalized": True,
            "distance_metric": "cosine",
        }
        headers = {"X-CSRF-Token": harness.csrf}
        created = await harness.client.post(
            "/api/v1/embedding-models", headers=headers, json=payload
        )
        assert created.status_code == 201, created.text

        exact_replay = await harness.client.post(
            "/api/v1/embedding-models", headers=headers, json=payload
        )
        assert exact_replay.status_code == 409, exact_replay.text
        assert exact_replay.json()["detail"] == "That embedding model revision already exists"

        same_id_different_key = await harness.client.post(
            "/api/v1/embedding-models",
            headers=headers,
            json={**payload, "stable_key": "different-conflict-model"},
        )
        assert same_id_different_key.status_code == 409, same_id_different_key.text
        assert (
            same_id_different_key.json()["detail"] == "That embedding model revision already exists"
        )

        same_id_next_revision = await harness.client.post(
            "/api/v1/embedding-models",
            headers=headers,
            json={**payload, "revision": 2},
        )
        assert same_id_next_revision.status_code == 409, same_id_next_revision.text
        assert (
            same_id_next_revision.json()["detail"] == "That embedding model revision already exists"
        )

        same_key_revision = await harness.client.post(
            "/api/v1/embedding-models",
            headers=headers,
            json={**payload, "id": str(uuid.uuid7())},
        )
        assert same_key_revision.status_code == 409, same_key_revision.text
        assert same_key_revision.json()["detail"] == "That embedding model revision already exists"

        async with harness.app.state.session_factory() as session:
            revisions = list(
                (
                    await session.scalars(
                        select(EmbeddingModelRevision).where(
                            EmbeddingModelRevision.workspace_id == harness.workspace_id
                        )
                    )
                ).all()
            )
            assert len(revisions) == 1
            original = revisions[0]
            assert original.id == revision_id
            assert original.stable_key == payload["stable_key"]
            assert original.revision == 1
            assert original.endpoint_id == harness.endpoint_id
            assert original.model_identifier == "mock-atomic-text"
            assert original.modality == "text"
            assert original.dimensions == 3
            created_audits = list(
                (
                    await session.scalars(
                        select(AuditEvent).where(
                            AuditEvent.workspace_id == harness.workspace_id,
                            AuditEvent.action == "embedding_model.created",
                        )
                    )
                ).all()
            )
            assert len(created_audits) == 1
            assert created_audits[0].subject_id == revision_id

        recovered = await harness.client.post(
            "/api/v1/embedding-models",
            headers=headers,
            json={**payload, "id": str(uuid.uuid7()), "stable_key": "recovered-cutover-model"},
        )
        assert recovered.status_code == 201, recovered.text
        async with harness.app.state.session_factory() as session:
            assert (
                await session.scalar(
                    select(func.count(EmbeddingModelRevision.id)).where(
                        EmbeddingModelRevision.workspace_id == harness.workspace_id
                    )
                )
            ) == 2
            assert (
                await session.scalar(
                    select(func.count(AuditEvent.id)).where(
                        AuditEvent.workspace_id == harness.workspace_id,
                        AuditEvent.action == "embedding_model.created",
                    )
                )
            ) == 2


@pytest.mark.asyncio
async def test_concurrent_embedding_revision_conflict_creates_one_row_and_audit(
    tmp_path: Path,
) -> None:
    async with _harness(tmp_path) as harness:
        headers = {"X-CSRF-Token": harness.csrf}
        payload = {
            "stable_key": "concurrent-cutover-model",
            "revision": 1,
            "endpoint_id": str(harness.endpoint_id),
            "modality": "text",
            "dimensions": 3,
            "normalized": True,
            "distance_metric": "cosine",
        }
        responses = await asyncio.gather(
            *(
                harness.client.post(
                    "/api/v1/embedding-models",
                    headers=headers,
                    json={**payload, "id": str(uuid.uuid7())},
                )
                for _ in range(2)
            )
        )
        assert sorted(response.status_code for response in responses) == [201, 409]
        conflict = next(response for response in responses if response.status_code == 409)
        assert conflict.json()["detail"] == "That embedding model revision already exists"
        created = next(response for response in responses if response.status_code == 201)
        created_id = uuid.UUID(created.json()["id"])

        async with harness.app.state.session_factory() as session:
            revisions = list(
                (
                    await session.scalars(
                        select(EmbeddingModelRevision).where(
                            EmbeddingModelRevision.workspace_id == harness.workspace_id,
                            EmbeddingModelRevision.stable_key == payload["stable_key"],
                            EmbeddingModelRevision.revision == payload["revision"],
                        )
                    )
                ).all()
            )
            assert len(revisions) == 1
            assert revisions[0].id == created_id
            created_audits = list(
                (
                    await session.scalars(
                        select(AuditEvent).where(
                            AuditEvent.workspace_id == harness.workspace_id,
                            AuditEvent.action == "embedding_model.created",
                        )
                    )
                ).all()
            )
            assert len(created_audits) == 1
            assert created_audits[0].subject_id == created_id


@pytest.mark.asyncio
async def test_zero_document_activation_cuts_over_without_queueing(
    tmp_path: Path,
) -> None:
    async with _harness(tmp_path) as harness:
        revision_id = await _create_tested_revision(harness, 1)
        activated = await _activate(harness, revision_id)
        assert activated["lifecycle_state"] == "active"
        assert activated["build_status"] == "serving"
        assert activated["active_generation"] == activated["build_generation"]
        assert (activated["expected_nodes"], activated["completed_nodes"]) == (0, 0)
        assert await _build_events(harness, uuid.UUID(str(activated["build_id"]))) == []

        activation_replay = await _activate(harness, revision_id)
        assert activation_replay["build_id"] == activated["build_id"]
        assert activation_replay["build_generation"] == activated["build_generation"]
        assert activation_replay["active_generation"] == activated["active_generation"]

        previous_generation = int(activated["active_generation"])
        for _ in range(2):
            rebuilt = await harness.client.post(
                f"/api/v1/embedding-models/{revision_id}/rebuild",
                headers={"X-CSRF-Token": harness.csrf},
            )
            assert rebuilt.status_code == 200, rebuilt.text
            rebuild = rebuilt.json()
            assert rebuild["generation"] > previous_generation
            assert rebuild["status"] == "serving"
            assert rebuild["expected_nodes"] == 0
            assert await _build_events(harness, uuid.UUID(rebuild["build_id"])) == []
            previous_generation = rebuild["generation"]


@pytest.mark.asyncio
async def test_initial_activation_serves_only_after_every_target_succeeds(
    tmp_path: Path,
) -> None:
    async with _harness(tmp_path) as harness:
        await _create_node(harness, "First atomic node")
        await _create_node(harness, "Second atomic node")
        revision_id = await _create_tested_revision(harness, 1)

        activated = await _activate(harness, revision_id)
        build_id = uuid.UUID(str(activated["build_id"]))
        assert activated["lifecycle_state"] == "building"
        assert activated["active_generation"] is None
        assert activated["expected_nodes"] == 2
        events = await _build_events(harness, build_id)
        assert len(events) == 2

        activation_replay = await _activate(harness, revision_id)
        assert activation_replay["build_id"] == activated["build_id"]
        assert activation_replay["build_generation"] == activated["build_generation"]
        assert [event.id for event in await _build_events(harness, build_id)] == [
            event.id for event in events
        ]

        await _process_event(harness, events[0].id)
        revision, build = await _revision_and_build(
            harness, revision_id=revision_id, build_id=build_id
        )
        assert revision.active_generation is None
        assert build.status == "building"
        assert (build.expected_nodes, build.completed_nodes, build.failed_nodes) == (2, 1, 0)

        await _process_event(harness, events[1].id)
        revision, build = await _revision_and_build(
            harness, revision_id=revision_id, build_id=build_id
        )
        assert revision.active_generation == build.generation
        assert build.status == "serving"
        assert (build.expected_nodes, build.completed_nodes, build.failed_nodes) == (2, 2, 0)
        async with harness.app.state.session_factory() as session:
            cutover_audit = await session.scalar(
                select(AuditEvent).where(
                    AuditEvent.action == "embedding_model.activated",
                    AuditEvent.subject_id == revision_id,
                )
            )
            assert cutover_audit is not None
            assert cutover_audit.actor_account_id is None
            assert cutover_audit.detail["build_id"] == str(build_id)


@pytest.mark.asyncio
async def test_replacement_keeps_old_revision_live_until_atomic_cutover(
    tmp_path: Path,
) -> None:
    async with _harness(tmp_path) as harness:
        await _create_node(harness, "First replacement node")
        await _create_node(harness, "Second replacement node")
        old_revision_id = await _create_tested_revision(harness, 1)
        old_activation = await _activate(harness, old_revision_id)
        for event in await _build_events(harness, uuid.UUID(str(old_activation["build_id"]))):
            await _process_event(harness, event.id)

        new_revision_id = await _create_tested_revision(harness, 2)
        new_activation = await _activate(harness, new_revision_id)
        new_build_id = uuid.UUID(str(new_activation["build_id"]))
        events = await _build_events(harness, new_build_id)
        await _process_event(harness, events[0].id)
        async with harness.app.state.session_factory() as session:
            old_revision = await session.get(EmbeddingModelRevision, old_revision_id)
            new_revision = await session.get(EmbeddingModelRevision, new_revision_id)
            assert old_revision is not None and new_revision is not None
            assert old_revision.active_generation is not None
            assert old_revision.retired_at is None
            assert new_revision.active_generation is None

        await _process_event(harness, events[1].id)
        async with harness.app.state.session_factory() as session:
            old_revision = await session.get(EmbeddingModelRevision, old_revision_id)
            new_revision = await session.get(EmbeddingModelRevision, new_revision_id)
            new_build = await session.get(EmbeddingProjectionBuild, new_build_id)
            assert old_revision is not None and new_revision is not None and new_build is not None
            assert old_revision.retired_at is not None
            assert new_revision.active_generation == new_build.generation
            assert new_build.status == "serving"


@pytest.mark.asyncio
async def test_same_revision_rebuild_uses_new_shadow_generation(
    tmp_path: Path,
) -> None:
    async with _harness(tmp_path) as harness:
        await _create_node(harness, "First rebuild node")
        await _create_node(harness, "Second rebuild node")
        revision_id = await _create_tested_revision(harness, 1)
        activation = await _activate(harness, revision_id)
        activation_build_id = uuid.UUID(str(activation["build_id"]))
        for event in await _build_events(harness, activation_build_id):
            await _process_event(harness, event.id)
        old_generation = int(activation["build_generation"])

        response = await harness.client.post(
            f"/api/v1/embedding-models/{revision_id}/rebuild",
            headers={"X-CSRF-Token": harness.csrf},
        )
        assert response.status_code == 200, response.text
        rebuild = response.json()
        build_id = uuid.UUID(rebuild["build_id"])
        assert rebuild["generation"] > old_generation
        events = await _build_events(harness, build_id)
        rebuild_replay = await harness.client.post(
            f"/api/v1/embedding-models/{revision_id}/rebuild",
            headers={"X-CSRF-Token": harness.csrf},
        )
        assert rebuild_replay.status_code == 200, rebuild_replay.text
        assert rebuild_replay.json()["build_id"] == rebuild["build_id"]
        assert rebuild_replay.json()["generation"] == rebuild["generation"]
        assert [event.id for event in await _build_events(harness, build_id)] == [
            event.id for event in events
        ]
        await _process_event(harness, events[0].id)
        async with harness.app.state.session_factory() as session:
            revision = await session.get(EmbeddingModelRevision, revision_id)
            assert revision is not None and revision.active_generation == old_generation
            assert (
                await session.scalar(
                    select(func.count(Embedding.id)).where(
                        Embedding.model_revision_id == revision_id,
                        Embedding.index_generation == old_generation,
                        Embedding.is_active.is_(True),
                    )
                )
            ) == 2

        await _process_event(harness, events[1].id)
        revision, build = await _revision_and_build(
            harness, revision_id=revision_id, build_id=build_id
        )
        assert revision.active_generation == build.generation
        assert build.status == "serving"
        async with harness.app.state.session_factory() as session:
            gc_event = await session.scalar(
                select(OutboxEvent).where(
                    OutboxEvent.topic == "embedding.gc",
                    OutboxEvent.aggregate_id == activation_build_id,
                )
            )
            assert gc_event is not None
            assert gc_event.available_at > gc_event.created_at
            gc_event_id = gc_event.id
            old_build = await session.get(EmbeddingProjectionBuild, activation_build_id)
            assert old_build is not None
            old_build.completed_at = datetime.now(UTC) - timedelta(hours=25)
            await session.commit()
        await _process_event(harness, gc_event_id)
        async with harness.app.state.session_factory() as session:
            old_build = await session.get(EmbeddingProjectionBuild, activation_build_id)
            assert old_build is not None and old_build.purged_at is not None
            assert (
                await session.scalar(
                    select(func.count(Embedding.id)).where(
                        Embedding.model_revision_id == revision_id,
                        Embedding.index_generation == old_generation,
                    )
                )
            ) == 0
            assert (
                await session.scalar(
                    select(func.count(Embedding.id)).where(
                        Embedding.model_revision_id == revision_id,
                        Embedding.index_generation == build.generation,
                    )
                )
            ) == 2
            assert (
                await session.scalar(
                    select(func.count(EmbeddingProjectionBuildNode.id)).where(
                        EmbeddingProjectionBuildNode.build_id == activation_build_id
                    )
                )
            ) == 0


@pytest.mark.asyncio
async def test_gc_delivery_defers_until_build_is_terminal_inactive_and_mature(
    tmp_path: Path,
) -> None:
    async with _harness(tmp_path) as harness:
        await _create_node(harness, "Deferred GC node")
        revision_id = await _create_tested_revision(harness, 1)
        activation = await _activate(harness, revision_id)
        build_id = uuid.UUID(str(activation["build_id"]))
        gc_event_id = uuid.uuid7()
        async with harness.app.state.session_factory() as session:
            session.add(
                OutboxEvent(
                    id=gc_event_id,
                    workspace_id=harness.workspace_id,
                    event_key=f"embedding-gc:{build_id}",
                    topic="embedding.gc",
                    aggregate_type="embedding_projection_build",
                    aggregate_id=build_id,
                    payload={"projection_build_id": str(build_id)},
                    state="pending",
                    priority=200,
                    available_at=datetime.now(UTC),
                )
            )
            await session.commit()

        async def publish_gc_attempt() -> uuid.UUID:
            now = datetime.now(UTC)
            attempt_id = uuid.uuid7()
            async with harness.app.state.session_factory() as session:
                event = await session.get(OutboxEvent, gc_event_id, with_for_update=True)
                assert event is not None and event.state == "pending"
                event.state = "published"
                event.attempts += 1
                event.published_at = now
                attempt = OutboxDeliveryAttempt(
                    id=attempt_id,
                    workspace_id=harness.workspace_id,
                    outbox_event_id=event.id,
                    retry_generation=event.retry_generation,
                    attempt_number=event.attempts,
                    state="published",
                    claimed_at=now,
                    published_at=now,
                )
                session.add(attempt)
                event.current_delivery_attempt_id = attempt.id
                await session.commit()
            return attempt_id

        async def deliver_gc() -> tuple[OutboxEvent, OutboxDeliveryAttempt]:
            attempt_id = await publish_gc_attempt()
            await execute_outbox_delivery(
                harness.app.state.session_factory,
                event_id=gc_event_id,
                attempt_id=attempt_id,
                client=harness.model_client,
                runtime_settings=harness.settings,
            )
            async with harness.app.state.session_factory() as session:
                event = await session.get(OutboxEvent, gc_event_id)
                attempt = await session.get(OutboxDeliveryAttempt, attempt_id)
                assert event is not None and attempt is not None
                session.expunge(event)
                session.expunge(attempt)
                return event, attempt

        # A stray event cannot disappear while its projection is still building.
        first_deferred, first_attempt = await deliver_gc()
        assert first_deferred.state == "pending"
        assert first_deferred.available_at > datetime.now(UTC) + timedelta(hours=23)
        assert first_deferred.attempts == 0
        assert first_deferred.retry_generation == 1
        assert first_deferred.current_delivery_attempt_id is None
        assert first_attempt.state == "succeeded"

        index_event = (await _build_events(harness, build_id))[0]
        await _process_event(harness, index_event.id)
        revision, build = await _revision_and_build(
            harness, revision_id=revision_id, build_id=build_id
        )
        assert revision.active_generation == build.generation
        assert build.status == "serving"

        # An active serving generation is likewise deferred without consuming retries.
        active_deferred, active_attempt = await deliver_gc()
        assert active_deferred.state == "pending"
        assert active_deferred.attempts == 0
        assert active_deferred.retry_generation == 2
        assert active_attempt.state == "succeeded"

        retired_at = datetime.now(UTC)
        async with harness.app.state.session_factory() as session:
            current_revision = await session.get(EmbeddingModelRevision, revision_id)
            current_build = await session.get(EmbeddingProjectionBuild, build_id)
            assert current_revision is not None and current_build is not None
            current_revision.active_generation = None
            current_revision.retired_at = retired_at
            current_build.status = "retired"
            current_build.completed_at = retired_at
            await session.commit()

        # A terminal projection still gets its full retention interval.
        early_deferred, early_attempt = await deliver_gc()
        assert early_deferred.state == "pending"
        assert early_deferred.attempts == 0
        assert early_deferred.retry_generation == 3
        assert early_attempt.state == "succeeded"
        assert (
            abs((early_deferred.available_at - (retired_at + timedelta(hours=24))).total_seconds())
            < 1
        )

        async with harness.app.state.session_factory() as session:
            current_build = await session.get(EmbeddingProjectionBuild, build_id)
            assert current_build is not None
            current_build.completed_at = datetime.now(UTC) - timedelta(hours=25)
            await session.commit()

        final_attempt_id = await publish_gc_attempt()
        await execute_outbox_delivery(
            harness.app.state.session_factory,
            event_id=gc_event_id,
            attempt_id=final_attempt_id,
            client=harness.model_client,
            runtime_settings=harness.settings,
        )
        async with harness.app.state.session_factory() as session:
            completed_event = await session.get(OutboxEvent, gc_event_id)
            completed_attempt = await session.get(OutboxDeliveryAttempt, final_attempt_id)
            completed_build = await session.get(EmbeddingProjectionBuild, build_id)
            assert completed_event is not None and completed_attempt is not None
            assert completed_build is not None
            assert completed_event.state == "completed"
            assert completed_attempt.state == "succeeded"
            assert completed_build.purged_at is not None

        # A duplicate broker delivery of the succeeded attempt remains a no-op.
        await execute_outbox_delivery(
            harness.app.state.session_factory,
            event_id=gc_event_id,
            attempt_id=final_attempt_id,
            client=harness.model_client,
            runtime_settings=harness.settings,
        )
        async with harness.app.state.session_factory() as session:
            duplicate_event = await session.get(OutboxEvent, gc_event_id)
            duplicate_build = await session.get(EmbeddingProjectionBuild, build_id)
            assert duplicate_event is not None and duplicate_event.state == "completed"
            assert duplicate_build is not None and duplicate_build.purged_at is not None


@pytest.mark.asyncio
async def test_terminal_provider_failure_blocks_cutover_and_preserves_old_serving_revision(
    tmp_path: Path,
) -> None:
    async with _harness(tmp_path) as harness:
        await _create_node(harness, "Provider failure node")
        old_revision_id = await _create_tested_revision(harness, 1)
        old_activation = await _activate(harness, old_revision_id)
        for event in await _build_events(harness, uuid.UUID(str(old_activation["build_id"]))):
            await _process_event(harness, event.id)

        new_revision_id = await _create_tested_revision(harness, 2)
        new_activation = await _activate(harness, new_revision_id)
        new_build_id = uuid.UUID(str(new_activation["build_id"]))
        event = (await _build_events(harness, new_build_id))[0]
        async with harness.app.state.session_factory() as session:
            current = await session.get(OutboxEvent, event.id, with_for_update=True)
            assert current is not None
            current.state = "published"
            current.attempts = MAX_ATTEMPTS
            await session.commit()
        harness.handler.fail_documents = True

        with pytest.raises(OutboxDeliveryError):
            await execute_outbox_delivery(
                harness.app.state.session_factory,
                event_id=event.id,
                attempt_id=None,
                client=harness.model_client,
                runtime_settings=harness.settings,
            )

        async with harness.app.state.session_factory() as session:
            old_revision = await session.get(EmbeddingModelRevision, old_revision_id)
            new_revision = await session.get(EmbeddingModelRevision, new_revision_id)
            build = await session.get(EmbeddingProjectionBuild, new_build_id)
            failed_event = await session.get(OutboxEvent, event.id)
            assert old_revision is not None and new_revision is not None
            assert build is not None and failed_event is not None
            assert old_revision.active_generation is not None
            assert old_revision.retired_at is None
            assert new_revision.active_generation is None
            assert build.status == "failed"
            assert (build.expected_nodes, build.completed_nodes, build.failed_nodes) == (1, 0, 1)
            assert failed_event.state == "dead_letter"

        jobs = await harness.client.get("/api/v1/jobs?limit=100")
        assert jobs.status_code == 200, jobs.text
        failed_job = next(job for job in jobs.json()["jobs"] if job["id"] == str(event.id))
        assert failed_job["retryable"] is False
        assert "fresh embedding activation or rebuild" in failed_job["retry_guidance"]

        replay = await harness.client.post(
            f"/api/v1/jobs/{event.id}/retry",
            headers={
                "X-CSRF-Token": harness.csrf,
                "Idempotency-Key": str(uuid.uuid7()),
            },
        )
        assert replay.status_code == 409, replay.text
        assert "fresh generation" in replay.json()["detail"]
        harness.handler.fail_documents = False
        restarted = await _activate(harness, new_revision_id)
        assert restarted["lifecycle_state"] == "building"
        assert restarted["build_status"] == "building"
        assert restarted["build_id"] != str(new_build_id)
        assert int(restarted["build_generation"]) > int(new_activation["build_generation"])


@pytest.mark.asyncio
async def test_concurrent_node_update_retargets_shadow_and_requires_catch_up(
    tmp_path: Path,
) -> None:
    async with _harness(tmp_path) as harness:
        node = await _create_node(harness, "Before concurrent update")
        node_id = uuid.UUID(str(node["id"]))
        revision_id = await _create_tested_revision(harness, 1)
        activation = await _activate(harness, revision_id)
        for event in await _build_events(harness, uuid.UUID(str(activation["build_id"]))):
            await _process_event(harness, event.id)
        old_generation = int(activation["build_generation"])

        rebuild_response = await harness.client.post(
            f"/api/v1/embedding-models/{revision_id}/rebuild",
            headers={"X-CSRF-Token": harness.csrf},
        )
        assert rebuild_response.status_code == 200, rebuild_response.text
        rebuild = rebuild_response.json()
        build_id = uuid.UUID(rebuild["build_id"])
        original_event = (await _build_events(harness, build_id))[0]

        harness.embedding_transport.pause_documents = True
        original_delivery = asyncio.create_task(_process_event(harness, original_event.id))
        await asyncio.wait_for(harness.embedding_transport.document_started.wait(), timeout=5)
        updated = await harness.client.patch(
            f"/api/v1/nodes/{node_id}",
            headers={"X-CSRF-Token": harness.csrf},
            json={
                "operation_id": str(uuid.uuid7()),
                "expected_version": 1,
                "provisional_name": "After concurrent update",
                "description": "Concurrent update must reach the shadow generation",
            },
        )
        assert updated.status_code == 200, updated.text
        harness.embedding_transport.release_document.set()
        await original_delivery
        harness.embedding_transport.pause_documents = False
        events = await _build_events(harness, build_id)
        catch_up_event = next(
            event for event in events if int(event.payload["source_version"]) == 2
        )

        revision, build = await _revision_and_build(
            harness, revision_id=revision_id, build_id=build_id
        )
        assert revision.active_generation == old_generation
        assert build.status == "building"
        assert build.completed_nodes == 0

        await _process_event(harness, catch_up_event.id)
        async with harness.app.state.session_factory() as session:
            revision = await session.get(EmbeddingModelRevision, revision_id)
            build = await session.get(EmbeddingProjectionBuild, build_id)
            target = await session.scalar(
                select(EmbeddingProjectionBuildNode).where(
                    EmbeddingProjectionBuildNode.build_id == build_id,
                    EmbeddingProjectionBuildNode.node_id == node_id,
                )
            )
            document = await session.scalar(
                select(CatalogueDocument).where(CatalogueDocument.node_id == node_id)
            )
            embedding = await session.scalar(
                select(Embedding).where(
                    Embedding.model_revision_id == revision_id,
                    Embedding.index_generation == rebuild["generation"],
                    Embedding.node_id == node_id,
                )
            )
            assert revision is not None and build is not None and target is not None
            assert document is not None and embedding is not None
            assert revision.active_generation == rebuild["generation"]
            assert build.status == "serving"
            assert target.source_version == 2 and target.status == "completed"
            expected_checksum = hashlib.sha256(render_catalogue_text(document).encode()).hexdigest()
            assert embedding.source_checksum == expected_checksum


@pytest.mark.asyncio
async def test_projection_rows_cannot_cross_workspace_relationships(tmp_path: Path) -> None:
    async with _harness(tmp_path) as harness:
        node = await _create_node(harness, "Workspace-coherent embedding node")
        node_id = uuid.UUID(str(node["id"]))
        revision_id = await _create_tested_revision(harness, 1)
        activation = await _activate(harness, revision_id)
        build_id = uuid.UUID(str(activation["build_id"]))

        async with harness.app.state.session_factory() as session:
            workspace = await session.get(Workspace, harness.workspace_id)
            assert workspace is not None
            other_workspace = Workspace(
                id=uuid.uuid7(),
                owner_account_id=workspace.owner_account_id,
                name="Other embedding workspace",
                slug=f"other-embedding-{uuid.uuid4().hex}",
            )
            session.add(other_workspace)
            await session.commit()
            other_workspace_id = other_workspace.id

        async with harness.app.state.session_factory() as session:
            session.add(
                EmbeddingProjectionBuild(
                    id=uuid.uuid7(),
                    workspace_id=other_workspace_id,
                    model_revision_id=revision_id,
                    generation=99,
                    operation="activate",
                    status="building",
                    expected_nodes=0,
                    completed_nodes=0,
                    failed_nodes=0,
                    progress_known=True,
                )
            )
            with pytest.raises(IntegrityError):
                await session.commit()

        async with harness.app.state.session_factory() as session:
            session.add(
                EmbeddingProjectionBuildNode(
                    id=uuid.uuid7(),
                    workspace_id=other_workspace_id,
                    build_id=build_id,
                    node_id=node_id,
                    source_version=1,
                    status="pending",
                )
            )
            with pytest.raises(IntegrityError):
                await session.commit()

        async with harness.app.state.session_factory() as session:
            session.add(
                Embedding(
                    id=uuid.uuid7(),
                    workspace_id=other_workspace_id,
                    model_revision_id=revision_id,
                    node_id=node_id,
                    source_checksum="0" * 64,
                    vector=[1.0, 0.0, 0.0],
                    index_generation=int(activation["build_generation"]),
                    is_active=True,
                )
            )
            with pytest.raises(IntegrityError):
                await session.commit()


@pytest.mark.asyncio
async def test_restored_embedding_revision_is_inactive_and_rebuilds_before_serving(
    tmp_path: Path,
) -> None:
    async with _harness(tmp_path) as harness:
        await _create_node(harness, "Restored embedding target")
        revision_id = await _create_tested_revision(harness, 1)
        activation = await _activate(harness, revision_id)
        old_build_id = uuid.UUID(str(activation["build_id"]))
        for event in await _build_events(harness, old_build_id):
            await _process_event(harness, event.id)
        old_generation = int(activation["build_generation"])
        async with harness.app.state.session_factory() as session:
            revision = await session.get(EmbeddingModelRevision, revision_id)
            assert revision is not None
            assert revision.active_generation == old_generation
            old_embeddings = int(
                await session.scalar(
                    select(func.count(Embedding.id)).where(
                        Embedding.workspace_id == harness.workspace_id,
                        Embedding.model_revision_id == revision_id,
                        Embedding.index_generation == old_generation,
                    )
                )
                or 0
            )
            assert old_embeddings > 0

        retired = await harness.client.post(
            f"/api/v1/embedding-models/{revision_id}/retire",
            headers={"X-CSRF-Token": harness.csrf},
        )
        assert retired.status_code == 200, retired.text
        assert retired.json()["lifecycle_state"] == "retired"
        assert retired.json()["active_generation"] is None

        restored = await harness.client.post(
            f"/api/v1/embedding-models/{revision_id}/restore",
            headers={"X-CSRF-Token": harness.csrf},
        )
        assert restored.status_code == 200, restored.text
        restored_body = restored.json()
        assert restored_body["retired_at"] is None
        assert restored_body["active_generation"] is None
        assert restored_body["activated_at"] is None
        assert restored_body["lifecycle_state"] == "tested"
        assert restored_body["indexed_nodes"] == 0
        assert restored_body["indexed_media"] == 0
        unavailable = await harness.client.get(
            "/api/v1/catalogue",
            params={"q": "Restored embedding target", "search_mode": "semantic"},
        )
        assert unavailable.status_code == 200, unavailable.text
        assert unavailable.json()["semantic_state"] == "unavailable"
        assert (
            await harness.client.post(
                f"/api/v1/embedding-models/{revision_id}/restore",
                headers={"X-CSRF-Token": harness.csrf},
            )
        ).status_code == 409

        reactivated = await harness.client.post(
            f"/api/v1/embedding-models/{revision_id}/activate",
            headers={"X-CSRF-Token": harness.csrf},
        )
        assert reactivated.status_code == 200, reactivated.text
        reactivated_body = reactivated.json()
        assert reactivated_body["lifecycle_state"] == "building"
        assert reactivated_body["active_generation"] is None
        assert reactivated_body["build_generation"] > old_generation
        assert reactivated_body["build_id"] != str(old_build_id)
        still_unavailable = await harness.client.get(
            "/api/v1/catalogue",
            params={"q": "Restored embedding target", "search_mode": "semantic"},
        )
        assert still_unavailable.status_code == 200, still_unavailable.text
        assert still_unavailable.json()["semantic_state"] == "unavailable"

        new_build_id = uuid.UUID(str(reactivated_body["build_id"]))
        for event in await _build_events(harness, new_build_id):
            await _process_event(harness, event.id)
        async with harness.app.state.session_factory() as session:
            revision = await session.get(EmbeddingModelRevision, revision_id)
            assert revision is not None
            assert revision.active_generation == reactivated_body["build_generation"]
            assert revision.retired_at is None
            old_rows = int(
                await session.scalar(
                    select(func.count(Embedding.id)).where(
                        Embedding.workspace_id == harness.workspace_id,
                        Embedding.model_revision_id == revision_id,
                        Embedding.index_generation == old_generation,
                    )
                )
                or 0
            )
            assert old_rows == old_embeddings
            new_rows = int(
                await session.scalar(
                    select(func.count(Embedding.id)).where(
                        Embedding.workspace_id == harness.workspace_id,
                        Embedding.model_revision_id == revision_id,
                        Embedding.index_generation == reactivated_body["build_generation"],
                    )
                )
                or 0
            )
            assert new_rows > 0


@pytest.mark.asyncio
async def test_embedding_restore_role_and_workspace_isolation(tmp_path: Path) -> None:
    async with _harness(tmp_path) as harness:
        revision_id = await _create_tested_revision(harness, 1)
        retired = await harness.client.post(
            f"/api/v1/embedding-models/{revision_id}/retire",
            headers={"X-CSRF-Token": harness.csrf},
        )
        assert retired.status_code == 200, retired.text
        member_workspace = Workspace(
            id=uuid.uuid7(),
            owner_account_id=harness.owner_id,
            name="Embedding restore member",
            slug="embedding-restore-member",
        )
        other_workspace = Workspace(
            id=uuid.uuid7(),
            owner_account_id=harness.owner_id,
            name="Embedding restore other",
            slug="embedding-restore-other",
        )
        async with harness.app.state.session_factory() as session:
            session.add(member_workspace)
            session.add(other_workspace)
            await session.flush()
            session.add(
                WorkspaceMember(
                    id=uuid.uuid7(),
                    workspace_id=member_workspace.id,
                    account_id=harness.owner_id,
                    role="member",
                )
            )
            session.add(
                WorkspaceMember(
                    id=uuid.uuid7(),
                    workspace_id=other_workspace.id,
                    account_id=harness.owner_id,
                    role="owner",
                )
            )
            await session.commit()
        transport = httpx.ASGITransport(app=harness.app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as member:
            login = await member.post(
                "/api/v1/auth/login",
                json={
                    "email": harness.owner_email,
                    "password": harness.owner_password,
                    "workspace_slug": member_workspace.slug,
                },
            )
            assert login.status_code == 200, login.text
            response = await member.post(
                f"/api/v1/embedding-models/{revision_id}/restore",
                headers={"X-CSRF-Token": login.json()["csrf_token"]},
            )
            assert response.status_code == 403, response.text
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as other:
            login = await other.post(
                "/api/v1/auth/login",
                json={
                    "email": harness.owner_email,
                    "password": harness.owner_password,
                    "workspace_slug": other_workspace.slug,
                },
            )
            assert login.status_code == 200, login.text
            response = await other.post(
                f"/api/v1/embedding-models/{revision_id}/restore",
                headers={"X-CSRF-Token": login.json()["csrf_token"]},
            )
            assert response.status_code == 404, response.text
            listed = await other.get("/api/v1/embedding-models")
            assert listed.status_code == 200, listed.text
            assert str(revision_id) not in listed.text
