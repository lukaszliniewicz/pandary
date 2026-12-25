"""Workspace-shared saved catalogue views: a name for a set of search filters."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, Query, Response, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.api.catalogue import SearchMode, SemanticSource
from pandary.api.conflicts import assert_expected_version
from pandary.db.models import (
    AttributeDefinition,
    AuditEvent,
    Collection,
    Node,
    NodeKind,
    SavedView,
    Taxon,
)
from pandary.dependencies import CsrfPrincipal, DatabaseSession, PrincipalDependency
from pandary.domain.display_titles import resolve_display_titles
from pandary.search.embeddings import CatalogueSearchScope
from pandary.search.property_filters import (
    PropertyFilter,
    ResolvedPropertyDefinition,
    definition_accepts_filter,
    resolve_current_property_definitions,
)
from pandary.texts import phrase

router = APIRouter(prefix="/catalogue/views", tags=["saved-views"])

SAVED_VIEW_LIMIT = 50


class SavedViewQuery(BaseModel):
    """The catalogue search filters a view stores, never its results."""

    model_config = ConfigDict(extra="forbid")

    q: str | None = Field(default=None, max_length=500)
    search_mode: SearchMode | None = None
    semantic_sources: list[SemanticSource] | None = None
    scope: CatalogueSearchScope | None = None
    kind: str | None = Field(default=None, max_length=80)
    state: str | None = Field(default=None, max_length=24)
    location_id: uuid.UUID | None = None
    collection_id: uuid.UUID | None = None
    category_id: uuid.UUID | None = None
    category_state: Literal["none", "suggested"] | None = None
    material: str | None = Field(default=None, max_length=160)
    colour: str | None = Field(default=None, max_length=160)
    condition: str | None = Field(default=None, max_length=160)
    tag: str | None = Field(default=None, max_length=200)
    loose_only: bool | None = None
    include_archived: bool | None = None
    property_filters: list[PropertyFilter] | None = Field(default=None, max_length=12)

    @field_validator("property_filters")
    @classmethod
    def reject_duplicate_property_filters(
        cls, value: list[PropertyFilter] | None
    ) -> list[PropertyFilter] | None:
        if value is None:
            return None
        identities = [(item.key, item.operator) for item in value]
        if len(identities) != len(set(identities)):
            raise ValueError("Duplicate property filter key and operator")
        return value

    def stored_query(self) -> dict[str, object]:
        dumped = self.model_dump(mode="json", exclude_unset=True, exclude_none=True)
        stored: dict[str, object] = {}
        for field, value in dumped.items():
            if isinstance(value, str) and not value.strip():
                continue
            if value is False or value == []:
                continue
            stored[field] = value
        # Left out, these would mean one thing to the search and another to a client
        # that fills in its own preference, so the search's defaults are written down.
        stored.setdefault("search_mode", "lexical")
        stored.setdefault("scope", "everything")
        return stored


def _normalize_view_name(value: str) -> str:
    normalized = " ".join(value.strip().split())
    if not normalized:
        raise ValueError("Saved view name must not be blank")
    return normalized


class SavedViewCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    name: str = Field(min_length=1, max_length=80)
    query: SavedViewQuery

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str) -> str:
        return _normalize_view_name(value)


class SavedViewPatch(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    name: str | None = Field(default=None, min_length=1, max_length=80)
    query: SavedViewQuery | None = None

    @field_validator("name")
    @classmethod
    def normalize_name(cls, value: str | None) -> str | None:
        if value is None:
            return None
        return _normalize_view_name(value)

    @model_validator(mode="after")
    def requires_change(self) -> SavedViewPatch:
        if "name" not in self.model_fields_set and "query" not in self.model_fields_set:
            raise ValueError("At least one of name or query is required")
        if "name" in self.model_fields_set and self.name is None:
            raise ValueError("Saved view name must not be null")
        if "query" in self.model_fields_set and self.query is None:
            raise ValueError("Saved view query must be an object")
        return self


class MissingReferenceView(BaseModel):
    field: str
    key: str | None
    label: str | None


class SavedViewView(BaseModel):
    id: uuid.UUID
    name: str
    normalized_name: str
    query: dict[str, object]
    revision: int
    created_at: datetime
    updated_at: datetime
    missing: list[MissingReferenceView]


class SavedViewListResponse(BaseModel):
    views: list[SavedViewView]
    limit: int


def _normalized_view_name(name: str) -> str:
    return name.casefold()


def _query_uuid(query: dict[str, object], field: str) -> uuid.UUID | None:
    value = query.get(field)
    if value is None:
        return None
    try:
        return uuid.UUID(str(value))
    except ValueError:
        return None


def _property_filter_key(item: object) -> str | None:
    if not isinstance(item, dict):
        return None
    key = item.get("key")
    return key if isinstance(key, str) else None


async def _resolve_missing_for_queries(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    queries: list[dict[str, object]],
) -> list[list[MissingReferenceView]]:
    """Resolve every view's dangling references in a fixed number of queries."""

    category_ids: set[uuid.UUID] = set()
    collection_ids: set[uuid.UUID] = set()
    location_ids: set[uuid.UUID] = set()
    kind_keys: set[str] = set()
    property_keys: set[str] = set()
    for query in queries:
        if (category_id := _query_uuid(query, "category_id")) is not None:
            category_ids.add(category_id)
        if (collection_id := _query_uuid(query, "collection_id")) is not None:
            collection_ids.add(collection_id)
        if (location_id := _query_uuid(query, "location_id")) is not None:
            location_ids.add(location_id)
        kind = query.get("kind")
        if isinstance(kind, str) and kind:
            kind_keys.add(kind)
        filters = query.get("property_filters")
        if isinstance(filters, list):
            for item in filters:
                if (key := _property_filter_key(item)) is not None:
                    property_keys.add(key)

    taxons: dict[uuid.UUID, Taxon] = {}
    if category_ids:
        taxon_rows = (
            await session.scalars(
                select(Taxon).where(
                    Taxon.workspace_id == workspace_id,
                    Taxon.id.in_(category_ids),
                )
            )
        ).all()
        taxons = {row.id: row for row in taxon_rows}
    collections: dict[uuid.UUID, Collection] = {}
    if collection_ids:
        collection_rows = (
            await session.scalars(
                select(Collection).where(
                    Collection.workspace_id == workspace_id,
                    Collection.id.in_(collection_ids),
                )
            )
        ).all()
        collections = {row.id: row for row in collection_rows}
    nodes: dict[uuid.UUID, Node] = {}
    node_labels: dict[uuid.UUID, str | None] = {}
    if location_ids:
        node_rows = list(
            (
                await session.scalars(
                    select(Node).where(
                        Node.workspace_id == workspace_id,
                        Node.id.in_(location_ids),
                    )
                )
            ).all()
        )
        nodes = {row.id: row for row in node_rows}
        titles = await resolve_display_titles(session, workspace_id, node_rows)
        for node_id in nodes:
            display = titles.get(node_id)
            title = display.title if display is not None else None
            node_labels[node_id] = (
                title.strip() if isinstance(title, str) and title.strip() else None
            )
    kinds: dict[str, NodeKind] = {}
    if kind_keys:
        kind_rows = (
            await session.scalars(
                select(NodeKind).where(
                    NodeKind.workspace_id == workspace_id,
                    NodeKind.stable_key.in_(kind_keys),
                )
            )
        ).all()
        kinds = {row.stable_key: row for row in kind_rows}
    definition_labels: dict[str, str] = {}
    definitions: dict[str, ResolvedPropertyDefinition] = {}
    if property_keys:
        definition_rows = (
            await session.scalars(
                select(AttributeDefinition)
                .where(
                    AttributeDefinition.workspace_id == workspace_id,
                    AttributeDefinition.stable_key.in_(property_keys),
                )
                .order_by(
                    AttributeDefinition.stable_key,
                    AttributeDefinition.revision.desc(),
                    AttributeDefinition.id.desc(),
                )
            )
        ).all()
        for definition in definition_rows:
            definition_labels.setdefault(definition.stable_key, definition.display_name)
        definitions = await resolve_current_property_definitions(
            session,
            workspace_id=workspace_id,
            keys=sorted(property_keys),
        )

    results: list[list[MissingReferenceView]] = []
    for query in queries:
        missing: list[MissingReferenceView] = []
        category_value = query.get("category_id")
        if category_value is not None:
            category_id = _query_uuid(query, "category_id")
            taxon = taxons.get(category_id) if category_id is not None else None
            if (
                taxon is None
                or taxon.archived_at is not None
                or taxon.governance_state != "governed"
            ):
                missing.append(
                    MissingReferenceView(
                        field="category_id",
                        key=None,
                        label=taxon.display_name if taxon is not None else None,
                    )
                )
        collection_value = query.get("collection_id")
        if collection_value is not None:
            collection_id = _query_uuid(query, "collection_id")
            collection = collections.get(collection_id) if collection_id is not None else None
            if collection is None or collection.archived_at is not None:
                missing.append(
                    MissingReferenceView(
                        field="collection_id",
                        key=None,
                        label=collection.display_name if collection is not None else None,
                    )
                )
        location_value = query.get("location_id")
        if location_value is not None:
            location_id = _query_uuid(query, "location_id")
            node = nodes.get(location_id) if location_id is not None else None
            if node is None or node.deleted_at is not None:
                missing.append(
                    MissingReferenceView(
                        field="location_id",
                        key=None,
                        label=node_labels.get(node.id) if node is not None else None,
                    )
                )
        kind_value = query.get("kind")
        if isinstance(kind_value, str) and kind_value:
            kind = kinds.get(kind_value)
            if kind is None or kind.archived_at is not None:
                missing.append(
                    MissingReferenceView(
                        field="kind",
                        key=kind_value,
                        label=kind.display_name if kind is not None else None,
                    )
                )
        filters = query.get("property_filters")
        if isinstance(filters, list):
            seen_keys: set[str] = set()
            for item in filters:
                key = _property_filter_key(item)
                if key is None or key in seen_keys:
                    continue
                seen_keys.add(key)
                filter_item: PropertyFilter | None
                try:
                    filter_item = PropertyFilter.model_validate(item)
                except ValueError:
                    filter_item = None
                usable = (
                    definition_accepts_filter(definitions.get(key), filter_item)
                    if filter_item is not None
                    else False
                )
                if not usable:
                    missing.append(
                        MissingReferenceView(
                            field="property_filters",
                            key=key,
                            label=definition_labels.get(key),
                        )
                    )
        results.append(missing)
    return results


