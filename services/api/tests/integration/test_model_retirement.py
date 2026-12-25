import json
import os
import uuid
from pathlib import Path
from typing import Any, cast

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import Workspace, WorkspaceMember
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


def _handler(request: httpx.Request) -> httpx.Response:
    if request.method == "GET" and request.url.path.endswith("/models"):
        return httpx.Response(200, json={"data": []})
    if request.method == "POST" and request.url.path.endswith("/chat/completions"):
        return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})
    if request.method == "POST" and request.url.path.endswith("/embeddings"):
        payload = json.loads(request.content)
        embedding_input = payload.get("input")
        first = embedding_input[0] if isinstance(embedding_input, list) else embedding_input
        content = str(first.get("text", "")) if isinstance(first, dict) else str(first)
        vector = [0.0, 1.0, 0.0] if "embedding" in content else [1.0, 0.0, 0.0]
        return httpx.Response(200, json={"data": [{"embedding": vector}]})
    return httpx.Response(404)


async def _bootstrap(
    client: httpx.AsyncClient,
    *,
    email: str = "model-retire@example.test",
    password: str = "a long model retirement password",
) -> tuple[dict[str, str], dict[str, Any]]:
    response = await client.post(
        "/api/v1/auth/bootstrap",
        json={"email": email, "password": password, "workspace_name": "Model retirement"},
    )
    assert response.status_code == 201, response.text
    return {"X-CSRF-Token": response.json()["csrf_token"]}, response.json()


async def _provider(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    *,
    name: str = "Retirement provider",
) -> str:
    created = await client.post(
        "/api/v1/providers",
        headers=headers,
        json={
            "provider_type": "openai_compatible",
            "display_name": name,
            "base_url": "https://models.example.test/v1",
            "auth_strategy": "api_key",
            "credentials": {"api_key": "model-retirement-secret"},
        },
    )
    assert created.status_code == 201, created.text
    provider_id = created.json()["id"]
    tested = await client.post(f"/api/v1/providers/{provider_id}/test", headers=headers)
    assert tested.status_code == 200, tested.text
    return provider_id


async def _model(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    provider_id: str,
    *,
    alias: str = "Retirement model",
    revision: int = 1,
    dialect: str = "openai_chat",
    capabilities: list[dict[str, object]] | None = None,
) -> dict[str, Any]:
    created = await client.post(
        "/api/v1/models",
        headers=headers,
        json={
            "connection_id": provider_id,
            "provider_model_id": "retirement-model",
            "display_alias": alias,
            "revision": revision,
            "api_dialect": dialect,
            "capabilities": capabilities
            if capabilities is not None
            else [
                {"key": "input.text", "value": True},
                {"key": "input.image", "value": True},
                {"key": "output.text", "value": True},
                {"key": "output.structured", "value": True},
            ],
        },
    )
    assert created.status_code == 201, created.text
    return cast(dict[str, Any], created.json())


async def _activate_model(
    client: httpx.AsyncClient,
    headers: dict[str, str],
    model_id: str,
) -> dict[str, Any]:
    tested = await client.post(f"/api/v1/models/{model_id}/test", headers=headers)
    assert tested.status_code == 200, tested.text
    activated = await client.post(f"/api/v1/models/{model_id}/activate", headers=headers)
    assert activated.status_code == 200, activated.text
    return cast(dict[str, Any], activated.json())


