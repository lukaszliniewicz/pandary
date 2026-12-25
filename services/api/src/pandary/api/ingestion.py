import uuid
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, Header, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.api.command_support import record_code_http_exception
from pandary.db.models import (
    AttributeDefinition,
    AuditEvent,
    ChangeEvent,
    ContainmentEvent,
    IngestionBatch,
    IngestionEntry,
    IntegrationToken,
    MediaAsset,
    Node,
    NodeAttributeValue,
    NodeKind,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    ProcessingProfileRevision,
)
from pandary.dependencies import CsrfPrincipal, DatabaseSession, PrincipalDependency
from pandary.domain.operations import (
    begin_idempotent_operation,
    complete_idempotent_operation,
    enqueue_outbox,
    request_digest,
)
from pandary.domain.projection import project_catalogue_node
from pandary.domain.record_codes import (
    RecordCodeError,
    auto_assign_if_enabled,
    current_codes,
)
from pandary.domain.requests import make_request
from pandary.processing.scheduling import (
    ProcessingProfileUnavailable,
    load_active_profile_revision,
    load_capture_default_revision,
    schedule_ingestion_entry,
)

router = APIRouter(prefix="/ingestion-batches", tags=["ingestion"])


class IngestionEntryCreate(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    client_entry_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    node_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    observation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    kind: Literal["photo", "audio", "note", "barcode", "scan", "import", "mixed"]
    node_kind_key: str = Field(default="item", min_length=1, max_length=80)
    destination_node_id: uuid.UUID | None = None
    provisional_name: str | None = Field(default=None, max_length=320)
    note: str | None = Field(default=None, max_length=100_000)
    barcode_value: str | None = Field(default=None, max_length=512)
    captured_at: datetime | None = None
    media_asset_ids: list[uuid.UUID] = Field(default_factory=list, max_length=32)
    expected_upload_count: int = Field(default=0, ge=0, le=32)
    quantity: int | None = Field(default=None, ge=1, le=1_000_000)
    #: The note or recording asks for something to be done, instead of describing the thing.
    is_request: bool = False


class IngestionBatchCreate(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    client_operation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    destination_node_id: uuid.UUID | None = None
    processing_profile_revision_id: uuid.UUID | None = None
    processing_intent: Literal["none", "pinned", "default"] | None = None
    mode: Literal["single", "batch", "fill_destination", "loose_item", "manual"] = "single"
    title: str | None = Field(default=None, max_length=320)
    entries: list[IngestionEntryCreate] = Field(min_length=1, max_length=100)


class IngestionEntryView(BaseModel):
    id: uuid.UUID
    client_entry_id: uuid.UUID
    node_id: uuid.UUID
    observation_id: uuid.UUID
    status: str
    provisional_name: str | None
    code: str | None = None


class IngestionBatchView(BaseModel):
    id: uuid.UUID
    client_operation_id: uuid.UUID
    status: str
    mode: str
    destination_node_id: uuid.UUID | None
    processing_profile_revision_id: uuid.UUID | None
    entries: list[IngestionEntryView]


@dataclass(frozen=True, slots=True)
class IngestionBatchCreationResult:
    """Internal result that distinguishes a new batch from a replay.

    The public ingestion route continues to return only ``IngestionBatchView``;
    recovery needs this bit to ensure it never grafts onto an existing batch.
    """

    view: IngestionBatchView
    created: bool


async def _batch_view(session: AsyncSession, batch: IngestionBatch) -> IngestionBatchView:
    rows = (
        await session.execute(
            select(IngestionEntry, Node)
            .join(Node, Node.id == IngestionEntry.node_id)
            .where(
                IngestionEntry.workspace_id == batch.workspace_id,
                Node.workspace_id == batch.workspace_id,
                Node.deleted_at.is_(None),
                IngestionEntry.batch_id == batch.id,
            )
            .order_by(IngestionEntry.position)
        )
    ).all()
    codes = await current_codes(session, batch.workspace_id, [node.id for _, node in rows])
    return IngestionBatchView(
        id=batch.id,
        client_operation_id=batch.client_operation_id,
        status=batch.status,
        mode=batch.mode,
        destination_node_id=batch.destination_node_id,
        processing_profile_revision_id=batch.processing_profile_revision_id,
        entries=[
            IngestionEntryView(
                id=entry.id,
                client_entry_id=entry.client_entry_id,
                node_id=node.id,
                observation_id=entry.observation_id,
                status=entry.status,
                provisional_name=node.provisional_name,
                code=codes.get(node.id),
            )
            for entry, node in rows
            if entry.observation_id is not None
        ],
    )


async def _require_node_in_workspace(
    session: AsyncSession, workspace_id: uuid.UUID, node_id: uuid.UUID
) -> Node:
    node = await session.scalar(
        select(Node)
        .where(
            Node.id == node_id,
            Node.workspace_id == workspace_id,
            Node.deleted_at.is_(None),
        )
        .with_for_update()
    )
    if node is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Unknown destination"
        )
    return node


def _effective_processing_intent(
    request: IngestionBatchCreate,
) -> Literal["none", "pinned", "default"]:
    """Retain legacy revision-ID behavior while making new capture choices explicit."""

    intent = request.processing_intent
    # "An ESP32, a DHT and a pressure sensor" would become a suggestion to split the photo.
    if any(entry.is_request for entry in request.entries):
        if intent not in (None, "none") or request.processing_profile_revision_id is not None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="A request waits for an assistant and is not processed as a capture",
            )
        return "none"
    if intent is None:
        return "pinned" if request.processing_profile_revision_id is not None else "none"
    if intent == "pinned" and request.processing_profile_revision_id is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="processing_intent=pinned requires processing_profile_revision_id",
        )
    if intent in {"none", "default"} and request.processing_profile_revision_id is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"processing_intent={intent} does not allow processing_profile_revision_id",
        )
    return intent


