from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.books.contributors import find_or_create_contributor
from pandary.config import Settings
from pandary.db.models import BookContributor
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


def _app(tmp_path: Path, secret: str) -> Any:
    assert DATABASE_URL is not None
    return create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr(secret),
        )
    )


async def _bootstrap(client: httpx.AsyncClient) -> uuid.UUID:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "contributors-owner@example.test",
            "password": "a long contributors owner password",
            "workspace_name": "Contributors acceptance",
        },
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(response.json()["workspace"]["id"])


@pytest.mark.asyncio
async def test_two_sessions_adding_the_same_contributor_end_with_one_row(tmp_path: Path) -> None:
    await _truncate()
    app = _app(tmp_path, secret="contributor-concurrency-secret")
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                workspace_id = await _bootstrap(client)

            start = asyncio.Event()

            async def add(name: str) -> uuid.UUID:
                await start.wait()
                async with app.state.session_factory() as session:
                    contributor = await find_or_create_contributor(
                        session,
                        workspace_id=workspace_id,
                        name=name,
                    )
                    contributor_id = contributor.id
                    await session.commit()
                    return contributor_id

            tasks = [
                asyncio.create_task(add("Ursula K. Le Guin")),
                asyncio.create_task(add("ursula k. le guin")),
            ]
            start.set()
            ids = await asyncio.gather(*tasks)
            assert len(set(ids)) == 1

            async with app.state.session_factory() as session:
                contributors = list(
                    await session.scalars(
                        select(BookContributor).where(BookContributor.workspace_id == workspace_id)
                    )
                )
                assert len(contributors) == 1
                assert contributors[0].id == ids[0]
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_contributor_lookup_agrees_with_the_lower_index_for_unicode_names(
    tmp_path: Path,
) -> None:
    await _truncate()
    app = _app(tmp_path, secret="contributor-unicode-secret")
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                workspace_id = await _bootstrap(client)

            async def add_once(name: str) -> uuid.UUID:
                async with app.state.session_factory() as session:
                    contributor = await find_or_create_contributor(
                        session,
                        workspace_id=workspace_id,
                        name=name,
                    )
                    contributor_id = contributor.id
                    await session.commit()
                    return contributor_id

            for name in ("Straße", "İstanbul", "SMITH", "smith"):
                first = await add_once(name)
                second = await add_once(name)
                assert first == second, name

            async with app.state.session_factory() as session:
                contributors = list(
                    await session.scalars(
                        select(BookContributor).where(BookContributor.workspace_id == workspace_id)
                    )
                )
                assert len(contributors) == 3
    finally:
        await _truncate()
