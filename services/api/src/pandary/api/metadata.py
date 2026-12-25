from __future__ import annotations

import json
import uuid
from datetime import UTC, date, datetime
from decimal import Decimal
from typing import Any, Literal, Never

from fastapi import APIRouter, Header, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import aliased

from pandary.api.command_support import (
    command_context as _command_context,
)
from pandary.api.command_support import (
    command_http_exception as _command_http_exception,
)
from pandary.api.node_access import assert_node_version as _assert_version
from pandary.api.node_access import load_node as _load_node
from pandary.api.node_models import NodeDetail
from pandary.api.node_reads import node_detail
from pandary.db.models import (
    AttributeDefinition,
    AuditEvent,
    ChangeEvent,
    Node,
    NodeKind,
    NodeKindAttribute,
    NodeTaxonValue,
    Taxon,
)
from pandary.dependencies import (
    AdminCsrfPrincipal,
    AdminPrincipal,
    CsrfPrincipal,
    DatabaseSession,
    PrincipalDependency,
)
from pandary.domain import node_commands as _commands
from pandary.domain.attributes import normalized_attribute_parts, validate_attribute_value
from pandary.domain.commands import CommandError
from pandary.domain.loan_commands import refuse_half_a_loan
from pandary.domain.operations import (
    IdempotencyAttempt,
    begin_idempotent_operation,
    complete_idempotent_operation,
    request_digest,
)
from pandary.domain.operations import (
    canonical_uuid_parameter as _canonical_uuid_parameter,
)
from pandary.domain.projection import project_catalogue_node, project_catalogue_nodes
from pandary.domain.tags import normalized_tag_name
from pandary.domain.taxonomy import (
    category_paths,
    lock_category_tree,
    normalized_category_key,
    normalized_category_name,
    require_active_category,
)

metadata_router = APIRouter(prefix="/metadata", tags=["metadata"])
node_metadata_router = APIRouter(prefix="/nodes", tags=["metadata"])


class AttributeDefinitionView(BaseModel):
    id: uuid.UUID
    key: str
    revision: int
    display_name: str
    value_type: str
    value_schema: dict[str, object]
    facetable: bool
    searchable: bool
    display_priority: int
    search_weight: float
    applicable_kind_keys: list[str]
    is_system: bool
    retired_at: datetime | None
    mutation_pin_supported: Literal[True]


EditableAttributeType = Literal["text", "number", "boolean", "enum", "date", "identifier"]


def _normalized_definition_display_name(value: str) -> str:
    normalized = value.strip()
    if not normalized:
        raise ValueError("Display name must not be blank")
    return normalized


def _normalized_definition_kind_keys(value: list[str]) -> list[str]:
    normalized = [key.strip().casefold() for key in value]
    if any(not key or len(key) > 80 for key in normalized):
        raise ValueError("Every archetype key must be nonblank and at most 80 characters")
    if len(normalized) != len(set(normalized)):
        raise ValueError("Archetype keys must be unique")
    return normalized


class AttributeDefinitionCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stable_key: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]*$", min_length=1, max_length=160)
    display_name: str = Field(min_length=1, max_length=240)
    value_type: EditableAttributeType
    value_schema: dict[str, object] = Field(default_factory=dict)
    facetable: bool = False
    searchable: bool = True
    display_priority: int = Field(default=0, ge=-1_000, le=1_000)
    search_weight: Decimal = Field(default=Decimal("1.0"), ge=0, le=10, max_digits=6)
    applicable_kind_keys: list[str] = Field(min_length=1, max_length=50)

    @field_validator("display_name")
    @classmethod
    def normalize_display_name(cls, value: str) -> str:
        return _normalized_definition_display_name(value)

    @field_validator("applicable_kind_keys")
    @classmethod
    def normalize_kind_keys(cls, value: list[str]) -> list[str]:
        return _normalized_definition_kind_keys(value)

    @model_validator(mode="after")
    def validate_schema(self) -> AttributeDefinitionCreate:
        _validate_definition_schema(self.value_type, self.value_schema)
        return self


class AttributeDefinitionRevisionCreate(BaseModel):
    model_config = ConfigDict(
        extra="forbid",
        json_schema_extra={
            "anyOf": [
                {
                    "required": ["display_name"],
                    "properties": {"display_name": {"not": {"type": "null"}}},
                },
                {
                    "required": ["value_schema"],
                    "properties": {"value_schema": {"not": {"type": "null"}}},
                },
                {
                    "required": ["facetable"],
                    "properties": {"facetable": {"not": {"type": "null"}}},
                },
                {
                    "required": ["searchable"],
                    "properties": {"searchable": {"not": {"type": "null"}}},
                },
                {
                    "required": ["display_priority"],
                    "properties": {"display_priority": {"not": {"type": "null"}}},
                },
                {
                    "required": ["search_weight"],
                    "properties": {"search_weight": {"not": {"type": "null"}}},
                },
                {
                    "required": ["applicable_kind_keys"],
                    "properties": {"applicable_kind_keys": {"not": {"type": "null"}}},
                },
            ]
        },
    )

    expected_revision: int = Field(ge=1)
    display_name: str | None = Field(default=None, min_length=1, max_length=240)
    value_schema: dict[str, object] | None = None
    facetable: bool | None = None
    searchable: bool | None = None
    display_priority: int | None = Field(default=None, ge=-1_000, le=1_000)
    search_weight: Decimal | None = Field(default=None, ge=0, le=10, max_digits=6)
    applicable_kind_keys: list[str] | None = Field(default=None, min_length=1, max_length=50)

    @field_validator("display_name")
    @classmethod
    def normalize_display_name(cls, value: str | None) -> str | None:
        return None if value is None else _normalized_definition_display_name(value)

    @field_validator("applicable_kind_keys")
    @classmethod
    def normalize_kind_keys(cls, value: list[str] | None) -> list[str] | None:
        return None if value is None else _normalized_definition_kind_keys(value)

    @model_validator(mode="after")
    def requires_change(self) -> AttributeDefinitionRevisionCreate:
        if not any(
            getattr(self, name) is not None
            for name in self.model_fields_set - {"expected_revision"}
        ):
            raise ValueError("At least one revision field is required")
        return self


class AttributeDefinitionLifecycleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)


class AttributeMutationPin(BaseModel):
    """The exact active definition revision a client rendered before editing."""

    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    expected_definition_id: uuid.UUID
    expected_definition_revision: int = Field(ge=1)
    operation_id: uuid.UUID | None = None


class AttributeSet(AttributeMutationPin):
    value: Any
    unit: str | None = Field(default=None, max_length=40)


class AttributeClear(AttributeMutationPin):
    pass


