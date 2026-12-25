"""Focused MCP capture, document, and client upload contracts."""

from __future__ import annotations

import asyncio
import base64
import hashlib
import json
from pathlib import Path
from typing import Any
from uuid import UUID

import httpx
import pytest
from fastapi import HTTPException
from mcp.client import Client

from pandary.api import ingestion
from pandary.dependencies import Principal
from pandary.mcp_passive_views import compact_batch_claim
from pandary.mcp_server import MAX_MCP_UPLOAD_BYTES, MCPReviewDecision, create_server
from pandary.mcp_upload import MAX_UPLOAD_FILE_BYTES, upload_file

UPLOAD_SESSION_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1851"
CLIENT_UPLOAD_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1852"
BATCH_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1853"
OPERATION_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1854"
ENTRY_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1855"
CLIENT_ENTRY_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1856"
NODE_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1857"
OBSERVATION_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1858"
REVISION_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1859"


def _upload_view(status: str = "open") -> dict[str, Any]:
    return {
        "id": UPLOAD_SESSION_ID,
        "client_upload_id": CLIENT_UPLOAD_ID,
        "ingestion_entry_id": None,
        "expected_sha256": "a" * 64,
        "expected_size": 4,
        "committed_size": 4 if status == "committed" else 0,
        "mime_type": "application/pdf",
        "status": status,
        "expires_at": "2030-10-01T00:00:00Z",
        "media": None,
        "upload_url": None
        if status == "committed"
        else f"/api/v1/media/uploads/{UPLOAD_SESSION_ID}",
        "deduplicated": status == "committed",
    }


