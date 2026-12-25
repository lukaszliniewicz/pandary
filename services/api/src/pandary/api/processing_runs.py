import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any

from fastapi import APIRouter, Header, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import and_, func, or_, select, update
from sqlalchemy.dialects.postgresql import insert as pg_insert
from sqlalchemy.exc import IntegrityError
from sqlalchemy.sql import Select

from pandary.api.pagination import (
    DEFAULT_PAGE_SIZE,
    CursorQuery,
    LimitQuery,
    decode_cursor,
    newest_first,
    page_of,
)
from pandary.db.models import (
    Artifact,
    AuditEvent,
    Node,
    Observation,
    ObservationNodeLink,
    ProcessingProfileRevision,
    ProcessingRun,
    ProcessingRunCommand,
    ProcessingRunLease,
    ProcessingStageRevision,
    StageRun,
    ToolRun,
)
from pandary.dependencies import CsrfPrincipal, DatabaseSession, PrincipalDependency
from pandary.domain.operations import (
    begin_idempotent_operation,
    complete_idempotent_operation,
    request_digest,
)
from pandary.processing.engine import complete_ingestion_state, reconcile_reclassification_set
from pandary.processing.scheduling import (
    ProcessingProfileUnavailable,
    enqueue_processing_run,
    entry_media_types,
    load_active_profile_revision,
)

router = APIRouter(prefix="/processing-runs", tags=["processing runs"])


class ArtifactView(BaseModel):
    id: uuid.UUID
    artifact_type: str
    revision: int
    content: Any
    content_checksum: str
    schema_revision: str
    is_valid: bool
    validation_report: dict[str, object]
    created_at: datetime


class StageRunView(BaseModel):
    id: uuid.UUID
    stage_revision_id: uuid.UUID
    stage_key: str
    endpoint_id: uuid.UUID | None
    attempt: int
    retry_generation: int
    state: str
    started_at: datetime | None
    completed_at: datetime | None
    latency_ms: int | None
    usage: dict[str, object]
    estimated_cost: Decimal | None
    validation_report: dict[str, object]
    failure_code: str | None
    failure_detail: str | None
    artifacts: list[ArtifactView]


class ProcessingRunView(BaseModel):
    id: uuid.UUID
    profile_revision_id: uuid.UUID
    observation_id: uuid.UUID | None
    ingestion_entry_id: uuid.UUID | None
    state: str
    priority: int
    input_manifest: dict[str, object]
    started_at: datetime | None
    completed_at: datetime | None
    failure_code: str | None
    failure_detail: str | None
    created_at: datetime
    updated_at: datetime
    stages: list[StageRunView] = Field(default_factory=list)
    # Mobile clients only emit a durable retry key after a read confirms this
    # capability. Older servers omit the field, so they remain safely legacy-only.
    retry_idempotency_supported: bool = True


class ProcessingRunList(BaseModel):
    runs: list[ProcessingRunView]
    total: int = 0
    next_cursor: str | None = None
    has_more: bool = False


class RerunRequest(BaseModel):
    idempotency_key: str = Field(
        default_factory=lambda: str(uuid.uuid7()), min_length=1, max_length=200
    )
    profile_revision_id: uuid.UUID | None = None
    stage_keys: list[str] | None = Field(default=None, min_length=1, max_length=20)
    target_node_id: uuid.UUID | None = None


class CancellationRequest(BaseModel):
    reason: str | None = Field(default=None, max_length=500)


class CancellationView(BaseModel):
    run_id: uuid.UUID
    state: str
    requested_at: datetime


_CANCELLABLE_RUN_STATES = frozenset(
    {"pending", "runnable", "running", "retry_wait", "waiting_external"}
)
_NODE_PROCESSING_SOURCES = ("ingestion", "node_process", "rerun")
NODE_PROCESSING_ACTIVE_STATES = frozenset(
    {"pending", "runnable", "running", "retry_wait", "waiting_external"}
)
NODE_PROCESSING_RETRY_STATES = frozenset({"failed_permanent", "partially_succeeded", "retry_wait"})