def _missing_sentence(entry: MissingReferenceView) -> str:
    if entry.field == "category_id":
        return (
            "The selected category no longer exists or is not available. "
            "Choose another category or remove the filter."
        )
    if entry.field == "collection_id":
        return (
            "The selected collection no longer exists or is archived. "
            "Choose another collection or remove the filter."
        )
    if entry.field == "location_id":
        return (
            "The selected place no longer exists or was deleted. "
            "Choose another place or remove the filter."
        )
    if entry.field == "kind":
        return (
            "The selected kind no longer exists or is archived. "
            "Choose another kind or remove the filter."
        )
    return (
        f"The {entry.key!r} property is no longer available for filtering. "
        "Remove it or choose another property."
    )


async def _assert_missing_unchanged(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    new_query: dict[str, object],
    old_query: dict[str, object] | None,
) -> None:
    missing = (
        await _resolve_missing_for_queries(session, workspace_id=workspace_id, queries=[new_query])
    )[0]
    for entry in missing:
        if old_query is not None and old_query.get(entry.field) == new_query.get(entry.field):
            continue
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=_missing_sentence(entry),
        )


async def _lock_saved_view_lifecycle(session: AsyncSession, *, workspace_id: uuid.UUID) -> None:
    """Serialize view creation and renaming for one workspace."""

    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 4))"),
        {"key": f"{workspace_id}:saved-view-lifecycle"},
    )


