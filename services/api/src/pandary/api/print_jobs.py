from __future__ import annotations

import hashlib
import json
import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Any, Literal, cast

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from pandary.db.models import (
    AuditEvent,
    Device,
    Label,
    LabelTemplateRevision,
    Node,
    NodeCode,
    NodeKind,
    PrintAgent,
    PrintAttempt,
    PrinterMediaProfile,
    PrinterProfile,
    PrintingPolicy,
    PrintJob,
)
from pandary.dependencies import CsrfPrincipal, DatabaseSession, PrincipalDependency
from pandary.label_payload import compact_label_payload, printed_label_payload
from pandary_printer_catalog import load_catalog

agents_router = APIRouter(prefix="/print-agents", tags=["printing"])
jobs_router = APIRouter(prefix="/print-jobs", tags=["printing"])

JobState = Literal[
    "queued",
    "waiting_for_printer",
    "claimed",
    "preparing",
    "connecting",
    "sending",
    "awaiting_completion",
    "printed",
    "needs_attention",
    "outcome_unknown",
    "cancelled",
]

_CANCELLABLE_TOMBSTONED_LABEL_JOB_STATES = frozenset(
    {"queued", "waiting_for_printer", "claimed", "preparing", "connecting"}
)
_TOMBSTONED_LABEL_ERROR_CODE = "node_tombstoned"
_TOMBSTONED_LABEL_ERROR_DETAIL = "The labelled record was deleted before printing began."


