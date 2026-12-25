import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, Query, status
from pydantic import BaseModel
from sqlalchemy import func, select, update

from pandary.api.pagination import (
    DEFAULT_PAGE_SIZE,
    CursorQuery,
    LimitQuery,
    decode_cursor,
    newest_first,
    page_of,
)
from pandary.db.models import (
    AuditEvent,
    OutboxDeliveryAttempt,
    OutboxEvent,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingRun,
    StageRun,
)
from pandary.dependencies import CsrfPrincipal, DatabaseSession, PrincipalDependency
from pandary.domain.operations import (
    begin_idempotent_operation,
    complete_idempotent_operation,
    request_digest,
)

router = APIRouter(prefix="/jobs", tags=["jobs"])


class JobView(BaseModel):
    id: uuid.UUID
    record_type: Literal["outbox_event", "processing_run"]
    kind: str
    state: str
    priority: int
    subject_type: str
    subject_id: uuid.UUID
    created_at: datetime
    available_at: datetime | None = None
    failure_code: str | None = None
    failure_detail: str | None = None
    stage_count: int | None = None
    latency_ms: int | None = None
    estimated_cost: Decimal | None = None
    cost_currency: str | None = None
    delivery_attempts: int | None = None
    retry_generation: int | None = None
    current_delivery_attempt_id: uuid.UUID | None = None
    retryable: bool = False
    retry_guidance: str | None = None
    profile_name: str | None = None
    execution_mode: Literal["provider", "passive"] | None = None


class JobList(BaseModel):
    jobs: list[JobView]
    total: int = 0
    next_cursor: str | None = None
    has_more: bool = False


class JobProfileSummary(BaseModel):
    profile_name: str | None
    count: int
    oldest_at: datetime


class JobSummary(BaseModel):
    active: int
    waiting_external: int
    oldest_waiting_external_at: datetime | None
    failed: int
    waiting_external_profiles: list[JobProfileSummary]


_ACTIVE_RUN_STATES = frozenset({"pending", "runnable", "running", "retry_wait"})


class DeliveryAttemptView(BaseModel):
    id: uuid.UUID
    retry_generation: int
    attempt_number: int
    state: str
    failure_code: str | None
    failure_detail: str | None
    claimed_at: datetime
    published_at: datetime | None
    started_at: datetime | None
    heartbeat_at: datetime | None
    completed_at: datetime | None


class DeliveryAttemptList(BaseModel):
    attempts: list[DeliveryAttemptView]


@dataclass(slots=True)
class JobStageSummary:
    stage_count: int = 0
    latency_ms: int = 0
    estimated_cost: Decimal = Decimal(0)
    currencies: set[str] = field(default_factory=set)
    stage_revision_ids: set[uuid.UUID] = field(default_factory=set)
    next_attempt_at: datetime | None = None


def _event_view(event: OutboxEvent) -> JobView:
    projection_build_event = event.topic == "embedding.index" and isinstance(
        event.payload.get("projection_build_id"), str
    )
    return JobView(
        id=event.id,
        record_type="outbox_event",
        kind=event.topic,
        state=event.state,
        priority=event.priority,
        subject_type=event.aggregate_type,
        subject_id=event.aggregate_id,
        created_at=event.created_at,
        available_at=event.available_at,
        failure_code=event.last_error_code or ("outbox_delivery" if event.last_error else None),
        failure_detail=event.last_error,
        delivery_attempts=event.attempts,
        retry_generation=event.retry_generation,
        current_delivery_attempt_id=event.current_delivery_attempt_id,
        retryable=event.state == "dead_letter" and not projection_build_event,
        retry_guidance=(
            "Start a fresh embedding activation or rebuild from Settings; replaying one "
            "failed projection delivery cannot produce a complete generation."
            if event.state == "dead_letter" and projection_build_event
            else None
        ),
    )


