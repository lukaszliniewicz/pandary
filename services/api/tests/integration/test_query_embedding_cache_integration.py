from __future__ import annotations

import asyncio
import json
import os
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import ProviderInvocation
from pandary.main import create_app
from pandary.search import embeddings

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


class _EmbeddingHarness:
    def __init__(self) -> None:
        self.calls: list[str] = []
        self.block_marker: str | None = None
        self.entered = asyncio.Event()
        self.release = asyncio.Event()

    def arm(self, marker: str) -> None:
        self.block_marker = marker
        self.entered.clear()
        self.release.clear()

    def disarm(self) -> None:
        self.block_marker = None

    def query_calls(self, query: str) -> int:
        return sum(1 for call in self.calls if call == query)

    async def handler(self, request: httpx.Request) -> httpx.Response:
        if request.method == "GET" and request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": []})
        if request.method != "POST" or not request.url.path.endswith("/embeddings"):
            return httpx.Response(404)
        payload = json.loads(request.content)
        raw_input = payload["input"]
        first = raw_input[0] if isinstance(raw_input, list) and raw_input else raw_input
        text_value = str(first.get("text", "")) if isinstance(first, dict) else str(first)
        self.calls.append(text_value)
        if self.block_marker is not None and self.block_marker in text_value:
            self.entered.set()
            await self.release.wait()
        return httpx.Response(200, json={"data": [{"embedding": [0.0, 1.0, 0.0]}]})


@asynccontextmanager
async def _runtime(
    tmp_path: Path,
) -> AsyncIterator[tuple[Any, httpx.AsyncClient, dict[str, str], uuid.UUID, _EmbeddingHarness]]:
    assert DATABASE_URL is not None
    await _truncate()
    harness = _EmbeddingHarness()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("embedding-request-transactions-secret"),
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            original_http = app.state.external_http
            app.state.external_http = httpx.AsyncClient(
                transport=httpx.MockTransport(harness.handler),
                follow_redirects=False,
            )
            await original_http.aclose()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "embedding-transactions@example.test",
                        "password": "a long embedding transactions password",
                        "workspace_name": "Embedding transactions",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                body = bootstrap.json()
                yield (
                    app,
                    client,
                    {"X-CSRF-Token": body["csrf_token"]},
                    uuid.UUID(body["workspace"]["id"]),
                    harness,
                )
    finally:
        await _truncate()


async def _activate_embedding_endpoint(client: httpx.AsyncClient, headers: dict[str, str]) -> str:
    provider = await client.post(
        "/api/v1/providers",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "provider_type": "openai_compatible",
            "display_name": "Mock embedding provider",
            "base_url": "https://embedding.test/v1",
            "auth_strategy": "none",
        },
    )
    assert provider.status_code == 201, provider.text
    provider_id = provider.json()["id"]
    tested_provider = await client.post(f"/api/v1/providers/{provider_id}/test", headers=headers)
    assert tested_provider.status_code == 200, tested_provider.text
    assert tested_provider.json()["success"] is True
    endpoint = await client.post(
        "/api/v1/models",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "connection_id": provider_id,
            "provider_model_id": "mock-embedding",
            "display_alias": "Mock embedding model",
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
    tested_endpoint = await client.post(f"/api/v1/models/{endpoint_id}/test", headers=headers)
    assert tested_endpoint.status_code == 200, tested_endpoint.text
    assert tested_endpoint.json()["success"] is True
    activated_endpoint = await client.post(
        f"/api/v1/models/{endpoint_id}/activate", headers=headers
    )
    assert activated_endpoint.status_code == 200, activated_endpoint.text
    return endpoint_id


async def _activate_embedding_revision(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    endpoint_id: str,
    *,
    stable_key: str,
) -> uuid.UUID:
    revision = await client.post(
        "/api/v1/embedding-models",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "stable_key": stable_key,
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
    tested = await client.post(
        f"/api/v1/embedding-models/{revision_id}/test",
        headers=headers,
    )
    assert tested.status_code == 200, tested.text
    assert tested.json()["success"] is True
    activated = await client.post(
        f"/api/v1/embedding-models/{revision_id}/activate",
        headers=headers,
    )
    assert activated.status_code == 200, activated.text
    return revision_id


async def _provider_invocation_count(app: Any, workspace_id: uuid.UUID) -> int:
    async with app.state.session_factory() as session:
        value = await session.scalar(
            select(func.count(ProviderInvocation.id)).where(
                ProviderInvocation.workspace_id == workspace_id,
                ProviderInvocation.purpose == "embedding_query",
            )
        )
    return int(value or 0)


def _clear_query_cache() -> None:
    clear = getattr(embeddings, "clear_query_embedding_cache", None)
    if callable(clear):
        clear()


@pytest.mark.asyncio
async def test_semantic_search_caches_query_vectors_per_revision_without_budget_rows(
    tmp_path: Path,
) -> None:
    _clear_query_cache()
    try:
        async with _runtime(tmp_path) as (app, client, headers, workspace_id, harness):
            endpoint_id = await _activate_embedding_endpoint(client, headers)
            await _activate_embedding_revision(
                client,
                headers,
                endpoint_id,
                stable_key="cached-query-one",
            )

            first = await client.get(
                "/api/v1/catalogue",
                params={"q": "cache query one", "search_mode": "semantic"},
            )
            assert first.status_code == 200, first.text
            assert harness.query_calls("cache query one") == 1
            budget_after_first = await _provider_invocation_count(app, workspace_id)

            whitespace_variant = await client.get(
                "/api/v1/catalogue",
                params={"q": "  cache   query   one ", "search_mode": "semantic"},
            )
            assert whitespace_variant.status_code == 200, whitespace_variant.text
            assert harness.query_calls("cache query one") == 1
            assert await _provider_invocation_count(app, workspace_id) == budget_after_first

            uppercase_variant = await client.get(
                "/api/v1/catalogue",
                params={"q": "CACHE query one", "search_mode": "semantic"},
            )
            assert uppercase_variant.status_code == 200, uppercase_variant.text
            assert harness.query_calls("cache query one") == 1
            assert harness.query_calls("CACHE query one") == 1
            budget_after_uppercase = await _provider_invocation_count(app, workspace_id)
            assert budget_after_uppercase == budget_after_first + 1

            mixed_case_variant = await client.get(
                "/api/v1/catalogue",
                params={"q": "Cache query one", "search_mode": "semantic"},
            )
            assert mixed_case_variant.status_code == 200, mixed_case_variant.text
            assert harness.query_calls("CACHE query one") == 1
            assert harness.query_calls("Cache query one") == 1
            budget_after_mixed_case = await _provider_invocation_count(app, workspace_id)
            assert budget_after_mixed_case == budget_after_uppercase + 1

            await _activate_embedding_revision(
                client,
                headers,
                endpoint_id,
                stable_key="cached-query-two",
            )
            budget_before_miss = await _provider_invocation_count(app, workspace_id)
            second_revision = await client.get(
                "/api/v1/catalogue",
                params={"q": "cache query one", "search_mode": "semantic"},
            )
            assert second_revision.status_code == 200, second_revision.text
            assert harness.query_calls("cache query one") == 2
            assert await _provider_invocation_count(app, workspace_id) == budget_before_miss + 1
    finally:
        _clear_query_cache()