async def load_node_processing_runs(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
) -> tuple[list[ProcessingRun], bool]:
    """Load the exact latest and newest-active ordinary runs for one live node.

    Ingestion runs predate an explicit target-node manifest, so their observation's
    canonical node is the only safe fallback.  Explicit targets are required for
    node-process and rerun runs.  Reclassification runs intentionally stay on their
    dedicated correction surface and are not part of this summary. Two bounded
    ``LIMIT 1`` queries avoid hiding an older active run behind terminal history.
    """

    source = ProcessingRun.input_manifest["source"].as_string()
    target_node_id = ProcessingRun.input_manifest["target_node_id"].as_string()

    def scoped_statement() -> Select[tuple[ProcessingRun]]:
        return (
            select(ProcessingRun)
            .join(
                Observation,
                (Observation.id == ProcessingRun.observation_id)
                & (Observation.workspace_id == ProcessingRun.workspace_id),
            )
            .where(
                ProcessingRun.workspace_id == workspace_id,
                Observation.workspace_id == workspace_id,
                ProcessingRun.observation_id.is_not(None),
                source.in_(_NODE_PROCESSING_SOURCES),
                or_(
                    target_node_id == str(node_id),
                    and_(
                        source == "ingestion",
                        target_node_id.is_(None),
                        Observation.node_id == node_id,
                    ),
                ),
            )
        )

    latest = await session.scalar(
        scoped_statement()
        .order_by(ProcessingRun.created_at.desc(), ProcessingRun.id.desc())
        .limit(1)
    )
    if latest is None:
        runs: list[ProcessingRun] = []
    else:
        active = await session.scalar(
            scoped_statement()
            .where(ProcessingRun.state.in_(NODE_PROCESSING_ACTIVE_STATES))
            .order_by(ProcessingRun.created_at.desc(), ProcessingRun.id.desc())
            .limit(1)
        )
        runs = [latest] if active is None or active.id == latest.id else [latest, active]

    # ``/nodes/{id}/process`` intentionally uses a broader protection rule than
    # this response's ordinary-run projection: any active run for the requested
    # observation whose explicit target is this node (or whose legacy target is
    # absent while the observation belongs to this node) blocks a second request.
    # Keep that guard separate from the known-source queries above so malformed
    # and legacy rows cannot disappear from the mobile client's view of server
    # authority.  Once a known ordinary active run is available, it already
    # communicates the block and the extra flag may stay false.
    broad_active = await session.scalar(
        select(ProcessingRun.id)
        .join(
            Observation,
            (Observation.id == ProcessingRun.observation_id)
            & (Observation.workspace_id == ProcessingRun.workspace_id),
        )
        .where(
            ProcessingRun.workspace_id == workspace_id,
            Observation.workspace_id == workspace_id,
            ProcessingRun.observation_id.is_not(None),
            ProcessingRun.state.in_(NODE_PROCESSING_ACTIVE_STATES),
            or_(
                target_node_id == str(node_id),
                and_(target_node_id.is_(None), Observation.node_id == node_id),
            ),
        )
        .order_by(ProcessingRun.created_at.desc(), ProcessingRun.id.desc())
        .limit(1)
    )
    return runs, broad_active is not None and not any(
        run.state in NODE_PROCESSING_ACTIVE_STATES for run in runs
    )


@dataclass(frozen=True, slots=True)
class TombstonedNodeRunCancellation:
    """The bounded, content-free outcome of a node-targeted cancellation sweep."""

    requested_run_ids: tuple[uuid.UUID, ...]
    inserted_command_ids: tuple[uuid.UUID, ...]
    immediately_cancelled_run_ids: tuple[uuid.UUID, ...]


def _artifact_view(artifact: Artifact) -> ArtifactView:
    return ArtifactView(
        id=artifact.id,
        artifact_type=artifact.artifact_type,
        revision=artifact.revision,
        content=artifact.content,
        content_checksum=artifact.content_checksum,
        schema_revision=artifact.schema_revision,
        is_valid=artifact.is_valid,
        validation_report=artifact.validation_report,
        created_at=artifact.created_at,
    )


def _canonical_retry_idempotency_key(value: str | None) -> str | None:
    """Return the only retry key spelling mobile clients may persist and replay."""
    if value is None:
        return None
    try:
        parsed = uuid.UUID(value)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Idempotency-Key must be a canonical UUID",
        ) from error
    canonical = str(parsed)
    if value != canonical:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Idempotency-Key must be a canonical UUID",
        )
    return canonical


def _retry_request_digest(run_id: uuid.UUID) -> bytes:
    """Bind a retry key to one processing run and the sole logical retry intent."""
    return request_digest(f"processing-run-retry:{run_id}".encode())


