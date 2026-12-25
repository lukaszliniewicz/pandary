import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Header, HTTPException, Query, status
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError

from pandary.api.command_support import (
    command_context as _command_context,
)
from pandary.api.command_support import (
    command_http_exception as _command_http_exception,
)
from pandary.api.command_support import (
    enqueue_subtree_if_requested as _enqueue_subtree_if_requested,
)
from pandary.api.conflicts import assert_expected_version
from pandary.api.node_access import assert_node_version as _assert_version
from pandary.api.node_access import load_node as _load_node
from pandary.api.node_events import record_node_change as _record_node_change
from pandary.api.node_models import (
    AttributeValueView as AttributeValueView,
)
from pandary.api.node_models import (
    BreadcrumbPart as BreadcrumbPart,
)
from pandary.api.node_models import (
    CropDerivativeStatusView as CropDerivativeStatusView,
)
from pandary.api.node_models import (
    DeletedNodePage as DeletedNodePage,
)
from pandary.api.node_models import (
    DeletedNodeView as DeletedNodeView,
)
from pandary.api.node_models import (
    FieldValueView as FieldValueView,
)
from pandary.api.node_models import (
    LabelView as LabelView,
)
from pandary.api.node_models import (
    NodeBookView as NodeBookView,
)
from pandary.api.node_models import (
    NodeCollectionsView as NodeCollectionsView,
)
from pandary.api.node_models import (
    NodeCollectionView as NodeCollectionView,
)
from pandary.api.node_models import (
    NodeCreate as NodeCreate,
)
from pandary.api.node_models import (
    NodeDetail as NodeDetail,
)
from pandary.api.node_models import (
    NodeEvidenceAttach as NodeEvidenceAttach,
)
from pandary.api.node_models import (
    NodeKindCreate as NodeKindCreate,
)
from pandary.api.node_models import (
    NodeKindLifecycleUpdate as NodeKindLifecycleUpdate,
)
from pandary.api.node_models import (
    NodeKindPatch as NodeKindPatch,
)
from pandary.api.node_models import (
    NodeKindView as NodeKindView,
)
from pandary.api.node_models import (
    NodeLineageEventView as NodeLineageEventView,
)
from pandary.api.node_models import (
    NodeLineageMemberView as NodeLineageMemberView,
)
from pandary.api.node_models import (
    NodeList as NodeList,
)
from pandary.api.node_models import (
    NodeListItem as NodeListItem,
)
from pandary.api.node_models import (
    NodeMove as NodeMove,
)
from pandary.api.node_models import (
    NodeObservationAppend as NodeObservationAppend,
)
from pandary.api.node_models import (
    NodeProcessingRunView as NodeProcessingRunView,
)
from pandary.api.node_models import (
    NodeProcessingSummary as NodeProcessingSummary,
)
from pandary.api.node_models import (
    NodeRepresentativeMediaUpdate as NodeRepresentativeMediaUpdate,
)
from pandary.api.node_models import (
    NodeUpdate as NodeUpdate,
)
from pandary.api.node_models import (
    ObservationMediaView as ObservationMediaView,
)
from pandary.api.node_models import (
    ObservationView as ObservationView,
)
from pandary.api.node_models import (
    TagValueView as TagValueView,
)
from pandary.api.node_models import (
    TaxonValueView as TaxonValueView,
)
from pandary.api.node_models import (
    TombstoneReceipt as TombstoneReceipt,
)
from pandary.api.node_models import (
    TranscriptHistoryEntryView as TranscriptHistoryEntryView,
)
from pandary.api.node_photo_order import router as node_photo_order_router
from pandary.api.node_reads import (
    _breadcrumb as _breadcrumb,
)
from pandary.api.node_reads import (
    _crop_derivative_status_view as _crop_derivative_status_view,
)
from pandary.api.node_reads import (
    _kind_view as _kind_view,
)
from pandary.api.node_reads import (
    _node_processing_run_view as _node_processing_run_view,
)
from pandary.api.node_reads import (
    _node_processing_summary as _node_processing_summary,
)
from pandary.api.node_reads import (
    node_detail as node_detail,
)
from pandary.api.pagination import (
    DEFAULT_PAGE_SIZE,
    CursorQuery,
    LimitQuery,
    decode_cursor,
    newest_first,
    page_of,
)
from pandary.api.processing_runs import NODE_PROCESSING_ACTIVE_STATES
from pandary.db.models import (
    AttributeDefinition,
    AuditEvent,
    ContainmentEvent,
    MediaAsset,
    Node,
    NodeFieldValue,
    NodeKind,
    NodeKindAttribute,
    NodeTombstone,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    ProcessingRun,
    TranscriptionJob,
)
from pandary.dependencies import (
    AdminCsrfPrincipal,
    AdminPrincipal,
    CsrfPrincipal,
    DatabaseSession,
    PrincipalDependency,
    SettingsDependency,
)
from pandary.domain import node_commands as _commands
from pandary.domain.commands import CommandError
from pandary.domain.containment import is_container
from pandary.domain.display_titles import resolve_display_titles
from pandary.domain.operations import (
    begin_idempotent_operation,
    complete_idempotent_operation,
    request_digest,
)
from pandary.domain.operations import (
    canonical_uuid_parameter as _canonical_uuid_parameter,
)
from pandary.domain.parts import LeftAs, lock_with_parts
from pandary.domain.projection import project_catalogue_node
from pandary.domain.record_codes import current_codes as _current_codes
from pandary.domain.requests import make_request
from pandary.media.derivatives import media_is_valid_representative
from pandary.processing.transcription import ACTIVE_ASR_STATES, queue_transcription_job

router = APIRouter(prefix="/nodes", tags=["catalogue"])
router.include_router(node_photo_order_router)


def _record_node_kind_audit(
    session: DatabaseSession,
    *,
    principal: AdminCsrfPrincipal,
    action: str,
    kind: NodeKind,
    detail: dict[str, object],
) -> None:
    """Retain semantic metadata only; settings remain an internal extension seam."""

    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action=action,
            subject_type="node_kind",
            subject_id=kind.id,
            detail=detail,
            occurred_at=datetime.now(UTC),
        )
    )


def _node_kind_audit_detail(kind: NodeKind) -> dict[str, object]:
    return {
        "stable_key": kind.stable_key,
        "display_name": kind.display_name,
        "icon": kind.icon,
        "suggests_children": kind.suggests_children,
        "label_by_default": kind.label_by_default,
        "usually_portable": kind.usually_portable,
        "is_structural": kind.is_structural,
        "is_system": kind.is_system,
        "version": kind.version,
    }


