from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime

from fastapi import APIRouter, Header, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select, text, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm.attributes import set_committed_value

from pandary.api.command_support import (
    command_context as _command_context,
)
from pandary.api.command_support import (
    command_http_exception as _command_http_exception,
)
from pandary.api.conflicts import assert_expected_version
from pandary.api.node_access import load_node as _load_node
from pandary.api.node_models import NodeCollectionsView, NodeCollectionView
from pandary.db.models import (
    AuditEvent,
    ChangeEvent,
    Collection,
    Node,
    NodeCollectionMembership,
)
from pandary.dependencies import (
    CsrfPrincipal,
    DatabaseSession,
    PrincipalDependency,
)
from pandary.domain import node_commands as _commands
from pandary.domain.commands import CommandError
from pandary.domain.operations import (
    IdempotencyAttempt,
    begin_idempotent_operation,
    complete_idempotent_operation,
    request_digest,
)
from pandary.domain.operations import (
    canonical_uuid_parameter as _canonical_uuid_parameter,
)

router = APIRouter(prefix="/collections", tags=["collections"])
node_collections_router = APIRouter(prefix="/nodes", tags=["collections"])

COLLECTION_MEMBERSHIP_LIMIT = 100


class CollectionView(BaseModel):
    id: uuid.UUID
    display_name: str
    normalized_name: str
    revision: int
    archived_at: datetime | None
    created_at: datetime
    updated_at: datetime
    member_count: int


class CollectionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    operation_id: uuid.UUID | None = None
    display_name: str = Field(min_length=1, max_length=240)

    @field_validator("display_name")
    @classmethod
    def normalize_display_name(cls, value: str) -> str:
        normalized = " ".join(value.strip().split())
        if not normalized:
            raise ValueError("Collection name must not be blank")
        return normalized


class CollectionPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: uuid.UUID | None = None
    expected_revision: int = Field(ge=1)
    display_name: str | None = Field(default=None, min_length=1, max_length=240)

    @field_validator("display_name")
    @classmethod
    def normalize_display_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        normalized = " ".join(value.strip().split())
        if not normalized:
            raise ValueError("Collection name must not be blank")
        return normalized

    @model_validator(mode="after")
    def requires_change(self) -> CollectionPatch:
        if "display_name" not in self.model_fields_set:
            raise ValueError("At least one editable collection field is required")
        return self