def test_mcp_capture_and_document_tools_are_registered_and_forward_exact_contracts() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path.endswith("/document-revisions"):
            return httpx.Response(
                200,
                json={"current": None, "revisions": [], "pending_revisions": []},
            )
        if path.endswith(f"/document-revisions/{REVISION_ID}"):
            return httpx.Response(
                200,
                json={
                    "id": REVISION_ID,
                    "review_state": "accepted",
                    "completeness": "complete",
                    "is_current": True,
                    "source_kind": "human",
                    "supersedes_id": None,
                    "pages": [],
                    "page_count": 1,
                    "metadata": {},
                    "plain_text": "private body",
                },
            )
        if path.endswith("/export"):
            return httpx.Response(
                200,
                content=b"<p>selected body</p>",
                headers={"content-type": "text/html; charset=utf-8"},
            )
        if path.startswith("/api/v1/media/assets/"):
            return httpx.Response(
                200, content=b"%PDF-1.7", headers={"content-type": "application/pdf"}
            )
        if path == "/api/v1/media/uploads":
            payload = json.loads(request.content)
            return httpx.Response(
                201,
                json={
                    **_upload_view(),
                    "client_upload_id": payload["client_upload_id"],
                    "expected_sha256": payload["expected_sha256"],
                    "expected_size": payload["expected_size"],
                    "mime_type": payload["mime_type"],
                },
            )
        if path == f"/api/v1/media/uploads/{UPLOAD_SESSION_ID}":
            if request.method == "PUT":
                assert request.headers["content-type"] == "application/octet-stream"
                assert request.content == b"%PDF"
            return httpx.Response(
                200, json=_upload_view("committed" if request.method == "PUT" else "open")
            )
        if path == f"/api/v1/ingestion-batches/{BATCH_ID}":
            return httpx.Response(200, json={"id": BATCH_ID, "status": "created"})
        if path == "/api/v1/ingestion-batches":
            payload = json.loads(request.content)
            return httpx.Response(
                201,
                json={
                    "id": payload["id"],
                    "client_operation_id": payload["client_operation_id"],
                    "status": "created",
                    "mode": "single",
                    "entries": [],
                },
            )
        raise AssertionError(f"Unexpected route: {request.method} {path}")

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-bearer", http_client=http)
            ) as mcp,
        ):
            tools = {tool.name: tool for tool in (await mcp.list_tools()).tools}
            expected = {
                "capture_upload_prepare",
                "capture_upload_put",
                "capture_upload_status",
                "capture_finalize",
                "capture_status",
                "document_get",
                "document_revision_get",
                "document_export",
            }
            assert expected <= tools.keys()
            assert (
                "document"
                in tools["review_decide"].input_schema["properties"]["subject_type"]["enum"]
            )
            assert (
                "document"
                in tools["review_decide_batch"].input_schema["$defs"]["MCPReviewDecision"][
                    "properties"
                ]["subject_type"]["enum"]
            )
            assert tools["capture_upload_prepare"].annotations.idempotent_hint is True
            assert tools["capture_upload_put"].annotations.idempotent_hint is True
            assert tools["capture_upload_status"].annotations.read_only_hint is True
            assert tools["capture_finalize"].annotations.idempotent_hint is True
            assert tools["document_get"].annotations.read_only_hint is True
            assert tools["document_revision_get"].annotations.read_only_hint is True
            assert tools["document_export"].annotations.read_only_hint is True

            prepare = await mcp.call_tool(
                "capture_upload_prepare",
                {
                    "id": CLIENT_UPLOAD_ID,
                    "sha256": "a" * 64,
                    "byte_size": 4,
                    "mime_type": "application/pdf",
                },
            )
            assert prepare.is_error is False
            assert prepare.structured_content["id"] == UPLOAD_SESSION_ID
            assert (
                prepare.structured_content["upload_path"]
                == f"/api/v1/media/uploads/{UPLOAD_SESSION_ID}"
            )

            put = await mcp.call_tool(
                "capture_upload_put",
                {
                    "upload_id": UPLOAD_SESSION_ID,
                    "data_base64": base64.b64encode(b"%PDF").decode("ascii"),
                },
            )
            assert put.is_error is False
            status = await mcp.call_tool("capture_upload_status", {"upload_id": UPLOAD_SESSION_ID})
            assert status.is_error is False

            batch = {
                "id": BATCH_ID,
                "client_operation_id": OPERATION_ID,
                "entries": [
                    {
                        "id": ENTRY_ID,
                        "client_entry_id": CLIENT_ENTRY_ID,
                        "node_id": NODE_ID,
                        "observation_id": OBSERVATION_ID,
                        "kind": "scan",
                    }
                ],
            }
            first = await mcp.call_tool(
                "capture_finalize", {"batch": batch, "idempotency_key": OPERATION_ID}
            )
            replay = await mcp.call_tool(
                "capture_finalize", {"batch": batch, "idempotency_key": OPERATION_ID}
            )
            assert first.is_error is False and replay.is_error is False
            assert first.structured_content == replay.structured_content
            assert first.structured_content["status"] == "created"
            status = await mcp.call_tool("capture_status", {"batch_id": BATCH_ID})
            assert status.is_error is False
            assert status.structured_content == {"id": BATCH_ID, "status": "created"}

            history = await mcp.call_tool("document_get", {"node_id": NODE_ID})
            selected = await mcp.call_tool(
                "document_revision_get",
                {"node_id": NODE_ID, "revision_id": REVISION_ID},
            )
            exported = await mcp.call_tool(
                "document_export",
                {"node_id": NODE_ID, "revision_id": REVISION_ID, "format": "html"},
            )
            pdf = await mcp.call_tool(
                "media_get", {"media_id": UPLOAD_SESSION_ID, "variant": "original"}
            )
            assert history.is_error is False
            assert selected.is_error is False
            assert "plain_text" not in selected.structured_content
            assert exported.is_error is False
            assert exported.content[0].text == "<p>selected body</p>"
            assert pdf.is_error is False
            assert pdf.content[0].type == "resource"
            assert pdf.content[0].resource.mime_type == "application/pdf"

    asyncio.run(check())
    put_request = next(request for request in requests if request.method == "PUT")
    assert put_request.content == b"%PDF"
    assert put_request.headers["content-type"] == "application/octet-stream"
    finalize_requests = [
        request for request in requests if request.url.path == "/api/v1/ingestion-batches"
    ]
    assert len(finalize_requests) == 2
    assert all(request.headers["Idempotency-Key"] == OPERATION_ID for request in finalize_requests)
    export_request = next(request for request in requests if request.url.path.endswith("/export"))
    assert export_request.url.params["format"] == "html"


def test_document_review_decision_is_validated_as_a_supported_subject() -> None:
    decision = MCPReviewDecision(
        proposal_id=UUID(REVISION_ID),
        subject_type="document",
        decision="accept",
    )
    assert decision.subject_type == "document"
    with pytest.raises(ValueError):
        MCPReviewDecision(
            proposal_id=UUID(REVISION_ID),
            subject_type="unknown",  # type: ignore[arg-type]
            decision="accept",
        )


