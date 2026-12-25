from __future__ import annotations

import httpx
import pytest
from fastapi import FastAPI
from sqlalchemy.exc import TimeoutError as PoolTimeoutError

from pandary.api.capacity import DATABASE_BUSY_CODE
from pandary.db.locks import LockCapacityExhausted
from pandary.main import create_app


@pytest.mark.asyncio
async def test_a_main_pool_checkout_timeout_answers_503_with_a_stable_code() -> None:
    application: FastAPI = create_app()

    @application.get("/api/v1/_pool-timeout-probe")
    async def probe() -> None:
        raise PoolTimeoutError("QueuePool limit of size 5 overflow 10 reached")

    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/_pool-timeout-probe")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == DATABASE_BUSY_CODE
    assert int(response.headers["Retry-After"]) >= 1


@pytest.mark.asyncio
async def test_lock_pool_exhaustion_answers_503_with_its_own_code() -> None:
    application: FastAPI = create_app()

    @application.get("/api/v1/_lock-capacity-probe")
    async def probe() -> None:
        raise LockCapacityExhausted

    transport = httpx.ASGITransport(app=application)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/api/v1/_lock-capacity-probe")
    assert response.status_code == 503
    assert response.json()["detail"]["code"] == "lock_capacity_exhausted"
    assert int(response.headers["Retry-After"]) >= 1