async def _load_saved_view(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    view_id: uuid.UUID,
    for_update: bool = False,
) -> SavedView:
    query = select(SavedView).where(
        SavedView.workspace_id == workspace_id,
        SavedView.id == view_id,
    )
    if for_update:
        query = query.with_for_update()
    view = await session.scalar(query)
    if view is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Saved view not found")
    return view


def _record_saved_view_audit(
    session: AsyncSession,
    principal: CsrfPrincipal,
    *,
    action: str,
    view: SavedView,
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
            subject_type="saved_view",
            subject_id=view.id,
            operation_id=operation_id,
            detail={
                "name": view.name,
                "normalized_name": view.normalized_name,
                "revision": view.revision,
                **detail,
            },
            occurred_at=datetime.now(UTC),
        )
    )


def _saved_view_view(view: SavedView, missing: list[MissingReferenceView]) -> SavedViewView:
    return SavedViewView(
        id=view.id,
        name=view.name,
        normalized_name=view.normalized_name,
        query=view.query,
        revision=view.revision,
        created_at=view.created_at,
        updated_at=view.updated_at,
        missing=missing,
    )


async def _saved_view_response(session: AsyncSession, view: SavedView) -> SavedViewView:
    missing = await _resolve_missing_for_queries(
        session,
        workspace_id=view.workspace_id,
        queries=[view.query],
    )
    return _saved_view_view(view, missing[0])


