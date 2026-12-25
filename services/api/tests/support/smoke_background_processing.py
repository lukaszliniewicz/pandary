"""Exercise API -> outbox -> Taskiq worker against the container mock provider."""

import asyncio
import json
import os
import uuid
from typing import Any

import httpx


async def wait_for_api(client: httpx.AsyncClient) -> None:
    for _ in range(60):
        try:
            response = await client.get("/api/v1/health")
            if response.status_code == 200:
                return
        except httpx.HTTPError:
            pass
        await asyncio.sleep(0.5)
    raise RuntimeError("Pandary API did not become ready")


def require(response: httpx.Response, expected: int = 200) -> dict[str, Any]:
    if response.status_code != expected:
        raise RuntimeError(f"{response.request.url}: {response.status_code} {response.text}")
    payload = response.json()
    if not isinstance(payload, dict):
        raise RuntimeError(f"{response.request.url}: response was not an object")
    return payload


async def main() -> None:
    base_url = os.environ.get("PANDARY_SMOKE_API", "http://127.0.0.1:8000")
    async with httpx.AsyncClient(base_url=base_url, timeout=15) as client:
        await wait_for_api(client)
        bootstrap = require(
            await client.post(
                "/api/v1/auth/bootstrap",
                json={
                    "email": "container-smoke@example.test",
                    "password": "a long container smoke password",
                    "workspace_name": "Container smoke",
                    "client_kind": "mobile",
                    "device": {
                        "id": str(uuid.uuid7()),
                        "display_name": "Container smoke client",
                        "platform": "other",
                        "app_version": "smoke",
                    },
                },
            ),
            201,
        )
        access_token = bootstrap["access_token"]
        if not isinstance(access_token, str):
            raise RuntimeError("Bootstrap did not return a bearer token")
        headers = {"Authorization": f"Bearer {access_token}"}
        roles_response = await client.get("/api/v1/model-roles", headers=headers)
        if roles_response.status_code != 200:
            raise RuntimeError(
                f"Model roles request failed: {roles_response.status_code} {roles_response.text}"
            )
        roles = roles_response.json()
        quick_role = next(role for role in roles if role["key"] == "quick_digest")
        provider = require(
            await client.post(
                "/api/v1/providers",
                headers=headers,
                json={
                    "provider_type": "openai_compatible",
                    "display_name": "Container mock",
                    "base_url": "http://pandary-model-mock:9000/v1",
                    "auth_strategy": "none",
                    "transport_settings": {"allow_private_network": True},
                },
            ),
            201,
        )
        provider_id = provider["id"]
        require(await client.post(f"/api/v1/providers/{provider_id}/test", headers=headers))
        model = require(
            await client.post(
                "/api/v1/models",
                headers=headers,
                json={
                    "connection_id": provider_id,
                    "provider_model_id": "pandary-smoke-model",
                    "display_alias": "Container smoke model",
                    "api_dialect": "openai_chat",
                    "capabilities": [
                        {"key": "input.text", "value": True},
                        {"key": "output.text", "value": True},
                        {"key": "output.structured", "value": True},
                    ],
                },
            ),
            201,
        )
        model_id = model["id"]
        require(await client.post(f"/api/v1/models/{model_id}/test", headers=headers))
        require(await client.post(f"/api/v1/models/{model_id}/activate", headers=headers))
        revision = require(
            await client.post(
                f"/api/v1/model-roles/{quick_role['id']}/revisions",
                headers=headers,
                json={"primary_endpoint_id": model_id},
            ),
            201,
        )
        role_revision_id = revision["id"]
        require(
            await client.post(
                f"/api/v1/model-roles/{quick_role['id']}/revisions/{role_revision_id}/activate",
                headers=headers,
            )
        )
        profile = require(
            await client.post(
                "/api/v1/processing-profiles",
                headers=headers,
                json={
                    "stable_key": "container_smoke",
                    "display_name": "Container smoke",
                    "execution_policy": "unified",
                    "stages": [
                        {
                            "stable_key": "digest",
                            "role_revision_id": role_revision_id,
                            "task_contract_keys": ["attribute_extraction"],
                        }
                    ],
                },
            ),
            201,
        )
        profile_id = profile["id"]
        revisions = profile["revisions"]
        if not isinstance(revisions, list) or not revisions:
            raise RuntimeError("Profile did not contain a revision")
        profile_revision_id = revisions[0]["id"]
        test_result = require(
            await client.post(
                f"/api/v1/processing-profiles/{profile_id}/revisions/{profile_revision_id}/test",
                headers=headers,
            )
        )
        if test_result.get("valid") is not True:
            raise RuntimeError(f"Profile did not validate: {test_result}")
        require(
            await client.post(
                f"/api/v1/processing-profiles/{profile_id}/revisions/"
                f"{profile_revision_id}/activate",
                headers=headers,
            )
        )
        capture = require(
            await client.post(
                "/api/v1/ingestion-batches",
                headers=headers,
                json={
                    "processing_profile_revision_id": profile_revision_id,
                    "mode": "loose_item",
                    "entries": [
                        {
                            "kind": "note",
                            "node_kind_key": "item",
                            "provisional_name": "Unknown wrench",
                            "note": "A wrench, exact type unknown. Please classify.",
                        }
                    ],
                },
            ),
            201,
        )
        if capture["entries"][0]["status"] != "queued":
            raise RuntimeError(f"Capture was not queued: {capture}")
        runs = require(await client.get("/api/v1/processing-runs", headers=headers))["runs"]
        run_id = runs[0]["id"]
        result: dict[str, object] = {}
        for _ in range(100):
            result = require(await client.get(f"/api/v1/processing-runs/{run_id}", headers=headers))
            if result["state"] in {
                "succeeded",
                "partially_succeeded",
                "needs_review",
                "failed_permanent",
            }:
                break
            await asyncio.sleep(0.2)
        if result.get("state") != "needs_review":
            raise RuntimeError(f"Background processing did not converge: {result}")
        stages = result.get("stages")
        if not isinstance(stages, list) or stages[0]["state"] != "succeeded":
            raise RuntimeError(f"Stage did not succeed: {result}")
        review = require(await client.get("/api/v1/review", headers=headers))
        proposals = review.get("proposals")
        if not isinstance(proposals, list) or not proposals:
            raise RuntimeError("The worker produced no review proposals")
        print(
            json.dumps(
                {
                    "run_id": run_id,
                    "state": result["state"],
                    "stage_state": stages[0]["state"],
                    "proposal_count": len(proposals),
                },
                sort_keys=True,
            )
        )


if __name__ == "__main__":
    asyncio.run(main())
