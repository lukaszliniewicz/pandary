"""MCP protocol and REST mapping checks through the real Python SDK."""

from __future__ import annotations

import asyncio
import base64
import json
import sys
from pathlib import Path
from typing import get_args
from uuid import UUID

import httpx
import pytest
from mcp.client import Client
from mcp.client.stdio import StdioServerParameters

from pandary.api.catalogue_commands import Command
from pandary.api.catalogue_requests import RequestPlan
from pandary.api.node_models import NodeDetail
from pandary.mcp_credentials import CredentialProvisioner, CredentialStore
from pandary.mcp_server import AdapterError, MCPCatalogueCommand, create_server

PROPOSAL_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1852"
NODE_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1853"
RUN_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1854"
OPERATION_ID = "0199d5e8-318f-7eb8-88d7-78322f1c1855"
CLAIM_TOKEN = "0199d5e8-318f-7eb8-88d7-78322f1c1856"


def node_detail_response() -> dict[str, object]:
    """Build the actual REST NodeDetail shape used by scalar review decisions."""
    return NodeDetail(
        id=NODE_ID,
        parent_id=None,
        kind={
            "id": NODE_ID,
            "key": "item",
            "display_name": "Item",
            "icon": None,
            "suggests_children": False,
            "label_by_default": False,
            "usually_portable": False,
            "is_structural": False,
            "is_system": False,
            "version": 1,
            "archived_at": None,
        },
        provisional_name="Example item",
        display_title="Example item",
        description=None,
        record_state="active",
        version=7,
        collection_membership_version=0,
        properties={},
        representative_media_id=None,
        representative_media_source=None,
        breadcrumb=[],
        direct_child_count=0,
        observations=[],
        attributes=[],
        taxons=[],
        field_values=[],
        labels=[],
        book=None,
        created_at="2026-10-07T00:00:00Z",
        updated_at="2026-10-07T00:00:00Z",
        archived_at=None,
    ).model_dump(mode="json", exclude_none=False)


@pytest.mark.parametrize("mode,version", [("auto", "2026-07-28"), ("legacy", "2025-11-25")])
def test_sdk_negotiation_discovery_and_tool_call(mode: str, version: str) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"results": [], "limit": 10, "offset": 0})

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("http://localhost:8000", "test-token", http_client=http), mode=mode
            ) as client,
        ):
            assert client.protocol_version == version
            discovered = {tool.name: tool for tool in (await client.list_tools()).tools}
            names = set(discovered)
            assert {
                "catalogue_search",
                "catalogue_edit",
                "places_tree",
                "vocabulary_get",
                "node_get",
                "review_decide",
                "review_decide_batch",
                "passive_work_claim",
                "passive_work_submit",
            } <= names
            assert all(tool.annotations is not None for tool in discovered.values())
            for name in (
                "catalogue_search",
                "node_get",
                "review_list",
                "processing_list",
                "processing_get",
                "profiles_list",
            ):
                detail = discovered[name].input_schema["properties"]["detail"]
                assert detail["enum"] == ["compact", "full"]
                assert detail["default"] == "compact"
            assert (
                discovered["review_decide"].input_schema["properties"]["detail"]["default"]
                == "compact"
            )
            assert (
                discovered["catalogue_edit"].input_schema["properties"]["detail"]["default"]
                == "compact"
            )
            assert (
                discovered["review_decide_batch"].input_schema["properties"]["actions"]["type"]
                == "array"
            )
            for name in (
                "catalogue_search",
                "catalogue_similar_photos",
                "places_tree",
                "vocabulary_get",
                "node_get",
                "media_get",
                "media_thumbnails",
                "review_list",
                "processing_list",
                "processing_get",
                "profiles_list",
                "jobs_list",
                "jobs_attempts",
                "passive_work_list",
                "passive_work_get",
                "passive_media_get",
                "requests_list",
                "transcription_settings_get",
                "transcription_jobs_list",
            ):
                assert discovered[name].annotations.read_only_hint is True
            for name in (
                "review_decide",
                "review_decide_batch",
                "processing_cancel",
                "catalogue_split",
            ):
                assert discovered[name].annotations.destructive_hint is True
            assert discovered["catalogue_split"].annotations.idempotent_hint is True
            edit = discovered["catalogue_edit"].annotations
            assert edit.read_only_hint is False
            assert edit.destructive_hint is True
            assert edit.idempotent_hint is True
            assert edit.open_world_hint is False
            for name in ("passive_work_claim", "passive_work_renew", "passive_work_release"):
                assert discovered[name].annotations.idempotent_hint is False
            submit = discovered["passive_work_submit"].annotations
            assert submit.read_only_hint is False
            assert submit.destructive_hint is False
            assert submit.idempotent_hint is True
            assert submit.open_world_hint is False
            retry = discovered["transcription_retry"].annotations
            assert retry.read_only_hint is False
            assert retry.destructive_hint is False
            assert retry.idempotent_hint is False
            assert retry.open_world_hint is True
            for name in (
                "processing_start",
                "processing_retry",
                "transcription_start",
                "jobs_retry",
            ):
                assert discovered[name].annotations.open_world_hint is True
                assert discovered[name].annotations.idempotent_hint is True
            assert discovered["passive_work_submit"].annotations.open_world_hint is False
            assert discovered["processing_cancel"].annotations.destructive_hint is True
            open_world_tools = {
                "processing_start",
                "processing_retry",
                "transcription_start",
                "transcription_retry",
                "jobs_retry",
            }
            for name, tool in discovered.items():
                assert tool.annotations.open_world_hint is (name in open_world_tools)
            result = await client.call_tool("catalogue_search", {"q": "book", "limit": 10})
            assert result.is_error is False
            assert result.structured_content["results"] == []

    asyncio.run(check())
    assert len(seen) == 1
    assert seen[0].url.path == "/api/v1/catalogue"
    assert seen[0].url.params["q"] == "book"
    assert seen[0].headers["Authorization"] == "Bearer test-token"


def test_review_operation_id_and_passive_queue_routes() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/claim"):
            return httpx.Response(204)
        if request.url.path.endswith("/decide"):
            return httpx.Response(200, json=node_detail_response())
        return httpx.Response(200, json={"ok": True})

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example/api/v1", "test-token", http_client=http)
            ) as client,
        ):
            for name, args in [
                (
                    "review_decide",
                    {
                        "proposal_id": PROPOSAL_ID,
                        "subject_type": "field",
                        "decision": "accept",
                        "operation_id": OPERATION_ID,
                    },
                ),
                (
                    "passive_work_claim",
                    {"client_id": "mcp", "lease_seconds": 30, "run_id": RUN_ID},
                ),
                (
                    "passive_work_submit",
                    {"work_id": NODE_ID, "claim_token": CLAIM_TOKEN, "result": {"answer": 1}},
                ),
            ]:
                response = await client.call_tool(name, args)
                assert response.is_error is False
                if name == "review_decide":
                    assert response.structured_content == {
                        "operation_id": OPERATION_ID,
                        "proposal_id": PROPOSAL_ID,
                        "subject_type": "field",
                        "decision": "accept",
                        "node_id": NODE_ID,
                        "version": 7,
                        "record_state": "active",
                    }
            assert seen[1].url.path == "/api/v1/passive-work/claim"

    asyncio.run(check())
    assert seen[0].url.path == f"/api/v1/review/{PROPOSAL_ID}/decide"
    assert seen[0].headers["Idempotency-Key"] == OPERATION_ID
    assert OPERATION_ID in seen[0].content.decode()
    assert seen[2].url.path == f"/api/v1/passive-work/{NODE_ID}/submit"
    assert CLAIM_TOKEN in seen[2].content.decode()


