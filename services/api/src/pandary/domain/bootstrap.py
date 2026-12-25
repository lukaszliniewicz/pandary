import uuid
from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass
from datetime import UTC, datetime

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import (
    AttributeDefinition,
    LabelTemplateRevision,
    ModelRole,
    NodeKind,
    NodeKindAttribute,
    PrintingPolicy,
    TaskContractRevision,
    Taxon,
    ToolDefinitionRevision,
)
from pandary.domain.category_fields import seed_default_category_fields
from pandary.domain.category_packs import CATEGORY_PACKS, category_pack_category_id
from pandary.domain.due_dates import (
    DUE_DATE_PROPERTY_DEFINITIONS,
    ReadyMadeProperty,
    due_date_property_definition_id,
)
from pandary.domain.loans import LOAN_PROPERTY_DEFINITIONS, loan_property_definition_id
from pandary.domain.stock import STOCK_PROPERTY_DEFINITIONS, stock_property_definition_id
from pandary.domain.valuations import (
    PURCHASE_DATE_PROPERTY,
    VALUATION_APPLICABLE_KIND_KEYS,
    VALUATION_PROPERTY_DEFINITIONS,
    copy_valuation_property_value_schema,
    valuation_property_definition_id,
)
from pandary.printers.templates import (
    DEFAULT_TEMPLATE_KEY,
    DEFAULT_TEMPLATE_REVISION,
    DEFAULT_TEMPLATE_SPECIFICATION,
    default_printing_policy_id,
    default_template_id,
)
from pandary.tools.catalogue import TOOL_CATALOGUE


@dataclass(frozen=True, slots=True)
class DefaultNodeKind:
    key: str
    name: str
    icon: str
    suggests_children: bool = False
    label_by_default: bool = False
    usually_portable: bool = False
    is_structural: bool = False


DEFAULT_NODE_KINDS = (
    DefaultNodeKind("place", "Place", "map-pin", True, is_structural=True),
    DefaultNodeKind("room", "Room", "door-open", True, is_structural=True),
    DefaultNodeKind("shelf", "Shelf", "library", True, True, is_structural=True),
    DefaultNodeKind("cabinet", "Cabinet", "archive", True, True, is_structural=True),
    DefaultNodeKind("drawer", "Drawer", "inbox", True, True, is_structural=True),
    DefaultNodeKind("box", "Box", "package", True, True, True),
    DefaultNodeKind("item", "Item", "shapes", False, False, True),
    DefaultNodeKind("book", "Book", "book-open", False, False, True),
    DefaultNodeKind("document", "Document", "file-text", False, False, True),
)

DEFAULT_ATTRIBUTES = (
    ("object_type", "Object type", "text", 100),
    ("quantity", "Quantity", "number", 95),
    ("domain", "Domain or use", "text", 90),
    ("colour", "Colour", "text", 80),
    ("material", "Material", "text", 80),
    ("condition", "Condition", "enum", 70),
    ("estimated_era", "Estimated era", "interval", 60),
    ("brand", "Brand", "text", 60),
    ("identifiers", "Identifiers", "identifier", 50),
    ("dimensions", "Dimensions", "measurement", 40),
    ("distinguishing_features", "Distinguishing features", "text", 30),
)

# Deliberately broad roots.  Categories classify a record; they are not a second
# physical-location tree and new workspaces should not begin with an invented
# encyclopaedia.  Administrators grow this vocabulary intentionally.
DEFAULT_CATEGORIES = (
    ("household", "Household"),
    ("tools", "Tools"),
    ("electronics", "Electronics"),
    ("books-media", "Books & media"),
    ("clothing-accessories", "Clothing & accessories"),
)

DEFAULT_MODEL_ROLES = (
    (
        "quick_digest",
        "Quick visual digest",
        "Identify an object and propose useful searchable properties in as few calls as possible.",
    ),
    (
        "spoken_note_transcription",
        "Spoken-note transcription",
        "Turn capture audio into timestamped text when the endpoint supports it.",
    ),
    (
        "book_enrichment",
        "Book enrichment",
        "Resolve and compare bibliographic candidates using guarded catalogue tools.",
    ),
    (
        "embeddings",
        "Catalogue embeddings",
        "Produce versioned text or image vectors for similarity retrieval.",
    ),
)