async def _load_node_kind_by_id(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    kind_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> NodeKind:
    query = select(NodeKind).where(
        NodeKind.id == kind_id,
        NodeKind.workspace_id == workspace_id,
    )
    if for_update:
        query = query.with_for_update()
    kind = await session.scalar(query)
    if kind is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Place type not found")
    return kind


async def _load_node_including_tombstoned(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> Node:
    """Load a workspace node for deletion lifecycle work without reviving its reads."""

    query = select(Node).where(Node.id == node_id, Node.workspace_id == workspace_id)
    if for_update:
        query = query.with_for_update()
    node = await session.scalar(query)
    if node is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Node not found")
    return node


async def _lock_live_move_nodes(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    new_parent_id: uuid.UUID | None,
) -> tuple[Node, Node | None]:
    """Lock a move's source and destination in UUID order.

    A pair of reciprocal moves used to acquire their source rows first and could
    wait on each other's destination rows.  Locking the immutable UUID ordering
    gives all callers the same protocol, including a move that races a leaf-only
    tombstone of its destination.
    """

    lock_ids = sorted({node_id, new_parent_id} if new_parent_id is not None else {node_id})
    locked_by_id: dict[uuid.UUID, Node] = {}
    for lock_id in lock_ids:
        locked_by_id[lock_id] = await _load_node(
            session,
            workspace_id,
            lock_id,
            for_update=True,
        )
    return locked_by_id[node_id], (
        locked_by_id[new_parent_id] if new_parent_id is not None else None
    )


def _node_create_digest(request: NodeCreate) -> bytes:
    """Request identity for creation, stable across the later ``holds_items`` field.

    A create request first sent before ``holds_items`` existed must still replay
    after the deploy, so the field is omitted from the digest whenever it is
    false (its only possible value at the time).
    """

    exclude = {"holds_items"} if not request.holds_items else None
    return request_digest(request.model_dump_json(exclude=exclude, exclude_none=False).encode())


async def _load_kind(session: DatabaseSession, workspace_id: uuid.UUID, key: str) -> NodeKind:
    kind = await session.scalar(
        select(NodeKind).where(
            NodeKind.workspace_id == workspace_id,
            NodeKind.stable_key == key,
            NodeKind.archived_at.is_(None),
        )
    )
    if kind is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown node kind: {key}",
        )
    return kind


def _lifecycle_operation_id(*, operation_id: str | None, idempotency_key: str | None) -> uuid.UUID:
    """Resolve compatible lifecycle identifiers before opening an idempotency attempt."""
    parsed_operation_id = (
        _canonical_uuid_parameter(operation_id, parameter_name="operation_id")
        if operation_id is not None
        else None
    )
    parsed_idempotency_key = (
        _canonical_uuid_parameter(idempotency_key, parameter_name="Idempotency-Key")
        if idempotency_key is not None
        else None
    )
    if parsed_operation_id is not None and parsed_idempotency_key is not None:
        if operation_id != idempotency_key:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="operation_id and Idempotency-Key must be the same canonical UUID",
            )
        return parsed_operation_id
    return parsed_operation_id or parsed_idempotency_key or uuid.uuid7()


