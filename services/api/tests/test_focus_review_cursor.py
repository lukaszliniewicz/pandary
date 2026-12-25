from __future__ import annotations

import hmac
import json
import uuid
from base64 import urlsafe_b64decode, urlsafe_b64encode
from datetime import UTC, datetime
from hashlib import sha256
from typing import cast

import pytest
from fastapi import HTTPException
from pydantic import SecretStr

from pandary.api.focus_review import (
    FocusFilter,
    _cursor_key,
    _decode_cursor,
    _encode_cursor,
    _FocusCursor,
    _safe_decomposition_items,
)
from pandary.config import Settings
from pandary.main import create_app


def _settings() -> Settings:
    return Settings(environment="test", secret_key=SecretStr("focus-review-cursor-secret"))


def test_focus_review_cursor_is_signed_workspace_and_filter_bound() -> None:
    workspace_id = uuid.uuid7()
    cursor = _FocusCursor(
        workspace_id=workspace_id,
        filter="later",
        snapshot="100:200:120,130",
        fifo_at=datetime(2026, 1, 1, tzinfo=UTC),
        node_id=uuid.uuid7(),
        observation_id=uuid.uuid7(),
    )
    encoded = _encode_cursor(cursor, settings=_settings())

    assert "+" not in encoded and "/" not in encoded
    assert (
        _decode_cursor(
            encoded,
            settings=_settings(),
            workspace_id=workspace_id,
            filter="later",
        )
        == cursor
    )
    for workspace, filter, candidate in (
        (workspace_id, "later", f"{encoded}x"),
        (uuid.uuid7(), "later", encoded),
        (workspace_id, "all_editable", encoded),
    ):
        with pytest.raises(HTTPException) as error:
            _decode_cursor(
                candidate,
                settings=_settings(),
                workspace_id=workspace,
                filter=cast(FocusFilter, filter),
            )
        assert error.value.status_code == 422


def test_focus_review_cursor_rejects_signed_noncanonical_snapshot_alias() -> None:
    settings = _settings()
    workspace_id = uuid.uuid7()
    cursor = _FocusCursor(
        workspace_id=workspace_id,
        filter="later",
        snapshot="100:200:120,130",
        fifo_at=datetime(2026, 1, 1, tzinfo=UTC),
        node_id=uuid.uuid7(),
        observation_id=uuid.uuid7(),
    )
    encoded, _signature = _encode_cursor(cursor, settings=settings).split(".", maxsplit=1)
    payload = json.loads(urlsafe_b64decode(encoded + "=" * (-len(encoded) % 4)))
    payload["s"] = "100:200:130,120"
    altered = urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).rstrip(b"=")
    signature = urlsafe_b64encode(hmac.digest(_cursor_key(settings), altered, sha256)).rstrip(b"=")

    with pytest.raises(HTTPException) as error:
        _decode_cursor(
            f"{altered.decode('ascii')}.{signature.decode('ascii')}",
            settings=settings,
            workspace_id=workspace_id,
            filter="later",
        )

    assert error.value.status_code == 422


def test_focus_review_decomposition_items_fail_closed_and_filter_media() -> None:
    available_image_id = uuid.uuid7()
    foreign_image_id = uuid.uuid7()
    filtered = _safe_decomposition_items(
        [
            {
                "title": "First item",
                "media_asset_ids": [str(available_image_id), str(uuid.uuid7()), "not-a-uuid"],
                "crop": {
                    "source_media_id": str(available_image_id),
                    "rect": {"x": "0.5", "y": "0", "width": "0.5", "height": "1"},
                    "coordinate_space": "normalized_orientation_v1",
                },
                "workspace_id": "must not be projected",
            },
            {
                "title": {"value": "Second item", "confidence": 0.9},
                "media_asset_ids": [str(available_image_id)],
                "crop": {
                    "source_media_id": str(foreign_image_id),
                    "rect": {"x": "0", "y": "0", "width": "1", "height": "1"},
                    "coordinate_space": "normalized_orientation_v1",
                },
            },
        ],
        evidence_media_ids=frozenset({available_image_id}),
    )

    assert filtered == [
        {
            "title": "First item",
            "media_asset_ids": [str(available_image_id)],
            "crop": {
                "source_media_id": str(available_image_id),
                "rect": {"x": "0.5", "y": "0", "width": "0.5", "height": "1"},
                "coordinate_space": "normalized_orientation_v1",
            },
        },
        {
            "title": {"confidence": 0.9, "value": "Second item"},
            "media_asset_ids": [str(available_image_id)],
        },
    ]
    assert (
        _safe_decomposition_items(
            [{"title": "First item"}, {"not_title": "Malformed"}],
            evidence_media_ids=frozenset(),
        )
        is None
    )


