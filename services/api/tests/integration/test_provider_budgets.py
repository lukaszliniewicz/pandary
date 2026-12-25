import asyncio
import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import func, select, text, update
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.ai.budgets import (
    InvocationReservation,
    ProviderBudgetExceeded,
    ProviderRateLimitExceeded,
    finalize_provider_invocation,
    provider_capacity_slot,
    reserve_provider_invocation,
)
from pandary.ai.usage import TOKEN_PRICING_SCHEMA
from pandary.config import Settings
from pandary.db.models import AuditEvent, ProviderInvocation
from pandary.main import create_app
from pandary.net.guarded import BlockedOutgoingAddress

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


async def _create_provider_and_model(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    policy: dict[str, object],
    rate_limits: dict[str, object] | None = None,
    pricing: dict[str, object] | None = None,
) -> tuple[dict[str, object], dict[str, object]]:
    provider = await client.post(
        "/api/v1/providers",
        headers=headers,
        json={
            "provider_type": "openai_compatible",
            "display_name": f"Budget provider {uuid.uuid7()}",
            "base_url": "https://models.example.test/v1",
            "auth_strategy": "none",
            "budget_policy": policy,
        },
    )
    assert provider.status_code == 201, provider.text
    model = await client.post(
        "/api/v1/models",
        headers=headers,
        json={
            "connection_id": provider.json()["id"],
            "provider_model_id": "budget-model",
            "display_alias": f"Budget model {uuid.uuid7()}",
            "api_dialect": "openai_chat",
            "pricing": pricing or {},
            "rate_limits": rate_limits or {},
        },
    )
    assert model.status_code == 201, model.text
    return provider.json(), model.json()