def test_capture_upload_put_rejects_invalid_base64_and_decoded_oversize_before_request() -> None:
    requests: list[httpx.Request] = []

    async def check() -> None:
        async with (
            httpx.AsyncClient(
                transport=httpx.MockTransport(lambda request: requests.append(request))
            ) as http,
            Client(
                create_server("https://pandary.example", "test-bearer", http_client=http)
            ) as mcp,
        ):
            invalid = await mcp.call_tool(
                "capture_upload_put", {"upload_id": UPLOAD_SESSION_ID, "data_base64": "%%%"}
            )
            oversized = await mcp.call_tool(
                "capture_upload_put",
                {
                    "upload_id": UPLOAD_SESSION_ID,
                    "data_base64": "A" * (((MAX_MCP_UPLOAD_BYTES + 2) // 3) * 4),
                },
            )
            assert invalid.is_error is True
            assert oversized.is_error is True

    asyncio.run(check())
    assert requests == []


def test_capture_finalize_requires_stable_ids_and_caps_body_before_request() -> None:
    requests: list[httpx.Request] = []

    async def check() -> None:
        async with (
            httpx.AsyncClient(
                transport=httpx.MockTransport(lambda request: requests.append(request))
            ) as http,
            Client(
                create_server("https://pandary.example", "test-bearer", http_client=http)
            ) as mcp,
        ):
            missing_batch_ids = await mcp.call_tool(
                "capture_finalize", {"batch": {"entries": []}, "idempotency_key": OPERATION_ID}
            )
            missing_entry_ids = await mcp.call_tool(
                "capture_finalize",
                {
                    "batch": {
                        "id": BATCH_ID,
                        "client_operation_id": OPERATION_ID,
                        "entries": [{"kind": "scan"}],
                    },
                    "idempotency_key": OPERATION_ID,
                },
            )
            oversized = await mcp.call_tool(
                "capture_finalize",
                {
                    "batch": {
                        "id": BATCH_ID,
                        "client_operation_id": OPERATION_ID,
                        "entries": [
                            {
                                "id": ENTRY_ID,
                                "client_entry_id": CLIENT_ENTRY_ID,
                                "node_id": NODE_ID,
                                "observation_id": OBSERVATION_ID,
                                "kind": "scan",
                                "note": "x" * (1024 * 1024),
                            }
                        ],
                    },
                    "idempotency_key": OPERATION_ID,
                },
            )
            assert missing_batch_ids.is_error is True
            assert missing_entry_ids.is_error is True
            assert oversized.is_error is True

    asyncio.run(check())
    assert requests == []


def test_upload_tool_rejects_server_supplied_arbitrary_upload_path() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        return httpx.Response(
            201,
            json={**_upload_view(), "upload_url": "https://evil.example/path"},
        )

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-bearer", http_client=http)
            ) as mcp,
        ):
            result = await mcp.call_tool(
                "capture_upload_prepare",
                {
                    "id": CLIENT_UPLOAD_ID,
                    "sha256": "a" * 64,
                    "byte_size": 4,
                    "mime_type": "application/pdf",
                },
            )
            assert result.is_error is True

    asyncio.run(check())
    assert len(requests) == 1
    assert requests[0].url.host == "pandary.example"


