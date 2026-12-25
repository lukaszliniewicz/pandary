import os
import uuid
from collections.abc import Awaitable, Callable
from pathlib import Path

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AuditEvent,
    ToolConnection,
    Workspace,
    WorkspaceMember,
)
from pandary.main import create_app
from pandary.secret_vault import credential_envelope_version, decrypt_connection_credentials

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


async def _workspace(
    app: FastAPI,
    *,
    owner_id: uuid.UUID,
    role: str,
    suffix: str,
) -> Workspace:
    workspace = Workspace(
        id=uuid.uuid7(),
        owner_account_id=owner_id,
        name=f"Tool lifecycle {suffix}",
        slug=f"tool-lifecycle-{suffix}",
    )
    async with app.state.session_factory() as session:
        session.add(workspace)
        session.add(
            WorkspaceMember(
                id=uuid.uuid7(),
                workspace_id=workspace.id,
                account_id=owner_id,
                role=role,
            )
        )
        await session.commit()
    return workspace


async def _login(
    client: httpx.AsyncClient,
    *,
    email: str,
    password: str,
    workspace_slug: str,
) -> dict[str, str]:
    response = await client.post(
        "/api/v1/auth/login",
        json={"email": email, "password": password, "workspace_slug": workspace_slug},
    )
    assert response.status_code == 200, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}