class TaxonCreate(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    parent_id: uuid.UUID | None = None
    stable_key: str = Field(min_length=1, max_length=160)
    display_name: str = Field(min_length=1, max_length=240)
    synonyms: list[str] = Field(default_factory=list, max_length=100)


class TaxonView(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    stable_key: str
    display_name: str
    synonyms: list[Any]


class CategoryView(BaseModel):
    id: uuid.UUID
    parent_id: uuid.UUID | None
    stable_key: str
    display_name: str
    full_path: list[str]
    revision: int
    sort_order: int
    archived_at: datetime | None
    origin: str
    governance_state: str


class CategoryCreate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    parent_id: uuid.UUID | None = None
    stable_key: str = Field(min_length=1, max_length=160)
    display_name: str = Field(min_length=1, max_length=240)
    sort_order: int | None = Field(default=None, ge=0)
    operation_id: uuid.UUID | None = None


class CategoryUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    display_name: str | None = Field(default=None, min_length=1, max_length=240)
    parent_id: uuid.UUID | None = None
    sort_order: int | None = Field(default=None, ge=0)
    operation_id: uuid.UUID | None = None

    @model_validator(mode="after")
    def require_change(self) -> CategoryUpdate:
        if not (set(self.model_fields_set) - {"expected_revision", "operation_id"}):
            raise ValueError("At least one category field is required")
        return self


class CategoryLifecycleUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    operation_id: uuid.UUID | None = None


class VersionedNodeAction(BaseModel):
    expected_version: int = Field(ge=1)
    operation_id: uuid.UUID | None = None


def _metadata_operation_id(
    *,
    operation_id: uuid.UUID | None,
    idempotency_key: str | None,
) -> uuid.UUID | None:
    """Resolve the optional durable operation identifier for metadata edits.

    Body IDs are UUID-typed and therefore compare semantically, while the HTTP
    header deliberately has to use the canonical lower-case UUID spelling.  That
    lets a client send a normal UUID JSON field without making the wire header
    ambiguous or accidentally creating two durable operation identities.
    """

    header_operation_id = (
        _canonical_uuid_parameter(idempotency_key, parameter_name="Idempotency-Key")
        if idempotency_key is not None
        else None
    )
    if operation_id is not None and header_operation_id is not None:
        if operation_id != header_operation_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="operation_id and Idempotency-Key must identify the same UUID",
            )
        return operation_id
    return operation_id or header_operation_id


def _metadata_mutation_digest(
    *,
    action: str,
    request_path: str,
    node_id: uuid.UUID,
    expected_version: int,
    target: dict[str, object],
) -> bytes:
    """Bind a reusable metadata operation ID to exactly one target mutation."""

    serialized = json.dumps(
        {
            "action": action,
            "request_path": request_path,
            "node_id": str(node_id),
            "expected_version": expected_version,
            "target": target,
        },
        default=str,
        ensure_ascii=False,
        separators=(",", ":"),
        sort_keys=True,
    )
    return request_digest(serialized.encode())


async def _begin_metadata_mutation(
    session: DatabaseSession,
    *,
    principal: CsrfPrincipal,
    scope_key: str,
    operation_id: uuid.UUID | None,
    http_method: str,
    request_path: str,
    digest: bytes,
) -> IdempotencyAttempt | None:
    if operation_id is None:
        return None
    return await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key=scope_key,
        idempotency_key=str(operation_id),
        http_method=http_method,
        request_path=request_path,
        digest=digest,
    )


def _normalized_attribute_parts(
    value: Any,
) -> tuple[str | None, Decimal | None, bool | None, date | None]:
    return normalized_attribute_parts(value)


def _validate_attribute_value(
    definition: AttributeDefinition,
    value: Any,
    unit: str | None = None,
) -> None:
    """Keep the REST error contract while the rule itself lives in the domain."""

    try:
        validate_attribute_value(definition, value, unit=unit)
    except CommandError as error:
        raise _command_http_exception(error) from error


def _validate_definition_schema(value_type: str, schema: dict[str, object]) -> None:
    allowed_keys = {
        "number": {"minimum", "maximum", "integer", "units", "default_unit"},
        "enum": {"enum"},
    }.get(value_type, set())
    if set(schema) - allowed_keys:
        raise ValueError(f"Unsupported schema fields for {value_type}")
    if value_type == "enum":
        options = schema.get("enum")
        if not isinstance(options, list) or not 1 <= len(options) <= 100:
            raise ValueError("Enum properties need between 1 and 100 options")
        if any(
            not isinstance(item, str) or not item.strip() or len(item) > 160 for item in options
        ):
            raise ValueError("Enum options must be nonblank strings of at most 160 characters")
        normalized_options = [item.strip() for item in options]
        if len(normalized_options) != len(set(normalized_options)):
            raise ValueError("Enum options must be unique")
        schema["enum"] = normalized_options
    if value_type == "number":
        minimum = schema.get("minimum")
        maximum = schema.get("maximum")
        if minimum is not None and (
            not isinstance(minimum, int | float) or isinstance(minimum, bool)
        ):
            raise ValueError("Number minimum must be numeric")
        if maximum is not None and (
            not isinstance(maximum, int | float) or isinstance(maximum, bool)
        ):
            raise ValueError("Number maximum must be numeric")
        if minimum is not None and maximum is not None and minimum > maximum:
            raise ValueError("Number minimum cannot exceed maximum")
        if "integer" in schema and not isinstance(schema["integer"], bool):
            raise ValueError("Number integer must be true or false")
        if "units" in schema:
            units = schema["units"]
            if not isinstance(units, list) or len(units) > 20:
                raise ValueError("Number units must be a list of at most 20 values")
            if any(
                not isinstance(unit, str) or not unit.strip() or len(unit) > 40 for unit in units
            ):
                raise ValueError("Number units must be nonblank strings of at most 40 characters")
            normalized_units = [unit.strip() for unit in units]
            if len(normalized_units) != len(set(normalized_units)):
                raise ValueError("Number units must be unique")
            schema["units"] = normalized_units
        if "default_unit" in schema:
            default_unit = schema["default_unit"]
            if (
                not isinstance(default_unit, str)
                or not default_unit.strip()
                or len(default_unit) > 40
            ):
                raise ValueError(
                    "Number default_unit must be a nonblank string of at most 40 characters"
                )
            normalized_default_unit = default_unit.strip()
            units = schema.get("units")
            if not isinstance(units, list) or normalized_default_unit not in units:
                raise ValueError("Number default_unit must be one of units")
            schema["default_unit"] = normalized_default_unit


async def _active_kind_map(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    kind_keys: list[str],
) -> dict[str, NodeKind]:
    kinds = list(
        await session.scalars(
            select(NodeKind).where(
                NodeKind.workspace_id == workspace_id,
                NodeKind.stable_key.in_(kind_keys),
                NodeKind.archived_at.is_(None),
            )
        )
    )
    by_key = {kind.stable_key: kind for kind in kinds}
    missing = sorted(set(kind_keys) - set(by_key))
    if missing:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Unknown or archived archetype: {missing[0]}",
        )
    return by_key


async def _definition_kind_keys(
    session: DatabaseSession,
    definition_ids: list[uuid.UUID],
    *,
    include_archived: bool = True,
) -> dict[uuid.UUID, list[str]]:
    if not definition_ids:
        return {}
    query = (
        select(NodeKindAttribute.attribute_definition_id, NodeKind.stable_key)
        .join(
            NodeKind,
            (NodeKind.id == NodeKindAttribute.node_kind_id)
            & (NodeKind.workspace_id == NodeKindAttribute.workspace_id),
        )
        .where(NodeKindAttribute.attribute_definition_id.in_(definition_ids))
        .order_by(NodeKind.sort_order, NodeKind.stable_key)
    )
    if not include_archived:
        query = query.where(NodeKind.archived_at.is_(None))
    rows = await session.execute(query)
    result: dict[uuid.UUID, list[str]] = {definition_id: [] for definition_id in definition_ids}
    for definition_id, key in rows.tuples():
        result[definition_id].append(key)
    return result