class PrintAgentRegister(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    display_name: str = Field(min_length=1, max_length=160)
    catalog_revision: str = Field(min_length=1, max_length=160)
    supported_driver_keys: list[str] = Field(default_factory=list, max_length=100)
    capabilities: dict[str, object] = Field(default_factory=dict)


class PrintAgentView(BaseModel):
    id: uuid.UUID
    device_id: uuid.UUID
    display_name: str
    catalog_revision: str
    supported_driver_keys: list[str]
    capabilities: dict[str, Any]
    status: str
    last_seen_at: datetime | None
    revoked_at: datetime | None
    created_at: datetime
    updated_at: datetime


class PrintJobCreate(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    client_operation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    label_id: uuid.UUID
    printer_profile_id: uuid.UUID | None = None
    copies: int | None = Field(default=None, ge=1, le=100)


class TestPrintJobCreate(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    client_operation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    printer_profile_id: uuid.UUID


class PrintJobView(BaseModel):
    id: uuid.UUID
    label_id: uuid.UUID | None
    printer_profile_id: uuid.UUID | None
    target_agent_id: uuid.UUID | None
    client_operation_id: uuid.UUID
    kind: str
    copies: int
    state: JobState
    document_snapshot: dict[str, Any]
    template_snapshot: dict[str, Any]
    media_snapshot: dict[str, Any]
    profile_snapshot: dict[str, Any]
    content_sha256: str
    attempt_count: int
    printed_at: datetime | None
    last_error_code: str | None
    last_error_detail: str | None
    created_at: datetime
    updated_at: datetime


class PrintJobPage(BaseModel):
    jobs: list[PrintJobView]


class ClaimedPrintJob(BaseModel):
    job: PrintJobView
    lease_token: uuid.UUID
    lease_expires_at: datetime


class PrintJobClaimRequest(BaseModel):
    limit: int = Field(default=5, ge=1, le=20)
    lease_seconds: int = Field(default=180, ge=30, le=900)


class PrintAttemptStart(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    lease_token: uuid.UUID
    driver_key: str = Field(min_length=1, max_length=160)
    driver_version: str = Field(min_length=1, max_length=80)


class PrintAttemptTransition(BaseModel):
    lease_token: uuid.UUID
    state: Literal["connecting", "sending", "awaiting_completion"]


class PrintAttemptFinish(BaseModel):
    lease_token: uuid.UUID
    state: Literal["printed", "failed", "outcome_unknown"]
    bytes_sent: int = Field(default=0, ge=0)
    completion_confidence: Literal["none", "transport_ack", "printer_ack", "assumed"] = "none"
    retryable: bool = False
    error_code: str | None = Field(default=None, max_length=120)
    error_detail: str | None = Field(default=None, max_length=4000)
    diagnostics: dict[str, object] = Field(default_factory=dict)


class PrintAttemptView(BaseModel):
    id: uuid.UUID
    job_id: uuid.UUID
    agent_id: uuid.UUID | None
    sequence: int
    state: str
    driver_key: str
    driver_version: str
    started_at: datetime
    finished_at: datetime | None
    bytes_sent: int
    completion_confidence: str
    error_code: str | None
    error_detail: str | None
    diagnostics: dict[str, Any]


def _agent_view(value: PrintAgent) -> PrintAgentView:
    return PrintAgentView(
        id=value.id,
        device_id=value.device_id,
        display_name=value.display_name,
        catalog_revision=value.catalog_revision,
        supported_driver_keys=[str(item) for item in value.supported_driver_keys],
        capabilities=value.capabilities,
        status=value.status,
        last_seen_at=value.last_seen_at,
        revoked_at=value.revoked_at,
        created_at=value.created_at,
        updated_at=value.updated_at,
    )


def _job_view(value: PrintJob) -> PrintJobView:
    return PrintJobView(
        id=value.id,
        label_id=value.label_id,
        printer_profile_id=value.printer_profile_id,
        target_agent_id=value.target_agent_id,
        client_operation_id=value.client_operation_id,
        kind=value.kind,
        copies=value.copies,
        state=cast(JobState, value.state),
        document_snapshot=value.document_snapshot,
        template_snapshot=value.template_snapshot,
        media_snapshot=value.media_snapshot,
        profile_snapshot=value.profile_snapshot,
        content_sha256=value.content_sha256,
        attempt_count=value.attempt_count,
        printed_at=value.printed_at,
        last_error_code=value.last_error_code,
        last_error_detail=value.last_error_detail,
        created_at=value.created_at,
        updated_at=value.updated_at,
    )


def _attempt_view(value: PrintAttempt) -> PrintAttemptView:
    return PrintAttemptView(
        id=value.id,
        job_id=value.job_id,
        agent_id=value.agent_id,
        sequence=value.sequence,
        state=value.state,
        driver_key=value.driver_key,
        driver_version=value.driver_version,
        started_at=value.started_at,
        finished_at=value.finished_at,
        bytes_sent=value.bytes_sent,
        completion_confidence=value.completion_confidence,
        error_code=value.error_code,
        error_detail=value.error_detail,
        diagnostics=value.diagnostics,
    )


def _audit(
    session: DatabaseSession,
    *,
    principal: PrincipalDependency,
    action: str,
    subject_type: str,
    subject_id: uuid.UUID,
    detail: dict[str, object],
) -> None:
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action=action,
            subject_type=subject_type,
            subject_id=subject_id,
            detail=detail,
            occurred_at=datetime.now(UTC),
        )
    )


async def _load_owned_agent(
    session: DatabaseSession,
    principal: PrincipalDependency,
    agent_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> PrintAgent:
    if principal.device_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="This session is not associated with a registered device",
        )
    query = select(PrintAgent).where(
        PrintAgent.id == agent_id,
        PrintAgent.workspace_id == principal.workspace_id,
        PrintAgent.device_id == principal.device_id,
        PrintAgent.revoked_at.is_(None),
    )
    if for_update:
        query = query.with_for_update()
    value = await session.scalar(query)
    if value is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Print agent not found")
    return value


async def _load_job(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> PrintJob:
    query = select(PrintJob).where(
        PrintJob.id == job_id,
        PrintJob.workspace_id == workspace_id,
    )
    if for_update:
        query = query.with_for_update()
    value = await session.scalar(query)
    if value is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Print job not found")
    return value


def _catalog_model(model_key: str) -> dict[str, Any]:
    model = next(
        (value for value in load_catalog()["models"] if value["key"] == model_key),
        None,
    )
    if model is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Printer profile references a model missing from this catalogue revision",
        )
    return cast(dict[str, Any], model)


def _driver_key(model: Mapping[str, Any]) -> str:
    protocol = cast(Mapping[str, object], model["protocol"])
    family = str(protocol["family"])
    variant = protocol.get("variant")
    return family if variant in {None, ""} else f"{family}:{variant}"


async def _media_snapshot(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    profile: PrinterProfile,
) -> dict[str, object]:
    if profile.media_profile_id is not None:
        media = await session.scalar(
            select(PrinterMediaProfile).where(
                PrinterMediaProfile.id == profile.media_profile_id,
                PrinterMediaProfile.workspace_id == workspace_id,
            )
        )
        if media is None:
            return {}
        return {
            "source": "custom",
            "key": media.stable_key,
            "name": media.display_name,
            "media_type": media.media_type,
            "shape": media.shape,
            "width_mm": float(media.width_mm),
            "height_mm": None if media.height_mm is None else float(media.height_mm),
            "gap_mm": float(media.gap_mm),
            "rotation": media.preferred_rotation,
        }
    if profile.catalog_media_key is not None:
        preset = next(
            (
                value
                for value in load_catalog()["media_presets"]
                if value["key"] == profile.catalog_media_key
            ),
            None,
        )
        return {} if preset is None else {"source": "catalog", **preset}
    return {}


@dataclass(frozen=True)
class ResolvedPrintConfiguration:
    profile: PrinterProfile | None
    agent: PrintAgent | None
    copies: int
    template_snapshot: dict[str, object]
    media_snapshot: dict[str, object]
    profile_snapshot: dict[str, object]


async def resolve_print_job_configuration(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    requested_profile_id: uuid.UUID | None,
    requested_copies: int | None,
) -> ResolvedPrintConfiguration:
    policy = await session.scalar(
        select(PrintingPolicy).where(PrintingPolicy.workspace_id == workspace_id)
    )
    if policy is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Workspace printing policy is not initialized",
        )
    profile_id = requested_profile_id or policy.default_profile_id
    profile = None
    if profile_id is not None:
        profile = await session.scalar(
            select(PrinterProfile).where(
                PrinterProfile.id == profile_id,
                PrinterProfile.workspace_id == workspace_id,
                PrinterProfile.lifecycle_state == "active",
            )
        )
        if profile is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Active printer profile not found",
            )

    template_key = profile.default_template_key if profile else policy.default_template_key
    template_revision = (
        profile.default_template_revision if profile else policy.default_template_revision
    )
    template = await session.scalar(
        select(LabelTemplateRevision).where(
            LabelTemplateRevision.workspace_id == workspace_id,
            LabelTemplateRevision.stable_key == template_key,
            LabelTemplateRevision.revision == template_revision,
            LabelTemplateRevision.lifecycle_state == "active",
        )
    )
    if template is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The selected label template revision is not active",
        )

    template_snapshot = {
        "key": template.stable_key,
        "revision": template.revision,
        "display_name": template.display_name,
        "specification": template.specification,
    }
    agent = None
    media_snapshot: dict[str, object] = {}
    profile_snapshot: dict[str, object] = {}
    if profile is not None:
        model = _catalog_model(profile.catalog_model_key)
        media_snapshot = await _media_snapshot(session, workspace_id, profile)
        profile_snapshot = {
            "id": str(profile.id),
            "version": profile.version,
            "display_name": profile.display_name,
            "catalog_revision": profile.catalog_revision,
            "catalog_model_key": profile.catalog_model_key,
            "protocol_family": model["protocol"]["family"],
            "protocol_variant": model["protocol"]["variant"],
            "driver_key": _driver_key(model),
            "geometry": model["geometry"],
            "image_pipeline": model["image_pipeline"],
            "setting_overrides": profile.setting_overrides,
        }
        if profile.assigned_agent_id is not None:
            agent = await session.scalar(
                select(PrintAgent).where(
                    PrintAgent.id == profile.assigned_agent_id,
                    PrintAgent.workspace_id == workspace_id,
                    PrintAgent.revoked_at.is_(None),
                )
            )
    return ResolvedPrintConfiguration(
        profile=profile,
        agent=agent,
        copies=requested_copies or policy.default_copies,
        template_snapshot=template_snapshot,
        media_snapshot=media_snapshot,
        profile_snapshot=profile_snapshot,
    )


