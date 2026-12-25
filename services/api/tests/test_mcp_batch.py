"""Real MCP SDK acceptance of grouped frozen contracts and bounded API errors."""

import asyncio
import json
import uuid
from copy import deepcopy

import httpx
from mcp.client import Client

from pandary.mcp_errors import safe_api_error
from pandary.mcp_passive_views import compact_batch_claim, grouped_batch_review
from pandary.mcp_server import create_server


def _batch() -> dict:
    packet = {
        "schema": "pandary.passive-work.v1",
        "instruction": "Only evidence-backed optional fields. " * 60,
        "response_schema": {"type": "object", "properties": {"title": {"type": "string"}}},
        "attribute_definitions": [
            {
                "id": str(uuid.uuid4()),
                "key": "quantity",
                "revision": 1,
                "value_type": "number",
                "value_schema": {"integer": True},
            }
        ],
        "evidence_text": (
            "Spoken note: one object\nAttachment manifest (provider media order; "
            "item evidence may use image entries only): []"
        ),
        "media_manifest": [
            {
                "index": 1,
                "sha256": "a" * 64,
                "media_asset_id": str(uuid.uuid4()),
                "mime_type": "image/webp",
                "byte_size": 10,
            }
        ],
        "media": [{"index": 1, "mime_type": "image/webp", "tool": "passive_media_get"}],
    }
    return {
        "operation_id": str(uuid.uuid4()),
        "items": [
            {
                "item": {
                    "id": str(uuid.uuid4()),
                    "run_id": str(uuid.uuid4()),
                    "stage_run_id": str(uuid.uuid4()),
                    "packet": deepcopy(packet),
                },
                "claim_token": str(uuid.uuid4()),
            }
            for _ in range(4)
        ],
    }


def test_frozen_contracts_deduplicate_without_losing_identity_or_revision() -> None:
    batch = _batch()
    before = deepcopy(batch)
    compact = compact_batch_claim(batch)
    assert batch == before
    assert len(compact["contracts"]) == 1 and len(compact["items"]) == 4
    assert len(json.dumps(compact)) < len(json.dumps(batch)) * 0.65
    assert compact["items"][0]["media"][0]["media_asset_id"]
    assert "Attachment manifest" not in compact["items"][0]["evidence_text"]
    batch["items"][0]["item"]["packet"]["attribute_definitions"][0]["revision"] = 2
    assert len(compact_batch_claim(batch)["contracts"]) == 2


def test_sdk_batch_routes_and_one_webp_attachment() -> None:
    batch = _batch()
    first = batch["items"][0]
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path.endswith("/batch/claim"):
            return httpx.Response(200, json=batch)
        if request.url.path.endswith("/batch/submit"):
            return httpx.Response(
                200, json={"items": [{"item_id": first["item"]["id"], "status": "submitted"}]}
            )
        if request.url.path.endswith("/batch/status"):
            return httpx.Response(
                200,
                json={
                    "items": [
                        {
                            "item_id": first["item"]["id"],
                            "node_id": first["item"]["id"],
                            "state": "consumed",
                        }
                    ]
                },
            )
        if request.url.path.endswith("/review"):
            return httpx.Response(200, json={"proposals": [], "affected_record_count": 0})
        if "/media/" in request.url.path:
            return httpx.Response(
                200, content=b"frozen webp bytes", headers={"Content-Type": "image/webp"}
            )
        raise AssertionError(request.url.path)

    async def check() -> None:
        async with (
            httpx.AsyncClient(transport=httpx.MockTransport(handler)) as http,
            Client(create_server("http://localhost", "test-token", http_client=http)) as client,
        ):
            claimed = await client.call_tool(
                "passive_work_claim_batch",
                {"client_id": "test", "operation_id": batch["operation_id"]},
            )
            assert not claimed.is_error and len(claimed.structured_content["contracts"]) == 1
            submitted = await client.call_tool(
                "passive_work_submit_batch",
                {
                    "items": [
                        {
                            "item_id": first["item"]["id"],
                            "claim_token": first["claim_token"],
                            "result": {"title": "Object"},
                        }
                    ]
                },
            )
            assert not submitted.is_error
            checked = await client.call_tool(
                "passive_work_status_batch", {"item_ids": [first["item"]["id"]]}
            )
            assert not checked.is_error and checked.structured_content["review"]["proposals"] == []
            media = await client.call_tool(
                "passive_media_get", {"item_id": first["item"]["id"], "index": 1}
            )
            assert not media.is_error and media.content[0].mime_type == "image/webp"

    asyncio.run(check())
    assert len(seen) == 5 and seen[-1].url.path.endswith("/media/1")
    assert seen[3].url.params.get_list("node_ids") == [first["item"]["id"]]


def test_api_errors_keep_actionable_schema_rule_without_request_secrets() -> None:
    assert "rule type" in safe_api_error(
        422, b'{"detail":"Passive result violates schema rule type at attributes"}'
    )
    assert "reconnect" in safe_api_error(401, b'{"detail":"credentials"}')
    for body in [
        b"<html>password=secret</html>",
        b'{"detail":"secret password"}',
        b'{"detail":[{"loc":["body","result"],"input":"private-secret","msg":"private-secret"}]}',
    ]:
        message = safe_api_error(422, body)
        assert "secret" not in message and "password" not in message


def test_grouped_review_retains_distinct_notes_for_the_same_record() -> None:
    response = {
        "proposals": [
            {
                "id": str(uuid.uuid4()),
                "node_id": "record",
                "node_title": "Album",
                "node_kind": "item",
                "evidence_note": note,
            }
            for note in ("Front cover", "Page 12", "Front cover")
        ]
    }
    original = deepcopy(response)
    compact = grouped_batch_review(response)
    assert response == original
    assert compact["nodes"]["record"]["evidence_notes"] == ["Front cover", "Page 12"]
    assert all("evidence_note" not in proposal for proposal in compact["proposals"])


def test_command_version_and_validation_details_are_specific_without_input() -> None:
    command = safe_api_error(
        409,
        b'{"detail":"Command 3 (move) failed: Destination is not a container; '
        b'promote it first or pass promote_destination"}',
    )
    assert "Command 3 (move) failed: Destination is not a container" in command

    conflict = safe_api_error(
        409,
        json.dumps(
            {
                "detail": {
                    "code": "version_conflict",
                    "expected_version": 3,
                    "current_version": 5,
                }
            }
        ).encode(),
    )
    assert conflict.endswith("version conflict (expected 3, current 5)")

    validation = safe_api_error(
        422,
        json.dumps(
            {
                "detail": [
                    {
                        "loc": ["body", "commands", 2, "name"],
                        "msg": "String should have at least 1 character",
                        "type": "string_too_short",
                        "input": "private-value",
                    },
                    {
                        "loc": ["body", "commands", 1, "op"],
                        "msg": "Input should be a valid string",
                        "type": "string_type",
                        "input": 7,
                    },
                ]
            }
        ).encode(),
    )
    assert validation.endswith(
        "invalid request: body.commands.2.name: String should have at least 1 character; "
        "body.commands.1.op: Input should be a valid string"
    )
    assert "private-value" not in validation

    assert "secret" not in safe_api_error(
        422,
        json.dumps(
            {
                "detail": [
                    {
                        "loc": ["body", "name"],
                        "msg": "value secret is not allowed",
                        "input": "secret",
                    }
                ]
            }
        ).encode(),
    )
    assert "token" not in safe_api_error(
        409, b'{"detail":"Command 1 (rename) failed: token expired"}'
    )
    assert "version conflict" not in safe_api_error(
        409, b'{"detail":{"code":"version_conflict","records":[]}}'
    )