def _definition_view(
    definition: AttributeDefinition,
    applicable_kind_keys: list[str],
) -> AttributeDefinitionView:
    return AttributeDefinitionView(
        id=definition.id,
        key=definition.stable_key,
        revision=definition.revision,
        display_name=definition.display_name,
        value_type=definition.value_type,
        value_schema=definition.value_schema,
        facetable=definition.facetable,
        searchable=definition.searchable,
        display_priority=definition.display_priority,
        search_weight=float(definition.search_weight),
        applicable_kind_keys=applicable_kind_keys,
        is_system=definition.is_system,
        retired_at=definition.retired_at,
        mutation_pin_supported=True,
    )


def _record_attribute_definition_audit(
    session: DatabaseSession,
    principal: AdminCsrfPrincipal,
    *,
    action: str,
    definition: AttributeDefinition,
    detail: dict[str, object],
) -> None:
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action=action,
            subject_type="attribute_definition",
            subject_id=definition.id,
            detail={
                "stable_key": definition.stable_key,
                "revision": definition.revision,
                **detail,
            },
            occurred_at=datetime.now(UTC),
        )
    )


def _attach_definition_to_kinds(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    definition_id: uuid.UUID,
    kinds: dict[str, NodeKind],
) -> None:
    for key in sorted(kinds):
        session.add(
            NodeKindAttribute(
                workspace_id=workspace_id,
                node_kind_id=kinds[key].id,
                attribute_definition_id=definition_id,
            )
        )


async def _lock_attribute_definition_key(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    stable_key: str,
) -> None:
    """Serialize lifecycle changes for every revision of one stable property key."""

    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 14))"),
        {"key": f"attribute-definition:{workspace_id}:{stable_key}"},
    )


async def _definition_stable_key(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    definition_id: uuid.UUID,
) -> str:
    stable_key = await session.scalar(
        select(AttributeDefinition.stable_key).where(
            AttributeDefinition.workspace_id == workspace_id,
            AttributeDefinition.id == definition_id,
        )
    )
    if stable_key is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Property not found")
    return stable_key


async def _project_and_return(
    session: DatabaseSession,
    principal: CsrfPrincipal,
    node_id: uuid.UUID,
    version: int,
    *,
    attempt: IdempotencyAttempt | None = None,
) -> NodeDetail:
    await session.flush()
    await project_catalogue_node(
        session,
        workspace_id=principal.workspace_id,
        node_id=node_id,
        source_version=version,
    )
    return await _return_node_detail(
        session,
        principal,
        node_id,
        attempt=attempt,
    )


async def _return_node_detail(
    session: DatabaseSession,
    principal: CsrfPrincipal,
    node_id: uuid.UUID,
    *,
    attempt: IdempotencyAttempt | None = None,
) -> NodeDetail:
    """Persist a metadata response snapshot in the same transaction as its edits."""

    await session.flush()
    response = await node_detail(session, principal.workspace_id, node_id)
    if attempt is not None:
        complete_idempotent_operation(
            attempt,
            response_status=status.HTTP_200_OK,
            response_body=response.model_dump(mode="json"),
            resource_type="node",
            resource_id=node_id,
        )
    await session.commit()
    return response


@metadata_router.get("/attribute-definitions", response_model=list[AttributeDefinitionView])
async def list_attribute_definitions(
    principal: PrincipalDependency,
    session: DatabaseSession,
    kind_key: str | None = Query(default=None, min_length=1, max_length=80),
) -> list[AttributeDefinitionView]:
    query = select(AttributeDefinition).where(
        AttributeDefinition.workspace_id == principal.workspace_id,
        AttributeDefinition.retired_at.is_(None),
    )
    if kind_key is not None:
        normalized_kind_key = kind_key.strip().casefold()
        await _active_kind_map(session, principal.workspace_id, [normalized_kind_key])
        query = (
            query.join(
                NodeKindAttribute,
                (NodeKindAttribute.attribute_definition_id == AttributeDefinition.id)
                & (NodeKindAttribute.workspace_id == AttributeDefinition.workspace_id),
            )
            .join(
                NodeKind,
                (NodeKind.id == NodeKindAttribute.node_kind_id)
                & (NodeKind.workspace_id == NodeKindAttribute.workspace_id),
            )
            .where(NodeKind.stable_key == normalized_kind_key)
        )
    definitions = list(
        await session.scalars(
            query.order_by(
                AttributeDefinition.display_priority.desc(),
                AttributeDefinition.display_name,
            )
        )
    )
    kind_keys = await _definition_kind_keys(session, [definition.id for definition in definitions])
    return [_definition_view(definition, kind_keys[definition.id]) for definition in definitions]


@metadata_router.get(
    "/attribute-definitions/manage",
    response_model=list[AttributeDefinitionView],
)
async def list_managed_attribute_definitions(
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> list[AttributeDefinitionView]:
    definitions = list(
        await session.scalars(
            select(AttributeDefinition)
            .where(AttributeDefinition.workspace_id == principal.workspace_id)
            .order_by(
                AttributeDefinition.stable_key,
                AttributeDefinition.revision.desc(),
            )
        )
    )
    kind_keys = await _definition_kind_keys(session, [definition.id for definition in definitions])
    return [_definition_view(definition, kind_keys[definition.id]) for definition in definitions]


@metadata_router.post(
    "/attribute-definitions",
    response_model=AttributeDefinitionView,
    status_code=status.HTTP_201_CREATED,
)
async def create_attribute_definition(
    request: AttributeDefinitionCreate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> AttributeDefinitionView:
    await _lock_attribute_definition_key(
        session,
        principal.workspace_id,
        request.stable_key,
    )
    existing = await session.scalar(
        select(AttributeDefinition.id).where(
            AttributeDefinition.workspace_id == principal.workspace_id,
            AttributeDefinition.stable_key == request.stable_key,
        )
    )
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A property already uses that canonical key",
        )
    kinds = await _active_kind_map(
        session,
        principal.workspace_id,
        request.applicable_kind_keys,
    )
    definition = AttributeDefinition(
        id=uuid.uuid7(),
        workspace_id=principal.workspace_id,
        stable_key=request.stable_key,
        revision=1,
        display_name=request.display_name,
        value_type=request.value_type,
        value_schema=request.value_schema,
        facetable=request.facetable,
        searchable=request.searchable,
        display_priority=request.display_priority,
        search_weight=request.search_weight,
        active_from=datetime.now(UTC),
        is_system=False,
    )
    session.add(definition)
    _attach_definition_to_kinds(session, principal.workspace_id, definition.id, kinds)
    try:
        await session.flush()
    except IntegrityError as error:
        await session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A property already uses that canonical key",
        ) from error
    _record_attribute_definition_audit(
        session,
        principal,
        action="attribute_definition.created",
        definition=definition,
        detail={"applicable_kind_keys": sorted(kinds)},
    )
    await session.commit()
    await session.refresh(definition)
    return _definition_view(definition, sorted(kinds))


async def _locked_definition(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    definition_id: uuid.UUID,
) -> AttributeDefinition:
    definition = await session.scalar(
        select(AttributeDefinition)
        .where(
            AttributeDefinition.workspace_id == workspace_id,
            AttributeDefinition.id == definition_id,
        )
        .with_for_update()
    )
    if definition is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Property not found")
    return definition