@router.get("", response_model=JobList)
async def list_jobs(
    principal: PrincipalDependency,
    session: DatabaseSession,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_PAGE_SIZE,
) -> JobList:
    # Two tables share one cursor: each continues after the same (created_at, id)
    # position and fetches one extra row, so the merged page is exact.
    position = decode_cursor(cursor)
    total = int(
        await session.scalar(
            select(func.count(OutboxEvent.id)).where(
                OutboxEvent.workspace_id == principal.workspace_id
            )
        )
        or 0
    ) + int(
        await session.scalar(
            select(func.count(ProcessingRun.id)).where(
                ProcessingRun.workspace_id == principal.workspace_id
            )
        )
        or 0
    )
    outbox_events = (
        await session.scalars(
            newest_first(
                select(OutboxEvent).where(OutboxEvent.workspace_id == principal.workspace_id),
                OutboxEvent.created_at,
                OutboxEvent.id,
                cursor=position,
                limit=limit,
            )
        )
    ).all()
    processing_runs = (
        await session.scalars(
            newest_first(
                select(ProcessingRun).where(ProcessingRun.workspace_id == principal.workspace_id),
                ProcessingRun.created_at,
                ProcessingRun.id,
                cursor=position,
                limit=limit,
            )
        )
    ).all()
    run_ids = [run.id for run in processing_runs]
    profile_details: dict[uuid.UUID, tuple[str | None, Literal["provider", "passive"]]] = {}
    if run_ids:
        profile_rows = (
            await session.execute(
                select(
                    ProcessingProfileRevision.id,
                    ProcessingProfileRevision.execution_mode,
                    ProcessingProfile.display_name,
                )
                .join(
                    ProcessingProfile,
                    ProcessingProfile.id == ProcessingProfileRevision.profile_id,
                )
                .where(
                    ProcessingProfile.workspace_id == principal.workspace_id,
                    ProcessingProfileRevision.workspace_id == principal.workspace_id,
                    ProcessingProfileRevision.id.in_(
                        {run.profile_revision_id for run in processing_runs}
                    ),
                )
            )
        ).all()
        profile_details = {
            revision_id: (display_name, execution_mode)
            for revision_id, execution_mode, display_name in profile_rows
        }
    stage_runs = (
        list(
            (
                await session.scalars(
                    select(StageRun).where(
                        StageRun.workspace_id == principal.workspace_id,
                        StageRun.processing_run_id.in_(run_ids),
                    )
                )
            ).all()
        )
        if run_ids
        else []
    )
    stage_summaries: dict[uuid.UUID, JobStageSummary] = {}
    for stage_run in stage_runs:
        summary = stage_summaries.setdefault(stage_run.processing_run_id, JobStageSummary())
        if stage_run.stage_revision_id not in summary.stage_revision_ids:
            summary.stage_revision_ids.add(stage_run.stage_revision_id)
            summary.stage_count += 1
        summary.latency_ms += stage_run.latency_ms or 0
        if stage_run.estimated_cost is not None:
            summary.estimated_cost += stage_run.estimated_cost
        if stage_run.state == "retry_wait" and (
            summary.next_attempt_at is None or stage_run.available_at < summary.next_attempt_at
        ):
            summary.next_attempt_at = stage_run.available_at
        pandary_usage = stage_run.usage.get("_pandary")
        if isinstance(pandary_usage, dict):
            cost = pandary_usage.get("cost")
            if isinstance(cost, dict) and isinstance(cost.get("currency"), str):
                summary.currencies.add(cost["currency"])
    jobs = [_event_view(event) for event in outbox_events]
    jobs.extend(
        JobView(
            id=run.id,
            record_type="processing_run",
            kind="processing.run",
            state=run.state,
            priority=run.priority,
            subject_type="observation" if run.observation_id is not None else "ingestion_entry",
            subject_id=run.observation_id or run.ingestion_entry_id or run.id,
            created_at=run.created_at,
            available_at=(
                stage_summaries[run.id].next_attempt_at if run.id in stage_summaries else None
            ),
            failure_code=run.failure_code,
            failure_detail=run.failure_detail,
            stage_count=(stage_summaries[run.id].stage_count if run.id in stage_summaries else 0),
            latency_ms=(stage_summaries[run.id].latency_ms if run.id in stage_summaries else None),
            estimated_cost=(
                stage_summaries[run.id].estimated_cost
                if run.id in stage_summaries and stage_summaries[run.id].estimated_cost > 0
                else None
            ),
            cost_currency=(
                next(iter(stage_summaries[run.id].currencies))
                if run.id in stage_summaries and len(stage_summaries[run.id].currencies) == 1
                else None
            ),
            retryable=run.state in {"failed_permanent", "partially_succeeded", "retry_wait"},
            profile_name=profile_details.get(run.profile_revision_id, (None, None))[0],
            execution_mode=profile_details.get(run.profile_revision_id, (None, None))[1],
        )
        for run in processing_runs
    )
    jobs.sort(key=lambda job: (job.created_at, job.id), reverse=True)
    page = page_of(jobs, limit, lambda job: (job.created_at, job.id))
    return JobList(
        jobs=page.rows, total=total, next_cursor=page.next_cursor, has_more=page.has_more
    )