async def _run_view(
    session: DatabaseSession,
    run: ProcessingRun,
    *,
    include_stages: bool,
) -> ProcessingRunView:
    stages: list[StageRunView] = []
    if include_stages:
        rows = (
            await session.execute(
                select(StageRun, ProcessingStageRevision)
                .join(
                    ProcessingStageRevision,
                    ProcessingStageRevision.id == StageRun.stage_revision_id,
                )
                .where(StageRun.processing_run_id == run.id)
                .where(
                    StageRun.workspace_id == run.workspace_id,
                    ProcessingStageRevision.workspace_id == run.workspace_id,
                )
                .order_by(ProcessingStageRevision.position, StageRun.attempt)
            )
        ).all()
        stage_run_ids = [stage_run.id for stage_run, _stage in rows]
        artifacts_by_stage: dict[uuid.UUID, list[Artifact]] = {}
        if stage_run_ids:
            artifacts = list(
                (
                    await session.scalars(
                        select(Artifact)
                        .where(
                            Artifact.workspace_id == run.workspace_id,
                            Artifact.stage_run_id.in_(stage_run_ids),
                        )
                        .order_by(Artifact.created_at, Artifact.id)
                    )
                ).all()
            )
            for artifact in artifacts:
                artifacts_by_stage.setdefault(artifact.stage_run_id, []).append(artifact)
        for stage_run, stage in rows:
            stages.append(
                StageRunView(
                    id=stage_run.id,
                    stage_revision_id=stage_run.stage_revision_id,
                    stage_key=stage.stable_key,
                    endpoint_id=stage_run.endpoint_id,
                    attempt=stage_run.attempt,
                    retry_generation=stage_run.retry_generation,
                    state=stage_run.state,
                    started_at=stage_run.started_at,
                    completed_at=stage_run.completed_at,
                    latency_ms=stage_run.latency_ms,
                    usage=stage_run.usage,
                    estimated_cost=stage_run.estimated_cost,
                    validation_report=stage_run.validation_report,
                    failure_code=stage_run.failure_code,
                    failure_detail=stage_run.failure_detail,
                    artifacts=[
                        _artifact_view(artifact)
                        for artifact in artifacts_by_stage.get(stage_run.id, [])
                    ],
                )
            )
    return ProcessingRunView(
        id=run.id,
        profile_revision_id=run.profile_revision_id,
        observation_id=run.observation_id,
        ingestion_entry_id=run.ingestion_entry_id,
        state=run.state,
        priority=run.priority,
        input_manifest=run.input_manifest,
        started_at=run.started_at,
        completed_at=run.completed_at,
        failure_code=run.failure_code,
        failure_detail=run.failure_detail,
        created_at=run.created_at,
        updated_at=run.updated_at,
        stages=stages,
    )


async def _load_run(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    for_update: bool = False,
) -> ProcessingRun:
    statement = select(ProcessingRun).where(
        ProcessingRun.id == run_id,
        ProcessingRun.workspace_id == workspace_id,
    )
    if for_update:
        statement = statement.with_for_update()
    run = await session.scalar(statement)
    if run is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Processing run not found",
        )
    return run


async def _apply_retry(
    session: DatabaseSession,
    *,
    run: ProcessingRun,
) -> None:
    """Move an eligible run into its next retry generation without committing it."""
    if run.state not in {"failed_permanent", "partially_succeeded", "retry_wait"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only a failed or partially successful processing run can be retried",
        )
    generation_value = run.input_manifest.get("retry_generation", 0)
    generation = generation_value + 1 if isinstance(generation_value, int) else 1
    run.input_manifest = {**run.input_manifest, "retry_generation": generation}
    run.state = "runnable"
    run.completed_at = None
    run.failure_code = None
    run.failure_detail = None
    await reconcile_reclassification_set(session, run)
    enqueue_processing_run(session, run=run, dispatch_key=f"retry-{generation}")


async def _effective_run_target_node_id(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    run: ProcessingRun,
) -> uuid.UUID | None:
    """Resolve the target a retry must keep live, without locking its run yet."""

    configured_target = run.input_manifest.get("target_node_id")
    if configured_target is not None:
        try:
            return uuid.UUID(str(configured_target))
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The processing run has an invalid catalogue target",
            ) from error
    if run.observation_id is None:
        return None
    return await session.scalar(
        select(Observation.node_id).where(
            Observation.id == run.observation_id,
            Observation.workspace_id == workspace_id,
        )
    )