async def _resolve_label_document(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    label: Label | None,
) -> dict[str, object]:
    node_name: str | None = None
    kind_name: str | None = None
    node_code: str | None = None
    if label is not None and label.node_id is not None:
        row = (
            await session.execute(
                select(Node, NodeKind)
                .join(NodeKind, NodeKind.id == Node.kind_id)
                .where(
                    Node.id == label.node_id,
                    Node.workspace_id == workspace_id,
                    Node.deleted_at.is_(None),
                    NodeKind.workspace_id == workspace_id,
                )
                # Print creation and tombstoning serialize on the record rather
                # than allowing a frozen label snapshot for a deleted record.
                .with_for_update(of=Node)
            )
        ).one_or_none()
        if row is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The label is bound to a deleted record",
            )
        node, kind = row
        node_name = node.provisional_name
        kind_name = kind.display_name
        # Read the record's code under the same record lock that froze the label
        # snapshot, so a concurrent re-code cannot split the printed document.
        node_code = await session.scalar(
            select(NodeCode.code).where(
                NodeCode.workspace_id == workspace_id,
                NodeCode.node_id == node.id,
                NodeCode.state == "current",
            )
        )
    return (
        {
            "schema_version": 1,
            "label_id": str(label.id),
            "payload": printed_label_payload(label.token, label.payload_version),
            "human_code": label.human_code,
            "code": node_code,
            "name": node_name,
            "kind": kind_name,
            "breadcrumb": [],
        }
        if label is not None
        else {
            "schema_version": 1,
            "label_id": None,
            "payload": compact_label_payload(uuid.UUID(int=0)),
            "human_code": "TEST0-00000-0",
            "code": None,
            "name": "Pandary test label",
            "kind": "Printer setup",
            "breadcrumb": [],
        }
    )


async def _resolve_job_snapshots(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    label: Label | None,
    requested_profile_id: uuid.UUID | None,
    requested_copies: int | None,
) -> tuple[
    PrinterProfile | None,
    PrintAgent | None,
    int,
    dict[str, object],
    dict[str, object],
    dict[str, object],
    dict[str, object],
]:
    configuration = await resolve_print_job_configuration(
        session,
        workspace_id=workspace_id,
        requested_profile_id=requested_profile_id,
        requested_copies=requested_copies,
    )
    document = await _resolve_label_document(
        session,
        workspace_id=workspace_id,
        label=label,
    )
    return (
        configuration.profile,
        configuration.agent,
        configuration.copies,
        document,
        configuration.template_snapshot,
        configuration.media_snapshot,
        configuration.profile_snapshot,
    )


