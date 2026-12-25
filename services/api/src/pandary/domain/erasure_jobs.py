"""Driving one whole-Trash or automatic erasure job, one bounded batch at a time.

Each outbox delivery processes at most one batch and then queues the next
delivery, so progress is durable and a worker crash repeats at most one batch,
which is idempotent.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime, timedelta

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import ErasureJob, Node, OutboxEvent
from pandary.domain.erasure import erase_nodes
from pandary.domain.erasure_plan import (
    MAX_ERASURE_BATCH,
    ErasurePlan,
    ErasurePlanError,
)
from pandary.domain.operations import enqueue_outbox


def queue_job_run(session: AsyncSession, job: ErasureJob) -> None:
    enqueue_outbox(
        session,
        workspace_id=job.workspace_id,
        event_key=f"erasure-job:{job.id}:run:{job.done}:{job.run_retries}",
        topic="erasure.run",
        aggregate_type="erasure_job",
        aggregate_id=job.id,
        payload={"job_id": str(job.id)},
        priority=30,
    )


def create_erasure_job(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actor_account_id: uuid.UUID | None,
    source: str,
    digest: str | None = None,
    plan: ErasurePlan | None = None,
    total: int = 0,
    blocked: int = 0,
) -> ErasureJob:
    job = ErasureJob(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        actor_account_id=actor_account_id,
        source=source,
        state="queued" if total else "completed",
        digest=digest,
        planned=plan.planned() if plan is not None else [],
        done=0,
        total=total,
        blocked=blocked,
        completed_at=None if total else datetime.now(UTC),
    )
    session.add(job)
    return job


def _planned_entry(value: object) -> tuple[uuid.UUID, int]:
    if not isinstance(value, dict):
        raise ValueError("The erasure plan is damaged")
    return uuid.UUID(str(value["id"])), int(value["version"])


async def _run_planned_batch(
    session: AsyncSession,
    *,
    job: ErasureJob,
    now: datetime,
) -> None:
    entries = [_planned_entry(value) for value in job.planned]
    start = job.done
    chunk = entries[start : start + MAX_ERASURE_BATCH]
    if not chunk:
        job.state = "completed"
        job.completed_at = now
        return
    ids = [node_id for node_id, _ in chunk]
    rows = {
        node.id: node
        for node in (
            await session.scalars(
                select(Node).where(
                    Node.workspace_id == job.workspace_id,
                    Node.id.in_(ids),
                )
            )
        ).all()
    }
    valid: list[uuid.UUID] = []
    for node_id, version in chunk:
        node = rows.get(node_id)
        if node is None or node.purged_at is not None:
            continue
        if node.deleted_at is None or node.version != version:
            raise ErasurePlanError(
                "preview_changed",
                "The Trash changed since the preview; review it and confirm again",
            )
        valid.append(node_id)
    if valid:
        # A savepoint, so that a refused deletion can still be recorded.
        async with session.begin_nested():
            await erase_nodes(
                session,
                workspace_id=job.workspace_id,
                actor_account_id=job.actor_account_id,
                node_ids=valid,
                job_id=job.id,
                now=now,
            )
    job.done = start + len(chunk)
    if job.done >= job.total:
        job.state = "completed"
        job.completed_at = now
    else:
        queue_job_run(session, job)


async def _run_automatic_batch(
    session: AsyncSession,
    *,
    job: ErasureJob,
    now: datetime,
) -> None:
    async with session.begin_nested():
        result = await erase_nodes(
            session,
            workspace_id=job.workspace_id,
            actor_account_id=job.actor_account_id,
            node_ids=None,
            automatic_before=now,
            job_id=job.id,
            now=now,
        )
    job.done += result.records
    job.total = max(job.total, job.done)
    if result.records == 0 or job.done >= job.total:
        job.state = "completed"
        job.completed_at = now
    else:
        queue_job_run(session, job)


async def run_erasure_job_once(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    now: datetime | None = None,
) -> bool:
    """Process one batch of a job. Returns whether the job is still active."""

    moment = now or datetime.now(UTC)
    job = await session.scalar(
        select(ErasureJob)
        .where(ErasureJob.id == job_id, ErasureJob.workspace_id == workspace_id)
        .with_for_update()
    )
    if job is None or job.state in {"completed", "failed"}:
        return False
    if job.state == "queued":
        job.state = "running"
        job.started_at = moment
    try:
        if job.planned:
            await _run_planned_batch(session, job=job, now=moment)
        else:
            await _run_automatic_batch(session, job=job, now=moment)
    except ErasurePlanError as error:
        job.state = "failed"
        job.failure_code = error.code
        job.completed_at = moment
    return job.state == "running"


async def recover_stuck_erasure_jobs(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID | None = None,
    now: datetime | None = None,
    older_than: timedelta = timedelta(hours=1),
    maximum_retries: int = 3,
) -> list[uuid.UUID]:
    """Re-queue a job whose run event was lost, and fail it after three tries.

    A job is stuck when it is queued or running, has not been touched for an
    hour, and has no undelivered ``erasure.run`` event.  The job row is locked,
    so two callers cannot count the same retry.
    """

    moment = now or datetime.now(UTC)
    query = (
        select(ErasureJob)
        .where(
            ErasureJob.state.in_(("queued", "running")),
            ErasureJob.updated_at <= moment - older_than,
        )
        .order_by(ErasureJob.id)
        .with_for_update(skip_locked=True)
    )
    if workspace_id is not None:
        query = query.where(ErasureJob.workspace_id == workspace_id)
    jobs = list((await session.scalars(query)).all())
    recovered: list[uuid.UUID] = []
    for job in jobs:
        undelivered = await session.scalar(
            select(OutboxEvent.id)
            .where(
                OutboxEvent.aggregate_id == job.id,
                OutboxEvent.topic == "erasure.run",
                OutboxEvent.state.not_in(("completed", "dead_letter")),
            )
            .limit(1)
        )
        if undelivered is not None:
            continue
        if job.run_retries >= maximum_retries:
            job.state = "failed"
            job.failure_code = "erasure_run_lost"
            job.completed_at = moment
        else:
            job.run_retries += 1
            job.updated_at = moment
            queue_job_run(session, job)
        recovered.append(job.id)
    return recovered


__all__ = [
    "create_erasure_job",
    "queue_job_run",
    "recover_stuck_erasure_jobs",
    "run_erasure_job_once",
]
