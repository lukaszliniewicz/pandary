import base64
import hashlib
import json
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.ai.budgets import ProviderRateLimitExceeded
from pandary.config import Settings
from pandary.db.models import (
    Embedding,
    EmbeddingModelRevision,
    MediaAsset,
    Node,
    NodeDecompositionProposal,
    OutboxEvent,
    ProviderInvocation,
)
from pandary.domain.projection import project_catalogue_node
from pandary.main import create_app
from pandary.search import embeddings as search_embeddings
from pandary.search.embeddings import (
    CatalogueCandidateFilters,
    semantic_image_ranks,
    semantic_node_ranks,
)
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


def _embedding_handler(request: httpx.Request) -> httpx.Response:
    if request.method == "GET" and request.url.path.endswith("/models"):
        return httpx.Response(200, json={"data": []})
    if request.method != "POST" or not request.url.path.endswith("/embeddings"):
        return httpx.Response(404)
    payload = json.loads(request.content)
    embedding_input = payload["input"]
    if isinstance(embedding_input, list):
        first = embedding_input[0]
        if "image" in first:
            vector = [0.0, 0.0, 1.0]
        else:
            content = str(first.get("text", ""))
            vector = [0.0, 1.0, 0.0] if "book" in content.casefold() else [1.0, 0.0, 0.0]
    else:
        content = str(embedding_input)
        vector = [0.0, 1.0, 0.0] if "book" in content.casefold() else [1.0, 0.0, 0.0]
    return httpx.Response(200, json={"data": [{"embedding": vector}]})


def _lineage_embedding_handler(request: httpx.Request) -> httpx.Response:
    if request.method == "GET" and request.url.path.endswith("/models"):
        return httpx.Response(200, json={"data": []})
    if request.method != "POST" or not request.url.path.endswith("/embeddings"):
        return httpx.Response(404)
    payload = json.loads(request.content)
    embedding_input = payload["input"]
    first = embedding_input[0] if isinstance(embedding_input, list) else embedding_input
    if isinstance(first, dict) and "image" in first:
        encoded = str(first["image"]).partition(",")[2]
        image_content = base64.b64decode(encoded)
        if b"lineage-alpha-photo" in image_content:
            vector = [1.0, 0.0, 0.0]
        elif b"lineage-beta-photo" in image_content:
            vector = [0.0, 1.0, 0.0]
        else:
            vector = [0.0, 0.0, 1.0]
    else:
        text_content = str(first).casefold()
        if "lineage alpha" in text_content:
            vector = [1.0, 0.0, 0.0]
        elif "lineage beta" in text_content:
            vector = [0.0, 1.0, 0.0]
        else:
            vector = [0.0, 0.0, 1.0]
    return httpx.Response(200, json={"data": [{"embedding": vector}]})


async def _create_node(
    client: httpx.AsyncClient,
    csrf: str,
    *,
    name: str,
) -> dict[str, object]:
    response = await client.post(
        "/api/v1/nodes",
        headers={"X-CSRF-Token": csrf},
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": "item",
            "provisional_name": name,
        },
    )
    assert response.status_code == 201, response.text
    return cast(dict[str, object], response.json())


async def _upload_entry_image(
    client: httpx.AsyncClient,
    csrf: str,
    *,
    entry_id: uuid.UUID,
    content: bytes,
) -> uuid.UUID:
    digest = hashlib.sha256(content).hexdigest()
    upload = await client.post(
        "/api/v1/media/uploads",
        headers={"X-CSRF-Token": csrf},
        json={
            "client_upload_id": str(uuid.uuid7()),
            "ingestion_entry_id": str(entry_id),
            "expected_sha256": digest,
            "expected_size": len(content),
            "mime_type": "image/jpeg",
        },
    )
    assert upload.status_code == 201, upload.text
    committed = await client.put(
        f"/api/v1/media/uploads/{upload.json()['id']}",
        headers={
            "X-CSRF-Token": csrf,
            "Content-Type": "application/octet-stream",
        },
        content=content,
    )
    assert committed.status_code == 200, committed.text
    return uuid.UUID(committed.json()["media"]["id"])