def _raise_attribute_definition_conflict(
    *,
    attribute_key: str,
    expected_definition_id: uuid.UUID,
    expected_definition_revision: int,
    current: AttributeDefinition | None,
) -> Never:
    """Reject a mutation rendered against a different definition generation."""

    raise HTTPException(
        status_code=status.HTTP_409_CONFLICT,
        detail={
            "code": "attribute_definition_conflict",
            "attribute_key": attribute_key,
            "expected_definition_id": str(expected_definition_id),
            "expected_definition_revision": expected_definition_revision,
            "current_definition_id": str(current.id) if current is not None else None,
            "current_definition_revision": current.revision if current is not None else None,
        },
    )


async def _locked_active_attribute_definition(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    attribute_key: str,
    expected_definition_id: uuid.UUID,
    expected_definition_revision: int,
    node_kind_id: uuid.UUID,
) -> AttributeDefinition:
    """Pin one mutation to the active, applicable definition under its key lock.

    Definition lifecycle operations take the same transaction-scoped advisory lock,
    so no successor, retirement, restoration, or archetype reassignment can race a
    value mutation after the browser or device has rendered its definition snapshot.
    """

    await _lock_attribute_definition_key(session, workspace_id, attribute_key)
    definition = await session.scalar(
        select(AttributeDefinition)
        .where(
            AttributeDefinition.workspace_id == workspace_id,
            AttributeDefinition.stable_key == attribute_key,
            AttributeDefinition.retired_at.is_(None),
        )
        .order_by(AttributeDefinition.revision.desc())
        .limit(1)
        .with_for_update()
    )
    if (
        definition is None
        or definition.id != expected_definition_id
        or definition.revision != expected_definition_revision
    ):
        _raise_attribute_definition_conflict(
            attribute_key=attribute_key,
            expected_definition_id=expected_definition_id,
            expected_definition_revision=expected_definition_revision,
            current=definition,
        )

    applicable = await session.scalar(
        select(NodeKindAttribute.node_kind_id)
        .where(
            NodeKindAttribute.workspace_id == workspace_id,
            NodeKindAttribute.attribute_definition_id == definition.id,
            NodeKindAttribute.node_kind_id == node_kind_id,
        )
        .with_for_update()
    )
    if applicable is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Property does not apply to this record's archetype",
        )
    return definition


@metadata_router.post(
    "/attribute-definitions/{definition_id}/revisions",
    response_model=AttributeDefinitionView,
    status_code=status.HTTP_201_CREATED,
)
async def create_attribute_definition_revision(
    definition_id: uuid.UUID,
    request: AttributeDefinitionRevisionCreate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> AttributeDefinitionView:
    stable_key = await _definition_stable_key(
        session,
        principal.workspace_id,
        definition_id,
    )
    await _lock_attribute_definition_key(session, principal.workspace_id, stable_key)
    current = await _locked_definition(
        session,
        principal.workspace_id,
        definition_id,
    )
    if current.revision != request.expected_revision:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Property revision changed"
        )
    if current.retired_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Create a successor from the active property revision",
        )
    all_revisions = list(
        await session.scalars(
            select(AttributeDefinition)
            .where(
                AttributeDefinition.workspace_id == principal.workspace_id,
                AttributeDefinition.stable_key == current.stable_key,
            )
            .order_by(AttributeDefinition.revision)
            .with_for_update()
        )
    )
    schema = (
        request.value_schema if request.value_schema is not None else dict(current.value_schema)
    )
    if request.value_schema is not None:
        try:
            _validate_definition_schema(current.value_type, schema)
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail=str(error),
            ) from error
    # An archetype archived since the last revision no longer takes new properties; the
    # successor keeps only the live ones unless the request names its own.
    current_kind_keys = (
        await _definition_kind_keys(session, [current.id], include_archived=False)
    )[current.id]
    if request.applicable_kind_keys is None and not current_kind_keys:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Every archetype this property applied to is archived; choose at least one",
        )
    requested_kind_keys = request.applicable_kind_keys or current_kind_keys
    kinds = await _active_kind_map(session, principal.workspace_id, requested_kind_keys)
    current.retired_at = datetime.now(UTC)
    successor = AttributeDefinition(
        id=uuid.uuid7(),
        workspace_id=principal.workspace_id,
        stable_key=current.stable_key,
        revision=max(revision.revision for revision in all_revisions) + 1,
        display_name=request.display_name or current.display_name,
        value_type=current.value_type,
        value_schema=schema,
        facetable=request.facetable if request.facetable is not None else current.facetable,
        searchable=request.searchable if request.searchable is not None else current.searchable,
        display_priority=request.display_priority
        if request.display_priority is not None
        else current.display_priority,
        search_weight=request.search_weight
        if request.search_weight is not None
        else current.search_weight,
        active_from=datetime.now(UTC),
        is_system=current.is_system,
    )
    session.add(successor)
    _attach_definition_to_kinds(session, principal.workspace_id, successor.id, kinds)
    await session.flush()
    _record_attribute_definition_audit(
        session,
        principal,
        action="attribute_definition.revised",
        definition=successor,
        detail={
            "predecessor_id": str(current.id),
            "applicable_kind_keys": sorted(kinds),
        },
    )
    await session.commit()
    await session.refresh(successor)
    return _definition_view(successor, sorted(kinds))


@metadata_router.post(
    "/attribute-definitions/{definition_id}/retire",
    response_model=AttributeDefinitionView,
)
async def retire_attribute_definition(
    definition_id: uuid.UUID,
    request: AttributeDefinitionLifecycleUpdate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> AttributeDefinitionView:
    stable_key = await _definition_stable_key(
        session,
        principal.workspace_id,
        definition_id,
    )
    await _lock_attribute_definition_key(session, principal.workspace_id, stable_key)
    definition = await _locked_definition(
        session,
        principal.workspace_id,
        definition_id,
    )
    if definition.revision != request.expected_revision:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Property revision changed"
        )
    if definition.retired_at is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Property is already retired"
        )
    kind_keys = (await _definition_kind_keys(session, [definition.id]))[definition.id]
    definition.retired_at = datetime.now(UTC)
    await session.flush()
    _record_attribute_definition_audit(
        session,
        principal,
        action="attribute_definition.retired",
        definition=definition,
        detail={},
    )
    await session.commit()
    await session.refresh(definition)
    return _definition_view(definition, kind_keys)


@metadata_router.post(
    "/attribute-definitions/{definition_id}/restore",
    response_model=AttributeDefinitionView,
)
async def restore_attribute_definition(
    definition_id: uuid.UUID,
    request: AttributeDefinitionLifecycleUpdate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> AttributeDefinitionView:
    stable_key = await _definition_stable_key(
        session,
        principal.workspace_id,
        definition_id,
    )
    await _lock_attribute_definition_key(session, principal.workspace_id, stable_key)
    target = await _locked_definition(session, principal.workspace_id, definition_id)
    if target.revision != request.expected_revision:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Property revision changed"
        )
    if target.retired_at is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Property is already active"
        )
    revisions = list(
        await session.scalars(
            select(AttributeDefinition)
            .where(
                AttributeDefinition.workspace_id == principal.workspace_id,
                AttributeDefinition.stable_key == target.stable_key,
            )
            .order_by(AttributeDefinition.revision)
            .with_for_update()
        )
    )
    now = datetime.now(UTC)
    replaced = next((revision for revision in revisions if revision.retired_at is None), None)
    if replaced is not None:
        replaced.retired_at = now
    target.retired_at = None
    target.active_from = now
    kind_keys = (await _definition_kind_keys(session, [target.id]))[target.id]
    await session.flush()
    _record_attribute_definition_audit(
        session,
        principal,
        action="attribute_definition.restored",
        definition=target,
        detail={"replaced_revision": replaced.revision if replaced is not None else None},
    )
    await session.commit()
    await session.refresh(target)
    return _definition_view(target, kind_keys)