@pytest.mark.parametrize("mode,version", [("auto", "2026-07-28"), ("legacy", "2025-11-25")])
def test_review_batch_mapping_validation_and_replay_header(mode: str, version: str) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(
            200,
            json={
                "operation_id": OPERATION_ID,
                "decided": 2,
                "affected_node_ids": [NODE_ID],
            },
        )

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-token", http_client=http), mode=mode
            ) as client,
        ):
            assert client.protocol_version == version
            valid = await client.call_tool(
                "review_decide_batch",
                {
                    "operation_id": OPERATION_ID,
                    "actions": [
                        {
                            "proposal_id": PROPOSAL_ID,
                            "subject_type": "field",
                            "decision": "accept",
                        },
                        {
                            "proposal_id": RUN_ID,
                            "subject_type": "attribute",
                            "decision": "edit",
                            "edited_value": 0,
                            "edited_unit": "count",
                            "note": "Corrected to zero",
                        },
                    ],
                },
            )
            assert not valid.is_error
            assert valid.structured_content == {
                "operation_id": OPERATION_ID,
                "decided": 2,
                "affected_node_ids": [NODE_ID],
            }

            invalid_calls = [
                {
                    "operation_id": OPERATION_ID,
                    "actions": [
                        {
                            "proposal_id": PROPOSAL_ID,
                            "subject_type": "field",
                            "decision": "edit",
                        }
                    ],
                },
                {
                    "operation_id": OPERATION_ID,
                    "actions": [
                        {
                            "proposal_id": PROPOSAL_ID,
                            "subject_type": "field",
                            "decision": "accept",
                            "edited_value": 0,
                        }
                    ],
                },
                {
                    "operation_id": OPERATION_ID,
                    "actions": [
                        {
                            "proposal_id": PROPOSAL_ID,
                            "subject_type": "field",
                            "decision": "accept",
                            "edited_unit": "u" * 41,
                        }
                    ],
                },
                {
                    "operation_id": OPERATION_ID,
                    "actions": [
                        {
                            "proposal_id": PROPOSAL_ID,
                            "subject_type": "field",
                            "decision": "accept",
                            "note": "n" * 2001,
                        }
                    ],
                },
                {
                    "operation_id": OPERATION_ID,
                    "actions": [
                        {
                            "proposal_id": PROPOSAL_ID,
                            "subject_type": "invalid",
                            "decision": "accept",
                        }
                    ],
                },
                {
                    "operation_id": OPERATION_ID,
                    "actions": [
                        {
                            "proposal_id": PROPOSAL_ID,
                            "subject_type": "field",
                            "decision": "accept",
                            "subject_typo": "field",
                        }
                    ],
                },
                {"operation_id": OPERATION_ID, "actions": []},
                {
                    "operation_id": OPERATION_ID,
                    "actions": [
                        {
                            "proposal_id": PROPOSAL_ID,
                            "subject_type": "field",
                            "decision": "accept",
                        }
                    ]
                    * 101,
                },
                {
                    "operation_id": OPERATION_ID,
                    "actions": [
                        {
                            "proposal_id": PROPOSAL_ID,
                            "subject_type": "field",
                            "decision": "accept",
                        },
                        {
                            "proposal_id": PROPOSAL_ID,
                            "subject_type": "field",
                            "decision": "reject",
                        },
                    ],
                },
            ]
            for arguments in invalid_calls:
                result = await client.call_tool("review_decide_batch", arguments)
                assert result.is_error

    asyncio.run(check())
    assert len(seen) == 1
    request = seen[0]
    assert request.method == "POST"
    assert request.url.path == "/api/v1/review/decisions"
    assert request.headers["Idempotency-Key"] == OPERATION_ID
    assert json.loads(request.content) == {
        "operation_id": OPERATION_ID,
        "actions": [
            {
                "proposal_id": PROPOSAL_ID,
                "subject_type": "field",
                "decision": "accept",
                "edited_value": None,
                "edited_unit": None,
                "note": None,
            },
            {
                "proposal_id": RUN_ID,
                "subject_type": "attribute",
                "decision": "edit",
                "edited_value": 0,
                "edited_unit": "count",
                "note": "Corrected to zero",
            },
        ],
    }


@pytest.mark.parametrize("mode,version", [("auto", "2026-07-28"), ("legacy", "2025-11-25")])
def test_full_detail_returns_original_api_shapes(mode: str, version: str) -> None:
    node = node_detail_response()
    catalogue = {
        "query": "book",
        "requested_mode": "text",
        "applied_mode": "text",
        "semantic_state": "not_requested",
        "semantic_model_revision_id": None,
        "semantic_detail": None,
        "results": [
            {
                "id": NODE_ID,
                "parent_id": None,
                "kind": {"id": NODE_ID, "key": "item", "display_name": "Item"},
                "title": "Book",
                "description": None,
                "record_state": "active",
                "version": 1,
                "breadcrumb": [],
                "representative_media_id": None,
                "matched_media_id": None,
                "taxonomy_paths": [],
                "attributes": {},
                "tags": [],
                "bibliographic": {},
                "score": 0.0,
                "match_reasons": [],
                "created_at": "2026-10-07T00:00:00Z",
                "updated_at": "2026-10-07T00:00:00Z",
            }
        ],
        "limit": 10,
        "offset": 0,
        "has_more": False,
    }
    review = {
        "proposals": [
            {
                "id": PROPOSAL_ID,
                "node_id": NODE_ID,
                "node_title": "Book",
                "node_kind": "item",
                "representative_media_id": RUN_ID,
                "subject_type": "field",
                "field_key": "title",
                "value": "Book",
                "value_type": "string",
                "value_schema": {"type": "string"},
                "previous_value": None,
                "source_kind": "processing",
                "confidence": 0.8,
                "evidence_note": "source",
                "evidence_media": [{"id": RUN_ID, "mime_type": "image/jpeg"}],
                "created_at": "2026-10-07T00:00:00Z",
            }
        ],
        "affected_record_count": 1,
    }
    run = {
        "id": RUN_ID,
        "profile_revision_id": OPERATION_ID,
        "observation_id": NODE_ID,
        "ingestion_entry_id": None,
        "state": "failed_permanent",
        "priority": 0,
        "input_manifest": {"source": "diagnostic"},
        "started_at": "2026-10-07T00:00:00Z",
        "completed_at": "2026-10-07T00:01:00Z",
        "failure_code": "invalid_output",
        "failure_detail": "validation failed",
        "created_at": "2026-10-07T00:00:00Z",
        "updated_at": "2026-10-07T00:01:00Z",
        "retry_idempotency_supported": False,
        "stages": [],
    }
    profiles = [
        {
            "id": NODE_ID,
            "key": "default",
            "display_name": "Default",
            "description": "Profile",
            "is_capture_default": False,
            "revisions": [
                {
                    "id": OPERATION_ID,
                    "revision": 1,
                    "execution_mode": "provider",
                    "execution_policy": "unified",
                    "decomposition_policy": "off",
                    "lifecycle_state": "active",
                    "resource_policy": {"maximum_input_tokens": 123},
                    "stages": [
                        {
                            "id": RUN_ID,
                            "key": "classify",
                            "position": 0,
                            "task_contracts": [
                                {
                                    "id": PROPOSAL_ID,
                                    "key": "catalogue.classify",
                                    "revision": 1,
                                    "display_name": "Classify",
                                    "input_schema": {"type": "object"},
                                    "output_schema": {"type": "object"},
                                    "capability_requirements": {},
                                    "validation_policy": {},
                                    "resource_policy": {},
                                    "privacy_class": "internal",
                                    "partial_output_useful": False,
                                }
                            ],
                            "role_revision_id": None,
                            "tool_policy_revision_id": None,
                            "reasoning_preset": "balanced",
                            "prompt_revision": "v1",
                            "schema_revision": "v1",
                            "timeout_seconds": 90,
                            "maximum_attempts": 2,
                            "stage_policy": {},
                        }
                    ],
                    "activated_at": "2026-10-07T00:00:00Z",
                    "retired_at": None,
                    "created_at": "2026-10-07T00:00:00Z",
                }
            ],
        }
    ]

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path.endswith("/catalogue"):
            response = catalogue
        elif path.endswith("/review"):
            response = review
        elif path.endswith("/decide"):
            response = node
        elif path.endswith("/processing-profiles"):
            return httpx.Response(200, json=profiles)
        elif path.endswith("/processing-runs"):
            response = {"runs": [run]}
        elif "/processing-runs/" in path:
            response = run
        elif "/nodes/" in path:
            response = node
        else:
            raise AssertionError(f"Unexpected API path: {path}")
        return httpx.Response(200, json=response)

    calls = [
        ("catalogue_search", {"detail": "full"}, catalogue),
        ("node_get", {"node_id": NODE_ID, "detail": "full"}, node),
        ("review_list", {"detail": "full"}, review),
        ("processing_list", {"detail": "full"}, {"runs": [run]}),
        ("processing_get", {"run_id": RUN_ID, "detail": "full"}, run),
        ("profiles_list", {"detail": "full"}, profiles),
        (
            "review_decide",
            {
                "proposal_id": PROPOSAL_ID,
                "subject_type": "field",
                "decision": "accept",
                "operation_id": OPERATION_ID,
                "detail": "full",
            },
            node,
        ),
    ]

    def payload(result) -> object:
        if result.structured_content is not None:
            return result.structured_content
        return json.loads(result.content[0].text)

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-token", http_client=http), mode=mode
            ) as client,
        ):
            assert client.protocol_version == version
            for name, arguments, expected in calls:
                result = await client.call_tool(name, arguments)
                assert not result.is_error
                actual = payload(result)
                if name == "profiles_list" and isinstance(actual, dict):
                    actual = actual["result"]
                assert actual == expected

    asyncio.run(check())


