import json
import unicodedata
import uuid

from fastapi import APIRouter, HTTPException, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator
from sqlalchemy import select, text

from pandary.db.models import (
    AuditEvent,
    Node,
    Observation,
    ObservationNodeLink,
    ProcessingRun,
)
from pandary.dependencies import CsrfPrincipal, DatabaseSession
from pandary.domain.operations import (
    begin_idempotent_operation,
    complete_idempotent_operation,
    request_digest,
)
from pandary.processing.scheduling import (
    ProcessingProfileUnavailable,
    enqueue_processing_run,
    entry_media_types,
    load_active_profile_revision,
    load_capture_default_revision,
    require_available_observation_media,
)

router = APIRouter(prefix="/nodes", tags=["node processing"])

ACTIVE_RUN_STATES = frozenset({"pending", "runnable", "running", "retry_wait", "waiting_external"})


class NodeProcessRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    idempotency_key: str = Field(min_length=1, max_length=200)
    observation_id: uuid.UUID
    context_note: str | None = Field(default=None, max_length=2_000)
    profile_revision_id: uuid.UUID | None = None

    @field_validator("context_note", mode="before")
    @classmethod
    def normalise_context_note(cls, value: object) -> str | None:
        if value is None:
            return None
        if not isinstance(value, str):
            raise ValueError("Context note must be text")
        normalised = unicodedata.normalize("NFC", value).strip()
        return normalised or None


class NodeProcessView(BaseModel):
    run_id: uuid.UUID
    state: str
    profile_revision_id: uuid.UUID
    observation_id: uuid.UUID
    reused: bool


def _node_process_request_digest(node_id: uuid.UUID, request: NodeProcessRequest) -> bytes:
    payload = {
        "node_id": str(node_id),
        "observation_id": str(request.observation_id),
        "context_note": request.context_note,
    }
    if request.profile_revision_id is not None:
        payload["profile_revision_id"] = str(request.profile_revision_id)
    return request_digest(
        json.dumps(
            payload,
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
    )


def _run_view(run: ProcessingRun, *, reused: bool) -> NodeProcessView:
    if run.observation_id is None:
        raise RuntimeError("Node processing run has no observation")
    return NodeProcessView(
        run_id=run.id,
        state=run.state,
        profile_revision_id=run.profile_revision_id,
        observation_id=run.observation_id,
        reused=reused,
    )


def _run_has_request_payload(
    run: ProcessingRun,
    *,
    node_id: uuid.UUID,
    request: NodeProcessRequest,
) -> bool:
    return (
        run.input_manifest.get("source") == "node_process"
        and run.observation_id == request.observation_id
        and run.input_manifest.get("target_node_id") == str(node_id)
        and run.input_manifest.get("context_note") == request.context_note
        and (
            request.profile_revision_id is None
            or run.profile_revision_id == request.profile_revision_id
        )
    )


def _run_targets_observation_node(
    run: ProcessingRun,
    *,
    node_id: uuid.UUID,
    observation: Observation,
) -> bool:
    configured_target = run.input_manifest.get("target_node_id")
    return configured_target == str(node_id) or (
        configured_target is None and observation.node_id == node_id
    )


async def _lock_node_observation(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    observation_id: uuid.UUID,
) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 12))"),
        {"key": f"node-process:{workspace_id}:{node_id}:{observation_id}"},
    )


async def _load_processable_node_and_observation(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    observation_id: uuid.UUID,
) -> tuple[Node, Observation]:
    node = await session.scalar(
        select(Node).where(Node.id == node_id, Node.workspace_id == workspace_id).with_for_update()
    )
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    is_reviewable = node.record_state in {"ready", "needs_review"}
    if (
        (node.record_state != "captured" and not is_reviewable)
        or node.archived_at is not None
        or node.deleted_at is not None
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only an active captured record can be processed",
        )
    # Places and containers process later evidence like any record: a photo added to a
    # room or a box shows the thing itself. The processing engine keeps an existing
    # container's name and never proposes splitting it.

    observation = await session.scalar(
        select(Observation)
        .where(Observation.id == observation_id, Observation.workspace_id == workspace_id)
        .with_for_update()
    )
    if observation is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The source observation is unavailable in this workspace",
        )

    if is_reviewable:
        is_direct_later_user_observation = observation.node_id == node.id
        if is_direct_later_user_observation:
            is_direct_later_user_observation = (
                await session.scalar(
                    select(ObservationNodeLink.node_id).where(
                        ObservationNodeLink.workspace_id == workspace_id,
                        ObservationNodeLink.observation_id == observation.id,
                        ObservationNodeLink.node_id == node.id,
                        ObservationNodeLink.role == "later",
                        ObservationNodeLink.source_kind == "user",
                    )
                )
            ) is not None
        if not is_direct_later_user_observation:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Only an active captured record can be processed",
            )
        return node, observation

    associated = observation.node_id == node.id
    if not associated:
        associated = (
            await session.scalar(
                select(ObservationNodeLink.node_id).where(
                    ObservationNodeLink.workspace_id == workspace_id,
                    ObservationNodeLink.observation_id == observation.id,
                    ObservationNodeLink.node_id == node.id,
                )
            )
        ) is not None
    if not associated:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The observation is not linked to this captured record",
        )
    return node, observation