def test_client_upload_hashes_local_file_sniffs_type_and_reuses_stable_session(
    tmp_path: Path,
) -> None:
    path = tmp_path / "not-really-a-png.png"
    source = b"%PDF-1.7\nprivate source\n"
    path.write_bytes(source)
    requests: list[tuple[httpx.Request, bytes]] = []
    prepare_count = 0

    class UploadTransport(httpx.AsyncBaseTransport):
        async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
            nonlocal prepare_count
            body = await request.aread()
            requests.append((request, body))
            if request.method == "POST":
                prepare_count += 1
                payload = json.loads(body)
                response = _upload_view("committed" if prepare_count == 2 else "open")
                response["client_upload_id"] = payload["client_upload_id"]
                response["expected_sha256"] = payload["expected_sha256"]
                response["expected_size"] = payload["expected_size"]
                response["mime_type"] = payload["mime_type"]
                return httpx.Response(201, json=response)
            assert request.method == "PUT"
            assert body == source
            return httpx.Response(200, json=_upload_view("committed"))

    async def check() -> None:
        async with httpx.AsyncClient(transport=UploadTransport()) as client:
            first_id = await upload_file(client, "https://pandary.example", "private-bearer", path)
            second_id = await upload_file(
                client, "https://pandary.example/api/v1", "private-bearer", path
            )
            assert first_id == UUID(UPLOAD_SESSION_ID)
            assert second_id == first_id

    asyncio.run(check())
    prepare_requests = [item for item in requests if item[0].method == "POST"]
    assert len(prepare_requests) == 2
    manifests = [json.loads(body) for _, body in prepare_requests]
    assert manifests[0]["client_upload_id"] == manifests[1]["client_upload_id"]
    assert manifests[0]["expected_sha256"] == hashlib.sha256(source).hexdigest()
    assert manifests[0]["expected_size"] == len(source)
    assert manifests[0]["mime_type"] == "application/pdf"
    put_request, uploaded = next(item for item in requests if item[0].method == "PUT")
    assert put_request.headers["Authorization"] == "Bearer private-bearer"
    assert put_request.headers["content-type"] == "application/octet-stream"
    assert uploaded == source
    assert all("private-bearer" not in str(request.url) for request, _ in requests)


def test_client_upload_rejects_files_above_64_mib_before_network(tmp_path: Path) -> None:
    path = tmp_path / "sparse-large-file"
    with path.open("wb") as source:
        source.truncate(MAX_UPLOAD_FILE_BYTES + 1)

    async def check() -> None:
        async with httpx.AsyncClient(
            transport=httpx.MockTransport(lambda request: pytest.fail())
        ) as client:
            with pytest.raises(ValueError, match="64 MiB"):
                await upload_file(client, "https://pandary.example", "private-bearer", path)

    asyncio.run(check())


class _ScopeSession:
    def __init__(self, scopes: list[str]) -> None:
        self.scopes = scopes
        self.scalar_calls = 0

    async def scalar(self, _statement: object) -> list[str]:
        self.scalar_calls += 1
        return self.scopes


def _integration_principal() -> Principal:
    return Principal(
        account_id=UUID(NODE_ID),
        workspace_id=UUID(BATCH_ID),
        session_id=UUID(OPERATION_ID),
        device_id=None,
        role="owner",
        client_kind="integration",
        must_change_password=False,
        authentication_method="bearer",
    )


@pytest.mark.parametrize("intent", ["default", "pinned"])
def test_capture_only_integration_is_denied_processing_before_idempotency_write(
    monkeypatch: pytest.MonkeyPatch, intent: str
) -> None:
    session = _ScopeSession(["catalogue:read", "capture:write"])
    idempotency_started = False

    async def begin_idempotency(*_args: Any, **_kwargs: Any) -> Any:
        nonlocal idempotency_started
        idempotency_started = True
        raise AssertionError("idempotency writes must happen after the dynamic scope check")

    monkeypatch.setattr(ingestion, "begin_idempotent_operation", begin_idempotency)
    request = ingestion.IngestionBatchCreate(
        processing_intent=intent,
        processing_profile_revision_id=UUID(REVISION_ID) if intent == "pinned" else None,
        entries=[ingestion.IngestionEntryCreate(kind="scan")],
    )

    async def check() -> None:
        with pytest.raises(HTTPException) as failure:
            await ingestion._create_ingestion_batch_impl(
                request,
                _integration_principal(),
                session,  # type: ignore[arg-type]
            )
        assert failure.value.status_code == 403
        assert failure.value.detail["code"] == "integration_scope_required"

    asyncio.run(check())
    assert session.scalar_calls == 1
    assert idempotency_started is False


def test_processing_scope_guard_allows_no_processing_without_scope_lookup() -> None:
    session = _ScopeSession(["catalogue:read", "capture:write"])

    async def check() -> None:
        await ingestion._require_processing_scope_for_capture(
            "none",
            _integration_principal(),
            session,  # type: ignore[arg-type]
        )
        await ingestion._require_processing_scope_for_capture(
            "default",
            Principal(
                account_id=UUID(NODE_ID),
                workspace_id=UUID(BATCH_ID),
                session_id=UUID(OPERATION_ID),
                device_id=None,
                role="owner",
                client_kind="web",
                must_change_password=False,
                authentication_method="cookie",
            ),
            session,  # type: ignore[arg-type]
        )

    asyncio.run(check())
    assert session.scalar_calls == 0