def test_review_decision_does_not_invent_receipt_for_incomplete_api_response() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": NODE_ID, "version": 1})

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-token", http_client=http)
            ) as client,
        ):
            result = await client.call_tool(
                "review_decide",
                {
                    "proposal_id": PROPOSAL_ID,
                    "subject_type": "field",
                    "decision": "accept",
                    "operation_id": OPERATION_ID,
                },
            )
            assert result.is_error
            assert "incomplete review decision response" in str(result.content)
            assert result.structured_content is None

    asyncio.run(check())
    assert len(seen) == 1


def test_review_filter_is_forwarded_to_rest() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"proposals": [], "affected_record_count": 0})

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(create_server("http://localhost", "test-token", http_client=http)) as client,
        ):
            result = await client.call_tool("review_list", {"node_id": NODE_ID})
            assert not result.is_error
            result = await client.call_tool("review_list", {"limit": 1})
            assert not result.is_error
            result = await client.call_tool("passive_work_list", {"limit": 1})
            assert not result.is_error

    asyncio.run(check())
    assert seen[0].url.params["node_id"] == NODE_ID
    assert "node_id" not in seen[1].url.params
    assert "run_id" not in seen[2].url.params
    assert "state" not in seen[2].url.params


def test_processing_start_forwards_explicit_profile_revision() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": RUN_ID})

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(create_server("http://localhost", "test-token", http_client=http)) as client,
        ):
            result = await client.call_tool(
                "processing_start",
                {
                    "node_id": NODE_ID,
                    "observation_id": RUN_ID,
                    "idempotency_key": "profile-choice-1",
                    "profile_revision_id": OPERATION_ID,
                },
            )
            assert not result.is_error

    asyncio.run(check())
    assert seen[0].url.path == f"/api/v1/nodes/{NODE_ID}/process"
    assert json.loads(seen[0].content)["profile_revision_id"] == OPERATION_ID


def test_transcription_tool_discovery_and_rest_forwarding() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"items": [], "state": "queued", "mode": "off"})

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(create_server("http://localhost", "test-token", http_client=http)) as client,
        ):
            tools = {tool.name: tool for tool in (await client.list_tools()).tools}
            assert {
                "transcription_settings_get",
                "transcription_jobs_list",
                "transcription_start",
                "transcription_retry",
            } <= tools.keys()
            assert tools["transcription_settings_get"].annotations.read_only_hint is True
            assert tools["transcription_jobs_list"].annotations.read_only_hint is True
            assert tools["transcription_start"].annotations.idempotent_hint is True

            results = [
                await client.call_tool("transcription_settings_get", {}),
                await client.call_tool("transcription_jobs_list", {"node_id": NODE_ID}),
                await client.call_tool(
                    "transcription_start",
                    {
                        "node_id": NODE_ID,
                        "observation_id": RUN_ID,
                        "media_asset_id": OPERATION_ID,
                    },
                ),
                await client.call_tool("transcription_retry", {"job_id": CLAIM_TOKEN}),
            ]
            assert all(not result.is_error for result in results)

    asyncio.run(check())
    assert [request.method for request in seen] == ["GET", "GET", "POST", "POST"]
    assert seen[0].url.path == "/api/v1/transcription/settings"
    assert seen[1].url.path == "/api/v1/transcription/jobs"
    assert seen[1].url.params["node_id"] == NODE_ID
    assert seen[2].url.path == "/api/v1/transcription/jobs"
    assert json.loads(seen[2].read()) == {
        "node_id": NODE_ID,
        "observation_id": RUN_ID,
        "media_asset_id": OPERATION_ID,
    }
    assert seen[3].url.path == f"/api/v1/transcription/jobs/{CLAIM_TOKEN}/retry"


@pytest.mark.parametrize("mode,version", [("auto", "2026-07-28"), ("legacy", "2025-11-25")])
def test_real_stdio_entrypoint_discovery(mode: str, version: str) -> None:
    entrypoint = Path(sys.executable).with_name("pandary-mcp")
    assert entrypoint.is_file()

    async def check() -> None:
        params = StdioServerParameters(
            command=str(entrypoint),
            env={"PANDARY_MCP_API_URL": "http://localhost:8000", "PANDARY_MCP_TOKEN": "test-token"},
        )
        async with Client(params, mode=mode) as client:
            assert client.protocol_version == version
            assert "passive_media_get" in {tool.name for tool in (await client.list_tools()).tools}

    asyncio.run(check())


def test_server_lifespan_closes_owned_http_client(monkeypatch: pytest.MonkeyPatch) -> None:
    created: list[httpx.AsyncClient] = []
    original_client = httpx.AsyncClient

    def make_client(*args, **kwargs) -> httpx.AsyncClient:
        client = original_client(*args, **kwargs)
        created.append(client)
        return client

    monkeypatch.setattr("pandary.mcp_server.httpx.AsyncClient", make_client)

    async def check() -> None:
        async with Client(create_server("http://localhost", "test-token")) as client:
            await client.list_tools()

    asyncio.run(check())
    assert len(created) == 1
    assert created[0].is_closed