class CollectionLifecycle(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: uuid.UUID | None = None
    expected_revision: int = Field(ge=1)


class NodeCollectionsReplace(BaseModel):
    model_config = ConfigDict(extra="forbid")

    operation_id: uuid.UUID | None = None
    expected_membership_version: int = Field(ge=1)
    collection_ids: list[uuid.UUID] = Field(
        default_factory=list,
        max_length=COLLECTION_MEMBERSHIP_LIMIT,
    )

    @field_validator("collection_ids")
    @classmethod
    def canonical_collection_ids(cls, value: list[uuid.UUID]) -> list[uuid.UUID]:
        # A desired set, rather than request ordering, is the durable operation
        # identity. Canonical UUID ordering also gives every caller the same lock
        # order when membership changes race.
        return sorted(set(value))


def _normalized_collection_name(display_name: str) -> str:
    return display_name.casefold()


def _collection_view(collection: Collection, *, member_count: int = 0) -> CollectionView:
    return CollectionView(
        id=collection.id,
        display_name=collection.display_name,
        normalized_name=collection.normalized_name,
        revision=collection.revision,
        archived_at=collection.archived_at,
        created_at=collection.created_at,
        updated_at=collection.updated_at,
        member_count=member_count,
    )


async def _collection_member_count(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    collection_id: uuid.UUID,
) -> int:
    """Count retained memberships without loading nodes or changing projections."""

    return int(
        await session.scalar(
            select(func.count())
            .select_from(NodeCollectionMembership)
            .where(
                NodeCollectionMembership.workspace_id == workspace_id,
                NodeCollectionMembership.collection_id == collection_id,
            )
        )
        or 0
    )


async def _collection_replay_view(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    replay_body: dict[str, object],
) -> CollectionView:
    """Upgrade pre-member-count idempotency bodies without changing their identity."""

    if "member_count" in replay_body:
        return CollectionView.model_validate(replay_body)
    collection_id = uuid.UUID(str(replay_body["id"]))
    body = dict(replay_body)
    body["member_count"] = await _collection_member_count(
        session,
        workspace_id=workspace_id,
        collection_id=collection_id,
    )
    return CollectionView.model_validate(body)


def _record_collection_change(
    session: DatabaseSession,
    *,
    collection: Collection,
    operation: str,
    operation_id: uuid.UUID,
    changed_fields: dict[str, object],
) -> None:
    session.add(
        ChangeEvent(
            id=uuid.uuid7(),
            workspace_id=collection.workspace_id,
            entity_type="collection",
            entity_id=collection.id,
            operation=operation,
            entity_version=collection.revision,
            changed_fields=changed_fields,
            operation_id=operation_id,
        )
    )


def _record_membership_change(
    session: DatabaseSession,
    *,
    node: Node,
    operation_id: uuid.UUID,
    changed_fields: dict[str, object],
) -> None:
    session.add(
        ChangeEvent(
            id=uuid.uuid7(),
            workspace_id=node.workspace_id,
            entity_type="node_collection_membership",
            entity_id=node.id,
            operation="replaced",
            entity_version=node.collection_membership_version,
            changed_fields=changed_fields,
            operation_id=operation_id,
        )
    )


async def _version_collection_memberships(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    collection: Collection,
    archived: bool,
    operation_id: uuid.UUID,
) -> None:
    """Version every retained node membership when collection activity changes."""

    member_nodes = list(
        (
            await session.scalars(
                select(Node)
                .join(
                    NodeCollectionMembership,
                    (NodeCollectionMembership.workspace_id == Node.workspace_id)
                    & (NodeCollectionMembership.node_id == Node.id),
                )
                .where(
                    Node.workspace_id == workspace_id,
                    NodeCollectionMembership.workspace_id == workspace_id,
                    NodeCollectionMembership.collection_id == collection.id,
                )
                .order_by(Node.id)
                .with_for_update(of=Node)
            )
        ).all()
    )
    if not member_nodes:
        return

    previous_versions = {node.id: node.collection_membership_version for node in member_nodes}
    original_updated_at = {node.id: node.updated_at for node in member_nodes}
    await session.execute(
        update(Node)
        .where(
            Node.workspace_id == workspace_id,
            Node.id.in_(list(previous_versions)),
        )
        .values(
            collection_membership_version=Node.collection_membership_version + 1,
            # TimestampMixin supplies an ORM onupdate default even for an
            # UPDATE constructed from the mapped table. Explicitly assigning
            # the column to itself suppresses that default without per-node
            # CASE binds.
            updated_at=Node.updated_at,
        )
        .execution_options(synchronize_session=False)
    )
    lifecycle = "archived" if archived else "restored"
    for node in member_nodes:
        new_version = previous_versions[node.id] + 1
        # Keep the identity map explicit for callers building the response in
        # this transaction after the Core update.
        set_committed_value(node, "collection_membership_version", new_version)
        set_committed_value(node, "updated_at", original_updated_at[node.id])
        session.add(
            ChangeEvent(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                entity_type="node_collection_membership",
                entity_id=node.id,
                operation=f"collection_{lifecycle}",
                entity_version=new_version,
                changed_fields={
                    "collection_id": str(collection.id),
                    "collection_lifecycle": lifecycle,
                    "active": not archived,
                    "archived_at": (
                        collection.archived_at.isoformat()
                        if collection.archived_at is not None
                        else None
                    ),
                    "collection_revision": collection.revision,
                    "collection_membership_version": new_version,
                },
                operation_id=operation_id,
            )
        )


def _collection_operation_id(
    *, operation_id: uuid.UUID | None, idempotency_key: str | None
) -> uuid.UUID:
    parsed_idempotency_key = (
        _canonical_uuid_parameter(idempotency_key, parameter_name="Idempotency-Key")
        if idempotency_key is not None
        else None
    )
    if (
        parsed_idempotency_key is not None
        and operation_id is not None
        and parsed_idempotency_key != operation_id
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="operation_id and Idempotency-Key must be the same canonical UUID",
        )
    return operation_id or parsed_idempotency_key or uuid.uuid7()


async def _lock_collection_lifecycle(session: DatabaseSession, *, workspace_id: uuid.UUID) -> None:
    """Serialize normalized-name checks across independent lifecycle operations."""

    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 3))"),
        {"key": f"{workspace_id}:collection-lifecycle"},
    )