async def _activate_mock_multimodal_revision(
    client: httpx.AsyncClient,
    csrf: str,
) -> uuid.UUID:
    provider = await client.post(
        "/api/v1/providers",
        headers={"X-CSRF-Token": csrf},
        json={
            "id": str(uuid.uuid7()),
            "provider_type": "openai_compatible",
            "display_name": "Lineage-aware mock embeddings",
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
            "provider_model_id": "mock-lineage-clip",
            "display_alias": "Mock lineage shared space",
            "revision": 1,
            "api_dialect": "openai_embeddings",
            "default_parameters": {"embedding_input_style": "jina_object"},
            "capabilities": [
                {"key": "embedding.text", "value": True},
                {"key": "embedding.image", "value": True},
            ],
        },
    )
    assert endpoint.status_code == 201, endpoint.text
    endpoint_id = endpoint.json()["id"]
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
    revision = await client.post(
        "/api/v1/embedding-models",
        headers={"X-CSRF-Token": csrf},
        json={
            "id": str(uuid.uuid7()),
            "stable_key": "lineage-photo-search",
            "revision": 1,
            "endpoint_id": endpoint_id,
            "modality": "multimodal",
            "dimensions": 3,
            "normalized": True,
            "distance_metric": "cosine",
        },
    )
    assert revision.status_code == 201, revision.text
    revision_id = uuid.UUID(revision.json()["id"])
    tested_revision = await client.post(
        f"/api/v1/embedding-models/{revision_id}/test",
        headers={"X-CSRF-Token": csrf},
    )
    assert tested_revision.status_code == 200, tested_revision.text
    assert tested_revision.json()["success"]
    activated = await client.post(
        f"/api/v1/embedding-models/{revision_id}/activate",
        headers={"X-CSRF-Token": csrf},
    )
    assert activated.status_code == 200, activated.text
    return revision_id


class _ProviderFull:
    async def __aenter__(self) -> int:
        raise ProviderRateLimitExceeded(
            "provider_concurrency_full",
            "The provider is currently at its configured concurrency limit.",
            retry_after_seconds=0.5,
        )

    async def __aexit__(self, *_exc: object) -> None:
        return None


