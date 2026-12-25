import asyncio
import json
import os
import uuid
from pathlib import Path
from typing import cast

import httpx
import pytest
from fastapi import FastAPI
from pydantic import SecretStr
from sqlalchemy import select, text, update
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    AuditEvent,
    ModelEndpoint,
    ModelRoleRevision,
    ProcessingProfileRevision,
    ProcessingStageRevision,
    ProviderConnection,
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


async def _bootstrap_active_provider(
    client: httpx.AsyncClient,
) -> tuple[dict[str, str], dict[str, object], dict[str, object]]:
    email = f"credential-rotation-{uuid.uuid7()}@example.test"
    bootstrap = await client.post(
        "/api/v1/auth/bootstrap",
        json={
            "email": email,
            "password": "a long provider credential rotation password",
            "workspace_name": "Credential rotation workshop",
        },
    )
    assert bootstrap.status_code == 201, bootstrap.text
    headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
    provider = await client.post(
        "/api/v1/providers",
        headers=headers,
        json={
            "provider_type": "openai_compatible",
            "display_name": "Active credential provider",
            "base_url": "https://models.example.test/v1",
            "auth_strategy": "api_key",
            "credentials": {"api_key": "old-provider-secret"},
        },
    )
    assert provider.status_code == 201, provider.text
    provider_id = provider.json()["id"]
    tested_provider = await client.post(f"/api/v1/providers/{provider_id}/test", headers=headers)
    assert tested_provider.status_code == 200, tested_provider.text
    model = await client.post(
        "/api/v1/models",
        headers=headers,
        json={
            "connection_id": provider_id,
            "provider_model_id": "credential-model",
            "display_alias": "Credential model",
            "api_dialect": "openai_chat",
            "capabilities": [
                {"key": "input.text", "value": True},
                {"key": "input.image", "value": True},
                {"key": "output.text", "value": True},
                {"key": "output.structured", "value": True},
            ],
        },
    )
    assert model.status_code == 201, model.text
    tested_model = await client.post(f"/api/v1/models/{model.json()['id']}/test", headers=headers)
    assert tested_model.status_code == 200, tested_model.text
    activated_model = await client.post(
        f"/api/v1/models/{model.json()['id']}/activate",
        headers=headers,
    )
    assert activated_model.status_code == 200, activated_model.text
    assert activated_model.json()["lifecycle_state"] == "active"

    roles = await client.get("/api/v1/model-roles")
    assert roles.status_code == 200, roles.text
    role = next(item for item in roles.json() if item["key"] == "quick_digest")
    role_revision = await client.post(
        f"/api/v1/model-roles/{role['id']}/revisions",
        headers=headers,
        json={"primary_endpoint_id": model.json()["id"]},
    )
    assert role_revision.status_code == 201, role_revision.text
    activated_role = await client.post(
        f"/api/v1/model-roles/{role['id']}/revisions/{role_revision.json()['id']}/activate",
        headers=headers,
    )
    assert activated_role.status_code == 200, activated_role.text
    profile = await client.post(
        "/api/v1/processing-profiles",
        headers=headers,
        json={
            "stable_key": "credential_rotation",
            "display_name": "Credential rotation",
            "execution_policy": "unified",
            "stages": [
                {
                    "stable_key": "digest",
                    "role_revision_id": role_revision.json()["id"],
                    "task_contract_keys": ["visual_identification"],
                }
            ],
        },
    )
    assert profile.status_code == 201, profile.text
    profile_revision = profile.json()["revisions"][0]
    profile_test = await client.post(
        f"/api/v1/processing-profiles/{profile.json()['id']}/revisions/{profile_revision['id']}/test",
        headers=headers,
    )
    assert profile_test.status_code == 200, profile_test.text
    # Document support is on by default, so this profile also carries the
    # document_extract stage; the image-capable model makes it fully ready.
    assert profile_test.json() == {
        "valid": True,
        "issues": [],
        "document_ready": True,
        "document_issues": [],
    }
    profile_activation = await client.post(
        f"/api/v1/processing-profiles/{profile.json()['id']}/revisions/{profile_revision['id']}/activate",
        headers=headers,
    )
    assert profile_activation.status_code == 200, profile_activation.text
    return (
        headers,
        provider.json(),
        {
            "model_id": model.json()["id"],
            "role_revision_id": role_revision.json()["id"],
            "profile_revision_id": profile_revision["id"],
            "workspace_id": bootstrap.json()["workspace"]["id"],
            "account_id": bootstrap.json()["account"]["id"],
            "email": email,
        },
    )