async def _collection_attempt(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    operation_id: uuid.UUID,
    http_method: str,
    request_path: str,
    payload: dict[str, object],
) -> IdempotencyAttempt:
    return await begin_idempotent_operation(
        session,
        workspace_id=workspace_id,
        scope_key="workspace:collection-lifecycle",
        idempotency_key=str(operation_id),
        http_method=http_method,
        request_path=request_path,
        digest=request_digest(
            json.dumps(payload, sort_keys=True, separators=(",", ":"), default=str).encode()
        ),
    )


def _record_collection_audit(
    session: DatabaseSession,
    principal: CsrfPrincipal,
    *,
    action: str,
    collection: Collection,
    operation_id: uuid.UUID,
    detail: dict[str, object],
) -> None:
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action=action,
            subject_type="collection",
            subject_id=collection.id,
            operation_id=operation_id,
            detail={
                "display_name": collection.display_name,
                "normalized_name": collection.normalized_name,
                "revision": collection.revision,
                **detail,
            },
            occurred_at=datetime.now(UTC),
        )
    )


async def _load_collection(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    collection_id: uuid.UUID,
    for_update: bool = False,
) -> Collection:
    query = select(Collection).where(
        Collection.workspace_id == workspace_id,
        Collection.id == collection_id,
    )
    if for_update:
        query = query.with_for_update()
    collection = await session.scalar(query)
    if collection is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Collection not found")
    return collection


async def _active_node_collection_views(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
) -> list[NodeCollectionView]:
    rows = (
        (
            await session.execute(
                select(Collection)
                .join(
                    NodeCollectionMembership,
                    (NodeCollectionMembership.collection_id == Collection.id)
                    & (NodeCollectionMembership.workspace_id == Collection.workspace_id),
                )
                .where(
                    Collection.workspace_id == workspace_id,
                    Collection.archived_at.is_(None),
                    NodeCollectionMembership.workspace_id == workspace_id,
                    NodeCollectionMembership.node_id == node_id,
                )
                .order_by(Collection.display_name, Collection.id)
            )
        )
        .scalars()
        .all()
    )
    return [
        NodeCollectionView(
            id=collection.id,
            display_name=collection.display_name,
            normalized_name=collection.normalized_name,
            revision=collection.revision,
            archived_at=collection.archived_at,
        )
        for collection in rows
    ]


@router.get("", response_model=list[CollectionView])
async def list_collections(
    principal: PrincipalDependency,
    session: DatabaseSession,
    include_archived: bool = Query(default=False),
) -> list[CollectionView]:
    member_count = func.count(NodeCollectionMembership.collection_id).label("member_count")
    query = (
        select(Collection, member_count)
        .outerjoin(
            NodeCollectionMembership,
            (NodeCollectionMembership.workspace_id == Collection.workspace_id)
            & (NodeCollectionMembership.collection_id == Collection.id),
        )
        .where(Collection.workspace_id == principal.workspace_id)
        .group_by(Collection.id)
    )
    if not include_archived:
        query = query.where(Collection.archived_at.is_(None))
    rows = (await session.execute(query.order_by(Collection.display_name, Collection.id))).all()
    return [_collection_view(collection, member_count=int(count)) for collection, count in rows]