@pytest.mark.parametrize("retry_succeeds", [True, False])
def test_credential_store_refreshes_once_and_retries_with_rotated_token(
    monkeypatch: pytest.MonkeyPatch,
    retry_succeeds: bool,
) -> None:
    seen_tokens: list[str] = []
    stores: list[object] = []

    class FakeStore:
        access_token = "old-token"
        refresh_count = 0
        closed = False

        def __init__(self, path: Path, *, api_url: str) -> None:
            assert path == Path("/tmp/test-pandary-mcp-credentials")
            assert api_url == "https://pandary.example/api/v1"
            stores.append(self)

        async def refresh(self, client: httpx.AsyncClient, *, rejected_access_token: str) -> bool:
            assert rejected_access_token == "old-token"
            self.refresh_count += 1
            self.access_token = "new-token"
            return True

        def close(self) -> None:
            self.closed = True

    def handler(request: httpx.Request) -> httpx.Response:
        bearer = request.headers["Authorization"]
        seen_tokens.append(bearer)
        if bearer == "Bearer old-token" or not retry_succeeds:
            return httpx.Response(401)
        return httpx.Response(200, json={"id": NODE_ID})

    monkeypatch.setattr("pandary.mcp_server.CredentialStore", FakeStore)
    monkeypatch.setenv("PANDARY_MCP_CREDENTIALS", "/tmp/test-pandary-mcp-credentials")
    monkeypatch.delenv("PANDARY_MCP_TOKEN", raising=False)

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(create_server("https://pandary.example", http_client=http)) as client,
        ):
            result = await client.call_tool("node_get", {"node_id": NODE_ID})
            assert result.is_error is not retry_succeeds
            if retry_succeeds:
                assert result.structured_content["id"] == NODE_ID

    asyncio.run(check())
    assert seen_tokens == ["Bearer old-token", "Bearer new-token"]
    assert stores[0].refresh_count == 1
    assert stores[0].closed


def test_redirect_and_http_error_do_not_expose_auth_or_server_detail() -> None:
    secret = "secret-session-token"

    async def check(response: httpx.Response) -> str:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(lambda _: response)) as http,
            Client(create_server("https://pandary.example", secret, http_client=http)) as client,
        ):
            result = await client.call_tool("node_get", {"node_id": NODE_ID})
            assert result.is_error
            return str(result.content)

    redirect = asyncio.run(
        check(httpx.Response(302, headers={"Location": "https://evil.example/secret"}))
    )
    failure = asyncio.run(check(httpx.Response(401, json={"detail": secret})))
    for rendered in [redirect, failure]:
        assert secret not in rendered
        assert "evil.example" not in rendered
    assert "HTTP 401" in failure


@pytest.mark.parametrize(
    "url",
    [
        "http://pandary.example",
        "https://user:password@pandary.example",
        "https://pandary.example/api/v1?token=x",
        "https://pandary.example/#fragment",
        "file:///tmp/api",
        "https://pandary.example/other",
    ],
)
def test_api_url_rejects_unsafe_values(url: str) -> None:
    with pytest.raises(AdapterError):
        create_server(url, "test-token")


@pytest.mark.parametrize("mime,kind", [("image/png", "image"), ("audio/wav", "audio")])
def test_media_content_block_is_bounded_and_credential_free(mime: str, kind: str) -> None:
    async def check() -> None:
        async with (
            httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda _: httpx.Response(200, content=b"binary", headers={"Content-Type": mime})
                )
            ) as http,
            Client(
                create_server("http://127.0.0.1:8000", "test-token", http_client=http)
            ) as client,
        ):
            result = await client.call_tool("media_get", {"media_id": str(UUID(NODE_ID))})
            assert not result.is_error
            assert result.content[0].type == kind
            assert result.content[0].mime_type == mime

    asyncio.run(check())


def test_media_over_limit_returns_bounded_error() -> None:
    async def check() -> None:
        async with (
            httpx.AsyncClient(
                transport=httpx.MockTransport(
                    lambda _: httpx.Response(200, content=b"x" * (10 * 1024 * 1024 + 1))
                )
            ) as http,
            Client(create_server("http://localhost", "test-token", http_client=http)) as client,
        ):
            result = await client.call_tool("media_get", {"media_id": NODE_ID})
            assert result.is_error
            assert "exceeds size limit" in str(result.content)

    asyncio.run(check())


def test_integration_401_is_actionable_without_refresh_or_poison(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    token = "pdy_it_" + "a" * 43
    path = tmp_path / "integration.json"
    credential = {
        "id": NODE_ID,
        "name": "MCP client",
        "scopes": ["catalogue:read"],
        "workspace_id": RUN_ID,
        "workspace_slug": "example-workspace",
        "created_at": "2026-10-01T00:00:00Z",
        "last_used_at": None,
        "expires_at": "2030-10-01T00:00:00Z",
        "revoked_at": None,
    }
    with CredentialProvisioner(path, "https://pandary.example") as writer:
        writer.save_integration(token, credential)
    monkeypatch.setenv("PANDARY_MCP_CREDENTIALS", str(path))
    monkeypatch.delenv("PANDARY_MCP_TOKEN", raising=False)
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        assert request.url.path != "/api/v1/auth/refresh"
        return httpx.Response(401, json={"detail": token})

    async def check() -> str:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(create_server("https://pandary.example", http_client=http)) as client,
        ):
            result = await client.call_tool("node_get", {"node_id": NODE_ID})
            assert result.is_error
            return str(result.content)

    rendered = asyncio.run(check())
    assert len(seen) == 1
    assert "Integration token expired or revoked; run pandary-mcp-login again" in rendered
    assert token not in rendered
    with CredentialStore(path, "https://pandary.example") as reopened:
        assert reopened.access_token == token


@pytest.mark.parametrize(
    "mime,kind", [("image/png", "image"), ("audio/wav", "audio"), ("application/pdf", "resource")]
)
def test_passive_packet_strips_base64_and_exposes_native_media(mime: str, kind: str) -> None:
    encoded = base64.b64encode(b"image bytes").decode("ascii")
    packet = {
        "schema": "pandary.passive-work.v1",
        "response_schema": {"type": "object"},
        "media_manifest": [{"index": 1, "ref": "attachment_1", "byte_size": 11}],
        "media": [{"mime_type": mime, "data": encoded}],
    }
    item = {"id": NODE_ID, "packet": packet}

    def handler(request: httpx.Request) -> httpx.Response:
        if request.url.path.endswith("/claim"):
            return httpx.Response(200, json={"item": item, "claim_token": CLAIM_TOKEN})
        if request.url.path.endswith("/media/1"):
            return httpx.Response(200, content=b"image bytes", headers={"Content-Type": mime})
        return httpx.Response(200, json=item)

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(create_server("http://localhost", "test-token", http_client=http)) as client,
        ):
            for name, arguments in [
                ("passive_work_get", {"work_id": NODE_ID}),
                ("passive_work_claim", {"client_id": "mcp"}),
            ]:
                result = await client.call_tool(name, arguments)
                assert not result.is_error
                assert encoded not in str(result.structured_content)
                assert "response_schema" in str(result.structured_content)
                assert "media_manifest" in str(result.structured_content)
                assert "passive_media_get" in str(result.structured_content)
            media = await client.call_tool("passive_media_get", {"item_id": NODE_ID, "index": 1})
            assert not media.is_error
            assert media.content[0].type == kind
            if kind == "resource":
                assert media.content[0].resource.mime_type == mime
            else:
                assert media.content[0].mime_type == mime

    asyncio.run(check())


def test_streamed_json_stops_at_size_cap_without_content_length() -> None:
    class CountingStream(httpx.AsyncByteStream):
        chunks_read = 0

        async def __aiter__(self):
            for _ in range(600):
                self.chunks_read += 1
                yield b"x" * 65536

    stream = CountingStream()

    async def check() -> None:
        async with (
            httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _: httpx.Response(200, stream=stream))
            ) as http,
            Client(create_server("http://localhost", "test-token", http_client=http)) as client,
        ):
            result = await client.call_tool("node_get", {"node_id": NODE_ID})
            assert result.is_error
            assert "exceeds size limit" in str(result.content)

    asyncio.run(check())
    assert stream.chunks_read == 513