async def _lock_active_processing_target(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID | None,
) -> None:
    """Serialize a retry/rerun against deletion of its effective node target."""

    if node_id is None:
        # Legacy source-less runs have no catalogue target to protect.  Preserve
        # their existing retry behaviour rather than inventing one.
        return
    target = await session.scalar(
        select(Node.id)
        .where(
            Node.id == node_id,
            Node.workspace_id == workspace_id,
            Node.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if target is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The processing target is no longer active",
        )


async def _reject_retry_when_other_processing_is_active(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID | None,
    retry_run_id: uuid.UUID,
) -> None:
    """Fail closed when another active run already claims the retry target.

    The target node row is locked by ``_lock_active_processing_target`` before
    this check. Node processing takes that same lock before creating an active
    run, so retries and new processing requests share one serialization point.
    Keep this predicate in step with the broad node-detail/process protection
    rule: explicit targets match regardless of source, while a missing target
    falls back to the observation's canonical node.
    """

    if node_id is None:
        return
    target_node_id = ProcessingRun.input_manifest["target_node_id"].as_string()
    other_active = await session.scalar(
        select(ProcessingRun)
        .join(
            Observation,
            (Observation.id == ProcessingRun.observation_id)
            & (Observation.workspace_id == ProcessingRun.workspace_id),
        )
        .where(
            ProcessingRun.workspace_id == workspace_id,
            ProcessingRun.id != retry_run_id,
            ProcessingRun.observation_id.is_not(None),
            ProcessingRun.state.in_(NODE_PROCESSING_ACTIVE_STATES),
            Observation.workspace_id == workspace_id,
            or_(
                target_node_id == str(node_id),
                and_(target_node_id.is_(None), Observation.node_id == node_id),
            ),
        )
        .order_by(ProcessingRun.created_at.desc(), ProcessingRun.id.desc())
        .limit(1)
        .with_for_update()
    )
    if other_active is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Another processing run is already active for this record",
        )


async def _resolve_rerun_target_node_id(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    observation_id: uuid.UUID,
    requested_target_id: uuid.UUID | None,
) -> uuid.UUID:
    async def still_associated(node_id: uuid.UUID) -> bool:
        # Recheck after taking the node lock: evidence removal takes that same
        # lock, so an earlier association read may have become stale.
        origin = await session.scalar(
            select(Observation.node_id).where(
                Observation.id == observation_id,
                Observation.workspace_id == workspace_id,
            )
        )
        if origin == node_id:
            return True
        return (
            await session.scalar(
                select(ObservationNodeLink.node_id).where(
                    ObservationNodeLink.workspace_id == workspace_id,
                    ObservationNodeLink.observation_id == observation_id,
                    ObservationNodeLink.node_id == node_id,
                )
            )
            is not None
        )

    observation = await session.scalar(
        select(Observation).where(
            Observation.id == observation_id,
            Observation.workspace_id == workspace_id,
        )
    )
    if observation is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The source observation is no longer available",
        )

    if requested_target_id is not None:
        associated = requested_target_id == observation.node_id
        if not associated:
            associated = (
                await session.scalar(
                    select(ObservationNodeLink.node_id).where(
                        ObservationNodeLink.workspace_id == workspace_id,
                        ObservationNodeLink.observation_id == observation.id,
                        ObservationNodeLink.node_id == requested_target_id,
                    )
                )
                is not None
            )
        if not associated:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="The rerun target is not associated with the source observation",
            )
        active_target = await session.scalar(
            select(Node.id)
            .where(
                Node.id == requested_target_id,
                Node.workspace_id == workspace_id,
                Node.archived_at.is_(None),
                Node.deleted_at.is_(None),
            )
            .with_for_update()
        )
        if active_target is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The requested rerun target is no longer active",
            )
        if not await still_associated(active_target):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The rerun target is no longer associated with the source observation",
            )
        return active_target

    if observation.node_id is not None:
        active_origin = await session.scalar(
            select(Node.id)
            .where(
                Node.id == observation.node_id,
                Node.workspace_id == workspace_id,
                Node.archived_at.is_(None),
                Node.deleted_at.is_(None),
            )
            .with_for_update()
        )
        if active_origin is not None:
            if not await still_associated(active_origin):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="The source observation is no longer associated with its origin",
                )
            return active_origin

    linked_targets = list(
        (
            await session.scalars(
                select(Node.id)
                .join(
                    ObservationNodeLink,
                    (ObservationNodeLink.node_id == Node.id)
                    & (ObservationNodeLink.workspace_id == Node.workspace_id),
                )
                .where(
                    ObservationNodeLink.workspace_id == workspace_id,
                    ObservationNodeLink.observation_id == observation.id,
                    Node.workspace_id == workspace_id,
                    Node.archived_at.is_(None),
                    Node.deleted_at.is_(None),
                )
                .distinct()
                .order_by(Node.id)
            )
        ).all()
    )
    if len(linked_targets) == 1:
        # Re-read and lock the sole target.  The previous read establishes the
        # ambiguity contract; this lock establishes the node-before-run ordering.
        await _lock_active_processing_target(
            session,
            workspace_id=workspace_id,
            node_id=linked_targets[0],
        )
        if not await still_associated(linked_targets[0]):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The source observation is no longer associated with the rerun target",
            )
        return linked_targets[0]
    if not linked_targets:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The source observation has no active catalogue target",
        )
    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail=(
            "The source observation is linked to multiple active catalogue nodes; "
            "target_node_id is required"
        ),
    )


