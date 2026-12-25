import os
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text, update
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import PrintJob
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
async def test_shared_printer_configuration_and_durable_agent_queue(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("printing-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as web:
                bootstrap = await web.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "printer@example.test",
                        "password": "a long printer test password",
                        "workspace_name": "Home",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                web_headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}

                catalogue = await web.get("/api/v1/printer-catalog")
                assert catalogue.status_code == 200, catalogue.text
                revision = catalogue.json()["catalog_revision"]
                assert catalogue.headers["etag"]
                unchanged = await web.get(
                    "/api/v1/printer-catalog",
                    headers={"If-None-Match": catalogue.headers["etag"]},
                )
                assert unchanged.status_code == 304
                assert unchanged.content == b""

                templates = await web.get("/api/v1/label-templates")
                assert templates.status_code == 200, templates.text
                assert templates.json()[0]["stable_key"] == "standard"
                policy = await web.get("/api/v1/printing-policy")
                assert policy.status_code == 200, policy.text
                assert policy.json()["on_label_create"] == "ask"

                device_id = uuid.uuid7()
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as mobile:
                    login = await mobile.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "printer@example.test",
                            "password": "a long printer test password",
                            "client_kind": "mobile",
                            "device": {
                                "id": str(device_id),
                                "display_name": "Printing test phone",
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
                            "display_name": "Android print agent",
                            "catalog_revision": revision,
                            "supported_driver_keys": ["niimbot"],
                            "capabilities": {"fake_transport": True},
                        },
                    )
                    assert agent.status_code == 200, agent.text
                    assert agent.json()["device_id"] == str(device_id)

                    # With no printer configured yet, a label job is parked.
                    parked_label = await web.post(
                        "/api/v1/labels",
                        headers=web_headers,
                        json={"id": str(uuid.uuid7()), "token": str(uuid.uuid4())},
                    )
                    assert parked_label.status_code == 201, parked_label.text
                    parked = await web.post(
                        "/api/v1/print-jobs",
                        headers=web_headers,
                        json={
                            "client_operation_id": str(uuid.uuid7()),
                            "label_id": parked_label.json()[0]["id"],
                        },
                    )
                    assert parked.status_code == 201, parked.text
                    assert parked.json()["state"] == "waiting_for_printer"

                    invalid_profile = await web.post(
                        "/api/v1/printer-profiles",
                        headers=web_headers,
                        json={
                            "display_name": "Unsafe B1",
                            "catalog_model_key": "niimbot_b1",
                            "assigned_agent_id": str(agent_id),
                            "catalog_media_key": ("niimbot_pre_cut_niimbot_b1_b21_50x30mm"),
                            "setting_overrides": {"density": 99},
                        },
                    )
                    assert invalid_profile.status_code == 422

                    profile = await web.post(
                        "/api/v1/printer-profiles",
                        headers=web_headers,
                        json={
                            "display_name": "Garage NIIMBOT B1",
                            "catalog_model_key": "niimbot_b1",
                            "assigned_agent_id": str(agent_id),
                            "catalog_media_key": ("niimbot_pre_cut_niimbot_b1_b21_50x30mm"),
                            "setting_overrides": {"density": 3},
                        },
                    )
                    assert profile.status_code == 201, profile.text
                    profile_id = profile.json()["id"]

                    test_job = await web.post(
                        "/api/v1/print-jobs/test",
                        headers=web_headers,
                        json={"printer_profile_id": profile_id},
                    )
                    assert test_job.status_code == 201, test_job.text
                    assert test_job.json()["kind"] == "test"
                    assert test_job.json()["state"] == "queued"
                    cancelled_test = await web.post(
                        f"/api/v1/print-jobs/{test_job.json()['id']}/cancel",
                        headers=web_headers,
                    )
                    assert cancelled_test.status_code == 200, cancelled_test.text
                    assert cancelled_test.json()["state"] == "cancelled"

                    updated_policy = await web.put(
                        "/api/v1/printing-policy",
                        headers=web_headers,
                        json={
                            "expected_version": policy.json()["version"],
                            "default_profile_id": profile_id,
                            "default_template_key": "standard",
                            "default_template_revision": 1,
                            "on_label_create": "ask",
                            "default_copies": 1,
                        },
                    )
                    assert updated_policy.status_code == 200, updated_policy.text

                    # Once a default printer exists, the agent's next claim picks the
                    # parked job up (re-checks are at most once a minute per job).
                    async with app.state.session_factory() as session:
                        await session.execute(
                            update(PrintJob)
                            .where(PrintJob.id == uuid.UUID(parked.json()["id"]))
                            .values(updated_at=datetime.now(UTC) - timedelta(minutes=2))
                        )
                        await session.commit()
                    parked_claim = await mobile.post(
                        f"/api/v1/print-agents/{agent_id}/claim",
                        headers=mobile_headers,
                        json={"limit": 1, "lease_seconds": 180},
                    )
                    assert parked_claim.status_code == 200, parked_claim.text
                    assert [value["job"]["id"] for value in parked_claim.json()] == [
                        parked.json()["id"]
                    ]
                    assert parked_claim.json()[0]["job"]["profile_snapshot"]["driver_key"] == (
                        "niimbot"
                    )
                    released = await web.post(
                        f"/api/v1/print-jobs/{parked.json()['id']}/cancel",
                        headers=web_headers,
                    )
                    assert released.status_code == 200, released.text

                    configuration = await mobile.get(
                        "/api/v1/printing-configuration",
                        headers=mobile_headers,
                    )
                    assert configuration.status_code == 200, configuration.text
                    configuration_data = configuration.json()
                    assert configuration_data["schema_version"] == 1
                    assert configuration_data["catalog_revision"] == revision
                    assert configuration_data["profiles"][0]["id"] == profile_id
                    assert configuration_data["policy"]["default_profile_id"] == profile_id

                    label = await web.post(
                        "/api/v1/labels",
                        headers=web_headers,
                        json={"id": str(uuid.uuid7()), "token": str(uuid.uuid4())},
                    )
                    assert label.status_code == 201, label.text
                    label_data = label.json()[0]
                    assert label_data["payload"].startswith("P1:")

                    operation_id = uuid.uuid7()
                    job = await web.post(
                        "/api/v1/print-jobs",
                        headers=web_headers,
                        json={
                            "client_operation_id": str(operation_id),
                            "label_id": label_data["id"],
                        },
                    )
                    assert job.status_code == 201, job.text
                    job_data = job.json()
                    assert job_data["state"] == "queued"
                    assert job_data["profile_snapshot"]["driver_key"] == "niimbot"
                    assert job_data["document_snapshot"]["payload"] == label_data["payload"]

                    replay = await web.post(
                        "/api/v1/print-jobs",
                        headers=web_headers,
                        json={
                            "client_operation_id": str(operation_id),
                            "label_id": label_data["id"],
                        },
                    )
                    assert replay.status_code == 201
                    assert replay.json()["id"] == job_data["id"]

                    claim = await mobile.post(
                        f"/api/v1/print-agents/{agent_id}/claim",
                        headers=mobile_headers,
                        json={"limit": 1, "lease_seconds": 180},
                    )
                    assert claim.status_code == 200, claim.text
                    claimed = claim.json()[0]
                    lease_token = claimed["lease_token"]
                    attempt_id = uuid.uuid7()
                    attempt_payload = {
                        "id": str(attempt_id),
                        "lease_token": lease_token,
                        "driver_key": "niimbot",
                        "driver_version": "fake-1",
                    }
                    attempt = await mobile.post(
                        f"/api/v1/print-jobs/{job_data['id']}/attempts",
                        headers=mobile_headers,
                        json=attempt_payload,
                    )
                    assert attempt.status_code == 200, attempt.text
                    assert attempt.json()["id"] == str(attempt_id)
                    repeated_attempt = await mobile.post(
                        f"/api/v1/print-jobs/{job_data['id']}/attempts",
                        headers=mobile_headers,
                        json=attempt_payload,
                    )
                    assert repeated_attempt.status_code == 200, repeated_attempt.text

                    for next_state in ("connecting", "sending", "awaiting_completion"):
                        transition = await mobile.post(
                            f"/api/v1/print-jobs/{job_data['id']}/attempts/{attempt_id}/state",
                            headers=mobile_headers,
                            json={"lease_token": lease_token, "state": next_state},
                        )
                        assert transition.status_code == 200, transition.text
                        assert transition.json()["state"] == next_state

                    finish_payload = {
                        "lease_token": lease_token,
                        "state": "printed",
                        "bytes_sent": 384,
                        "completion_confidence": "printer_ack",
                        "diagnostics": {"transport": "fake"},
                    }
                    finished = await mobile.post(
                        f"/api/v1/print-jobs/{job_data['id']}/attempts/{attempt_id}/finish",
                        headers=mobile_headers,
                        json=finish_payload,
                    )
                    assert finished.status_code == 200, finished.text
                    assert finished.json()["state"] == "printed"
                    repeated_finish = await mobile.post(
                        f"/api/v1/print-jobs/{job_data['id']}/attempts/{attempt_id}/finish",
                        headers=mobile_headers,
                        json=finish_payload,
                    )
                    assert repeated_finish.status_code == 200, repeated_finish.text
                    assert repeated_finish.json()["state"] == "printed"

                    attempts = await web.get(f"/api/v1/print-jobs/{job_data['id']}/attempts")
                    assert attempts.status_code == 200, attempts.text
                    assert attempts.json()[0]["completion_confidence"] == "printer_ack"

                    automatic_label = await web.post(
                        "/api/v1/labels",
                        headers=web_headers,
                        json={
                            "id": str(uuid.uuid7()),
                            "token": str(uuid.uuid4()),
                            "print_mode": "queue",
                        },
                    )
                    assert automatic_label.status_code == 201, automatic_label.text
                    automatic_jobs = await web.get("/api/v1/print-jobs?state=queued")
                    assert automatic_jobs.status_code == 200, automatic_jobs.text
                    assert any(
                        value["label_id"] == automatic_label.json()[0]["id"]
                        for value in automatic_jobs.json()["jobs"]
                    )
    finally:
        await _truncate()