def test_passive_claim_accepts_packet_above_regular_media_limit() -> None:
    encoded = base64.b64encode(b"x" * (8 * 1024 * 1024)).decode("ascii")
    item = {
        "id": NODE_ID,
        "packet": {
            "response_schema": {"type": "object"},
            "media_manifest": [{"index": 1, "byte_size": 8 * 1024 * 1024}],
            "media": [{"mime_type": "image/png", "data": encoded}],
        },
    }

    async def check() -> None:
        async with (
            httpx.AsyncClient(
                transport=httpx.MockTransport(lambda _: httpx.Response(200, json={"item": item}))
            ) as http,
            Client(create_server("http://localhost", "test-token", http_client=http)) as client,
        ):
            result = await client.call_tool("passive_work_claim", {"client_id": "mcp"})
            assert not result.is_error
            assert encoded not in str(result.structured_content)

    asyncio.run(check())


def _command_receipt() -> dict[str, object]:
    return {
        "operation_id": OPERATION_ID,
        "dry_run": False,
        "applied": True,
        "results": [
            {
                "index": 0,
                "op": "create",
                "node_id": NODE_ID,
                "ref": "pets",
                "changed": True,
                "summary": "Created 'Pet box'",
                "code": "box_1",
                "previous_code": None,
            },
            {
                "index": 1,
                "op": "move",
                "node_id": RUN_ID,
                "ref": None,
                "changed": False,
                "summary": "No change: already in 'Pet box'",
                "code": None,
                "previous_code": None,
            },
        ],
        "nodes": [
            {
                "id": NODE_ID,
                "title": "Pet box",
                "kind_key": "box",
                "parent_id": RUN_ID,
                "version": 2,
                "code": "box_1",
                "is_container": True,
                "record_state": "active",
                "archived": False,
                "deleted": False,
            },
            {
                "id": RUN_ID,
                "title": None,
                "kind_key": "item",
                "parent_id": None,
                "version": 5,
                "code": None,
                "is_container": False,
                "record_state": "active",
                "archived": False,
                "deleted": False,
            },
        ],
    }


def test_catalogue_edit_sends_set_fields_only_with_one_idempotency_key() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=_command_receipt())

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-token", http_client=http)
            ) as client,
        ):
            result = await client.call_tool(
                "catalogue_edit",
                {
                    "operation_id": OPERATION_ID,
                    "commands": [
                        {
                            "op": "create",
                            "ref": "pets",
                            "name": "Pet box",
                            "kind": "box",
                            "parent": NODE_ID,
                            "code": "auto",
                        },
                        {"op": "move", "node": "code:12", "to": None},
                        {"op": "describe", "node": NODE_ID, "description": None},
                        {"op": "set_container", "node": NODE_ID, "value": True},
                    ],
                },
            )
            assert not result.is_error
            assert result.structured_content == {
                "operation_id": OPERATION_ID,
                "dry_run": False,
                "applied": True,
                "results": [
                    {
                        "index": 0,
                        "op": "create",
                        "node_id": NODE_ID,
                        "ref": "pets",
                        "changed": True,
                        "summary": "Created 'Pet box'",
                        "code": "box_1",
                    },
                    {
                        "index": 1,
                        "op": "move",
                        "node_id": RUN_ID,
                        "changed": False,
                        "summary": "No change: already in 'Pet box'",
                    },
                ],
                "nodes": [
                    {
                        "id": NODE_ID,
                        "title": "Pet box",
                        "code": "box_1",
                        "parent_id": RUN_ID,
                        "version": 2,
                        "is_container": True,
                        "kind_key": "box",
                    },
                    {
                        "id": RUN_ID,
                        "version": 5,
                        "is_container": False,
                        "kind_key": "item",
                    },
                ],
            }

    asyncio.run(check())
    assert len(seen) == 1
    request = seen[0]
    assert request.method == "POST"
    assert request.url.path == "/api/v1/catalogue/commands"
    assert request.headers["Idempotency-Key"] == OPERATION_ID
    body = json.loads(request.content)
    assert body["operation_id"] == OPERATION_ID
    assert body["dry_run"] is False
    assert body["commands"] == [
        {
            "op": "create",
            "ref": "pets",
            "name": "Pet box",
            "kind": "box",
            "parent": NODE_ID,
            "code": "auto",
        },
        {"op": "move", "node": "code:12", "to": None},
        {"op": "describe", "node": NODE_ID, "description": None},
        {"op": "set_container", "node": NODE_ID, "value": True},
    ]


def test_catalogue_edit_sends_only_if_empty_and_projects_confirmation_flags() -> None:
    receipt = {
        "operation_id": OPERATION_ID,
        "dry_run": False,
        "applied": True,
        "results": [
            {
                "index": 0,
                "op": "set_property",
                "node_id": NODE_ID,
                "ref": None,
                "changed": False,
                "summary": "No change: quantity already has a confirmed value",
                "code": None,
                "previous_code": None,
                "kept_confirmed": True,
                "replaced_confirmed": False,
                "replaced_suggestion": False,
            }
        ],
        "nodes": [
            {
                "id": NODE_ID,
                "title": "Pet box",
                "kind_key": "item",
                "parent_id": None,
                "version": 1,
                "previous_version": 1,
                "code": None,
                "is_container": False,
                "record_state": "ready",
                "archived": False,
                "deleted": False,
            }
        ],
    }
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=receipt)

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-token", http_client=http)
            ) as client,
        ):
            result = await client.call_tool(
                "catalogue_edit",
                {
                    "operation_id": OPERATION_ID,
                    "commands": [
                        {
                            "op": "set_property",
                            "node": NODE_ID,
                            "key": "quantity",
                            "value": 5,
                            "only_if_empty": True,
                        }
                    ],
                },
            )
            assert not result.is_error
            assert result.structured_content == {
                "operation_id": OPERATION_ID,
                "dry_run": False,
                "applied": True,
                "results": [
                    {
                        "index": 0,
                        "op": "set_property",
                        "node_id": NODE_ID,
                        "changed": False,
                        "summary": "No change: quantity already has a confirmed value",
                        "kept_confirmed": True,
                        "replaced_confirmed": False,
                        "replaced_suggestion": False,
                    }
                ],
                "nodes": [
                    {
                        "id": NODE_ID,
                        "title": "Pet box",
                        "previous_version": 1,
                        "version": 1,
                        "is_container": False,
                        "kind_key": "item",
                    }
                ],
            }

    asyncio.run(check())
    assert len(seen) == 1
    body = json.loads(seen[0].content)
    assert body["commands"] == [
        {
            "op": "set_property",
            "node": NODE_ID,
            "key": "quantity",
            "value": 5,
            "only_if_empty": True,
        }
    ]


def test_catalogue_edit_dry_run_full_detail_and_bounds() -> None:
    receipt = {**_command_receipt(), "dry_run": True, "applied": False}
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=receipt)

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-token", http_client=http)
            ) as client,
        ):
            result = await client.call_tool(
                "catalogue_edit",
                {
                    "operation_id": OPERATION_ID,
                    "dry_run": True,
                    "detail": "full",
                    "commands": [{"op": "archive", "node": NODE_ID}],
                },
            )
            assert not result.is_error
            assert result.structured_content == receipt
            for commands in ([], [{"op": "archive", "node": NODE_ID}] * 201):
                invalid = await client.call_tool(
                    "catalogue_edit",
                    {"operation_id": OPERATION_ID, "commands": commands},
                )
                assert invalid.is_error
            unknown_op = await client.call_tool(
                "catalogue_edit",
                {"operation_id": OPERATION_ID, "commands": [{"op": "explode", "node": NODE_ID}]},
            )
            assert unknown_op.is_error
            extra_field = await client.call_tool(
                "catalogue_edit",
                {
                    "operation_id": OPERATION_ID,
                    "commands": [{"op": "archive", "node": NODE_ID, "colour": "blue"}],
                },
            )
            assert extra_field.is_error

    asyncio.run(check())
    assert len(seen) == 1
    body = json.loads(seen[0].content)
    assert body["dry_run"] is True
    assert body["commands"] == [{"op": "archive", "node": NODE_ID}]


