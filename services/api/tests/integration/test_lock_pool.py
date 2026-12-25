"""Long-held advisory locks live on their own small pool, one connection per call."""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.ai.budgets import ProviderRateLimitExceeded, provider_capacity_slot
from pandary.config import Settings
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


@asynccontextmanager
async def _gateway(
    tmp_path: Path, handler: Any, **overrides: Any
) -> AsyncIterator[tuple[Any, httpx.AsyncClient, dict[str, str], dict[str, Any]]]:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("lock-pool-secret"),
            **overrides,
        )
    )
    try:
        async with app.router.lifespan_context(app):
            original_http = app.state.external_http
            app.state.external_http = httpx.AsyncClient(
                transport=httpx.MockTransport(handler), follow_redirects=False
            )
            await original_http.aclose()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "lock-pool@example.test",
                        "password": "a long lock pool test password",
                        "workspace_name": "Lock pool",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
                connection = await client.post(
                    "/api/v1/tool-connections",
                    headers=headers,
                    json={
                        "adapter_type": "jina_search_reader",
                        "display_name": "Jina EU",
                        "endpoint": "https://eu.s.jina.ai",
                        "credentials": {"api_key": "jina-secret"},
                        "options": {"reader_endpoint": "https://r.jina.ai"},
                        "rate_limits": {"requests_per_minute": 60, "concurrency_limit": 2},
                        "cache_policy": {
                            "enabled": True,
                            "ttl_seconds": 3600,
                            "stale_if_error_seconds": 86400,
                            "retention_class": "cache",
                        },
                        "attribution_requirements": "Retrieved through Jina Reader",
                    },
                )
                assert connection.status_code == 201, connection.text
                connection_id = connection.json()["id"]
                tested = await client.post(
                    f"/api/v1/tool-connections/{connection_id}/test", headers=headers
                )
                assert tested.status_code == 200, tested.text
                activation = await client.post(
                    f"/api/v1/tool-connections/{connection_id}/activate", headers=headers
                )
                assert activation.status_code == 200, activation.text
                policy = await client.post(
                    "/api/v1/tool-policies",
                    headers=headers,
                    json={
                        "stable_key": "lock_pool_research",
                        "display_name": "Lock pool research",
                        "maximum_calls": 10,
                        "maximum_wall_time_ms": 10000,
                        "maximum_input_bytes": 10000,
                        "maximum_output_bytes": 100000,
                        "permitted_domains": ["books.example.test"],
                        "privacy_rules": {"allow_sensitive_queries": False},
                        "grants": [
                            {
                                "tool_name": "web.search",
                                "tool_connection_id": connection_id,
                                "execution_mode": "test_lab_only",
                            }
                        ],
                    },
                )
                assert policy.status_code == 201, policy.text
                policy_tested = await client.post(
                    f"/api/v1/tool-policies/{policy.json()['id']}/test", headers=headers
                )
                assert policy_tested.json() == {"valid": True, "issues": []}
                activated = await client.post(
                    f"/api/v1/tool-policies/{policy.json()['id']}/activate", headers=headers
                )
                assert activated.status_code == 200, activated.text
                yield app, client, headers, {"policy_id": policy.json()["id"]}
    finally:
        await _truncate()


def _search(policy: dict[str, Any], query: str) -> dict[str, Any]:
    return {
        **policy,
        "tool_name": "web.search",
        "arguments": {"query": query, "limit": 3},
        "idempotency_key": f"search-{uuid.uuid4()}",
        "execution_context": "test_lab",
    }


def _ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(
        200,
        json={
            "data": {
                "results": [
                    {
                        "title": "A source",
                        "url": "https://books.example.test/source",
                        "description": "Public evidence",
                    }
                ]
            }
        },
    )