@router.get("/kinds", response_model=list[NodeKindView])
async def list_node_kinds(
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> list[NodeKindView]:
    kinds = (
        await session.scalars(
            select(NodeKind)
            .where(
                NodeKind.workspace_id == principal.workspace_id,
                NodeKind.archived_at.is_(None),
            )
            .order_by(NodeKind.sort_order, NodeKind.display_name)
        )
    ).all()
    return [_kind_view(kind) for kind in kinds]


@router.get("/kinds/manage", response_model=list[NodeKindView])
async def list_managed_node_kinds(
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> list[NodeKindView]:
    """Administrators get lifecycle visibility without broadening creation reads."""
    kinds = (
        await session.scalars(
            select(NodeKind)
            .where(NodeKind.workspace_id == principal.workspace_id)
            .order_by(NodeKind.archived_at.is_not(None), NodeKind.sort_order, NodeKind.display_name)
        )
    ).all()
    return [_kind_view(kind) for kind in kinds]


@router.post("/kinds", response_model=NodeKindView, status_code=status.HTTP_201_CREATED)
async def create_node_kind(
    request: NodeKindCreate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> NodeKindView:
    existing = await session.scalar(
        select(NodeKind.id).where(
            NodeKind.workspace_id == principal.workspace_id,
            NodeKind.stable_key == request.stable_key,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A place type already uses that canonical key",
        )
    last_sort_order = await session.scalar(
        select(func.max(NodeKind.sort_order)).where(NodeKind.workspace_id == principal.workspace_id)
    )
    kind = NodeKind(
        id=uuid.uuid7(),
        workspace_id=principal.workspace_id,
        stable_key=request.stable_key,
        display_name=request.display_name,
        icon=request.icon,
        suggests_children=request.suggests_children,
        label_by_default=request.label_by_default,
        usually_portable=request.usually_portable,
        is_structural=request.is_structural,
        is_system=False,
        sort_order=(last_sort_order if last_sort_order is not None else -1) + 1,
    )
    session.add(kind)
    try:
        await session.flush()
        system_definition_ids = list(
            await session.scalars(
                select(AttributeDefinition.id).where(
                    AttributeDefinition.workspace_id == principal.workspace_id,
                    AttributeDefinition.retired_at.is_(None),
                    AttributeDefinition.is_system,
                )
            )
        )
        for definition_id in system_definition_ids:
            session.add(
                NodeKindAttribute(
                    workspace_id=principal.workspace_id,
                    node_kind_id=kind.id,
                    attribute_definition_id=definition_id,
                )
            )
        await session.flush()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A place type already uses that canonical key",
        ) from error
    _record_node_kind_audit(
        session,
        principal=principal,
        action="node_kind.created",
        kind=kind,
        detail=_node_kind_audit_detail(kind),
    )
    await session.commit()
    await session.refresh(kind)
    return _kind_view(kind)


@router.patch("/kinds/{kind_id}", response_model=NodeKindView)
async def update_node_kind(
    kind_id: uuid.UUID,
    request: NodeKindPatch,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> NodeKindView:
    kind = await _load_node_kind_by_id(
        session,
        principal.workspace_id,
        kind_id,
        for_update=True,
    )
    assert_expected_version(current_version=kind.version, expected_version=request.expected_version)
    changes: dict[str, object] = {}
    for field in (
        "display_name",
        "icon",
        "suggests_children",
        "label_by_default",
        "usually_portable",
        "is_structural",
    ):
        if field not in request.model_fields_set:
            continue
        value = getattr(request, field)
        if getattr(kind, field) == value:
            continue
        setattr(kind, field, value)
        changes[field] = value
    if not changes:
        return _kind_view(kind)
    kind.version += 1
    await session.flush()
    _record_node_kind_audit(
        session,
        principal=principal,
        action="node_kind.updated",
        kind=kind,
        detail={"changes": changes, "version": kind.version},
    )
    await session.commit()
    await session.refresh(kind)
    return _kind_view(kind)


@router.post("/kinds/{kind_id}/archive", response_model=NodeKindView)
async def archive_node_kind(
    kind_id: uuid.UUID,
    request: NodeKindLifecycleUpdate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> NodeKindView:
    kind = await _load_node_kind_by_id(
        session,
        principal.workspace_id,
        kind_id,
        for_update=True,
    )
    assert_expected_version(current_version=kind.version, expected_version=request.expected_version)
    if kind.is_system:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="System place types cannot be archived",
        )
    if kind.archived_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Place type is already archived"
        )
    kind.archived_at = datetime.now(UTC)
    kind.version += 1
    await session.flush()
    _record_node_kind_audit(
        session,
        principal=principal,
        action="node_kind.archived",
        kind=kind,
        detail={"stable_key": kind.stable_key, "version": kind.version},
    )
    await session.commit()
    await session.refresh(kind)
    return _kind_view(kind)


@router.post("/kinds/{kind_id}/restore", response_model=NodeKindView)
async def restore_node_kind(
    kind_id: uuid.UUID,
    request: NodeKindLifecycleUpdate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> NodeKindView:
    kind = await _load_node_kind_by_id(
        session,
        principal.workspace_id,
        kind_id,
        for_update=True,
    )
    assert_expected_version(current_version=kind.version, expected_version=request.expected_version)
    if kind.archived_at is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Place type is already active"
        )
    kind.archived_at = None
    kind.version += 1
    await session.flush()
    _record_node_kind_audit(
        session,
        principal=principal,
        action="node_kind.restored",
        kind=kind,
        detail={"stable_key": kind.stable_key, "version": kind.version},
    )
    await session.commit()
    await session.refresh(kind)
    return _kind_view(kind)


@router.post("", response_model=NodeDetail, status_code=status.HTTP_201_CREATED)
async def create_node(
    request: NodeCreate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> NodeDetail:
    digest = _node_create_digest(request)
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        # Client operation UUIDs are durable across access-token rotation, logout,
        # reinstall recovery, and another authorized device replaying a backed-up
        # journal. Workspace scope prevents a new auth session from duplicating the
        # same physical node.
        scope_key="workspace:node-create",
        idempotency_key=idempotency_key or str(request.operation_id),
        http_method="POST",
        request_path="/api/v1/nodes",
        digest=digest,
    )
    if attempt.replay_body is not None:
        return NodeDetail.model_validate(attempt.replay_body)
    parent: Node | None = None
    if request.parent_id is not None:
        # Parent additions serialize with tombstoning that parent.  The child is
        # committed only while this row remains active and locked.
        parent = await _load_node(
            session, principal.workspace_id, request.parent_id, for_update=True
        )
    kind = await _load_kind(session, principal.workspace_id, request.kind_key)
    existing_node = await session.scalar(
        select(Node).where(
            Node.id == request.id,
            Node.workspace_id == principal.workspace_id,
        )
    )
    if existing_node is not None:
        if (
            existing_node.parent_id != request.parent_id
            or existing_node.kind_id != kind.id
            or existing_node.provisional_name != request.provisional_name
            or existing_node.description != request.description
            or existing_node.properties != request.properties
            or existing_node.holds_items != request.holds_items
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The client node ID was already used for different content",
            )
        response = await node_detail(session, principal.workspace_id, existing_node.id)
        complete_idempotent_operation(
            attempt,
            response_status=status.HTTP_200_OK,
            response_body=response.model_dump(mode="json"),
            resource_type="node",
            resource_id=existing_node.id,
        )
        await session.commit()
        return response
    try:
        node, _outcome = await _commands.create(
            _command_context(session, principal, operation_id=request.operation_id),
            name=request.provisional_name,
            kind_key=request.kind_key,
            node_id=request.id,
            description=request.description,
            container=request.holds_items,
            properties=request.properties,
            parent=parent,
        )
    except CommandError as error:
        raise _command_http_exception(error) from error
    await project_catalogue_node(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        source_version=node.version,
    )
    await session.flush()
    response = await node_detail(session, principal.workspace_id, node.id)
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_201_CREATED,
        response_body=response.model_dump(mode="json"),
        resource_type="node",
        resource_id=node.id,
    )
    await session.commit()
    return response


@router.get("/deleted", response_model=DeletedNodePage)
async def list_deleted_nodes(
    principal: PrincipalDependency,
    session: DatabaseSession,
    cursor: CursorQuery = None,
    limit: LimitQuery = DEFAULT_PAGE_SIZE,
) -> DeletedNodePage:
    active = (
        NodeTombstone.workspace_id == principal.workspace_id,
        NodeTombstone.state == "active",
        NodeTombstone.node_id.not_in(select(Node.id).where(Node.purged_at.is_not(None))),
    )
    total = int(await session.scalar(select(func.count(NodeTombstone.id)).where(*active)) or 0)
    rows = (
        await session.execute(
            newest_first(
                select(NodeTombstone, Node)
                .outerjoin(
                    Node,
                    (Node.id == NodeTombstone.node_id)
                    & (Node.workspace_id == NodeTombstone.workspace_id),
                )
                .where(*active),
                NodeTombstone.deleted_at,
                NodeTombstone.id,
                cursor=decode_cursor(cursor),
                limit=limit,
            )
        )
    ).all()
    page = page_of(rows, limit, lambda row: (row[0].deleted_at, row[0].id))
    deleted_nodes = [node for _, node in page.rows if node is not None]
    titles = await resolve_display_titles(session, principal.workspace_id, deleted_nodes)
    return DeletedNodePage(
        items=[
            DeletedNodeView(
                node_id=tombstone.node_id,
                display_name=(
                    titles[node.id].title
                    if node is not None and node.id in titles and titles[node.id].title
                    else node.provisional_name
                    if node is not None
                    else None
                ),
                version=node.version if node is not None else tombstone.deletion_version,
                deleted_at=tombstone.deleted_at,
                purge_after=tombstone.purge_after,
            )
            for tombstone, node in page.rows
        ],
        total=total,
        next_cursor=page.next_cursor,
        has_more=page.has_more,
    )


@router.get("/{node_id}", response_model=NodeDetail)
async def get_node(
    node_id: uuid.UUID,
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> NodeDetail:
    return await node_detail(session, principal.workspace_id, node_id)


@router.post("/{node_id}/evidence", response_model=NodeDetail)
async def attach_node_evidence(
    node_id: uuid.UUID,
    request: NodeEvidenceAttach,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> NodeDetail:
    digest = request_digest(
        f"{node_id}:".encode()
        + request.model_dump_json(exclude={"client_operation_id"}, exclude_none=False).encode()
    )
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:node-evidence-attach",
        idempotency_key=str(request.client_operation_id),
        http_method="POST",
        request_path=f"/api/v1/nodes/{node_id}/evidence",
        digest=digest,
    )
    if attempt.replay_body is not None:
        return await node_detail(session, principal.workspace_id, node_id)

    node = await _load_node(session, principal.workspace_id, node_id, for_update=True)
    if node.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Node is archived")
    _assert_version(node, request.expected_version)
    media = await session.scalar(
        select(MediaAsset).where(
            MediaAsset.id == request.media_asset_id,
            MediaAsset.workspace_id == principal.workspace_id,
            MediaAsset.status == "available",
        )
    )
    if media is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Media is unavailable"
        )
    existing_observation = await session.scalar(
        select(Observation.id).where(
            Observation.workspace_id == principal.workspace_id,
            Observation.client_operation_id == request.client_operation_id,
        )
    )
    if existing_observation is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Evidence operation ID was already used",
        )
    kind = (
        "photo"
        if media.mime_type.startswith("image/")
        else ("audio" if media.mime_type.startswith("audio/") else "import")
    )
    observation = Observation(
        id=uuid.uuid7(),
        workspace_id=principal.workspace_id,
        node_id=node.id,
        kind=kind,
        raw_user_text=request.raw_user_text,
        barcode_value=None,
        device_id=principal.device_id,
        actor_account_id=principal.account_id,
        client_operation_id=request.client_operation_id,
        captured_at=None,
        received_at=datetime.now(UTC),
    )
    session.add(observation)
    await session.flush()
    session.add_all(
        [
            ObservationNodeLink(
                workspace_id=principal.workspace_id,
                observation_id=observation.id,
                node_id=node.id,
                role="later",
                source_kind="user",
            ),
            ObservationMedia(
                workspace_id=principal.workspace_id,
                observation_id=observation.id,
                media_asset_id=media.id,
                role="original",
                position=0,
            ),
        ]
    )
    await session.flush()
    await queue_transcription_job(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        observation_id=observation.id,
        media=media,
    )
    node.version += 1
    _record_node_change(
        session,
        node=node,
        principal=principal,
        operation="evidence_added",
        operation_id=request.client_operation_id,
        changed_fields={
            "observation_id": str(observation.id),
            "media_asset_id": str(media.id),
        },
    )
    await session.flush()
    await project_catalogue_node(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        source_version=node.version,
    )
    response = await node_detail(session, principal.workspace_id, node.id)
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="node",
        resource_id=node.id,
    )
    await session.commit()
    return response