@pytest.mark.asyncio
async def test_model_retire_refuses_active_profile_and_replacement_activation_works(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("model-retire-profile-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            original_http = app.state.external_http
            app.state.external_http = httpx.AsyncClient(
                transport=httpx.MockTransport(_handler), follow_redirects=False
            )
            await original_http.aclose()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, _bootstrap_body = await _bootstrap(client)
                provider_id = await _provider(client, headers)
                model = await _model(client, headers, provider_id)
                model_id = model["id"]
                await _activate_model(client, headers, model_id)

                roles = await client.get("/api/v1/model-roles")
                role = next(item for item in roles.json() if item["key"] == "quick_digest")
                role_revision = await client.post(
                    f"/api/v1/model-roles/{role['id']}/revisions",
                    headers=headers,
                    json={"primary_endpoint_id": model_id},
                )
                assert role_revision.status_code == 201, role_revision.text
                role_revision_id = role_revision.json()["id"]
                assert (
                    await client.post(
                        f"/api/v1/model-roles/{role['id']}/revisions/{role_revision_id}/activate",
                        headers=headers,
                    )
                ).status_code == 200
                profile = await client.post(
                    "/api/v1/processing-profiles",
                    headers=headers,
                    json={
                        "stable_key": "retire_model_profile",
                        "display_name": "Retirement profile",
                        "execution_policy": "unified",
                        "stages": [
                            {
                                "stable_key": "digest",
                                "role_revision_id": role_revision_id,
                                "task_contract_keys": ["visual_identification"],
                            }
                        ],
                    },
                )
                assert profile.status_code == 201, profile.text
                profile_id = profile.json()["id"]
                profile_revision_id = profile.json()["revisions"][0]["id"]
                profile_test = await client.post(
                    f"/api/v1/processing-profiles/{profile_id}/revisions/"
                    f"{profile_revision_id}/test",
                    headers=headers,
                )
                assert profile_test.status_code == 200, profile_test.text
                assert profile_test.json()["valid"] is True
                assert (
                    await client.post(
                        f"/api/v1/processing-profiles/{profile_id}/revisions/"
                        f"{profile_revision_id}/activate",
                        headers=headers,
                    )
                ).status_code == 200

                refused = await client.post(f"/api/v1/models/{model_id}/retire", headers=headers)
                assert refused.status_code == 409, refused.text
                detail = refused.json()["detail"]
                assert detail["code"] == "model_in_use"
                assert detail["processing_profiles"][0]["stable_key"] == "retire_model_profile"
                assert detail["processing_profiles"][0]["revision"] == 1
                assert set(detail["processing_profiles"][0]["stage_keys"]) == {
                    "digest",
                    "document_extract",
                }
                assert "Retirement profile" in detail["message"]
                assert "digest" in detail["message"]

                replacement = await _model(
                    client,
                    headers,
                    provider_id,
                    alias="Retirement model",
                    revision=2,
                )
                activated_replacement = await _activate_model(client, headers, replacement["id"])
                assert activated_replacement["lifecycle_state"] == "active"
                previous = await client.get(f"/api/v1/models/{model_id}")
                assert previous.status_code == 200, previous.text
                assert previous.json()["lifecycle_state"] == "retired"
                assert previous.json()["retired_at"] is not None
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_model_retire_refuses_active_and_building_embedding_revisions(
    tmp_path: Path,
) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("model-retire-embedding-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            original_http = app.state.external_http
            app.state.external_http = httpx.AsyncClient(
                transport=httpx.MockTransport(_handler), follow_redirects=False
            )
            await original_http.aclose()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                headers, _bootstrap_body = await _bootstrap(client)
                provider = await client.post(
                    "/api/v1/providers",
                    headers=headers,
                    json={
                        "provider_type": "openai_compatible",
                        "display_name": "Embedding provider",
                        "base_url": "https://embedding.example.test/v1",
                        "auth_strategy": "none",
                    },
                )
                assert provider.status_code == 201, provider.text
                provider_id = provider.json()["id"]
                assert (
                    await client.post(f"/api/v1/providers/{provider_id}/test", headers=headers)
                ).status_code == 200
                model = await _model(
                    client,
                    headers,
                    provider_id,
                    alias="Retirement embedding model",
                    dialect="openai_embeddings",
                    capabilities=[{"key": "embedding.text", "value": True}],
                )
                model_id = model["id"]
                await _activate_model(client, headers, model_id)

                revision = await client.post(
                    "/api/v1/embedding-models",
                    headers=headers,
                    json={
                        "stable_key": "retire-model-search",
                        "revision": 1,
                        "endpoint_id": model_id,
                        "modality": "text",
                        "dimensions": 3,
                    },
                )
                assert revision.status_code == 201, revision.text
                revision_id = revision.json()["id"]
                assert (
                    await client.post(
                        f"/api/v1/embedding-models/{revision_id}/test", headers=headers
                    )
                ).json()["success"] is True
                activated = await client.post(
                    f"/api/v1/embedding-models/{revision_id}/activate", headers=headers
                )
                assert activated.status_code == 200, activated.text
                assert activated.json()["lifecycle_state"] == "active"

                refused_active = await client.post(
                    f"/api/v1/models/{model_id}/retire", headers=headers
                )
                assert refused_active.status_code == 409, refused_active.text
                detail = refused_active.json()["detail"]
                assert detail["code"] == "model_in_use"
                assert detail["embedding_model_revisions"][0]["stable_key"] == (
                    "retire-model-search"
                )
                assert detail["embedding_model_revisions"][0]["lifecycle_state"] == "active"
                assert "retire-model-search" in detail["message"]

                assert (
                    await client.post(
                        f"/api/v1/embedding-models/{revision_id}/retire", headers=headers
                    )
                ).status_code == 200
                node = await client.post(
                    "/api/v1/nodes",
                    headers=headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "operation_id": str(uuid.uuid7()),
                        "kind_key": "item",
                        "provisional_name": "Embedding target",
                    },
                )
                assert node.status_code == 201, node.text
                building_revision = await client.post(
                    "/api/v1/embedding-models",
                    headers=headers,
                    json={
                        "stable_key": "retire-model-search",
                        "revision": 2,
                        "endpoint_id": model_id,
                        "modality": "text",
                        "dimensions": 3,
                    },
                )
                assert building_revision.status_code == 201, building_revision.text
                building_id = building_revision.json()["id"]
                assert (
                    await client.post(
                        f"/api/v1/embedding-models/{building_id}/test", headers=headers
                    )
                ).json()["success"] is True
                building = await client.post(
                    f"/api/v1/embedding-models/{building_id}/activate", headers=headers
                )
                assert building.status_code == 200, building.text
                assert building.json()["lifecycle_state"] == "building"

                refused_building = await client.post(
                    f"/api/v1/models/{model_id}/retire", headers=headers
                )
                assert refused_building.status_code == 409, refused_building.text
                detail = refused_building.json()["detail"]
                assert detail["code"] == "model_in_use"
                assert detail["embedding_model_revisions"][0]["stable_key"] == (
                    "retire-model-search"
                )
                assert detail["embedding_model_revisions"][0]["lifecycle_state"] == "building"
    finally:
        await _truncate()


@pytest.mark.asyncio
async def test_model_retire_unused_active_endpoint_roles_and_workspace(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("model-retire-unused-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            original_http = app.state.external_http
            app.state.external_http = httpx.AsyncClient(
                transport=httpx.MockTransport(_handler), follow_redirects=False
            )
            await original_http.aclose()
            transport = httpx.ASGITransport(app=app)
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
                email = "model-retire-unused@example.test"
                password = "a long model retirement password"
                headers, bootstrap = await _bootstrap(client, email=email, password=password)
                owner_id = uuid.UUID(bootstrap["account"]["id"])
                provider_id = await _provider(client, headers)
                model = await _model(client, headers, provider_id)
                model_id = model["id"]
                await _activate_model(client, headers, model_id)
                retired = await client.post(f"/api/v1/models/{model_id}/retire", headers=headers)
                assert retired.status_code == 200, retired.text
                assert retired.json()["lifecycle_state"] == "retired"
                assert retired.json()["retired_at"] is not None
                again = await client.post(f"/api/v1/models/{model_id}/retire", headers=headers)
                assert again.status_code == 409, again.text
                assert again.json()["detail"] == "Model is already retired"

                second_provider = await _provider(client, headers, name="Other provider")
                other_model = await _model(client, headers, second_provider, alias="Other model")
                other_model_id = other_model["id"]
                await _activate_model(client, headers, other_model_id)

                member_workspace = Workspace(
                    id=uuid.uuid7(),
                    owner_account_id=owner_id,
                    name="Model retire member",
                    slug="model-retire-member",
                )
                other_workspace = Workspace(
                    id=uuid.uuid7(),
                    owner_account_id=owner_id,
                    name="Model retire other",
                    slug="model-retire-other",
                )
                async with app.state.session_factory() as session:
                    session.add(member_workspace)
                    session.add(other_workspace)
                    await session.flush()
                    session.add(
                        WorkspaceMember(
                            id=uuid.uuid7(),
                            workspace_id=member_workspace.id,
                            account_id=owner_id,
                            role="member",
                        )
                    )
                    session.add(
                        WorkspaceMember(
                            id=uuid.uuid7(),
                            workspace_id=other_workspace.id,
                            account_id=owner_id,
                            role="owner",
                        )
                    )
                    await session.commit()
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as member:
                login = await member.post(
                    "/api/v1/auth/login",
                    json={
                        "email": email,
                        "password": password,
                        "workspace_slug": member_workspace.slug,
                    },
                )
                member_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
                assert (
                    await member.post(
                        f"/api/v1/models/{other_model_id}/retire", headers=member_headers
                    )
                ).status_code == 403
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as other:
                login = await other.post(
                    "/api/v1/auth/login",
                    json={
                        "email": email,
                        "password": password,
                        "workspace_slug": other_workspace.slug,
                    },
                )
                other_headers = {"X-CSRF-Token": login.json()["csrf_token"]}
                assert (
                    await other.post(
                        f"/api/v1/models/{other_model_id}/retire", headers=other_headers
                    )
                ).status_code == 404
                listed = await other.get("/api/v1/models")
                assert listed.status_code == 200
                assert other_model_id not in listed.text
    finally:
        await _truncate()
