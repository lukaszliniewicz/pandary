"""The places tree carries each node's effective cover without per-node queries."""

import hashlib
import os
import uuid
from datetime import UTC, datetime
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    MediaAsset,
    Node,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
)
from pandary.main import create_app

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        DATABASE_URL is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


async def _app(tmp_path: Path) -> FastAPI:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()
    return create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("places-tree-representative-secret"),
        )
    )


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], uuid.UUID, uuid.UUID]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "places-tree@example.test",
            "password": "a long places tree password",
            "workspace_name": "Places tree workshop",
        },
    )
    assert response.status_code == 201, response.text
    body = cast(dict[str, Any], response.json())
    return (
        {"X-CSRF-Token": body["csrf_token"]},
        uuid.UUID(body["workspace"]["id"]),
        uuid.UUID(body["account"]["id"]),
    )


async def _node(client: httpx.AsyncClient, headers: dict[str, str], name: str) -> uuid.UUID:
    response = await client.post(
        "/api/v1/nodes",
        headers=headers,
        json={
            "id": str(uuid.uuid7()),
            "operation_id": str(uuid.uuid7()),
            "kind_key": "item",
            "provisional_name": name,
        },
    )
    assert response.status_code == 201, response.text
    return uuid.UUID(cast(dict[str, Any], response.json())["id"])


async def _seed_media(app: FastAPI, *, workspace_id: uuid.UUID) -> uuid.UUID:
    media_id = uuid.uuid7()
    async with app.state.session_factory() as session:
        session.add(
            MediaAsset(
                id=media_id,
                workspace_id=workspace_id,
                sha256=hashlib.sha256(str(media_id).encode()).hexdigest(),
                storage_key=f"places-tree-test/{media_id}.jpg",
                mime_type="image/jpeg",
                byte_size=64,
                status="available",
            )
        )
        await session.commit()
    return media_id


async def _seed_observation(
    app: FastAPI,
    *,
    workspace_id: uuid.UUID,
    actor_account_id: uuid.UUID,
    node_id: uuid.UUID,
    media_ids: tuple[uuid.UUID, ...],
) -> None:
    observation_id = uuid.uuid7()
    async with app.state.session_factory() as session:
        session.add(
            Observation(
                id=observation_id,
                workspace_id=workspace_id,
                node_id=node_id,
                kind="photo",
                actor_account_id=actor_account_id,
                client_operation_id=uuid.uuid7(),
                received_at=datetime.now(UTC),
            )
        )
        await session.flush()
        for position, media_id in enumerate(media_ids):
            session.add(
                ObservationMedia(
                    workspace_id=workspace_id,
                    observation_id=observation_id,
                    media_asset_id=media_id,
                    role="original",
                    position=position,
                )
            )
        session.add(
            ObservationNodeLink(
                workspace_id=workspace_id,
                observation_id=observation_id,
                node_id=node_id,
                role="origin",
                source_kind="capture",
            )
        )
        await session.commit()


@pytest.mark.asyncio
async def test_places_tree_reports_effective_representative_media(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers, workspace_id, account_id = await _bootstrap(client)
            pinned_id = await _node(client, headers, "Pinned cover")
            stale_id = await _node(client, headers, "Stale cover")
            bare_id = await _node(client, headers, "No cover")

            first_photo = await _seed_media(app, workspace_id=workspace_id)
            second_photo = await _seed_media(app, workspace_id=workspace_id)
            unlinked_photo = await _seed_media(app, workspace_id=workspace_id)
            for node_id in (pinned_id, stale_id, bare_id):
                await _seed_observation(
                    app,
                    workspace_id=workspace_id,
                    actor_account_id=account_id,
                    node_id=node_id,
                    media_ids=(first_photo, second_photo),
                )

            async with app.state.session_factory() as session:
                pinned = await session.get(Node, pinned_id)
                stale = await session.get(Node, stale_id)
                assert pinned is not None and stale is not None
                pinned.representative_media_id = first_photo
                stale.representative_media_id = unlinked_photo
                stale.photo_order_ids = [second_photo, first_photo]
                await session.commit()

            tree = await client.get("/api/v1/locations/tree", params={"include_items": True})
            assert tree.status_code == 200, tree.text
            nodes = {node["id"]: node for node in tree.json()["nodes"]}
            assert nodes[str(pinned_id)]["representative_media_id"] == str(first_photo)
            assert nodes[str(stale_id)]["representative_media_id"] == str(second_photo)
            assert nodes[str(bare_id)]["representative_media_id"] == str(first_photo)