async def _provider_state(app: FastAPI, provider_id: uuid.UUID) -> dict[str, object]:
    factory = app.state.session_factory
    settings = app.state.settings
    async with factory() as session:
        provider = await session.scalar(
            select(ProviderConnection).where(ProviderConnection.id == provider_id)
        )
        assert provider is not None
        model = await session.scalar(
            select(ModelEndpoint).where(ModelEndpoint.connection_id == provider_id)
        )
        assert model is not None
        role_revision = await session.scalar(
            select(ModelRoleRevision).where(ModelRoleRevision.primary_endpoint_id == model.id)
        )
        profile_revision = await session.scalar(
            select(ProcessingProfileRevision)
            .join(
                ProcessingStageRevision,
                ProcessingStageRevision.profile_revision_id == ProcessingProfileRevision.id,
            )
            .where(ProcessingStageRevision.role_revision_id == role_revision.id)
        )
        assert role_revision is not None and profile_revision is not None
        audits = list(
            (
                await session.scalars(
                    select(AuditEvent)
                    .where(AuditEvent.subject_id == provider_id)
                    .order_by(AuditEvent.occurred_at, AuditEvent.id)
                )
            ).all()
        )
        return {
            "provider_id": provider.id,
            "provider_version": provider.version,
            "provider_lifecycle": provider.lifecycle_state,
            "provider_health": provider.health_state,
            "last_tested_at": provider.last_tested_at,
            "ciphertext": provider.credential_ciphertext,
            "key_id": provider.credential_key_id,
            "envelope_version": credential_envelope_version(provider),
            "credentials": decrypt_connection_credentials(
                provider.credential_ciphertext or b"",
                settings=settings,
                workspace_id=provider.workspace_id,
                record_id=provider.id,
                record_type="provider_connection",
                envelope_version=credential_envelope_version(provider),
                key_id=provider.credential_key_id,
            ),
            "model": (model.id, model.connection_id, model.lifecycle_state, model.version),
            "role": (
                role_revision.id,
                role_revision.primary_endpoint_id,
                role_revision.lifecycle_state,
                role_revision.revision,
            ),
            "profile": (
                profile_revision.id,
                profile_revision.lifecycle_state,
                profile_revision.revision,
            ),
            "audits": [(audit.action, audit.detail) for audit in audits],
        }


