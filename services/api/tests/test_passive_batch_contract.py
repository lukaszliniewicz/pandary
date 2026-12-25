"""Small wire and projection contracts for passive batches."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from pandary.api.passive_batch import _thin_packet
from pandary.api.passive_models import (
    PassiveBatchClaimRequest,
    PassiveBatchStatusRequest,
    PassiveBatchSubmitRequest,
)


def test_batch_request_bounds_and_unique_ids() -> None:
    item_id = uuid.uuid7()
    token = uuid.uuid7()
    with pytest.raises(ValidationError):
        PassiveBatchClaimRequest(client_id="client", limit=9, operation_id=uuid.uuid7())
    with pytest.raises(ValidationError):
        PassiveBatchClaimRequest(client_id="client", limit=1)
    with pytest.raises(ValidationError):
        PassiveBatchStatusRequest(item_ids=[item_id, item_id])
    with pytest.raises(ValidationError):
        PassiveBatchSubmitRequest(
            items=[
                {"item_id": item_id, "claim_token": token, "result": {}},
                {"item_id": item_id, "claim_token": token, "result": {}},
            ]
        )


def test_thin_packet_keeps_frozen_contract_without_embedded_media() -> None:
    item_id = uuid.uuid7()
    packet = {
        "response_schema": {"type": "object"},
        "evidence_text": "frozen",
        "media_manifest": [
            {"ref": "attachment_1", "byte_size": 3, "sha256": "a" * 64, "mime_type": "image/png"}
        ],
        "media": [{"mime_type": "image/png", "data": "SECRETBASE64"}],
    }
    thin = _thin_packet(packet, item_id)
    assert thin["response_schema"] == packet["response_schema"]
    assert thin["evidence_text"] == "frozen"
    assert thin["media_manifest"] == packet["media_manifest"]
    assert thin["media"] == [
        {
            "index": 1,
            "mime_type": "image/png",
            "ref": "attachment_1",
            "byte_size": 3,
            "tool": "passive_media_get",
            "arguments": {"item_id": str(item_id), "index": 1},
        }
    ]
    assert "SECRETBASE64" not in str(thin)
    assert packet["media"][0]["data"] == "SECRETBASE64"