@router.post("", response_model=CollectionView, status_code=status.HTTP_201_CREATED)
async def create_collection(
    request: CollectionCreate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> CollectionView:
    operation_id = _collection_operation_id(
        operation_id=request.operation_id,
        idempotency_key=idempotency_key,
    )
    normalized_name = _normalized_collection_name(request.display_name)
    attempt = await _collection_attempt(
        session,
        workspace_id=principal.workspace_id,
        operation_id=operation_id,
        http_method="POST",
        request_path="/api/v1/collections",
        payload={
            "action": "create",
            "collection_id": str(request.id),
            "display_name": request.display_name,
            "normalized_name": normalized_name,
        },
    )
    if attempt.replay_body is not None:
        return await _collection_replay_view(
            session,
            workspace_id=principal.workspace_id,
            replay_body=attempt.replay_body,
        )
    await _lock_collection_lifecycle(session, workspace_id=principal.workspace_id)
    if await session.scalar(select(Collection.id).where(Collection.id == request.id)) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Collection ID already exists"
        )
    if (
        await session.scalar(
            select(Collection.id).where(
                Collection.workspace_id == principal.workspace_id,
                Collection.normalized_name == normalized_name,
            )
        )
        is not None
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A collection already uses this normalized name",
        )
    collection = Collection(
        id=request.id,
        workspace_id=principal.workspace_id,
        display_name=request.display_name,
        normalized_name=normalized_name,
        revision=1,
    )
    session.add(collection)
    try:
        await session.flush()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A collection already uses this identity or normalized name",
        ) from error
    await session.refresh(collection)
    _record_collection_audit(
        session,
        principal,
        action="collection.created",
        collection=collection,
        operation_id=operation_id,
        detail={},
    )
    _record_collection_change(
        session,
        collection=collection,
        operation="created",
        operation_id=operation_id,
        changed_fields={"display_name": collection.display_name},
    )
    response = _collection_view(collection)
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_201_CREATED,
        response_body=response.model_dump(mode="json"),
        resource_type="collection",
        resource_id=collection.id,
    )
    await session.commit()
    return response


@router.patch("/{collection_id}", response_model=CollectionView)
async def update_collection(
    collection_id: uuid.UUID,
    request: CollectionPatch,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> CollectionView:
    operation_id = _collection_operation_id(
        operation_id=request.operation_id,
        idempotency_key=idempotency_key,
    )
    normalized_name = (
        _normalized_collection_name(request.display_name)
        if request.display_name is not None
        else None
    )
    attempt = await _collection_attempt(
        session,
        workspace_id=principal.workspace_id,
        operation_id=operation_id,
        http_method="PATCH",
        request_path=f"/api/v1/collections/{collection_id}",
        payload={
            "action": "update",
            "collection_id": str(collection_id),
            "expected_revision": request.expected_revision,
            "display_name": request.display_name,
            "normalized_name": normalized_name,
        },
    )
    if attempt.replay_body is not None:
        return await _collection_replay_view(
            session,
            workspace_id=principal.workspace_id,
            replay_body=attempt.replay_body,
        )
    await _lock_collection_lifecycle(session, workspace_id=principal.workspace_id)
    collection = await _load_collection(
        session,
        workspace_id=principal.workspace_id,
        collection_id=collection_id,
        for_update=True,
    )
    assert_expected_version(
        current_version=collection.revision,
        expected_version=request.expected_revision,
    )
    if normalized_name is not None:
        duplicate = await session.scalar(
            select(Collection.id).where(
                Collection.workspace_id == principal.workspace_id,
                Collection.normalized_name == normalized_name,
                Collection.id != collection.id,
            )
        )
        if duplicate is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="A collection already uses this normalized name",
            )
        collection.display_name = request.display_name or collection.display_name
        collection.normalized_name = normalized_name
    collection.revision += 1
    await session.flush()
    await session.refresh(collection)
    _record_collection_audit(
        session,
        principal,
        action="collection.updated",
        collection=collection,
        operation_id=operation_id,
        detail={},
    )
    _record_collection_change(
        session,
        collection=collection,
        operation="updated",
        operation_id=operation_id,
        changed_fields={"display_name": collection.display_name},
    )
    response = _collection_view(
        collection,
        member_count=await _collection_member_count(
            session,
            workspace_id=principal.workspace_id,
            collection_id=collection.id,
        ),
    )
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="collection",
        resource_id=collection.id,
    )
    await session.commit()
    return response


