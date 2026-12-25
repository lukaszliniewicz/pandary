"""A PDF runs catalogue recognition and page extraction in one durable run."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import uuid
from pathlib import Path

import httpx
import pytest
from pydantic import SecretStr
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import create_async_engine

from pandary.config import Settings
from pandary.db.models import (
    Artifact,
    DocumentRevision,
    MediaAsset,
    Node,
    ObservationNodeLink,
    OutboxEvent,
    StageRun,
)
from pandary.main import create_app
from pandary.worker import _handle_event

DATABASE_URL = os.environ.get("PANDARY_TEST_DATABASE_URL")
pytestmark = [
    pytest.mark.integration,
    pytest.mark.skipif(DATABASE_URL is None, reason="PANDARY_TEST_DATABASE_URL is not configured"),
]


def _two_page_pdf() -> bytes:
    objects: dict[int, bytes] = {
        1: b"<< /Type /Catalog /Pages 2 0 R >>",
        2: b"<< /Type /Pages /Kids [3 0 R 5 0 R] /Count 2 >>",
    }
    for page_id, color in ((3, "1 0 0"), (5, "0 0 1")):
        stream = f"{color} rg 0 0 72 72 re f".encode()
        objects[page_id] = (
            f"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 72 72] "
            f"/Resources << >> /Contents {page_id + 1} 0 R >>"
        ).encode()
        objects[page_id + 1] = (
            f"<< /Length {len(stream)} >>\nstream\n".encode() + stream + b"\nendstream"
        )
    output = bytearray(b"%PDF-1.4\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0] * 7
    for object_id, body in objects.items():
        offsets[object_id] = len(output)
        output.extend(f"{object_id} 0 obj\n".encode())
        output.extend(body)
        output.extend(b"\nendobj\n")
    xref_offset = len(output)
    output.extend(b"xref\n0 7\n0000000000 65535 f \n")
    for offset in offsets[1:]:
        output.extend(f"{offset:010d} 00000 n \n".encode())
    output.extend(f"trailer\n<< /Size 7 /Root 1 0 R >>\nstartxref\n{xref_offset}\n%%EOF\n".encode())
    return bytes(output)


async def _truncate() -> None:
    assert DATABASE_URL is not None
    engine = create_async_engine(DATABASE_URL)
    try:
        async with engine.begin() as connection:
            await connection.execute(text("TRUNCATE TABLE accounts CASCADE"))
    finally:
        await engine.dispose()


@pytest.mark.asyncio
async def test_pdf_first_page_recognition_then_two_page_revision(tmp_path: Path) -> None:
    assert DATABASE_URL is not None
    await _truncate()
    settings = Settings(
        environment="test",
        database_url=SecretStr(DATABASE_URL),
        media_root=tmp_path,
        secret_key=SecretStr("document-processing-test-secret"),
    )
    app = create_app(settings)
    media_id: str | None = None
    catalogue_image_count = 0
    document_page_calls: list[str] = []

    def provider_handler(request: httpx.Request) -> httpx.Response:
        nonlocal catalogue_image_count
        if request.url.path.endswith("/models"):
            return httpx.Response(200, json={"data": [{"id": "test-vision"}]})
        if not request.url.path.endswith("/chat/completions"):
            return httpx.Response(404)
        body = json.loads(request.content)
        encoded = json.dumps(body.get("messages", []))
        if "Extract this one source page" in encoded:
            assert media_id is not None
            page_number = 1 if f"{media_id}:p1" in encoded else 2
            page_id = f"{media_id}:p{page_number}"
            document_page_calls.append(page_id)
            content = {
                "schema": "pandary.document.v1",
                "pages": [
                    {
                        "page_id": page_id,
                        "status": "readable",
                        "html": f"<p>Page {page_number}</p>",
                        "uncertainties": [],
                    }
                ],
                "metadata": {},
            }
        elif "Pandary inventory stage" in encoded:
            catalogue_image_count += encoded.count("image_url")
            content = {
                "title": "Two-page scanned document",
                "document_candidate": {
                    "classification": "document",
                    "confidence": 0.98,
                    "media_indices": [1],
                },
            }
        else:
            return httpx.Response(200, json={"choices": [{"message": {"content": "OK"}}]})
        return httpx.Response(
            200,
            json={
                "choices": [{"message": {"content": json.dumps(content)}}],
                "usage": {"total_tokens": 100},
            },
        )

    try:
        async with app.router.lifespan_context(app):
            original_http = app.state.external_http
            app.state.external_http = httpx.AsyncClient(
                transport=httpx.MockTransport(provider_handler),
                follow_redirects=False,
            )
            await original_http.aclose()
            async with httpx.AsyncClient(
                transport=httpx.ASGITransport(app=app),
                base_url="http://test",
            ) as client:
                bootstrap = await client.post(
                    "/api/v1/auth/bootstrap",
                    json={
                        "email": "document-processing@example.test",
                        "password": "a long document processing password",
                        "workspace_name": "Document workshop",
                    },
                )
                assert bootstrap.status_code == 201, bootstrap.text
                headers = {"X-CSRF-Token": bootstrap.json()["csrf_token"]}
                roles = (await client.get("/api/v1/model-roles")).json()
                role_id = next(role["id"] for role in roles if role["key"] == "quick_digest")
                provider = await client.post(
                    "/api/v1/providers",
                    headers=headers,
                    json={
                        "provider_type": "openai_compatible",
                        "display_name": "Test vision",
                        "base_url": "https://models.example.test/v1",
                        "auth_strategy": "api_key",
                        "credentials": {"api_key": "fixture-only"},
                    },
                )
                assert provider.status_code == 201, provider.text
                provider_id = provider.json()["id"]
                assert (
                    await client.post(
                        f"/api/v1/providers/{provider_id}/test",
                        headers=headers,
                    )
                ).status_code == 200
                model = await client.post(
                    "/api/v1/models",
                    headers=headers,
                    json={
                        "connection_id": provider_id,
                        "provider_model_id": "test-vision",
                        "display_alias": "Test vision",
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
                model_id = model.json()["id"]
                assert (
                    await client.post(
                        f"/api/v1/models/{model_id}/test",
                        headers=headers,
                    )
                ).status_code == 200
                assert (
                    await client.post(
                        f"/api/v1/models/{model_id}/activate",
                        headers=headers,
                    )
                ).status_code == 200
                role_revision = await client.post(
                    f"/api/v1/model-roles/{role_id}/revisions",
                    headers=headers,
                    json={"primary_endpoint_id": model_id},
                )
                assert role_revision.status_code == 201, role_revision.text
                role_revision_id = role_revision.json()["id"]
                assert (
                    await client.post(
                        f"/api/v1/model-roles/{role_id}/revisions/{role_revision_id}/activate",
                        headers=headers,
                    )
                ).status_code == 200
                profile = await client.post(
                    "/api/v1/processing-profiles",
                    headers=headers,
                    json={
                        "stable_key": "document_vision",
                        "display_name": "Document vision",
                        "execution_policy": "unified",
                        "stages": [
                            {
                                "stable_key": "identify",
                                "role_revision_id": role_revision_id,
                                "task_contract_keys": ["visual_identification"],
                            }
                        ],
                    },
                )
                assert profile.status_code == 201, profile.text
                profile_id = profile.json()["id"]
                revision = profile.json()["revisions"][0]
                assert [stage["key"] for stage in revision["stages"]] == [
                    "identify",
                    "document_extract",
                ]
                assert revision["stages"][0]["schema_revision"] == "v2-documents"
                profile_test = await client.post(
                    f"/api/v1/processing-profiles/{profile_id}/revisions/{revision['id']}/test",
                    headers=headers,
                )
                assert profile_test.json()["valid"] is True, profile_test.text
                assert profile_test.json()["document_ready"] is True
                assert (
                    await client.post(
                        f"/api/v1/processing-profiles/{profile_id}/revisions/{revision['id']}/activate",
                        headers=headers,
                    )
                ).status_code == 200
                legacy_profile = await client.post(
                    "/api/v1/processing-profiles",
                    headers=headers,
                    json={
                        "stable_key": "legacy_without_documents",
                        "display_name": "Legacy without documents",
                        "document_support": False,
                        "execution_policy": "unified",
                        "stages": [
                            {
                                "stable_key": "identify",
                                "role_revision_id": role_revision_id,
                                "task_contract_keys": ["visual_identification"],
                            }
                        ],
                    },
                )
                assert legacy_profile.status_code == 201, legacy_profile.text
                legacy_id = legacy_profile.json()["id"]
                legacy_revision = legacy_profile.json()["revisions"][0]
                assert legacy_revision["stages"][0]["schema_revision"] != "v2-documents"
                legacy_test = await client.post(
                    f"/api/v1/processing-profiles/{legacy_id}/revisions/{legacy_revision['id']}/test",
                    headers=headers,
                )
                assert legacy_test.status_code == 200 and legacy_test.json()["valid"] is True
                legacy_activation = await client.post(
                    f"/api/v1/processing-profiles/{legacy_id}/revisions/{legacy_revision['id']}/activate",
                    headers=headers,
                )
                assert legacy_activation.status_code == 200, legacy_activation.text
                selected_default = await client.post(
                    f"/api/v1/processing-profiles/{legacy_id}/capture-default",
                    headers=headers,
                )
                assert selected_default.status_code == 200, selected_default.text
                successors = await asyncio.gather(
                    *(
                        client.post(
                            f"/api/v1/processing-profiles/{legacy_id}/document-successor",
                            headers=headers,
                        )
                        for _ in range(2)
                    )
                )
                assert all(response.status_code == 200 for response in successors), [
                    response.status_code for response in successors
                ]
                assert successors[0].json()["id"] == successors[1].json()["id"]
                legacy_after = await client.get(f"/api/v1/processing-profiles/{legacy_id}")
                assert legacy_after.status_code == 200, legacy_after.text
                assert legacy_after.json()["is_capture_default"] is True
                assert len(legacy_after.json()["revisions"]) == 2
                original_after = next(
                    item
                    for item in legacy_after.json()["revisions"]
                    if item["id"] == legacy_revision["id"]
                )
                assert original_after["stages"][0]["schema_revision"] != "v2-documents"
                document_role = await client.post(
                    "/api/v1/model-roles",
                    headers=headers,
                    json={
                        "stable_key": "document_extractor_role",
                        "display_name": "Document extractor role",
                    },
                )
                assert document_role.status_code == 201, document_role.text
                document_role_id = document_role.json()["id"]
                document_role_revision = await client.post(
                    f"/api/v1/model-roles/{document_role_id}/revisions",
                    headers=headers,
                    json={"primary_endpoint_id": model_id},
                )
                assert document_role_revision.status_code == 201, document_role_revision.text
                document_role_revision_id = document_role_revision.json()["id"]
                document_role_activation = await client.post(
                    f"/api/v1/model-roles/{document_role_id}/revisions/{document_role_revision_id}/activate",
                    headers=headers,
                )
                assert document_role_activation.status_code == 200, document_role_activation.text
                ordinary_input = {
                    "stable_key": "identify",
                    "role_revision_id": role_revision_id,
                    "task_contract_keys": ["visual_identification"],
                }
                explicit_document_id = str(uuid.uuid7())
                document_input = {
                    "id": explicit_document_id,
                    "stable_key": "document_extract",
                    "role_revision_id": document_role_revision_id,
                    "task_contract_keys": ["document_extract"],
                    "reasoning_preset": "none",
                    "timeout_seconds": 123,
                    "maximum_attempts": 3,
                    "stage_policy": {"custom_executor_preference": "preserve"},
                }
                revision_base = {
                    "execution_policy": "unified",
                    "document_support": True,
                }
                explicit_revision = await client.post(
                    f"/api/v1/processing-profiles/{legacy_id}/revisions",
                    headers=headers,
                    json={**revision_base, "stages": [ordinary_input, document_input]},
                )
                assert explicit_revision.status_code == 201, explicit_revision.text
                configured_document = next(
                    stage
                    for stage in explicit_revision.json()["stages"]
                    if stage["key"] == "document_extract"
                )
                assert configured_document["id"] == explicit_document_id
                assert configured_document["role_revision_id"] == document_role_revision_id
                assert configured_document["reasoning_preset"] == "none"
                assert configured_document["timeout_seconds"] == 123
                assert configured_document["maximum_attempts"] == 3
                assert configured_document["stage_policy"]["custom_executor_preference"] == (
                    "preserve"
                )
                assert configured_document["prompt_revision"] == "document-v1"
                assert configured_document["schema_revision"] == "pandary.document.v1"
                explicit_test = await client.post(
                    f"/api/v1/processing-profiles/{legacy_id}/revisions/{explicit_revision.json()['id']}/test",
                    headers=headers,
                )
                assert explicit_test.status_code == 200, explicit_test.text
                assert explicit_test.json()["valid"] is True
                assert explicit_test.json()["document_ready"] is True
                missing_document_role = await client.post(
                    f"/api/v1/processing-profiles/{legacy_id}/revisions",
                    headers=headers,
                    json={
                        **revision_base,
                        "stages": [
                            ordinary_input,
                            {**document_input, "id": str(uuid.uuid7()), "role_revision_id": None},
                        ],
                    },
                )
                assert missing_document_role.status_code == 201, missing_document_role.text
                missing_test = await client.post(
                    f"/api/v1/processing-profiles/{legacy_id}/revisions/{missing_document_role.json()['id']}/test",
                    headers=headers,
                )
                assert missing_test.status_code == 200, missing_test.text
                assert missing_test.json()["valid"] is True
                assert missing_test.json()["document_ready"] is False
                for invalid_stages in (
                    [
                        {
                            **ordinary_input,
                            "task_contract_keys": ["visual_identification", "document_extract"],
                        }
                    ],
                    [ordinary_input, ordinary_input],
                    [
                        ordinary_input,
                        {**document_input, "task_contract_keys": ["attribute_extraction"]},
                    ],
                    [
                        ordinary_input,
                        {**document_input, "tool_policy_revision_id": str(uuid.uuid7())},
                    ],
                ):
                    invalid_revision = await client.post(
                        f"/api/v1/processing-profiles/{legacy_id}/revisions",
                        headers=headers,
                        json={**revision_base, "stages": invalid_stages},
                    )
                    assert invalid_revision.status_code == 422, invalid_revision.text
                unsupported_document = await client.post(
                    f"/api/v1/processing-profiles/{legacy_id}/revisions",
                    headers=headers,
                    json={
                        **revision_base,
                        "document_support": False,
                        "stages": [ordinary_input, document_input],
                    },
                )
                assert unsupported_document.status_code == 422, unsupported_document.text
                node_id, observation_id, entry_id = (uuid.uuid7() for _ in range(3))
                ingested = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json={
                        "processing_profile_revision_id": revision["id"],
                        "mode": "loose_item",
                        "entries": [
                            {
                                "id": str(entry_id),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(node_id),
                                "observation_id": str(observation_id),
                                "kind": "scan",
                                "node_kind_key": "item",
                                "provisional_name": "Scanned pages",
                                "expected_upload_count": 1,
                            }
                        ],
                    },
                )
                assert ingested.status_code == 201, ingested.text
                run = (await client.get("/api/v1/processing-runs")).json()["runs"][0]
                pdf = _two_page_pdf()
                upload = await client.post(
                    "/api/v1/media/uploads",
                    headers=headers,
                    json={
                        "client_upload_id": str(uuid.uuid7()),
                        "ingestion_entry_id": str(entry_id),
                        "expected_sha256": hashlib.sha256(pdf).hexdigest(),
                        "expected_size": len(pdf),
                        "mime_type": "application/pdf",
                    },
                )
                assert upload.status_code == 201, upload.text
                committed = await client.put(
                    f"/api/v1/media/uploads/{upload.json()['id']}",
                    headers={**headers, "Content-Type": "application/octet-stream"},
                    content=pdf,
                )
                assert committed.status_code == 200, committed.text
                media_id = committed.json()["media"]["id"]
                async with app.state.session_factory() as session:
                    event = await session.scalar(
                        select(OutboxEvent).where(
                            OutboxEvent.topic == "processing.run",
                            OutboxEvent.aggregate_id == uuid.UUID(run["id"]),
                        )
                    )
                    assert event is not None
                    await _handle_event(
                        session,
                        event,
                        client=app.state.external_http,
                        runtime_settings=settings,
                    )
                    await session.commit()
                result = await client.get(f"/api/v1/processing-runs/{run['id']}")
                assert result.status_code == 200, result.text
                assert result.json()["state"] == "needs_review", result.text
                assert catalogue_image_count >= 1
                assert document_page_calls == [f"{media_id}:p1", f"{media_id}:p2"]
                async with app.state.session_factory() as session:
                    revisions = list(
                        (
                            await session.scalars(
                                select(DocumentRevision).where(
                                    DocumentRevision.processing_run_id == uuid.UUID(run["id"]),
                                )
                            )
                        ).all()
                    )
                    assert len(revisions) == 1
                    assert [page["page_id"] for page in revisions[0].pages] == document_page_calls
                    stage_runs = list(
                        (
                            await session.scalars(
                                select(StageRun).where(
                                    StageRun.processing_run_id == uuid.UUID(run["id"]),
                                )
                            )
                        ).all()
                    )
                    assert len(stage_runs) == 4  # catalogue, freeze, two page attempts
                    sources = list(
                        (
                            await session.scalars(
                                select(Artifact).where(
                                    Artifact.artifact_type == "document.sources",
                                )
                            )
                        ).all()
                    )
                    assert len(sources) == 1

                passive_profile = await client.post(
                    "/api/v1/processing-profiles",
                    headers=headers,
                    json={
                        "stable_key": "passive_document_vision",
                        "display_name": "Passive document vision",
                        "execution_mode": "passive",
                        "execution_policy": "unified",
                        "stages": [
                            {
                                "stable_key": "identify",
                                "task_contract_keys": ["visual_identification"],
                            }
                        ],
                    },
                )
                assert passive_profile.status_code == 201, passive_profile.text
                passive_revision = passive_profile.json()["revisions"][0]
                passive_profile_id = passive_profile.json()["id"]
                passive_test = await client.post(
                    f"/api/v1/processing-profiles/{passive_profile_id}/revisions/{passive_revision['id']}/test",
                    headers=headers,
                )
                assert passive_test.status_code == 200 and passive_test.json()["valid"] is True
                passive_activation = await client.post(
                    f"/api/v1/processing-profiles/{passive_profile_id}/revisions/{passive_revision['id']}/activate",
                    headers=headers,
                )
                assert passive_activation.status_code == 200, passive_activation.text
                passive_entry = uuid.uuid7()
                passive_ingested = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json={
                        "processing_profile_revision_id": passive_revision["id"],
                        "mode": "loose_item",
                        "entries": [
                            {
                                "id": str(passive_entry),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(uuid.uuid7()),
                                "observation_id": str(uuid.uuid7()),
                                "kind": "scan",
                                "node_kind_key": "item",
                                "provisional_name": "Passive scan",
                                "expected_upload_count": 1,
                            }
                        ],
                    },
                )
                assert passive_ingested.status_code == 201, passive_ingested.text
                passive_run = next(
                    item
                    for item in (await client.get("/api/v1/processing-runs")).json()["runs"]
                    if item["ingestion_entry_id"] == str(passive_entry)
                )
                passive_upload = await client.post(
                    "/api/v1/media/uploads",
                    headers=headers,
                    json={
                        "client_upload_id": str(uuid.uuid7()),
                        "ingestion_entry_id": str(passive_entry),
                        "expected_sha256": hashlib.sha256(pdf).hexdigest(),
                        "expected_size": len(pdf),
                        "mime_type": "application/pdf",
                    },
                )
                assert passive_upload.status_code == 201, passive_upload.text
                passive_committed = await client.put(
                    f"/api/v1/media/uploads/{passive_upload.json()['id']}",
                    headers={**headers, "Content-Type": "application/octet-stream"},
                    content=pdf,
                )
                assert passive_committed.status_code == 200, passive_committed.text
                passive_media_id = passive_committed.json()["media"]["id"]

                async def dispatch(event_key: str | None = None) -> None:
                    async with app.state.session_factory() as session:
                        event = await session.scalar(
                            select(OutboxEvent).where(
                                OutboxEvent.event_key == event_key
                                if event_key is not None
                                else (
                                    (OutboxEvent.topic == "processing.run")
                                    & (OutboxEvent.aggregate_id == uuid.UUID(passive_run_id))
                                )
                            )
                        )
                        assert event is not None, event_key
                        await _handle_event(
                            session,
                            event,
                            client=app.state.external_http,
                            runtime_settings=settings,
                        )
                        await session.commit()

                passive_run_id = passive_run["id"]
                await dispatch()
                for index in range(4):
                    waiting = (await client.get(f"/api/v1/processing-runs/{passive_run_id}")).json()
                    assert waiting["state"] == "waiting_external", (index, waiting["failure_code"])
                    claim = await client.post(
                        "/api/v1/passive-work/claim",
                        headers=headers,
                        json={"client_id": "document-test", "run_id": passive_run_id},
                    )
                    assert claim.status_code == 200, claim.text
                    item = claim.json()["item"]
                    packet = item["packet"]
                    assert packet["schema"] == "pandary.passive-work.v1"
                    if index == 0:
                        assert packet["media_manifest"][0]["mime_type"] == "image/png"
                        response = {
                            "title": "Passive scanned document",
                            "document_candidate": {
                                "classification": "document",
                                "confidence": 0.98,
                                "media_indices": [1],
                            },
                        }
                    else:
                        page_number = min(index, 2)
                        expected_page = f"{passive_media_id}:p{page_number}"
                        assert packet["allowed_output_fields"] == ["document"]
                        assert packet["media_manifest"][0]["page_id"] == expected_page
                        assert len(packet["document_source_manifest"]) == 2
                        response = {
                            "schema": "pandary.document.v1",
                            "pages": [
                                {
                                    "page_id": expected_page,
                                    "status": "readable",
                                    "html": ""
                                    if index == 2
                                    else f"<p>Passive page {page_number}</p>",
                                    "uncertainties": [],
                                }
                            ],
                            "metadata": {},
                        }
                    submitted = await client.post(
                        f"/api/v1/passive-work/{item['id']}/submit",
                        headers=headers,
                        json={"claim_token": claim.json()["claim_token"], "result": response},
                    )
                    assert submitted.status_code == 200, submitted.text
                    await dispatch(f"processing:{passive_run_id}:dispatch:passive-{item['id']}")
                    if index == 2:
                        failed = (
                            await client.get(f"/api/v1/processing-runs/{passive_run_id}")
                        ).json()
                        assert failed["state"] in {"partially_succeeded", "failed_permanent"}
                        retry = await client.post(
                            f"/api/v1/processing-runs/{passive_run_id}/retry",
                            headers={**headers, "Idempotency-Key": str(uuid.uuid7())},
                        )
                        assert retry.status_code == 200, retry.text
                        await dispatch(f"processing:{passive_run_id}:dispatch:retry-1")
                passive_result = (
                    await client.get(f"/api/v1/processing-runs/{passive_run_id}")
                ).json()
                assert passive_result["state"] == "needs_review", passive_result["failure_code"]
                async with app.state.session_factory() as session:
                    passive_revisions = list(
                        (
                            await session.scalars(
                                select(DocumentRevision).where(
                                    DocumentRevision.processing_run_id == uuid.UUID(passive_run_id)
                                )
                            )
                        ).all()
                    )
                    assert len(passive_revisions) == 1
                    assert [page["page_id"] for page in passive_revisions[0].pages] == [
                        f"{passive_media_id}:p1",
                        f"{passive_media_id}:p2",
                    ]
                    passive_stages = list(
                        (
                            await session.scalars(
                                select(StageRun).where(
                                    StageRun.processing_run_id == uuid.UUID(passive_run_id)
                                )
                            )
                        ).all()
                    )
                    page_attempts = [
                        stage.validation_report.get("document_page_id")
                        for stage in passive_stages
                        if stage.validation_report.get("document_page_id")
                    ]
                    assert page_attempts.count(f"{passive_media_id}:p1") == 1
                    assert page_attempts.count(f"{passive_media_id}:p2") == 2

                async def rerun_until_page_two() -> tuple[str, dict[str, object]]:
                    rerun = await client.post(
                        f"/api/v1/processing-runs/{run['id']}/rerun",
                        headers=headers,
                        json={
                            "idempotency_key": str(uuid.uuid7()),
                            "profile_revision_id": passive_revision["id"],
                            "stage_keys": ["document_extract"],
                        },
                    )
                    assert rerun.status_code == 201, rerun.text
                    rerun_id = rerun.json()["id"]
                    await dispatch(f"processing:{rerun_id}:dispatch:rerun-initial")
                    first = await client.post(
                        "/api/v1/passive-work/claim",
                        headers=headers,
                        json={"client_id": "stale-document", "run_id": rerun_id},
                    )
                    assert first.status_code == 200, first.text
                    first_item = first.json()["item"]
                    assert first_item["packet"]["media_manifest"][0]["page_id"] == (
                        f"{media_id}:p1"
                    )
                    accepted = await client.post(
                        f"/api/v1/passive-work/{first_item['id']}/submit",
                        headers=headers,
                        json={
                            "claim_token": first.json()["claim_token"],
                            "result": {
                                "schema": "pandary.document.v1",
                                "pages": [
                                    {
                                        "page_id": f"{media_id}:p1",
                                        "status": "readable",
                                        "html": "<p>Rerun page one</p>",
                                        "uncertainties": [],
                                    }
                                ],
                                "metadata": {},
                            },
                        },
                    )
                    assert accepted.status_code == 200, accepted.text
                    await dispatch(f"processing:{rerun_id}:dispatch:passive-{first_item['id']}")
                    second = await client.post(
                        "/api/v1/passive-work/claim",
                        headers=headers,
                        json={"client_id": "stale-document", "run_id": rerun_id},
                    )
                    assert second.status_code == 200, second.text
                    second_item = second.json()["item"]
                    assert second_item["packet"]["media_manifest"][0]["page_id"] == (
                        f"{media_id}:p2"
                    )
                    return rerun_id, second.json()

                async with app.state.session_factory() as session:
                    original_node = await session.get(Node, node_id)
                    assert original_node is not None
                    accepted_version = original_node.version
                    accepted_revision_id = revisions[0].id

                cancelled_id, cancelled_claim = await rerun_until_page_two()
                cancelled_item = cancelled_claim["item"]
                assert isinstance(cancelled_item, dict)
                stale_submission = await client.post(
                    f"/api/v1/passive-work/{cancelled_item['id']}/submit",
                    headers=headers,
                    json={
                        "claim_token": cancelled_claim["claim_token"],
                        "result": {
                            "schema": "pandary.document.v1",
                            "pages": [
                                {
                                    "page_id": f"{media_id}:p2",
                                    "status": "readable",
                                    "html": "<p>Must not apply</p>",
                                    "uncertainties": [],
                                }
                            ],
                            "metadata": {},
                        },
                    },
                )
                assert stale_submission.status_code == 200, stale_submission.text
                cancellation = await client.post(
                    f"/api/v1/processing-runs/{cancelled_id}/cancel",
                    headers=headers,
                    json={},
                )
                assert cancellation.status_code == 200, cancellation.text
                assert cancellation.json()["state"] in {"cancelled", "requested"}
                await dispatch(f"processing:{cancelled_id}:dispatch:passive-{cancelled_item['id']}")
                async with app.state.session_factory() as session:
                    assert (
                        await session.scalar(
                            select(DocumentRevision.id).where(
                                DocumentRevision.processing_run_id == uuid.UUID(cancelled_id)
                            )
                        )
                        is None
                    )
                    unchanged = await session.get(Node, node_id)
                    assert unchanged is not None and unchanged.version == accepted_version

                changed_id, changed_claim = await rerun_until_page_two()
                changed_item = changed_claim["item"]
                assert isinstance(changed_item, dict)
                submitted_second = await client.post(
                    f"/api/v1/passive-work/{changed_item['id']}/submit",
                    headers=headers,
                    json={
                        "claim_token": changed_claim["claim_token"],
                        "result": {
                            "schema": "pandary.document.v1",
                            "pages": [
                                {
                                    "page_id": f"{media_id}:p2",
                                    "status": "readable",
                                    "html": "<p>Changed-source page</p>",
                                    "uncertainties": [],
                                }
                            ],
                            "metadata": {},
                        },
                    },
                )
                assert submitted_second.status_code == 200, submitted_second.text
                late_entry, late_observation, late_node = (uuid.uuid7() for _ in range(3))
                late_source = pdf + b"\n% newly attached original\n"
                late_ingested = await client.post(
                    "/api/v1/ingestion-batches",
                    headers=headers,
                    json={
                        "processing_profile_revision_id": revision["id"],
                        "mode": "loose_item",
                        "entries": [
                            {
                                "id": str(late_entry),
                                "client_entry_id": str(uuid.uuid7()),
                                "node_id": str(late_node),
                                "observation_id": str(late_observation),
                                "kind": "scan",
                                "node_kind_key": "item",
                                "provisional_name": "Later evidence",
                                "expected_upload_count": 1,
                            }
                        ],
                    },
                )
                assert late_ingested.status_code == 201, late_ingested.text
                late_upload = await client.post(
                    "/api/v1/media/uploads",
                    headers=headers,
                    json={
                        "client_upload_id": str(uuid.uuid7()),
                        "ingestion_entry_id": str(late_entry),
                        "expected_sha256": hashlib.sha256(late_source).hexdigest(),
                        "expected_size": len(late_source),
                        "mime_type": "application/pdf",
                    },
                )
                assert late_upload.status_code == 201, late_upload.text
                late_committed = await client.put(
                    f"/api/v1/media/uploads/{late_upload.json()['id']}",
                    headers={**headers, "Content-Type": "application/octet-stream"},
                    content=late_source,
                )
                assert late_committed.status_code == 200, late_committed.text
                async with app.state.session_factory() as session:
                    asset = await session.get(MediaAsset, uuid.UUID(media_id))
                    assert asset is not None
                    original_path = tmp_path / asset.storage_key
                    assert original_path.read_bytes() == pdf
                    original_node = await session.get(Node, node_id)
                    assert original_node is not None
                    session.add(
                        ObservationNodeLink(
                            workspace_id=original_node.workspace_id,
                            observation_id=late_observation,
                            node_id=node_id,
                            role="later",
                            source_kind="user",
                        )
                    )
                    await session.commit()
                try:
                    await dispatch(f"processing:{changed_id}:dispatch:passive-{changed_item['id']}")
                    changed_result = (
                        await client.get(f"/api/v1/processing-runs/{changed_id}")
                    ).json()
                    assert changed_result["state"] in {
                        "partially_succeeded",
                        "failed_permanent",
                    }
                    assert "source changed" in json.dumps(changed_result).lower()
                    async with app.state.session_factory() as session:
                        assert (
                            await session.scalar(
                                select(DocumentRevision.id).where(
                                    DocumentRevision.processing_run_id == uuid.UUID(changed_id)
                                )
                            )
                            is None
                        )
                        still_accepted = await session.get(DocumentRevision, accepted_revision_id)
                        assert still_accepted is not None
                        unchanged = await session.get(Node, node_id)
                        assert unchanged is not None and unchanged.version == accepted_version
                finally:
                    async with app.state.session_factory() as session:
                        link = await session.get(ObservationNodeLink, (late_observation, node_id))
                        assert link is not None
                        await session.delete(link)
                        await session.commit()
                    assert original_path.read_bytes() == pdf

                detached_id, detached_claim = await rerun_until_page_two()
                detached_item = detached_claim["item"]
                assert isinstance(detached_item, dict)
                detached_submit = await client.post(
                    f"/api/v1/passive-work/{detached_item['id']}/submit",
                    headers=headers,
                    json={
                        "claim_token": detached_claim["claim_token"],
                        "result": {
                            "schema": "pandary.document.v1",
                            "pages": [
                                {
                                    "page_id": f"{media_id}:p2",
                                    "status": "readable",
                                    "html": "<p>Detached-source page</p>",
                                    "uncertainties": [],
                                }
                            ],
                            "metadata": {},
                        },
                    },
                )
                assert detached_submit.status_code == 200, detached_submit.text
                async with app.state.session_factory() as session:
                    original_link = await session.get(
                        ObservationNodeLink, (observation_id, node_id)
                    )
                    assert original_link is not None
                    saved_original_link = {
                        "workspace_id": original_link.workspace_id,
                        "observation_id": original_link.observation_id,
                        "node_id": original_link.node_id,
                        "role": original_link.role,
                        "source_kind": original_link.source_kind,
                        "lineage_event_id": original_link.lineage_event_id,
                    }
                    await session.delete(original_link)
                    await session.commit()
                try:
                    await dispatch(
                        f"processing:{detached_id}:dispatch:passive-{detached_item['id']}"
                    )
                    detached_result = (
                        await client.get(f"/api/v1/processing-runs/{detached_id}")
                    ).json()
                    assert detached_result["state"] in {
                        "partially_succeeded",
                        "failed_permanent",
                    }
                    assert "source changed" in json.dumps(detached_result).lower()
                    async with app.state.session_factory() as session:
                        assert (
                            await session.scalar(
                                select(DocumentRevision.id).where(
                                    DocumentRevision.processing_run_id == uuid.UUID(detached_id)
                                )
                            )
                            is None
                        )
                        assert await session.get(DocumentRevision, accepted_revision_id)
                        unchanged = await session.get(Node, node_id)
                        assert unchanged is not None and unchanged.version == accepted_version
                finally:
                    async with app.state.session_factory() as session:
                        session.add(ObservationNodeLink(**saved_original_link))
                        await session.commit()
                    assert original_path.read_bytes() == pdf
    finally:
        await _truncate()
