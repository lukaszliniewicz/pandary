import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import or_, select
from sqlalchemy.exc import IntegrityError

from pandary.api.command_support import (
    command_context as _command_context,
)
from pandary.api.command_support import (
    command_http_exception as _command_http_exception,
)
from pandary.api.conflicts import assert_expected_version
from pandary.api.node_access import load_node as _load_node
from pandary.api.node_events import record_node_change as _record_node_change
from pandary.db.models import AuditEvent, Label, Node, PrintingPolicy
from pandary.dependencies import CsrfPrincipal, DatabaseSession, PrincipalDependency
from pandary.domain import node_commands as _commands
from pandary.domain.commands import CommandError
from pandary.domain.operations import (
    begin_idempotent_operation,
    complete_idempotent_operation,
    request_digest,
)
from pandary.label_payload import (
    CHECK_ALPHABET as CHECK_ALPHABET,
)
from pandary.label_payload import (
    COMPACT_PAYLOAD_PREFIX as COMPACT_PAYLOAD_PREFIX,
)
from pandary.label_payload import (
    COMPACT_TOKEN_LENGTH as COMPACT_TOKEN_LENGTH,
)
from pandary.label_payload import (
    CROCKFORD_ALPHABET as CROCKFORD_ALPHABET,
)
from pandary.label_payload import (
    compact_label_payload as compact_label_payload,
)
from pandary.label_payload import (
    human_label_code as human_label_code,
)
from pandary.label_payload import (
    parse_label_payload as parse_label_payload,
)
from pandary.label_payload import printed_label_payload

router = APIRouter(prefix="/labels", tags=["labels"])


class LabelCreate(BaseModel):
    id: uuid.UUID | None = None
    token: uuid.UUID | None = None
    node_id: uuid.UUID | None = None
    count: int = Field(default=1, ge=1, le=100)
    template_revision: str = Field(default="standard-v2", min_length=1, max_length=80)
    replace_active: bool = False
    print_mode: Literal["policy", "queue", "skip"] = "policy"


class LabelBind(BaseModel):
    node_id: uuid.UUID
    expected_node_version: int = Field(ge=1)
    replace_active: bool = False


class LabelMarkingUpdate(BaseModel):
    """Edit how the physical label is marked, without changing its identity."""

    operation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    expected_version: int = Field(ge=1)
    marking_method: Literal["unrecorded", "printed", "handwritten"]


class LabelView(BaseModel):
    id: uuid.UUID
    node_id: uuid.UUID | None
    token: uuid.UUID
    human_code: str
    payload: str
    template_revision: str
    marking_method: Literal["unrecorded", "printed", "handwritten"]
    version: int
    status: str
    created_at: datetime
    revoked_at: datetime | None


def _label_view(label: Label) -> LabelView:
    return LabelView(
        id=label.id,
        node_id=label.node_id,
        token=label.token,
        human_code=label.human_code,
        payload=printed_label_payload(label.token, label.payload_version),
        template_revision=label.template_revision,
        marking_method=label.marking_method,
        version=label.version,
        status=label.status,
        created_at=label.created_at,
        revoked_at=label.revoked_at,
    )


async def _revoke_active_for_node(
    session: DatabaseSession, workspace_id: uuid.UUID, node_id: uuid.UUID
) -> None:
    active = await session.scalar(
        select(Label)
        .where(
            Label.workspace_id == workspace_id,
            Label.node_id == node_id,
            Label.status == "active",
        )
        .with_for_update()
    )
    if active is not None:
        active.status = "revoked"
        active.revoked_at = datetime.now(UTC)
        await session.flush()