def _node_observation_kind(media: list[MediaAsset], *, raw_user_text: str | None) -> str:
    if not media:
        return "note"
    if raw_user_text is not None and raw_user_text.strip():
        return "mixed"
    families = {
        "image"
        if item.mime_type.startswith("image/")
        else "audio"
        if item.mime_type.startswith("audio/")
        else "other"
        for item in media
    }
    if len(families) > 1:
        return "mixed"
    family = next(iter(families))
    return {"image": "photo", "audio": "audio", "other": "import"}[family]


async def _existing_observation_matches_append(
    session: DatabaseSession,
    *,
    observation: Observation,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    client_operation_id: uuid.UUID,
    kind: str,
    raw_user_text: str | None,
    captured_at: datetime | None,
    media_asset_ids: list[uuid.UUID],
) -> bool:
    if (
        observation.workspace_id != workspace_id
        or observation.node_id != node_id
        or observation.client_operation_id != client_operation_id
        or observation.kind != kind
        or observation.raw_user_text != raw_user_text
        or observation.captured_at != captured_at
    ):
        return False

    link = await session.scalar(
        select(ObservationNodeLink).where(
            ObservationNodeLink.workspace_id == workspace_id,
            ObservationNodeLink.observation_id == observation.id,
            ObservationNodeLink.node_id == node_id,
        )
    )
    if link is None or link.role != "later" or link.source_kind != "user":
        return False

    media_links = (
        await session.scalars(
            select(ObservationMedia)
            .where(
                ObservationMedia.workspace_id == workspace_id,
                ObservationMedia.observation_id == observation.id,
            )
            .order_by(ObservationMedia.position)
        )
    ).all()
    return len(media_links) == len(media_asset_ids) and all(
        link.role == "original"
        and link.position == position
        and link.media_asset_id == media_asset_id
        for position, (link, media_asset_id) in enumerate(
            zip(media_links, media_asset_ids, strict=True)
        )
    )


