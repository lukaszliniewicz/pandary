"""Database contract for bounded passive batch operations."""

from __future__ import annotations

import base64
import hashlib
import os
import runpy
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest

from pandary.api.passive_batch import router as batch_router
from pandary.db.models import (
    ProcessingRun,
    ProcessingRunCommand,
    StageRun,
    Workspace,
    WorkspaceMember,
)
from pandary.db.models.passive import PassiveWorkItem

_fixtures = runpy.run_path(str(Path(__file__).with_name("test_passive_queue_integration.py")))
_runtime = _fixtures["_runtime"]
_seed_item = _fixtures["_seed_item"]

pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(
        os.environ.get("PANDARY_TEST_DATABASE_URL") is None,
        reason="PANDARY_TEST_DATABASE_URL is not configured",
    ),
]


def _ensure_batch_routes(app: object) -> None:
    if not any(
        getattr(route, "path", "") == "/api/v1/passive-work/batch/claim" for route in app.routes
    ):  # type: ignore[attr-defined]
        app.include_router(batch_router, prefix="/api/v1")  # type: ignore[attr-defined]


@pytest.mark.asyncio
async def test_batch_claim_replay_submit_isolation_and_status(tmp_path: Path) -> None:
    async with _runtime(tmp_path) as (app, client, headers, workspace_id, account_id):
        _ensure_batch_routes(app)
        first_run_id, first_item_id = await _seed_item(
            app, workspace_id=workspace_id, account_id=account_id
        )
        second_run_id, second_item_id = await _seed_item(
            app, workspace_id=workspace_id, account_id=account_id
        )
        async with app.state.session_factory() as session:
            second = await session.get(PassiveWorkItem, second_item_id)
            assert second is not None
            second.packet = {
                **second.packet,
                "response_schema": {
                    "type": "object",
                    "properties": {"when": {"type": "string", "format": "date"}},
                    "required": ["when"],
                    "additionalProperties": False,
                },
            }
            await session.commit()
        operation_id = uuid.uuid7()
        claim_body = {"client_id": "batch", "limit": 2, "operation_id": str(operation_id)}
        path = "/api/v1/passive-work"
        claim = await client.post(f"{path}/batch/claim", headers=headers, json=claim_body)
        assert claim.status_code == 200, claim.text
        claimed = claim.json()["items"]
        assert {entry["item"]["id"] for entry in claimed} == {
            str(first_item_id),
            str(second_item_id),
        }
        replay = await client.post(f"{path}/batch/claim", headers=headers, json=claim_body)
        assert replay.status_code == 200
        assert replay.json() == claim.json()
        changed = await client.post(
            f"{path}/batch/claim", headers=headers, json={**claim_body, "limit": 1}
        )
        assert changed.status_code == 409
        empty = await client.post(
            f"{path}/batch/claim",
            headers=headers,
            json={**claim_body, "operation_id": str(uuid.uuid7())},
        )
        assert empty.status_code == 200 and empty.json()["items"] == []

        by_id = {entry["item"]["id"]: entry for entry in claimed}
        submitted = await client.post(
            f"{path}/batch/submit",
            headers=headers,
            json={
                "items": [
                    {
                        "item_id": str(first_item_id),
                        "claim_token": by_id[str(first_item_id)]["claim_token"],
                        "result": {"title": "Lamp"},
                    },
                    {
                        "item_id": str(second_item_id),
                        "claim_token": by_id[str(second_item_id)]["claim_token"],
                        "result": {"when": "REJECTED-VALUE"},
                    },
                ]
            },
        )
        assert submitted.status_code == 200, submitted.text
        assert [entry["status"] for entry in submitted.json()["items"]] == ["submitted", "error"]
        assert submitted.json()["items"][1]["http_status"] == 422
        assert "REJECTED-VALUE" not in submitted.text
        async with app.state.session_factory() as session:
            first = await session.get(PassiveWorkItem, first_item_id)
            second = await session.get(PassiveWorkItem, second_item_id)
            assert first is not None and first.state == "submitted"
            assert second is not None and second.state == "claimed"
        retry = await client.post(
            f"{path}/batch/submit",
            headers=headers,
            json={
                "items": [
                    {
                        "item_id": str(first_item_id),
                        "claim_token": by_id[str(first_item_id)]["claim_token"],
                        "result": {"title": "Lamp"},
                    }
                ]
            },
        )
        assert retry.status_code == 200
        assert retry.json()["items"][0]["status"] == "submitted"
        async with app.state.session_factory() as session:
            first = await session.get(PassiveWorkItem, first_item_id)
            assert first is not None
            first.state = "consumed"
            await session.commit()
        consumed_retry = await client.post(
            f"{path}/batch/submit",
            headers=headers,
            json={
                "items": [
                    {
                        "item_id": str(first_item_id),
                        "claim_token": by_id[str(first_item_id)]["claim_token"],
                        "result": {"title": "Lamp"},
                    }
                ]
            },
        )
        assert consumed_retry.status_code == 200
        assert consumed_retry.json()["items"][0]["receipt"]["state"] == "consumed"
        async with app.state.session_factory() as session:
            second = await session.get(PassiveWorkItem, second_item_id)
            first_run = await session.get(ProcessingRun, first_run_id)
            assert second is not None and first_run is not None
            second_stage = await session.get(StageRun, second.stage_run_id)
            assert second_stage is not None
            second_stage.validation_report = {
                "issues": ["issue" * 120] * 101,
                "proposals_applied": 2**40,
                "proposals_proposed": "bad-count",
            }
            first_run.failure_detail = "failure" * 100
            await session.commit()
        states = await client.post(
            f"{path}/batch/status",
            json={"item_ids": [str(first_item_id), str(second_item_id)]},
        )
        assert states.status_code == 200, states.text
        assert [entry["state"] for entry in states.json()["items"]] == [
            "consumed",
            "claimed",
        ]
        assert states.json()["items"][0]["run_id"] == str(first_run_id)
        assert states.json()["items"][1]["run_id"] == str(second_run_id)
        assert len(states.json()["items"][0]["failure_detail"]) == 500
        assert len(states.json()["items"][1]["validation_summary"]["issues"]) == 100
        assert len(states.json()["items"][1]["validation_summary"]["issues"][0]) == 500
        assert states.json()["items"][1]["validation_summary"]["proposals_applied"] == 2**31 - 1
        assert "proposals_proposed" not in states.json()["items"][1]["validation_summary"]
        assert "packet" not in states.text and "result" not in states.text
        missing_id = uuid.uuid7()
        mixed = await client.post(
            f"{path}/batch/status",
            json={"item_ids": [str(first_item_id), str(missing_id), str(second_item_id)]},
        )
        assert mixed.status_code == 200, mixed.text
        assert [entry["item_id"] for entry in mixed.json()["items"]] == [
            str(first_item_id),
            str(missing_id),
            str(second_item_id),
        ]
        assert mixed.json()["items"][1] == {
            "item_id": str(missing_id),
            "status": "error",
            "http_status": 404,
            "detail": "Passive work item not found",
        }


