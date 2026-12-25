"""One signed-in workspace on a fresh database, driven through the API."""

from __future__ import annotations

import os
import uuid
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text

from pandary.config import Settings
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")


class World:
    """One signed-in workspace on a fresh database."""

    def __init__(self, app: Any, client: httpx.AsyncClient) -> None:
        self.app = app
        self.client = client
        self.headers: dict[str, str] = {}
        self.workspace_id = uuid.UUID(int=0)

    async def sign_up(self) -> None:
        response = await self.client.post(
            "/api/v1/auth/bootstrap",
            json={
                "email": "owner@example.test",
                "password": "a long test password",
                "workspace_name": "Workshop",
            },
        )
        assert response.status_code == 201, response.text
        self.headers = {"X-CSRF-Token": response.json()["csrf_token"]}
        self.workspace_id = uuid.UUID(response.json()["workspace"]["id"])

    async def post(self, path: str, body: object = None, status: int = 200) -> Any:
        response = await self.client.post(f"/api/v1{path}", headers=self.headers, json=body)
        assert response.status_code == status, response.text
        return response.json()

    async def commands(self, *commands: dict[str, Any], status: int = 200) -> dict[str, Any]:
        return await self.post(
            "/catalogue/commands",
            {"operation_id": str(uuid.uuid7()), "commands": list(commands)},
            status,
        )

    async def create(self, name: str, inside: str | None = None, kind: str = "item") -> str:
        receipt = await self.commands(
            {"op": "create", "name": name, "kind": kind, "parent": inside}
        )
        return receipt["results"][0]["node_id"]

    async def fit(self, whole: str, *parts: str) -> dict[str, Any]:
        return await self.commands(
            *({"op": "move", "node": part, "to": whole, "as_part": True} for part in parts)
        )

    async def refused(self, *commands: dict[str, Any], status: int) -> str:
        return (await self.commands(*commands, status=status))["detail"]

    async def set(self, node: str, **values: object) -> None:
        await self.commands(
            *(
                {"op": "set_property", "node": node, "key": key, "value": value}
                for key, value in values.items()
            )
        )

    async def get(self, path: str, **params: object) -> dict[str, Any]:
        response = await self.client.get(f"/api/v1{path}", params=params)
        assert response.status_code == 200, response.text
        return response.json()

    async def node(self, node: str) -> dict[str, Any]:
        return await self.get(f"/nodes/{node}")

    async def parts(self, node: str) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        response = await self.get(f"/nodes/{node}/parts")
        return response["parts"], response["earlier"]

    async def properties(self, node: str) -> dict[str, Any]:
        return {
            value["key"]: value["value"]
            for value in (await self.node(node))["attributes"]
            if value["review_state"] in {"accepted", "edited"}
        }

    async def found(self, **params: object) -> dict[str, dict[str, Any]]:
        results = (await self.get("/catalogue", **params))["results"]
        return {result["title"]: result for result in results}

    async def sql(self, statement: str, **params: object) -> Any:
        async with self.app.state.session_factory() as session:
            result = await session.execute(text(statement), params)
            rows = result.all() if result.returns_rows else []
            await session.commit()
        return rows


@asynccontextmanager
async def _world_on(tmp_path: Path) -> AsyncIterator[World]:
    assert DATABASE_URL is not None
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("integration-test-secret"),
        )
    )
    async with (
        app.router.lifespan_context(app),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=app), base_url="http://test") as client,
    ):
        world = World(app, client)
        await world.sql("TRUNCATE TABLE accounts CASCADE")
        try:
            await world.sign_up()
            yield world
        finally:
            await world.sql("TRUNCATE TABLE accounts CASCADE")


@pytest.fixture
def world_on() -> Callable[[Path], AbstractAsyncContextManager[World]]:
    """``async with world_on(tmp_path) as world`` gives a test its own signed-in workspace."""

    return _world_on