@router.get("/summary", response_model=JobSummary)
async def job_summary(
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> JobSummary:
    """Count processing work that needs attention without paging mixed jobs."""

    active = await session.scalar(
        select(func.count(ProcessingRun.id)).where(
            ProcessingRun.workspace_id == principal.workspace_id,
            ProcessingRun.state.in_(_ACTIVE_RUN_STATES),
        )
    )
    waiting_count, oldest_waiting_at = (
        await session.execute(
            select(func.count(ProcessingRun.id), func.min(ProcessingRun.created_at)).where(
                ProcessingRun.workspace_id == principal.workspace_id,
                ProcessingRun.state == "waiting_external",
            )
        )
    ).one()
    failed_runs = await session.scalar(
        select(func.count(ProcessingRun.id)).where(
            ProcessingRun.workspace_id == principal.workspace_id,
            ProcessingRun.state == "failed_permanent",
        )
    )
    dead_letters = await session.scalar(
        select(func.count(OutboxEvent.id)).where(
            OutboxEvent.workspace_id == principal.workspace_id,
            OutboxEvent.state == "dead_letter",
        )
    )
    profile_rows = (
        await session.execute(
            select(
                ProcessingProfile.id,
                ProcessingProfile.display_name,
                func.count(ProcessingRun.id),
                func.min(ProcessingRun.created_at),
            )
            .join(
                ProcessingProfileRevision,
                ProcessingProfileRevision.profile_id == ProcessingProfile.id,
            )
            .join(
                ProcessingRun,
                ProcessingRun.profile_revision_id == ProcessingProfileRevision.id,
            )
            .where(
                ProcessingProfile.workspace_id == principal.workspace_id,
                ProcessingProfileRevision.workspace_id == principal.workspace_id,
                ProcessingRun.workspace_id == principal.workspace_id,
                ProcessingRun.state == "waiting_external",
            )
            .group_by(ProcessingProfile.id, ProcessingProfile.display_name)
            .order_by(
                func.count(ProcessingRun.id).desc(),
                ProcessingProfile.display_name,
                ProcessingProfile.id,
            )
        )
    ).all()
    waiting_external_profiles = [
        JobProfileSummary(
            profile_name=profile_name,
            count=count,
            oldest_at=oldest_at,
        )
        for _profile_id, profile_name, count, oldest_at in profile_rows
        if oldest_at is not None
    ]
    return JobSummary(
        active=int(active or 0),
        waiting_external=int(waiting_count or 0),
        oldest_waiting_external_at=oldest_waiting_at,
        failed=int(failed_runs or 0) + int(dead_letters or 0),
        waiting_external_profiles=waiting_external_profiles,
    )


@router.get("/{job_id}/attempts", response_model=DeliveryAttemptList)
async def list_delivery_attempts(
    job_id: uuid.UUID,
    principal: PrincipalDependency,
    session: DatabaseSession,
    limit: int = Query(default=100, ge=1, le=500),
) -> DeliveryAttemptList:
    event = await session.scalar(
        select(OutboxEvent.id).where(
            OutboxEvent.id == job_id,
            OutboxEvent.workspace_id == principal.workspace_id,
        )
    )
    if event is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    attempts = list(
        (
            await session.scalars(
                select(OutboxDeliveryAttempt)
                .where(
                    OutboxDeliveryAttempt.workspace_id == principal.workspace_id,
                    OutboxDeliveryAttempt.outbox_event_id == job_id,
                )
                .order_by(
                    OutboxDeliveryAttempt.retry_generation.desc(),
                    OutboxDeliveryAttempt.attempt_number.desc(),
                )
                .limit(limit)
            )
        ).all()
    )
    return DeliveryAttemptList(
        attempts=[
            DeliveryAttemptView(
                id=attempt.id,
                retry_generation=attempt.retry_generation,
                attempt_number=attempt.attempt_number,
                state=attempt.state,
                failure_code=attempt.failure_code,
                failure_detail=attempt.failure_detail,
                claimed_at=attempt.claimed_at,
                published_at=attempt.published_at,
                started_at=attempt.started_at,
                heartbeat_at=attempt.heartbeat_at,
                completed_at=attempt.completed_at,
            )
            for attempt in attempts
        ]
    )


@router.post("/{job_id}/retry", response_model=JobView)
async def retry_job(
    job_id: uuid.UUID,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        min_length=8,
        max_length=200,
    ),
) -> JobView:
    existing = await session.scalar(
        select(OutboxEvent.id).where(
            OutboxEvent.id == job_id,
            OutboxEvent.workspace_id == principal.workspace_id,
        )
    )
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    if idempotency_key is None:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Idempotency-Key is required for manual delivery retry",
        )
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key=f"outbox-event:{job_id}:manual-retry",
        idempotency_key=idempotency_key,
        http_method="POST",
        request_path=f"/api/v1/jobs/{job_id}/retry",
        digest=request_digest(str(job_id).encode()),
    )
    if attempt.replay_body is not None:
        return JobView.model_validate(attempt.replay_body)
    event = await session.scalar(
        select(OutboxEvent)
        .where(
            OutboxEvent.id == job_id,
            OutboxEvent.workspace_id == principal.workspace_id,
        )
        .with_for_update()
    )
    if event is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Job not found")
    if event.state != "dead_letter":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only a dead-lettered delivery can be manually retried",
        )
    if event.topic == "embedding.index" and isinstance(
        event.payload.get("projection_build_id"), str
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "An embedding projection cannot be repaired by replaying one delivery; "
                "activate or rebuild the revision to start a fresh generation"
            ),
        )
    prior_generation = event.retry_generation
    prior_attempts = event.attempts
    now = datetime.now(UTC)
    await session.execute(
        update(OutboxDeliveryAttempt)
        .where(
            OutboxDeliveryAttempt.workspace_id == principal.workspace_id,
            OutboxDeliveryAttempt.outbox_event_id == event.id,
            OutboxDeliveryAttempt.state.in_({"claimed", "published", "running"}),
        )
        .values(
            state="interrupted",
            failure_code="manual_retry_replaced_delivery",
            failure_detail="A manual retry replaced this unfinished delivery attempt.",
            completed_at=now,
        )
    )
    event.retry_generation += 1
    event.attempts = 0
    event.state = "pending"
    event.available_at = now
    event.locked_until = None
    event.published_at = None
    event.current_delivery_attempt_id = None
    event.last_error_code = None
    event.last_error = None
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action="outbox_event.manual_retry",
            subject_type="outbox_event",
            subject_id=event.id,
            detail={
                "prior_generation": prior_generation,
                "prior_attempts": prior_attempts,
                "retry_generation": event.retry_generation,
            },
            occurred_at=now,
        )
    )
    response = _event_view(event)
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="outbox_event",
        resource_id=event.id,
    )
    await session.commit()
    return response