@node_metadata_router.put("/{node_id}/attributes/{attribute_key}", response_model=NodeDetail)
async def set_node_attribute(
    node_id: uuid.UUID,
    attribute_key: str,
    request: AttributeSet,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        max_length=128,
        json_schema_extra={"format": "uuid"},
    ),
) -> NodeDetail:
    request_path = f"/api/v1/nodes/{node_id}/attributes/{attribute_key}"
    operation_id = _metadata_operation_id(
        operation_id=request.operation_id,
        idempotency_key=idempotency_key,
    )
    attempt = await _begin_metadata_mutation(
        session,
        principal=principal,
        scope_key="workspace:metadata-attribute-set",
        operation_id=operation_id,
        http_method="PUT",
        request_path=request_path,
        digest=_metadata_mutation_digest(
            action="attribute.set",
            request_path=request_path,
            node_id=node_id,
            expected_version=request.expected_version,
            target={
                "attribute_key": attribute_key,
                "expected_definition_id": str(request.expected_definition_id),
                "expected_definition_revision": request.expected_definition_revision,
                "value": request.value,
                "unit": request.unit,
            },
        ),
    )
    if attempt is not None and attempt.replay_body is not None:
        return NodeDetail.model_validate(attempt.replay_body)

    await _lock_attribute_definition_key(session, principal.workspace_id, attribute_key)
    node = await _load_node(session, principal.workspace_id, node_id, for_update=True)
    _assert_version(node, request.expected_version)
    definition = await _locked_active_attribute_definition(
        session,
        workspace_id=principal.workspace_id,
        attribute_key=attribute_key,
        expected_definition_id=request.expected_definition_id,
        expected_definition_revision=request.expected_definition_revision,
        node_kind_id=node.kind_id,
    )
    context = _command_context(session, principal, operation_id=operation_id or uuid.uuid7())
    try:
        await refuse_half_a_loan(context, node, key=attribute_key, value=request.value)
        outcome = await _commands.set_property(
            context,
            node,
            key=attribute_key,
            value=request.value,
            unit=request.unit,
            definition=definition,
        )
    except CommandError as error:
        raise _command_http_exception(error) from error
    if not outcome.changed:
        return await _return_node_detail(session, principal, node.id, attempt=attempt)
    return await _project_and_return(
        session,
        principal,
        node.id,
        node.version,
        attempt=attempt,
    )


@node_metadata_router.post(
    "/{node_id}/attributes/{attribute_key}/clear",
    response_model=NodeDetail,
)
async def clear_node_attribute(
    node_id: uuid.UUID,
    attribute_key: str,
    request: AttributeClear,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        max_length=128,
        json_schema_extra={"format": "uuid"},
    ),
) -> NodeDetail:
    request_path = f"/api/v1/nodes/{node_id}/attributes/{attribute_key}/clear"
    operation_id = _metadata_operation_id(
        operation_id=request.operation_id,
        idempotency_key=idempotency_key,
    )
    attempt = await _begin_metadata_mutation(
        session,
        principal=principal,
        scope_key="workspace:metadata-attribute-clear",
        operation_id=operation_id,
        http_method="POST",
        request_path=request_path,
        digest=_metadata_mutation_digest(
            action="attribute.clear",
            request_path=request_path,
            node_id=node_id,
            expected_version=request.expected_version,
            target={
                "attribute_key": attribute_key,
                "expected_definition_id": str(request.expected_definition_id),
                "expected_definition_revision": request.expected_definition_revision,
            },
        ),
    )
    if attempt is not None and attempt.replay_body is not None:
        return NodeDetail.model_validate(attempt.replay_body)

    await _lock_attribute_definition_key(session, principal.workspace_id, attribute_key)
    node = await _load_node(session, principal.workspace_id, node_id, for_update=True)
    _assert_version(node, request.expected_version)
    definition = await _locked_active_attribute_definition(
        session,
        workspace_id=principal.workspace_id,
        attribute_key=attribute_key,
        expected_definition_id=request.expected_definition_id,
        expected_definition_revision=request.expected_definition_revision,
        node_kind_id=node.kind_id,
    )
    context = _command_context(session, principal, operation_id=operation_id or uuid.uuid7())
    try:
        await refuse_half_a_loan(context, node, key=attribute_key)
        outcome = await _commands.clear_property(
            context,
            node,
            key=attribute_key,
            definition=definition,
        )
    except CommandError as error:
        raise _command_http_exception(error) from error
    if not outcome.changed:
        return await _return_node_detail(session, principal, node.id, attempt=attempt)
    return await _project_and_return(
        session,
        principal,
        node.id,
        node.version,
        attempt=attempt,
    )


def _category_view(category: Taxon, paths: dict[uuid.UUID, tuple[str, ...]]) -> CategoryView:
    return CategoryView(
        id=category.id,
        parent_id=category.parent_id,
        stable_key=category.stable_key,
        display_name=category.display_name,
        full_path=list(paths.get(category.id, (category.display_name,))),
        revision=category.revision,
        sort_order=category.sort_order,
        archived_at=category.archived_at,
        origin=category.origin,
        governance_state=category.governance_state,
    )


def _record_category_audit(
    session: DatabaseSession,
    principal: AdminCsrfPrincipal,
    *,
    action: str,
    category: Taxon,
    detail: dict[str, object],
    operation_id: uuid.UUID | None,
) -> None:
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action=action,
            subject_type="category",
            subject_id=category.id,
            operation_id=operation_id,
            detail={
                "stable_key": category.stable_key,
                "revision": category.revision,
                **detail,
            },
            occurred_at=datetime.now(UTC),
        )
    )


async def _category_descendant_ids(
    session: DatabaseSession, *, workspace_id: uuid.UUID, category_id: uuid.UUID
) -> list[uuid.UUID]:
    rows = await session.scalars(
        text(
            """
            WITH RECURSIVE descendants AS (
                SELECT id FROM taxons WHERE workspace_id = :workspace_id AND id = :category_id
                UNION ALL
                SELECT child.id FROM taxons AS child
                JOIN descendants AS parent ON child.parent_id = parent.id
                WHERE child.workspace_id = :workspace_id
            ) SELECT id FROM descendants
            """
        ),
        {"workspace_id": workspace_id, "category_id": category_id},
    )
    return list(rows)


async def _assert_category_parent(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    parent_id: uuid.UUID | None,
    moving_category_id: uuid.UUID | None = None,
) -> Taxon | None:
    if parent_id is None:
        return None
    parent = await session.scalar(
        select(Taxon)
        .where(Taxon.workspace_id == workspace_id, Taxon.id == parent_id)
        .with_for_update()
    )
    if parent is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail="Unknown parent category"
        )
    if parent.archived_at is not None or parent.governance_state != "governed":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="A category cannot have an archived or legacy parent",
        )
    if moving_category_id is not None:
        descendants = await _category_descendant_ids(
            session, workspace_id=workspace_id, category_id=moving_category_id
        )
        if parent.id in descendants:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="A category cannot be its own parent or descendant",
            )
    return parent


