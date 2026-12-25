import hashlib
import os
import uuid
from decimal import Decimal
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import text
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    NodeFieldValue,
    OutboxEvent,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    Workspace,
    WorkspaceMember,
)
from pandary.domain.bootstrap import seed_workspace_defaults
from pandary.main import create_app
from pandary.worker import _handle_event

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


async def _seed_private_records_and_second_workspace(
    *,
    owner_id: uuid.UUID,
    first_workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    observation_id: uuid.UUID,
) -> tuple[uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID, uuid.UUID]:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    factory = async_sessionmaker(engine, expire_on_commit=False)
    proposal_id = uuid.uuid7()
    profile_id = uuid.uuid7()
    profile_revision_id = uuid.uuid7()
    processing_run_id = uuid.uuid7()
    second_workspace_id = uuid.uuid7()
    try:
        async with factory() as session:
            session.add(
                NodeFieldValue(
                    id=proposal_id,
                    workspace_id=first_workspace_id,
                    node_id=node_id,
                    field_key="title",
                    value="Workspace A private proposal",
                    source_kind="model",
                    confidence=Decimal("0.51"),
                    review_state="proposed",
                    is_current=True,
                )
            )
            session.add(
                ProcessingProfile(
                    id=profile_id,
                    workspace_id=first_workspace_id,
                    stable_key="workspace-a-private-profile",
                    display_name="Workspace A private profile",
                )
            )
            await session.flush()
            session.add(
                ProcessingProfileRevision(
                    id=profile_revision_id,
                    workspace_id=first_workspace_id,
                    profile_id=profile_id,
                    revision=1,
                    execution_policy="adaptive",
                    lifecycle_state="active",
                    resource_policy={},
                )
            )
            await session.flush()
            session.add(
                ProcessingRun(
                    id=processing_run_id,
                    workspace_id=first_workspace_id,
                    profile_revision_id=profile_revision_id,
                    observation_id=observation_id,
                    requested_by_account_id=owner_id,
                    idempotency_key="workspace-a-private-run",
                    state="failed_permanent",
                    priority=10,
                    input_manifest={},
                    failure_code="isolation_fixture",
                )
            )

            second_workspace = Workspace(
                id=second_workspace_id,
                owner_account_id=owner_id,
                name="Second home",
                slug="second-home",
            )
            session.add(second_workspace)
            await session.flush()
            session.add(
                WorkspaceMember(
                    id=uuid.uuid7(),
                    workspace_id=second_workspace_id,
                    account_id=owner_id,
                    role="owner",
                )
            )
            await seed_workspace_defaults(session, second_workspace_id)
            await session.commit()
    finally:
        await engine.dispose()
    return (
        proposal_id,
        profile_id,
        profile_revision_id,
        processing_run_id,
        second_workspace_id,
    )


def _csrf(value: str) -> dict[str, str]:
    return {"X-CSRF-Token": value}