@router.post("", response_model=list[LabelView], status_code=status.HTTP_201_CREATED)
async def create_labels(
    request: LabelCreate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> list[LabelView]:
    node: Node | None = None
    if request.count != 1 and (
        request.node_id is not None or request.id is not None or request.token is not None
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Only server-allocated anonymous labels can be created in batches",
        )
    if request.id is not None or request.token is not None:
        supplied = [value for value in (request.id, request.token) if value is not None]
        matches = list(
            await session.scalars(
                select(Label).where(
                    Label.workspace_id == principal.workspace_id,
                    or_(Label.id.in_(supplied), Label.token.in_(supplied)),
                )
            )
        )
        if len(matches) > 1:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Client label ID and token refer to different labels",
            )
        if matches:
            existing = matches[0]
            same_identity = (request.id is None or request.id == existing.id) and (
                request.token is None or request.token == existing.token
            )
            if (
                not same_identity
                or existing.status != "active"
                or request.node_id != existing.node_id
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Client-allocated label identity is already in use",
                )
            return [_label_view(existing)]
    if request.node_id is not None:
        node = await _load_node(session, principal.workspace_id, request.node_id, for_update=True)
        active = await session.scalar(
            select(Label).where(
                Label.workspace_id == principal.workspace_id,
                Label.node_id == request.node_id,
                Label.status == "active",
            )
        )
        if active is not None and not request.replace_active:
            if (request.id is not None and active.id != request.id) or (
                request.token is not None and active.token != request.token
            ):
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="Node already has a different active label",
                )
            return [_label_view(active)]
        if active is not None:
            await _revoke_active_for_node(session, principal.workspace_id, request.node_id)

    labels: list[Label] = []
    for _ in range(request.count):
        token = request.token or uuid.uuid4()
        label = Label(
            id=request.id or uuid.uuid7(),
            workspace_id=principal.workspace_id,
            node_id=request.node_id,
            token=token,
            human_code=human_label_code(token),
            payload_version=2,
            template_revision=request.template_revision,
            status="active",
        )
        session.add(label)
        labels.append(label)
    if node is not None:
        node.version += 1
        _record_node_change(
            session,
            node=node,
            principal=principal,
            operation="label_bound",
            operation_id=uuid.uuid5(labels[0].id, "pandary:label-create-bind:v1"),
            changed_fields={"label_id": str(labels[0].id)},
        )
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action="labels.created",
            subject_type="node" if request.node_id is not None else "label_batch",
            subject_id=request.node_id,
            detail={"count": request.count},
            occurred_at=datetime.now(UTC),
        )
    )
    policy = await session.scalar(
        select(PrintingPolicy).where(PrintingPolicy.workspace_id == principal.workspace_id)
    )
    should_queue = request.print_mode == "queue" or (
        request.print_mode == "policy" and policy is not None and policy.on_label_create == "queue"
    )
    if should_queue:
        from pandary.api.print_jobs import (
            enqueue_label_print_job,
            resolve_print_job_configuration,
        )

        # Every label in this request shares one profile, template, media and
        # agent snapshot; resolve those once instead of repeating the queries.
        configuration = await resolve_print_job_configuration(
            session,
            workspace_id=principal.workspace_id,
            requested_profile_id=None,
            requested_copies=None,
        )
        for label in labels:
            await enqueue_label_print_job(
                session,
                principal=principal,
                label=label,
                job_id=uuid.uuid5(label.id, "pandary:auto-print-job:v1"),
                client_operation_id=uuid.uuid5(label.id, "pandary:auto-print-operation:v1"),
                configuration=configuration,
            )
    try:
        await session.commit()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Label identity already exists; allocate a new UUID before printing",
        ) from error
    return [_label_view(label) for label in labels]


@router.get("/{identifier}", response_model=LabelView)
async def resolve_label(
    identifier: str,
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> LabelView:
    normalized = identifier.strip()
    try:
        token = parse_label_payload(normalized)
    except ValueError:
        token = None
    query = select(Label).where(
        Label.workspace_id == principal.workspace_id,
        Label.status == "active",
    )
    query = (
        query.where(Label.token == token)
        if token is not None
        else query.where(Label.human_code == normalized.upper())
    )
    label = await session.scalar(query)
    if label is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Label not found")
    return _label_view(label)


@router.patch("/{label_id}/marking", response_model=LabelView)
async def update_label_marking(
    label_id: uuid.UUID,
    request: LabelMarkingUpdate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> LabelView:
    """Edit a label's physical marking without replacing its immutable code."""
    digest = request_digest(
        f"{label_id}:".encode() + request.model_dump_json(exclude={"operation_id"}).encode()
    )
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:label-marking-update",
        idempotency_key=str(request.operation_id),
        http_method="PATCH",
        request_path=f"/api/v1/labels/{label_id}/marking",
        digest=digest,
    )
    if attempt.replay_body is not None:
        return LabelView.model_validate(attempt.replay_body)

    # Match create_labels' node-then-label lock order to avoid a deadlock
    # when a label is being replaced while its physical marking is edited.
    existing = await session.scalar(
        select(Label).where(
            Label.id == label_id,
            Label.workspace_id == principal.workspace_id,
        )
    )
    if existing is None or existing.status != "active":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Active label not found",
        )
    previous_node_id = existing.node_id
    node = (
        await _load_node(session, principal.workspace_id, previous_node_id, for_update=True)
        if previous_node_id is not None
        else None
    )
    label = await session.scalar(
        select(Label)
        .where(Label.id == label_id, Label.workspace_id == principal.workspace_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if label is None or label.status != "active":
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Active label not found",
        )
    if label.node_id != previous_node_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Label association changed; reload before editing",
        )
    assert_expected_version(
        current_version=label.version,
        expected_version=request.expected_version,
    )
    if label.marking_method != request.marking_method:
        if node is not None:
            try:
                label, _outcome = await _commands.set_label_marking(
                    _command_context(
                        session,
                        principal,
                        operation_id=request.operation_id,
                    ),
                    node,
                    marking=request.marking_method,
                    label=label,
                )
            except CommandError as error:
                raise _command_http_exception(error) from error
        else:
            previous = label.marking_method
            label.marking_method = request.marking_method
            label.version += 1
            session.add(
                AuditEvent(
                    id=uuid.uuid7(),
                    workspace_id=principal.workspace_id,
                    actor_account_id=principal.account_id,
                    device_id=principal.device_id,
                    action="labels.marking_updated",
                    subject_type="label",
                    subject_id=label.id,
                    operation_id=request.operation_id,
                    detail={"previous": previous, "marking_method": request.marking_method},
                    occurred_at=datetime.now(UTC),
                )
            )

    response = _label_view(label)
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="label",
        resource_id=label.id,
    )
    await session.commit()
    return response


