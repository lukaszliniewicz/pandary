"""Category-level property suggestions and their workspace defaults."""

from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import delete, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import (
    AttributeDefinition,
    NodeKind,
    NodeKindAttribute,
    Taxon,
    TaxonAttribute,
)

# Retired property keys whose values continue under a surviving key.
PROPERTY_KEY_SUCCESSORS: Mapping[str, str] = {"manufacturer": "brand"}


@dataclass(frozen=True, slots=True)
class DefaultCategoryFieldDefinition:
    stable_key: str
    display_name: str
    value_type: Literal["text", "number", "identifier"]
    value_schema: dict[str, object]
    facetable: bool


DEFAULT_CATEGORY_FIELD_DEFINITIONS = (
    DefaultCategoryFieldDefinition("document_date", "Document date", "text", {}, True),
    DefaultCategoryFieldDefinition("issuer", "Issuer or sender", "text", {}, True),
    DefaultCategoryFieldDefinition("reference", "Document reference", "identifier", {}, False),
    DefaultCategoryFieldDefinition("invoice_number", "Invoice number", "identifier", {}, False),
    DefaultCategoryFieldDefinition("due_date", "Due date", "text", {}, True),
    DefaultCategoryFieldDefinition("total", "Total as printed", "text", {}, False),
    DefaultCategoryFieldDefinition("currency", "Currency as printed", "text", {}, True),
    DefaultCategoryFieldDefinition("model", "Model", "text", {}, True),
    DefaultCategoryFieldDefinition("part_number", "Part number", "identifier", {}, False),
    DefaultCategoryFieldDefinition("serial_number", "Serial number", "identifier", {}, False),
    DefaultCategoryFieldDefinition(
        "storage_capacity",
        "Storage capacity",
        "number",
        {"minimum": 0, "units": ["GB", "TB"], "default_unit": "GB"},
        True,
    ),
    DefaultCategoryFieldDefinition(
        "battery_capacity",
        "Battery capacity",
        "number",
        {"minimum": 0, "units": ["mAh"], "default_unit": "mAh"},
        True,
    ),
    DefaultCategoryFieldDefinition(
        "voltage",
        "Voltage",
        "number",
        {"minimum": 0, "units": ["V"], "default_unit": "V"},
        True,
    ),
    DefaultCategoryFieldDefinition(
        "power", "Power", "number", {"minimum": 0, "units": ["W"], "default_unit": "W"}, True
    ),
    DefaultCategoryFieldDefinition(
        "volume_capacity",
        "Volume capacity",
        "number",
        {"minimum": 0, "units": ["mL", "L"], "default_unit": "L"},
        True,
    ),
    DefaultCategoryFieldDefinition("size", "Size", "text", {}, True),
    DefaultCategoryFieldDefinition("care_instructions", "Care instructions", "text", {}, False),
    DefaultCategoryFieldDefinition("connectors", "Connectors", "text", {}, True),
)


DEFAULT_CATEGORY_FIELD_SETS: dict[str, tuple[str, ...]] = {
    "pack-documents-documents": ("document_date", "issuer", "reference"),
    "pack-documents-invoices": ("invoice_number", "due_date", "total", "currency"),
    "pack-documents-bills": ("invoice_number", "due_date", "total", "currency"),
    "household": (
        "quantity",
        "colour",
        "material",
        "condition",
        "brand",
        "model",
        "dimensions",
        "volume_capacity",
    ),
    "tools": (
        "quantity",
        "colour",
        "material",
        "condition",
        "brand",
        "model",
        "part_number",
        "serial_number",
        "size",
        "power",
        "voltage",
    ),
    "electronics": (
        "quantity",
        "colour",
        "condition",
        "brand",
        "model",
        "part_number",
        "serial_number",
        "storage_capacity",
        "battery_capacity",
        "voltage",
        "power",
        "connectors",
    ),
    "books-media": ("quantity", "condition", "material", "dimensions"),
    "clothing-accessories": (
        "quantity",
        "colour",
        "material",
        "condition",
        "brand",
        "size",
        "care_instructions",
    ),
}


