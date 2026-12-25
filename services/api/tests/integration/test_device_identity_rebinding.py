import asyncio
import os
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import AuditEvent, AuthSession, Device, PrintAgent, PrintJob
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


def _device(device_id: uuid.UUID, name: str, platform: str) -> dict[str, str]:
    return {
        "id": str(device_id),
        "display_name": name,
        "platform": platform,
        "app_version": "identity-rebinding-integration",
        "api_version": "v1",
    }


@pytest.mark.asyncio
async def test_cross_account_device_hint_rotation_and_print_agent_rebinding(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("identity-rebinding-integration-secret"),
        )
    )
    submitted_installation_id = uuid.uuid7()
    second_submitted_installation_id = uuid.uuid7()
    owner_control_device_id = uuid.uuid7()
    stable_agent_id = uuid.uuid7()

    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as owner:
                bootstrap = await owner.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "owner@example.test",
                        "password": "a long owner integration password",
                        "workspace_name": "Home",
                        "client_kind": "web",
                        "device": _device(submitted_installation_id, "Shared browser", "web"),
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                owner_auth = bootstrap.json()
                owner_id = uuid.UUID(owner_auth["account"]["id"])
                owner_workspace_id = uuid.UUID(owner_auth["workspace"]["id"])
                owner_headers = {"X-CSRF-Token": owner_auth["csrf_token"]}

                invited = await owner.post(
                    "/api/v1/identity/members",
                    headers=owner_headers,
                    json={
                        "email": "member@example.test",
                        "temporary_password": "a long member integration password",
                        "display_name": "Member",
                        "role": "admin",
                        "must_change_password": False,
                    },
                )
                assert invited.status_code == 201, invited.text
                member_id = uuid.UUID(invited.json()["account_id"])

                catalogue = await owner.get("/api/v1/printer-catalog")
                assert catalogue.status_code == 200, catalogue.text
                catalogue_revision = catalogue.json()["catalog_revision"]

                logout = await owner.post("/api/v1/auth/logout", headers=owner_headers)
                assert logout.status_code == 204, logout.text

            async def member_login(installation_hint: uuid.UUID) -> dict[str, object]:
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as member:
                    login = await member.post(
                        "/api/v1/auth/login",
                        json={
                            "email": "member@example.test",
                            "password": "a long member integration password",
                            "client_kind": "mobile",
                            "device": _device(installation_hint, "Shared Android", "android"),
                        },
                    )
                    assert login.status_code == 200, login.text
                    return login.json()

            first_member_auth, repeated_member_auth = await asyncio.gather(
                member_login(submitted_installation_id),
                member_login(submitted_installation_id),
            )
            first_member_device_id = uuid.UUID(str(first_member_auth["device_id"]))
            assert first_member_device_id != submitted_installation_id
            assert repeated_member_auth["device_id"] == str(first_member_device_id)
            canonical_replay_auth = await member_login(first_member_device_id)
            assert canonical_replay_auth["device_id"] == str(first_member_device_id)
            member_headers = {"Authorization": f"Bearer {first_member_auth['access_token']}"}

            async with httpx.AsyncClient(transport=transport, base_url="http://test") as member:
                first_agent = await member.post(
                    "/api/v1/print-agents/register",
                    headers=member_headers,
                    json={
                        "id": str(stable_agent_id),
                        "display_name": "Shared Android print agent",
                        "catalog_revision": catalogue_revision,
                        "supported_driver_keys": ["niimbot"],
                        "capabilities": {"simulation": True},
                    },
                )
                assert first_agent.status_code == 200, first_agent.text
                assert first_agent.json()["id"] == str(stable_agent_id)
                assert first_agent.json()["device_id"] == str(first_member_device_id)

                repeated_agent = await member.post(
                    "/api/v1/print-agents/register",
                    headers=member_headers,
                    json={
                        "id": str(stable_agent_id),
                        "display_name": "Shared Android print agent",
                        "catalog_revision": catalogue_revision,
                        "supported_driver_keys": ["niimbot"],
                        "capabilities": {"simulation": True},
                    },
                )
                assert repeated_agent.status_code == 200, repeated_agent.text
                assert repeated_agent.json()["id"] == str(stable_agent_id)
                assert repeated_agent.json()["device_id"] == str(first_member_device_id)

            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as owner_control:
                owner_login = await owner_control.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "owner@example.test",
                        "password": "a long owner integration password",
                        "client_kind": "web",
                        "device": _device(owner_control_device_id, "Owner control browser", "web"),
                    },
                )
                assert owner_login.status_code == 200, owner_login.text
                owner_control_headers = {"X-CSRF-Token": owner_login.json()["csrf_token"]}

                profile = await owner_control.post(
                    "/api/v1/printer-profiles",
                    headers=owner_control_headers,
                    json={
                        "display_name": "Shared printer",
                        "catalog_model_key": "niimbot_b1",
                        "catalog_media_key": "niimbot_pre_cut_niimbot_b1_b21_50x30mm",
                        "assigned_agent_id": str(stable_agent_id),
                    },
                )
                assert profile.status_code == 201, profile.text

                label = await owner_control.post(
                    "/api/v1/labels",
                    headers=owner_control_headers,
                    json={"id": str(uuid.uuid7()), "token": str(uuid.uuid4())},
                )
                assert label.status_code == 201, label.text
                queued_job = await owner_control.post(
                    "/api/v1/print-jobs",
                    headers=owner_control_headers,
                    json={
                        "client_operation_id": str(uuid.uuid7()),
                        "label_id": label.json()[0]["id"],
                        "printer_profile_id": profile.json()["id"],
                    },
                )
                assert queued_job.status_code == 201, queued_job.text
                queued_job_id = uuid.UUID(queued_job.json()["id"])
                race_job = await owner_control.post(
                    "/api/v1/print-jobs",
                    headers=owner_control_headers,
                    json={
                        "client_operation_id": str(uuid.uuid7()),
                        "label_id": label.json()[0]["id"],
                        "printer_profile_id": profile.json()["id"],
                    },
                )
                assert race_job.status_code == 201, race_job.text
                race_job_id = uuid.UUID(race_job.json()["id"])

                owner_second_device_login = await owner_control.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "owner@example.test",
                        "password": "a long owner integration password",
                        "client_kind": "web",
                        "device": _device(
                            second_submitted_installation_id,
                            "Second shared browser",
                            "web",
                        ),
                    },
                )
                assert owner_second_device_login.status_code == 200, owner_second_device_login.text
                owner_control_headers = {
                    "X-CSRF-Token": owner_second_device_login.json()["csrf_token"]
                }
                revoked = await owner_control.post(
                    f"/api/v1/identity/devices/{submitted_installation_id}/revoke",
                    headers=owner_control_headers,
                )
                assert revoked.status_code == 204, revoked.text

            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as member_rebound:
                second_member_auth = await member_login(second_submitted_installation_id)
                rebound_device_id = uuid.UUID(str(second_member_auth["device_id"]))
                assert rebound_device_id not in {
                    submitted_installation_id,
                    first_member_device_id,
                }

                rebound_headers = {"Authorization": f"Bearer {second_member_auth['access_token']}"}
                rebound_agent = await member_rebound.post(
                    "/api/v1/print-agents/register",
                    headers=rebound_headers,
                    json={
                        "id": str(stable_agent_id),
                        "display_name": "Shared Android print agent",
                        "catalog_revision": catalogue_revision,
                        "supported_driver_keys": ["niimbot"],
                        "capabilities": {"simulation": True},
                    },
                )
                assert rebound_agent.status_code == 200, rebound_agent.text
                assert rebound_agent.json()["id"] == str(stable_agent_id)
                assert rebound_agent.json()["device_id"] == str(rebound_device_id)

                claimed_jobs = await member_rebound.post(
                    f"/api/v1/print-agents/{stable_agent_id}/claim",
                    headers=rebound_headers,
                    json={"limit": 1, "lease_seconds": 180},
                )
                assert claimed_jobs.status_code == 200, claimed_jobs.text
                assert [job["job"]["id"] for job in claimed_jobs.json()] == [str(queued_job_id)]
                lease_token = claimed_jobs.json()[0]["lease_token"]

                blocked_claimed_rebind = await member_rebound.post(
                    "/api/v1/print-agents/register",
                    headers=member_headers,
                    json={
                        "id": str(stable_agent_id),
                        "display_name": "Shared Android print agent",
                        "catalog_revision": catalogue_revision,
                        "supported_driver_keys": ["niimbot"],
                        "capabilities": {"simulation": True},
                    },
                )
                assert blocked_claimed_rebind.status_code == 409
                assert blocked_claimed_rebind.json()["detail"] == (
                    "Print agent has active work and cannot be rebound"
                )

                attempt_id = uuid.uuid7()
                started_attempt = await member_rebound.post(
                    f"/api/v1/print-jobs/{queued_job_id}/attempts",
                    headers=rebound_headers,
                    json={
                        "id": str(attempt_id),
                        "lease_token": lease_token,
                        "driver_key": "niimbot",
                        "driver_version": "integration-test",
                    },
                )
                assert started_attempt.status_code == 200, started_attempt.text
                connecting_attempt = await member_rebound.post(
                    f"/api/v1/print-jobs/{queued_job_id}/attempts/{attempt_id}/state",
                    headers=rebound_headers,
                    json={"lease_token": lease_token, "state": "connecting"},
                )
                assert connecting_attempt.status_code == 200, connecting_attempt.text
                sending_attempt = await member_rebound.post(
                    f"/api/v1/print-jobs/{queued_job_id}/attempts/{attempt_id}/state",
                    headers=rebound_headers,
                    json={"lease_token": lease_token, "state": "sending"},
                )
                assert sending_attempt.status_code == 200, sending_attempt.text

                blocked_sending_rebind = await member_rebound.post(
                    "/api/v1/print-agents/register",
                    headers=member_headers,
                    json={
                        "id": str(stable_agent_id),
                        "display_name": "Shared Android print agent",
                        "catalog_revision": catalogue_revision,
                        "supported_driver_keys": ["niimbot"],
                        "capabilities": {"simulation": True},
                    },
                )
                assert blocked_sending_rebind.status_code == 409
                assert blocked_sending_rebind.json()["detail"] == (
                    "Print agent has active work and cannot be rebound"
                )

                finished_attempt = await member_rebound.post(
                    f"/api/v1/print-jobs/{queued_job_id}/attempts/{attempt_id}/finish",
                    headers=rebound_headers,
                    json={
                        "lease_token": lease_token,
                        "state": "printed",
                        "bytes_sent": 12,
                        "completion_confidence": "printer_ack",
                    },
                )
                assert finished_attempt.status_code == 200, finished_attempt.text

                async def claim_queued_job() -> httpx.Response:
                    async with httpx.AsyncClient(
                        transport=transport,
                        base_url="http://test",
                    ) as racing_client:
                        return await racing_client.post(
                            f"/api/v1/print-agents/{stable_agent_id}/claim",
                            headers=rebound_headers,
                            json={"limit": 1, "lease_seconds": 180},
                        )

                async def rebind_queued_agent() -> httpx.Response:
                    async with httpx.AsyncClient(
                        transport=transport,
                        base_url="http://test",
                    ) as racing_client:
                        return await racing_client.post(
                            "/api/v1/print-agents/register",
                            headers=member_headers,
                            json={
                                "id": str(stable_agent_id),
                                "display_name": "Shared Android print agent",
                                "catalog_revision": catalogue_revision,
                                "supported_driver_keys": ["niimbot"],
                                "capabilities": {"simulation": True},
                            },
                        )

                claim_race, rebind_race = await asyncio.gather(
                    claim_queued_job(),
                    rebind_queued_agent(),
                )
                assert (claim_race.status_code, rebind_race.status_code) in {
                    (200, 409),
                    (404, 200),
                }

            async with app.state.session_factory() as session:
                original_device = await session.get(Device, submitted_installation_id)
                assert original_device is not None
                assert original_device.account_id == owner_id
                assert original_device.workspace_id == owner_workspace_id
                assert original_device.revoked_at is not None
                member_hint_devices = list(
                    await session.scalars(
                        select(Device).where(
                            Device.workspace_id == owner_workspace_id,
                            Device.account_id == member_id,
                            Device.installation_hint == submitted_installation_id,
                        )
                    )
                )
                assert [device.id for device in member_hint_devices] == [first_member_device_id]
                assert (
                    await session.scalar(
                        select(AuthSession).where(
                            AuthSession.device_id == submitted_installation_id,
                            AuthSession.revoked_at.is_not(None),
                        )
                    )
                    is not None
                )
                assert (
                    await session.scalar(select(PrintAgent).where(PrintAgent.id == stable_agent_id))
                    is not None
                )
                rotation_events = list(
                    await session.scalars(
                        select(AuditEvent).where(
                            AuditEvent.workspace_id == owner_workspace_id,
                            AuditEvent.actor_account_id == member_id,
                            AuditEvent.action == "identity.device_hint_rotated",
                        )
                    )
                )
                assert (
                    sum(
                        event.detail.get("hinted_device_id") == str(submitted_installation_id)
                        for event in rotation_events
                    )
                    == 1
                )
                assert (
                    await session.scalar(
                        select(PrintJob).where(
                            PrintJob.id == queued_job_id,
                            PrintJob.target_agent_id == stable_agent_id,
                            PrintJob.state == "printed",
                        )
                    )
                    is not None
                )
                assert (
                    await session.scalar(
                        select(PrintJob).where(
                            PrintJob.id == race_job_id,
                            PrintJob.target_agent_id == stable_agent_id,
                            PrintJob.state.in_({"queued", "claimed"}),
                        )
                    )
                    is not None
                )
                assert (
                    await session.scalar(
                        select(AuditEvent).where(
                            AuditEvent.workspace_id == owner_workspace_id,
                            AuditEvent.action == "print_agent.rebound",
                            AuditEvent.subject_id == stable_agent_id,
                        )
                    )
                    is not None
                )

            async with httpx.AsyncClient(
                transport=transport,
                base_url="http://test",
            ) as revoked_owner:
                revoked_owner_login = await revoked_owner.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "owner@example.test",
                        "password": "a long owner integration password",
                        "client_kind": "web",
                        "device": _device(submitted_installation_id, "Shared browser", "web"),
                    },
                )
                assert revoked_owner_login.status_code == 403
                assert revoked_owner_login.json()["detail"] == "Device revoked"
    finally:
        await app.state.external_http.aclose()