@router.post("/{label_id}/bind", response_model=LabelView)
async def bind_label(
    label_id: uuid.UUID,
    request: LabelBind,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> LabelView:
    # Node-first locking everywhere: read the label unlocked to learn its state,
    # lock the node, lock the label, then re-check the association.
    existing = await session.scalar(
        select(Label).where(
            Label.id == label_id,
            Label.workspace_id == principal.workspace_id,
        )
    )
    if existing is None or existing.status != "active":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active label not found")
    if existing.node_id is not None:
        if existing.node_id == request.node_id:
            return _label_view(existing)
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Label is already bound")
    previous_node_id = existing.node_id
    node = await _load_node(session, principal.workspace_id, request.node_id, for_update=True)
    label = await session.scalar(
        select(Label)
        .where(Label.id == label_id, Label.workspace_id == principal.workspace_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if label is None or label.status != "active":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Active label not found")
    if label.node_id != previous_node_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Label association changed; reload before binding",
        )
    assert_expected_version(
        current_version=node.version,
        expected_version=request.expected_node_version,
    )
    active = await session.scalar(
        select(Label).where(
            Label.workspace_id == principal.workspace_id,
            Label.node_id == node.id,
            Label.status == "active",
        )
    )
    if active is not None and not request.replace_active:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Node already has a label")
    if active is not None:
        await _revoke_active_for_node(session, principal.workspace_id, node.id)
    label.node_id = node.id
    node.version += 1
    _record_node_change(
        session,
        node=node,
        principal=principal,
        operation="label_bound",
        operation_id=uuid.uuid7(),
        changed_fields={"label_id": str(label.id)},
    )
    await session.commit()
    return _label_view(label)


@router.post("/{label_id}/revoke", response_model=LabelView)
async def revoke_label(
    label_id: uuid.UUID,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> LabelView:
    # Node-first locking everywhere, so a rebind cannot deadlock with a revoke.
    existing = await session.scalar(
        select(Label).where(
            Label.id == label_id,
            Label.workspace_id == principal.workspace_id,
        )
    )
    if existing is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Label not found")
    if existing.status != "active":
        return _label_view(existing)
    previous_node_id = existing.node_id
    node = (
        await _load_node(session, principal.workspace_id, previous_node_id, for_update=True)
        if previous_node_id is not None
        else None
    )
    label = await session.scalar(
        select(Label)
        .where(Label.id == label_id, Label.workspace_id == principal.workspace_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if label is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Label not found")
    if label.node_id != previous_node_id:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Label association changed; reload before revoking",
        )
    if label.status == "active":
        label.status = "revoked"
        label.revoked_at = datetime.now(UTC)
        if node is not None:
            node.version += 1
            _record_node_change(
                session,
                node=node,
                principal=principal,
                operation="label_revoked",
                operation_id=uuid.uuid5(label.id, "pandary:label-revoke:v1"),
                changed_fields={"label_id": str(label.id)},
            )
        await session.commit()
    return _label_view(label)