@dataclass(frozen=True, slots=True)
class CategoryFieldInput:
    definition_id: uuid.UUID
    importance: int = 0
    inherited: bool = True


@dataclass(frozen=True, slots=True)
class CategoryFieldProperty:
    definition_id: uuid.UUID
    key: str
    display_name: str
    value_type: str
    value_schema: dict[str, object]
    importance: int
    inherited: bool
    from_category_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class CategoryFieldSet:
    category_id: uuid.UUID
    category_revision: int
    properties: tuple[CategoryFieldProperty, ...]


class CategoryFieldsError(ValueError):
    """A domain failure with a stable reason for the API layer to map."""

    def __init__(
        self,
        reason: Literal[
            "category_not_found",
            "category_inactive",
            "revision_conflict",
            "definition_not_found",
            "definition_retired",
            "duplicate_definition",
            "too_many_definitions",
            "invalid_importance",
        ],
    ) -> None:
        super().__init__(reason)
        self.reason = reason


def default_category_field_definition_id(
    workspace_id: uuid.UUID, stable_key: str, revision: int = 1
) -> uuid.UUID:
    """Return a stable ID for a generated category-field definition revision."""

    return uuid.uuid5(
        uuid.NAMESPACE_URL,
        f"pandary:category-field:{workspace_id}:{stable_key}:revision:{revision}",
    )


async def seed_default_category_fields(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    *,
    fresh_category_ids: frozenset[uuid.UUID] = frozenset(),
) -> dict[str, AttributeDefinition]:
    """Create missing defaults and links while preserving existing definitions and policies."""

    definitions: dict[str, AttributeDefinition] = {}
    created_definition_ids: set[uuid.UUID] = set()
    for default in DEFAULT_CATEGORY_FIELD_DEFINITIONS:
        existing = list(
            await session.scalars(
                select(AttributeDefinition)
                .where(
                    AttributeDefinition.workspace_id == workspace_id,
                    AttributeDefinition.stable_key == default.stable_key,
                    AttributeDefinition.retired_at.is_(None),
                )
                .order_by(AttributeDefinition.revision.desc())
            )
        )
        if existing:
            definitions[default.stable_key] = existing[0]
            continue

        latest_revision = await session.scalar(
            select(AttributeDefinition.revision)
            .where(
                AttributeDefinition.workspace_id == workspace_id,
                AttributeDefinition.stable_key == default.stable_key,
            )
            .order_by(AttributeDefinition.revision.desc())
            .limit(1)
        )
        if latest_revision is not None:
            continue
        revision = 1
        definition = AttributeDefinition(
            id=default_category_field_definition_id(workspace_id, default.stable_key, revision),
            workspace_id=workspace_id,
            stable_key=default.stable_key,
            revision=revision,
            display_name=default.display_name,
            value_type=default.value_type,
            value_schema=default.value_schema,
            facetable=default.facetable,
            searchable=True,
            display_priority=40,
            is_system=True,
        )
        session.add(definition)
        definitions[default.stable_key] = definition
        created_definition_ids.add(definition.id)

    if created_definition_ids:
        node_kinds = list(
            await session.scalars(
                select(NodeKind).where(
                    NodeKind.workspace_id == workspace_id,
                    NodeKind.stable_key.in_(("item", "book", "document")),
                    NodeKind.archived_at.is_(None),
                )
            )
        )
        existing_links = {
            (row.node_kind_id, row.attribute_definition_id)
            for row in await session.scalars(
                select(NodeKindAttribute).where(
                    NodeKindAttribute.workspace_id == workspace_id,
                    NodeKindAttribute.attribute_definition_id.in_(created_definition_ids),
                )
            )
        }
        for node_kind in node_kinds:
            for definition_id in created_definition_ids:
                if (node_kind.id, definition_id) not in existing_links:
                    session.add(
                        NodeKindAttribute(
                            workspace_id=workspace_id,
                            node_kind_id=node_kind.id,
                            attribute_definition_id=definition_id,
                            required=False,
                        )
                    )

    category_rows = list(
        await session.scalars(
            select(Taxon).where(
                Taxon.workspace_id == workspace_id,
                Taxon.stable_key.in_(DEFAULT_CATEGORY_FIELD_SETS),
                or_(Taxon.origin == "seed", Taxon.id.in_(fresh_category_ids)),
                Taxon.governance_state == "governed",
                Taxon.archived_at.is_(None),
            )
        )
    )
    if category_rows:
        category_ids = {category.id for category in category_rows}
        existing_policy_category_ids = set(
            await session.scalars(
                select(TaxonAttribute.taxon_id).where(
                    TaxonAttribute.workspace_id == workspace_id,
                    TaxonAttribute.taxon_id.in_(category_ids),
                )
            )
        )
        for category in category_rows:
            if category.id in existing_policy_category_ids or category.revision > 1:
                continue
            for importance, stable_key in enumerate(
                DEFAULT_CATEGORY_FIELD_SETS[category.stable_key]
            ):
                suggested = definitions.get(stable_key)
                if suggested is None:
                    suggested = await _active_definition(session, workspace_id, stable_key)
                if suggested is None:
                    continue
                session.add(
                    TaxonAttribute(
                        workspace_id=workspace_id,
                        taxon_id=category.id,
                        attribute_definition_id=suggested.id,
                        importance=100 - importance,
                        inherited=True,
                        required=False,
                    )
                )
    return definitions