async def _assert_category_sibling_identity(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    parent_id: uuid.UUID | None,
    normalized_name: str,
    excluding_id: uuid.UUID | None = None,
) -> None:
    query = select(Taxon.id).where(
        Taxon.workspace_id == workspace_id,
        Taxon.parent_id.is_(parent_id) if parent_id is None else Taxon.parent_id == parent_id,
        Taxon.normalized_name == normalized_name,
    )
    if excluding_id is not None:
        query = query.where(Taxon.id != excluding_id)
    if await session.scalar(query.limit(1)) is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A sibling category already has this normalized name",
        )


async def _reproject_category_nodes(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    category_ids: list[uuid.UUID],
    only_multi_governed_categories: bool = False,
) -> None:
    if not category_ids:
        return
    query = (
        select(Node, NodeTaxonValue.taxon_id)
        .join(NodeTaxonValue, NodeTaxonValue.node_id == Node.id)
        .where(
            Node.workspace_id == workspace_id,
            NodeTaxonValue.workspace_id == workspace_id,
            NodeTaxonValue.taxon_id.in_(category_ids),
            NodeTaxonValue.is_current,
        )
    )
    if only_multi_governed_categories:
        # Sort order only changes the order of a record's own rendered category
        # list, which can differ only when it carries two or more current
        # governed categories.
        rendered_value = aliased(NodeTaxonValue)
        rendered_taxon = aliased(Taxon)
        rendered_category_count = (
            select(func.count(func.distinct(rendered_value.taxon_id)))
            .select_from(rendered_value)
            .join(rendered_taxon, rendered_taxon.id == rendered_value.taxon_id)
            .where(
                rendered_value.workspace_id == workspace_id,
                rendered_value.node_id == Node.id,
                rendered_value.is_current,
                rendered_value.review_state.not_in(["rejected", "superseded"]),
                rendered_taxon.workspace_id == workspace_id,
                rendered_taxon.governance_state == "governed",
                rendered_taxon.archived_at.is_(None),
            )
            .scalar_subquery()
        )
        query = query.where(rendered_category_count >= 2)
    rows = list(
        await session.execute(query.order_by(Node.id, NodeTaxonValue.taxon_id).with_for_update())
    )
    affected: dict[uuid.UUID, tuple[Node, set[uuid.UUID]]] = {}
    for node, taxon_id in rows:
        affected.setdefault(node.id, (node, set()))[1].add(taxon_id)
    versions: dict[uuid.UUID, int] = {}
    for node, node_category_ids in affected.values():
        # Category labels are part of the catalogue document and embedding input;
        # changing them is a semantic node change even though its physical facts do
        # not change.
        node.version += 1
        versions[node.id] = node.version
        if node.deleted_at is None:
            # Phones learn of the new version only through the change feed. This
            # is not a user's edit of the record, so it gets neither an audit row
            # nor a second projection through record_node_change.
            session.add(
                ChangeEvent(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    entity_type="node",
                    entity_id=node.id,
                    operation="category_labels_updated",
                    entity_version=node.version,
                    changed_fields={
                        "category_ids": sorted(str(value) for value in node_category_ids)
                    },
                )
            )
    if versions:
        await project_catalogue_nodes(
            session,
            workspace_id=workspace_id,
            node_ids=list(versions),
            source_versions=versions,
        )


async def _category_attempt(
    session: DatabaseSession,
    *,
    principal: AdminCsrfPrincipal,
    action: str,
    category_id: uuid.UUID | None,
    expected_revision: int | None,
    operation_id: uuid.UUID | None,
    idempotency_key: str | None,
    request_path: str,
    payload: dict[str, object],
) -> tuple[IdempotencyAttempt | None, uuid.UUID | None]:
    resolved = _metadata_operation_id(operation_id=operation_id, idempotency_key=idempotency_key)
    if resolved is None:
        return None, None
    return (
        await begin_idempotent_operation(
            session,
            workspace_id=principal.workspace_id,
            scope_key="workspace:category-lifecycle",
            idempotency_key=str(resolved),
            http_method="POST",
            request_path=request_path,
            digest=request_digest(
                json.dumps(
                    {
                        "action": action,
                        "category_id": str(category_id) if category_id else None,
                        "expected_revision": expected_revision,
                        "payload": payload,
                    },
                    sort_keys=True,
                    separators=(",", ":"),
                    default=str,
                ).encode()
            ),
        ),
        resolved,
    )


async def _return_category(
    session: DatabaseSession,
    *,
    category: Taxon,
    attempt: IdempotencyAttempt | None,
) -> CategoryView:
    paths = await category_paths(
        session, workspace_id=category.workspace_id, category_ids=[category.id]
    )
    view = _category_view(category, paths)
    if attempt is not None:
        complete_idempotent_operation(
            attempt,
            response_status=status.HTTP_200_OK,
            response_body=view.model_dump(mode="json"),
            resource_type="category",
            resource_id=category.id,
        )
    await session.commit()
    return view


@metadata_router.get("/categories", response_model=list[CategoryView])
async def list_categories(
    principal: PrincipalDependency,
    session: DatabaseSession,
    include_archived: bool = Query(default=False),
    include_legacy: bool = Query(default=True),
) -> list[CategoryView]:
    query = select(Taxon).where(Taxon.workspace_id == principal.workspace_id)
    if not include_archived:
        query = query.where(Taxon.archived_at.is_(None))
    if not include_legacy:
        query = query.where(Taxon.governance_state == "governed")
    categories = list(
        await session.scalars(query.order_by(Taxon.sort_order, Taxon.display_name, Taxon.id))
    )
    paths = await category_paths(session, workspace_id=principal.workspace_id)
    return [_category_view(category, paths) for category in categories]


@metadata_router.post(
    "/categories", response_model=CategoryView, status_code=status.HTTP_201_CREATED
)
async def create_category(
    request: CategoryCreate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> CategoryView:
    try:
        stable_key = normalized_category_key(request.stable_key)
        normalized_name = normalized_category_name(request.display_name)
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
        ) from error
    attempt, resolved_operation_id = await _category_attempt(
        session,
        principal=principal,
        action="category.created",
        category_id=request.id,
        expected_revision=None,
        operation_id=request.operation_id,
        idempotency_key=idempotency_key,
        request_path="/api/v1/metadata/categories",
        payload={
            "parent_id": str(request.parent_id) if request.parent_id else None,
            "stable_key": stable_key,
            "display_name": request.display_name,
            "sort_order": request.sort_order,
        },
    )
    if attempt is not None and attempt.replay_body is not None:
        return CategoryView.model_validate(attempt.replay_body)
    await lock_category_tree(session, principal.workspace_id)
    parent = await _assert_category_parent(
        session, workspace_id=principal.workspace_id, parent_id=request.parent_id
    )
    await _assert_category_sibling_identity(
        session,
        workspace_id=principal.workspace_id,
        parent_id=request.parent_id,
        normalized_name=normalized_name,
    )
    exists = await session.scalar(
        select(Taxon.id).where(
            Taxon.workspace_id == principal.workspace_id, Taxon.stable_key == stable_key
        )
    )
    if exists is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Category key already exists"
        )
    sort_order = request.sort_order
    if sort_order is None:
        sort_order = len(
            list(
                await session.scalars(
                    select(Taxon.id).where(
                        Taxon.workspace_id == principal.workspace_id,
                        Taxon.parent_id.is_(request.parent_id)
                        if request.parent_id is None
                        else Taxon.parent_id == request.parent_id,
                    )
                )
            )
        )
    category = Taxon(
        id=request.id,
        workspace_id=principal.workspace_id,
        parent_id=parent.id if parent else None,
        stable_key=stable_key,
        display_name=" ".join(request.display_name.strip().split()),
        normalized_name=normalized_name,
        sort_order=sort_order,
        origin="user",
        governance_state="governed",
    )
    session.add(category)
    await session.flush()
    _record_category_audit(
        session,
        principal,
        action="category.created",
        category=category,
        detail={"parent_id": str(category.parent_id) if category.parent_id else None},
        operation_id=resolved_operation_id,
    )
    return await _return_category(session, category=category, attempt=attempt)


