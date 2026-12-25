"""Bulk-loaded, read-only picture of the workspace used by the import planner."""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import (
    AttributeDefinition,
    Collection,
    Node,
    NodeCode,
    NodeKind,
    NodeKindAttribute,
    RecordCodeCounter,
    RecordCodeSettings,
    Tag,
    Taxon,
)
from pandary.domain.containment import is_container_flags
from pandary.domain.display_titles import resolve_display_titles

TITLE_CHUNK_SIZE = 10_000


@dataclass(frozen=True, slots=True)
class KindInfo:
    id: uuid.UUID
    stable_key: str
    display_name: str
    archived: bool
    suggests_children: bool
    is_structural: bool


@dataclass(frozen=True, slots=True)
class NodeInfo:
    id: uuid.UUID
    parent_id: uuid.UUID | None
    kind_id: uuid.UUID
    display_title: str | None
    provisional_name: str | None
    deleted: bool
    archived: bool
    holds_items: bool
    is_container: bool


@dataclass(frozen=True, slots=True)
class CategoryInfo:
    id: uuid.UUID
    parent_id: uuid.UUID | None
    stable_key: str
    display_name: str
    normalized_name: str
    archived: bool
    governed: bool


@dataclass(frozen=True, slots=True)
class CollectionInfo:
    id: uuid.UUID
    display_name: str
    normalized_name: str
    archived: bool


@dataclass(frozen=True, slots=True)
class TagInfo:
    id: uuid.UUID
    name: str
    normalized_name: str


@dataclass(frozen=True, slots=True)
class PropertyInfo:
    id: uuid.UUID
    stable_key: str
    revision: int
    display_name: str
    value_type: str
    value_schema: dict[str, object] = field(default_factory=dict)
    applicable_kind_ids: frozenset[uuid.UUID] = frozenset()


@dataclass(frozen=True, slots=True)
class CodeSettingsInfo:
    default_style: str
    auto_assign_containers: bool


@dataclass(frozen=True, slots=True)
class WorkspaceSnapshot:
    workspace_id: uuid.UUID
    kinds: tuple[KindInfo, ...]
    nodes: dict[uuid.UUID, NodeInfo]
    categories: tuple[CategoryInfo, ...]
    collections: tuple[CollectionInfo, ...]
    tags: tuple[TagInfo, ...]
    properties: tuple[PropertyInfo, ...]
    code_settings: CodeSettingsInfo
    counters: dict[str, int]
    code_keys: frozenset[str]

    def kind_by_id(self, kind_id: uuid.UUID) -> KindInfo | None:
        for kind in self.kinds:
            if kind.id == kind_id:
                return kind
        return None

    def active_kind_by_key(self, stable_key: str) -> KindInfo | None:
        for kind in self.kinds:
            if kind.stable_key == stable_key and not kind.archived:
                return kind
        return None

    def active_property(self, stable_key: str) -> PropertyInfo | None:
        for prop in self.properties:
            if prop.stable_key == stable_key:
                return prop
        return None


async def load_property_names(session: AsyncSession, workspace_id: uuid.UUID) -> list[PropertyInfo]:
    """Just the active property names, for column suggestions during inspect."""

    definitions = list(
        await session.scalars(
            select(AttributeDefinition)
            .where(
                AttributeDefinition.workspace_id == workspace_id,
                AttributeDefinition.retired_at.is_(None),
            )
            .order_by(
                AttributeDefinition.display_priority.desc(),
                AttributeDefinition.display_name,
                AttributeDefinition.stable_key,
            )
        )
    )
    return [
        PropertyInfo(
            id=definition.id,
            stable_key=definition.stable_key,
            revision=definition.revision,
            display_name=definition.display_name,
            value_type=definition.value_type,
            value_schema=dict(definition.value_schema),
        )
        for definition in definitions
    ]