@router.post("/{node_id}/observations", response_model=NodeDetail)
async def append_node_observation(
    node_id: uuid.UUID,
    request: NodeObservationAppend,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> NodeDetail:
    if request.is_request and principal.client_kind == "integration":
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only a person can ask for something"
        )
    # Notes sent before requests existed keep their identity.
    excluded = None if request.is_request else {"is_request"}
    digest = request_digest(
        f"{node_id}:".encode()
        + request.model_dump_json(exclude=excluded, exclude_none=False).encode()
    )
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:node-observation-append",
        idempotency_key=str(request.client_operation_id),
        http_method="POST",
        request_path=f"/api/v1/nodes/{node_id}/observations",
        digest=digest,
    )
    # A completed append stays readable after the record was archived: the
    # replay is the stored answer to an operation that already succeeded.
    if attempt.replay_body is not None:
        return await node_detail(session, principal.workspace_id, node_id)

    node = await _load_node(session, principal.workspace_id, node_id, for_update=True)
    if node.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Node is archived")

    # Observation UUIDs are client-frozen and globally unique. Serialize competing
    # attempts even when they use different operation IDs and target different nodes.
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 2))"),
        {"key": f"node-observation-id:{request.observation_id}"},
    )

    media_rows: list[MediaAsset] = []
    if request.media_asset_ids:
        media_rows = list(
            (
                await session.scalars(
                    select(MediaAsset)
                    .where(
                        MediaAsset.workspace_id == principal.workspace_id,
                        MediaAsset.id.in_(request.media_asset_ids),
                    )
                    .order_by(MediaAsset.id)
                    .with_for_update()
                )
            ).all()
        )
    media_by_id = {media.id: media for media in media_rows}
    if len(media_by_id) != len(request.media_asset_ids) or any(
        media.status != "available" for media in media_rows
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Media is unavailable",
        )
    ordered_media = [media_by_id[media_id] for media_id in request.media_asset_ids]
    observation_kind = _node_observation_kind(
        ordered_media,
        raw_user_text=request.raw_user_text,
    )

    existing_by_id = await session.scalar(
        select(Observation).where(Observation.id == request.observation_id).with_for_update()
    )
    existing_by_operation = await session.scalar(
        select(Observation)
        .where(
            Observation.workspace_id == principal.workspace_id,
            Observation.client_operation_id == request.client_operation_id,
        )
        .with_for_update()
    )
    if existing_by_id is not None or existing_by_operation is not None:
        if (
            existing_by_id is None
            or existing_by_operation is None
            or existing_by_id.id != existing_by_operation.id
            or not await _existing_observation_matches_append(
                session,
                observation=existing_by_id,
                workspace_id=principal.workspace_id,
                node_id=node.id,
                client_operation_id=request.client_operation_id,
                kind=observation_kind,
                raw_user_text=request.raw_user_text,
                captured_at=request.captured_at,
                media_asset_ids=request.media_asset_ids,
            )
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Observation identity conflicts with an existing observation",
            )

        response = await node_detail(session, principal.workspace_id, node.id)
        complete_idempotent_operation(
            attempt,
            response_status=status.HTTP_200_OK,
            response_body=response.model_dump(mode="json"),
            resource_type="node",
            resource_id=node.id,
        )
        await session.commit()
        return response

    observation = Observation(
        id=request.observation_id,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        kind=observation_kind,
        raw_user_text=request.raw_user_text,
        barcode_value=None,
        device_id=principal.device_id,
        actor_account_id=principal.account_id,
        client_operation_id=request.client_operation_id,
        captured_at=request.captured_at,
        received_at=datetime.now(UTC),
    )
    session.add(observation)
    session.add(
        ObservationNodeLink(
            workspace_id=principal.workspace_id,
            observation_id=observation.id,
            node_id=node.id,
            role="later",
            source_kind="user",
        )
    )
    session.add_all(
        ObservationMedia(
            workspace_id=principal.workspace_id,
            observation_id=observation.id,
            media_asset_id=media.id,
            role="original",
            position=position,
        )
        for position, media in enumerate(ordered_media)
    )
    await session.flush()
    if request.is_request:
        session.add(make_request(observation, node_id=node.id))
    for media in ordered_media:
        if media.mime_type.startswith("audio/"):
            await queue_transcription_job(
                session,
                workspace_id=principal.workspace_id,
                node_id=node.id,
                observation_id=observation.id,
                media=media,
            )

    node.version += 1
    _record_node_change(
        session,
        node=node,
        principal=principal,
        operation="evidence_added",
        operation_id=request.client_operation_id,
        changed_fields={
            "observation_id": str(observation.id),
            "media_asset_ids": [str(media_id) for media_id in request.media_asset_ids],
        },
    )
    await session.flush()
    await project_catalogue_node(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        source_version=node.version,
    )
    response = await node_detail(session, principal.workspace_id, node.id)
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="node",
        resource_id=node.id,
    )
    await session.commit()
    return response