DEFAULT_TASK_CONTRACTS = (
    (
        "document_extract",
        "Document extraction",
        {"all_of": {"input.image": True, "output.structured": True}},
    ),
    (
        "visual_identification",
        "Visual identification",
        {"all_of": {"input.image": True, "output.structured": True}},
    ),
    (
        "ocr",
        "Visible text extraction",
        {"all_of": {"input.image": True, "output.structured": True}},
    ),
    (
        "attribute_extraction",
        "Attribute extraction",
        {"all_of": {"input.text": True, "output.structured": True}},
    ),
    (
        "taxonomy_proposal",
        "Taxonomy proposal",
        {"all_of": {"input.text": True, "output.structured": True}},
    ),
    (
        "transcription",
        "Audio transcription",
        {"all_of": {"input.audio": True, "output.text": True}},
    ),
    (
        "book_enrichment",
        "Book enrichment",
        {"all_of": {"input.text": True, "output.structured": True}},
    ),
    (
        "text_embedding",
        "Text embedding",
        {"all_of": {"input.text": True, "embedding.text": True}},
    ),
    (
        "image_embedding",
        "Image embedding",
        {"all_of": {"input.image": True, "embedding.image": True}},
    ),
)


async def seed_default_valuation_properties(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Seed money properties only when no revision of the stable key exists."""
    stable_keys = [key for key, _name, _basis, _priority in VALUATION_PROPERTY_DEFINITIONS]
    existing_keys = set(
        await session.scalars(
            select(AttributeDefinition.stable_key).where(
                AttributeDefinition.workspace_id == workspace_id,
                AttributeDefinition.stable_key.in_(stable_keys),
            )
        )
    )
    created: list[AttributeDefinition] = []
    for stable_key, display_name, _basis_values, display_priority in VALUATION_PROPERTY_DEFINITIONS:
        if stable_key in existing_keys:
            continue
        definition = AttributeDefinition(
            id=valuation_property_definition_id(workspace_id, stable_key),
            workspace_id=workspace_id,
            stable_key=stable_key,
            revision=1,
            display_name=display_name,
            value_type="json",
            value_schema=copy_valuation_property_value_schema(stable_key),
            facetable=False,
            searchable=True,
            display_priority=display_priority,
            is_system=True,
        )
        session.add(definition)
        created.append(definition)

    if not created:
        return
    node_kinds = list(
        await session.scalars(
            select(NodeKind).where(
                NodeKind.workspace_id == workspace_id,
                NodeKind.stable_key.in_(VALUATION_APPLICABLE_KIND_KEYS),
                NodeKind.archived_at.is_(None),
            )
        )
    )
    for node_kind in node_kinds:
        for definition in created:
            session.add(
                NodeKindAttribute(
                    workspace_id=workspace_id,
                    node_kind_id=node_kind.id,
                    attribute_definition_id=definition.id,
                    required=False,
                )
            )


async def seed_default_purchase_date_property(
    session: AsyncSession, workspace_id: uuid.UUID
) -> None:
    """Seed the purchase date only when no revision of its stable key exists."""
    stable_key, display_name, display_priority = PURCHASE_DATE_PROPERTY
    existing = await session.scalar(
        select(AttributeDefinition.id)
        .where(
            AttributeDefinition.workspace_id == workspace_id,
            AttributeDefinition.stable_key == stable_key,
        )
        .limit(1)
    )
    if existing is not None:
        return
    definition = AttributeDefinition(
        id=valuation_property_definition_id(workspace_id, stable_key),
        workspace_id=workspace_id,
        stable_key=stable_key,
        revision=1,
        display_name=display_name,
        value_type="date",
        value_schema={},
        facetable=True,
        searchable=True,
        display_priority=display_priority,
        is_system=True,
    )
    session.add(definition)
    node_kinds = await session.scalars(
        select(NodeKind).where(
            NodeKind.workspace_id == workspace_id,
            NodeKind.stable_key.in_(VALUATION_APPLICABLE_KIND_KEYS),
            NodeKind.archived_at.is_(None),
        )
    )
    for node_kind in node_kinds:
        session.add(
            NodeKindAttribute(
                workspace_id=workspace_id,
                node_kind_id=node_kind.id,
                attribute_definition_id=definition.id,
                required=False,
            )
        )


async def seed_default_due_date_properties(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    await _seed_ready_made_properties(
        session, workspace_id, DUE_DATE_PROPERTY_DEFINITIONS, due_date_property_definition_id
    )


async def seed_default_loan_properties(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    await _seed_ready_made_properties(
        session, workspace_id, LOAN_PROPERTY_DEFINITIONS, loan_property_definition_id
    )


async def seed_default_stock_properties(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    await _seed_ready_made_properties(
        session, workspace_id, STOCK_PROPERTY_DEFINITIONS, stock_property_definition_id
    )


async def _seed_ready_made_properties(
    session: AsyncSession,
    workspace_id: uuid.UUID,
    definitions: Sequence[ReadyMadeProperty],
    definition_id: Callable[[uuid.UUID, str], uuid.UUID],
) -> None:
    """Seed each property only when no revision of its stable key exists."""
    stable_keys = [definition.stable_key for definition in definitions]
    existing_keys = set(
        await session.scalars(
            select(AttributeDefinition.stable_key).where(
                AttributeDefinition.workspace_id == workspace_id,
                AttributeDefinition.stable_key.in_(stable_keys),
            )
        )
    )
    created: list[tuple[AttributeDefinition, tuple[str, ...]]] = []
    for definition in definitions:
        if definition.stable_key in existing_keys:
            continue
        row = AttributeDefinition(
            id=definition_id(workspace_id, definition.stable_key),
            workspace_id=workspace_id,
            stable_key=definition.stable_key,
            revision=1,
            display_name=definition.display_name,
            value_type=definition.value_type,
            value_schema=deepcopy(definition.value_schema),
            facetable=True,
            searchable=True,
            display_priority=definition.display_priority,
            is_system=True,
        )
        session.add(row)
        created.append((row, definition.applicable_kind_keys))

    if not created:
        return
    kind_keys = sorted(
        {key for _row, applicable_kind_keys in created for key in applicable_kind_keys}
    )
    node_kinds = {
        node_kind.stable_key: node_kind
        for node_kind in await session.scalars(
            select(NodeKind).where(
                NodeKind.workspace_id == workspace_id,
                NodeKind.stable_key.in_(kind_keys),
                NodeKind.archived_at.is_(None),
            )
        )
    }
    for row, applicable_kind_keys in created:
        for kind_key in applicable_kind_keys:
            node_kind = node_kinds.get(kind_key)
            if node_kind is None:
                continue
            session.add(
                NodeKindAttribute(
                    workspace_id=workspace_id,
                    node_kind_id=node_kind.id,
                    attribute_definition_id=row.id,
                    required=False,
                )
            )


async def seed_workspace_defaults(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    now = datetime.now(UTC)
    for tool in TOOL_CATALOGUE:
        existing = await session.scalar(
            select(ToolDefinitionRevision.id).where(
                ToolDefinitionRevision.stable_name == tool.name.value,
                ToolDefinitionRevision.revision == 1,
            )
        )
        if existing is None:
            session.add(
                ToolDefinitionRevision(
                    id=uuid.uuid5(uuid.NAMESPACE_URL, f"pandary:tool:{tool.name.value}:v1"),
                    stable_name=tool.name.value,
                    revision=1,
                    description=tool.description,
                    input_schema=tool.input_schema,
                    output_schema={},
                    privacy_class=tool.privacy_class.value,
                    adapter_requirements={},
                    activated_at=datetime.now(UTC),
                )
            )
    node_kinds: list[NodeKind] = []
    for position, definition in enumerate(DEFAULT_NODE_KINDS):
        node_kind = NodeKind(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            stable_key=definition.key,
            display_name=definition.name,
            icon=definition.icon,
            suggests_children=definition.suggests_children,
            label_by_default=definition.label_by_default,
            usually_portable=definition.usually_portable,
            is_structural=definition.is_structural,
            is_system=True,
            sort_order=position,
        )
        node_kinds.append(node_kind)
        session.add(node_kind)
    attribute_definitions: list[AttributeDefinition] = []
    new_attribute_definition_ids: set[uuid.UUID] = set()
    for key, name, value_type, priority in DEFAULT_ATTRIBUTES:
        existing_definition = await session.scalar(
            select(AttributeDefinition)
            .where(
                AttributeDefinition.workspace_id == workspace_id,
                AttributeDefinition.stable_key == key,
                AttributeDefinition.retired_at.is_(None),
            )
            .order_by(AttributeDefinition.revision.desc())
            .limit(1)
        )
        if existing_definition is not None:
            attribute_definitions.append(existing_definition)
            continue
        latest_revision = await session.scalar(
            select(AttributeDefinition.revision)
            .where(
                AttributeDefinition.workspace_id == workspace_id,
                AttributeDefinition.stable_key == key,
            )
            .order_by(AttributeDefinition.revision.desc())
            .limit(1)
        )
        revision = (latest_revision or 0) + 1
        attribute_definition = AttributeDefinition(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            stable_key=key,
            revision=revision,
            display_name=name,
            value_type=value_type,
            value_schema={
                "minimum": 0,
                "maximum": 1_000_000,
                "integer": True,
                "pandary_default": "quantity_v1",
            }
            if key == "quantity"
            else {},
            facetable=key
            in {"object_type", "quantity", "domain", "colour", "material", "condition", "brand"},
            searchable=True,
            display_priority=priority,
            is_system=True,
        )
        attribute_definitions.append(attribute_definition)
        new_attribute_definition_ids.add(attribute_definition.id)
        session.add(attribute_definition)
    for node_kind in node_kinds:
        for attribute_definition in attribute_definitions:
            if attribute_definition.id not in new_attribute_definition_ids:
                continue
            session.add(
                NodeKindAttribute(
                    workspace_id=workspace_id,
                    node_kind_id=node_kind.id,
                    attribute_definition_id=attribute_definition.id,
                )
            )
    await seed_default_valuation_properties(session, workspace_id)
    await seed_default_purchase_date_property(session, workspace_id)
    await seed_default_due_date_properties(session, workspace_id)
    await seed_default_loan_properties(session, workspace_id)
    await seed_default_stock_properties(session, workspace_id)
    for position, (stable_key, display_name) in enumerate(DEFAULT_CATEGORIES):
        session.add(
            Taxon(
                id=uuid.uuid5(uuid.NAMESPACE_URL, f"pandary:category:{workspace_id}:{stable_key}"),
                workspace_id=workspace_id,
                stable_key=stable_key,
                display_name=display_name,
                normalized_name=display_name.casefold(),
                sort_order=position,
                origin="seed",
                governance_state="governed",
            )
        )
    documents = next(pack for pack in CATEGORY_PACKS if pack.key == "documents")
    document_ids = {
        entry.stable_key: category_pack_category_id(workspace_id, documents, entry.stable_key)
        for entry in documents.entries
    }
    for entry in documents.entries:
        session.add(
            Taxon(
                id=document_ids[entry.stable_key],
                workspace_id=workspace_id,
                stable_key=entry.stable_key,
                display_name=entry.display_name,
                normalized_name=entry.display_name.casefold(),
                parent_id=document_ids.get(entry.parent_stable_key),
                sort_order=entry.sort_order,
                origin="seed",
                governance_state="governed",
            )
        )
    await session.flush()
    await seed_default_category_fields(session, workspace_id)
    for key, name, description in DEFAULT_MODEL_ROLES:
        session.add(
            ModelRole(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                stable_key=key,
                display_name=name,
                description=description,
            )
        )
    for key, name, capability_requirements in DEFAULT_TASK_CONTRACTS:
        session.add(
            TaskContractRevision(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                stable_key=key,
                revision=1,
                display_name=name,
                input_schema={},
                output_schema={},
                capability_requirements=capability_requirements,
                validation_policy={"mode": "schema_and_semantic"},
                resource_policy={},
                privacy_class="private",
                partial_output_useful=True,
                activated_at=now,
            )
        )
    session.add(
        LabelTemplateRevision(
            id=default_template_id(workspace_id),
            workspace_id=workspace_id,
            stable_key=DEFAULT_TEMPLATE_KEY,
            revision=DEFAULT_TEMPLATE_REVISION,
            display_name="Standard identity label",
            layout_family="adaptive",
            specification=DEFAULT_TEMPLATE_SPECIFICATION,
            lifecycle_state="active",
            activated_at=now,
        )
    )
    session.add(
        PrintingPolicy(
            id=default_printing_policy_id(workspace_id),
            workspace_id=workspace_id,
            default_template_key=DEFAULT_TEMPLATE_KEY,
            default_template_revision=DEFAULT_TEMPLATE_REVISION,
            on_label_create="ask",
            default_copies=1,
            version=1,
        )
    )