def _location_tree() -> dict[str, object]:
    item_kind = {
        "id": RUN_ID,
        "key": "item",
        "display_name": "Item",
        "suggests_children": False,
        "is_structural": False,
    }
    return {
        "roots": [NODE_ID, OPERATION_ID],
        "nodes": [
            {
                "id": NODE_ID,
                "parent_id": None,
                "name": "Electronics 1",
                "kind": {
                    "id": RUN_ID,
                    "key": "box",
                    "display_name": "Box",
                    "suggests_children": True,
                    "is_structural": False,
                },
                "code": "12",
                "record_state": "active",
                "version": 3,
                "direct_child_count": 2,
                "holds_items": True,
                "is_container": True,
            },
            {
                "id": RUN_ID,
                "parent_id": NODE_ID,
                "name": "Cables",
                "kind": item_kind,
                "code": None,
                "record_state": "active",
                "version": 1,
                "direct_child_count": 0,
                "holds_items": False,
                "is_container": False,
            },
            {
                "id": CLAIM_TOKEN,
                "parent_id": NODE_ID,
                "name": "Adapters",
                "kind": item_kind,
                "code": "ad",
                "record_state": "active",
                "version": 1,
                "direct_child_count": 0,
                "holds_items": False,
                "is_container": False,
            },
            {
                "id": OPERATION_ID,
                "parent_id": None,
                "name": "Kitchen",
                "kind": {
                    "id": RUN_ID,
                    "key": "room",
                    "display_name": "Room",
                    "suggests_children": True,
                    "is_structural": True,
                },
                "code": None,
                "record_state": "active",
                "version": 1,
                "direct_child_count": 0,
                "holds_items": False,
                "is_container": True,
            },
        ],
    }


def test_places_tree_outline_root_by_code_and_depth() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/locations/tree"):
            return httpx.Response(200, json=_location_tree())
        if request.url.path.endswith("/catalogue"):
            code = request.url.params["code"]
            results = [{"id": NODE_ID}] if code == "12" else []
            return httpx.Response(200, json={"results": results})
        raise AssertionError(request.url.path)

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-token", http_client=http)
            ) as client,
        ):
            whole = await client.call_tool("places_tree", {})
            assert not whole.is_error
            assert whole.structured_content["outline"] == (
                "Electronics 1 [box] #12 (2)\n"
                "  Cables [item]\n"
                "  Adapters [item] #ad\n"
                "Kitchen [room]"
            )
            nodes = whole.structured_content["nodes"]
            assert [node["id"] for node in nodes] == [
                NODE_ID,
                RUN_ID,
                CLAIM_TOKEN,
                OPERATION_ID,
            ]
            assert nodes[0] == {
                "id": NODE_ID,
                "parent_id": None,
                "name": "Electronics 1",
                "code": "12",
                "kind": "box",
                "is_container": True,
                "children": 2,
            }
            assert nodes[1]["code"] is None
            assert nodes[1]["children"] == 0

            subtree = await client.call_tool("places_tree", {"root": "code:12", "depth": 1})
            assert not subtree.is_error
            assert subtree.structured_content["outline"] == (
                "Electronics 1 [box] #12 (2)\n  Cables [item]\n  Adapters [item] #ad"
            )
            assert len(subtree.structured_content["nodes"]) == 3

            alone = await client.call_tool(
                "places_tree", {"root": NODE_ID, "depth": 0, "include_items": True}
            )
            assert not alone.is_error
            assert alone.structured_content["outline"] == "Electronics 1 [box] #12 (2)"
            assert len(alone.structured_content["nodes"]) == 1

            missing = await client.call_tool("places_tree", {"root": "code:missing"})
            assert missing.is_error
            assert "No record matches that code" in str(missing.content)

            absent = await client.call_tool("places_tree", {"root": PROPOSAL_ID})
            assert absent.is_error
            assert "does not contain the requested root" in str(absent.content)

            bad_depth = await client.call_tool("places_tree", {"depth": -1})
            assert bad_depth.is_error

    asyncio.run(check())
    tree_requests = [request for request in seen if request.url.path.endswith("/locations/tree")]
    assert len(tree_requests) == 4
    assert tree_requests[0].url.params["include_items"] == "false"
    assert tree_requests[2].url.params["include_items"] == "true"
    code_requests = [request for request in seen if request.url.path.endswith("/catalogue")]
    assert code_requests[0].url.params["code"] == "12"
    assert code_requests[0].url.params["limit"] == "1"


def test_vocabulary_get_sections_and_compact_shapes() -> None:
    kinds = [
        {
            "id": NODE_ID,
            "key": "box",
            "display_name": "Box",
            "suggests_children": True,
            "is_structural": False,
            "archived_at": None,
        },
        {
            "id": RUN_ID,
            "key": "item",
            "display_name": "Item",
            "suggests_children": False,
            "is_structural": False,
            "archived_at": None,
        },
    ]
    categories = [
        {
            "id": OPERATION_ID,
            "stable_key": "tools",
            "display_name": "Tools",
            "full_path": ["Home", "Tools"],
            "archived_at": None,
        },
        {
            "id": PROPOSAL_ID,
            "stable_key": "old",
            "display_name": "Old",
            "full_path": ["Old"],
            "archived_at": "2026-01-01T00:00:00Z",
        },
    ]
    collections = [
        {"id": NODE_ID, "display_name": "Favourites", "archived_at": None},
        {"id": RUN_ID, "display_name": "Old set", "archived_at": "2026-01-01T00:00:00Z"},
    ]
    settings = {"default_style": "prefixed", "auto_assign_containers": False, "version": 3}
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path.endswith("/nodes/kinds"):
            return httpx.Response(200, json=kinds)
        if path.endswith("/metadata/categories"):
            return httpx.Response(200, json=categories)
        if path.endswith("/collections"):
            return httpx.Response(200, json=collections)
        if path.endswith("/catalogue/code-settings"):
            return httpx.Response(200, json=settings)
        raise AssertionError(path)

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-token", http_client=http)
            ) as client,
        ):
            everything = await client.call_tool("vocabulary_get", {})
            assert not everything.is_error
            assert everything.structured_content == {
                "kinds": [
                    {"key": "box", "name": "Box", "container": True, "structural": False},
                    {"key": "item", "name": "Item", "container": False, "structural": False},
                ],
                "categories": [
                    {"id": OPERATION_ID, "key": "tools", "path": "Home \u203a Tools"},
                ],
                "collections": [{"id": NODE_ID, "name": "Favourites"}],
                "code_settings": {"default_style": "prefixed", "auto_assign_containers": False},
            }
            partial = await client.call_tool("vocabulary_get", {"sections": ["collections"]})
            assert not partial.is_error
            assert partial.structured_content == {
                "collections": [{"id": NODE_ID, "name": "Favourites"}]
            }
            duplicate = await client.call_tool("vocabulary_get", {"sections": ["kinds", "kinds"]})
            assert duplicate.is_error
            empty = await client.call_tool("vocabulary_get", {"sections": []})
            assert empty.is_error

    asyncio.run(check())
    assert [request.url.path for request in seen] == [
        "/api/v1/nodes/kinds",
        "/api/v1/metadata/categories",
        "/api/v1/collections",
        "/api/v1/catalogue/code-settings",
        "/api/v1/collections",
    ]
    assert seen[1].url.params["include_legacy"] == "false"