def test_frozen_passive_document_source_and_instruction_metadata_are_preserved() -> None:
    response = {
        "operation_id": OPERATION_ID,
        "items": [
            {
                "claim_token": CLIENT_UPLOAD_ID,
                "item": {
                    "id": ENTRY_ID,
                    "packet": {
                        "schema": "pandary.passive.v1",
                        "instruction": "Use the frozen instructions.",
                        "response_schema": {"type": "object"},
                        "attribute_definitions": [],
                        "allowed_output_fields": ["document"],
                        "source_manifest": [{"media_asset_id": CLIENT_UPLOAD_ID}],
                        "page_ids": ["page-a", "page-b"],
                        "document": {"source_manifest": [{"page_id": "page-a"}]},
                        "media_manifest": [],
                        "media": [],
                    },
                },
            }
        ],
    }

    projected = compact_batch_claim(response)
    item = projected["items"][0]
    contract = projected["contracts"][item["contract_id"]]
    assert contract["instruction"] == "Use the frozen instructions."
    assert item["source_manifest"] == [{"media_asset_id": CLIENT_UPLOAD_ID}]
    assert item["page_ids"] == ["page-a", "page-b"]
    assert item["document"] == {"source_manifest": [{"page_id": "page-a"}]}


MEDIA_ASSET_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1860"


def _committed_upload_view() -> dict[str, Any]:
    return {
        "id": UPLOAD_SESSION_ID,
        "client_upload_id": CLIENT_UPLOAD_ID,
        "ingestion_entry_id": None,
        "expected_sha256": "a" * 64,
        "expected_size": 4,
        "committed_size": 4,
        "mime_type": "image/jpeg",
        "status": "committed",
        "expires_at": "2030-10-01T00:00:00Z",
        "media": {
            "id": MEDIA_ASSET_ID,
            "sha256": "a" * 64,
            "mime_type": "image/jpeg",
            "byte_size": 4,
            "width": 1,
            "height": 1,
            "derivation": {},
            "status": "available",
        },
        "upload_url": None,
        "deduplicated": False,
    }


def _appended_node() -> dict[str, Any]:
    return {
        "id": NODE_ID,
        "version": 6,
        "record_state": "ready",
        "code": "12",
        "observations": [
            {
                "id": OBSERVATION_ID,
                "kind": "photo",
                "raw_user_text": None,
                "barcode_value": None,
                "captured_at": "2026-12-01T10:00:00Z",
                "received_at": "omit",
                "media": [
                    {
                        "id": MEDIA_ASSET_ID,
                        "mime_type": "image/jpeg",
                        "byte_size": 4,
                        "width": 1,
                        "height": 1,
                        "role": "original",
                        "position": 0,
                        "url": "https://example.invalid/private",
                    }
                ],
            }
        ],
    }