async def _locked_category(
    session: DatabaseSession, *, workspace_id: uuid.UUID, category_id: uuid.UUID
) -> Taxon:
    category = await session.scalar(
        select(Taxon)
        .where(Taxon.workspace_id == workspace_id, Taxon.id == category_id)
        .with_for_update()
    )
    if category is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found")
    if category.governance_state != "governed":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Legacy categories are read-only"
        )
    return category


@metadata_router.patch("/categories/{category_id}", response_model=CategoryView)
async def update_category(
    category_id: uuid.UUID,
    request: CategoryUpdate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> CategoryView:
    attempt, resolved_operation_id = await _category_attempt(
        session,
        principal=principal,
        action="category.updated",
        category_id=category_id,
        expected_revision=request.expected_revision,
        operation_id=request.operation_id,
        idempotency_key=idempotency_key,
        request_path=f"/api/v1/metadata/categories/{category_id}",
        payload=request.model_dump(mode="json", exclude={"operation_id"}),
    )
    if attempt is not None and attempt.replay_body is not None:
        return CategoryView.model_validate(attempt.replay_body)
    await lock_category_tree(session, principal.workspace_id)
    category = await _locked_category(
        session, workspace_id=principal.workspace_id, category_id=category_id
    )
    if category.revision != request.expected_revision:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Category revision changed"
        )
    descendants = await _category_descendant_ids(
        session, workspace_id=principal.workspace_id, category_id=category.id
    )
    rendered_before = (category.display_name, category.parent_id, category.sort_order)
    if "display_name" in request.model_fields_set and request.display_name is not None:
        try:
            normalized_name = normalized_category_name(request.display_name)
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT, detail=str(error)
            ) from error
        parent_id = (
            request.parent_id if "parent_id" in request.model_fields_set else category.parent_id
        )
        await _assert_category_sibling_identity(
            session,
            workspace_id=principal.workspace_id,
            parent_id=parent_id,
            normalized_name=normalized_name,
            excluding_id=category.id,
        )
        category.display_name = " ".join(request.display_name.strip().split())
        category.normalized_name = normalized_name
    if "parent_id" in request.model_fields_set:
        await _assert_category_parent(
            session,
            workspace_id=principal.workspace_id,
            parent_id=request.parent_id,
            moving_category_id=category.id,
        )
        if "display_name" not in request.model_fields_set:
            await _assert_category_sibling_identity(
                session,
                workspace_id=principal.workspace_id,
                parent_id=request.parent_id,
                normalized_name=category.normalized_name,
                excluding_id=category.id,
            )
        category.parent_id = request.parent_id
    if request.sort_order is not None:
        category.sort_order = request.sort_order
    category.revision += 1
    await session.flush()
    # Category fields that reach the projected catalogue document:
    # - display_name: taxonomy_paths[].full_path and its order tie-breaker;
    # - parent_id: every descendant path in taxonomy_paths[].full_path;
    # - sort_order: the ordering of a record's own taxonomy_paths list, which can
    #   change only for records carrying two or more current governed categories;
    # - archived_at: archive/restore includes or omits the category from the list
    #   (always reprojected there);
    # - governance_state, origin and stable_key are also rendered in
    #   taxonomy_paths, but no category endpoint here changes them.
    rendered_after = (category.display_name, category.parent_id, category.sort_order)
    if rendered_after != rendered_before:
        sort_order_only = rendered_after[:2] == rendered_before[:2]
        await _reproject_category_nodes(
            session,
            workspace_id=principal.workspace_id,
            category_ids=descendants,
            only_multi_governed_categories=sort_order_only,
        )
    _record_category_audit(
        session,
        principal,
        action="category.updated",
        category=category,
        detail={"affected_category_count": len(descendants)},
        operation_id=resolved_operation_id,
    )
    return await _return_category(session, category=category, attempt=attempt)


async def _set_category_archive_state(
    category_id: uuid.UUID,
    request: CategoryLifecycleUpdate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
    *,
    archived: bool,
    idempotency_key: str | None,
) -> CategoryView:
    action = "category.archived" if archived else "category.restored"
    attempt, resolved_operation_id = await _category_attempt(
        session,
        principal=principal,
        action=action,
        category_id=category_id,
        expected_revision=request.expected_revision,
        operation_id=request.operation_id,
        idempotency_key=idempotency_key,
        request_path=(
            f"/api/v1/metadata/categories/{category_id}/{'archive' if archived else 'restore'}"
        ),
        payload=request.model_dump(mode="json", exclude={"operation_id"}),
    )
    if attempt is not None and attempt.replay_body is not None:
        return CategoryView.model_validate(attempt.replay_body)
    await lock_category_tree(session, principal.workspace_id)
    category = await _locked_category(
        session, workspace_id=principal.workspace_id, category_id=category_id
    )
    if category.revision != request.expected_revision:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Category revision changed"
        )
    descendants = await _category_descendant_ids(
        session, workspace_id=principal.workspace_id, category_id=category.id
    )
    rows = list(
        await session.scalars(
            select(Taxon)
            .where(Taxon.workspace_id == principal.workspace_id, Taxon.id.in_(descendants))
            .with_for_update()
        )
    )
    now = datetime.now(UTC)
    cascade_operation_id: uuid.UUID | None
    if archived:
        if category.archived_at is not None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Category is already archived"
            )
        cascade_operation_id = resolved_operation_id or uuid.uuid7()
        for row in rows:
            # Do not take ownership of an independently archived descendant.
            if row.archived_at is None:
                row.archived_at = now
                row.archive_operation_id = cascade_operation_id
                row.revision += 1
    else:
        if category.archived_at is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT, detail="Category is already active"
            )
        if category.parent_id is not None:
            await _assert_category_parent(
                session, workspace_id=principal.workspace_id, parent_id=category.parent_id
            )
        cascade_operation_id = category.archive_operation_id
        if cascade_operation_id is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This Category was not archived by a restorable cascade",
            )
        for row in rows:
            if row.archive_operation_id == cascade_operation_id:
                row.archived_at = None
                row.archive_operation_id = None
                row.revision += 1
    await session.flush()
    await _reproject_category_nodes(
        session, workspace_id=principal.workspace_id, category_ids=descendants
    )
    _record_category_audit(
        session,
        principal,
        action=action,
        category=category,
        detail={"affected_category_count": len(descendants)},
        operation_id=resolved_operation_id,
    )
    return await _return_category(session, category=category, attempt=attempt)