@pytest.mark.asyncio
async def test_every_resource_family_hides_foreign_workspace_ids(tmp_path: Path) -> None:
    """A valid owner in workspace B must see A's real IDs as nonexistent."""
    assert DATABASE_URL is not None
    await _truncate()
    app = create_app(
        Settings(
            environment="test",
            database_url=SecretStr(DATABASE_URL),
            media_root=tmp_path,
            secret_key=SecretStr("workspace-isolation-secret"),
        )
    )
    try:
        async with app.router.lifespan_context(app):
            transport = httpx.ASGITransport(app=app)
            first_device_id = uuid.uuid7()
            async with httpx.AsyncClient(transport=transport, base_url="http://test") as first:
                bootstrap = await first.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "isolation@example.test",
                        "password": "a long workspace isolation password",
                        "workspace_name": "First home",
                        "client_kind": "web",
                        "device": {
                            "id": str(first_device_id),
                            "display_name": "First workspace browser",
                            "platform": "web",
                            "app_version": "isolation-test",
                            "api_version": "v1",
                        },
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                first_csrf = bootstrap.json()["csrf_token"]
                first_headers = _csrf(first_csrf)
                owner_id = uuid.UUID(bootstrap.json()["account"]["id"])
                first_workspace_id = uuid.UUID(bootstrap.json()["workspace"]["id"])

                node = await first.post(
                    "/api/v1/nodes",
                    headers=first_headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "operation_id": str(uuid.uuid7()),
                        "kind_key": "item",
                        "provisional_name": "Workspace A secret wrench",
                    },
                )
                assert node.status_code == 201, node.text
                node_id = node.json()["id"]

                entry_id = uuid.uuid7()
                observation_id = uuid.uuid7()
                batch = await first.post(
                    "/api/v1/ingestion-batches",
                    headers=first_headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "client_operation_id": str(uuid.uuid7()),
                        "mode": "loose_item",
                        "entries": [
                            {
                                "id": str(entry_id),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(uuid.uuid7()),
                                "observation_id": str(observation_id),
                                "kind": "photo",
                                "node_kind_key": "item",
                                "provisional_name": "Workspace A secret pliers",
                            }
                        ],
                    },
                )
                assert batch.status_code == 201, batch.text
                batch_id = batch.json()["id"]
                media_node_id = batch.json()["entries"][0]["node_id"]

                media_bytes = b"\xff\xd8\xff" + b"workspace-a-private-image" * 20
                media_sha = hashlib.sha256(media_bytes).hexdigest()
                upload = await first.post(
                    "/api/v1/media/uploads",
                    headers=first_headers,
                    json={
                        "client_upload_id": str(uuid.uuid7()),
                        "ingestion_entry_id": str(entry_id),
                        "expected_sha256": media_sha,
                        "expected_size": len(media_bytes),
                        "mime_type": "image/jpeg",
                    },
                )
                assert upload.status_code == 201, upload.text
                upload_id = upload.json()["id"]
                committed = await first.put(
                    f"/api/v1/media/uploads/{upload_id}",
                    headers={**first_headers, "Content-Type": "application/octet-stream"},
                    content=media_bytes,
                )
                assert committed.status_code == 200, committed.text
                media_id = committed.json()["media"]["id"]

                taxon = await first.post(
                    "/api/v1/metadata/categories",
                    headers=first_headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "stable_key": "workspace-a-private-taxon",
                        "display_name": "Workspace A private taxon",
                        "operation_id": str(uuid.uuid7()),
                    },
                )
                assert taxon.status_code == 201, taxon.text
                taxon_id = taxon.json()["id"]

                label = await first.post(
                    "/api/v1/labels",
                    headers=first_headers,
                    json={"id": str(uuid.uuid7()), "token": str(uuid.uuid4())},
                )
                assert label.status_code == 201, label.text
                label_data = label.json()[0]

                edition = await first.post(
                    "/api/v1/books/editions",
                    headers=first_headers,
                    json={"title": "Workspace A private book"},
                )
                assert edition.status_code == 201, edition.text
                edition_id = edition.json()["id"]

                provider = await first.post(
                    "/api/v1/providers",
                    headers=first_headers,
                    json={
                        "provider_type": "openai_compatible",
                        "display_name": "Workspace A private provider",
                        "base_url": "https://models.example.test/v1",
                        "auth_strategy": "none",
                    },
                )
                assert provider.status_code == 201, provider.text
                provider_id = provider.json()["id"]
                model = await first.post(
                    "/api/v1/models",
                    headers=first_headers,
                    json={
                        "connection_id": provider_id,
                        "provider_model_id": "private-embedding-model",
                        "display_alias": "Workspace A private embedding",
                        "api_dialect": "openai_embeddings",
                        "capabilities": [
                            {"key": "input.text", "value": True},
                            {"key": "embedding.text", "value": True},
                        ],
                    },
                )
                assert model.status_code == 201, model.text
                model_id = model.json()["id"]
                embedding = await first.post(
                    "/api/v1/embedding-models",
                    headers=first_headers,
                    json={
                        "stable_key": "workspace-a-private-embedding",
                        "endpoint_id": model_id,
                        "modality": "text",
                        "dimensions": 8,
                    },
                )
                assert embedding.status_code == 201, embedding.text
                embedding_id = embedding.json()["id"]

                tool_connection = await first.post(
                    "/api/v1/tool-connections",
                    headers=first_headers,
                    json={
                        "adapter_type": "jina_search",
                        "display_name": "Workspace A private search",
                        "endpoint": "https://s.jina.ai",
                        "credentials": {"api_key": "workspace-a-secret"},
                    },
                )
                assert tool_connection.status_code == 201, tool_connection.text
                tool_connection_id = tool_connection.json()["id"]
                tool_policy = await first.post(
                    "/api/v1/tool-policies",
                    headers=first_headers,
                    json={
                        "stable_key": "workspace-a-private-policy",
                        "display_name": "Workspace A private policy",
                        "maximum_calls": 1,
                        "maximum_wall_time_ms": 1000,
                        "maximum_input_bytes": 1000,
                        "maximum_output_bytes": 1000,
                        "grants": [
                            {
                                "tool_name": "web.search",
                                "tool_connection_id": tool_connection_id,
                                "execution_mode": "test_lab_only",
                            }
                        ],
                    },
                )
                assert tool_policy.status_code == 201, tool_policy.text
                tool_policy_id = tool_policy.json()["id"]

                notification_channel = await first.post(
                    "/api/v1/notification-channels",
                    headers=first_headers,
                    json={
                        "format": "json",
                        "display_name": "Workspace A private channel",
                        "endpoint": "https://hooks.example.test/pandary",
                        "token": "workspace-a-channel-token",
                        "events": ["review"],
                    },
                )
                assert notification_channel.status_code == 201, notification_channel.text
                notification_channel_id = notification_channel.json()["id"]

                printer_media = await first.post(
                    "/api/v1/printer-media",
                    headers=first_headers,
                    json={
                        "stable_key": "workspace-a-private-stock",
                        "display_name": "Workspace A private stock",
                        "media_type": "die_cut",
                        "width_mm": 50,
                        "height_mm": 30,
                        "gap_mm": 2,
                    },
                )
                assert printer_media.status_code == 201, printer_media.text
                printer_media_id = printer_media.json()["id"]

                label_template = await first.post(
                    "/api/v1/label-templates",
                    headers=first_headers,
                    json={
                        "stable_key": "workspace-a-private-template",
                        "display_name": "Workspace A private template",
                        "specification": {},
                    },
                )
                assert label_template.status_code == 201, label_template.text
                label_template_key = label_template.json()["stable_key"]

                printer_catalogue = await first.get("/api/v1/printer-catalog")
                assert printer_catalogue.status_code == 200
                agent = await first.post(
                    "/api/v1/print-agents/register",
                    headers=first_headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "display_name": "Workspace A private print agent",
                        "catalog_revision": printer_catalogue.json()["catalog_revision"],
                        "supported_driver_keys": ["niimbot"],
                        "capabilities": {"simulation": True},
                    },
                )
                assert agent.status_code == 200, agent.text
                agent_id = agent.json()["id"]
                printer_profile = await first.post(
                    "/api/v1/printer-profiles",
                    headers=first_headers,
                    json={
                        "display_name": "Workspace A private printer",
                        "catalog_model_key": "niimbot_b1",
                        "catalog_media_key": "niimbot_pre_cut_niimbot_b1_b21_50x30mm",
                        "assigned_agent_id": agent_id,
                    },
                )
                assert printer_profile.status_code == 201, printer_profile.text
                printer_profile_id = printer_profile.json()["id"]
                print_job = await first.post(
                    "/api/v1/print-jobs",
                    headers=first_headers,
                    json={
                        "client_operation_id": str(uuid.uuid7()),
                        "label_id": label_data["id"],
                        "printer_profile_id": printer_profile_id,
                    },
                )
                assert print_job.status_code == 201, print_job.text
                print_job_id = print_job.json()["id"]

                generic_jobs = await first.get("/api/v1/jobs")
                assert generic_jobs.status_code == 200
                outbox_job_id = next(
                    value["id"]
                    for value in generic_jobs.json()["jobs"]
                    if value["subject_id"] == node_id
                )
                first_changes = await first.get("/api/v1/sync/changes", params={"limit": 1})
                assert first_changes.status_code == 200
                first_workspace_cursor = first_changes.json()["next_cursor"]
                assert first_workspace_cursor is not None

                (
                    proposal_id,
                    processing_profile_id,
                    processing_profile_revision_id,
                    processing_run_id,
                    second_workspace_id,
                ) = await _seed_private_records_and_second_workspace(
                    owner_id=owner_id,
                    first_workspace_id=first_workspace_id,
                    node_id=uuid.UUID(node_id),
                    observation_id=observation_id,
                )

            async with app.state.session_factory() as session:
                mismatched_event = OutboxEvent(
                    id=uuid.uuid7(),
                    workspace_id=second_workspace_id,
                    event_key=f"isolation:mismatched-run:{processing_run_id}",
                    topic="processing.run",
                    aggregate_type="processing_run",
                    aggregate_id=processing_run_id,
                    payload={"processing_run_id": str(processing_run_id)},
                )
                with pytest.raises(ValueError, match="Unknown processing run"):
                    await _handle_event(
                        session,
                        mismatched_event,
                        client=app.state.external_http,
                        runtime_settings=app.state.settings,
                    )

            async with httpx.AsyncClient(transport=transport, base_url="http://test") as second:
                second_device_id = uuid.uuid7()
                login = await second.post(
                    "/api/v1/auth/login",
                    json={
                        "email": "isolation@example.test",
                        "password": "a long workspace isolation password",
                        "workspace_slug": "second-home",
                        "client_kind": "web",
                        "device": {
                            "id": str(second_device_id),
                            "display_name": "Second workspace browser",
                            "platform": "web",
                            "app_version": "isolation-test",
                            "api_version": "v1",
                        },
                    },
                )
                assert login.status_code == 200, login.text
                assert login.json()["workspace"]["id"] == str(second_workspace_id)
                second_headers = _csrf(login.json()["csrf_token"])

                second_node = await second.post(
                    "/api/v1/nodes",
                    headers=second_headers,
                    json={
                        "id": str(uuid.uuid7()),
                        "operation_id": str(uuid.uuid7()),
                        "kind_key": "item",
                        "provisional_name": "Workspace B visible item",
                    },
                )
                assert second_node.status_code == 201, second_node.text
                second_node_id = second_node.json()["id"]

                foreign_requests = [
                    await second.get(f"/api/v1/nodes/{node_id}"),
                    await second.patch(
                        f"/api/v1/nodes/{node_id}",
                        headers=second_headers,
                        json={"expected_version": 1, "description": "forbidden"},
                    ),
                    await second.post(
                        f"/api/v1/nodes/{node_id}/move",
                        headers=second_headers,
                        json={
                            "operation_id": str(uuid.uuid7()),
                            "expected_version": 1,
                            "new_parent_id": second_node_id,
                        },
                    ),
                    await second.post(
                        f"/api/v1/nodes/{node_id}/archive",
                        headers=second_headers,
                        params={"expected_version": 1},
                    ),
                    await second.get(f"/api/v1/nodes/{node_id}/contents"),
                    await second.post(
                        f"/api/v1/nodes/{node_id}/split",
                        headers=second_headers,
                        json={
                            "operation_id": str(uuid.uuid7()),
                            "expected_version": 1,
                            "parts": [
                                {
                                    "id": str(uuid.uuid7()),
                                    "provisional_name": "Forbidden split one",
                                },
                                {
                                    "id": str(uuid.uuid7()),
                                    "provisional_name": "Forbidden split two",
                                },
                            ],
                        },
                    ),
                    await second.post(
                        f"/api/v1/nodes/{second_node_id}/merge",
                        headers=second_headers,
                        json={
                            "operation_id": str(uuid.uuid7()),
                            "expected_version": 1,
                            "sources": [{"id": node_id, "expected_version": 1}],
                        },
                    ),
                    await second.get(f"/api/v1/ingestion-batches/{batch_id}"),
                    await second.get(f"/api/v1/media/uploads/{upload_id}"),
                    await second.get(f"/api/v1/media/assets/{media_id}"),
                    await second.get(f"/api/v1/labels/{label_data['payload']}"),
                    await second.post(
                        f"/api/v1/labels/{label_data['id']}/bind",
                        headers=second_headers,
                        json={"node_id": second_node_id, "expected_node_version": 1},
                    ),
                    await second.post(
                        f"/api/v1/labels/{label_data['id']}/revoke",
                        headers=second_headers,
                    ),
                    await second.get(f"/api/v1/books/editions/{edition_id}"),
                    await second.patch(
                        f"/api/v1/books/editions/{edition_id}",
                        headers=second_headers,
                        json={"expected_version": 1, "title": "forbidden"},
                    ),
                    await second.get(f"/api/v1/books/editions/{edition_id}/copies"),
                    await second.post(
                        f"/api/v1/nodes/{second_node_id}/book-binding",
                        headers=second_headers,
                        json={"edition_id": edition_id, "expected_node_version": 1},
                    ),
                    await second.get(f"/api/v1/providers/{provider_id}"),
                    await second.patch(
                        f"/api/v1/providers/{provider_id}",
                        headers=second_headers,
                        json={"expected_version": 1, "display_name": "forbidden"},
                    ),
                    await second.post(
                        f"/api/v1/providers/{provider_id}/retire", headers=second_headers
                    ),
                    await second.get(f"/api/v1/models/{model_id}"),
                    await second.put(
                        f"/api/v1/models/{model_id}/capabilities/input.text",
                        headers=second_headers,
                        json={"expected_version": 1, "value": False},
                    ),
                    await second.post(
                        f"/api/v1/models/{model_id}/activate", headers=second_headers
                    ),
                    await second.post(
                        f"/api/v1/embedding-models/{embedding_id}/activate",
                        headers=second_headers,
                    ),
                    await second.post(
                        f"/api/v1/embedding-models/{embedding_id}/rebuild",
                        headers=second_headers,
                    ),
                    await second.get(f"/api/v1/processing-profiles/{processing_profile_id}"),
                    await second.post(
                        "/api/v1/processing-profiles/"
                        f"{processing_profile_id}/revisions/"
                        f"{processing_profile_revision_id}/test",
                        headers=second_headers,
                    ),
                    await second.get(f"/api/v1/processing-runs/{processing_run_id}"),
                    await second.post(
                        f"/api/v1/processing-runs/{processing_run_id}/retry",
                        headers=second_headers,
                    ),
                    await second.post(
                        f"/api/v1/tool-connections/{tool_connection_id}/activate",
                        headers=second_headers,
                    ),
                    await second.post(
                        f"/api/v1/tool-policies/{tool_policy_id}/test",
                        headers=second_headers,
                    ),
                    await second.patch(
                        f"/api/v1/notification-channels/{notification_channel_id}",
                        headers=second_headers,
                        json={"expected_version": 1, "display_name": "forbidden"},
                    ),
                    await second.delete(
                        f"/api/v1/notification-channels/{notification_channel_id}",
                        headers=second_headers,
                    ),
                    await second.post(
                        f"/api/v1/notification-channels/{notification_channel_id}/test",
                        headers=second_headers,
                    ),
                    await second.patch(
                        f"/api/v1/printer-profiles/{printer_profile_id}",
                        headers=second_headers,
                        json={"expected_version": 1, "display_name": "forbidden"},
                    ),
                    await second.post(
                        f"/api/v1/printer-profiles/{printer_profile_id}/retire",
                        headers=second_headers,
                    ),
                    await second.post(
                        f"/api/v1/printer-profiles/{printer_profile_id}/restore",
                        headers=second_headers,
                    ),
                    await second.patch(
                        f"/api/v1/printer-media/{printer_media_id}",
                        headers=second_headers,
                        json={"display_name": "forbidden"},
                    ),
                    await second.post(
                        f"/api/v1/printer-media/{printer_media_id}/archive",
                        headers=second_headers,
                    ),
                    await second.post(
                        f"/api/v1/printer-media/{printer_media_id}/restore",
                        headers=second_headers,
                    ),
                    await second.post(
                        f"/api/v1/label-templates/{label_template_key}/retire",
                        headers=second_headers,
                    ),
                    await second.post(
                        f"/api/v1/label-templates/{label_template_key}/restore",
                        headers=second_headers,
                    ),
                    await second.post(
                        f"/api/v1/print-agents/{agent_id}/heartbeat",
                        headers=second_headers,
                    ),
                    await second.post(
                        f"/api/v1/print-jobs/{print_job_id}/cancel",
                        headers=second_headers,
                    ),
                    await second.get(f"/api/v1/print-jobs/{print_job_id}/attempts"),
                    await second.post(
                        f"/api/v1/jobs/{outbox_job_id}/retry",
                        headers=second_headers,
                    ),
                    await second.post(
                        f"/api/v1/review/{proposal_id}/decide",
                        headers=second_headers,
                        json={"subject_type": "field", "decision": "accept"},
                    ),
                    await second.post(
                        "/api/v1/review/decisions",
                        headers=second_headers,
                        json={
                            "operation_id": str(uuid.uuid7()),
                            "actions": [
                                {
                                    "proposal_id": str(proposal_id),
                                    "subject_type": "field",
                                    "decision": "accept",
                                }
                            ],
                        },
                    ),
                    await second.put(
                        f"/api/v1/nodes/{media_node_id}/representative-media",
                        headers=second_headers,
                        json={
                            "operation_id": str(uuid.uuid7()),
                            "expected_version": 1,
                            "media_asset_id": media_id,
                        },
                    ),
                ]
                assert all(response.status_code == 404 for response in foreign_requests), [
                    (response.request.method, response.request.url.path, response.status_code)
                    for response in foreign_requests
                    if response.status_code != 404
                ]

                foreign_taxon = await second.put(
                    f"/api/v1/nodes/{second_node_id}/taxons/{taxon_id}",
                    headers=second_headers,
                    json={"expected_version": 1},
                )
                assert foreign_taxon.status_code == 404
                foreign_tool_policy = await second.post(
                    "/api/v1/tool-runs/execute",
                    headers=second_headers,
                    json={
                        "policy_id": tool_policy_id,
                        "tool_name": "web.search",
                        "arguments": {"query": "must not execute"},
                        "idempotency_key": "foreign-policy",
                    },
                )
                assert foreign_tool_policy.status_code == 403

                list_checks = {
                    "/api/v1/providers": provider_id,
                    "/api/v1/models": model_id,
                    "/api/v1/embedding-models": embedding_id,
                    "/api/v1/processing-profiles": str(processing_profile_id),
                    "/api/v1/processing-runs": str(processing_run_id),
                    "/api/v1/tool-connections": tool_connection_id,
                    "/api/v1/tool-policies": tool_policy_id,
                    "/api/v1/notification-channels": notification_channel_id,
                    "/api/v1/printer-profiles": printer_profile_id,
                    "/api/v1/printer-media": printer_media_id,
                    "/api/v1/label-templates": label_template_key,
                    "/api/v1/print-agents": agent_id,
                    "/api/v1/print-jobs": print_job_id,
                }
                for path, forbidden_id in list_checks.items():
                    response = await second.get(path)
                    assert response.status_code == 200, (path, response.text)
                    assert str(forbidden_id) not in response.text

                catalogue = await second.get(
                    "/api/v1/catalogue", params={"q": "Workspace A secret wrench"}
                )
                assert catalogue.status_code == 200
                assert node_id not in {value["id"] for value in catalogue.json()["results"]}
                locations = await second.get(
                    "/api/v1/locations/tree", params={"include_items": True}
                )
                assert locations.status_code == 200
                assert node_id not in {value["id"] for value in locations.json()["nodes"]}
                review = await second.get("/api/v1/review")
                assert review.status_code == 200
                assert str(proposal_id) not in {value["id"] for value in review.json()["proposals"]}
                activity = await second.get("/api/v1/activity")
                assert activity.status_code == 200
                assert node_id not in {
                    str(value["subject_id"])
                    for value in activity.json()["events"]
                    if value["subject_id"] is not None
                }
                changes = await second.get("/api/v1/sync/changes")
                assert changes.status_code == 200
                assert node_id not in {value["entity_id"] for value in changes.json()["changes"]}
                foreign_cursor = await second.get(
                    "/api/v1/sync/changes",
                    params={"after_cursor": first_workspace_cursor},
                )
                assert foreign_cursor.status_code == 400
                assert foreign_cursor.json()["detail"] == {"code": "invalid_sync_cursor"}
                unknown_cursor = await second.get(
                    "/api/v1/sync/changes",
                    params={"after_cursor": str(uuid.uuid7())},
                )
                assert unknown_cursor.status_code == 400
                assert unknown_cursor.json()["detail"] == {"code": "invalid_sync_cursor"}
                jobs = await second.get("/api/v1/jobs")
                assert jobs.status_code == 200
                assert outbox_job_id not in {value["id"] for value in jobs.json()["jobs"]}
    finally:
        await _truncate()