def test_catalogue_search_parameter_mapping_and_code_resolution() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path.endswith("/metadata/categories"):
            return httpx.Response(
                200,
                json=[
                    {
                        "id": RUN_ID,
                        "stable_key": "tools",
                        "display_name": "Tools",
                        "full_path": ["Tools"],
                        "archived_at": None,
                    }
                ],
            )
        if path.endswith("/catalogue"):
            if request.url.params.get("limit") == "1":
                results = [{"id": NODE_ID}] if request.url.params.get("code") == "12" else []
                return httpx.Response(200, json={"results": results})
            return httpx.Response(200, json={"results": [], "limit": 50, "offset": 0})
        raise AssertionError(path)

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-token", http_client=http)
            ) as client,
        ):
            filtered = await client.call_tool(
                "catalogue_search",
                {
                    "q": "cable",
                    "within": "code:12",
                    "kind": "box",
                    "category": "tools",
                    "collection": CLAIM_TOKEN,
                    "tag": "blue",
                    "state": "active",
                    "scope": "places",
                    "loose_only": True,
                    "include_archived": True,
                    "code": "12",
                    "uncategorised": True,
                    "category_state": "suggested",
                    "search_mode": "hybrid",
                },
            )
            assert not filtered.is_error
            minimal = await client.call_tool("catalogue_search", {"q": "x"})
            assert not minimal.is_error
            by_uuid = await client.call_tool(
                "catalogue_search", {"category": OPERATION_ID, "collection": CLAIM_TOKEN}
            )
            assert not by_uuid.is_error
            unknown = await client.call_tool("catalogue_search", {"category": "nope"})
            assert unknown.is_error
            assert "No active category has that stable key" in str(unknown.content)
            bad_within = await client.call_tool("catalogue_search", {"within": "shelf 1"})
            assert bad_within.is_error

    asyncio.run(check())
    params = seen[-4].url.params
    assert params["q"] == "cable"
    assert params["location_id"] == NODE_ID
    assert params["kind"] == "box"
    assert params["category_id"] == RUN_ID
    assert params["collection_id"] == CLAIM_TOKEN
    assert params["tag"] == "blue"
    assert params["state"] == "active"
    assert params["scope"] == "places"
    assert params["loose_only"] == "true"
    assert params["include_archived"] == "true"
    assert params["code"] == "12"
    assert params["uncategorised"] == "true"
    assert params["category_state"] == "suggested"
    assert params["search_mode"] == "hybrid"
    assert params["limit"] == "50"
    minimal = seen[-3].url.params
    assert minimal["q"] == "x"
    for absent in (
        "location_id",
        "kind",
        "category_id",
        "collection_id",
        "tag",
        "state",
        "scope",
        "loose_only",
        "include_archived",
        "code",
        "uncategorised",
        "category_state",
        "search_mode",
    ):
        assert absent not in minimal
    assert seen[-2].url.params["category_id"] == OPERATION_ID


def _split_node_detail(node_id: str, *, version: int, name: str) -> dict[str, object]:
    return {
        "id": node_id,
        "display_title": name,
        "provisional_name": name,
        "version": version,
        "record_state": "ready",
        "archived_at": None,
    }


def test_catalogue_split_maps_parts_and_replays_one_operation() -> None:
    seen: list[httpx.Request] = []
    lineage = {
        "event_id": CLAIM_TOKEN,
        "operation_id": OPERATION_ID,
        "event_type": "split",
        "source_node_ids": [NODE_ID],
        "result_node_ids": [RUN_ID, OPERATION_ID],
        "target_node_id": None,
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if request.method == "POST":
            return httpx.Response(200, json=lineage)
        if path.endswith(f"/nodes/{NODE_ID}"):
            return httpx.Response(
                200,
                json={
                    "id": NODE_ID,
                    "record_state": "archived",
                    "archived_at": "2026-12-20T00:00:00Z",
                },
            )
        if path.endswith(f"/nodes/{RUN_ID}"):
            return httpx.Response(
                200, json=_split_node_detail(RUN_ID, version=1, name="Amber glasses")
            )
        if path.endswith(f"/nodes/{OPERATION_ID}"):
            return httpx.Response(
                200, json=_split_node_detail(OPERATION_ID, version=2, name="Wrench")
            )
        raise AssertionError(f"Unexpected API path: {path}")

    arguments = {
        "node": NODE_ID,
        "expected_version": 7,
        "proposal_id": PROPOSAL_ID,
        "inherit_source_facts": True,
        "note": "Confirmed two groups",
        "operation_id": OPERATION_ID,
        "parts": [
            {
                "name": "Amber glasses",
                "kind": "item",
                "description": "Three amber glasses",
                "quantity": 3,
                "cover_media_id": RUN_ID,
                "media_ids": [RUN_ID, CLAIM_TOKEN],
                "proposal_position": 0,
            },
            {"proposal_position": 1},
        ],
    }

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-token", http_client=http)
            ) as client,
        ):
            first = await client.call_tool("catalogue_split", arguments)
            replay = await client.call_tool("catalogue_split", arguments)
            assert not first.is_error
            assert (
                first.structured_content
                == replay.structured_content
                == {
                    "event_id": CLAIM_TOKEN,
                    "source": {"id": NODE_ID, "archived": True},
                    "results": [
                        {"id": RUN_ID, "name": "Amber glasses", "version": 1},
                        {"id": OPERATION_ID, "name": "Wrench", "version": 2},
                    ],
                }
            )
            fresh = await client.call_tool(
                "catalogue_split",
                {key: value for key, value in arguments.items() if key != "operation_id"},
            )
            assert not fresh.is_error
            too_few = await client.call_tool(
                "catalogue_split",
                {**arguments, "parts": [{"name": "Only one"}]},
            )
            assert too_few.is_error

    asyncio.run(check())
    split_requests = [request for request in seen if request.method == "POST"]
    assert len(split_requests) == 3
    first_body = json.loads(split_requests[0].content)
    assert split_requests[0].url.path == f"/api/v1/nodes/{NODE_ID}/split"
    assert split_requests[0].headers["Idempotency-Key"] == OPERATION_ID
    assert json.loads(split_requests[1].content) == first_body
    assert first_body["operation_id"] == OPERATION_ID
    assert first_body["expected_version"] == 7
    assert first_body["proposal_id"] == PROPOSAL_ID
    assert first_body["inherit_source_facts"] is True
    assert first_body["note"] == "Confirmed two groups"
    assert first_body["parts"][0] == {
        "id": first_body["parts"][0]["id"],
        "provisional_name": "Amber glasses",
        "kind_key": "item",
        "description": "Three amber glasses",
        "quantity": 3,
        "representative_media_id": RUN_ID,
        "media_asset_ids": [RUN_ID, CLAIM_TOKEN],
        "proposal_position": 0,
    }
    assert first_body["parts"][1] == {
        "id": first_body["parts"][1]["id"],
        "proposal_position": 1,
    }
    assert first_body["parts"][0]["id"] != first_body["parts"][1]["id"]
    fresh_key = split_requests[2].headers["Idempotency-Key"]
    assert fresh_key != OPERATION_ID
    assert str(UUID(fresh_key)) == fresh_key


def test_review_decide_points_decomposition_acceptance_to_catalogue_split() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json=node_detail_response())

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-token", http_client=http)
            ) as client,
        ):
            refused = await client.call_tool(
                "review_decide",
                {
                    "proposal_id": PROPOSAL_ID,
                    "subject_type": "decomposition",
                    "decision": "accept",
                    "operation_id": OPERATION_ID,
                },
            )
            assert refused.is_error
            assert "catalogue_split" in str(refused.content)
            assert "proposal_position" in str(refused.content)
            rejected = await client.call_tool(
                "review_decide",
                {
                    "proposal_id": PROPOSAL_ID,
                    "subject_type": "decomposition",
                    "decision": "reject",
                    "operation_id": OPERATION_ID,
                },
            )
            assert not rejected.is_error

    asyncio.run(check())
    assert len(seen) == 1
    assert seen[0].url.path == f"/api/v1/review/{PROPOSAL_ID}/decide"