async def _active_definition(
    session: AsyncSession, workspace_id: uuid.UUID, stable_key: str
) -> AttributeDefinition | None:
    definition: AttributeDefinition | None = await session.scalar(
        select(AttributeDefinition)
        .where(
            AttributeDefinition.workspace_id == workspace_id,
            AttributeDefinition.stable_key == stable_key,
            AttributeDefinition.retired_at.is_(None),
        )
        .order_by(AttributeDefinition.revision.desc())
        .limit(1)
    )
    return definition


async def _category(
    session: AsyncSession, workspace_id: uuid.UUID, category_id: uuid.UUID, *, lock: bool
) -> Taxon:
    query = select(Taxon).where(
        Taxon.workspace_id == workspace_id,
        Taxon.id == category_id,
    )
    if lock:
        query = query.with_for_update()
    category = await session.scalar(query)
    if category is None:
        raise CategoryFieldsError("category_not_found")
    if category.archived_at is not None or category.governance_state != "governed":
        raise CategoryFieldsError("category_inactive")
    return category


async def get_category_properties(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    category_id: uuid.UUID,
    include_inherited: bool = True,
) -> CategoryFieldSet:
    category = await _category(session, workspace_id, category_id, lock=False)
    ancestors: list[Taxon] = [category]
    seen = {category.id}
    current = category
    while current.parent_id is not None:
        parent = await session.scalar(
            select(Taxon).where(
                Taxon.workspace_id == workspace_id,
                Taxon.id == current.parent_id,
            )
        )
        if parent is None or parent.id in seen:
            break
        seen.add(parent.id)
        ancestors.append(parent)
        current = parent

    associated: list[tuple[TaxonAttribute, AttributeDefinition, uuid.UUID]] = []
    for depth, source in enumerate(ancestors):
        if depth > 0 and not include_inherited:
            break
        rows = list(
            await session.execute(
                select(TaxonAttribute, AttributeDefinition)
                .join(
                    AttributeDefinition,
                    (AttributeDefinition.id == TaxonAttribute.attribute_definition_id)
                    & (AttributeDefinition.workspace_id == TaxonAttribute.workspace_id),
                )
                .where(
                    TaxonAttribute.workspace_id == workspace_id,
                    TaxonAttribute.taxon_id == source.id,
                )
                .order_by(
                    AttributeDefinition.stable_key,
                    AttributeDefinition.retired_at.is_(None).desc(),
                    AttributeDefinition.revision.desc(),
                )
            )
        )
        associated.extend(
            (link, definition, source.id)
            for link, definition in rows
            if depth == 0 or link.inherited
        )

    stable_keys = {definition.stable_key for _, definition, _ in associated}
    active_definitions: dict[str, AttributeDefinition] = {}
    if stable_keys:
        active_rows = list(
            await session.scalars(
                select(AttributeDefinition)
                .where(
                    AttributeDefinition.workspace_id == workspace_id,
                    AttributeDefinition.stable_key.in_(stable_keys),
                    AttributeDefinition.retired_at.is_(None),
                )
                .order_by(AttributeDefinition.stable_key, AttributeDefinition.revision.desc())
            )
        )
        for definition in active_rows:
            active_definitions.setdefault(definition.stable_key, definition)

    properties: dict[str, CategoryFieldProperty] = {}
    for link, associated_definition, source_category_id in associated:
        resolved = active_definitions.get(associated_definition.stable_key)
        if resolved is None or resolved.stable_key in properties:
            continue
        properties[resolved.stable_key] = CategoryFieldProperty(
            definition_id=resolved.id,
            key=resolved.stable_key,
            display_name=resolved.display_name,
            value_type=resolved.value_type,
            value_schema=dict(resolved.value_schema or {}),
            importance=link.importance,
            inherited=link.inherited,
            from_category_id=source_category_id,
        )
    ordered_properties = tuple(
        sorted(properties.values(), key=lambda item: (-item.importance, item.key))
    )
    return CategoryFieldSet(category.id, category.revision, ordered_properties)


