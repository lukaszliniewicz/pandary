import os
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import ProviderConnection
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
async def test_capability_driven_provider_roles_and_profiles(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("processing-configuration-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            original_http = app.state.external_http

            def provider_handler(request: httpx.Request) -> httpx.Response:
                if request.url.path.endswith("/models"):
                    return httpx.Response(200, json={"data": [{"id": "garage-vision"}]})
                if request.url.path.endswith("/chat/completions"):
                    return httpx.Response(
                        200,
                        json={"choices": [{"message": {"content": "OK"}}]},
                    )
                return httpx.Response(404)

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
                        "email": "models@example.test",
                        "password": "a long provider password",
                        "workspace_name": "Home",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                csrf = bootstrap.json()["csrf_token"]
                headers = {"X-CSRF-Token": csrf}

                roles = await client.get("/api/v1/model-roles")
                tasks = await client.get("/api/v1/task-contracts")
                assert roles.status_code == 200
                role_by_key = {role["key"]: role for role in roles.json()}
                assert {"quick_digest", "spoken_note_transcription"} <= set(role_by_key)
                assert {"visual_identification", "ocr", "transcription"} <= {
                    task["key"] for task in tasks.json()
                }

                provider = await client.post(
                    "/api/v1/providers",
                    headers=headers,
                    json={
                        "provider_type": "openai_compatible",
                        "display_name": "Garage model server",
                        "base_url": "https://models.example.test/v1",
                        "auth_strategy": "api_key",
                        "credentials": {"api_key": "top-secret-provider-key"},
                    },
                )
                assert provider.status_code == 201, provider.text
                provider_id = provider.json()["id"]
                assert provider.json()["version"] == 1
                assert provider.json()["credential_present"] is True
                assert "credentials" not in provider.json()
                updated_provider = await client.patch(
                    f"/api/v1/providers/{provider_id}",
                    headers=headers,
                    json={"expected_version": 1, "privacy_notes": "Local test endpoint"},
                )
                assert updated_provider.status_code == 200, updated_provider.text
                # A name already taken is a conflict, not a server error (C73-F05).
                same_name = await client.post(
                    "/api/v1/providers",
                    headers=headers,
                    json={
                        "provider_type": "openai_compatible",
                        "display_name": "Garage model server",
                        "base_url": "https://other.example.test/v1",
                        "auth_strategy": "api_key",
                        "credentials": {"api_key": "another-provider-key"},
                    },
                )
                assert same_name.status_code == 409, same_name.text
                assert same_name.json()["detail"]["code"] == "duplicate_name"
                # A column that cannot be empty refuses an explicit null (C73-F01).
                null_name = await client.patch(
                    f"/api/v1/providers/{provider_id}",
                    headers=headers,
                    json={"expected_version": 2, "display_name": None, "timeout_seconds": None},
                )
                assert null_name.status_code == 422, null_name.text
                assert "display_name, timeout_seconds cannot be null" in null_name.text
                assert updated_provider.json()["version"] == 2
                stale_provider = await client.patch(
                    f"/api/v1/providers/{provider_id}",
                    headers=headers,
                    json={"expected_version": 1, "display_name": "Stale provider edit"},
                )
                assert stale_provider.status_code == 409
                assert stale_provider.json()["detail"] == {
                    "code": "version_conflict",
                    "expected_version": 1,
                    "current_version": 2,
                }
                catalogue = await client.post(
                    f"/api/v1/providers/{provider_id}/discover-models", headers=headers
                )
                assert catalogue.status_code == 200, catalogue.text
                assert catalogue.json()["success"] is True
                assert catalogue.json()["models"] == [
                    {
                        "provider_model_id": "garage-vision",
                        "display_name": "garage-vision",
                        "suggested_api_dialect": "openai_chat",
                        "owned_by": None,
                        "lifecycle_state": None,
                        "metadata": {},
                        "image_policy": {
                            "allowed_intents": ["native"],
                            "default_intent": "native",
                            "current_intent": "native",
                            "scope": "provider_native",
                            "surface": "native",
                            "explanation": (
                                "This OpenAI-compatible transport keeps image handling "
                                "provider-native. Pandary will not send undocumented detail or "
                                "token controls."
                            ),
                        },
                    }
                ]
                tested_provider = await client.post(
                    f"/api/v1/providers/{provider_id}/test", headers=headers
                )
                assert tested_provider.status_code == 200, tested_provider.text
                assert tested_provider.json()["success"] is True

                model = await client.post(
                    "/api/v1/models",
                    headers=headers,
                    json={
                        "connection_id": provider_id,
                        "provider_model_id": "garage-vision",
                        "display_alias": "Fast multimodal",
                        "api_dialect": "openai_chat",
                        "reasoning_mapping": {"low": {"reasoning_effort": "low"}},
                        "capabilities": [
                            {"key": "input.text", "value": True},
                            {"key": "input.image", "value": True},
                            {"key": "output.text", "value": True},
                            {"key": "output.structured", "value": True},
                            {"key": "reasoning.levels", "value": ["low", "balanced"]},
                        ],
                    },
                )
                assert model.status_code == 201, model.text
                model_id = model.json()["id"]
                assert model.json()["version"] == 1
                updated_model = await client.put(
                    f"/api/v1/models/{model_id}/capabilities/input.image",
                    headers=headers,
                    json={"expected_version": 1, "value": True},
                )
                assert updated_model.status_code == 200, updated_model.text
                assert updated_model.json()["version"] == 2
                stale_model = await client.put(
                    f"/api/v1/models/{model_id}/capabilities/input.image",
                    headers=headers,
                    json={"expected_version": 1, "value": False},
                )
                assert stale_model.status_code == 409
                assert stale_model.json()["detail"] == {
                    "code": "version_conflict",
                    "expected_version": 1,
                    "current_version": 2,
                }
                tested_model = await client.post(f"/api/v1/models/{model_id}/test", headers=headers)
                assert tested_model.status_code == 200, tested_model.text
                activated_model = await client.post(
                    f"/api/v1/models/{model_id}/activate", headers=headers
                )
                assert activated_model.status_code == 200, activated_model.text
                assert activated_model.json()["lifecycle_state"] == "active"

                quick_role_id = role_by_key["quick_digest"]["id"]
                quick_revision = await client.post(
                    f"/api/v1/model-roles/{quick_role_id}/revisions",
                    headers=headers,
                    json={"primary_endpoint_id": model_id},
                )
                assert quick_revision.status_code == 201, quick_revision.text
                quick_revision_id = quick_revision.json()["id"]
                activated_role = await client.post(
                    f"/api/v1/model-roles/{quick_role_id}/revisions/{quick_revision_id}/activate",
                    headers=headers,
                )
                assert activated_role.status_code == 200, activated_role.text

                profile = await client.post(
                    "/api/v1/processing-profiles",
                    headers=headers,
                    json={
                        "stable_key": "fast_capture",
                        "display_name": "Fast capture",
                        "execution_policy": "unified",
                        "stages": [
                            {
                                "stable_key": "digest",
                                "role_revision_id": quick_revision_id,
                                "task_contract_keys": ["visual_identification", "ocr"],
                                "reasoning_preset": "low",
                                "stage_policy": {"require_reasoning_control": True},
                            }
                        ],
                    },
                )
                assert profile.status_code == 201, profile.text
                # Saving the same profile again (C47-F02's retry) is a 409, not a 500.
                profile_again = await client.post(
                    "/api/v1/processing-profiles",
                    headers=headers,
                    json={
                        "stable_key": "fast_capture",
                        "display_name": "Fast capture",
                        "execution_policy": "unified",
                        "stages": [
                            {
                                "stable_key": "digest",
                                "role_revision_id": quick_revision_id,
                                "task_contract_keys": ["visual_identification", "ocr"],
                                "reasoning_preset": "low",
                            }
                        ],
                    },
                )
                assert profile_again.status_code == 409, profile_again.text
                assert profile_again.json()["detail"]["code"] == "duplicate_key"
                profile_id = profile.json()["id"]
                profile_revision_id = profile.json()["revisions"][0]["id"]
                assert profile.json()["revisions"][0]["decomposition_policy"] == "suggest"
                profile_test = await client.post(
                    f"/api/v1/processing-profiles/{profile_id}/revisions/{profile_revision_id}/test",
                    headers=headers,
                )
                assert profile_test.status_code == 200, profile_test.text
                assert profile_test.json() == {
                    "valid": True,
                    "issues": [],
                    "document_ready": True,
                    "document_issues": [],
                }
                profile_activation = await client.post(
                    f"/api/v1/processing-profiles/{profile_id}/revisions/{profile_revision_id}/activate",
                    headers=headers,
                )
                assert profile_activation.status_code == 200, profile_activation.text
                assert profile_activation.json()["lifecycle_state"] == "active"

                successor_payload = {
                    "execution_policy": "unified",
                    "stages": [
                        {
                            "stable_key": "digest",
                            "role_revision_id": quick_revision_id,
                            "task_contract_keys": ["visual_identification", "ocr"],
                            "reasoning_preset": "low",
                            "stage_policy": {"require_reasoning_control": True},
                        }
                    ],
                }
                invalid_policy = await client.post(
                    f"/api/v1/processing-profiles/{profile_id}/revisions",
                    headers=headers,
                    json={**successor_payload, "decomposition_policy": "requested"},
                )
                assert invalid_policy.status_code == 422
                successor = await client.post(
                    f"/api/v1/processing-profiles/{profile_id}/revisions",
                    headers=headers,
                    json=successor_payload,
                )
                assert successor.status_code == 201, successor.text
                assert successor.json()["decomposition_policy"] == "suggest"
                disabled_successor = await client.post(
                    f"/api/v1/processing-profiles/{profile_id}/revisions",
                    headers=headers,
                    json={**successor_payload, "decomposition_policy": "off"},
                )
                assert disabled_successor.status_code == 201, disabled_successor.text
                assert disabled_successor.json()["decomposition_policy"] == "off"
                profile_view = await client.get(
                    f"/api/v1/processing-profiles/{profile_id}", headers=headers
                )
                assert profile_view.status_code == 200, profile_view.text
                assert {
                    revision["revision"]: revision["decomposition_policy"]
                    for revision in profile_view.json()["revisions"]
                } == {1: "suggest", 2: "suggest", 3: "off"}

                spoken_role_id = role_by_key["spoken_note_transcription"]["id"]
                spoken_revision = await client.post(
                    f"/api/v1/model-roles/{spoken_role_id}/revisions",
                    headers=headers,
                    json={"primary_endpoint_id": model_id},
                )
                assert spoken_revision.status_code == 201
                spoken_revision_id = spoken_revision.json()["id"]
                assert (
                    await client.post(
                        f"/api/v1/model-roles/{spoken_role_id}/revisions/{spoken_revision_id}/activate",
                        headers=headers,
                    )
                ).status_code == 200
                incompatible = await client.post(
                    "/api/v1/processing-profiles",
                    headers=headers,
                    json={
                        "stable_key": "audio_capture",
                        "display_name": "Audio capture",
                        "execution_policy": "unified",
                        "stages": [
                            {
                                "stable_key": "transcribe",
                                "role_revision_id": spoken_revision_id,
                                "task_contract_keys": ["transcription"],
                            }
                        ],
                    },
                )
                incompatible_revision = incompatible.json()["revisions"][0]["id"]
                incompatible_test = await client.post(
                    f"/api/v1/processing-profiles/{incompatible.json()['id']}/revisions/{incompatible_revision}/test",
                    headers=headers,
                )
                assert incompatible_test.status_code == 200
                assert incompatible_test.json()["valid"] is False
                assert any(
                    "input.audio" in issue["detail"] for issue in incompatible_test.json()["issues"]
                )

                current_provider = await client.get(f"/api/v1/providers/{provider_id}")
                assert current_provider.status_code == 200
                immutable = await client.patch(
                    f"/api/v1/providers/{provider_id}",
                    headers=headers,
                    json={
                        "expected_version": current_provider.json()["version"],
                        "base_url": "https://changed.example.test/v1",
                    },
                )
                assert immutable.status_code == 409
                assert "add a new connection" in immutable.json()["detail"]
                assert "retire the old one" in immutable.json()["detail"]

                async with app.state.session_factory() as session:
                    stored = await session.scalar(
                        select(ProviderConnection).where(
                            ProviderConnection.id == uuid.UUID(provider_id)
                        )
                    )
                    assert stored is not None
                    assert b"top-secret-provider-key" not in (stored.credential_ciphertext or b"")
    finally:
        await _truncate()
