import json
import uuid
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from fastapi import HTTPException, Response
from pydantic import ValidationError

import pandary.api.node_processing as node_processing
from pandary.api.node_processing import NodeProcessRequest, _node_process_request_digest
from pandary.db.models import ProcessingRun
from pandary.domain.operations import request_digest
from pandary.processing.scheduling import (
    load_active_profile_revision as select_active_profile_revision,
)


def test_node_process_request_normalizes_context_and_accepts_optional_profile_selection() -> None:
    observation_id = uuid.uuid7()
    profile_revision_id = uuid.uuid7()
    request = NodeProcessRequest(
        idempotency_key="process-observation-1",
        observation_id=observation_id,
        context_note="  cafe\u0301 evidence  ",
        profile_revision_id=profile_revision_id,
    )

    assert request.context_note == "café evidence"
    assert request.profile_revision_id == profile_revision_id
    assert (
        NodeProcessRequest(
            idempotency_key="blank-context",
            observation_id=observation_id,
            context_note=" \t\n ",
        ).context_note
        is None
    )
    with pytest.raises(ValidationError):
        NodeProcessRequest(
            idempotency_key="unknown-profile-field",
            observation_id=observation_id,
            processing_profile_revision_id=str(uuid.uuid7()),
        )
    with pytest.raises(ValidationError):
        NodeProcessRequest(observation_id=observation_id)