@metadata_router.post("/categories/{category_id}/archive", response_model=CategoryView)
async def archive_category(
    category_id: uuid.UUID,
    request: CategoryLifecycleUpdate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> CategoryView:
    return await _set_category_archive_state(
        category_id, request, principal, session, archived=True, idempotency_key=idempotency_key
    )


@metadata_router.post("/categories/{category_id}/restore", response_model=CategoryView)
async def restore_category(
    category_id: uuid.UUID,
    request: CategoryLifecycleUpdate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> CategoryView:
    return await _set_category_archive_state(
        category_id, request, principal, session, archived=False, idempotency_key=idempotency_key
    )


@metadata_router.get("/taxons", response_model=list[TaxonView])
async def list_taxons(
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> list[TaxonView]:
    taxons = (
        await session.scalars(
            select(Taxon)
            .where(Taxon.workspace_id == principal.workspace_id, Taxon.archived_at.is_(None))
            .order_by(Taxon.display_name)
        )
    ).all()
    return [
        TaxonView(
            id=taxon.id,
            parent_id=taxon.parent_id,
            stable_key=taxon.stable_key,
            display_name=taxon.display_name,
            synonyms=taxon.synonyms,
        )
        for taxon in taxons
    ]


@metadata_router.post("/taxons", response_model=TaxonView, status_code=status.HTTP_201_CREATED)
async def create_taxon(
    request: TaxonCreate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> TaxonView:
    del request, principal, session
    raise HTTPException(
        status_code=status.HTTP_410_GONE,
        detail="Taxon creation was retired; create a governed Category at /metadata/categories",
    )


@node_metadata_router.put("/{node_id}/taxons/{taxon_id}", response_model=NodeDetail)
async def add_node_taxon(
    node_id: uuid.UUID,
    taxon_id: uuid.UUID,
    request: VersionedNodeAction,
    principal: CsrfPrincipal,
    session: DatabaseSession,
) -> NodeDetail:
    taxon = await require_active_category(
        session, workspace_id=principal.workspace_id, category_id=taxon_id
    )
    node = await _load_node(session, principal.workspace_id, node_id, for_update=True)
    _assert_version(node, request.expected_version)
    try:
        outcome = await _commands.add_category(
            _command_context(
                session,
                principal,
                operation_id=request.operation_id or uuid.uuid7(),
            ),
            node,
            category=taxon,
        )
    except CommandError as error:
        raise _command_http_exception(error) from error
    if not outcome.changed:
        return await node_detail(session, principal.workspace_id, node.id)
    return await _project_and_return(session, principal, node.id, node.version)


@node_metadata_router.post("/{node_id}/taxons/{taxon_id}/remove", response_model=NodeDetail)
async def remove_node_taxon(
    node_id: uuid.UUID,
    taxon_id: uuid.UUID,
    request: VersionedNodeAction,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        max_length=128,
        json_schema_extra={"format": "uuid"},
    ),
) -> NodeDetail:
    request_path = f"/api/v1/nodes/{node_id}/taxons/{taxon_id}/remove"
    operation_id = _metadata_operation_id(
        operation_id=request.operation_id,
        idempotency_key=idempotency_key,
    )
    attempt = await _begin_metadata_mutation(
        session,
        principal=principal,
        scope_key="workspace:metadata-taxon-remove",
        operation_id=operation_id,
        http_method="POST",
        request_path=request_path,
        digest=_metadata_mutation_digest(
            action="taxon.remove",
            request_path=request_path,
            node_id=node_id,
            expected_version=request.expected_version,
            target={"taxon_id": str(taxon_id)},
        ),
    )
    if attempt is not None and attempt.replay_body is not None:
        return NodeDetail.model_validate(attempt.replay_body)
    taxon = await require_active_category(
        session, workspace_id=principal.workspace_id, category_id=taxon_id
    )
    node = await _load_node(session, principal.workspace_id, node_id, for_update=True)
    _assert_version(node, request.expected_version)
    try:
        outcome = await _commands.remove_category(
            _command_context(
                session,
                principal,
                operation_id=operation_id or uuid.uuid7(),
            ),
            node,
            category=taxon,
        )
    except CommandError as error:
        raise _command_http_exception(error) from error
    if not outcome.changed:
        return await _return_node_detail(session, principal, node.id, attempt=attempt)
    return await _project_and_return(
        session,
        principal,
        node.id,
        node.version,
        attempt=attempt,
    )


@node_metadata_router.put("/{node_id}/tags/{tag_name}", response_model=NodeDetail)
async def add_node_tag(
    node_id: uuid.UUID,
    tag_name: str,
    request: VersionedNodeAction,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        max_length=128,
        json_schema_extra={"format": "uuid"},
    ),
) -> NodeDetail:
    normalized = normalized_tag_name(tag_name)
    if not normalized or len(normalized) > 160:
        raise HTTPException(status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail="Invalid tag")
    request_path = f"/api/v1/nodes/{node_id}/tags/{tag_name}"
    operation_id = _metadata_operation_id(
        operation_id=request.operation_id,
        idempotency_key=idempotency_key,
    )
    attempt = await _begin_metadata_mutation(
        session,
        principal=principal,
        scope_key="workspace:metadata-tag-add",
        operation_id=operation_id,
        http_method="PUT",
        request_path=request_path,
        digest=_metadata_mutation_digest(
            action="tag.add",
            request_path=request_path,
            node_id=node_id,
            expected_version=request.expected_version,
            target={"normalized_tag": normalized},
        ),
    )
    if attempt is not None and attempt.replay_body is not None:
        return NodeDetail.model_validate(attempt.replay_body)

    node = await _load_node(session, principal.workspace_id, node_id, for_update=True)
    _assert_version(node, request.expected_version)
    try:
        outcome = await _commands.add_tag(
            _command_context(
                session,
                principal,
                operation_id=operation_id or uuid.uuid7(),
            ),
            node,
            name=tag_name,
        )
    except CommandError as error:
        raise _command_http_exception(error) from error
    if not outcome.changed:
        return await _return_node_detail(session, principal, node.id, attempt=attempt)
    return await _project_and_return(
        session,
        principal,
        node.id,
        node.version,
        attempt=attempt,
    )


@node_metadata_router.delete("/{node_id}/tags/{tag_id}", response_model=NodeDetail)
async def remove_node_tag(
    node_id: uuid.UUID,
    tag_id: uuid.UUID,
    request: VersionedNodeAction,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(
        default=None,
        alias="Idempotency-Key",
        max_length=128,
        json_schema_extra={"format": "uuid"},
    ),
) -> NodeDetail:
    request_path = f"/api/v1/nodes/{node_id}/tags/{tag_id}"
    operation_id = _metadata_operation_id(
        operation_id=request.operation_id,
        idempotency_key=idempotency_key,
    )
    attempt = await _begin_metadata_mutation(
        session,
        principal=principal,
        scope_key="workspace:metadata-tag-remove",
        operation_id=operation_id,
        http_method="DELETE",
        request_path=request_path,
        digest=_metadata_mutation_digest(
            action="tag.remove",
            request_path=request_path,
            node_id=node_id,
            expected_version=request.expected_version,
            target={"tag_id": str(tag_id)},
        ),
    )
    if attempt is not None and attempt.replay_body is not None:
        return NodeDetail.model_validate(attempt.replay_body)

    node = await _load_node(session, principal.workspace_id, node_id, for_update=True)
    _assert_version(node, request.expected_version)
    try:
        outcome = await _commands.remove_tag(
            _command_context(
                session,
                principal,
                operation_id=operation_id or uuid.uuid7(),
            ),
            node,
            tag_id=tag_id,
        )
    except CommandError as error:
        raise _command_http_exception(error) from error
    if not outcome.changed:
        return await _return_node_detail(session, principal, node.id, attempt=attempt)
    return await _project_and_return(
        session,
        principal,
        node.id,
        node.version,
        attempt=attempt,
    )
