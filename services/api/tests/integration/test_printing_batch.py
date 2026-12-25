"""A label batch resolves its shared print configuration once."""

import hashlib
import json
import os
import uuid
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import create_async_engine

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


@pytest.mark.asyncio
async def test_label_batch_resolves_one_shared_snapshot_and_matches_single_jobs(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("printing-batch-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as web:
                bootstrap = await web.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "printer-batch@example.test",
                        "password": "a long printer batch test password",
                        "workspace_name": "Home",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
                catalogue = await web.get("/api/v1/printer-catalog")
                assert catalogue.status_code == 200, catalogue.text
                revision = catalogue.json()["catalog_revision"]

                async with httpx.AsyncClient(
                    transport=transport,
                    base_url="http://test",
                ) as mobile:
                    login = await mobile.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "printer-batch@example.test",
                            "password": "a long printer batch test password",
                            "client_kind": "mobile",
                            "device": {
                                "id": str(uuid.uuid7()),
                                "display_name": "Batch test phone",
                                "platform": "android",
                                "app_version": "test",
                            },
                        },
                    )
                    assert login.status_code == 200, login.text
                    mobile_headers = {"Authorization": f"Bearer {login.json()['access_token']}"}
                    agent_id = uuid.uuid7()
                    agent = await mobile.post(
                        "/api/v1/print-agents/register",
                        headers=mobile_headers,
                        json={
                            "id": str(agent_id),
                            "display_name": "Batch test agent",
                            "catalog_revision": revision,
                            "supported_driver_keys": ["niimbot"],
                            "capabilities": {"fake_transport": True},
                        },
                    )
                    assert agent.status_code == 200, agent.text

                profile = await web.post(
                    "/api/v1/printer-profiles",
                    headers=headers,
                    json={
                        "display_name": "Garage NIIMBOT B1",
                        "catalog_model_key": "niimbot_b1",
                        "assigned_agent_id": str(agent_id),
                        "catalog_media_key": "niimbot_pre_cut_niimbot_b1_b21_50x30mm",
                        "setting_overrides": {"density": 3},
                    },
                )
                assert profile.status_code == 201, profile.text
                profile_id = profile.json()["id"]
                policy = await web.get("/api/v1/printing-policy")
                assert policy.status_code == 200, policy.text
                updated_policy = await web.put(
                    "/api/v1/printing-policy",
                    headers=headers,
                    json={
                        "expected_version": policy.json()["version"],
                        "default_profile_id": profile_id,
                        "default_template_key": "standard",
                        "default_template_revision": 1,
                        "on_label_create": "queue",
                        "default_copies": 2,
                    },
                )
                assert updated_policy.status_code == 200, updated_policy.text

                statements: list[str] = []

                def count_statement(*args: Any, **kwargs: Any) -> None:
                    statements.append(str(args[2]))

                engine = app.state.db_engine.sync_engine
                event.listen(engine, "before_cursor_execute", count_statement)
                try:
                    batch = await web.post(
                        "/api/v1/labels",
                        headers=headers,
                        json={"count": 3, "print_mode": "queue"},
                    )
                    assert batch.status_code == 201, batch.text
                    batch_labels = batch.json()
                finally:
                    event.remove(engine, "before_cursor_execute", count_statement)

                selections = [
                    statement.lstrip().upper()
                    for statement in statements
                    if statement.lstrip().upper().startswith("SELECT")
                ]
                for table, expected in (
                    ("PRINTING_POLICIES", 2),
                    ("PRINTER_PROFILES", 1),
                    ("LABEL_TEMPLATE_REVISIONS", 1),
                    ("PRINT_AGENTS", 1),
                ):
                    actual = sum(1 for statement in selections if f" {table} " in statement)
                    assert actual == expected, (table, actual, selections)

                jobs = await web.get("/api/v1/print-jobs?state=queued")
                assert jobs.status_code == 200, jobs.text
                by_label = {job["label_id"]: job for job in jobs.json()["jobs"]}
                batch_jobs = [by_label[label["id"]] for label in batch_labels]
                assert len(batch_jobs) == 3

                single_label = await web.post(
                    "/api/v1/labels",
                    headers=headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "token": str(uuid.uuid4()),
                        "print_mode": "queue",
                    },
                )
                assert single_label.status_code == 201, single_label.text
                single_jobs = await web.get("/api/v1/print-jobs?state=queued")
                assert single_jobs.status_code == 200, single_jobs.text
                single_job = next(
                    job
                    for job in single_jobs.json()["jobs"]
                    if job["label_id"] == single_label.json()[0]["id"]
                )

                for label, job in zip(batch_labels, batch_jobs, strict=True):
                    assert job["kind"] == "label"
                    assert job["copies"] == 2
                    assert job["document_snapshot"] == {
                        "schema_version": 1,
                        "label_id": label["id"],
                        "payload": label["payload"],
                        "human_code": label["human_code"],
                        "code": None,
                        "name": None,
                        "kind": None,
                        "breadcrumb": [],
                    }
                    assert job["template_snapshot"] == single_job["template_snapshot"]
                    assert job["media_snapshot"] == single_job["media_snapshot"]
                    assert job["profile_snapshot"] == single_job["profile_snapshot"]
                    assert job["copies"] == single_job["copies"]
                    snapshot = {
                        "document": job["document_snapshot"],
                        "template": job["template_snapshot"],
                        "media": job["media_snapshot"],
                        "profile": job["profile_snapshot"],
                        "copies": job["copies"],
                    }
                    assert (
                        job["content_sha256"]
                        == hashlib.sha256(
                            json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
                        ).hexdigest()
                    )
    finally:
        await _truncate()