def test_node_process_idempotency_digest_includes_only_an_explicit_profile_revision() -> None:
    node_id = uuid.uuid7()
    observation_id = uuid.uuid7()
    first = NodeProcessRequest(
        idempotency_key="same-key",
        observation_id=observation_id,
        context_note="  cafe\u0301 evidence  ",
    )
    equivalent = NodeProcessRequest(
        idempotency_key="same-key",
        observation_id=observation_id,
        context_note="café evidence",
    )
    changed = NodeProcessRequest(
        idempotency_key="same-key",
        observation_id=observation_id,
        context_note="different evidence",
    )
    first_profile = NodeProcessRequest(
        idempotency_key="same-key",
        observation_id=observation_id,
        context_note="café evidence",
        profile_revision_id=uuid.uuid7(),
    )
    another_profile = first_profile.model_copy(update={"profile_revision_id": uuid.uuid7()})

    assert _node_process_request_digest(node_id, first) == _node_process_request_digest(
        node_id, equivalent
    )
    assert _node_process_request_digest(node_id, first) != _node_process_request_digest(
        node_id, changed
    )
    assert _node_process_request_digest(node_id, first) == request_digest(
        json.dumps(
            {
                "node_id": str(node_id),
                "observation_id": str(observation_id),
                "context_note": "café evidence",
            },
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
    )
    assert _node_process_request_digest(node_id, first) != _node_process_request_digest(
        node_id, first_profile
    )
    assert _node_process_request_digest(node_id, first_profile) != _node_process_request_digest(
        node_id, another_profile
    )


@pytest.mark.asyncio
@pytest.mark.parametrize("record_state", ["ready", "needs_review"])
async def test_processable_review_node_requires_direct_later_user_observation(
    record_state: str,
) -> None:
    node_id = uuid.uuid7()
    workspace_id = uuid.uuid7()
    node = SimpleNamespace(
        id=node_id,
        kind_id=uuid.uuid7(),
        record_state=record_state,
        archived_at=None,
        deleted_at=None,
    )
    observation = SimpleNamespace(id=uuid.uuid7(), node_id=node_id)
    session = SimpleNamespace(scalar=AsyncMock(side_effect=[node, observation, node_id]))

    loaded_node, loaded_observation = await node_processing._load_processable_node_and_observation(
        session,
        workspace_id=workspace_id,
        node_id=node_id,
        observation_id=observation.id,
    )

    assert loaded_node is node
    assert loaded_observation is observation
    # Any kind qualifies, places included: no kind lookup precedes the evidence checks.
    assert session.scalar.await_count == 3
    direct_link_query = session.scalar.await_args_list[2].args[0]
    query_params = direct_link_query.compile().params
    assert {workspace_id, node_id, observation.id, "later", "user"}.issubset(
        set(query_params.values())
    )


@pytest.mark.asyncio
async def test_processable_review_node_rejects_origin_or_sibling_observations() -> None:
    node_id = uuid.uuid7()
    workspace_id = uuid.uuid7()
    node = SimpleNamespace(
        id=node_id,
        kind_id=uuid.uuid7(),
        record_state="ready",
        archived_at=None,
        deleted_at=None,
    )
    for observation_node_id, link_node_id in (
        (node_id, None),
        (uuid.uuid7(), node_id),
    ):
        observation = SimpleNamespace(id=uuid.uuid7(), node_id=observation_node_id)
        scalar_results: list[object] = [node, observation]
        if observation_node_id == node_id:
            scalar_results.append(link_node_id)
        session = SimpleNamespace(scalar=AsyncMock(side_effect=scalar_results))

        with pytest.raises(HTTPException) as error:
            await node_processing._load_processable_node_and_observation(
                session,
                workspace_id=workspace_id,
                node_id=node_id,
                observation_id=observation.id,
            )

        assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_processable_review_node_rejects_archived_and_deleted_nodes() -> None:
    node_id = uuid.uuid7()
    workspace_id = uuid.uuid7()
    for node_overrides in ({"archived_at": object()}, {"deleted_at": object()}):
        node = SimpleNamespace(
            **{
                "id": node_id,
                "kind_id": uuid.uuid7(),
                "record_state": "needs_review",
                "archived_at": None,
                "deleted_at": None,
                **node_overrides,
            }
        )
        session = SimpleNamespace(scalar=AsyncMock(side_effect=[node]))

        with pytest.raises(HTTPException) as error:
            await node_processing._load_processable_node_and_observation(
                session,
                workspace_id=workspace_id,
                node_id=node_id,
                observation_id=uuid.uuid7(),
            )

        assert error.value.status_code == 409


@pytest.mark.asyncio
async def test_captured_node_keeps_legacy_link_eligibility() -> None:
    node_id = uuid.uuid7()
    workspace_id = uuid.uuid7()
    node = SimpleNamespace(
        id=node_id,
        kind_id=uuid.uuid7(),
        record_state="captured",
        archived_at=None,
        deleted_at=None,
    )
    observation = SimpleNamespace(id=uuid.uuid7(), node_id=uuid.uuid7())
    session = SimpleNamespace(scalar=AsyncMock(side_effect=[node, observation, node_id]))

    loaded_node, loaded_observation = await node_processing._load_processable_node_and_observation(
        session,
        workspace_id=workspace_id,
        node_id=node_id,
        observation_id=observation.id,
    )

    assert loaded_node is node
    assert loaded_observation is observation
    assert session.scalar.await_count == 3
    legacy_link_query = session.scalar.await_args_list[2].args[0]
    assert "observation_node_links.role" not in str(legacy_link_query)
    assert "observation_node_links.source_kind" not in str(legacy_link_query)


def _process_node_rig(
    monkeypatch: pytest.MonkeyPatch,
    *,
    profile_revision: object,
    default_revision: object,
    active_runs: tuple[object, ...] = (),
) -> SimpleNamespace:
    node_id = uuid.uuid7()
    observation_id = uuid.uuid7()
    workspace_id = uuid.uuid7()
    account_id = uuid.uuid7()
    node = SimpleNamespace(id=node_id)
    observation = SimpleNamespace(id=observation_id, node_id=node_id)
    added: list[object] = []

    monkeypatch.setattr(node_processing, "_lock_node_observation", AsyncMock())
    monkeypatch.setattr(
        node_processing,
        "begin_idempotent_operation",
        AsyncMock(return_value=SimpleNamespace(replay_body=None)),
    )
    monkeypatch.setattr(node_processing, "complete_idempotent_operation", Mock())
    monkeypatch.setattr(
        node_processing,
        "_load_processable_node_and_observation",
        AsyncMock(return_value=(node, observation)),
    )
    monkeypatch.setattr(
        node_processing,
        "load_active_profile_revision",
        AsyncMock(return_value=profile_revision),
    )
    default_loader = AsyncMock(return_value=default_revision)
    monkeypatch.setattr(node_processing, "load_capture_default_revision", default_loader)
    monkeypatch.setattr(node_processing, "require_available_observation_media", AsyncMock())
    monkeypatch.setattr(node_processing, "entry_media_types", AsyncMock(return_value=[]))
    monkeypatch.setattr(node_processing, "enqueue_processing_run", Mock())

    session = SimpleNamespace(
        scalar=AsyncMock(return_value=None),
        scalars=AsyncMock(return_value=SimpleNamespace(all=lambda: list(active_runs))),
        add=Mock(side_effect=added.append),
        flush=AsyncMock(),
        commit=AsyncMock(),
    )
    return SimpleNamespace(
        node_id=node_id,
        observation_id=observation_id,
        workspace_id=workspace_id,
        principal=SimpleNamespace(
            workspace_id=workspace_id,
            account_id=account_id,
            device_id=None,
        ),
        session=session,
        added=added,
        default_loader=default_loader,
    )


@pytest.mark.asyncio
async def test_process_node_uses_explicit_profile_revision_instead_of_capture_default(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    explicit_revision = SimpleNamespace(id=uuid.uuid7(), decomposition_policy="off")
    default_revision = SimpleNamespace(id=uuid.uuid7())
    rig = _process_node_rig(
        monkeypatch,
        profile_revision=explicit_revision,
        default_revision=default_revision,
    )
    request = NodeProcessRequest(
        idempotency_key="explicit-profile",
        observation_id=rig.observation_id,
        profile_revision_id=explicit_revision.id,
    )

    view = await node_processing.process_node(
        rig.node_id, request, Response(), rig.principal, rig.session
    )

    run = next(value for value in rig.added if isinstance(value, ProcessingRun))
    assert view.profile_revision_id == explicit_revision.id
    assert run.profile_revision_id == explicit_revision.id
    assert run.input_manifest["profile_revision_id"] == str(explicit_revision.id)
    assert rig.default_loader.await_count == 0


@pytest.mark.asyncio
async def test_process_node_without_profile_revision_keeps_capture_default_behavior(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    default_revision = SimpleNamespace(id=uuid.uuid7())
    active_profile_loader = AsyncMock()
    monkeypatch.setattr(node_processing, "load_active_profile_revision", active_profile_loader)
    rig = _process_node_rig(
        monkeypatch,
        profile_revision=None,
        default_revision=default_revision,
    )
    request = NodeProcessRequest(
        idempotency_key="capture-default-profile",
        observation_id=rig.observation_id,
    )

    view = await node_processing.process_node(
        rig.node_id, request, Response(), rig.principal, rig.session
    )

    run = next(value for value in rig.added if isinstance(value, ProcessingRun))
    assert view.profile_revision_id == default_revision.id
    assert run.profile_revision_id == default_revision.id
    assert run.input_manifest == {
        "source": "node_process",
        "target_node_id": str(rig.node_id),
        "available_media_types": [],
        "retry_generation": 0,
        "context_note": None,
    }
    assert active_profile_loader.await_count == 0
    assert rig.default_loader.await_count == 1


@pytest.mark.asyncio
async def test_process_node_maps_unavailable_explicit_profile_to_422(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    profile_revision_id = uuid.uuid7()
    rig = _process_node_rig(
        monkeypatch,
        profile_revision=None,
        default_revision=SimpleNamespace(id=uuid.uuid7()),
    )

    monkeypatch.setattr(
        node_processing, "load_active_profile_revision", select_active_profile_revision
    )
    request = NodeProcessRequest(
        idempotency_key="unavailable-profile",
        observation_id=rig.observation_id,
        profile_revision_id=profile_revision_id,
    )

    with pytest.raises(HTTPException) as error:
        await node_processing.process_node(
            rig.node_id, request, Response(), rig.principal, rig.session
        )

    assert error.value.status_code == 422
    assert error.value.detail == "The selected processing profile revision is not active"
    assert rig.session.scalar.await_count == 2
    profile_query = rig.session.scalar.await_args_list[1].args[0]
    assert "workspace_id" in str(profile_query)
    assert "lifecycle_state" in str(profile_query)
    assert rig.workspace_id in profile_query.compile().params.values()
    assert profile_revision_id in profile_query.compile().params.values()
    assert "active" in profile_query.compile().params.values()
    assert rig.default_loader.await_count == 0


@pytest.mark.asyncio
async def test_process_node_conflicts_when_active_run_uses_another_explicit_profile(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    requested_revision = SimpleNamespace(id=uuid.uuid7())
    run = SimpleNamespace(
        profile_revision_id=uuid.uuid7(),
        observation_id=uuid.uuid7(),
        input_manifest={},
        state="running",
    )
    rig = _process_node_rig(
        monkeypatch,
        profile_revision=requested_revision,
        default_revision=SimpleNamespace(id=uuid.uuid7()),
        active_runs=(run,),
    )
    run.observation_id = rig.observation_id
    run.input_manifest = {
        "source": "node_process",
        "target_node_id": str(rig.node_id),
        "context_note": None,
    }
    request = NodeProcessRequest(
        idempotency_key="different-active-profile",
        observation_id=rig.observation_id,
        profile_revision_id=requested_revision.id,
    )

    with pytest.raises(HTTPException) as error:
        await node_processing.process_node(
            rig.node_id, request, Response(), rig.principal, rig.session
        )

    assert error.value.status_code == 409
    assert error.value.detail == (
        "Processing is already active for this record; the new context was not added."
    )
    assert rig.default_loader.await_count == 0


@pytest.mark.asyncio
async def test_process_node_same_idempotency_key_with_different_profile_conflicts(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    node_id = uuid.uuid7()
    observation_id = uuid.uuid7()
    workspace_id = uuid.uuid7()
    previous_request = NodeProcessRequest(
        idempotency_key="same-idempotency-key",
        observation_id=observation_id,
        profile_revision_id=uuid.uuid7(),
    )
    request = previous_request.model_copy(update={"profile_revision_id": uuid.uuid7()})
    existing_operation = SimpleNamespace(
        request_hash=_node_process_request_digest(node_id, previous_request),
        state="completed",
        response_body={"run_id": str(uuid.uuid7())},
    )
    session = SimpleNamespace(
        execute=AsyncMock(),
        scalar=AsyncMock(return_value=existing_operation),
    )
    principal = SimpleNamespace(
        workspace_id=workspace_id,
        account_id=uuid.uuid7(),
        device_id=None,
    )
    monkeypatch.setattr(node_processing, "_lock_node_observation", AsyncMock())

    with pytest.raises(HTTPException) as error:
        await node_processing.process_node(node_id, request, Response(), principal, session)

    assert error.value.status_code == 409
    assert error.value.detail == "The idempotency key was already used for a different request"