def _idempotency_request_bytes(request: IngestionBatchCreate) -> bytes:
    """Keep the normalized digest stable for captures sent before these fields existed."""

    excluded: dict[str, Any] = {}
    if request.processing_intent is None:
        excluded["processing_intent"] = True
    if not any(entry.is_request for entry in request.entries):
        excluded["entries"] = {"__all__": {"is_request"}}
    return request.model_dump_json(exclude=excluded, exclude_none=False).encode()


async def _require_processing_scope_for_capture(
    processing_intent: Literal["none", "pinned", "default"],
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> None:
    """Keep capture-only integrations from scheduling processing implicitly."""

    if principal.client_kind != "integration" or processing_intent == "none":
        return
    scopes = await session.scalar(
        select(IntegrationToken.scopes).where(IntegrationToken.session_id == principal.session_id)
    )
    if not isinstance(scopes, list) or "processing:run" not in scopes:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail={
                "code": "integration_scope_required",
                "message": "This integration credential cannot access this operation.",
            },
        )


async def _create_ingestion_batch_impl(
    request: IngestionBatchCreate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
    *,
    use_idempotency: bool = True,
    commit: bool = True,
) -> IngestionBatchCreationResult:
    processing_intent = _effective_processing_intent(request)
    if principal.client_kind == "integration" and any(e.is_request for e in request.entries):
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN, detail="Only a person can ask for something"
        )
    await _require_processing_scope_for_capture(processing_intent, principal, session)
    serialized_request = _idempotency_request_bytes(request)
    digest = request_digest(serialized_request)
    attempt = None
    if use_idempotency:
        operation_key = idempotency_key or str(request.client_operation_id)
        attempt = await begin_idempotent_operation(
            session,
            workspace_id=principal.workspace_id,
            scope_key="workspace:ingestion-batch",
            idempotency_key=operation_key,
            http_method="POST",
            request_path="/api/v1/ingestion-batches",
            digest=digest,
        )
        if attempt.replay_body is not None:
            return IngestionBatchCreationResult(
                view=IngestionBatchView.model_validate(attempt.replay_body),
                created=False,
            )

    existing = await session.scalar(
        select(IngestionBatch).where(
            IngestionBatch.workspace_id == principal.workspace_id,
            IngestionBatch.client_operation_id == request.client_operation_id,
        )
    )
    if existing is not None:
        if existing.manifest.get("request_hash") != digest.hex():
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The client operation ID was already used for a different manifest",
            )
        response = await _batch_view(session, existing)
        body = response.model_dump(mode="json")
        if attempt is not None:
            complete_idempotent_operation(
                attempt,
                response_status=status.HTTP_200_OK,
                response_body=body,
                resource_type="ingestion_batch",
                resource_id=existing.id,
            )
        if commit:
            await session.commit()
        return IngestionBatchCreationResult(view=response, created=False)

    destination_ids: set[uuid.UUID] = set()
    for entry in request.entries:
        destination_id = entry.destination_node_id or request.destination_node_id
        if destination_id is not None:
            destination_ids.add(destination_id)
    # A stable order prevents cross-batch deadlocks when entries target multiple
    # places.  Holding each live parent lock serializes capture with tombstoning.
    for destination_id in sorted(destination_ids, key=str):
        await _require_node_in_workspace(session, principal.workspace_id, destination_id)

    profile_revision: ProcessingProfileRevision | None = None
    if processing_intent == "default":
        profile_revision = await load_capture_default_revision(
            session,
            workspace_id=principal.workspace_id,
        )
    elif processing_intent == "pinned":
        assert request.processing_profile_revision_id is not None
        try:
            profile_revision = await load_active_profile_revision(
                session,
                workspace_id=principal.workspace_id,
                revision_id=request.processing_profile_revision_id,
            )
        except ProcessingProfileUnavailable as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=str(error),
            ) from error

    kind_keys = {entry.node_kind_key for entry in request.entries}
    kinds = {
        kind.stable_key: kind
        for kind in (
            await session.scalars(
                select(NodeKind).where(
                    NodeKind.workspace_id == principal.workspace_id,
                    NodeKind.stable_key.in_(kind_keys),
                    NodeKind.archived_at.is_(None),
                )
            )
        ).all()
    }
    missing_kinds = sorted(kind_keys - kinds.keys())
    if missing_kinds:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown node kinds: {', '.join(missing_kinds)}",
        )

    quantity_definition: AttributeDefinition | None = None
    if any(entry.quantity is not None for entry in request.entries):
        quantity_definition = await session.scalar(
            select(AttributeDefinition)
            .where(
                AttributeDefinition.workspace_id == principal.workspace_id,
                AttributeDefinition.stable_key == "quantity",
                AttributeDefinition.value_type == "number",
                AttributeDefinition.retired_at.is_(None),
            )
            .order_by(AttributeDefinition.revision.desc())
            .limit(1)
        )
        if quantity_definition is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="The workspace does not have an active numeric quantity attribute",
            )

    media_ids = {media_id for entry in request.entries for media_id in entry.media_asset_ids}
    available_media: dict[uuid.UUID, MediaAsset] = {}
    if media_ids:
        available_media = {
            media.id: media
            for media in (
                await session.scalars(
                    select(MediaAsset).where(
                        MediaAsset.workspace_id == principal.workspace_id,
                        MediaAsset.id.in_(media_ids),
                        MediaAsset.status == "available",
                    )
                )
            ).all()
        }
        missing_media = media_ids - available_media.keys()
        if missing_media:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="One or more media assets are unavailable",
            )

    now = datetime.now(UTC)
    batch = IngestionBatch(
        id=request.id,
        workspace_id=principal.workspace_id,
        client_operation_id=request.client_operation_id,
        created_by_account_id=principal.account_id,
        device_id=principal.device_id,
        destination_node_id=request.destination_node_id,
        processing_profile_revision_id=(profile_revision.id if profile_revision else None),
        mode=request.mode,
        status="accepted",
        title=request.title,
        manifest={
            "request_hash": digest.hex(),
            "entry_count": len(request.entries),
            "processing_intent": processing_intent,
        },
        accepted_at=now,
    )
    session.add(batch)
    await session.flush()
    created_records: list[tuple[IngestionEntryCreate, Node, Observation, IngestionEntry]] = []
    for position, entry_request in enumerate(request.entries):
        destination_id = entry_request.destination_node_id or request.destination_node_id
        node = Node(
            id=entry_request.node_id,
            workspace_id=principal.workspace_id,
            parent_id=destination_id,
            kind_id=kinds[entry_request.node_kind_key].id,
            created_by_account_id=principal.account_id,
            provisional_name=entry_request.provisional_name,
            record_state="captured",
            version=1,
        )
        observation = Observation(
            id=entry_request.observation_id,
            workspace_id=principal.workspace_id,
            node_id=node.id,
            kind=entry_request.kind,
            raw_user_text=entry_request.note,
            barcode_value=entry_request.barcode_value,
            device_id=principal.device_id,
            actor_account_id=principal.account_id,
            client_operation_id=entry_request.client_entry_id,
            captured_at=entry_request.captured_at,
            received_at=now,
        )
        ingestion_entry = IngestionEntry(
            id=entry_request.id,
            workspace_id=principal.workspace_id,
            batch_id=batch.id,
            client_entry_id=entry_request.client_entry_id,
            position=position,
            entry_type=entry_request.kind,
            status="accepted",
            destination_node_id=destination_id,
            node_id=node.id,
            observation_id=observation.id,
            note=entry_request.note,
            source_manifest={
                "media_asset_ids": [str(value) for value in entry_request.media_asset_ids],
                "expected_upload_count": entry_request.expected_upload_count,
                "declared_quantity": entry_request.quantity,
            },
            accepted_at=now,
        )
        created_records.append((entry_request, node, observation, ingestion_entry))

    session.add_all([node for _, node, _, _ in created_records])
    await session.flush()
    # A captured container receives the workspace's automatic code in this same
    # transaction, before projection, so the accepted batch and the projected
    # breadcrumbs agree with POST /nodes and the command batch.
    for entry_request, node, _observation, _entry in created_records:
        try:
            await auto_assign_if_enabled(
                session,
                workspace_id=principal.workspace_id,
                node=node,
                kind=kinds[entry_request.node_kind_key],
                actor_account_id=principal.account_id,
                operation_id=request.client_operation_id,
            )
        except RecordCodeError as error:
            raise record_code_http_exception(error) from error
    session.add_all([observation for _, _, observation, _ in created_records])
    await session.flush()
    session.add_all(
        [
            ObservationNodeLink(
                workspace_id=principal.workspace_id,
                observation_id=observation.id,
                node_id=node.id,
                role="origin",
                source_kind="capture",
            )
            for _, node, observation, _ in created_records
        ]
    )
    session.add_all(
        make_request(observation, node_id=node.id)
        for entry_request, node, observation, _ in created_records
        if entry_request.is_request
    )
    await session.flush()
    if quantity_definition is not None:
        session.add_all(
            [
                NodeAttributeValue(
                    id=uuid.uuid7(),
                    workspace_id=principal.workspace_id,
                    node_id=node.id,
                    attribute_definition_id=quantity_definition.id,
                    value=entry_request.quantity,
                    normalized_text=str(entry_request.quantity),
                    numeric_value=Decimal(entry_request.quantity),
                    source_kind="user",
                    review_state="accepted",
                    evidence_observation_id=observation.id,
                    is_current=True,
                )
                for entry_request, node, observation, _ in created_records
                if entry_request.quantity is not None
            ]
        )
        await session.flush()
    session.add_all([entry for _, _, _, entry in created_records])
    await session.flush()

    for entry_request, node, observation, _ in created_records:
        destination_id = entry_request.destination_node_id or request.destination_node_id
        session.add(
            ContainmentEvent(
                id=uuid.uuid7(),
                workspace_id=principal.workspace_id,
                node_id=node.id,
                previous_parent_id=None,
                new_parent_id=destination_id,
                actor_account_id=principal.account_id,
                device_id=principal.device_id,
                operation_id=entry_request.client_entry_id,
                node_version=1,
                occurred_at=entry_request.captured_at or now,
                reason="initial capture",
            )
        )
        for media_position, media_id in enumerate(entry_request.media_asset_ids):
            session.add(
                ObservationMedia(
                    workspace_id=principal.workspace_id,
                    observation_id=observation.id,
                    media_asset_id=media_id,
                    role="original",
                    position=media_position,
                )
            )
        session.add(
            ChangeEvent(
                id=uuid.uuid7(),
                workspace_id=principal.workspace_id,
                entity_type="node",
                entity_id=node.id,
                operation="created",
                entity_version=1,
                changed_fields={
                    "parent_id": str(destination_id) if destination_id else None,
                    **(
                        {"quantity": entry_request.quantity}
                        if entry_request.quantity is not None
                        else {}
                    ),
                },
                operation_id=entry_request.client_entry_id,
            )
        )
        enqueue_outbox(
            session,
            workspace_id=principal.workspace_id,
            event_key=f"node:{node.id}:project:1",
            topic="catalogue.project",
            aggregate_type="node",
            aggregate_id=node.id,
            payload={"node_id": str(node.id), "source_version": 1},
            priority=20,
        )

    await session.flush()
    if profile_revision is not None:
        for _, _, _, scheduled_entry in created_records:
            await schedule_ingestion_entry(
                session,
                batch=batch,
                entry=scheduled_entry,
                profile_revision=profile_revision,
                requested_by_account_id=principal.account_id,
            )

    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action="ingestion_batch.accepted",
            subject_type="ingestion_batch",
            subject_id=batch.id,
            operation_id=request.client_operation_id,
            detail={"entry_count": len(request.entries)},
            occurred_at=now,
        )
    )
    await session.flush()
    if len(created_records) <= 20:
        for _, node, _, _ in created_records:
            await project_catalogue_node(
                session,
                workspace_id=principal.workspace_id,
                node_id=node.id,
                source_version=node.version,
            )
    response = await _batch_view(session, batch)
    body = response.model_dump(mode="json")
    if attempt is not None:
        complete_idempotent_operation(
            attempt,
            response_status=status.HTTP_201_CREATED,
            response_body=body,
            resource_type="ingestion_batch",
            resource_id=batch.id,
        )
    if commit:
        await session.commit()
    return IngestionBatchCreationResult(view=response, created=True)


@router.post("", response_model=IngestionBatchView, status_code=status.HTTP_201_CREATED)
async def create_ingestion_batch(
    request: IngestionBatchCreate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> IngestionBatchView:
    result = await _create_ingestion_batch_impl(
        request,
        principal,
        session,
        idempotency_key,
    )
    return result.view


@router.get("/{batch_id}", response_model=IngestionBatchView)
async def get_ingestion_batch(
    batch_id: uuid.UUID,
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> IngestionBatchView:
    batch = await session.scalar(
        select(IngestionBatch).where(
            IngestionBatch.id == batch_id,
            IngestionBatch.workspace_id == principal.workspace_id,
        )
    )
    if batch is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Batch not found")
    return await _batch_view(session, batch)