def test_capture_append_uses_the_committed_upload_media_id_and_returns_a_receipt() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        path = request.url.path
        if path == "/api/v1/media/uploads":
            return httpx.Response(201, json={**_upload_view(), "mime_type": "image/jpeg"})
        if path == f"/api/v1/media/uploads/{UPLOAD_SESSION_ID}":
            if request.method == "PUT":
                return httpx.Response(200, json=_committed_upload_view())
            return httpx.Response(200, json=_upload_view())
        if path == f"/api/v1/nodes/{NODE_ID}/observations":
            return httpx.Response(200, json=_appended_node())
        raise AssertionError(f"Unexpected route: {request.method} {path}")

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-bearer", http_client=http)
            ) as mcp,
        ):
            tools = {tool.name: tool for tool in (await mcp.list_tools()).tools}
            annotations = tools["capture_append"].annotations
            assert annotations is not None
            assert annotations.read_only_hint is False
            assert annotations.destructive_hint is False
            assert annotations.idempotent_hint is True

            prepared = await mcp.call_tool(
                "capture_upload_prepare",
                {
                    "id": CLIENT_UPLOAD_ID,
                    "sha256": "a" * 64,
                    "byte_size": 4,
                    "mime_type": "image/jpeg",
                },
            )
            assert prepared.is_error is False
            uploaded = await mcp.call_tool(
                "capture_upload_put",
                {
                    "upload_id": UPLOAD_SESSION_ID,
                    "data_base64": base64.b64encode(b"jpeg").decode("ascii"),
                },
            )
            assert uploaded.is_error is False
            media_id = uploaded.structured_content["media"]["id"]
            assert media_id == MEDIA_ASSET_ID

            appended = await mcp.call_tool(
                "capture_append",
                {
                    "node": NODE_ID,
                    "observation_id": OBSERVATION_ID,
                    "client_operation_id": OPERATION_ID,
                    "media": [media_id],
                    "text": "Shelf in the hall",
                    "captured_at": "2026-12-01T10:00:00Z",
                },
            )
            assert appended.is_error is False
            assert appended.structured_content == {
                "id": NODE_ID,
                "version": 6,
                "record_state": "ready",
                "code": "12",
                "observation": {
                    "id": OBSERVATION_ID,
                    "kind": "photo",
                    "captured_at": "2026-12-01T10:00:00Z",
                    "media": [
                        {
                            "id": MEDIA_ASSET_ID,
                            "mime_type": "image/jpeg",
                            "byte_size": 4,
                            "width": 1,
                            "height": 1,
                            "role": "original",
                            "position": 0,
                        }
                    ],
                },
            }

    asyncio.run(check())
    append_request = next(
        request for request in requests if request.url.path.endswith("/observations")
    )
    assert append_request.method == "POST"
    assert json.loads(append_request.content) == {
        "observation_id": OBSERVATION_ID,
        "client_operation_id": OPERATION_ID,
        "media_asset_ids": [MEDIA_ASSET_ID],
        "raw_user_text": "Shelf in the hall",
        "captured_at": "2026-12-01T10:00:00+00:00",
    }


def test_capture_append_resolves_a_code_and_replays_identical_requests() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/catalogue"):
            return httpx.Response(200, json={"results": [{"id": NODE_ID}]})
        if request.url.path == f"/api/v1/nodes/{NODE_ID}/observations":
            return httpx.Response(200, json=_appended_node())
        raise AssertionError(f"Unexpected route: {request.method} {request.url.path}")

    arguments = {
        "node": "code:12",
        "observation_id": OBSERVATION_ID,
        "client_operation_id": OPERATION_ID,
        "text": "Note on the shelf",
    }

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-bearer", http_client=http)
            ) as mcp,
        ):
            first = await mcp.call_tool("capture_append", arguments)
            replay = await mcp.call_tool("capture_append", arguments)
            assert first.is_error is False
            assert replay.is_error is False
            assert first.structured_content == replay.structured_content

    asyncio.run(check())
    catalogue = next(request for request in requests if request.url.path.endswith("/catalogue"))
    assert catalogue.url.params["code"] == "12"
    assert catalogue.url.params["limit"] == "1"
    bodies = [
        json.loads(request.content)
        for request in requests
        if request.url.path.endswith("/observations")
    ]
    assert len(bodies) == 2
    assert bodies[0] == bodies[1]
    assert bodies[0]["media_asset_ids"] == []
    assert bodies[0]["raw_user_text"] == "Note on the shelf"
    assert bodies[0]["captured_at"] is None


def test_capture_append_requires_evidence_and_a_known_record_before_writing() -> None:
    requests: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        requests.append(request)
        if request.url.path.endswith("/catalogue"):
            return httpx.Response(200, json={"results": []})
        raise AssertionError(f"Unexpected route: {request.method} {request.url.path}")

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-bearer", http_client=http)
            ) as mcp,
        ):
            base = {
                "node": NODE_ID,
                "observation_id": OBSERVATION_ID,
                "client_operation_id": OPERATION_ID,
            }
            for extra in ({}, {"text": "   "}, {"media": []}):
                empty = await mcp.call_tool("capture_append", {**base, **extra})
                assert empty.is_error
                assert "Append at least one media asset or nonblank text" in str(empty.content)
            unknown = await mcp.call_tool(
                "capture_append", {**base, "node": "code:missing", "text": "x"}
            )
            assert unknown.is_error
            assert "No record matches that code" in str(unknown.content)
            invalid = await mcp.call_tool("capture_append", {**base, "node": "shelf", "text": "x"})
            assert invalid.is_error

    asyncio.run(check())
    assert [request.url.path for request in requests] == ["/api/v1/catalogue"]
