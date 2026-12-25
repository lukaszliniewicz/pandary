"""Explicit split photo assignment drives lineage mapping, covers and photo order."""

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
    NodeLineageEvent,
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


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


async def _app(tmp_path: Path) -> FastAPI:
    assert DATABASE_URL is not None
    await _truncate()
    return create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("split-media-assignment-secret"),
        )
    )


async def _bootstrap(client: httpx.AsyncClient) -> tuple[dict[str, str], uuid.UUID, uuid.UUID]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": "split-media@example.test",
            "password": "a long split media password",
            "workspace_name": "Split media workshop",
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


async def _seed_media(
    app: FastAPI,
    *,
    workspace_id: uuid.UUID,
    status: str = "available",
) -> uuid.UUID:
    media_id = uuid.uuid7()
    async with app.state.session_factory() as session:
        session.add(
            MediaAsset(
                id=media_id,
                workspace_id=workspace_id,
                sha256=hashlib.sha256(str(media_id).encode()).hexdigest(),
                storage_key=f"split-media-test/{media_id}.jpg",
                mime_type="image/jpeg",
                byte_size=64,
                status=status,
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
) -> uuid.UUID:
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
    return observation_id


@pytest.mark.asyncio
async def test_explicit_split_photos_map_lineage_cover_and_photo_order(tmp_path: Path) -> None:
    app = await _app(tmp_path)
    async with app.router.lifespan_context(app):
        transport = httpx.ASGITransport(app=app)
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            headers, workspace_id, account_id = await _bootstrap(client)
            source_id = await _node(client, headers, "Mixed photo capture")
            first_photo = await _seed_media(app, workspace_id=workspace_id)
            second_photo = await _seed_media(app, workspace_id=workspace_id)
            third_photo = await _seed_media(app, workspace_id=workspace_id)
            unlinked_photo = await _seed_media(app, workspace_id=workspace_id)
            unavailable_photo = await _seed_media(app, workspace_id=workspace_id, status="pending")
            await _seed_observation(
                app,
                workspace_id=workspace_id,
                actor_account_id=account_id,
                node_id=source_id,
                media_ids=(first_photo, second_photo, third_photo, unavailable_photo),
            )

            async def split(payload: dict[str, Any]) -> httpx.Response:
                return await client.post(
                    f"/api/v1/nodes/{source_id}/split",
                    headers=headers,
                    json={"expected_version": 1, **payload},
                )

            rejected_ids = [uuid.uuid7(), uuid.uuid7()]
            for invalid_media in (unlinked_photo, unavailable_photo, uuid.uuid7()):
                rejected = await split(
                    {
                        "operation_id": str(uuid.uuid7()),
                        "parts": [
                            {
                                "id": str(rejected_ids[0]),
                                "media_asset_ids": [str(invalid_media)],
                            },
                            {"id": str(rejected_ids[1])},
                        ],
                    }
                )
                assert rejected.status_code == 422, rejected.text
                assert "source evidence" in rejected.text
                for rejected_id in rejected_ids:
                    assert (await client.get(f"/api/v1/nodes/{rejected_id}")).status_code == 404
                assert (await client.get(f"/api/v1/nodes/{source_id}")).json()[
                    "archived_at"
                ] is None

            duplicate_ids = [uuid.uuid7(), uuid.uuid7()]
            duplicate = await split(
                {
                    "operation_id": str(uuid.uuid7()),
                    "parts": [
                        {
                            "id": str(duplicate_ids[0]),
                            "media_asset_ids": [str(first_photo), str(first_photo)],
                        },
                        {"id": str(duplicate_ids[1])},
                    ],
                }
            )
            assert duplicate.status_code == 422, duplicate.text
            for duplicate_id in duplicate_ids:
                assert (await client.get(f"/api/v1/nodes/{duplicate_id}")).status_code == 404

            two_views_id = uuid.uuid7()
            one_view_id = uuid.uuid7()
            operation_id = uuid.uuid7()
            payload = {
                "operation_id": str(operation_id),
                "parts": [
                    {
                        "id": str(two_views_id),
                        "provisional_name": "Two views",
                        "media_asset_ids": [str(second_photo), str(third_photo)],
                    },
                    {
                        "id": str(one_view_id),
                        "provisional_name": "One view",
                        "representative_media_id": str(first_photo),
                        "media_asset_ids": [str(third_photo)],
                    },
                ],
            }
            split_response = await split(payload)
            assert split_response.status_code == 200, split_response.text
            replay = await split(payload)
            assert replay.status_code == 200, replay.text
            assert replay.json() == split_response.json()

            changed = await split(
                {
                    "operation_id": str(operation_id),
                    "parts": [
                        {
                            "id": str(two_views_id),
                            "media_asset_ids": [str(first_photo)],
                        },
                        {"id": str(one_view_id)},
                    ],
                }
            )
            assert changed.status_code == 409, changed.text
            assert "different request" in changed.text

            source = (await client.get(f"/api/v1/nodes/{source_id}")).json()
            assert source["record_state"] == "archived"
            event = source["lineage_events"][0]
            assert event["detail"]["result_media_asset_ids"] == {
                str(two_views_id): [str(second_photo), str(third_photo)],
                str(one_view_id): [str(first_photo), str(third_photo)],
            }
            async with app.state.session_factory() as session:
                stored_event = await session.get(NodeLineageEvent, uuid.UUID(event["id"]))
                assert stored_event is not None
                assert stored_event.detail["result_media_asset_ids"][str(one_view_id)] == [
                    str(first_photo),
                    str(third_photo),
                ]

            two_views = (await client.get(f"/api/v1/nodes/{two_views_id}")).json()
            one_view = (await client.get(f"/api/v1/nodes/{one_view_id}")).json()
            assert two_views["representative_media_id"] == str(second_photo)
            assert two_views["representative_media_source"] == "manual"
            assert two_views["photo_order"] == [
                str(second_photo),
                str(third_photo),
                str(first_photo),
            ]
            assert one_view["representative_media_id"] == str(first_photo)
            assert one_view["photo_order"] == [
                str(first_photo),
                str(third_photo),
                str(second_photo),
            ]

        async with app.state.session_factory() as session:
            source_row = await session.get(Node, source_id)
            assert source_row is not None and source_row.archived_at is not None