@router.get("", response_model=ProcessingRunList)
async def list_processing_runs(
    principal: PrincipalDependency,
    session: DatabaseSession,
    state: str | None = Query(default=None, max_length=24),
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_PAGE_SIZE,
) -> ProcessingRunList:
    scope = [ProcessingRun.workspace_id == principal.workspace_id]
    if state is not None:
        scope.append(ProcessingRun.state == state)
    total = int(await session.scalar(select(func.count(ProcessingRun.id)).where(*scope)) or 0)
    runs = list(
        (
            await session.scalars(
                newest_first(
                    select(ProcessingRun).where(*scope),
                    ProcessingRun.created_at,
                    ProcessingRun.id,
                    cursor=decode_cursor(cursor),
                    limit=limit,
                )
            )
        ).all()
    )
    page = page_of(runs, limit, lambda run: (run.created_at, run.id))
    return ProcessingRunList(
        runs=[await _run_view(session, run, include_stages=False) for run in page.rows],
        total=total,
        next_cursor=page.next_cursor,
        has_more=page.has_more,
    )


@router.get("/{run_id}", response_model=ProcessingRunView)
async def get_processing_run(
    run_id: uuid.UUID,
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> ProcessingRunView:
    run = await _load_run(
        session,
        workspace_id=principal.workspace_id,
        run_id=run_id,
    )
    return await _run_view(session, run, include_stages=True)


async def _request_processing_run_cancellation(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    run_id: uuid.UUID,
    requested_by_account_id: uuid.UUID,
    reason: str | None,
    now: datetime,
) -> uuid.UUID | None:
    """Record one durable cancel command without taking the worker's run lock."""

    command_id = uuid.uuid7()
    return await session.scalar(
        pg_insert(ProcessingRunCommand)
        .values(
            id=command_id,
            workspace_id=workspace_id,
            processing_run_id=run_id,
            command_type="cancel",
            requested_by_account_id=requested_by_account_id,
            reason=reason,
            created_at=now,
        )
        .on_conflict_do_nothing(
            index_elements=[
                ProcessingRunCommand.workspace_id,
                ProcessingRunCommand.processing_run_id,
                ProcessingRunCommand.command_type,
            ]
        )
        .returning(ProcessingRunCommand.id)
    )


async def cancel_runs_targeting_tombstoned_node(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    requested_by_account_id: uuid.UUID,
    node_id: uuid.UUID,
) -> TombstonedNodeRunCancellation:
    """Stop active processing for a node while its tombstone row lock is held.

    Commands are written before attempting any run locks.  A worker that already
    owns a run remains safe: `SKIP LOCKED` leaves it to observe the durable command
    at its next cancellation control boundary instead of introducing a node/run
    lock cycle with proposal application.
    """

    target_node_id = ProcessingRun.input_manifest["target_node_id"].as_string()
    target_predicate = or_(
        target_node_id == str(node_id),
        and_(target_node_id.is_(None), Observation.node_id == node_id),
    )
    candidate_ids = tuple(
        await session.scalars(
            select(ProcessingRun.id)
            .outerjoin(
                Observation,
                (Observation.id == ProcessingRun.observation_id)
                & (Observation.workspace_id == ProcessingRun.workspace_id),
            )
            .where(
                ProcessingRun.workspace_id == workspace_id,
                ProcessingRun.state.in_(_CANCELLABLE_RUN_STATES),
                target_predicate,
            )
            .order_by(ProcessingRun.id)
        )
    )
    if not candidate_ids:
        return TombstonedNodeRunCancellation((), (), ())

    now = datetime.now(UTC)
    inserted_command_ids = tuple(
        await session.scalars(
            pg_insert(ProcessingRunCommand)
            .values(
                [
                    {
                        "id": uuid.uuid7(),
                        "workspace_id": workspace_id,
                        "processing_run_id": run_id,
                        "command_type": "cancel",
                        "requested_by_account_id": requested_by_account_id,
                        "reason": "node_tombstoned",
                        "created_at": now,
                    }
                    for run_id in candidate_ids
                ]
            )
            .on_conflict_do_nothing(
                index_elements=[
                    ProcessingRunCommand.workspace_id,
                    ProcessingRunCommand.processing_run_id,
                    ProcessingRunCommand.command_type,
                ]
            )
            .returning(ProcessingRunCommand.id)
        )
    )
    lockable_runs = list(
        await session.scalars(
            select(ProcessingRun)
            .outerjoin(
                ProcessingRunLease,
                (ProcessingRunLease.processing_run_id == ProcessingRun.id)
                & (ProcessingRunLease.workspace_id == ProcessingRun.workspace_id),
            )
            .where(
                ProcessingRun.workspace_id == workspace_id,
                ProcessingRun.id.in_(candidate_ids),
                ProcessingRun.state.in_(_CANCELLABLE_RUN_STATES),
                or_(
                    ProcessingRunLease.processing_run_id.is_(None),
                    ProcessingRunLease.lease_until <= now,
                ),
            )
            .order_by(ProcessingRun.id)
            .with_for_update(of=ProcessingRun, skip_locked=True)
        )
    )
    immediately_cancelled_ids: list[uuid.UUID] = []
    for run in lockable_runs:
        unfinished_stage_ids = select(StageRun.id).where(
            StageRun.workspace_id == workspace_id,
            StageRun.processing_run_id == run.id,
            StageRun.state.in_(_CANCELLABLE_RUN_STATES),
        )
        # Mirror the worker's terminal cancellation state without deleting the
        # invocation record or any artifact it may already have produced.
        await session.execute(
            update(ToolRun)
            .where(
                ToolRun.workspace_id == workspace_id,
                ToolRun.stage_run_id.in_(unfinished_stage_ids),
                ToolRun.state.in_({"pending", "running"}),
            )
            .values(
                state="cancelled",
                failure_code="processing_cancelled",
                failure_detail="The processing run was cancelled.",
                completed_at=now,
            )
        )
        run.state = "cancelled"
        run.completed_at = now
        run.failure_code = None
        run.failure_detail = None
        await session.execute(
            update(StageRun)
            .where(
                StageRun.workspace_id == workspace_id,
                StageRun.processing_run_id == run.id,
                StageRun.state.in_(_CANCELLABLE_RUN_STATES),
            )
            .values(state="cancelled", completed_at=now)
        )
        await complete_ingestion_state(session, run)
        await reconcile_reclassification_set(session, run)
        immediately_cancelled_ids.append(run.id)
    return TombstonedNodeRunCancellation(
        requested_run_ids=candidate_ids,
        inserted_command_ids=inserted_command_ids,
        immediately_cancelled_run_ids=tuple(immediately_cancelled_ids),
    )


@router.post("/{run_id}/cancel", response_model=CancellationView)
async def cancel_processing_run(
    run_id: uuid.UUID,
    request: CancellationRequest,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> CancellationView:
    run = await _load_run(
        session,
        workspace_id=principal.workspace_id,
        run_id=run_id,
    )
    if run.state in {"succeeded", "partially_succeeded", "needs_review", "failed_permanent"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A completed processing run cannot be cancelled",
        )
    now = datetime.now(UTC)
    inserted = await _request_processing_run_cancellation(
        session,
        workspace_id=principal.workspace_id,
        run_id=run.id,
        requested_by_account_id=principal.account_id,
        reason=request.reason.strip() if request.reason and request.reason.strip() else None,
        now=now,
    )
    candidate = (
        select(ProcessingRun.id)
        .where(
            ProcessingRun.id == run.id,
            ProcessingRun.workspace_id == principal.workspace_id,
            ProcessingRun.state.in_(
                {"pending", "runnable", "running", "retry_wait", "waiting_external"}
            ),
        )
        .with_for_update(skip_locked=True)
        .cte("cancellable_processing_run")
    )
    cancelled_id = await session.scalar(
        update(ProcessingRun)
        .where(ProcessingRun.id.in_(select(candidate.c.id)))
        .values(
            state="cancelled",
            completed_at=now,
            failure_code=None,
            failure_detail=None,
        )
        .returning(ProcessingRun.id)
    )
    if cancelled_id is not None:
        await session.execute(
            update(StageRun)
            .where(
                StageRun.workspace_id == principal.workspace_id,
                StageRun.processing_run_id == run.id,
                StageRun.state.in_(
                    {"pending", "runnable", "running", "retry_wait", "waiting_external"}
                ),
            )
            .values(state="cancelled", completed_at=now)
        )
        await session.refresh(run)
        await complete_ingestion_state(session, run)
    await reconcile_reclassification_set(session, run)
    if inserted is not None:
        session.add(
            AuditEvent(
                id=uuid.uuid7(),
                workspace_id=principal.workspace_id,
                actor_account_id=principal.account_id,
                device_id=principal.device_id,
                action="processing_run.cancellation_requested",
                subject_type="processing_run",
                subject_id=run.id,
                detail={"reason": request.reason[:500] if request.reason else None},
                occurred_at=now,
            )
        )
    command = await session.scalar(
        select(ProcessingRunCommand).where(
            ProcessingRunCommand.workspace_id == principal.workspace_id,
            ProcessingRunCommand.processing_run_id == run.id,
            ProcessingRunCommand.command_type == "cancel",
        )
    )
    await session.commit()
    return CancellationView(
        run_id=run.id,
        state="cancelled" if cancelled_id is not None or run.state == "cancelled" else "requested",
        requested_at=command.created_at if command is not None else now,
    )


@router.post("/{run_id}/retry", response_model=ProcessingRunView)
async def retry_processing_run(
    run_id: uuid.UUID,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        max_length=128,
        json_schema_extra={"format": "uuid"},
    ),
) -> ProcessingRunView:
    canonical_idempotency_key = _canonical_retry_idempotency_key(idempotency_key)
    if canonical_idempotency_key is not None:
        # Take the durable operation lock before locking the mutable run row. This
        # serializes replaying clients first, then lets the one accepted request
        # perform the run transition and write its response snapshot atomically.
        attempt = await begin_idempotent_operation(
            session,
            workspace_id=principal.workspace_id,
            scope_key="workspace:processing-run-retry",
            idempotency_key=canonical_idempotency_key,
            http_method="POST",
            request_path=f"/api/v1/processing-runs/{run_id}/retry",
            digest=_retry_request_digest(run_id),
        )
        if attempt.replay_body is not None:
            return ProcessingRunView.model_validate(attempt.replay_body)

        # Lock the catalogue target before the mutable run row.  If a tombstone
        # won first this fails closed without creating a retry dispatch; if this
        # request won first, tombstoning waits and then cancels the fresh retry.
        retry_context = await _load_run(
            session,
            workspace_id=principal.workspace_id,
            run_id=run_id,
        )
        retry_target_node_id = await _effective_run_target_node_id(
            session,
            workspace_id=principal.workspace_id,
            run=retry_context,
        )
        await _lock_active_processing_target(
            session,
            workspace_id=principal.workspace_id,
            node_id=retry_target_node_id,
        )
        await _reject_retry_when_other_processing_is_active(
            session,
            workspace_id=principal.workspace_id,
            node_id=retry_target_node_id,
            retry_run_id=run_id,
        )
        run = await _load_run(
            session,
            workspace_id=principal.workspace_id,
            run_id=run_id,
            for_update=True,
        )
        await _apply_retry(session, run=run)
        # ``updated_at`` is server-managed. Resolve it while the row remains
        # locked so serializing the durable response cannot trigger async lazy IO.
        await session.flush()
        await session.refresh(run)
        response = await _run_view(session, run, include_stages=True)
        complete_idempotent_operation(
            attempt,
            response_status=status.HTTP_200_OK,
            response_body=response.model_dump(mode="json"),
            resource_type="processing_run",
            resource_id=run.id,
        )
        await session.commit()
        return response

    # Existing web callers deliberately retain the original retry semantics:
    # no durable key means every accepted call is a fresh retry request.
    retry_context = await _load_run(
        session,
        workspace_id=principal.workspace_id,
        run_id=run_id,
    )
    retry_target_node_id = await _effective_run_target_node_id(
        session,
        workspace_id=principal.workspace_id,
        run=retry_context,
    )
    await _lock_active_processing_target(
        session,
        workspace_id=principal.workspace_id,
        node_id=retry_target_node_id,
    )
    await _reject_retry_when_other_processing_is_active(
        session,
        workspace_id=principal.workspace_id,
        node_id=retry_target_node_id,
        retry_run_id=run_id,
    )
    run = await _load_run(
        session,
        workspace_id=principal.workspace_id,
        run_id=run_id,
        for_update=True,
    )
    await _apply_retry(session, run=run)
    await session.commit()
    await session.refresh(run)
    return await _run_view(session, run, include_stages=True)


@router.post(
    "/{run_id}/rerun",
    response_model=ProcessingRunView,
    status_code=status.HTTP_201_CREATED,
)
async def rerun_processing_run(
    run_id: uuid.UUID,
    request: RerunRequest,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> ProcessingRunView:
    source = await _load_run(
        session,
        workspace_id=principal.workspace_id,
        run_id=run_id,
    )
    if source.input_manifest.get("source") == "node_reclassification":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Reclassification runs cannot create ordinary reruns; retry the correction "
                "or start a new reclassification instead."
            ),
        )
    profile_revision_id = request.profile_revision_id or source.profile_revision_id
    if request.profile_revision_id is not None:
        try:
            await load_active_profile_revision(
                session,
                workspace_id=principal.workspace_id,
                revision_id=profile_revision_id,
            )
        except ProcessingProfileUnavailable as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(error),
            ) from error
    else:
        pinned = await session.scalar(
            select(ProcessingProfileRevision).where(
                ProcessingProfileRevision.id == profile_revision_id,
                ProcessingProfileRevision.workspace_id == principal.workspace_id,
            )
        )
        if pinned is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The source run's pinned profile revision is unavailable",
            )
    if source.observation_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The source observation is no longer available",
        )
    if request.stage_keys is not None:
        known_keys = set(
            (
                await session.scalars(
                    select(ProcessingStageRevision.stable_key).where(
                        ProcessingStageRevision.workspace_id == principal.workspace_id,
                        ProcessingStageRevision.profile_revision_id == profile_revision_id,
                    )
                )
            ).all()
        )
        missing = set(request.stage_keys) - known_keys
        if missing:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Unknown stage keys: {', '.join(sorted(missing))}",
            )
    existing = await session.scalar(
        select(ProcessingRun).where(
            ProcessingRun.workspace_id == principal.workspace_id,
            ProcessingRun.idempotency_key == request.idempotency_key,
        )
    )
    if existing is not None:
        # A replay must be the same request: the key alone does not identify it.
        manifest = existing.input_manifest
        same_request = (
            manifest.get("source") == "rerun"
            and manifest.get("source_run_id") == str(source.id)
            and existing.profile_revision_id == profile_revision_id
            and manifest.get("selected_stage_keys") == request.stage_keys
            and (
                request.target_node_id is None
                or manifest.get("target_node_id") == str(request.target_node_id)
            )
        )
        if not same_request:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The idempotency key was already used for a different request",
            )
        return await _run_view(session, existing, include_stages=True)
    target_node_id = await _resolve_rerun_target_node_id(
        session,
        workspace_id=principal.workspace_id,
        observation_id=source.observation_id,
        requested_target_id=request.target_node_id,
    )
    mime_types = await entry_media_types(
        session,
        workspace_id=principal.workspace_id,
        observation_id=source.observation_id,
    )
    run = ProcessingRun(
        id=uuid.uuid7(),
        workspace_id=principal.workspace_id,
        profile_revision_id=profile_revision_id,
        observation_id=source.observation_id,
        ingestion_entry_id=source.ingestion_entry_id,
        requested_by_account_id=principal.account_id,
        idempotency_key=request.idempotency_key,
        state="runnable",
        priority=source.priority,
        input_manifest={
            "source": "rerun",
            "source_run_id": str(source.id),
            "target_node_id": str(target_node_id),
            "selected_stage_keys": request.stage_keys,
            "available_media_types": mime_types,
            "retry_generation": 0,
        },
    )
    session.add(run)
    try:
        await session.flush()
    except IntegrityError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That processing idempotency key is already in use",
        ) from error
    enqueue_processing_run(session, run=run, dispatch_key="rerun-initial")
    await session.commit()
    await session.refresh(run)
    return await _run_view(session, run, include_stages=True)
