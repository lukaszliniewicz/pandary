import uuid
from types import SimpleNamespace

import httpx
import pytest
from fastapi import FastAPI

from pandary.api.diagnostics import router as diagnostics_router
from pandary.dependencies import require_admin
from pandary.observability import OperationalLogBuffer, OperationalLoggingMiddleware


def test_operational_log_buffer_is_bounded_filterable_and_cursor_paginated() -> None:
    buffer = OperationalLogBuffer(capacity=2)
    buffer.record(
        level="info",
        component="worker",
        summary="first event",
        detail={"request_id": "one"},
    )
    second = buffer.record(
        level="warning",
        component="api",
        summary="provider route returned 404",
        detail={"status_code": 404},
    )
    third = buffer.record(
        level="error",
        component="api",
        summary="provider route returned 500",
        detail={"status_code": 500},
    )

    entries, next_before = buffer.snapshot(limit=1)
    assert [entry.sequence for entry in entries] == [third.sequence]
    assert next_before == third.sequence
    older, no_more = buffer.snapshot(before_sequence=next_before, limit=10)
    assert [entry.sequence for entry in older] == [second.sequence]
    assert no_more is None
    searched, _ = buffer.snapshot(component="api", search="404", limit=10)
    assert [entry.sequence for entry in searched] == [second.sequence]


@pytest.mark.asyncio
async def test_http_diagnostics_use_route_templates_and_never_capture_raw_paths() -> None:
    app = FastAPI()
    buffer = OperationalLogBuffer(capacity=10)
    app.add_middleware(OperationalLoggingMiddleware, buffer=buffer)

    @app.get("/nodes/{node_id}")
    async def node(node_id: str) -> dict[str, str]:
        return {"id": node_id}

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        matched = await client.get(
            "/nodes/private-node-identifier",
            headers={"X-Request-ID": "browser-request-7"},
        )
        missing = await client.get("/missing/private-provider-token")

    assert matched.headers["X-Request-ID"] == "browser-request-7"
    assert missing.status_code == 404
    entries, _ = buffer.snapshot(limit=10)
    rendered = "\n".join(f"{entry.summary}\n{entry.detail}" for entry in entries)
    assert "/nodes/{node_id}" in rendered
    assert "<unmatched route>" in rendered
    assert "private-node-identifier" not in rendered
    assert "private-provider-token" not in rendered
    assert entries[0].level == "warning"


@pytest.mark.asyncio
async def test_admin_diagnostics_endpoint_exposes_scope_and_retention_honestly() -> None:
    app = FastAPI()
    buffer = OperationalLogBuffer(capacity=10)
    app.state.operational_logs = buffer
    app.include_router(diagnostics_router, prefix="/api/v1")
    workspace_id = uuid.uuid7()
    other_workspace_id = uuid.uuid7()
    app.dependency_overrides[require_admin] = lambda: SimpleNamespace(workspace_id=workspace_id)
    entry = buffer.record(
        workspace_id=workspace_id,
        level="warning",
        component="api",
        summary="POST /api/v1/models returned 404",
        detail={"status_code": 404},
    )
    buffer.record(
        workspace_id=other_workspace_id,
        level="error",
        component="api",
        summary="POST /api/v1/private-other-workspace-route returned 500",
        detail={"status_code": 500},
    )
    buffer.record(
        level="warning",
        component="api",
        summary="Unauthenticated request returned 401",
        detail={"status_code": 401},
    )

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
    ) as client:
        response = await client.get("/api/v1/diagnostics/logs?level=warning")

    assert response.status_code == 200, response.text
    assert response.json() == {
        "entries": [
            {
                "sequence": entry.sequence,
                "occurred_at": entry.occurred_at.isoformat().replace("+00:00", "Z"),
                "level": "warning",
                "component": "api",
                "summary": "POST /api/v1/models returned 404",
                "detail": {"status_code": 404},
            }
        ],
        "next_before_sequence": None,
        "scope": "current_api_process",
        "retention": "bounded_memory",
    }