@router.post(
    "/{node_id}/evidence/{observation_id}/media/{media_asset_id}/remove",
    response_model=NodeDetail,
)
async def remove_node_evidence_media(
    node_id: uuid.UUID,
    observation_id: uuid.UUID,
    media_asset_id: uuid.UUID,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    expected_version: int = Query(ge=1),
    operation_id: str | None = Query(default=None, json_schema_extra={"format": "uuid"}),
    idempotency_key: str | None = Header(
        default=None, alias="Idempotency-Key", max_length=128, json_schema_extra={"format": "uuid"}
    ),
) -> NodeDetail:
    resolved_operation_id = _lifecycle_operation_id(
        operation_id=operation_id, idempotency_key=idempotency_key
    )
    digest = request_digest(
        f"{node_id}:{observation_id}:{media_asset_id}:{expected_version}".encode()
    )
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:node-evidence-remove",
        idempotency_key=str(resolved_operation_id),
        http_method="POST",
        request_path=(
            f"/api/v1/nodes/{node_id}/evidence/{observation_id}/media/{media_asset_id}/remove"
        ),
        digest=digest,
    )
    if attempt.replay_body is not None:
        return await node_detail(session, principal.workspace_id, node_id)
    node = await _load_node(session, principal.workspace_id, node_id, for_update=True)
    if node.archived_at is not None:
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Node is archived")
    _assert_version(node, expected_version)
    observation = await session.scalar(
        select(Observation)
        .where(
            Observation.id == observation_id,
            Observation.workspace_id == principal.workspace_id,
        )
        .with_for_update()
    )
    link = await session.scalar(
        select(ObservationNodeLink)
        .where(
            ObservationNodeLink.workspace_id == principal.workspace_id,
            ObservationNodeLink.observation_id == observation_id,
            ObservationNodeLink.node_id == node.id,
        )
        .with_for_update()
    )
    association = await session.scalar(
        select(ObservationMedia)
        .where(
            ObservationMedia.workspace_id == principal.workspace_id,
            ObservationMedia.observation_id == observation_id,
            ObservationMedia.media_asset_id == media_asset_id,
        )
        .with_for_update()
    )
    if observation is None or link is None or association is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Evidence link not found")
    other_linked_node = await session.scalar(
        select(Node.id)
        .join(ObservationNodeLink, ObservationNodeLink.node_id == Node.id)
        .where(
            ObservationNodeLink.workspace_id == principal.workspace_id,
            ObservationNodeLink.observation_id == observation_id,
            Node.workspace_id == principal.workspace_id,
            Node.id != node.id,
            Node.deleted_at.is_(None),
        )
        .limit(1)
    )
    if other_linked_node is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Evidence is linked to another node",
        )
    active_run = await session.scalar(
        select(ProcessingRun.id)
        .where(
            ProcessingRun.workspace_id == principal.workspace_id,
            ProcessingRun.observation_id == observation_id,
            ProcessingRun.state.in_(NODE_PROCESSING_ACTIVE_STATES),
        )
        .limit(1)
    )
    active_asr = await session.scalar(
        select(TranscriptionJob.id)
        .where(
            TranscriptionJob.workspace_id == principal.workspace_id,
            TranscriptionJob.observation_id == observation_id,
            TranscriptionJob.media_asset_id == media_asset_id,
            TranscriptionJob.state.in_(ACTIVE_ASR_STATES),
        )
        .limit(1)
    )
    if active_run is not None or active_asr is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Evidence has active processing work",
        )
    media_mime_type = await session.scalar(
        select(MediaAsset.mime_type).where(
            MediaAsset.workspace_id == principal.workspace_id,
            MediaAsset.id == media_asset_id,
        )
    )
    superseded_transcript_id: uuid.UUID | None = None
    if media_mime_type is not None and media_mime_type.startswith("audio/"):
        succeeded_transcript = await session.scalar(
            select(TranscriptionJob.transcript_text).where(
                TranscriptionJob.workspace_id == principal.workspace_id,
                TranscriptionJob.node_id == node.id,
                TranscriptionJob.observation_id == observation_id,
                TranscriptionJob.media_asset_id == media_asset_id,
                TranscriptionJob.state == "succeeded",
            )
        )
        if succeeded_transcript is not None:
            current_transcript = await session.scalar(
                select(NodeFieldValue).where(
                    NodeFieldValue.workspace_id == principal.workspace_id,
                    NodeFieldValue.node_id == node.id,
                    NodeFieldValue.field_key == "transcription",
                    NodeFieldValue.is_current,
                )
            )
            if (
                current_transcript is not None
                and current_transcript.source_kind == "asr"
                and current_transcript.review_state == "proposed"
                and current_transcript.evidence_observation_id == observation_id
                and current_transcript.value == succeeded_transcript
            ):
                current_transcript.is_current = False
                current_transcript.review_state = "superseded"
                superseded_transcript_id = current_transcript.id
    await session.delete(association)
    await session.flush()
    remaining_media = await session.scalar(
        select(ObservationMedia.media_asset_id)
        .where(
            ObservationMedia.workspace_id == principal.workspace_id,
            ObservationMedia.observation_id == observation_id,
        )
        .limit(1)
    )
    detached = (
        remaining_media is None and not observation.raw_user_text and not observation.barcode_value
    )
    if detached:
        await session.delete(link)
        if observation.node_id == node.id:
            observation.node_id = None
    representative_cleared = node.representative_media_id == media_asset_id
    if representative_cleared:
        node.representative_media_id = None
        node.representative_media_source = None
    node.version += 1
    _record_node_change(
        session,
        node=node,
        principal=principal,
        operation="evidence_removed",
        operation_id=resolved_operation_id,
        changed_fields={
            "observation_id": str(observation_id),
            "media_asset_id": str(media_asset_id),
            "observation_detached": detached,
            "representative_media_cleared": representative_cleared,
            "representative_media_id": (
                str(node.representative_media_id)
                if node.representative_media_id is not None
                else None
            ),
            "representative_media_source": node.representative_media_source,
            "superseded_transcript_id": (
                str(superseded_transcript_id) if superseded_transcript_id is not None else None
            ),
        },
    )
    await session.flush()
    await project_catalogue_node(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        source_version=node.version,
    )
    response = await node_detail(session, principal.workspace_id, node.id)
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="node",
        resource_id=node.id,
    )
    await session.commit()
    return response


@router.patch("/{node_id}", response_model=NodeDetail)
async def update_node(
    node_id: uuid.UUID,
    request: NodeUpdate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> NodeDetail:
    digest = request_digest(
        f"{node_id}:".encode()
        + request.model_dump_json(exclude={"operation_id"}, exclude_none=False).encode()
    )
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:node-update",
        idempotency_key=str(request.operation_id),
        http_method="PATCH",
        request_path=f"/api/v1/nodes/{node_id}",
        digest=digest,
    )
    if attempt.replay_body is not None:
        return NodeDetail.model_validate(attempt.replay_body)
    node = await _load_node(session, principal.workspace_id, node_id, for_update=True)
    _assert_version(node, request.expected_version)
    try:
        outcome = await _commands.update_core(
            _command_context(session, principal, operation_id=request.operation_id),
            node,
            kind_key=(
                request.kind_key
                if "kind_key" in request.model_fields_set and request.kind_key is not None
                else None
            ),
            name=request.provisional_name,
            name_supplied="provisional_name" in request.model_fields_set,
            description=request.description,
            description_supplied="description" in request.model_fields_set,
            properties=request.properties,
            properties_supplied=(
                "properties" in request.model_fields_set and request.properties is not None
            ),
        )
    except CommandError as error:
        raise _command_http_exception(error) from error
    if not outcome.changed:
        response = await node_detail(session, principal.workspace_id, node.id)
        complete_idempotent_operation(
            attempt,
            response_status=status.HTTP_200_OK,
            response_body=response.model_dump(mode="json"),
            resource_type="node",
            resource_id=node.id,
        )
        await session.commit()
        return response
    await session.flush()
    _enqueue_subtree_if_requested(
        session,
        workspace_id=principal.workspace_id,
        node=node,
        outcome=outcome,
    )
    await project_catalogue_node(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        source_version=node.version,
    )
    response = await node_detail(session, principal.workspace_id, node.id)
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="node",
        resource_id=node.id,
    )
    await session.commit()
    return response