async def load_workspace_snapshot(
    session: AsyncSession, workspace_id: uuid.UUID
) -> WorkspaceSnapshot:
    """Load every rule input in a constant number of bulk queries."""

    kinds = list(
        await session.scalars(
            select(NodeKind)
            .where(NodeKind.workspace_id == workspace_id)
            .order_by(NodeKind.sort_order, NodeKind.stable_key)
            .execution_options(populate_existing=True)
        )
    )
    kind_by_id = {kind.id: kind for kind in kinds}

    node_rows = list(
        await session.scalars(
            select(Node)
            .where(Node.workspace_id == workspace_id)
            .order_by(Node.id)
            .execution_options(populate_existing=True)
        )
    )
    titles = {}
    for start in range(0, len(node_rows), TITLE_CHUNK_SIZE):
        chunk = node_rows[start : start + TITLE_CHUNK_SIZE]
        titles.update(await resolve_display_titles(session, workspace_id, chunk))
    nodes: dict[uuid.UUID, NodeInfo] = {}
    for node in node_rows:
        title = titles.get(node.id)
        display_title = (
            title.title
            if title is not None and isinstance(title.title, str) and title.title.strip()
            else node.provisional_name
        )
        kind = kind_by_id.get(node.kind_id)
        is_container = is_container_flags(
            holds_items=node.holds_items,
            suggests_children=bool(kind.suggests_children) if kind is not None else False,
            is_structural=bool(kind.is_structural) if kind is not None else False,
        )
        nodes[node.id] = NodeInfo(
            id=node.id,
            parent_id=node.parent_id,
            kind_id=node.kind_id,
            display_title=display_title,
            provisional_name=node.provisional_name,
            deleted=node.deleted_at is not None,
            archived=node.archived_at is not None,
            holds_items=node.holds_items,
            is_container=is_container,
        )

    categories = list(
        await session.scalars(
            select(Taxon)
            .where(Taxon.workspace_id == workspace_id)
            .order_by(Taxon.sort_order, Taxon.stable_key)
            .execution_options(populate_existing=True)
        )
    )
    collections = list(
        await session.scalars(
            select(Collection)
            .where(Collection.workspace_id == workspace_id)
            .order_by(Collection.normalized_name)
            .execution_options(populate_existing=True)
        )
    )
    tags = list(
        await session.scalars(
            select(Tag)
            .where(Tag.workspace_id == workspace_id)
            .order_by(Tag.normalized_name)
            .execution_options(populate_existing=True)
        )
    )
    definitions = list(
        await session.scalars(
            select(AttributeDefinition)
            .where(
                AttributeDefinition.workspace_id == workspace_id,
                AttributeDefinition.retired_at.is_(None),
            )
            .order_by(AttributeDefinition.stable_key)
            .execution_options(populate_existing=True)
        )
    )
    definition_ids = [definition.id for definition in definitions]
    applicable: dict[uuid.UUID, set[uuid.UUID]] = {
        definition_id: set() for definition_id in definition_ids
    }
    if definition_ids:
        associations = list(
            await session.execute(
                select(
                    NodeKindAttribute.attribute_definition_id,
                    NodeKindAttribute.node_kind_id,
                ).where(
                    NodeKindAttribute.workspace_id == workspace_id,
                    NodeKindAttribute.attribute_definition_id.in_(definition_ids),
                )
            )
        )
        for definition_id, kind_id in associations:
            applicable[definition_id].add(kind_id)

    settings_row = await session.scalar(
        select(RecordCodeSettings)
        .where(RecordCodeSettings.workspace_id == workspace_id)
        .execution_options(populate_existing=True)
    )
    code_settings = (
        CodeSettingsInfo(
            default_style=settings_row.default_style,
            auto_assign_containers=settings_row.auto_assign_containers,
        )
        if settings_row is not None
        else CodeSettingsInfo(default_style="number", auto_assign_containers=True)
    )
    counter_rows = list(
        await session.scalars(
            select(RecordCodeCounter)
            .where(RecordCodeCounter.workspace_id == workspace_id)
            .execution_options(populate_existing=True)
        )
    )
    counters = {row.prefix_key: row.next_value for row in counter_rows}
    code_keys = frozenset(
        await session.scalars(
            select(NodeCode.code_key).where(NodeCode.workspace_id == workspace_id)
        )
    )

    return WorkspaceSnapshot(
        workspace_id=workspace_id,
        kinds=tuple(
            KindInfo(
                id=kind.id,
                stable_key=kind.stable_key,
                display_name=kind.display_name,
                archived=kind.archived_at is not None,
                suggests_children=kind.suggests_children,
                is_structural=kind.is_structural,
            )
            for kind in kinds
        ),
        nodes=nodes,
        categories=tuple(
            CategoryInfo(
                id=category.id,
                parent_id=category.parent_id,
                stable_key=category.stable_key,
                display_name=category.display_name,
                normalized_name=category.normalized_name,
                archived=category.archived_at is not None,
                governed=category.governance_state == "governed",
            )
            for category in categories
        ),
        collections=tuple(
            CollectionInfo(
                id=collection.id,
                display_name=collection.display_name,
                normalized_name=collection.normalized_name,
                archived=collection.archived_at is not None,
            )
            for collection in collections
        ),
        tags=tuple(
            TagInfo(id=tag.id, name=tag.name, normalized_name=tag.normalized_name) for tag in tags
        ),
        properties=tuple(
            PropertyInfo(
                id=definition.id,
                stable_key=definition.stable_key,
                revision=definition.revision,
                display_name=definition.display_name,
                value_type=definition.value_type,
                value_schema=dict(definition.value_schema),
                applicable_kind_ids=frozenset(applicable[definition.id]),
            )
            for definition in definitions
        ),
        code_settings=code_settings,
        counters=counters,
        code_keys=code_keys,
    )


__all__ = [
    "TITLE_CHUNK_SIZE",
    "CategoryInfo",
    "CodeSettingsInfo",
    "CollectionInfo",
    "KindInfo",
    "NodeInfo",
    "PropertyInfo",
    "TagInfo",
    "WorkspaceSnapshot",
    "load_property_names",
    "load_workspace_snapshot",
]