@pytest.mark.asyncio
async def test_batch_cancel_expired_lease_and_frozen_media(tmp_path: Path) -> None:
    async with _runtime(tmp_path) as (app, client, headers, workspace_id, account_id):
        _ensure_batch_routes(app)
        run_id, item_id = await _seed_item(app, workspace_id=workspace_id, account_id=account_id)
        content = b"frozen-media-bytes"
        async with app.state.session_factory() as session:
            item = await session.get(PassiveWorkItem, item_id)
            assert item is not None
            item.packet = {
                **item.packet,
                "media": [
                    {"mime_type": "image/png", "data": base64.b64encode(content).decode("ascii")}
                ],
                "media_manifest": [
                    {
                        "ref": "attachment_1",
                        "mime_type": "image/png",
                        "byte_size": len(content),
                        "sha256": hashlib.sha256(content).hexdigest(),
                    }
                ],
            }
            await session.commit()
        path = "/api/v1/passive-work"
        claim = await client.post(
            f"{path}/batch/claim",
            headers=headers,
            json={"client_id": "batch", "operation_id": str(uuid.uuid7())},
        )
        assert claim.status_code == 200, claim.text
        entry = claim.json()["items"][0]
        assert entry["item"]["packet"]["media"][0]["byte_size"] == len(content)
        assert base64.b64encode(content).decode("ascii") not in claim.text
        media = await client.get(f"{path}/{item_id}/media/1")
        assert media.status_code == 200 and media.content == content
        assert media.headers["cache-control"] == "no-store"
        assert media.headers["x-content-type-options"] == "nosniff"
        assert (await client.get(f"{path}/{item_id}/media/2")).status_code == 404
        async with app.state.session_factory() as session:
            item = await session.get(PassiveWorkItem, item_id)
            assert item is not None
            item.lease_until = datetime.now(UTC) - timedelta(seconds=1)
            await session.commit()
        expired = await client.post(
            f"{path}/batch/submit",
            headers=headers,
            json={
                "items": [
                    {
                        "item_id": str(item_id),
                        "claim_token": entry["claim_token"],
                        "result": {"title": "Lamp"},
                    }
                ]
            },
        )
        assert expired.status_code == 200
        assert expired.json()["items"][0]["http_status"] == 409
        async with app.state.session_factory() as session:
            session.add(
                ProcessingRunCommand(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    processing_run_id=run_id,
                    command_type="cancel",
                    requested_by_account_id=account_id,
                )
            )
            await session.commit()
        no_cancel_claim = await client.post(
            f"{path}/batch/claim",
            headers=headers,
            json={"client_id": "batch", "operation_id": str(uuid.uuid7())},
        )
        assert no_cancel_claim.status_code == 200
        assert no_cancel_claim.json()["items"] == []
        async with app.state.session_factory() as session:
            item = await session.get(PassiveWorkItem, item_id)
            assert item is not None
            item.packet = {
                **item.packet,
                "media_manifest": [{**item.packet["media_manifest"][0], "sha256": "0" * 64}],
            }
            await session.commit()
        corrupt = await client.get(f"{path}/{item_id}/media/1")
        assert corrupt.status_code == 409


