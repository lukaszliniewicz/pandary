"""Physical label marking is editable independently of print history and code."""

from __future__ import annotations

import asyncio
import os
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr, ValidationError
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.api.labels import LabelMarkingUpdate
from pandary.config import Settings
from pandary.main import create_app


def test_label_marking_contract_rejects_unknown_methods() -> None:
    with pytest.raises(ValidationError):
        LabelMarkingUpdate(expected_version=1, marking_method="sticker")
    assert (
        LabelMarkingUpdate(
            expected_version=1,
            marking_method="handwritten",
        ).marking_method
        == "handwritten"
    )


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.skipif(
    os.environ.get("PANDARY_TEST_DATABASE_URL") is None,
    reason="PANDARY_TEST_DATABASE_URL is not configured",
)
async def test_label_marking_update_preserves_identity_and_is_replay_safe(
    tmp_path: Path,
) -> None:
    database_url = os.environ["PANDARY_TEST_DATABASE_URL"]
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()

    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(database_url),
            media_root=tmp_path,
            secret_key=SecretStr("label-marking-test-secret"),
        )
    )
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client,
        ):
            bootstrap = await client.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "label-marking@example.test",
                    "password": "an appropriately long password",
                    "workspace_name": "Home",
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
            created = await client.post(
                "/api/v1/nodes",
                headers=headers,
                json={
                    "id": str(uuid.uuid7()),
                    "operation_id": str(uuid.uuid7()),
                    "kind_key": "item",
                    "provisional_name": "Cable box",
                },
            )
            assert created.status_code == 201, created.text
            node_id = created.json()["id"]

            made = await client.post(
                "/api/v1/labels",
                headers=headers,
                json={"node_id": node_id, "print_mode": "skip"},
            )
            assert made.status_code == 201, made.text
            original = made.json()[0]
            assert original["marking_method"] == "unrecorded"
            assert original["version"] == 1
            label_id = original["id"]
            operation_id = str(uuid.uuid7())
            patch = {
                "operation_id": operation_id,
                "expected_version": 1,
                "marking_method": "handwritten",
            }
            updated = await client.patch(
                f"/api/v1/labels/{label_id}/marking",
                headers=headers,
                json=patch,
            )
            assert updated.status_code == 200, updated.text
            result = updated.json()
            assert result["marking_method"] == "handwritten"
            assert result["version"] == 2
            assert result["token"] == original["token"]
            assert result["human_code"] == original["human_code"]

            replay = await client.patch(
                f"/api/v1/labels/{label_id}/marking",
                headers=headers,
                json=patch,
            )
            assert replay.status_code == 200, replay.text
            assert replay.json() == result
            stale = await client.patch(
                f"/api/v1/labels/{label_id}/marking",
                headers=headers,
                json={
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": 1,
                    "marking_method": "printed",
                },
            )
            assert stale.status_code == 409
            fetched = await client.get(f"/api/v1/nodes/{node_id}")
            assert fetched.status_code == 200
            assert fetched.json()["labels"][0]["payload"] == original["payload"]
            assert fetched.json()["labels"][0]["payload"].startswith("P1:")
            assert fetched.json()["labels"][0]["marking_method"] == "handwritten"
            assert fetched.json()["labels"][0]["version"] == 2
            assert fetched.json()["version"] == created.json()["version"] + 2

            printed = await client.patch(
                f"/api/v1/labels/{label_id}/marking",
                headers=headers,
                json={
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": 2,
                    "marking_method": "printed",
                },
            )
            assert printed.status_code == 200
            assert printed.json()["marking_method"] == "printed"
            assert printed.json()["version"] == 3

            revoked = await client.post(f"/api/v1/labels/{label_id}/revoke", headers=headers)
            assert revoked.status_code == 200
            forbidden = await client.patch(
                f"/api/v1/labels/{label_id}/marking",
                headers=headers,
                json={
                    "operation_id": str(uuid.uuid7()),
                    "expected_version": 3,
                    "marking_method": "handwritten",
                },
            )
            assert forbidden.status_code == 404
    finally:
        # The lifespan may already have disposed the engine and cleared app state.
        engine = getattr(app.state, "db_engine", None)
        if engine is not None:
            await engine.dispose()


@pytest.mark.integration
@pytest.mark.asyncio
@pytest.mark.skipif(
    os.environ.get("PANDARY_TEST_DATABASE_URL") is None,
    reason="PANDARY_TEST_DATABASE_URL is not configured",
)
async def test_concurrent_revoke_and_marking_change_do_not_deadlock(tmp_path: Path) -> None:
    """Every label route locks the node first and the label second."""

    database_url = os.environ["PANDARY_TEST_DATABASE_URL"]
    engine = create_async_engine(database_url)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()

    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(database_url),
            media_root=tmp_path,
            secret_key=SecretStr("label-lock-order-secret"),
        )
    )
    try:
        async with (
            app.router.lifespan_context(app),
            httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app), base_url="http://test"
            ) as client,
        ):
            bootstrap = await client.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "label-lock-order@example.test",
                    "password": "an appropriately long password",
                    "workspace_name": "Lock order",
                },
            )
            assert bootstrap.status_code == 201, bootstrap.text
            headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
            created = await client.post(
                "/api/v1/nodes",
                headers=headers,
                json={
                    "id": str(uuid.uuid7()),
                    "operation_id": str(uuid.uuid7()),
                    "kind_key": "item",
                    "provisional_name": "Locked label",
                },
            )
            assert created.status_code == 201, created.text
            made = await client.post(
                "/api/v1/labels",
                headers=headers,
                json={"node_id": created.json()["id"], "print_mode": "skip"},
            )
            assert made.status_code == 201, made.text
            label = made.json()[0]

            revoke, marking = await asyncio.gather(
                client.post(f"/api/v1/labels/{label['id']}/revoke", headers=headers),
                client.patch(
                    f"/api/v1/labels/{label['id']}/marking",
                    headers=headers,
                    json={
                        "operation_id": str(uuid.uuid7()),
                        "expected_version": label["version"],
                        "marking_method": "handwritten",
                    },
                ),
            )
            assert revoke.status_code < 500, revoke.text
            assert marking.status_code < 500, marking.text
            assert revoke.status_code == 200
            assert marking.status_code in {200, 404, 409}
    finally:
        await app.state.db_engine.dispose()