def test_focus_review_decomposition_items_reject_hostile_nested_json_sizes() -> None:
    per_item_oversized = [
        {
            "title": "First item",
            "attributes": {
                f"attribute_{index}": ["x" * 512 for _ in range(20)] for index in range(20)
            },
        },
        {"title": "Second item"},
    ]
    total_oversized = [
        {
            "title": f"Item {index}",
            "attributes": {"values": ["x" * 512 for _ in range(20)]},
        }
        for index in range(50)
    ]

    assert (
        _safe_decomposition_items(
            per_item_oversized,
            evidence_media_ids=frozenset(),
        )
        is None
    )
    assert (
        _safe_decomposition_items(
            total_oversized,
            evidence_media_ids=frozenset(),
        )
        is None
    )


def test_focus_review_openapi_contract_is_member_read_only_and_cursor_paginated() -> None:
    schema = create_app().openapi()
    operation = schema["paths"]["/api/v1/review/focus"]["get"]
    parameters = {parameter["name"]: parameter for parameter in operation["parameters"]}

    assert operation["responses"]["200"]["content"]["application/json"]["schema"] == {
        "$ref": "#/components/schemas/FocusReviewInbox"
    }
    assert parameters["filter"]["schema"]["enum"] == [
        "later",
        "needs_review",
        "all_editable",
    ]
    assert parameters["limit"]["schema"]["minimum"] == 1
    assert parameters["limit"]["schema"]["maximum"] == 50
    assert parameters["cursor"]["schema"]["anyOf"] == [
        {"type": "string", "maxLength": 8192},
        {"type": "null"},
    ]
    assert operation["security"] == [{"BrowserSession": []}, {"MobileBearer": []}]
    slide_properties = schema["components"]["schemas"]["FocusReviewSlideView"]["properties"]
    assert {
        "raw_user_text_truncated",
        "node_description_truncated",
        "node_properties_truncated",
    } <= (slide_properties.keys())
    assert slide_properties["raw_user_text"]["anyOf"][0]["maxLength"] == 2_000
    assert slide_properties["node_description"]["anyOf"][0]["maxLength"] == 4_000
    assert slide_properties["media"]["maxItems"] == 4
    assert slide_properties["decomposition_proposal"] == {
        "anyOf": [
            {"$ref": "#/components/schemas/FocusReviewDecompositionProposalView"},
            {"type": "null"},
        ]
    }
    assert slide_properties["manual_split_allowed"] == {
        "type": "boolean",
        "title": "Manual Split Allowed",
    }
    assert {"decomposition_proposal", "manual_split_allowed"} <= set(
        schema["components"]["schemas"]["FocusReviewSlideView"]["required"]
    )
    decomposition_properties = schema["components"]["schemas"][
        "FocusReviewDecompositionProposalView"
    ]["properties"]
    assert set(decomposition_properties) == {
        "id",
        "evidence_observation_id",
        "items",
        "evidence_media_ids",
        "confidence",
        "source_kind",
        "created_at",
    }
    assert decomposition_properties["items"]["minItems"] == 2
    assert decomposition_properties["items"]["maxItems"] == 50
    assert decomposition_properties["evidence_media_ids"]["maxItems"] == 50
    media_schema = schema["components"]["schemas"]["FocusReviewMediaView"]
    media_properties = media_schema["properties"]
    assert media_properties["width"]["anyOf"][0] == {"minimum": 1, "type": "integer"}
    assert media_properties["height"]["anyOf"][0] == {"minimum": 1, "type": "integer"}
    assert {"width", "height"} <= set(media_schema["required"])