@router.put("/{node_id}/representative-media", response_model=NodeDetail)
async def set_representative_media(
    node_id: uuid.UUID,
    request: NodeRepresentativeMediaUpdate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> NodeDetail:
    digest = request_digest(
        f"{node_id}:".encode()
        + request.model_dump_json(exclude={"operation_id"}, exclude_none=False).encode()
    )
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:node-representative-media",
        idempotency_key=idempotency_key or str(request.operation_id),
        http_method="PUT",
        request_path=f"/api/v1/nodes/{node_id}/representative-media",
        digest=digest,
    )
    if attempt.replay_body is not None:
        return NodeDetail.model_validate(attempt.replay_body)

    node = await _load_node(session, principal.workspace_id, node_id, for_update=True)
    _assert_version(node, request.expected_version)
    if request.media_asset_id is not None and not await media_is_valid_representative(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        media_id=request.media_asset_id,
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "Representative media must be an available source image or an exact split crop "
                "for this record"
            ),
        )
    representative_changed = (
        request.media_asset_id is None
        or node.representative_media_id != request.media_asset_id
        or node.representative_media_source != "manual"
    )
    if representative_changed:
        node.representative_media_id = request.media_asset_id
        node.representative_media_source = "manual" if request.media_asset_id is not None else None
        node.version += 1
        _record_node_change(
            session,
            node=node,
            principal=principal,
            operation="representative_media_updated",
            operation_id=request.operation_id,
            changed_fields={
                "representative_media_id": (
                    str(request.media_asset_id) if request.media_asset_id else None
                ),
                "representative_media_source": node.representative_media_source,
            },
        )
        await session.flush()
        await project_catalogue_node(
            session,
            workspace_id=principal.workspace_id,
            node_id=node.id,
            source_version=node.version,
        )
    response = await node_detail(session, principal.workspace_id, node.id)
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="node",
        resource_id=node.id,
    )
    await session.commit()
    return response


@router.post("/{node_id}/move", response_model=NodeDetail)
async def move_node(
    node_id: uuid.UUID,
    request: NodeMove,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> NodeDetail:
    existing_event = await session.scalar(
        select(ContainmentEvent).where(
            ContainmentEvent.workspace_id == principal.workspace_id,
            ContainmentEvent.operation_id == request.operation_id,
        )
    )
    if existing_event is not None:
        if (
            existing_event.node_id != node_id
            or existing_event.new_parent_id != request.new_parent_id
            or existing_event.as_part != request.as_part
        ):
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The move operation ID was already used for another move",
            )
        return await node_detail(session, principal.workspace_id, node_id)

    node, _destination = await _lock_live_move_nodes(
        session,
        workspace_id=principal.workspace_id,
        node_id=node_id,
        new_parent_id=request.new_parent_id,
    )
    _assert_version(node, request.expected_version)
    try:
        outcome = await _commands.move(
            _command_context(session, principal, operation_id=request.operation_id),
            node,
            destination=_destination,
            reason=request.reason,
            # The REST move keeps its permissive destination rule (offline sync may
            # replay a move made before a destination turned into a container) and
            # the audit/change events keep the server clock; only the containment
            # fact records the client's capture time.
            strict_destination=False,
            occurred_at=request.occurred_at,
            as_part=request.as_part,
        )
    except CommandError as error:
        raise _command_http_exception(error) from error
    if not outcome.changed:
        return await node_detail(session, principal.workspace_id, node.id)
    try:
        await session.flush()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The requested containment move is invalid or would create a cycle",
        ) from error
    _enqueue_subtree_if_requested(
        session,
        workspace_id=principal.workspace_id,
        node=node,
        outcome=outcome,
    )
    await project_catalogue_node(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        source_version=node.version,
    )
    await session.commit()
    return await node_detail(session, principal.workspace_id, node.id)


async def _set_archive_state(
    node_id: uuid.UUID,
    expected_version: int,
    archived: bool,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    operation_id: uuid.UUID,
    reason: LeftAs | None = None,
) -> NodeDetail:
    identity = f"{node_id}:{archived}:{expected_version}"
    digest = request_digest((f"{identity}:{reason}" if reason else identity).encode())
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:node-lifecycle",
        idempotency_key=str(operation_id),
        http_method="POST",
        request_path=(
            f"/api/v1/nodes/{node_id}/archive" if archived else f"/api/v1/nodes/{node_id}/restore"
        ),
        digest=digest,
    )
    if attempt.replay_body is not None:
        return NodeDetail.model_validate(attempt.replay_body)

    await lock_with_parts(session, workspace_id=principal.workspace_id, node_id=node_id)
    node = await _load_node(session, principal.workspace_id, node_id, for_update=True)
    if (node.archived_at is not None) == archived and reason in (None, node.left_as):
        response = await node_detail(session, principal.workspace_id, node.id)
        complete_idempotent_operation(
            attempt,
            response_status=status.HTTP_200_OK,
            response_body=response.model_dump(mode="json"),
            resource_type="node",
            resource_id=node.id,
        )
        await session.commit()
        return response

    _assert_version(node, expected_version)
    try:
        outcome = await (
            _commands.archive(
                _command_context(session, principal, operation_id=operation_id),
                node,
                reason=reason,
            )
            if archived
            else _commands.unarchive(
                _command_context(session, principal, operation_id=operation_id), node
            )
        )
    except CommandError as error:
        raise _command_http_exception(error) from error
    if outcome.changed:
        await session.flush()
        _enqueue_subtree_if_requested(
            session, workspace_id=principal.workspace_id, node=node, outcome=outcome
        )
        await project_catalogue_node(
            session,
            workspace_id=principal.workspace_id,
            node_id=node.id,
            source_version=node.version,
        )
    response = await node_detail(session, principal.workspace_id, node.id)
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="node",
        resource_id=node.id,
    )
    await session.commit()
    return response


@router.post("/{node_id}/archive", response_model=NodeDetail)
async def archive_node(
    node_id: uuid.UUID,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    expected_version: int = Query(ge=1),
    reason: LeftAs | None = None,
    operation_id: str | None = Query(default=None, json_schema_extra={"format": "uuid"}),
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        max_length=128,
        json_schema_extra={"format": "uuid"},
    ),
) -> NodeDetail:
    return await _set_archive_state(
        node_id,
        expected_version,
        True,
        principal,
        session,
        _lifecycle_operation_id(operation_id=operation_id, idempotency_key=idempotency_key),
        reason,
    )