@pytest.mark.asyncio
async def test_a_gateway_miss_holds_one_lock_connection_and_no_main_pool_connection(
    tmp_path: Path,
) -> None:
    in_call = asyncio.Event()
    finish = asyncio.Event()

    async def blocking(request: httpx.Request) -> httpx.Response:
        # The connection test also goes through this transport; only the search blocks.
        if b"one lock connection" in request.content:
            in_call.set()
            await finish.wait()
        return _ok(request)

    async with _gateway(tmp_path, blocking) as (app, client, headers, policy):
        call = asyncio.create_task(
            client.post(
                "/api/v1/tool-runs/execute",
                headers=headers,
                json=_search(policy, "one lock connection"),
            )
        )
        try:
            await asyncio.wait_for(in_call.wait(), timeout=5)
            main_checked_out = app.state.db_engine.pool.checkedout()
            async with app.state.session_factory() as session:
                holders = await session.scalar(
                    text(
                        "SELECT count(DISTINCT pid) FROM pg_locks "
                        "WHERE locktype = 'advisory' AND granted"
                    )
                )
            assert holders == 1
            assert main_checked_out == 0
            from pandary.db.locks import lock_engine_for

            assert lock_engine_for(app.state.db_engine).pool.checkedout() == 1  # type: ignore[attr-defined]  # QueuePool API
        finally:
            finish.set()
        response = await call
        assert response.status_code == 200, response.text
        assert lock_engine_for(app.state.db_engine).pool.checkedout() == 0  # type: ignore[attr-defined]  # QueuePool API


@pytest.mark.asyncio
async def test_an_exhausted_lock_pool_fails_fast_and_leaves_the_main_pool_usable(
    tmp_path: Path,
) -> None:
    from pandary.db.locks import lock_connection

    async with _gateway(
        tmp_path, _ok, database_lock_pool_size=1, database_lock_pool_timeout_seconds=0.2
    ) as (app, client, headers, policy):
        engine = app.state.db_engine
        async with lock_connection(engine):
            started = time.monotonic()
            with pytest.raises(ProviderRateLimitExceeded) as busy:
                async with provider_capacity_slot(
                    engine,
                    workspace_id=uuid.uuid7(),
                    provider_id=uuid.uuid7(),
                    concurrency_limit=1,
                ):
                    pytest.fail("A provider slot was granted with no lock connection free")
            # The server is out of lock connections; that says nothing about the provider.
            assert busy.value.code == "lock_capacity_exhausted"
            refused = await client.post(
                "/api/v1/tool-runs/execute",
                headers=headers,
                json=_search(policy, "no lock connection free"),
            )
            assert refused.status_code == 503, refused.text
            assert refused.json()["detail"]["code"] == "lock_capacity_exhausted"
            assert int(refused.headers["Retry-After"]) >= 1
            assert time.monotonic() - started < 3
            ordinary = await client.get(f"/api/v1/media/uploads/{uuid.uuid7()}")
            assert ordinary.status_code == 404, ordinary.text


@pytest.mark.asyncio
async def test_a_gateway_call_waiting_for_the_cache_slot_holds_no_transaction(
    tmp_path: Path,
) -> None:
    in_call = asyncio.Event()
    finish = asyncio.Event()

    async def blocking(request: httpx.Request) -> httpx.Response:
        if b"shared query" in request.content:
            in_call.set()
            await finish.wait()
        return _ok(request)

    async with _gateway(tmp_path, blocking) as (app, client, headers, policy):
        first = asyncio.create_task(
            client.post(
                "/api/v1/tool-runs/execute", headers=headers, json=_search(policy, "shared query")
            )
        )
        second: asyncio.Task[httpx.Response] | None = None
        try:
            await asyncio.wait_for(in_call.wait(), timeout=5)
            second = asyncio.create_task(
                client.post(
                    "/api/v1/tool-runs/execute",
                    headers=headers,
                    json=_search(policy, "shared query"),
                )
            )
            await asyncio.sleep(1)
            assert not second.done()
            async with app.state.session_factory() as session:
                idle = await session.scalar(
                    text(
                        "SELECT count(*) FROM pg_stat_activity "
                        "WHERE datname = current_database() AND pid <> pg_backend_pid() "
                        "AND state LIKE 'idle in transaction%'"
                    )
                )
            assert idle == 0
        finally:
            finish.set()
        assert (await first).status_code == 200
        assert second is not None
        waited = await second
        assert waited.status_code == 200, waited.text
        assert waited.json()["cache_status"] == "hit"