async def enqueue_label_print_job(
    session: DatabaseSession,
    *,
    principal: PrincipalDependency,
    label: Label,
    job_id: uuid.UUID,
    client_operation_id: uuid.UUID,
    printer_profile_id: uuid.UUID | None = None,
    copies: int | None = None,
    configuration: ResolvedPrintConfiguration | None = None,
) -> PrintJob:
    if configuration is None:
        configuration = await resolve_print_job_configuration(
            session,
            workspace_id=principal.workspace_id,
            requested_profile_id=printer_profile_id,
            requested_copies=copies,
        )
    document = await _resolve_label_document(
        session,
        workspace_id=principal.workspace_id,
        label=label,
    )
    profile = configuration.profile
    agent = configuration.agent
    resolved_copies = configuration.copies
    template_snapshot = configuration.template_snapshot
    media_snapshot = configuration.media_snapshot
    profile_snapshot = configuration.profile_snapshot
    driver_key = str(profile_snapshot.get("driver_key") or "")
    supported = agent is not None and driver_key in {
        str(value) for value in agent.supported_driver_keys
    }
    ready = profile is not None and bool(media_snapshot) and supported
    snapshot = {
        "document": document,
        "template": template_snapshot,
        "media": media_snapshot,
        "profile": profile_snapshot,
        "copies": resolved_copies,
    }
    value = PrintJob(
        id=job_id,
        workspace_id=principal.workspace_id,
        label_id=label.id,
        printer_profile_id=None if profile is None else profile.id,
        target_agent_id=None if agent is None else agent.id,
        created_by_account_id=principal.account_id,
        created_by_device_id=principal.device_id,
        client_operation_id=client_operation_id,
        kind="label",
        copies=resolved_copies,
        state="queued" if ready else "waiting_for_printer",
        document_snapshot=document,
        template_snapshot=template_snapshot,
        media_snapshot=media_snapshot,
        profile_snapshot=profile_snapshot,
        content_sha256=hashlib.sha256(
            json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        last_error_code=None if ready else "printer_configuration_incomplete",
        last_error_detail=(
            None if ready else "Choose a printer, loaded media, and a compatible print agent."
        ),
    )
    session.add(value)
    return value


async def _cancel_tombstoned_label_jobs(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    actor_account_id: uuid.UUID,
    device_id: uuid.UUID | None,
    node_id: uuid.UUID,
    jobs: list[PrintJob],
) -> int:
    """Cancel work which has not crossed the printer-send authorization boundary."""

    if not jobs:
        return 0
    now = datetime.now(UTC)
    for job in jobs:
        attempt = await session.scalar(
            select(PrintAttempt)
            .where(
                PrintAttempt.workspace_id == workspace_id,
                PrintAttempt.job_id == job.id,
                PrintAttempt.finished_at.is_(None),
            )
            .order_by(PrintAttempt.sequence.desc())
            .limit(1)
            .with_for_update()
        )
        job.state = "cancelled"
        job.lease_token = None
        job.lease_expires_at = None
        job.last_error_code = _TOMBSTONED_LABEL_ERROR_CODE
        job.last_error_detail = _TOMBSTONED_LABEL_ERROR_DETAIL
        if attempt is not None:
            attempt.state = "failed"
            attempt.finished_at = now
            attempt.error_code = _TOMBSTONED_LABEL_ERROR_CODE
            attempt.error_detail = _TOMBSTONED_LABEL_ERROR_DETAIL
        session.add(
            AuditEvent(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                actor_account_id=actor_account_id,
                device_id=device_id,
                action="print_job.cancelled_for_tombstone",
                subject_type="print_job",
                subject_id=job.id,
                detail={"node_id": str(node_id), "reason": _TOMBSTONED_LABEL_ERROR_CODE},
                occurred_at=now,
            )
        )
    return len(jobs)


async def cancel_tombstoned_node_print_jobs(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    actor_account_id: uuid.UUID,
    device_id: uuid.UUID | None,
    node_id: uuid.UUID,
) -> int:
    """Cancel eligible label jobs while the tombstoned node row is locked."""

    jobs = list(
        await session.scalars(
            select(PrintJob)
            .join(
                Label,
                (Label.id == PrintJob.label_id) & (Label.workspace_id == PrintJob.workspace_id),
            )
            .where(
                PrintJob.workspace_id == workspace_id,
                Label.node_id == node_id,
                PrintJob.state.in_(_CANCELLABLE_TOMBSTONED_LABEL_JOB_STATES),
            )
            .with_for_update(of=PrintJob)
        )
    )
    return await _cancel_tombstoned_label_jobs(
        session,
        workspace_id=workspace_id,
        actor_account_id=actor_account_id,
        device_id=device_id,
        node_id=node_id,
        jobs=jobs,
    )


async def _cancel_deleted_node_jobs_for_agent(
    session: DatabaseSession,
    *,
    principal: PrincipalDependency,
    agent_id: uuid.UUID,
) -> int:
    """Sweep legacy queue work before an agent can claim it.

    This is defensive for jobs created before the tombstone transition had its
    cancellation hook; normal tombstoning cancels all eligible jobs directly.
    """

    rows = (
        await session.execute(
            select(PrintJob, Label.node_id)
            .join(
                Label,
                (Label.id == PrintJob.label_id) & (Label.workspace_id == PrintJob.workspace_id),
            )
            .join(
                Node,
                (Node.id == Label.node_id) & (Node.workspace_id == Label.workspace_id),
            )
            .where(
                PrintJob.workspace_id == principal.workspace_id,
                PrintJob.target_agent_id == agent_id,
                PrintJob.state.in_(_CANCELLABLE_TOMBSTONED_LABEL_JOB_STATES),
                Node.deleted_at.is_not(None),
            )
            .with_for_update(of=PrintJob, skip_locked=True)
        )
    ).all()
    cancelled = 0
    for job, node_id in rows:
        cancelled += await _cancel_tombstoned_label_jobs(
            session,
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            node_id=node_id,
            jobs=[job],
        )
    return cancelled


async def _lock_live_label_node_for_send(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    job_id: uuid.UUID,
) -> None:
    """Authorize the irreversible send boundary against the live node row."""

    node_id = await session.scalar(
        select(Label.node_id)
        .join(
            PrintJob,
            (PrintJob.label_id == Label.id) & (PrintJob.workspace_id == Label.workspace_id),
        )
        .where(
            PrintJob.id == job_id,
            PrintJob.workspace_id == workspace_id,
            Label.workspace_id == workspace_id,
        )
    )
    if node_id is None:
        return
    node = await session.scalar(
        select(Node.id)
        .where(
            Node.id == node_id,
            Node.workspace_id == workspace_id,
            Node.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if node is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The labelled record was deleted before printing began",
        )


@agents_router.get("", response_model=list[PrintAgentView])
async def list_print_agents(
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> list[PrintAgentView]:
    values = list(
        await session.scalars(
            select(PrintAgent)
            .where(PrintAgent.workspace_id == principal.workspace_id)
            .order_by(PrintAgent.display_name)
        )
    )
    return [_agent_view(value) for value in values]


@agents_router.post("/register", response_model=PrintAgentView)
async def register_print_agent(
    request: PrintAgentRegister,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> PrintAgentView:
    if principal.device_id is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Register this application session as a device before enabling printing",
        )
    device = await session.scalar(
        select(Device)
        .where(
            Device.id == principal.device_id,
            Device.workspace_id == principal.workspace_id,
            Device.account_id == principal.account_id,
        )
        .with_for_update(key_share=True)
        .execution_options(populate_existing=True)
    )
    if device is None or device.revoked_at is not None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Device revoked",
        )
    value = await session.scalar(
        select(PrintAgent)
        .where(
            PrintAgent.workspace_id == principal.workspace_id,
            PrintAgent.device_id == principal.device_id,
        )
        .with_for_update()
    )
    rebound_from_device_id: uuid.UUID | None = None
    if value is None:
        requested_agent_row = (
            await session.execute(
                select(PrintAgent, Device)
                .join(Device, Device.id == PrintAgent.device_id)
                .where(PrintAgent.id == request.id)
                .with_for_update()
            )
        ).one_or_none()
        if requested_agent_row is not None:
            requested_agent, previous_device = requested_agent_row
            if (
                requested_agent.workspace_id != principal.workspace_id
                or previous_device.account_id != principal.account_id
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Print agent identity is already registered",
                )
            if requested_agent.status == "revoked" or requested_agent.revoked_at is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Print agent is revoked",
                )
            value = requested_agent
            rebound_from_device_id = previous_device.id
            active_job_id = await session.scalar(
                select(PrintJob.id)
                .where(
                    PrintJob.workspace_id == principal.workspace_id,
                    PrintJob.target_agent_id == value.id,
                    PrintJob.state.in_(
                        {"claimed", "preparing", "connecting", "sending", "awaiting_completion"}
                    ),
                )
                .with_for_update()
            )
            if active_job_id is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Print agent has active work and cannot be rebound",
                )
            value.device_id = principal.device_id
    now = datetime.now(UTC)
    if value is None:
        value = PrintAgent(
            id=request.id,
            workspace_id=principal.workspace_id,
            device_id=principal.device_id,
            display_name=request.display_name.strip(),
            catalog_revision=request.catalog_revision,
            supported_driver_keys=sorted(set(request.supported_driver_keys)),
            capabilities=request.capabilities,
            status="online",
            last_seen_at=now,
        )
        session.add(value)
    else:
        if value.status == "revoked":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Print agent is revoked"
            )
        value.display_name = request.display_name.strip()
        value.catalog_revision = request.catalog_revision
        value.supported_driver_keys = [
            cast(object, item) for item in sorted(set(request.supported_driver_keys))
        ]
        value.capabilities = request.capabilities
        value.status = "online"
        value.last_seen_at = now
    if rebound_from_device_id is not None:
        _audit(
            session,
            principal=principal,
            action="print_agent.rebound",
            subject_type="print_agent",
            subject_id=value.id,
            detail={
                "previous_device_id": str(rebound_from_device_id),
                "current_device_id": str(principal.device_id),
            },
        )
    _audit(
        session,
        principal=principal,
        action="print_agent.registered",
        subject_type="print_agent",
        subject_id=value.id,
        detail={"catalog_revision": value.catalog_revision},
    )
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Print agent identity is already registered",
        ) from error
    await session.refresh(value)
    return _agent_view(value)