async def _set_collection_archive_state(
    collection_id: uuid.UUID,
    request: CollectionLifecycle,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    *,
    archived: bool,
    idempotency_key: str | None,
) -> CollectionView:
    operation_id = _collection_operation_id(
        operation_id=request.operation_id,
        idempotency_key=idempotency_key,
    )
    action = "archive" if archived else "restore"
    attempt = await _collection_attempt(
        session,
        workspace_id=principal.workspace_id,
        operation_id=operation_id,
        http_method="POST",
        request_path=f"/api/v1/collections/{collection_id}/{action}",
        payload={
            "action": action,
            "collection_id": str(collection_id),
            "expected_revision": request.expected_revision,
        },
    )
    if attempt.replay_body is not None:
        return await _collection_replay_view(
            session,
            workspace_id=principal.workspace_id,
            replay_body=attempt.replay_body,
        )
    await _lock_collection_lifecycle(session, workspace_id=principal.workspace_id)
    collection = await _load_collection(
        session,
        workspace_id=principal.workspace_id,
        collection_id=collection_id,
        for_update=True,
    )
    assert_expected_version(
        current_version=collection.revision,
        expected_version=request.expected_revision,
    )
    if archived:
        if collection.archived_at is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Collection is already archived",
            )
        collection.archived_at = datetime.now(UTC)
        audit_action = "collection.archived"
    else:
        if collection.archived_at is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Collection is already active",
            )
        collection.archived_at = None
        audit_action = "collection.restored"
    collection.revision += 1
    await session.flush()
    await session.refresh(collection)
    await _version_collection_memberships(
        session,
        workspace_id=principal.workspace_id,
        collection=collection,
        archived=archived,
        operation_id=operation_id,
    )
    _record_collection_audit(
        session,
        principal,
        action=audit_action,
        collection=collection,
        operation_id=operation_id,
        detail={},
    )
    archived_at = collection.archived_at
    _record_collection_change(
        session,
        collection=collection,
        operation=audit_action.removeprefix("collection."),
        operation_id=operation_id,
        changed_fields={
            "archived_at": archived_at.isoformat() if archived_at is not None else None
        },
    )
    response = _collection_view(
        collection,
        member_count=await _collection_member_count(
            session,
            workspace_id=principal.workspace_id,
            collection_id=collection.id,
        ),
    )
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="collection",
        resource_id=collection.id,
    )
    await session.commit()
    return response


@router.post("/{collection_id}/archive", response_model=CollectionView)
async def archive_collection(
    collection_id: uuid.UUID,
    request: CollectionLifecycle,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> CollectionView:
    return await _set_collection_archive_state(
        collection_id,
        request,
        principal,
        session,
        archived=True,
        idempotency_key=idempotency_key,
    )


@router.post("/{collection_id}/restore", response_model=CollectionView)
async def restore_collection(
    collection_id: uuid.UUID,
    request: CollectionLifecycle,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> CollectionView:
    return await _set_collection_archive_state(
        collection_id,
        request,
        principal,
        session,
        archived=False,
        idempotency_key=idempotency_key,
    )


@node_collections_router.put("/{node_id}/collections", response_model=NodeCollectionsView)
async def replace_node_collections(
    node_id: uuid.UUID,
    request: NodeCollectionsReplace,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> NodeCollectionsView:
    operation_id = _collection_operation_id(
        operation_id=request.operation_id,
        idempotency_key=idempotency_key,
    )
    request_path = f"/api/v1/nodes/{node_id}/collections"
    requested_ids = [str(collection_id) for collection_id in request.collection_ids]
    attempt = await _collection_attempt(
        session,
        workspace_id=principal.workspace_id,
        operation_id=operation_id,
        http_method="PUT",
        request_path=request_path,
        payload={
            "action": "replace_memberships",
            "node_id": str(node_id),
            "expected_membership_version": request.expected_membership_version,
            "collection_ids": requested_ids,
        },
    )
    if attempt.replay_body is not None:
        return NodeCollectionsView.model_validate(attempt.replay_body)

    # Collection lifecycle is the first lock in the protocol. It serialises this
    # route with archive/restore and the command batch, so taking the record before
    # the requested collections here cannot deadlock with either of them.
    context = _command_context(
        session,
        principal,
        operation_id=operation_id or uuid.uuid7(),
    )
    await _commands.lock_collection_lifecycle(context)
    node = await _load_node(session, principal.workspace_id, node_id, for_update=True)
    assert_expected_version(
        current_version=node.collection_membership_version,
        expected_version=request.expected_membership_version,
    )
    try:
        requested_collections = [
            await _commands.lock_collection(context, collection_id)
            for collection_id in request.collection_ids
        ]
        await _commands.set_collections(
            context,
            node,
            collections=requested_collections,
        )
    except CommandError as error:
        raise _command_http_exception(error) from error
    await session.flush()
    response = NodeCollectionsView(
        node_id=node.id,
        collection_membership_version=node.collection_membership_version,
        collections=await _active_node_collection_views(
            session,
            workspace_id=principal.workspace_id,
            node_id=node.id,
        ),
    )
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="node",
        resource_id=node.id,
    )
    await session.commit()
    return response


__all__ = ["node_collections_router", "router"]