@pytest.mark.asyncio
async def test_tool_connection_edit_credentials_retire_restore_and_refusals(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    requests: list[httpx.Request] = []
    reject = False
    during_probe: Callable[[], Awaitable[None]] | None = None

    async def handler(request: httpx.Request) -> httpx.Response:
        nonlocal during_probe
        requests.append(request)
        if during_probe is not None:
            action, during_probe = during_probe, None
            await action()
        if reject:
            return httpx.Response(401, json={"error": "rejected-secret"})
        return httpx.Response(
            200,
            json={"data": {"results": [{"title": "ok", "url": "https://example.test"}]}},
        )

    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("tool-lifecycle-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            original_http = app.state.external_http
            app.state.external_http = httpx.AsyncClient(
                transport=httpx.MockTransport(handler), follow_redirects=False
            )
            await original_http.aclose()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                email = "tool-lifecycle@example.test"
                password = "a long tool lifecycle password"
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={"email": email, "password": password, "workspace_name": "Tools"},
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
                owner_id = uuid.UUID(bootstrap.json()["account"]["id"])

                created = await client.post(
                    "/api/v1/tool-connections",
                    headers=headers,
                    json={
                        "adapter_type": "jina_search",
                        "display_name": "Lifecycle Jina",
                        "credentials": {"api_key": "old-tool-secret"},
                    },
                )
                assert created.status_code == 201, created.text
                connection = created.json()
                connection_id = connection["id"]
                assert connection["version"] == 1
                tested = await client.post(
                    f"/api/v1/tool-connections/{connection_id}/test", headers=headers
                )
                assert tested.status_code == 200, tested.text
                activated = await client.post(
                    f"/api/v1/tool-connections/{connection_id}/activate", headers=headers
                )
                assert activated.status_code == 200, activated.text
                active_version = activated.json()["version"]
                assert activated.json()["lifecycle_state"] == "active"
                last_tested = activated.json()["last_tested_at"]

                renamed = await client.patch(
                    f"/api/v1/tool-connections/{connection_id}",
                    headers=headers,
                    json={
                        "expected_version": active_version,
                        "display_name": "Renamed Jina",
                    },
                )
                assert renamed.status_code == 200, renamed.text
                assert renamed.json()["display_name"] == "Renamed Jina"
                assert renamed.json()["lifecycle_state"] == "active"
                assert renamed.json()["health_state"] == "healthy"
                assert renamed.json()["last_tested_at"] == last_tested
                assert renamed.json()["version"] == active_version + 1

                refused_edit = await client.patch(
                    f"/api/v1/tool-connections/{connection_id}",
                    headers=headers,
                    json={
                        "expected_version": active_version + 1,
                        "display_name": "Again",
                        "rate_limits": {"requests_per_minute": 5},
                    },
                )
                assert refused_edit.status_code == 409, refused_edit.text
                assert "add a new connection" in refused_edit.json()["detail"]

                rotated = await client.post(
                    f"/api/v1/tool-connections/{connection_id}/rotate-credentials",
                    headers=headers,
                    json={
                        "expected_version": active_version + 1,
                        "credentials": {"api_key": "new-tool-secret"},
                    },
                )
                assert rotated.status_code == 200, rotated.text
                assert rotated.json()["success"] is True
                assert rotated.json()["detail"] == "Replacement credentials were validated."
                assert "new-tool-secret" not in rotated.text
                assert requests[-1].headers["authorization"] == "Bearer new-tool-secret"
                async with app.state.session_factory() as session:
                    stored = await session.get(ToolConnection, uuid.UUID(connection_id))
                    assert stored is not None
                    assert stored.lifecycle_state == "active"
                    assert stored.health_state == "healthy"
                    assert stored.version == active_version + 2
                    assert decrypt_connection_credentials(
                        stored.credential_ciphertext or b"",
                        settings=app.state.settings,
                        workspace_id=stored.workspace_id,
                        record_id=stored.id,
                        record_type="tool_connection",
                        envelope_version=credential_envelope_version(stored),
                        key_id=stored.credential_key_id,
                    ) == {"api_key": "new-tool-secret"}
                    before_failed = (
                        stored.version,
                        stored.credential_ciphertext,
                        stored.last_tested_at,
                    )

                reject = True
                failed = await client.post(
                    f"/api/v1/tool-connections/{connection_id}/rotate-credentials",
                    headers=headers,
                    json={
                        "expected_version": before_failed[0],
                        "credentials": {"api_key": "rejected-tool-secret"},
                    },
                )
                assert failed.status_code == 200, failed.text
                assert failed.json()["success"] is False
                assert failed.json()["detail"] == "Replacement credentials could not be validated."
                assert "rejected-tool-secret" not in failed.text
                async with app.state.session_factory() as session:
                    stored = await session.get(ToolConnection, uuid.UUID(connection_id))
                    assert stored is not None
                    assert (
                        stored.version,
                        stored.credential_ciphertext,
                        stored.last_tested_at,
                    ) == before_failed
                reject = False

                stale = await client.post(
                    f"/api/v1/tool-connections/{connection_id}/rotate-credentials",
                    headers=headers,
                    json={
                        "expected_version": 1,
                        "credentials": {"api_key": "stale-tool-secret"},
                    },
                )
                assert stale.status_code == 409, stale.text
                assert stale.json()["detail"]["code"] == "version_conflict"

                policy = await client.post(
                    "/api/v1/tool-policies",
                    headers=headers,
                    json={
                        "stable_key": "lifecycle_policy",
                        "display_name": "Lifecycle policy",
                        "privacy_rules": {"allow_sensitive_queries": True},
                        "grants": [
                            {
                                "tool_name": "web.search",
                                "tool_connection_id": connection_id,
                                "execution_mode": "automatic",
                            }
                        ],
                    },
                )
                assert policy.status_code == 201, policy.text
                policy_id = policy.json()["id"]
                assert (
                    await client.post(f"/api/v1/tool-policies/{policy_id}/test", headers=headers)
                ).json()["valid"] is True
                assert (
                    await client.post(
                        f"/api/v1/tool-policies/{policy_id}/activate", headers=headers
                    )
                ).status_code == 200
                refused_retire = await client.post(
                    f"/api/v1/tool-connections/{connection_id}/retire", headers=headers
                )
                assert refused_retire.status_code == 409, refused_retire.text
                detail = refused_retire.json()["detail"]
                assert detail["code"] == "tool_connection_in_use"
                assert detail["policies"][0]["stable_key"] == "lifecycle_policy"
                assert "Lifecycle policy" in detail["message"]

                replacement_policy = await client.post(
                    "/api/v1/tool-policies",
                    headers=headers,
                    json={
                        "stable_key": "lifecycle_policy",
                        "display_name": "Lifecycle policy",
                        "grants": [],
                    },
                )
                assert replacement_policy.status_code == 201, replacement_policy.text
                replacement_id = replacement_policy.json()["id"]
                assert (
                    await client.post(
                        f"/api/v1/tool-policies/{replacement_id}/test", headers=headers
                    )
                ).json()["valid"] is True
                assert (
                    await client.post(
                        f"/api/v1/tool-policies/{replacement_id}/activate", headers=headers
                    )
                ).status_code == 200

                retired = await client.post(
                    f"/api/v1/tool-connections/{connection_id}/retire", headers=headers
                )
                assert retired.status_code == 200, retired.text
                assert retired.json()["lifecycle_state"] == "retired"
                retired_version = retired.json()["version"]
                assert (
                    await client.post(
                        f"/api/v1/tool-connections/{connection_id}/retire", headers=headers
                    )
                ).status_code == 409
                assert (
                    await client.post(
                        f"/api/v1/tool-connections/{connection_id}/rotate-credentials",
                        headers=headers,
                        json={
                            "expected_version": retired_version,
                            "credentials": {"api_key": "retired-tool-secret"},
                        },
                    )
                ).status_code == 409
                assert (
                    await client.patch(
                        f"/api/v1/tool-connections/{connection_id}",
                        headers=headers,
                        json={"expected_version": retired_version, "display_name": "No"},
                    )
                ).status_code == 409

                restored = await client.post(
                    f"/api/v1/tool-connections/{connection_id}/restore", headers=headers
                )
                assert restored.status_code == 200, restored.text
                body = restored.json()
                assert body["lifecycle_state"] == "draft"
                assert body["health_state"] == "unknown"
                assert body["last_tested_at"] is None
                assert body["credential_present"] is True
                assert body["display_name"] == "Renamed Jina"
                assert body["version"] == retired_version + 1
                assert (
                    await client.post(
                        f"/api/v1/tool-connections/{connection_id}/restore", headers=headers
                    )
                ).status_code == 409

                assert (
                    await client.post(
                        f"/api/v1/tool-connections/{connection_id}/test", headers=headers
                    )
                ).status_code == 200
                tested_body = (
                    await client.get("/api/v1/tool-connections", headers=headers)
                ).json()[0]
                assert tested_body["lifecycle_state"] == "tested"
                edited = await client.patch(
                    f"/api/v1/tool-connections/{connection_id}",
                    headers=headers,
                    json={
                        "expected_version": tested_body["version"],
                        "rate_limits": {"requests_per_minute": 7},
                    },
                )
                assert edited.status_code == 200, edited.text
                assert edited.json()["lifecycle_state"] == "draft"
                assert edited.json()["health_state"] == "unknown"
                assert edited.json()["last_tested_at"] is None
                assert edited.json()["rate_limits"]["requests_per_minute"] == 7

                async def retire_now() -> None:
                    async with app.state.session_factory() as session:
                        await session.execute(
                            text(
                                "UPDATE tool_connections SET lifecycle_state = 'retired', "
                                "version = version + 1 WHERE id = :id"
                            ),
                            {"id": connection_id},
                        )
                        await session.commit()

                during_probe = retire_now
                overtaken = await client.post(
                    f"/api/v1/tool-connections/{connection_id}/test", headers=headers
                )
                assert overtaken.status_code == 409, overtaken.text
                assert overtaken.json()["detail"]["code"] == "version_conflict"
                still = (await client.get("/api/v1/tool-connections", headers=headers)).json()[0]
                assert still["lifecycle_state"] == "retired"

                async def step(kind: str, item_id: str, action: str) -> httpx.Response:
                    return await client.post(f"/api/v1/{kind}/{item_id}/{action}", headers=headers)

                for action in ("restore", "test", "activate"):
                    response = await step("tool-connections", connection_id, action)
                    assert response.status_code == 200, response.text
                late_policy = await client.post(
                    "/api/v1/tool-policies",
                    headers=headers,
                    json={
                        "stable_key": "late_policy",
                        "display_name": "Late policy",
                        "privacy_rules": {"allow_sensitive_queries": True},
                        "grants": [
                            {
                                "tool_name": "web.search",
                                "tool_connection_id": connection_id,
                                "execution_mode": "automatic",
                            }
                        ],
                    },
                )
                late_policy_id = late_policy.json()["id"]
                assert (await step("tool-policies", late_policy_id, "test")).json()["valid"] is True
                retired_first = await step("tool-connections", connection_id, "retire")
                assert retired_first.status_code == 200, retired_first.text
                refused_policy = await step("tool-policies", late_policy_id, "activate")
                assert refused_policy.status_code == 409, refused_policy.text
                assert "Renamed Jina" in refused_policy.json()["detail"]

                async with app.state.session_factory() as session:
                    actions = list(
                        (
                            await session.scalars(
                                select(AuditEvent.action).where(
                                    AuditEvent.subject_id == uuid.UUID(connection_id)
                                )
                            )
                        ).all()
                    )
                    assert "tool_connection.updated" in actions
                    assert "tool_connection.credentials_rotated" in actions
                    assert "tool_connection.retired" in actions
                    assert "tool_connection.restored" in actions

                member_workspace = await _workspace(
                    app, owner_id=owner_id, role="member", suffix="member"
                )
                admin_workspace = await _workspace(
                    app, owner_id=owner_id, role="admin", suffix="admin"
                )
                second_workspace = await _workspace(
                    app, owner_id=owner_id, role="owner", suffix="other"
                )
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as member:
                member_headers = await _login(
                    member, email=email, password=password, workspace_slug=member_workspace.slug
                )
                for method, path, payload in (
                    ("PATCH", f"/api/v1/tool-connections/{connection_id}", {"display_name": "X"}),
                    (
                        "POST",
                        f"/api/v1/tool-connections/{connection_id}/rotate-credentials",
                        {"credentials": {"api_key": "member-secret"}},
                    ),
                    ("POST", f"/api/v1/tool-connections/{connection_id}/retire", None),
                    ("POST", f"/api/v1/tool-connections/{connection_id}/restore", None),
                ):
                    response = await member.request(
                        method, path, headers=member_headers, json=payload
                    )
                    assert response.status_code == 403, (method, path, response.text)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as admin:
                admin_headers = await _login(
                    admin, email=email, password=password, workspace_slug=admin_workspace.slug
                )
                admin_connection = await admin.post(
                    "/api/v1/tool-connections",
                    headers=admin_headers,
                    json={
                        "adapter_type": "jina_search",
                        "display_name": "Admin Jina",
                        "credentials": {"api_key": "admin-tool-secret"},
                    },
                )
                assert admin_connection.status_code == 201, admin_connection.text
                assert (
                    await admin.patch(
                        f"/api/v1/tool-connections/{admin_connection.json()['id']}",
                        headers=admin_headers,
                        json={"display_name": "Admin renamed"},
                    )
                ).status_code == 200
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as other:
                other_headers = await _login(
                    other, email=email, password=password, workspace_slug=second_workspace.slug
                )
                for method, path, payload in (
                    ("PATCH", f"/api/v1/tool-connections/{connection_id}", {"display_name": "X"}),
                    (
                        "POST",
                        f"/api/v1/tool-connections/{connection_id}/rotate-credentials",
                        {"credentials": {"api_key": "foreign-secret"}},
                    ),
                    ("POST", f"/api/v1/tool-connections/{connection_id}/retire", None),
                    ("POST", f"/api/v1/tool-connections/{connection_id}/restore", None),
                ):
                    response = await other.request(
                        method, path, headers=other_headers, json=payload
                    )
                    assert response.status_code == 404, (method, path, response.text)
                listed = await other.get("/api/v1/tool-connections")
                assert listed.status_code == 200
                assert connection_id not in listed.text
    finally:
        await _truncate()
