import uuid
from datetime import UTC, datetime, timedelta

import pytest
from fastapi import HTTPException, status

from pandary.api.nodes import _node_processing_summary
from pandary.api.processing_runs import (
    NODE_PROCESSING_ACTIVE_STATES,
    NODE_PROCESSING_RETRY_STATES,
    _canonical_retry_idempotency_key,
    _retry_request_digest,
)
from pandary.db.models import ProcessingRun


def test_retry_idempotency_key_requires_the_canonical_uuid_wire_spelling() -> None:
    key = str(uuid.uuid7())

    assert _canonical_retry_idempotency_key(None) is None
    assert _canonical_retry_idempotency_key(key) == key

    for malformed in ("not-a-uuid", key.upper(), "{" + key + "}"):
        with pytest.raises(HTTPException) as error:
            _canonical_retry_idempotency_key(malformed)
        assert error.value.status_code == status.HTTP_422_UNPROCESSABLE_CONTENT
        assert error.value.detail == "Idempotency-Key must be a canonical UUID"


def test_retry_idempotency_digest_is_bound_to_one_processing_run() -> None:
    run_id = uuid.uuid7()

    assert _retry_request_digest(run_id) == _retry_request_digest(run_id)
    assert _retry_request_digest(run_id) != _retry_request_digest(uuid.uuid7())


def _run(*, source: str, state: str, created_at: datetime) -> ProcessingRun:
    run = ProcessingRun(
        id=uuid.uuid7(),
        workspace_id=uuid.uuid7(),
        profile_revision_id=uuid.uuid7(),
        observation_id=uuid.uuid7(),
        requested_by_account_id=uuid.uuid7(),
        idempotency_key=str(uuid.uuid7()),
        state=state,
        input_manifest={"source": source},
    )
    run.created_at = created_at
    run.updated_at = created_at + timedelta(seconds=1)
    return run


@pytest.mark.parametrize("active_state", ["running", "waiting_external"])
def test_node_processing_summary_separates_active_from_latest_and_exposes_retry(
    active_state: str,
) -> None:
    now = datetime.now(UTC)
    terminal = _run(source="ingestion", state="failed_permanent", created_at=now)
    active = _run(source="node_process", state=active_state, created_at=now + timedelta(seconds=2))

    summary = _node_processing_summary([active, terminal])

    assert {
        "pending",
        "runnable",
        "running",
        "retry_wait",
        "waiting_external",
    } == NODE_PROCESSING_ACTIVE_STATES
    assert {
        "failed_permanent",
        "partially_succeeded",
        "retry_wait",
    } == NODE_PROCESSING_RETRY_STATES
    assert summary.latest_run is not None
    assert summary.latest_run.id == active.id
    assert summary.latest_run.origin == "manual"
    assert summary.active_run is not None
    assert summary.active_run.id == active.id
    assert summary.active_run.retry_allowed is False
    assert summary.has_unrepresented_active_run is False

    newest_terminal = _run(
        source="rerun",
        state="succeeded",
        created_at=now + timedelta(seconds=4),
    )
    mixed_summary = _node_processing_summary([newest_terminal, active, terminal])
    assert mixed_summary.latest_run is not None
    assert mixed_summary.latest_run.id == newest_terminal.id
    assert mixed_summary.latest_run.origin == "manual"
    assert mixed_summary.active_run is not None
    assert mixed_summary.active_run.id == active.id

    terminal_summary = _node_processing_summary([terminal])
    assert terminal_summary.active_run is None
    assert terminal_summary.latest_run is not None
    assert terminal_summary.latest_run.source == "ingestion"
    assert terminal_summary.latest_run.origin == "automatic"
    assert terminal_summary.latest_run.retry_allowed is True
    assert terminal_summary.has_unrepresented_active_run is False


def test_node_processing_summary_surfaces_an_unrepresented_active_run() -> None:
    now = datetime.now(UTC)
    terminal = _run(source="ingestion", state="succeeded", created_at=now)

    summary = _node_processing_summary(
        [terminal],
        has_unrepresented_active_run=True,
    )

    assert summary.active_run is None
    assert summary.latest_run is not None
    assert summary.has_unrepresented_active_run is True