@pytest.mark.parametrize("variant", ["thumbnail", "preview"])
def test_media_get_forwards_small_image_variants(variant: str) -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, content=b"small", headers={"Content-Type": "image/webp"})

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("http://localhost:8000", "test-token", http_client=http)
            ) as client,
        ):
            result = await client.call_tool("media_get", {"media_id": NODE_ID, "variant": variant})
            assert not result.is_error
            assert result.content[0].type == "image"
            assert result.content[0].mime_type == "image/webp"

    asyncio.run(check())
    assert seen[0].url.path == f"/api/v1/media/assets/{NODE_ID}"
    assert seen[0].url.params["variant"] == variant


def test_media_thumbnails_follow_node_photo_order_and_isolate_failures() -> None:
    seen: list[httpx.Request] = []
    first_media = "00000000-0000-7000-8000-000000000011"
    second_media = "00000000-0000-7000-8000-000000000012"
    third_media = "00000000-0000-7000-8000-000000000013"
    first_observation = "00000000-0000-7000-8000-000000000021"
    second_observation = "00000000-0000-7000-8000-000000000022"
    node = {
        "id": NODE_ID,
        "observations": [
            {
                "id": first_observation,
                "media": [
                    {"id": first_media, "mime_type": "image/jpeg"},
                    {"id": second_media, "mime_type": "audio/mpeg"},
                ],
            },
            {
                "id": second_observation,
                "media": [{"id": third_media, "mime_type": "image/png"}],
            },
        ],
        "photo_order": [third_media, first_media],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        path = request.url.path
        if path.endswith(f"/nodes/{NODE_ID}"):
            return httpx.Response(200, json=node)
        if path.endswith(first_media):
            return httpx.Response(200, content=b"jpeg", headers={"Content-Type": "image/jpeg"})
        if path.endswith(third_media):
            return httpx.Response(404, json={"detail": "Media not found"})
        raise AssertionError(f"Unexpected API path: {path}")

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-token", http_client=http)
            ) as client,
        ):
            by_node = await client.call_tool("media_thumbnails", {"node": NODE_ID})
            assert not by_node.is_error
            texts = [block.text for block in by_node.content if block.type == "text"]
            assert texts[0].startswith(
                f"media_id={third_media} observation_id={second_observation} failed:"
            )
            assert texts[1] == f"media_id={first_media} observation_id={first_observation}"
            assert by_node.content[2].type == "image"
            assert by_node.content[2].mime_type == "image/jpeg"

            by_ids = await client.call_tool(
                "media_thumbnails", {"media_ids": [first_media, first_media]}
            )
            assert by_ids.is_error
            both = await client.call_tool(
                "media_thumbnails", {"media_ids": [first_media], "node": NODE_ID}
            )
            assert both.is_error
            neither = await client.call_tool("media_thumbnails", {})
            assert neither.is_error
            too_many = await client.call_tool(
                "media_thumbnails",
                {"media_ids": [f"00000000-0000-7000-8000-{index:012d}" for index in range(25)]},
            )
            assert too_many.is_error

    asyncio.run(check())
    media_reads = [request for request in seen if "/media/assets/" in request.url.path]
    assert [request.url.path.rsplit("/", 1)[-1] for request in media_reads] == [
        third_media,
        first_media,
    ]
    assert all(request.url.params["variant"] == "thumbnail" for request in media_reads)


def test_catalogue_search_forwards_semantic_sources_and_property_filters() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"results": [], "limit": 50, "offset": 0})

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-token", http_client=http)
            ) as client,
        ):
            result = await client.call_tool(
                "catalogue_search",
                {
                    "q": "red cable",
                    "search_mode": "semantic",
                    "semantic_sources": ["image"],
                    "property_filters": [
                        {"key": "colour", "operator": "eq", "value": "red"},
                        {"key": "height", "operator": "gte", "value": 10, "unit": "cm"},
                    ],
                },
            )
            assert not result.is_error
            duplicate = await client.call_tool(
                "catalogue_search", {"semantic_sources": ["image", "image"]}
            )
            assert duplicate.is_error
            empty = await client.call_tool("catalogue_search", {"semantic_sources": []})
            assert empty.is_error
            too_many = await client.call_tool(
                "catalogue_search",
                {
                    "property_filters": [
                        {"key": f"k{index}", "operator": "eq", "value": index}
                        for index in range(13)
                    ]
                },
            )
            assert too_many.is_error

    asyncio.run(check())
    params = seen[0].url.params
    assert params.get_list("semantic_sources") == ["image"]
    assert params["property_filters"] == (
        '[{"key":"colour","operator":"eq","value":"red"},'
        '{"key":"height","operator":"gte","value":10,"unit":"cm"}]'
    )
    assert params["search_mode"] == "semantic"


def test_catalogue_similar_photos_posts_the_stored_thumbnail() -> None:
    seen: list[httpx.Request] = []
    image_bytes = b"thumbnail-webp"

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.startswith("/api/v1/media/assets/"):
            return httpx.Response(200, content=image_bytes, headers={"Content-Type": "image/webp"})
        return httpx.Response(
            200,
            json={
                "requested_mode": "image",
                "applied_mode": "image",
                "semantic_state": "ready",
                "results": [],
                "limit": 5,
                "offset": 0,
            },
        )

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-token", http_client=http)
            ) as client,
        ):
            result = await client.call_tool(
                "catalogue_similar_photos",
                {
                    "media_id": NODE_ID,
                    "limit": 5,
                    "within": RUN_ID,
                    "kind": "item",
                    "scope": "items",
                    "include_archived": True,
                },
            )
            assert not result.is_error
            assert result.structured_content == {
                "requested_mode": "image",
                "applied_mode": "image",
                "semantic_state": "ready",
                "limit": 5,
                "offset": 0,
                "results": [],
            }

    asyncio.run(check())
    assert seen[0].url.path == f"/api/v1/media/assets/{NODE_ID}"
    assert seen[0].url.params["variant"] == "thumbnail"
    assert seen[1].method == "POST"
    assert seen[1].url.path == "/api/v1/catalogue/image-search"
    assert json.loads(seen[1].content) == {
        "media_type": "image/webp",
        "base64_data": base64.b64encode(image_bytes).decode(),
        "limit": 5,
        "include_archived": True,
        "location_id": RUN_ID,
        "kind": "item",
        "scope": "items",
    }


def test_agents_can_send_every_catalogue_command() -> None:
    offered = set(get_args(MCPCatalogueCommand.model_fields["op"].annotation))
    commands = get_args(get_args(Command)[0])
    assert offered == {
        operation
        for command in commands
        for operation in get_args(command.model_fields["op"].annotation)
    }
    # For a form that was open while somebody changed the property itself.
    left_out = {"expected_definition_revision"}
    for command in commands:
        missing = set(command.model_fields) - set(MCPCatalogueCommand.model_fields)
        assert missing <= left_out, command


def test_a_plan_for_a_request_reaches_the_server_as_it_expects_it() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"id": OPERATION_ID, "state": "ready"})

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(
                create_server("https://pandary.example", "test-token", http_client=http)
            ) as client,
        ):
            result = await client.call_tool(
                "request_propose",
                {
                    "request_id": OPERATION_ID,
                    "expected_version": 3,
                    "summary": "Your sensor, made of two boards.",
                    "place": "code:3",
                    "parts": [
                        {"said": "ESP32", "node": NODE_ID},
                        {"said": "sensor", "node": NODE_ID, "sure": False, "others": ["code:4"]},
                    ],
                    "commands": [{"op": "move", "node": "code:12", "to": None}],
                },
            )
            assert not result.is_error

    asyncio.run(check())
    assert seen[0].url.path == f"/api/v1/requests/{OPERATION_ID}/plan"
    plan = RequestPlan.model_validate_json(seen[0].content)
    assert (plan.expected_version, plan.name, plan.place) == (3, None, "code:3")
    assert [(part.sure, part.count, part.others) for part in plan.parts] == [
        (True, 1, []),
        (False, 1, ["code:4"]),
    ]
    assert [command.op for command in plan.commands] == ["move"]