@router.post(
    "/{node_id}/process",
    response_model=NodeProcessView,
    status_code=status.HTTP_201_CREATED,
    responses={
        status.HTTP_200_OK: {"model": NodeProcessView, "description": "Existing run reused"}
    },
)
async def process_node(
    node_id: uuid.UUID,
    request: NodeProcessRequest,
    response: Response,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> NodeProcessView:
    await _lock_node_observation(
        session,
        workspace_id=principal.workspace_id,
        node_id=node_id,
        observation_id=request.observation_id,
    )
    digest = _node_process_request_digest(node_id, request)
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="node:process",
        idempotency_key=request.idempotency_key,
        http_method="POST",
        request_path=f"/api/v1/nodes/{node_id}/process",
        digest=digest,
    )
    if attempt.replay_body is not None:
        response.status_code = status.HTTP_200_OK
        replay = NodeProcessView.model_validate(attempt.replay_body)
        return replay.model_copy(update={"reused": True})

    existing_with_key = await session.scalar(
        select(ProcessingRun).where(
            ProcessingRun.workspace_id == principal.workspace_id,
            ProcessingRun.idempotency_key == request.idempotency_key,
        )
    )
    if existing_with_key is not None:
        if not _run_has_request_payload(existing_with_key, node_id=node_id, request=request):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The processing idempotency key is already used for a different request",
            )
        view = _run_view(existing_with_key, reused=True)
        complete_idempotent_operation(
            attempt,
            response_status=status.HTTP_200_OK,
            response_body=view.model_dump(mode="json"),
            resource_type="processing_run",
            resource_id=existing_with_key.id,
        )
        await session.commit()
        response.status_code = status.HTTP_200_OK
        return view

    node, observation = await _load_processable_node_and_observation(
        session,
        workspace_id=principal.workspace_id,
        node_id=node_id,
        observation_id=request.observation_id,
    )
    requested_profile_revision = None
    if request.profile_revision_id is not None:
        try:
            requested_profile_revision = await load_active_profile_revision(
                session,
                workspace_id=principal.workspace_id,
                revision_id=request.profile_revision_id,
            )
        except ProcessingProfileUnavailable as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(error),
            ) from error

    active_runs = list(
        (
            await session.scalars(
                select(ProcessingRun)
                .where(
                    ProcessingRun.workspace_id == principal.workspace_id,
                    ProcessingRun.observation_id == observation.id,
                    ProcessingRun.state.in_(ACTIVE_RUN_STATES),
                )
                .with_for_update()
            )
        ).all()
    )
    for active_run in active_runs:
        if not _run_targets_observation_node(active_run, node_id=node.id, observation=observation):
            continue
        if _run_has_request_payload(active_run, node_id=node.id, request=request):
            view = _run_view(active_run, reused=True)
            complete_idempotent_operation(
                attempt,
                response_status=status.HTTP_200_OK,
                response_body=view.model_dump(mode="json"),
                resource_type="processing_run",
                resource_id=active_run.id,
            )
            await session.commit()
            response.status_code = status.HTTP_200_OK
            return view
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Processing is already active for this record; the new context was not added.",
        )

    profile_revision = requested_profile_revision
    if profile_revision is None:
        profile_revision = await load_capture_default_revision(
            session,
            workspace_id=principal.workspace_id,
        )
    if profile_revision is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="No workspace capture default is configured for processing this record",
        )
    await require_available_observation_media(
        session,
        workspace_id=principal.workspace_id,
        observation_id=observation.id,
        purpose="processing",
    )
    mime_types = await entry_media_types(
        session,
        workspace_id=principal.workspace_id,
        observation_id=observation.id,
    )
    input_manifest: dict[str, object] = {
        "source": "node_process",
        "target_node_id": str(node.id),
        "available_media_types": mime_types,
        "retry_generation": 0,
        "context_note": request.context_note,
    }
    if request.profile_revision_id is not None:
        input_manifest["profile_revision_id"] = str(request.profile_revision_id)
    run = ProcessingRun(
        id=uuid.uuid7(),
        workspace_id=principal.workspace_id,
        profile_revision_id=profile_revision.id,
        observation_id=observation.id,
        ingestion_entry_id=None,
        requested_by_account_id=principal.account_id,
        idempotency_key=request.idempotency_key,
        state="runnable",
        priority=10,
        input_manifest=input_manifest,
    )
    session.add(run)
    await session.flush()
    enqueue_processing_run(session, run=run, dispatch_key="node-process-initial")
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action="node.processing_requested",
            subject_type="processing_run",
            subject_id=run.id,
            detail={
                "target_node_id": str(node.id),
                "observation_id": str(observation.id),
                "profile_revision_id": str(profile_revision.id),
                "context_note_present": request.context_note is not None,
                "context_note_length": len(request.context_note or ""),
            },
        )
    )
    view = _run_view(run, reused=False)
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_201_CREATED,
        response_body=view.model_dump(mode="json"),
        resource_type="processing_run",
        resource_id=run.id,
    )
    await session.commit()
    return view
