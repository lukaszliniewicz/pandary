import os
import uuid
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AuditEvent,
    ProviderConnection,
    TranscriptionSetting,
    Workspace,
    WorkspaceMember,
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


def _provider_handler(request: httpx.Request) -> httpx.Response:
    if request.url.path.endswith("/models"):
        return httpx.Response(200, json={"data": []})
    if request.url.path.endswith("/chat/completions"):
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})
    return httpx.Response(404)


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
        name=f"Provider lifecycle {suffix}",
        slug=f"provider-lifecycle-{suffix}",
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


async def _create_tested_model(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    provider_id: str,
    *,
    alias: str = "Lifecycle model",
) -> dict[str, Any]:
    model = await client.post(
        "/api/v1/models",
        headers=headers,
        json={
            "connection_id": provider_id,
            "provider_model_id": "lifecycle-model",
            "display_alias": alias,
            "api_dialect": "openai_chat",
        },
    )
    assert model.status_code == 201, model.text
    tested = await client.post(f"/api/v1/models/{model.json()['id']}/test", headers=headers)
    assert tested.status_code == 200, tested.text
    return cast(dict[str, Any], model.json())


@pytest.mark.asyncio
async def test_provider_rename_retire_restore_and_dependency_refusals(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("provider-lifecycle-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            original_http = app.state.external_http
            app.state.external_http = httpx.AsyncClient(
                transport=httpx.MockTransport(_provider_handler), follow_redirects=False
            )
            await original_http.aclose()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                email = "provider-lifecycle@example.test"
                password = "a long provider lifecycle password"
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={"email": email, "password": password, "workspace_name": "Providers"},
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
                owner_id = uuid.UUID(bootstrap.json()["account"]["id"])

                created = await client.post(
                    "/api/v1/providers",
                    headers=headers,
                    json={
                        "provider_type": "openai_compatible",
                        "display_name": "Lifecycle provider",
                        "base_url": "https://models.example.test/v1",
                        "auth_strategy": "api_key",
                        "credentials": {"api_key": "provider-lifecycle-secret"},
                    },
                )
                assert created.status_code == 201, created.text
                provider_id = created.json()["id"]
                tested = await client.post(f"/api/v1/providers/{provider_id}/test", headers=headers)
                assert tested.status_code == 200, tested.text
                model = await _create_tested_model(client, headers, provider_id)
                model_id = model["id"]
                activated = await client.post(
                    f"/api/v1/models/{model_id}/activate", headers=headers
                )
                assert activated.status_code == 200, activated.text
                active_provider = (await client.get(f"/api/v1/providers/{provider_id}")).json()
                assert active_provider["lifecycle_state"] == "active"
                active_version = active_provider["version"]
                last_tested = active_provider["last_tested_at"]

                renamed = await client.patch(
                    f"/api/v1/providers/{provider_id}",
                    headers=headers,
                    json={"expected_version": active_version, "display_name": "Renamed provider"},
                )
                assert renamed.status_code == 200, renamed.text
                assert renamed.json()["display_name"] == "Renamed provider"
                assert renamed.json()["lifecycle_state"] == "active"
                assert renamed.json()["health_state"] == "healthy"
                assert renamed.json()["last_tested_at"] == last_tested
                assert renamed.json()["version"] == active_version + 1

                refused_edit = await client.patch(
                    f"/api/v1/providers/{provider_id}",
                    headers=headers,
                    json={
                        "expected_version": active_version + 1,
                        "display_name": "Renamed again",
                        "privacy_notes": "not allowed",
                    },
                )
                assert refused_edit.status_code == 409, refused_edit.text
                assert "add a new connection" in refused_edit.json()["detail"]
                assert "retire the old one" in refused_edit.json()["detail"]

                refused_retire = await client.post(
                    f"/api/v1/providers/{provider_id}/retire", headers=headers
                )
                assert refused_retire.status_code == 409, refused_retire.text
                detail = refused_retire.json()["detail"]
                assert detail["code"] == "provider_in_use"
                assert detail["active_models"][0]["display_alias"] == "Lifecycle model"
                assert "Lifecycle model" in detail["message"]

                retired_model = await client.post(
                    f"/api/v1/models/{model_id}/retire", headers=headers
                )
                assert retired_model.status_code == 200, retired_model.text
                retired = await client.post(
                    f"/api/v1/providers/{provider_id}/retire", headers=headers
                )
                assert retired.status_code == 200, retired.text
                assert retired.json()["lifecycle_state"] == "retired"
                retired_version = retired.json()["version"]

                assert (
                    await client.post(f"/api/v1/providers/{provider_id}/retire", headers=headers)
                ).status_code == 409
                retired_patch = await client.patch(
                    f"/api/v1/providers/{provider_id}",
                    headers=headers,
                    json={"expected_version": retired_version, "display_name": "No"},
                )
                assert retired_patch.status_code == 409

                restored = await client.post(
                    f"/api/v1/providers/{provider_id}/restore", headers=headers
                )
                assert restored.status_code == 200, restored.text
                body = restored.json()
                assert body["lifecycle_state"] == "draft"
                assert body["health_state"] == "unknown"
                assert body["last_tested_at"] is None
                assert body["credential_present"] is True
                assert body["base_url"] == "https://models.example.test/v1"
                assert body["display_name"] == "Renamed provider"
                assert body["version"] == retired_version + 1
                assert (
                    await client.post(f"/api/v1/providers/{provider_id}/restore", headers=headers)
                ).status_code == 409

                async with app.state.session_factory() as session:
                    audits = list(
                        (
                            await session.scalars(
                                select(AuditEvent.action).where(
                                    AuditEvent.subject_id == uuid.UUID(provider_id)
                                )
                            )
                        ).all()
                    )
                    assert "provider.updated" in audits
                    assert "provider.retired" in audits
                    assert "provider.restored" in audits
                    stored = await session.get(ProviderConnection, uuid.UUID(provider_id))
                    assert stored is not None
                    assert stored.credential_ciphertext is not None

                moved = await client.patch(
                    f"/api/v1/providers/{provider_id}",
                    headers=headers,
                    json={
                        "expected_version": body["version"],
                        "base_url": "https://elsewhere.example.test/v1",
                    },
                )
                assert moved.status_code == 422, moved.text
                assert moved.json()["detail"]["code"] == "credentials_required"
                same_host = await client.patch(
                    f"/api/v1/providers/{provider_id}",
                    headers=headers,
                    json={
                        "expected_version": body["version"],
                        "base_url": "https://models.example.test:443/v2",
                    },
                )
                assert same_host.status_code == 200, same_host.text
                back = await client.patch(
                    f"/api/v1/providers/{provider_id}",
                    headers=headers,
                    json={
                        "expected_version": same_host.json()["version"],
                        "base_url": "https://models.example.test/v1",
                    },
                )
                assert back.status_code == 200, back.text

                second_model = await _create_tested_model(
                    client, headers, provider_id, alias="Second lifecycle model"
                )
                assert (
                    await client.post(f"/api/v1/providers/{provider_id}/retire", headers=headers)
                ).status_code == 200
                activate_retired = await client.post(
                    f"/api/v1/models/{second_model['id']}/activate", headers=headers
                )
                assert activate_retired.status_code == 409, activate_retired.text
                assert "restore the connection first" in activate_retired.json()["detail"]
                assert (
                    await client.post(f"/api/v1/providers/{provider_id}/restore", headers=headers)
                ).status_code == 200
                assert (
                    await client.post(f"/api/v1/providers/{provider_id}/test", headers=headers)
                ).status_code == 200
                assert (
                    await client.post(
                        f"/api/v1/models/{second_model['id']}/activate", headers=headers
                    )
                ).status_code == 200

                transcription_provider = await client.post(
                    "/api/v1/providers",
                    headers=headers,
                    json={
                        "provider_type": "openai_compatible",
                        "display_name": "Transcription provider",
                        "base_url": "https://transcribe.example.test/v1",
                        "auth_strategy": "api_key",
                        "credentials": {"api_key": "transcription-provider-secret"},
                    },
                )
                assert transcription_provider.status_code == 201, transcription_provider.text
                transcription_provider_id = transcription_provider.json()["id"]
                settings_update = await client.put(
                    "/api/v1/transcription/settings",
                    headers=headers,
                    json={
                        "mode": "remote",
                        "model_id": "whisper-1",
                        "provider_connection_id": transcription_provider_id,
                        "expected_version": 0,
                    },
                )
                assert settings_update.status_code == 200, settings_update.text
                transcription_refusal = await client.post(
                    f"/api/v1/providers/{transcription_provider_id}/retire", headers=headers
                )
                assert transcription_refusal.status_code == 409, transcription_refusal.text
                detail = transcription_refusal.json()["detail"]
                assert detail["code"] == "provider_in_use"
                assert detail["transcription_settings"] == {
                    "mode": "remote",
                    "model_id": "whisper-1",
                }
                assert "transcription" in detail["message"]
                settings_off = await client.put(
                    "/api/v1/transcription/settings",
                    headers=headers,
                    json={"mode": "off", "expected_version": 1},
                )
                assert settings_off.status_code == 200, settings_off.text
                assert (
                    await client.post(
                        f"/api/v1/providers/{transcription_provider_id}/retire", headers=headers
                    )
                ).status_code == 200
                async with app.state.session_factory() as session:
                    setting = await session.get(
                        TranscriptionSetting, uuid.UUID(bootstrap.json()["workspace"]["id"])
                    )
                    assert setting is not None and setting.provider_connection_id is None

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
                for method, path, body in (
                    ("GET", f"/api/v1/providers/{provider_id}", None),
                    (
                        "PATCH",
                        f"/api/v1/providers/{provider_id}",
                        {"expected_version": 1, "display_name": "Member edit"},
                    ),
                    ("POST", f"/api/v1/providers/{provider_id}/retire", None),
                    ("POST", f"/api/v1/providers/{provider_id}/restore", None),
                ):
                    response = await member.request(method, path, headers=member_headers, json=body)
                    assert response.status_code == 403, (method, path, response.text)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as admin:
                admin_headers = await _login(
                    admin, email=email, password=password, workspace_slug=admin_workspace.slug
                )
                admin_provider = await admin.post(
                    "/api/v1/providers",
                    headers=admin_headers,
                    json={
                        "provider_type": "openai_compatible",
                        "display_name": "Admin provider",
                        "base_url": "https://admin.example.test/v1",
                        "auth_strategy": "api_key",
                        "credentials": {"api_key": "admin-provider-secret"},
                    },
                )
                assert admin_provider.status_code == 201, admin_provider.text
                admin_restore = await admin.post(
                    f"/api/v1/providers/{admin_provider.json()['id']}/restore",
                    headers=admin_headers,
                )
                assert admin_restore.status_code == 409, admin_restore.text
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as other:
                other_headers = await _login(
                    other, email=email, password=password, workspace_slug=second_workspace.slug
                )
                for method, path, body in (
                    ("GET", f"/api/v1/providers/{provider_id}", None),
                    (
                        "PATCH",
                        f"/api/v1/providers/{provider_id}",
                        {"expected_version": 1, "display_name": "Foreign edit"},
                    ),
                    ("POST", f"/api/v1/providers/{provider_id}/retire", None),
                    ("POST", f"/api/v1/providers/{provider_id}/restore", None),
                ):
                    response = await other.request(method, path, headers=other_headers, json=body)
                    assert response.status_code == 404, (method, path, response.text)
                listed = await other.get("/api/v1/providers")
                assert listed.status_code == 200
                assert provider_id not in listed.text
    finally:
        await _truncate()