@router.post("/{node_id}/restore", response_model=NodeDetail)
async def restore_node(
    node_id: uuid.UUID,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    expected_version: int = Query(ge=1),
    operation_id: str | None = Query(default=None, json_schema_extra={"format": "uuid"}),
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        max_length=128,
        json_schema_extra={"format": "uuid"},
    ),
) -> NodeDetail:
    return await _set_archive_state(
        node_id,
        expected_version,
        False,
        principal,
        session,
        _lifecycle_operation_id(operation_id=operation_id, idempotency_key=idempotency_key),
    )


async def _tombstone_node(
    *,
    node_id: uuid.UUID,
    expected_version: int,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    grace_days: int,
    operation_id: uuid.UUID,
) -> TombstoneReceipt:
    digest = request_digest(f"{node_id}:tombstone:{expected_version}".encode())
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:node-tombstone",
        idempotency_key=str(operation_id),
        http_method="POST",
        request_path=f"/api/v1/nodes/{node_id}/tombstone",
        digest=digest,
    )
    if attempt.replay_body is not None:
        return TombstoneReceipt.model_validate(attempt.replay_body)

    node = await _load_node_including_tombstoned(
        session,
        principal.workspace_id,
        node_id,
        for_update=True,
    )
    _assert_version(node, expected_version)
    try:
        outcome = await _commands.delete(
            _command_context(session, principal, operation_id=operation_id),
            node,
            grace_days=grace_days,
        )
    except CommandError as error:
        raise _command_http_exception(error) from error
    receipt = TombstoneReceipt.model_validate(outcome.details["tombstone"])
    await session.flush()
    await project_catalogue_node(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        source_version=node.version,
    )
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=receipt.model_dump(mode="json"),
        resource_type="node_tombstone",
        resource_id=receipt.tombstone_id,
    )
    await session.commit()
    return receipt


@router.post("/{node_id}/tombstone", response_model=TombstoneReceipt)
async def tombstone_node(
    node_id: uuid.UUID,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
    expected_version: int = Query(ge=1),
    operation_id: str | None = Query(default=None, json_schema_extra={"format": "uuid"}),
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        max_length=128,
        json_schema_extra={"format": "uuid"},
    ),
) -> TombstoneReceipt:
    return await _tombstone_node(
        node_id=node_id,
        expected_version=expected_version,
        principal=principal,
        session=session,
        grace_days=settings.node_tombstone_grace_days,
        operation_id=_lifecycle_operation_id(
            operation_id=operation_id,
            idempotency_key=idempotency_key,
        ),
    )


async def _restore_tombstoned_node(
    *,
    node_id: uuid.UUID,
    expected_version: int,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    operation_id: uuid.UUID,
) -> TombstoneReceipt:
    digest = request_digest(f"{node_id}:restore-deleted:{expected_version}".encode())
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:node-tombstone",
        idempotency_key=str(operation_id),
        http_method="POST",
        request_path=f"/api/v1/nodes/{node_id}/restore-deleted",
        digest=digest,
    )
    if attempt.replay_body is not None:
        return TombstoneReceipt.model_validate(attempt.replay_body)

    node = await _load_node_including_tombstoned(
        session,
        principal.workspace_id,
        node_id,
        for_update=True,
    )
    _assert_version(node, expected_version)
    try:
        outcome = await _commands.restore_deleted(
            _command_context(session, principal, operation_id=operation_id), node
        )
    except CommandError as error:
        raise _command_http_exception(error) from error
    receipt = TombstoneReceipt.model_validate(outcome.details["tombstone"])
    await session.flush()
    await project_catalogue_node(
        session,
        workspace_id=principal.workspace_id,
        node_id=node.id,
        source_version=node.version,
    )
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=receipt.model_dump(mode="json"),
        resource_type="node_tombstone",
        resource_id=receipt.tombstone_id,
    )
    await session.commit()
    return receipt


@router.post("/{node_id}/restore-deleted", response_model=TombstoneReceipt)
async def restore_tombstoned_node(
    node_id: uuid.UUID,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    expected_version: int = Query(ge=1),
    operation_id: str | None = Query(default=None, json_schema_extra={"format": "uuid"}),
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        max_length=128,
        json_schema_extra={"format": "uuid"},
    ),
) -> TombstoneReceipt:
    return await _restore_tombstoned_node(
        node_id=node_id,
        expected_version=expected_version,
        principal=principal,
        session=session,
        operation_id=_lifecycle_operation_id(
            operation_id=operation_id,
            idempotency_key=idempotency_key,
        ),
    )


@router.get("/{node_id}/contents", response_model=NodeList)
async def node_contents(
    node_id: uuid.UUID,
    principal: PrincipalDependency,
    session: DatabaseSession,
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0, le=100_000),
    include_archived: bool = False,
) -> NodeList:
    await _load_node(session, principal.workspace_id, node_id)
    conditions = [
        Node.workspace_id == principal.workspace_id,
        Node.parent_id == node_id,
        # What is fitted in the record is listed as its parts.
        ~Node.is_part,
        Node.deleted_at.is_(None),
    ]
    if not include_archived:
        conditions.append(Node.archived_at.is_(None))
    kind_join = (NodeKind.id == Node.kind_id) & (NodeKind.workspace_id == principal.workspace_id)
    total = int(
        await session.scalar(
            select(func.count(Node.id)).join(NodeKind, kind_join).where(*conditions)
        )
        or 0
    )
    rows = (
        await session.execute(
            select(Node, NodeKind)
            .join(NodeKind, kind_join)
            .where(*conditions)
            .order_by(
                NodeKind.is_structural.desc(),
                Node.provisional_name.nulls_last(),
                Node.created_at,
                Node.id,
            )
            .limit(limit)
            .offset(offset)
        )
    ).all()
    page_nodes = [node for node, _kind in rows]
    code_map = await _current_codes(
        session, principal.workspace_id, [node.id for node in page_nodes]
    )
    titles = await resolve_display_titles(session, principal.workspace_id, page_nodes)
    return NodeList(
        total=total,
        limit=limit,
        offset=offset,
        has_more=offset + len(rows) < total,
        nodes=[
            NodeListItem(
                id=node.id,
                parent_id=node.parent_id,
                kind=_kind_view(kind),
                title=(
                    titles[node.id].title
                    if node.id in titles and titles[node.id].title
                    else node.provisional_name
                ),
                title_suggested=(titles[node.id].suggested if node.id in titles else False),
                record_state=node.record_state,
                version=node.version,
                code=code_map.get(node.id),
                is_container=is_container(node, kind),
                created_at=node.created_at,
                updated_at=node.updated_at,
            )
            for node, kind in rows
        ],
    )
