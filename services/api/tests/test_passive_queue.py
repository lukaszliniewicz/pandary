from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException

from pandary.api.passive import (
    MAX_RESULT_BYTES,
    _require_active_lease,
    _result_payload_and_digest,
    _view,
)
from pandary.db.models.passive import PassiveWorkItem


def _claimed_item() -> PassiveWorkItem:
    now = datetime.now(UTC)
    return PassiveWorkItem(
        id=uuid.uuid7(),
        workspace_id=uuid.uuid7(),
        run_id=uuid.uuid7(),
        stage_run_id=uuid.uuid7(),
        packet={"response_schema": {"type": "object"}},
        state="claimed",
        claim_token=uuid.uuid7(),
        claimed_by_account_id=uuid.uuid7(),
        lease_until=now + timedelta(seconds=60),
        claim_attempts=1,
        created_at=now,
        updated_at=now,
    )


def test_result_digest_is_canonical_and_result_size_is_bounded() -> None:
    first_payload, first_digest = _result_payload_and_digest({"b": 2, "a": 1})
    second_payload, second_digest = _result_payload_and_digest({"a": 1, "b": 2})
    assert first_payload == second_payload
    assert first_digest == second_digest
    with pytest.raises(HTTPException) as exc:
        _result_payload_and_digest({"value": "x" * MAX_RESULT_BYTES})
    assert exc.value.status_code == 413


def test_active_lease_requires_matching_account_token_and_unexpired_time() -> None:
    item = _claimed_item()
    now = datetime.now(UTC)
    assert item.claim_token is not None
    assert item.claimed_by_account_id is not None
    _require_active_lease(
        item, account_id=item.claimed_by_account_id, claim_token=item.claim_token, now=now
    )
    with pytest.raises(HTTPException) as stale:
        _require_active_lease(
            item,
            account_id=item.claimed_by_account_id,
            claim_token=uuid.uuid7(),
            now=now,
        )
    assert stale.value.status_code == 409
    with pytest.raises(HTTPException) as expired:
        _require_active_lease(
            item,
            account_id=item.claimed_by_account_id,
            claim_token=item.claim_token,
            now=item.lease_until,
        )
    assert expired.value.status_code == 409


def test_read_view_omits_claim_token_and_includes_packet_only_when_requested() -> None:
    item = _claimed_item()
    listed = _view(item)
    detailed = _view(item, include_packet=True)
    assert listed.packet is None
    assert detailed.packet == item.packet
    assert "claim_token" not in listed.model_dump()
    assert "claim_token" not in detailed.model_dump()