@pytest.mark.asyncio
async def test_provider_budget_reservations_are_serialized_audited_and_reconciled(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("provider-budget-integration-secret"),
    )
    app = create_app(settings)
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": f"budgets-{uuid.uuid7()}@example.test",
                        "password": "a long provider budget password",
                        "workspace_name": "Budget workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
                provider, model = await _create_provider_and_model(
                    client,
                    headers,
                    policy={
                        "enforcement_mode": "enforce",
                        "requests_per_minute": 2,
                        "default_output_token_reservation": 10,
                    },
                    pricing={
                        "schema": TOKEN_PRICING_SCHEMA,
                        "currency": "USD",
                        "unit_tokens": 1_000,
                        "input": 1,
                        "output": 2,
                    },
                )
                provider_id = uuid.UUID(str(provider["id"]))
                endpoint_id = uuid.UUID(str(model["id"]))

                async def reserve(index: int) -> object:
                    try:
                        return await reserve_provider_invocation(
                            app.state.session_factory,
                            workspace_id=workspace_id,
                            connection_id=provider_id,
                            endpoint_id=endpoint_id,
                            stage_run_id=None,
                            purpose="integration_generation",
                            idempotency_key=f"reservation-{index}",
                            text_characters=16,
                            media_byte_sizes=[],
                            generation=True,
                            reservation_ttl_seconds=120,
                        )
                    except ProviderRateLimitExceeded as error:
                        return error

                reservations = await asyncio.gather(*(reserve(index) for index in range(3)))
                allowed = [item for item in reservations if not isinstance(item, Exception)]
                denied = [item for item in reservations if isinstance(item, Exception)]
                assert len(allowed) == 2
                assert len(denied) == 1
                assert isinstance(denied[0], ProviderRateLimitExceeded)
                assert denied[0].code == "provider_requests_per_minute_exceeded"

                first = allowed[0]
                assert isinstance(first, InvocationReservation)
                usage, cost = await finalize_provider_invocation(
                    app.state.session_factory,
                    invocation_id=first.invocation_id,
                    provider_usage={"prompt_tokens": 4, "completion_tokens": 2},
                    pricing={
                        "schema": TOKEN_PRICING_SCHEMA,
                        "currency": "USD",
                        "unit_tokens": 1_000,
                        "input": 1,
                        "output": 2,
                    },
                    failure=None,
                )
                assert usage["_pandary"]["normalized"]["total_tokens"] == 6  # type: ignore[index]
                assert str(cost) == "0.008"

                budget = await client.get(f"/api/v1/providers/{provider_id}/budget")
                assert budget.status_code == 200, budget.text
                assert budget.json()["usage"]["requests_last_minute"] == 2
                assert budget.json()["usage"]["tokens_last_minute"] == 20
                assert budget.json()["usage"]["denied_today"] == 1
                assert budget.json()["usage"]["recent_denials"][0]["failure_detail"] == (
                    "The configured provider request rate is temporarily full."
                )

                changed = await client.put(
                    f"/api/v1/providers/{provider_id}/budget",
                    headers=headers,
                    json={
                        "expected_version": budget.json()["version"],
                        "policy": {
                            "enforcement_mode": "enforce",
                            "daily_spend_limit_usd": "0",
                            "monthly_spend_limit_usd": "1",
                            "minimum_cost_reservation_usd": "0.001",
                        },
                    },
                )
                assert changed.status_code == 200, changed.text
                with pytest.raises(ProviderBudgetExceeded) as cap:
                    await reserve_provider_invocation(
                        app.state.session_factory,
                        workspace_id=workspace_id,
                        connection_id=provider_id,
                        endpoint_id=endpoint_id,
                        stage_run_id=None,
                        purpose="over_cap",
                        idempotency_key=None,
                        text_characters=4,
                        media_byte_sizes=[],
                        generation=False,
                        reservation_ttl_seconds=120,
                    )
                assert cap.value.code == "provider_daily_spend_exceeded"

                blocked = allowed[1]
                assert isinstance(blocked, InvocationReservation)
                await finalize_provider_invocation(
                    app.state.session_factory,
                    invocation_id=blocked.invocation_id,
                    provider_usage={},
                    pricing={},
                    failure=BlockedOutgoingAddress("resolves to a private address"),
                )
                async with app.state.session_factory() as session:
                    refused = await session.get(ProviderInvocation, blocked.invocation_id)
                    assert refused is not None
                    assert refused.reserved_cost is not None and refused.reserved_cost > 0
                    assert refused.accounted_cost == 0
                    assert refused.failure_code == "provider_private_address"

                async with app.state.session_factory() as session:
                    audit_count = int(
                        await session.scalar(
                            select(func.count(AuditEvent.id)).where(
                                AuditEvent.workspace_id == workspace_id,
                                AuditEvent.action == "provider.budget_updated",
                            )
                        )
                        or 0
                    )
                    assert audit_count == 1
                    states = dict(
                        (
                            await session.execute(
                                select(ProviderInvocation.state, func.count())
                                .where(ProviderInvocation.workspace_id == workspace_id)
                                .group_by(ProviderInvocation.state)
                            )
                        ).all()
                    )
                    assert states == {"denied": 2, "failed": 1, "succeeded": 1}
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_endpoint_limits_concurrency_and_expired_unsent_cost_are_safe(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("provider-capacity-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": f"capacity-{uuid.uuid7()}@example.test",
                        "password": "a long provider capacity password",
                        "workspace_name": "Capacity workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
                provider, model = await _create_provider_and_model(
                    client,
                    headers,
                    policy={"enforcement_mode": "enforce"},
                    rate_limits={"requests_per_minute": 1},
                    pricing={
                        "schema": TOKEN_PRICING_SCHEMA,
                        "currency": "USD",
                        "unit_tokens": 1_000,
                        "input": 1,
                        "output": 1,
                    },
                )
                provider_id = uuid.UUID(str(provider["id"]))
                endpoint_id = uuid.UUID(str(model["id"]))
                reservation = await reserve_provider_invocation(
                    app.state.session_factory,
                    workspace_id=workspace_id,
                    connection_id=provider_id,
                    endpoint_id=endpoint_id,
                    stage_run_id=None,
                    purpose="will_expire",
                    idempotency_key=None,
                    text_characters=4,
                    media_byte_sizes=[],
                    generation=False,
                    reservation_ttl_seconds=60,
                )
                with pytest.raises(ProviderRateLimitExceeded) as endpoint_limit:
                    await reserve_provider_invocation(
                        app.state.session_factory,
                        workspace_id=workspace_id,
                        connection_id=provider_id,
                        endpoint_id=endpoint_id,
                        stage_run_id=None,
                        purpose="endpoint_rate",
                        idempotency_key=None,
                        text_characters=4,
                        media_byte_sizes=[],
                        generation=False,
                        reservation_ttl_seconds=60,
                    )
                assert endpoint_limit.value.code == "provider_requests_per_minute_exceeded"

                async with provider_capacity_slot(
                    app.state.db_engine,
                    workspace_id=workspace_id,
                    provider_id=provider_id,
                    concurrency_limit=1,
                ):
                    with pytest.raises(ProviderRateLimitExceeded) as capacity:
                        async with provider_capacity_slot(
                            app.state.db_engine,
                            workspace_id=workspace_id,
                            provider_id=provider_id,
                            concurrency_limit=1,
                        ):
                            pytest.fail("A second provider slot was acquired")
                    assert capacity.value.code == "provider_concurrency_full"

                async with app.state.session_factory() as session:
                    await session.execute(
                        update(ProviderInvocation)
                        .where(ProviderInvocation.id == reservation.invocation_id)
                        .values(expires_at=datetime.now(UTC) - timedelta(seconds=1))
                    )
                    await session.commit()
                budget = await client.get(f"/api/v1/providers/{provider_id}/budget")
                assert budget.status_code == 200, budget.text
                assert budget.json()["usage"]["spent_today_usd"] == "0"
                assert budget.json()["usage"]["active_reservations"] == 0
                replacement = await reserve_provider_invocation(
                    app.state.session_factory,
                    workspace_id=workspace_id,
                    connection_id=provider_id,
                    endpoint_id=endpoint_id,
                    stage_run_id=None,
                    purpose="after_expiry",
                    idempotency_key=None,
                    text_characters=4,
                    media_byte_sizes=[],
                    generation=False,
                    reservation_ttl_seconds=60,
                )
                async with app.state.session_factory() as session:
                    expired = await session.get(ProviderInvocation, reservation.invocation_id)
                    assert expired is not None
                    assert expired.state == "expired"
                    assert expired.accounted_cost is None
                    assert expired.failure_code == "provider_reservation_expired_before_send"
                    assert (
                        await session.get(ProviderInvocation, replacement.invocation_id) is not None
                    )
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_billable_model_probe_is_guarded_before_external_io(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    calls = 0

    def provider_handler(request: httpx.Request) -> httpx.Response:
        nonlocal calls
        calls += 1
        assert request.url.path.endswith("/chat/completions")
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})

    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("provider-probe-budget-integration-secret"),
        )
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
                        "email": f"probe-budget-{uuid.uuid7()}@example.test",
                        "password": "a long model probe budget password",
                        "workspace_name": "Probe budget workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
                _, model = await _create_provider_and_model(
                    client,
                    headers,
                    policy={
                        "enforcement_mode": "enforce",
                        "requests_per_minute": 1,
                    },
                )
                endpoint_id = str(model["id"])

                first = await client.post(
                    f"/api/v1/models/{endpoint_id}/test",
                    headers=headers,
                )
                assert first.status_code == 200, first.text
                assert first.json()["success"] is True
                second = await client.post(
                    f"/api/v1/models/{endpoint_id}/test",
                    headers=headers,
                )
                assert second.status_code == 429, second.text
                assert second.json()["detail"]["code"] == ("provider_requests_per_minute_exceeded")
                assert calls == 1

                async with app.state.session_factory() as session:
                    rows = list(
                        (
                            await session.scalars(
                                select(ProviderInvocation)
                                .where(
                                    ProviderInvocation.workspace_id == workspace_id,
                                    ProviderInvocation.purpose == "model_probe",
                                )
                                .order_by(ProviderInvocation.reserved_at)
                            )
                        ).all()
                    )
                    assert [row.state for row in rows] == ["succeeded", "denied"]
                    assert rows[0].reserved_output_tokens == 8
                    assert rows[1].failure_detail == (
                        "The configured provider request rate is temporarily full."
                    )
    finally:
        await _truncate()