@agents_router.post("/{agent_id}/heartbeat", response_model=PrintAgentView)
async def heartbeat_print_agent(
    agent_id: uuid.UUID,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> PrintAgentView:
    value = await _load_owned_agent(session, principal, agent_id, for_update=True)
    value.status = "online"
    value.last_seen_at = datetime.now(UTC)
    await session.commit()
    await session.refresh(value)
    return _agent_view(value)


@jobs_router.get("", response_model=PrintJobPage)
async def list_print_jobs(
    principal: PrincipalDependency,
    session: DatabaseSession,
    state: JobState | None = None,
    limit: int = Query(default=100, ge=1, le=500),
) -> PrintJobPage:
    query = select(PrintJob).where(PrintJob.workspace_id == principal.workspace_id)
    if state is not None:
        query = query.where(PrintJob.state == state)
    values = list(await session.scalars(query.order_by(PrintJob.created_at.desc()).limit(limit)))
    return PrintJobPage(jobs=[_job_view(value) for value in values])


@jobs_router.post("", response_model=PrintJobView, status_code=status.HTTP_201_CREATED)
async def create_print_job(
    request: PrintJobCreate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> PrintJobView:
    existing = await session.scalar(
        select(PrintJob).where(
            PrintJob.workspace_id == principal.workspace_id,
            PrintJob.client_operation_id == request.client_operation_id,
        )
    )
    if existing is not None:
        if existing.label_id != request.label_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Print operation ID is already used for another label",
            )
        return _job_view(existing)
    label = await session.scalar(
        select(Label).where(
            Label.id == request.label_id,
            Label.workspace_id == principal.workspace_id,
            Label.status == "active",
        )
    )
    if label is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active label not found")
    value = await enqueue_label_print_job(
        session,
        principal=principal,
        label=label,
        job_id=request.id,
        client_operation_id=request.client_operation_id,
        printer_profile_id=request.printer_profile_id,
        copies=request.copies,
    )
    _audit(
        session,
        principal=principal,
        action="print_job.created",
        subject_type="print_job",
        subject_id=value.id,
        detail={"state": value.state, "copies": value.copies},
    )
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Print job or operation ID already exists",
        ) from error
    await session.refresh(value)
    return _job_view(value)