@pytest.mark.asyncio
async def test_versioned_text_and_image_embeddings_with_lexical_fallback(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("semantic-search-test-secret"),
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            await app.state.external_http.aclose()
            model_client = httpx.AsyncClient(transport=httpx.MockTransport(_embedding_handler))
            app.state.external_http = model_client
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "semantic@example.test",
                        "password": "a long semantic search password",
                        "workspace_name": "Home",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                csrf = bootstrap.json()["csrf_token"]
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])

                entry_id = uuid.uuid7()
                wrench_node_id = uuid.uuid7()
                capture = await client.post(
                    "/api/v1/ingestion-batches",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "id": str(uuid.uuid7()),
                        "client_operation_id": str(uuid.uuid7()),
                        "mode": "loose_item",
                        "entries": [
                            {
                                "id": str(entry_id),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(wrench_node_id),
                                "observation_id": str(uuid.uuid7()),
                                "kind": "photo",
                                "node_kind_key": "item",
                                "provisional_name": "Old red wrench",
                                "note": "A garage tool for stubborn bolts",
                            }
                        ],
                    },
                )
                assert capture.status_code == 201, capture.text
                book = await _create_node(client, csrf, name="Blue gardening book")

                image = b"\xff\xd8\xff" + b"pandary-semantic-image" * 20
                digest = hashlib.sha256(image).hexdigest()
                upload = await client.post(
                    "/api/v1/media/uploads",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "client_upload_id": str(uuid.uuid7()),
                        "ingestion_entry_id": str(entry_id),
                        "expected_sha256": digest,
                        "expected_size": len(image),
                        "mime_type": "image/jpeg",
                    },
                )
                assert upload.status_code == 201, upload.text
                committed = await client.put(
                    f"/api/v1/media/uploads/{upload.json()['id']}",
                    headers={
                        "X-CSRF-Token": csrf,
                        "Content-Type": "application/octet-stream",
                    },
                    content=image,
                )
                assert committed.status_code == 200, committed.text
                committed_media_id = committed.json()["media"]["id"]
                async with app.state.session_factory() as session:
                    await project_catalogue_node(
                        session,
                        workspace_id=workspace_id,
                        node_id=wrench_node_id,
                        source_version=2,
                    )
                    await session.commit()

                provider = await client.post(
                    "/api/v1/providers",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "id": str(uuid.uuid7()),
                        "provider_type": "openai_compatible",
                        "display_name": "Mock embeddings",
                        "base_url": "https://embedding.test/v1",
                        "auth_strategy": "none",
                    },
                )
                assert provider.status_code == 201, provider.text
                assert (
                    await client.post(
                        f"/api/v1/providers/{provider.json()['id']}/test",
                        headers={"X-CSRF-Token": csrf},
                    )
                ).json()["success"]
                endpoint = await client.post(
                    "/api/v1/models",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "id": str(uuid.uuid7()),
                        "connection_id": provider.json()["id"],
                        "provider_model_id": "mock-clip",
                        "display_alias": "Mock shared space",
                        "revision": 1,
                        "api_dialect": "openai_embeddings",
                        "default_parameters": {"embedding_input_style": "jina_object"},
                        "capabilities": [
                            {"key": "embedding.text", "value": True},
                            {"key": "embedding.image", "value": True},
                        ],
                    },
                )
                assert endpoint.status_code == 201, endpoint.text
                endpoint_id = endpoint.json()["id"]
                endpoint_test = await client.post(
                    f"/api/v1/models/{endpoint_id}/test",
                    headers={"X-CSRF-Token": csrf},
                )
                assert endpoint_test.status_code == 200 and endpoint_test.json()["success"]
                activated_endpoint = await client.post(
                    f"/api/v1/models/{endpoint_id}/activate",
                    headers={"X-CSRF-Token": csrf},
                )
                assert activated_endpoint.status_code == 200, activated_endpoint.text

                revision = await client.post(
                    "/api/v1/embedding-models",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "id": str(uuid.uuid7()),
                        "stable_key": "catalogue-search",
                        "revision": 1,
                        "endpoint_id": endpoint_id,
                        "modality": "multimodal",
                        "dimensions": 3,
                        "normalized": True,
                        "distance_metric": "cosine",
                    },
                )
                assert revision.status_code == 201, revision.text
                revision_id = revision.json()["id"]
                revision_test = await client.post(
                    f"/api/v1/embedding-models/{revision_id}/test",
                    headers={"X-CSRF-Token": csrf},
                )
                assert revision_test.status_code == 200, revision_test.text
                assert revision_test.json()["success"]
                assert revision_test.json()["observed_dimensions"] == {"text": 3, "image": 3}
                activated = await client.post(
                    f"/api/v1/embedding-models/{revision_id}/activate",
                    headers={"X-CSRF-Token": csrf},
                )
                assert activated.status_code == 200, activated.text

                # A busy provider defers the work item instead of failing it. This runs on a
                # real session: the deferral rolls back, which expires every loaded row.
                async with app.state.session_factory() as busy_session:
                    busy_event = await busy_session.scalar(
                        select(OutboxEvent).where(OutboxEvent.topic == "embedding.index").limit(1)
                    )
                    assert busy_event is not None
                    monkeypatch.setattr(
                        search_embeddings,
                        "provider_capacity_slot",
                        lambda *_args, **_kwargs: _ProviderFull(),
                    )
                    retry_at = await _handle_event(
                        busy_session,
                        busy_event,
                        client=model_client,
                        runtime_settings=settings,
                    )
                    monkeypatch.undo()
                    assert retry_at is not None
                    assert retry_at > datetime.now(UTC)

                async with app.state.session_factory() as session:
                    events = list(
                        (
                            await session.scalars(
                                select(OutboxEvent).where(OutboxEvent.topic == "embedding.index")
                            )
                        ).all()
                    )
                    assert len(events) == 2
                    slot_acquisitions: list[uuid.UUID] = []
                    real_slot = search_embeddings.provider_capacity_slot

                    def counted_slot(*args: Any, **kwargs: Any) -> Any:
                        slot_acquisitions.append(kwargs["provider_id"])
                        return real_slot(*args, **kwargs)

                    monkeypatch.setattr(search_embeddings, "provider_capacity_slot", counted_slot)
                    for event in events:
                        await _handle_event(
                            session,
                            event,
                            client=model_client,
                            runtime_settings=settings,
                        )
                    monkeypatch.undo()
                    await session.commit()
                    assert (
                        await session.scalar(
                            select(func.count(Embedding.id)).where(Embedding.is_active.is_(True))
                        )
                    ) == 3
                    # Three provider calls (two texts and one image), but each node holds
                    # a single slot for all of its calls.
                    assert len(slot_acquisitions) == 2
                    revision_record = await session.get(
                        EmbeddingModelRevision, uuid.UUID(revision_id)
                    )
                    assert revision_record is not None
                    globally_nearest = await semantic_node_ranks(
                        session,
                        revision=revision_record,
                        vector=[0.0, 1.0, 0.0],
                        limit=1,
                    )
                    photo_scoped = await semantic_node_ranks(
                        session,
                        revision=revision_record,
                        vector=[0.0, 1.0, 0.0],
                        limit=1,
                        filters=CatalogueCandidateFilters(scope="photos"),
                    )
                    assert globally_nearest[0].node_id == uuid.UUID(str(book["id"]))
                    assert photo_scoped[0].node_id == wrench_node_id

                semantic = await client.get(
                    "/api/v1/catalogue",
                    params={"q": "tool for stubborn bolts", "search_mode": "semantic"},
                )
                assert semantic.status_code == 200, semantic.text
                assert semantic.json()["applied_mode"] == "semantic"
                assert semantic.json()["results"][0]["id"] == str(wrench_node_id)
                assert "semantic_description" in semantic.json()["results"][0]["match_reasons"]
                assert "semantic_photo" in semantic.json()["results"][0]["match_reasons"]
                assert semantic.json()["results"][0]["matched_media_id"] == committed_media_id

                scoped_photo = await client.get(
                    "/api/v1/catalogue",
                    params=[
                        ("q", "book"),
                        ("search_mode", "semantic"),
                        ("semantic_sources", "description"),
                        ("scope", "photos"),
                    ],
                )
                assert scoped_photo.status_code == 200, scoped_photo.text
                assert scoped_photo.json()["results"][0]["id"] == str(wrench_node_id)
                scoped_notes = await client.get(
                    "/api/v1/catalogue",
                    params={"q": "wrench", "scope": "notes"},
                )
                assert scoped_notes.status_code == 200, scoped_notes.text
                assert [result["id"] for result in scoped_notes.json()["results"]] == [
                    str(wrench_node_id)
                ]
                scoped_places = await client.get(
                    "/api/v1/catalogue",
                    params={"scope": "places"},
                )
                assert scoped_places.status_code == 200, scoped_places.text
                assert scoped_places.json()["results"] == []
                scoped_empty_semantic = await client.get(
                    "/api/v1/catalogue",
                    params=[
                        ("q", "book"),
                        ("search_mode", "semantic"),
                        ("semantic_sources", "description"),
                        ("scope", "places"),
                    ],
                )
                assert scoped_empty_semantic.status_code == 200, scoped_empty_semantic.text
                assert scoped_empty_semantic.json()["semantic_state"] == "ready"
                assert scoped_empty_semantic.json()["applied_mode"] == "semantic"
                assert scoped_empty_semantic.json()["results"] == []
                invalid_scope = await client.get(
                    "/api/v1/catalogue",
                    params={"scope": "unsent"},
                )
                assert invalid_scope.status_code == 422

                description_only = await client.get(
                    "/api/v1/catalogue",
                    params=[
                        ("q", "tool for stubborn bolts"),
                        ("search_mode", "semantic"),
                        ("semantic_sources", "description"),
                    ],
                )
                assert description_only.status_code == 200, description_only.text
                assert (
                    "semantic_description" in description_only.json()["results"][0]["match_reasons"]
                )
                assert (
                    "semantic_photo" not in description_only.json()["results"][0]["match_reasons"]
                )

                photo_only = await client.get(
                    "/api/v1/catalogue",
                    params=[
                        ("q", "tool for stubborn bolts"),
                        ("search_mode", "semantic"),
                        ("semantic_sources", "image"),
                    ],
                )
                assert photo_only.status_code == 200, photo_only.text
                assert "semantic_photo" in photo_only.json()["results"][0]["match_reasons"]
                assert (
                    "semantic_description" not in photo_only.json()["results"][0]["match_reasons"]
                )
                assert photo_only.json()["results"][0]["matched_media_id"] == committed_media_id

                hybrid = await client.get(
                    "/api/v1/catalogue",
                    params={"q": "book", "search_mode": "hybrid"},
                )
                assert hybrid.status_code == 200, hybrid.text
                assert hybrid.json()["applied_mode"] == "hybrid"
                assert hybrid.json()["results"][0]["id"] == book["id"]

                photo = await client.post(
                    "/api/v1/catalogue/image-search",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "media_type": "image/jpeg",
                        "base64_data": base64.b64encode(image).decode(),
                    },
                )
                assert photo.status_code == 200, photo.text
                assert photo.json()["semantic_state"] == "ready"
                assert photo.json()["results"][0]["id"] == str(wrench_node_id)
                assert "similar_photo" in photo.json()["results"][0]["match_reasons"]
                assert photo.json()["results"][0]["matched_media_id"] == committed_media_id

                async with app.state.session_factory() as session:
                    invocation_purposes = list(
                        (
                            await session.execute(
                                select(ProviderInvocation.purpose, func.count())
                                .where(
                                    ProviderInvocation.workspace_id == workspace_id,
                                    ProviderInvocation.state == "succeeded",
                                )
                                .group_by(ProviderInvocation.purpose)
                            )
                        ).all()
                    )
                # Query vectors are cached per revision and normalised text: the
                # revision probe plus one provider call each for "tool for stubborn
                # bolts" and "book"; the remaining queries reuse those vectors.
                assert dict(invocation_purposes) == {
                    "embedding_document": 5,
                    "embedding_query": 3,
                    "model_probe": 1,
                }

                async with app.state.session_factory() as session:
                    asset = await session.get(MediaAsset, uuid.UUID(committed_media_id))
                    assert asset is not None
                    asset.status = "quarantined"
                    await session.commit()
                quarantined_photo = await client.post(
                    "/api/v1/catalogue/image-search",
                    headers={"X-CSRF-Token": csrf},
                    json={
                        "media_type": "image/jpeg",
                        "base64_data": base64.b64encode(image).decode(),
                    },
                )
                assert quarantined_photo.status_code == 200, quarantined_photo.text
                assert quarantined_photo.json()["semantic_state"] == "unavailable"
                assert quarantined_photo.json()["results"] == []

                retired = await client.post(
                    f"/api/v1/embedding-models/{revision_id}/retire",
                    headers={"X-CSRF-Token": csrf},
                )
                assert retired.status_code == 200
                fallback = await client.get(
                    "/api/v1/catalogue",
                    params={"q": "wrench", "search_mode": "hybrid"},
                )
                assert fallback.status_code == 200
                assert fallback.json()["applied_mode"] == "lexical"
                assert fallback.json()["semantic_state"] == "unavailable"
                assert fallback.json()["semantic_detail"] is None
                assert fallback.json()["results"][0]["id"] == str(wrench_node_id)
                by_meaning = await client.get(
                    "/api/v1/catalogue",
                    params={"q": "wrench", "search_mode": "semantic"},
                    headers={"Accept-Language": "pl"},
                )
                assert by_meaning.json()["semantic_detail"].startswith("Ten serwer nie ma")
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_photo_search_follows_split_media_ownership_and_merge_lineage(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("semantic-lineage-search-test-secret"),
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            await app.state.external_http.aclose()
            model_client = httpx.AsyncClient(
                transport=httpx.MockTransport(_lineage_embedding_handler)
            )
            app.state.external_http = model_client
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "semantic-lineage@example.test",
                        "password": "a long semantic lineage password",
                        "workspace_name": "Lineage workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                csrf = bootstrap.json()["csrf_token"]
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
                headers = {"X-CSRF-Token": csrf}

                source_node_id = uuid.UUID(int=101)
                source_observation_id = uuid.uuid7()
                entry_id = uuid.uuid7()
                capture = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "client_operation_id": str(uuid.uuid7()),
                        "mode": "loose_item",
                        "entries": [
                            {
                                "id": str(entry_id),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(source_node_id),
                                "observation_id": str(source_observation_id),
                                "kind": "photo",
                                "node_kind_key": "item",
                                "provisional_name": "Mixed lineage capture",
                                "note": "Lineage alpha lantern and lineage beta vase",
                            }
                        ],
                    },
                )
                assert capture.status_code == 201, capture.text

                alpha_image = b"\xff\xd8\xff" + b"lineage-alpha-photo" * 20
                beta_image = b"\xff\xd8\xff" + b"lineage-beta-photo" * 20
                alpha_media_id = await _upload_entry_image(
                    client,
                    csrf,
                    entry_id=entry_id,
                    content=alpha_image,
                )
                beta_media_id = await _upload_entry_image(
                    client,
                    csrf,
                    entry_id=entry_id,
                    content=beta_image,
                )

                proposal_id = uuid.uuid7()
                async with app.state.session_factory() as session:
                    session.add(
                        NodeDecompositionProposal(
                            id=proposal_id,
                            workspace_id=workspace_id,
                            node_id=source_node_id,
                            evidence_observation_id=source_observation_id,
                            items=[
                                {
                                    "title": "Lineage alpha lantern",
                                    "media_asset_ids": [str(alpha_media_id)],
                                },
                                {
                                    "title": "Lineage beta vase",
                                    "media_asset_ids": [str(beta_media_id)],
                                },
                            ],
                            confidence=None,
                            source_kind="model",
                            review_state="proposed",
                            validation_report={"issues": []},
                            is_current=True,
                        )
                    )
                    await session.commit()

                alpha_node_id = uuid.UUID(int=201)
                beta_node_id = uuid.UUID(int=202)
                split = await client.post(
                    f"/api/v1/nodes/{source_node_id}/split",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 3,
                        "proposal_id": str(proposal_id),
                        "parts": [
                            {
                                "id": str(alpha_node_id),
                                "proposal_position": 0,
                                "representative_media_id": str(alpha_media_id),
                            },
                            {
                                "id": str(beta_node_id),
                                "proposal_position": 1,
                                "representative_media_id": str(beta_media_id),
                            },
                        ],
                    },
                )
                assert split.status_code == 200, split.text

                revision_id = await _activate_mock_multimodal_revision(client, csrf)
                async with app.state.session_factory() as session:
                    indexed_event_ids: set[uuid.UUID] = set()
                    events = list(
                        (
                            await session.scalars(
                                select(OutboxEvent)
                                .where(OutboxEvent.topic == "embedding.index")
                                .order_by(OutboxEvent.created_at, OutboxEvent.id)
                            )
                        ).all()
                    )
                    # Archived records remain searchable only when explicitly
                    # requested, so the source and both active results are projected.
                    assert len(events) == 3
                    for event in events:
                        await _handle_event(
                            session,
                            event,
                            client=model_client,
                            runtime_settings=settings,
                        )
                        indexed_event_ids.add(event.id)
                    await session.commit()

                async with app.state.session_factory() as session:
                    alpha_embedding = await session.scalar(
                        select(Embedding).where(
                            Embedding.model_revision_id == revision_id,
                            Embedding.node_id == alpha_node_id,
                        )
                    )
                    beta_embedding = await session.scalar(
                        select(Embedding).where(
                            Embedding.model_revision_id == revision_id,
                            Embedding.node_id == beta_node_id,
                        )
                    )
                    revision = await session.get(EmbeddingModelRevision, revision_id)
                    assert (
                        alpha_embedding is not None
                        and beta_embedding is not None
                        and revision is not None
                    )
                    alpha_embedding.vector = [0.9, 0.1, 0.0]
                    beta_embedding.vector = [0.0, 1.0, 0.0]
                    await session.commit()

                    visible_filters = CatalogueCandidateFilters()
                    archived_filters = CatalogueCandidateFilters(include_archived=True)
                    visible_text = await semantic_node_ranks(
                        session,
                        revision=revision,
                        vector=[1.0, 0.0, 0.0],
                        limit=1,
                        filters=visible_filters,
                    )
                    archived_text = await semantic_node_ranks(
                        session,
                        revision=revision,
                        vector=[1.0, 0.0, 0.0],
                        limit=1,
                        filters=archived_filters,
                    )
                    visible_images = await semantic_image_ranks(
                        session,
                        revision=revision,
                        vector=[1.0, 0.0, 0.0],
                        limit=1,
                        filters=visible_filters,
                    )
                    archived_images = await semantic_image_ranks(
                        session,
                        revision=revision,
                        vector=[1.0, 0.0, 0.0],
                        limit=1,
                        filters=archived_filters,
                    )
                    assert visible_text[0].node_id == alpha_node_id
                    assert archived_text[0].node_id == source_node_id
                    assert visible_images[0].node_id == alpha_node_id
                    assert archived_images[0].node_id == source_node_id

                    beta_node = await session.get(Node, beta_node_id)
                    assert beta_node is not None
                    beta_node.deleted_at = datetime.now(UTC)
                    await session.commit()
                    deleted_hidden_text = await semantic_node_ranks(
                        session,
                        revision=revision,
                        vector=[0.0, 1.0, 0.0],
                        limit=1,
                        filters=visible_filters,
                    )
                    deleted_hidden_images = await semantic_image_ranks(
                        session,
                        revision=revision,
                        vector=[0.0, 1.0, 0.0],
                        limit=1,
                        filters=visible_filters,
                    )
                    assert deleted_hidden_text[0].node_id == alpha_node_id
                    assert deleted_hidden_images[0].node_id == alpha_node_id
                    beta_node.deleted_at = None
                    await session.commit()

                async def assert_text_to_image(
                    query: str,
                    *,
                    expected_node_id: uuid.UUID,
                    expected_media_id: uuid.UUID,
                ) -> None:
                    response = await client.get(
                        "/api/v1/catalogue",
                        params=[
                            ("q", query),
                            ("search_mode", "semantic"),
                            ("semantic_sources", "image"),
                        ],
                    )
                    assert response.status_code == 200, response.text
                    result = response.json()["results"][0]
                    assert result["id"] == str(expected_node_id)
                    assert result["matched_media_id"] == str(expected_media_id)
                    assert "semantic_photo" in result["match_reasons"]

                async def assert_image_to_image(
                    image: bytes,
                    *,
                    expected_node_id: uuid.UUID,
                    expected_media_id: uuid.UUID,
                ) -> None:
                    response = await client.post(
                        "/api/v1/catalogue/image-search",
                        headers=headers,
                        json={
                            "media_type": "image/jpeg",
                            "base64_data": base64.b64encode(image).decode(),
                        },
                    )
                    assert response.status_code == 200, response.text
                    result = response.json()["results"][0]
                    assert result["id"] == str(expected_node_id)
                    assert result["matched_media_id"] == str(expected_media_id)
                    assert "similar_photo" in result["match_reasons"]

                # The source observation is shared by both split children, but each
                # photo belongs only to the result selected by the immutable split map.
                await assert_text_to_image(
                    "lineage alpha",
                    expected_node_id=alpha_node_id,
                    expected_media_id=alpha_media_id,
                )
                await assert_text_to_image(
                    "lineage beta",
                    expected_node_id=beta_node_id,
                    expected_media_id=beta_media_id,
                )
                await assert_image_to_image(
                    alpha_image,
                    expected_node_id=alpha_node_id,
                    expected_media_id=alpha_media_id,
                )
                await assert_image_to_image(
                    beta_image,
                    expected_node_id=beta_node_id,
                    expected_media_id=beta_media_id,
                )
                paginated_image = await client.post(
                    "/api/v1/catalogue/image-search",
                    headers=headers,
                    json={
                        "media_type": "image/jpeg",
                        "base64_data": base64.b64encode(alpha_image).decode(),
                        "limit": 1,
                        "offset": 1,
                    },
                )
                assert paginated_image.status_code == 200, paginated_image.text
                assert paginated_image.json()["offset"] == 1
                assert paginated_image.json()["results"][0]["id"] == str(beta_node_id)
                assert paginated_image.json()["has_more"] is False
                image_places = await client.post(
                    "/api/v1/catalogue/image-search",
                    headers=headers,
                    json={
                        "media_type": "image/jpeg",
                        "base64_data": base64.b64encode(alpha_image).decode(),
                        "scope": "places",
                    },
                )
                assert image_places.status_code == 200, image_places.text
                assert image_places.json()["semantic_state"] == "ready"
                assert image_places.json()["results"] == []
                archived_hidden = await client.get(
                    "/api/v1/catalogue",
                    params=[
                        ("q", "lineage alpha"),
                        ("search_mode", "semantic"),
                        ("semantic_sources", "image"),
                    ],
                )
                assert archived_hidden.status_code == 200, archived_hidden.text
                assert str(source_node_id) not in {
                    result["id"] for result in archived_hidden.json()["results"]
                }
                archived_visible = await client.get(
                    "/api/v1/catalogue",
                    params=[
                        ("q", "lineage alpha"),
                        ("search_mode", "semantic"),
                        ("semantic_sources", "image"),
                        ("include_archived", "true"),
                    ],
                )
                assert archived_visible.status_code == 200, archived_visible.text
                assert str(source_node_id) in {
                    result["id"] for result in archived_visible.json()["results"]
                }

                merged = await client.post(
                    f"/api/v1/nodes/{beta_node_id}/merge",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": 1,
                        "sources": [
                            {"id": str(alpha_node_id), "expected_version": 1},
                        ],
                        "combine_quantity": False,
                    },
                )
                assert merged.status_code == 200, merged.text
                assert merged.json()["result_node_ids"] == [str(beta_node_id)]

                async with app.state.session_factory() as session:
                    new_events = list(
                        (
                            await session.scalars(
                                select(OutboxEvent)
                                .where(
                                    OutboxEvent.topic == "embedding.index",
                                    OutboxEvent.id.not_in(indexed_event_ids),
                                )
                                .order_by(OutboxEvent.created_at, OutboxEvent.id)
                            )
                        ).all()
                    )
                    # Both the newly archived source and the active target receive a
                    # fresh projection; normal searches still filter the source out.
                    assert len(new_events) == 2
                    for event in new_events:
                        await _handle_event(
                            session,
                            event,
                            client=model_client,
                            runtime_settings=settings,
                        )
                    await session.commit()

                # Merge transfers the alpha child's owned evidence to the active beta
                # target; both search directions must return that target and the exact
                # photo that produced the hit.
                for query, image, media_id in (
                    ("lineage alpha", alpha_image, alpha_media_id),
                    ("lineage beta", beta_image, beta_media_id),
                ):
                    await assert_text_to_image(
                        query,
                        expected_node_id=beta_node_id,
                        expected_media_id=media_id,
                    )
                    await assert_image_to_image(
                        image,
                        expected_node_id=beta_node_id,
                        expected_media_id=media_id,
                    )
    finally:
        await _truncate()