async def replace_category_properties(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    category_id: uuid.UUID,
    expected_revision: int,
    properties: tuple[CategoryFieldInput, ...],
) -> CategoryFieldSet:
    category = await _category(session, workspace_id, category_id, lock=True)
    if category.revision != expected_revision:
        raise CategoryFieldsError("revision_conflict")
    if len(properties) > 50:
        raise CategoryFieldsError("too_many_definitions")
    definition_ids = [item.definition_id for item in properties]
    if len(set(definition_ids)) != len(definition_ids):
        raise CategoryFieldsError("duplicate_definition")
    if any(item.importance < -1000 or item.importance > 1000 for item in properties):
        raise CategoryFieldsError("invalid_importance")

    definitions = {
        definition.id: definition
        for definition in await session.scalars(
            select(AttributeDefinition).where(
                AttributeDefinition.workspace_id == workspace_id,
                AttributeDefinition.id.in_(definition_ids),
            )
        )
    }
    if len(definitions) != len(definition_ids):
        raise CategoryFieldsError("definition_not_found")
    if any(definition.retired_at is not None for definition in definitions.values()):
        raise CategoryFieldsError("definition_retired")
    stable_keys = [definitions[item.definition_id].stable_key for item in properties]
    if len(set(stable_keys)) != len(stable_keys):
        raise CategoryFieldsError("duplicate_definition")

    await session.execute(
        delete(TaxonAttribute).where(
            TaxonAttribute.workspace_id == workspace_id,
            TaxonAttribute.taxon_id == category_id,
        )
    )
    session.add_all(
        TaxonAttribute(
            workspace_id=workspace_id,
            taxon_id=category_id,
            attribute_definition_id=item.definition_id,
            importance=item.importance,
            inherited=item.inherited,
            required=False,
        )
        for item in properties
    )
    category.revision += 1
    await session.flush()
    return await get_category_properties(
        session,
        workspace_id=workspace_id,
        category_id=category_id,
        include_inherited=False,
    )