@pytest.mark.asyncio
async def test_active_provider_credential_rotation_is_atomic_write_only_and_versioned(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    probe_started = asyncio.Event()
    release_stale_probe = asyncio.Event()

    async def provider_handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": []})
        if request.url.path.endswith("/chat/completions"):
            return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})
        return httpx.Response(404)

    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("provider-credential-rotation-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            original_http = app.state.external_http
            app.state.external_http = httpx.AsyncClient(
                transport=httpx.MockTransport(provider_handler),
                follow_redirects=False,
            )
            await original_http.aclose()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, provider, references = await _bootstrap_active_provider(client)
                provider_id = uuid.UUID(str(provider["id"]))
                before = await _provider_state(app, provider_id)
                before_version = cast(int, before["provider_version"])
                assert before["provider_lifecycle"] == "active"
                assert before["credentials"] == {"api_key": "old-provider-secret"}

                rotated = await client.post(
                    f"/api/v1/providers/{provider_id}/rotate-credentials",
                    headers=headers,
                    json={
                        "expected_version": before_version,
                        "credentials": {"api_key": "new-provider-secret"},
                    },
                )
                assert rotated.status_code == 200, rotated.text
                assert rotated.json() == {
                    "success": True,
                    "detail": "Replacement credentials were validated.",
                    "latency_ms": rotated.json()["latency_ms"],
                    "status_code": 200,
                    "observed_capabilities": {},
                    "diagnostics": {},
                }
                assert "new-provider-secret" not in rotated.text
                after = await _provider_state(app, provider_id)
                assert after["provider_id"] == before["provider_id"]
                assert after["provider_version"] == before_version + 1
                assert after["provider_lifecycle"] == before["provider_lifecycle"]
                assert after["provider_health"] == "healthy"
                assert after["last_tested_at"] != before["last_tested_at"]
                assert after["ciphertext"] != before["ciphertext"]
                assert after["credentials"] == {"api_key": "new-provider-secret"}
                assert after["model"] == before["model"]
                assert after["role"] == before["role"]
                assert after["profile"] == before["profile"]
                model_reference = cast(tuple[object, ...], after["model"])
                role_reference = cast(tuple[object, ...], after["role"])
                profile_reference = cast(tuple[object, ...], after["profile"])
                audits = cast(list[tuple[str, dict[str, object]]], after["audits"])
                assert model_reference[0] == uuid.UUID(str(references["model_id"]))
                assert role_reference[0] == uuid.UUID(str(references["role_revision_id"]))
                assert profile_reference[0] == uuid.UUID(str(references["profile_revision_id"]))
                rotation_audit = audits[-1]
                assert rotation_audit[0] == "provider.credentials_rotated"
                assert rotation_audit[1] == {
                    "status_code": 200,
                    "latency_ms": rotated.json()["latency_ms"],
                    "provider_type": "openai_compatible",
                }
                assert "old-provider-secret" not in json.dumps(after["audits"])
                assert "new-provider-secret" not in json.dumps(after["audits"])

                failed_before = await _provider_state(app, provider_id)

                async def rejected_provider_handler(request: httpx.Request) -> httpx.Response:
                    if request.url.path.endswith("/models"):
                        return httpx.Response(
                            401,
                            json={
                                "error": {
                                    "message": "rejected-provider-secret was not accepted",
                                    "status": "UNAUTHENTICATED",
                                }
                            },
                        )
                    return await provider_handler(request)

                await app.state.external_http.aclose()
                app.state.external_http = httpx.AsyncClient(
                    transport=httpx.MockTransport(rejected_provider_handler),
                    follow_redirects=False,
                )
                failed = await client.post(
                    f"/api/v1/providers/{provider_id}/rotate-credentials",
                    headers=headers,
                    json={
                        "expected_version": failed_before["provider_version"],
                        "credentials": {"api_key": "rejected-provider-secret"},
                    },
                )
                assert failed.status_code == 200, failed.text
                assert failed.json() == {
                    "success": False,
                    "detail": "Replacement credentials could not be validated.",
                    "latency_ms": failed.json()["latency_ms"],
                    "status_code": 401,
                    "observed_capabilities": {},
                    "diagnostics": {},
                }
                assert "rejected-provider-secret" not in failed.text
                assert await _provider_state(app, provider_id) == failed_before

                async def stale_provider_handler(request: httpx.Request) -> httpx.Response:
                    if request.headers.get("authorization") == "Bearer stale-provider-secret":
                        probe_started.set()
                        await release_stale_probe.wait()
                    if request.url.path.endswith("/models"):
                        return httpx.Response(200, json={"data": []})
                    return await provider_handler(request)

                await app.state.external_http.aclose()
                app.state.external_http = httpx.AsyncClient(
                    transport=httpx.MockTransport(stale_provider_handler),
                    follow_redirects=False,
                )
                stale_before = await _provider_state(app, provider_id)
                stale_version = cast(int, stale_before["provider_version"])
                stale_request = asyncio.create_task(
                    client.post(
                        f"/api/v1/providers/{provider_id}/rotate-credentials",
                        headers=headers,
                        json={
                            "expected_version": stale_version,
                            "credentials": {"api_key": "stale-provider-secret"},
                        },
                    )
                )
                await probe_started.wait()
                async with app.state.session_factory() as session:
                    await session.execute(
                        update(ProviderConnection)
                        .where(ProviderConnection.id == provider_id)
                        .values(version=ProviderConnection.version + 1)
                    )
                    await session.commit()
                release_stale_probe.set()
                stale = await stale_request
                assert stale.status_code == 409, stale.text
                assert stale.json()["detail"] == {
                    "code": "version_conflict",
                    "expected_version": stale_version,
                    "current_version": stale_version + 1,
                }
                stale_after = await _provider_state(app, provider_id)
                assert stale_after["ciphertext"] == stale_before["ciphertext"]
                assert stale_after["audits"] == stale_before["audits"]

                no_csrf = await client.post(
                    f"/api/v1/providers/{provider_id}/rotate-credentials",
                    json={
                        "expected_version": stale_after["provider_version"],
                        "credentials": {"api_key": "not-authorized-secret"},
                    },
                )
                assert no_csrf.status_code == 403

                second_workspace_id = uuid.uuid7()
                async with app.state.session_factory() as session:
                    session.add(
                        Workspace(
                            id=second_workspace_id,
                            owner_account_id=uuid.UUID(str(references["account_id"])),
                            name="Other credential workspace",
                            slug="other-credential-workspace",
                        )
                    )
                    session.add(
                        WorkspaceMember(
                            id=uuid.uuid7(),
                            workspace_id=second_workspace_id,
                            account_id=uuid.UUID(str(references["account_id"])),
                            role="owner",
                        )
                    )
                    await session.commit()
                async with httpx.AsyncClient(transport=transport, base_url="http://test") as second:
                    login = await second.post(
                        "/api/v1/auth/login",
                        json={
                            "email": references["email"],
                            "password": "a long provider credential rotation password",
                            "workspace_slug": "other-credential-workspace",
                        },
                    )
                    assert login.status_code == 200, login.text
                    foreign = await second.post(
                        f"/api/v1/providers/{provider_id}/rotate-credentials",
                        headers={"X-CSRF-Token": login.json()["csrf_token"]},
                        json={
                            "expected_version": stale_after["provider_version"],
                            "credentials": {"api_key": "foreign-workspace-secret"},
                        },
                    )
                    assert foreign.status_code == 404
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_vertex_pasted_token_rotation_validates_and_persists_replacement(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    requests: list[httpx.Request] = []

    def provider_handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path == "/v1beta1/publishers/google/models":
            assert request.headers["authorization"] == "Bearer new-vertex-token"
            assert request.url.params["pageSize"] == "1"
            return httpx.Response(200, json={"publisherModels": []})
        return httpx.Response(404)

    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("vertex-credential-rotation-integration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            original_http = app.state.external_http
            app.state.external_http = httpx.AsyncClient(
                transport=httpx.MockTransport(provider_handler),
                follow_redirects=False,
            )
            await original_http.aclose()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": f"vertex-rotation-{uuid.uuid7()}@example.test",
                        "password": "a long vertex rotation password",
                        "workspace_name": "Vertex rotation workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
                workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])
                provider = await client.post(
                    "/api/v1/providers",
                    headers=headers,
                    json={
                        "provider_type": "vertex",
                        "display_name": "Vertex bearer provider",
                        "project": "pandary-project",
                        "location": "global",
                        "auth_strategy": "bearer_token",
                        "credentials": {"bearer_token": "old-vertex-token"},
                    },
                )
                assert provider.status_code == 201, provider.text
                provider_id = uuid.UUID(provider.json()["id"])
                before_version = provider.json()["version"]
                rotated = await client.post(
                    f"/api/v1/providers/{provider_id}/rotate-credentials",
                    headers=headers,
                    json={
                        "expected_version": before_version,
                        "credentials": {"bearer_token": "new-vertex-token"},
                    },
                )
                assert rotated.status_code == 200, rotated.text
                assert rotated.json()["success"] is True
                assert rotated.json()["status_code"] == 200
                assert len(requests) == 1
                async with app.state.session_factory() as session:
                    stored = await session.get(ProviderConnection, provider_id)
                    assert stored is not None
                    assert stored.version == before_version + 1
                    assert stored.workspace_id == workspace_id
                    assert stored.health_state == "healthy"
                    assert decrypt_connection_credentials(
                        stored.credential_ciphertext or b"",
                        settings=app.state.settings,
                        workspace_id=stored.workspace_id,
                        record_id=stored.id,
                        record_type="provider_connection",
                        envelope_version=credential_envelope_version(stored),
                        key_id=stored.credential_key_id,
                    ) == {"bearer_token": "new-vertex-token"}
    finally:
        await _truncate()
