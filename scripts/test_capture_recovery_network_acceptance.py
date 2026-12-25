from __future__ import annotations

import json
from typing import Any

import httpx
import pytest
from scripts.capture_recovery_network_acceptance import (
    AcceptanceError,
    ApiClient,
    _service_origin,
    run_acceptance,
)


def _response(request: httpx.Request, status: int, body: dict[str, Any]) -> httpx.Response:
    return httpx.Response(status, json=body, request=request)


def test_service_origin_requires_an_explicit_origin() -> None:
    assert _service_origin("http://127.0.0.1:8000/") == "http://127.0.0.1:8000"
    with pytest.raises(ValueError, match="credentials"):
        _service_origin("https://user:password@example.test")
    with pytest.raises(ValueError, match="without a path"):
        _service_origin("http://127.0.0.1:8000/api")


def test_acceptance_flow_is_complete_and_preserves_source_material() -> None:
    source_workspace_id = "00000000-0000-4000-8000-000000000001"
    target_workspace_id = "00000000-0000-4000-8000-000000000002"
    source_batch_id = "00000000-0000-4000-8000-000000000003"
    source_entry_id = "00000000-0000-4000-8000-000000000004"
    source_upload_session_id = "00000000-0000-4000-8000-000000000005"
    source_media_id = "00000000-0000-4000-8000-000000000006"
    target_media_id = "00000000-0000-4000-8000-000000000007"
    receipt_id = "00000000-0000-4000-8000-000000000008"
    destination_node_id = "00000000-0000-4000-8000-000000000009"
    calls: list[httpx.Request] = []
    recovery_payload: dict[str, Any] | None = None
    replay_seen = False
    source_capture_id_seen: str | None = None

    source_batch = {
        "id": source_batch_id,
        "client_operation_id": "00000000-0000-4000-8000-000000000010",
        "status": "accepted",
        "mode": "single",
        "destination_node_id": None,
        "processing_profile_revision_id": None,
        "entries": [
            {
                "id": source_entry_id,
                "client_entry_id": "00000000-0000-4000-8000-000000000011",
                "node_id": "00000000-0000-4000-8000-000000000012",
                "observation_id": "00000000-0000-4000-8000-000000000013",
                "status": "accepted",
                "provisional_name": "source",
            }
        ],
    }
    source_upload = {
        "id": source_upload_session_id,
        "client_upload_id": "00000000-0000-4000-8000-000000000014",
        "ingestion_entry_id": source_entry_id,
        "expected_sha256": "a" * 64,
        "expected_size": 404,
        "committed_size": 404,
        "mime_type": "image/jpeg",
        "status": "committed",
        "expires_at": "2030-01-01T00:00:00Z",
        "upload_url": None,
        "deduplicated": False,
        "media": {
            "id": source_media_id,
            "sha256": "a" * 64,
            "mime_type": "image/jpeg",
            "byte_size": 404,
            "width": 1,
            "height": 1,
            "derivation": None,
            "status": "available",
        },
    }

    def handler(request: httpx.Request) -> httpx.Response:
        nonlocal recovery_payload, replay_seen, source_capture_id_seen
        calls.append(request)
        path = request.url.path
        body = (
            json.loads(request.content.decode())
            if request.content and request.headers.get("content-type") == "application/json"
            else None
        )
        if path == "/api/v1/auth/bootstrap":
            assert "authorization" not in request.headers
            return _response(
                request,
                201,
                {
                    "workspace": {
                        "id": source_workspace_id,
                        "name": "source",
                        "slug": "source",
                    },
                    "access_token": "source-token",
                },
            )
        assert request.headers.get("authorization", "").startswith("Bearer ")
        if path == "/api/v1/ingestion-batches" and request.method == "POST":
            source_capture_id_seen = json.loads(request.content.decode())["id"]
            return _response(request, 201, source_batch)
        if source_capture_id_seen and path == "/api/v1/ingestion-batches/" + source_capture_id_seen:
            return _response(request, 200, source_batch)
        if path == "/api/v1/media/uploads" and request.method == "POST":
            if body and body.get("ingestion_entry_id") == source_entry_id:
                return _response(
                    request,
                    201,
                    {**source_upload, "status": "pending", "media": None},
                )
            return _response(request, 201, {"id": "00000000-0000-4000-8000-000000000015"})
        if path == "/api/v1/media/uploads/" + source_upload_session_id:
            return _response(request, 200, source_upload)
        if path.startswith("/api/v1/media/uploads/") and request.method == "PUT":
            return _response(
                request,
                200,
                {
                    **source_upload,
                    "id": "00000000-0000-4000-8000-000000000015",
                    "media": {**source_upload["media"], "id": target_media_id},
                },
            )
        if path == "/api/v1/identity/workspaces":
            return _response(request, 201, {"id": target_workspace_id, "slug": "target"})
        if path == "/api/v1/auth/switch-workspace":
            assert body is not None
            requested = body["workspace_id"]
            if requested == target_workspace_id:
                return _response(request, 200, {"access_token": "target-token"})
            return _response(
                request,
                200,
                {
                    "access_token": "source-token-rotated",
                    "workspace": {"id": source_workspace_id, "slug": "source"},
                },
            )
        if path == "/api/v1/nodes":
            return _response(request, 201, {"id": destination_node_id})
        if path == "/api/v1/capture-recoveries":
            if recovery_payload is None:
                recovery_payload = body
                return _response(request, 201, {"id": receipt_id, "state": "accepted"})
            if body == recovery_payload:
                replay_seen = True
                return _response(request, 200, {"id": receipt_id, "state": "completed"})
            return _response(request, 409, {"detail": "conflict"})
        if path == "/api/v1/capture-recoveries/" + receipt_id + "/complete":
            return _response(request, 200, {"id": receipt_id, "state": "completed"})
        if path == "/api/v1/auth/me":
            return _response(
                request,
                200,
                {"workspace": {"id": source_workspace_id, "slug": "source"}},
            )
        raise AssertionError(f"unexpected mocked route: {request.method} {path}")

    transport = httpx.MockTransport(handler)
    with httpx.Client(transport=transport, follow_redirects=False) as client:
        summary = run_acceptance("http://127.0.0.1:8000", client=client)

    assert summary.source_workspace_id == source_workspace_id
    assert summary.target_workspace_id == target_workspace_id
    assert summary.source_capture_id == source_capture_id_seen
    assert summary.recovery_receipt_id == receipt_id
    assert summary.recovered_media_id == target_media_id
    assert replay_seen
    assert any(
        request.method == "PUT" and request.content.startswith(b"\xff\xd8\xff") for request in calls
    )


def test_redirect_failure_does_not_include_request_credentials() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        return _response(request, 302, {"detail": "redirect"})

    with httpx.Client(transport=httpx.MockTransport(handler), follow_redirects=False) as client:
        api = ApiClient("http://127.0.0.1:8000", access_token="bearer-secret", client=client)
        try:
            with pytest.raises(AcceptanceError, match="redirect") as raised:
                api.request("GET", "/api/v1/auth/me")
        finally:
            api.close()
    assert "bearer-secret" not in str(raised.value)