@jobs_router.post("/test", response_model=PrintJobView, status_code=status.HTTP_201_CREATED)
async def create_test_print_job(
    request: TestPrintJobCreate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> PrintJobView:
    existing = await session.scalar(
        select(PrintJob).where(
            PrintJob.workspace_id == principal.workspace_id,
            PrintJob.client_operation_id == request.client_operation_id,
        )
    )
    if existing is not None:
        if existing.kind != "test" or existing.printer_profile_id != request.printer_profile_id:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Print operation ID is already used for another job",
            )
        return _job_view(existing)
    (
        profile,
        agent,
        copies,
        document,
        template_snapshot,
        media_snapshot,
        profile_snapshot,
    ) = await _resolve_job_snapshots(
        session,
        workspace_id=principal.workspace_id,
        label=None,
        requested_profile_id=request.printer_profile_id,
        requested_copies=1,
    )
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Test print requires an active printer profile",
        )
    driver_key = str(profile_snapshot.get("driver_key") or "")
    supported = agent is not None and driver_key in {
        str(value) for value in agent.supported_driver_keys
    }
    ready = bool(media_snapshot) and supported
    snapshot = {
        "document": document,
        "template": template_snapshot,
        "media": media_snapshot,
        "profile": profile_snapshot,
        "copies": copies,
    }
    value = PrintJob(
        id=request.id,
        workspace_id=principal.workspace_id,
        label_id=None,
        printer_profile_id=profile.id,
        target_agent_id=None if agent is None else agent.id,
        created_by_account_id=principal.account_id,
        created_by_device_id=principal.device_id,
        client_operation_id=request.client_operation_id,
        kind="test",
        copies=1,
        state="queued" if ready else "waiting_for_printer",
        document_snapshot=document,
        template_snapshot=template_snapshot,
        media_snapshot=media_snapshot,
        profile_snapshot=profile_snapshot,
        content_sha256=hashlib.sha256(
            json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest(),
        last_error_code=None if ready else "printer_configuration_incomplete",
        last_error_detail=(
            None if ready else "Assign compatible media and an Android print agent first."
        ),
    )
    session.add(value)
    _audit(
        session,
        principal=principal,
        action="print_job.test_created",
        subject_type="print_job",
        subject_id=value.id,
        detail={"printer_profile_id": str(profile.id), "state": value.state},
    )
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Test print job or operation ID already exists",
        ) from error
    await session.refresh(value)
    return _job_view(value)