@router.get("", response_model=SavedViewListResponse)
async def list_saved_views(
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> SavedViewListResponse:
    views = list(
        (
            await session.scalars(
                select(SavedView)
                .where(SavedView.workspace_id == principal.workspace_id)
                .order_by(SavedView.normalized_name, SavedView.id)
            )
        ).all()
    )
    missing = await _resolve_missing_for_queries(
        session,
        workspace_id=principal.workspace_id,
        queries=[view.query for view in views],
    )
    return SavedViewListResponse(
        views=[
            _saved_view_view(view, view_missing)
            for view, view_missing in zip(views, missing, strict=True)
        ],
        limit=SAVED_VIEW_LIMIT,
    )


@router.post("", response_model=SavedViewView, status_code=status.HTTP_201_CREATED)
async def create_saved_view(
    request: SavedViewCreate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> SavedViewView:
    stored_query = request.query.stored_query()
    normalized_name = _normalized_view_name(request.name)
    await _lock_saved_view_lifecycle(session, workspace_id=principal.workspace_id)
    existing = await session.scalar(select(SavedView).where(SavedView.id == request.id))
    if existing is not None:
        if (
            existing.workspace_id == principal.workspace_id
            and existing.name == request.name
            and existing.query == stored_query
        ):
            return await _saved_view_response(session, existing)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Saved view ID already exists",
        )
    count = int(
        await session.scalar(
            select(func.count(SavedView.id)).where(SavedView.workspace_id == principal.workspace_id)
        )
        or 0
    )
    if count >= SAVED_VIEW_LIMIT:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A workspace can have 50 saved views. Delete one first.",
        )
    duplicate_name = await session.scalar(
        select(SavedView.name).where(
            SavedView.workspace_id == principal.workspace_id,
            SavedView.normalized_name == normalized_name,
        )
    )
    if duplicate_name is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=phrase("This workspace already has a view called {name}.", name=duplicate_name),
        )
    await _assert_missing_unchanged(
        session,
        workspace_id=principal.workspace_id,
        new_query=stored_query,
        old_query=None,
    )
    view = SavedView(
        id=request.id,
        workspace_id=principal.workspace_id,
        name=request.name,
        normalized_name=normalized_name,
        query=stored_query,
        revision=1,
    )
    session.add(view)
    try:
        await session.flush()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Saved view ID or name already exists",
        ) from error
    await session.refresh(view)
    _record_saved_view_audit(
        session,
        principal,
        action="saved_view.created",
        view=view,
        operation_id=uuid.uuid7(),
        detail={},
    )
    response = await _saved_view_response(session, view)
    await session.commit()
    return response


@router.patch("/{view_id}", response_model=SavedViewView)
async def update_saved_view(
    view_id: uuid.UUID,
    request: SavedViewPatch,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> SavedViewView:
    if request.name is not None:
        await _lock_saved_view_lifecycle(session, workspace_id=principal.workspace_id)
    view = await _load_saved_view(
        session,
        workspace_id=principal.workspace_id,
        view_id=view_id,
        for_update=True,
    )
    assert_expected_version(
        current_version=view.revision,
        expected_version=request.expected_revision,
    )
    new_query: dict[str, object] | None = None
    if request.query is not None:
        new_query = request.query.stored_query()
        await _assert_missing_unchanged(
            session,
            workspace_id=principal.workspace_id,
            new_query=new_query,
            old_query=view.query,
        )
    changed_fields: list[str] = []
    if request.name is not None:
        normalized_name = _normalized_view_name(request.name)
        duplicate_name = await session.scalar(
            select(SavedView.name).where(
                SavedView.workspace_id == principal.workspace_id,
                SavedView.normalized_name == normalized_name,
                SavedView.id != view.id,
            )
        )
        if duplicate_name is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=phrase(
                    "This workspace already has a view called {name}.", name=duplicate_name
                ),
            )
        view.name = request.name
        view.normalized_name = normalized_name
        changed_fields.append("name")
    if new_query is not None:
        view.query = new_query
        changed_fields.append("query")
    view.revision += 1
    await session.flush()
    await session.refresh(view)
    _record_saved_view_audit(
        session,
        principal,
        action="saved_view.updated",
        view=view,
        operation_id=uuid.uuid7(),
        detail={"changed_fields": changed_fields},
    )
    response = await _saved_view_response(session, view)
    await session.commit()
    return response


@router.delete("/{view_id}", status_code=status.HTTP_204_NO_CONTENT)
async def delete_saved_view(
    view_id: uuid.UUID,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    expected_revision: int = Query(ge=1),
) -> Response:
    view = await _load_saved_view(
        session,
        workspace_id=principal.workspace_id,
        view_id=view_id,
        for_update=True,
    )
    assert_expected_version(
        current_version=view.revision,
        expected_version=expected_revision,
    )
    _record_saved_view_audit(
        session,
        principal,
        action="saved_view.deleted",
        view=view,
        operation_id=uuid.uuid7(),
        detail={},
    )
    await session.delete(view)
    await session.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