@pytest.mark.asyncio
async def test_batch_status_and_media_hide_foreign_workspace(tmp_path: Path) -> None:
    async with _runtime(tmp_path) as (app, _client, _headers, workspace_id, account_id):
        _ensure_batch_routes(app)
        _, item_id = await _seed_item(app, workspace_id=workspace_id, account_id=account_id)
        foreign_id = uuid.uuid7()
        foreign_slug = f"foreign-{foreign_id.hex[:12]}"
        async with app.state.session_factory() as session:
            session.add(
                Workspace(
                    id=foreign_id,
                    owner_account_id=account_id,
                    name="Foreign workspace",
                    slug=foreign_slug,
                )
            )
            await session.flush()
            session.add(
                WorkspaceMember(
                    id=uuid.uuid7(),
                    workspace_id=foreign_id,
                    account_id=account_id,
                    role="owner",
                )
            )
            await session.commit()
        async with httpx.AsyncClient(
            transport=httpx.ASGITransport(app=app), base_url="http://test"
        ) as foreign:
            login = await foreign.post(
                "/api/v1/auth/login",
                json={
                    "email": "passive@example.test",
                    "password": "passive integration password",
                    "workspace_slug": foreign_slug,
                    "client_kind": "web",
                    "device": {
                        "id": str(uuid.uuid7()),
                        "display_name": "Foreign browser",
                        "platform": "web",
                    },
                },
            )
            assert login.status_code == 200, login.text
            status = await foreign.post(
                "/api/v1/passive-work/batch/status", json={"item_ids": [str(item_id)]}
            )
            assert status.status_code == 200
            assert status.json()["items"] == [
                {
                    "item_id": str(item_id),
                    "status": "error",
                    "http_status": 404,
                    "detail": "Passive work item not found",
                }
            ]
            media = await foreign.get(f"/api/v1/passive-work/{item_id}/media/1")
            assert media.status_code == 404