@jobs_router.post("/{job_id}/cancel", response_model=PrintJobView)
async def cancel_print_job(
    job_id: uuid.UUID,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> PrintJobView:
    value = await _load_job(session, principal.workspace_id, job_id, for_update=True)
    if value.state in {"sending", "awaiting_completion", "printed", "outcome_unknown"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This job may already have reached the printer and cannot be safely cancelled",
        )
    if value.state != "cancelled":
        value.state = "cancelled"
        value.lease_token = None
        value.lease_expires_at = None
        _audit(
            session,
            principal=principal,
            action="print_job.cancelled",
            subject_type="print_job",
            subject_id=value.id,
            detail={},
        )
        await session.commit()
        await session.refresh(value)
    return _job_view(value)


_WAITING_RECHECK_INTERVAL = timedelta(seconds=60)
_WAITING_RECHECK_BATCH = 10


async def _requeue_printable_waiting_jobs(
    session: DatabaseSession, *, workspace_id: uuid.UUID, now: datetime
) -> None:
    """Requeue parked jobs whose printer, media and agent are now configured.

    Each job is re-resolved at most once a minute; one that is still not printable
    moves to the back of the rotation.
    """

    waiting = list(
        await session.scalars(
            select(PrintJob)
            .where(
                PrintJob.workspace_id == workspace_id,
                PrintJob.state == "waiting_for_printer",
                PrintJob.updated_at <= now - _WAITING_RECHECK_INTERVAL,
            )
            .order_by(PrintJob.updated_at)
            .limit(_WAITING_RECHECK_BATCH)
            .with_for_update(skip_locked=True)
        )
    )
    for job in waiting:
        job.updated_at = now
        label = None
        if job.label_id is not None:
            label = await session.get(Label, job.label_id)
            if label is None:
                continue
        try:
            (
                profile,
                agent,
                copies,
                document,
                template_snapshot,
                media_snapshot,
                profile_snapshot,
            ) = await _resolve_job_snapshots(
                session,
                workspace_id=workspace_id,
                label=label,
                requested_profile_id=job.printer_profile_id,
                requested_copies=job.copies,
            )
        except HTTPException:
            continue
        driver_key = str(profile_snapshot.get("driver_key") or "")
        if (
            profile is None
            or agent is None
            or not media_snapshot
            or driver_key not in {str(value) for value in agent.supported_driver_keys}
        ):
            continue
        snapshot = {
            "document": document,
            "template": template_snapshot,
            "media": media_snapshot,
            "profile": profile_snapshot,
            "copies": copies,
        }
        job.printer_profile_id = profile.id
        job.target_agent_id = agent.id
        job.copies = copies
        job.document_snapshot = document
        job.template_snapshot = template_snapshot
        job.media_snapshot = media_snapshot
        job.profile_snapshot = profile_snapshot
        job.content_sha256 = hashlib.sha256(
            json.dumps(snapshot, sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        job.state = "queued"
        job.last_error_code = None
        job.last_error_detail = None


@agents_router.post("/{agent_id}/claim", response_model=list[ClaimedPrintJob])
async def claim_print_jobs(
    agent_id: uuid.UUID,
    request: PrintJobClaimRequest,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> list[ClaimedPrintJob]:
    agent = await _load_owned_agent(session, principal, agent_id, for_update=True)
    now = datetime.now(UTC)
    await _cancel_deleted_node_jobs_for_agent(
        session,
        principal=principal,
        agent_id=agent.id,
    )
    expired_jobs = list(
        await session.scalars(
            select(PrintJob)
            .where(
                PrintJob.workspace_id == principal.workspace_id,
                PrintJob.target_agent_id == agent.id,
                PrintJob.state.in_(
                    [
                        "claimed",
                        "preparing",
                        "connecting",
                        "sending",
                        "awaiting_completion",
                    ]
                ),
                PrintJob.lease_expires_at <= now,
            )
            .with_for_update(skip_locked=True)
        )
    )
    for job in expired_jobs:
        attempt = await session.scalar(
            select(PrintAttempt)
            .where(
                PrintAttempt.workspace_id == principal.workspace_id,
                PrintAttempt.job_id == job.id,
                PrintAttempt.finished_at.is_(None),
            )
            .order_by(PrintAttempt.sequence.desc())
            .limit(1)
            .with_for_update()
        )
        if job.state in {"sending", "awaiting_completion"}:
            job.state = "outcome_unknown"
            job.last_error_code = "print_lease_expired_after_send"
            job.last_error_detail = (
                "The print agent disconnected after sending may have begun. "
                "Confirm the physical label before reprinting."
            )
            if attempt is not None:
                attempt.state = "outcome_unknown"
                attempt.finished_at = now
                attempt.error_code = job.last_error_code
                attempt.error_detail = job.last_error_detail
        else:
            job.state = "queued" if job.attempt_count < 5 else "needs_attention"
            job.last_error_code = "print_lease_expired"
            job.last_error_detail = "The print agent stopped before label data was sent."
            if attempt is not None:
                attempt.state = "failed"
                attempt.finished_at = now
                attempt.error_code = job.last_error_code
                attempt.error_detail = job.last_error_detail
        job.lease_token = None
        job.lease_expires_at = None
    await _requeue_printable_waiting_jobs(session, workspace_id=principal.workspace_id, now=now)
    jobs = list(
        await session.scalars(
            select(PrintJob)
            .where(
                PrintJob.workspace_id == principal.workspace_id,
                PrintJob.target_agent_id == agent.id,
                PrintJob.state == "queued",
            )
            .order_by(PrintJob.created_at)
            .limit(request.limit)
            .with_for_update(skip_locked=True)
        )
    )
    claimed: list[ClaimedPrintJob] = []
    for job in jobs:
        lease_token = uuid.uuid4()
        lease_expires_at = now + timedelta(seconds=request.lease_seconds)
        job.state = "claimed"
        job.lease_token = lease_token
        job.lease_expires_at = lease_expires_at
        claimed.append(
            ClaimedPrintJob(
                job=_job_view(job),
                lease_token=lease_token,
                lease_expires_at=lease_expires_at,
            )
        )
    agent.status = "online"
    agent.last_seen_at = now
    await session.commit()
    return claimed


async def _validate_lease(
    session: DatabaseSession,
    principal: PrincipalDependency,
    job_id: uuid.UUID,
    lease_token: uuid.UUID,
) -> tuple[PrintJob, PrintAgent]:
    job = await _load_job(session, principal.workspace_id, job_id)
    if job.target_agent_id is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Job has no print agent")
    agent = await _load_owned_agent(
        session,
        principal,
        job.target_agent_id,
        for_update=True,
    )
    job = await _load_job(session, principal.workspace_id, job_id, for_update=True)
    if job.target_agent_id != agent.id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Print job agent changed")
    if (
        job.lease_token != lease_token
        or job.lease_expires_at is None
        or job.lease_expires_at <= datetime.now(UTC)
    ):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Print job lease expired")
    return job, agent


@jobs_router.post("/{job_id}/attempts", response_model=PrintAttemptView)
async def start_print_attempt(
    job_id: uuid.UUID,
    request: PrintAttemptStart,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> PrintAttemptView:
    job, agent = await _validate_lease(session, principal, job_id, request.lease_token)
    existing = await session.scalar(
        select(PrintAttempt).where(
            PrintAttempt.workspace_id == principal.workspace_id,
            PrintAttempt.id == request.id,
            PrintAttempt.job_id == job.id,
            PrintAttempt.agent_id == agent.id,
        )
    )
    if existing is not None:
        if (
            existing.driver_key != request.driver_key
            or existing.driver_version != request.driver_version
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Print attempt ID already has different driver metadata",
            )
        return _attempt_view(existing)
    if job.state != "claimed":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Job is not claimable")
    expected_driver = str(job.profile_snapshot.get("driver_key") or "")
    if request.driver_key != expected_driver:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Print agent selected a driver that does not match the frozen job profile",
        )
    job.attempt_count += 1
    job.state = "preparing"
    value = PrintAttempt(
        id=request.id,
        workspace_id=principal.workspace_id,
        job_id=job.id,
        agent_id=agent.id,
        sequence=job.attempt_count,
        state="started",
        driver_key=request.driver_key,
        driver_version=request.driver_version,
        started_at=datetime.now(UTC),
        bytes_sent=0,
        completion_confidence="none",
        diagnostics={},
    )
    session.add(value)
    await session.commit()
    await session.refresh(value)
    return _attempt_view(value)


@jobs_router.post("/{job_id}/attempts/{attempt_id}/state", response_model=PrintJobView)
async def transition_print_attempt(
    job_id: uuid.UUID,
    attempt_id: uuid.UUID,
    request: PrintAttemptTransition,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> PrintJobView:
    # Acquire the record lock before the job lock, matching tombstoning's node
    # then job order.  Once this succeeds, the send transition is the explicit
    # authorization boundary; a later tombstone will not resurrect/cancel it.
    if request.state == "sending":
        await _lock_live_label_node_for_send(
            session,
            workspace_id=principal.workspace_id,
            job_id=job_id,
        )
    job, agent = await _validate_lease(session, principal, job_id, request.lease_token)
    attempt = await session.scalar(
        select(PrintAttempt).where(
            PrintAttempt.workspace_id == principal.workspace_id,
            PrintAttempt.id == attempt_id,
            PrintAttempt.job_id == job.id,
            PrintAttempt.agent_id == agent.id,
            PrintAttempt.state == "started",
        )
    )
    if attempt is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Print attempt not found")
    if job.state == request.state:
        return _job_view(job)
    allowed = {
        "preparing": "connecting",
        "connecting": "sending",
        "sending": "awaiting_completion",
    }
    if allowed.get(job.state) != request.state:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Cannot move a print job from {job.state} to {request.state}",
        )
    job.state = request.state
    await session.commit()
    await session.refresh(job)
    return _job_view(job)


@jobs_router.post("/{job_id}/attempts/{attempt_id}/finish", response_model=PrintJobView)
async def finish_print_attempt(
    job_id: uuid.UUID,
    attempt_id: uuid.UUID,
    request: PrintAttemptFinish,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> PrintJobView:
    job = await _load_job(session, principal.workspace_id, job_id)
    if job.target_agent_id is None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Job has no print agent")
    agent = await _load_owned_agent(
        session,
        principal,
        job.target_agent_id,
        for_update=True,
    )
    job = await _load_job(session, principal.workspace_id, job_id, for_update=True)
    attempt = await session.scalar(
        select(PrintAttempt)
        .where(
            PrintAttempt.workspace_id == principal.workspace_id,
            PrintAttempt.id == attempt_id,
            PrintAttempt.job_id == job.id,
        )
        .with_for_update()
    )
    if attempt is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Print attempt not found")
    if attempt.agent_id is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Print attempt no longer has an owning agent",
        )
    if attempt.agent_id != agent.id:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Print job agent changed")
    if attempt.finished_at is not None:
        if attempt.state != request.state:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Print attempt already has a different terminal result",
            )
        return _job_view(job)
    if (
        job.target_agent_id != agent.id
        or job.lease_token != request.lease_token
        or job.lease_expires_at is None
        or job.lease_expires_at <= datetime.now(UTC)
    ):
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Print job lease expired")
    now = datetime.now(UTC)
    attempt.state = request.state
    attempt.finished_at = now
    attempt.bytes_sent = request.bytes_sent
    attempt.completion_confidence = request.completion_confidence
    attempt.error_code = request.error_code
    attempt.error_detail = request.error_detail
    attempt.diagnostics = request.diagnostics
    if request.state == "printed":
        job.state = "printed"
        job.printed_at = now
        job.last_error_code = None
        job.last_error_detail = None
    elif request.state == "outcome_unknown" or request.bytes_sent > 0:
        job.state = "outcome_unknown"
        job.last_error_code = request.error_code or "print_outcome_unknown"
        job.last_error_detail = request.error_detail
    elif request.retryable and job.attempt_count < 5:
        job.state = "queued"
        job.last_error_code = request.error_code
        job.last_error_detail = request.error_detail
    else:
        job.state = "needs_attention"
        job.last_error_code = request.error_code or "print_failed"
        job.last_error_detail = request.error_detail
    if job.kind == "test" and job.printer_profile_id is not None:
        profile = await session.scalar(
            select(PrinterProfile)
            .where(
                PrinterProfile.id == job.printer_profile_id,
                PrinterProfile.workspace_id == principal.workspace_id,
            )
            .with_for_update()
        )
        if profile is not None:
            profile.last_test_status = "passed" if job.state == "printed" else "failed"
            profile.last_tested_at = now
    job.lease_token = None
    job.lease_expires_at = None
    _audit(
        session,
        principal=principal,
        action=f"print_job.{job.state}",
        subject_type="print_job",
        subject_id=job.id,
        detail={
            "attempt": attempt.sequence,
            "bytes_sent": attempt.bytes_sent,
            "completion_confidence": attempt.completion_confidence,
        },
    )
    await session.commit()
    await session.refresh(job)
    return _job_view(job)


@jobs_router.get("/{job_id}/attempts", response_model=list[PrintAttemptView])
async def list_print_attempts(
    job_id: uuid.UUID,
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> list[PrintAttemptView]:
    await _load_job(session, principal.workspace_id, job_id)
    values = list(
        await session.scalars(
            select(PrintAttempt)
            .where(
                PrintAttempt.workspace_id == principal.workspace_id,
                PrintAttempt.job_id == job_id,
            )
            .order_by(PrintAttempt.sequence)
        )
    )
    return [_attempt_view(value) for value in values]
