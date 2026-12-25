import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
from sqlalchemy import func, or_, select, text

from pandary.api.conflicts import assert_expected_version
from pandary.api.patching import reject_explicit_nulls
from pandary.db.base import JsonObject
from pandary.db.models import (
    AuditEvent,
    ToolConnection,
    ToolDefinitionRevision,
    ToolPolicyGrant,
    ToolPolicyRevision,
)
from pandary.dependencies import (
    AdminCsrfPrincipal,
    AdminPrincipal,
    DatabaseSession,
    SettingsDependency,
)
from pandary.secret_vault import (
    SecretDecryptionError,
    credential_envelope_version,
    decrypt_connection_credentials,
    encrypt_connection_credentials,
)
from pandary.texts import phrase
from pandary.tools.external import (
    ToolConnectionConfig,
    ToolConnectionTestResult,
    test_tool_connection,
)
from pandary.tools.url_policy import UnsafeUrlError, validate_public_https_url

connections_router = APIRouter(prefix="/tool-connections", tags=["tool configuration"])
policies_router = APIRouter(prefix="/tool-policies", tags=["tool configuration"])

AdapterType = Literal[
    "book_catalogues", "google_books", "open_library", "jina_search_reader", "jina_search"
]
ExecutionMode = Literal["automatic", "explicit_request", "test_lab_only", "denied"]


class ToolRateLimitInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    requests_per_minute: int | None = Field(default=None, ge=1, le=100_000)
    concurrency_limit: int | None = Field(default=None, ge=1, le=1_000)


class ToolCachePolicyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    enabled: bool = False
    ttl_seconds: int | None = Field(default=None, ge=1, le=31_536_000)
    stale_if_error_seconds: int | None = Field(default=None, ge=1, le=31_536_000)
    retention_class: Literal["cache", "short", "catalogue", "preserved"] | None = None


class ToolConnectionOptionsInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    contact: str | None = Field(default=None, max_length=512)
    reader_endpoint: str | None = Field(default=None, max_length=2048)
    estimated_cost_per_call: Decimal | None = Field(default=None, ge=0)


class ToolConnectionCreate(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    adapter_type: AdapterType
    display_name: str = Field(min_length=1, max_length=160)
    endpoint: str | None = Field(default=None, max_length=2048)
    credentials: dict[str, Any] | None = None
    options: ToolConnectionOptionsInput = Field(default_factory=ToolConnectionOptionsInput)
    rate_limits: ToolRateLimitInput = Field(default_factory=ToolRateLimitInput)
    cache_policy: ToolCachePolicyInput = Field(default_factory=ToolCachePolicyInput)
    attribution_requirements: str | None = None
    privacy_notes: str | None = None

    @field_validator("display_name")
    @classmethod
    def validate_display_name_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Display name must not be blank")
        return value

    @model_validator(mode="after")
    def validate_adapter_identity(self) -> ToolConnectionCreate:
        _validate_tool_adapter_identity(
            self.adapter_type,
            self.credentials,
            self.options.model_dump(mode="json", exclude_none=True),
        )
        return self


class ToolConnectionPatch(BaseModel):
    expected_version: int | None = Field(default=None, ge=1)
    display_name: str | None = Field(default=None, min_length=1, max_length=160)
    endpoint: str | None = Field(default=None, max_length=2048)
    options: ToolConnectionOptionsInput | None = None
    rate_limits: ToolRateLimitInput | None = None
    cache_policy: ToolCachePolicyInput | None = None
    attribution_requirements: str | None = None
    privacy_notes: str | None = None

    @field_validator("display_name")
    @classmethod
    def validate_display_name_not_blank(cls, value: str | None) -> str | None:
        if value is not None and not value.strip():
            raise ValueError("Display name must not be blank")
        return value

    @model_validator(mode="after")
    def _no_null_for_required_columns(self) -> ToolConnectionPatch:
        reject_explicit_nulls(
            self,
            "display_name",
            "options",
            "rate_limits",
            "cache_policy",
        )
        return self


class ToolConnectionCredentialRotation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int | None = Field(default=None, ge=1)
    credentials: dict[str, Any] = Field(min_length=1)


class ToolConnectionView(BaseModel):
    id: uuid.UUID
    version: int
    adapter_type: str
    display_name: str
    endpoint: str | None
    credential_present: bool
    options: dict[str, object]
    rate_limits: dict[str, object]
    cache_policy: dict[str, object]
    attribution_requirements: str | None
    privacy_notes: str | None
    lifecycle_state: str
    health_state: str
    last_tested_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ConnectionTestView(BaseModel):
    success: bool
    detail: str
    latency_ms: int
    status_code: int | None


class ToolDefinitionView(BaseModel):
    id: uuid.UUID
    stable_name: str
    revision: int
    description: str
    input_schema: dict[str, object]
    privacy_class: str


class ToolPolicyGrantInput(BaseModel):
    tool_name: str = Field(min_length=1, max_length=160)
    tool_connection_id: uuid.UUID | None = None
    execution_mode: ExecutionMode = "denied"
    overrides: dict[str, object] = Field(default_factory=dict)


class ToolPrivacyRulesInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    allow_sensitive_queries: bool = False
    allow_automatic_book_fallback_queries: bool = False
    maximum_query_characters: int = Field(default=240, ge=32, le=500)


class ToolPolicyCreate(BaseModel):
    stable_key: str = Field(min_length=1, max_length=160)
    display_name: str = Field(min_length=1, max_length=240)
    maximum_calls: int = Field(default=5, ge=0, le=100)
    maximum_wall_time_ms: int = Field(default=30_000, ge=0, le=3_600_000)
    maximum_input_bytes: int = Field(default=64_000, ge=0, le=100_000_000)
    maximum_output_bytes: int = Field(default=512_000, ge=0, le=100_000_000)
    maximum_estimated_cost: Decimal | None = Field(default=None, ge=0)
    permitted_domains: list[str] = Field(default_factory=list, max_length=100)
    privacy_rules: ToolPrivacyRulesInput = Field(default_factory=ToolPrivacyRulesInput)
    grants: list[ToolPolicyGrantInput] = Field(default_factory=list, max_length=50)

    @field_validator("stable_key", "display_name")
    @classmethod
    def validate_identity_text_not_blank(cls, value: str) -> str:
        if not value.strip():
            raise ValueError("Value must not be blank")
        return value


class ToolPolicyGrantView(BaseModel):
    tool: ToolDefinitionView
    tool_connection_id: uuid.UUID | None
    execution_mode: str
    overrides: dict[str, object]


class ToolPolicyView(BaseModel):
    id: uuid.UUID
    stable_key: str
    revision: int
    display_name: str
    maximum_calls: int
    maximum_wall_time_ms: int
    maximum_input_bytes: int
    maximum_output_bytes: int
    maximum_estimated_cost: Decimal | None
    permitted_domains: list[object]
    privacy_rules: dict[str, object]
    lifecycle_state: str
    grants: list[ToolPolicyGrantView]
    activated_at: datetime | None
    retired_at: datetime | None
    created_at: datetime


class PolicyTestResult(BaseModel):
    valid: bool
    issues: list[str]


def _audit(
    session: DatabaseSession,
    *,
    principal: AdminCsrfPrincipal,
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


def _connection_view(connection: ToolConnection) -> ToolConnectionView:
    return ToolConnectionView(
        id=connection.id,
        version=connection.version,
        adapter_type=connection.adapter_type,
        display_name=connection.display_name,
        endpoint=connection.endpoint,
        credential_present=connection.credential_ciphertext is not None,
        options=connection.options,
        rate_limits=connection.rate_limits,
        cache_policy=connection.cache_policy,
        attribution_requirements=connection.attribution_requirements,
        privacy_notes=connection.privacy_notes,
        lifecycle_state=connection.lifecycle_state,
        health_state=connection.health_state,
        last_tested_at=connection.last_tested_at,
        created_at=connection.created_at,
        updated_at=connection.updated_at,
    )


def _definition_view(definition: ToolDefinitionRevision) -> ToolDefinitionView:
    return ToolDefinitionView(
        id=definition.id,
        stable_name=definition.stable_name,
        revision=definition.revision,
        description=definition.description,
        input_schema=definition.input_schema,
        privacy_class=definition.privacy_class,
    )


async def _load_connection(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> ToolConnection:
    query = select(ToolConnection).where(
        ToolConnection.id == connection_id,
        ToolConnection.workspace_id == workspace_id,
    )
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    connection = await session.scalar(query)
    if connection is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Tool connection not found"
        )
    return connection


async def _lock_policy_key(
    session: DatabaseSession, workspace_id: uuid.UUID, stable_key: str
) -> None:
    """Serialize revision numbering and activation for one policy key."""

    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 15))"),
        {"key": f"tool-policy:{workspace_id}:{stable_key}"},
    )


async def _load_policy(
    session: DatabaseSession, workspace_id: uuid.UUID, policy_id: uuid.UUID
) -> ToolPolicyRevision:
    policy = await session.scalar(
        select(ToolPolicyRevision).where(
            ToolPolicyRevision.id == policy_id,
            ToolPolicyRevision.workspace_id == workspace_id,
        )
    )
    if policy is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Tool policy not found")
    return policy


def _connection_credentials(
    connection: ToolConnection,
    *,
    settings: SettingsDependency,
) -> dict[str, Any]:
    if connection.credential_ciphertext is None:
        return {}
    try:
        return decrypt_connection_credentials(
            connection.credential_ciphertext,
            settings=settings,
            workspace_id=connection.workspace_id,
            record_id=connection.id,
            record_type="tool_connection",
            envelope_version=credential_envelope_version(connection),
            key_id=connection.credential_key_id,
        )
    except SecretDecryptionError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Stored tool credentials cannot be decrypted with the active key",
        ) from error


def _connection_config(
    connection: ToolConnection, *, settings: SettingsDependency
) -> ToolConnectionConfig:
    return ToolConnectionConfig(
        adapter_type=connection.adapter_type,
        endpoint=connection.endpoint,
        credentials=_connection_credentials(connection, settings=settings),
        options=connection.options,
    )


async def _policy_view(session: DatabaseSession, policy: ToolPolicyRevision) -> ToolPolicyView:
    await session.refresh(policy)
    rows = (
        await session.execute(
            select(ToolPolicyGrant, ToolDefinitionRevision)
            .join(
                ToolDefinitionRevision,
                ToolDefinitionRevision.id == ToolPolicyGrant.tool_definition_revision_id,
            )
            .where(ToolPolicyGrant.policy_revision_id == policy.id)
            .where(
                ToolPolicyGrant.workspace_id == policy.workspace_id,
            )
            .order_by(ToolDefinitionRevision.stable_name)
        )
    ).all()
    return ToolPolicyView(
        id=policy.id,
        stable_key=policy.stable_key,
        revision=policy.revision,
        display_name=policy.display_name,
        maximum_calls=policy.maximum_calls,
        maximum_wall_time_ms=policy.maximum_wall_time_ms,
        maximum_input_bytes=policy.maximum_input_bytes,
        maximum_output_bytes=policy.maximum_output_bytes,
        maximum_estimated_cost=policy.maximum_estimated_cost,
        permitted_domains=policy.permitted_domains,
        privacy_rules=policy.privacy_rules,
        lifecycle_state=policy.lifecycle_state,
        grants=[
            ToolPolicyGrantView(
                tool=_definition_view(definition),
                tool_connection_id=grant.tool_connection_id,
                execution_mode=grant.execution_mode,
                overrides=grant.overrides,
            )
            for grant, definition in rows
        ],
        activated_at=policy.activated_at,
        retired_at=policy.retired_at,
        created_at=policy.created_at,
    )


def _test_view(result: ToolConnectionTestResult) -> ConnectionTestView:
    return ConnectionTestView(
        success=result.success,
        detail=result.detail,
        latency_ms=result.latency_ms,
        status_code=result.status_code,
    )


def _service_endpoint(
    value: str,
    *,
    allowed_roots: frozenset[str],
) -> str:
    validated = validate_public_https_url(value)
    if not any(
        validated.hostname == root or validated.hostname.endswith("." + root)
        for root in allowed_roots
    ):
        raise UnsafeUrlError("Endpoint hostname is not valid for this adapter.")
    return validated.url.rstrip("/")


def _validate_tool_adapter_identity(
    adapter_type: str,
    credentials: dict[str, Any] | None,
    options: dict[str, object],
) -> None:
    credentials = credentials or {}
    api_key = credentials.get("api_key") or credentials.get("google_books_api_key")
    contact = options.get("contact")
    has_key = isinstance(api_key, str) and bool(api_key.strip())
    has_contact = isinstance(contact, str) and bool(contact.strip())
    if adapter_type == "google_books" and not has_key:
        raise ValueError("Google Books requires an API key")
    if adapter_type == "open_library" and not has_contact:
        raise ValueError("Open Library requires a contact identity")
    if adapter_type == "book_catalogues" and not (has_key or has_contact):
        raise ValueError("Combined book catalogues require an API key or contact identity")
    if adapter_type in {"jina_search_reader", "jina_search"} and not has_key:
        raise ValueError("Jina Search requires an API key")


def _validated_tool_transport(
    *,
    adapter_type: str,
    endpoint: str | None,
    options: JsonObject,
) -> tuple[str | None, JsonObject]:
    normalized_options: JsonObject = dict(options)
    if adapter_type == "book_catalogues" and endpoint is not None:
        raise UnsafeUrlError("Combined book catalogues use their individual standard endpoints.")
    if endpoint is not None:
        roots = {
            "google_books": frozenset({"www.googleapis.com"}),
            "open_library": frozenset({"openlibrary.org"}),
            "jina_search_reader": frozenset({"s.jina.ai"}),
            "jina_search": frozenset({"s.jina.ai"}),
        }.get(adapter_type)
        if roots is None:
            raise UnsafeUrlError("A custom endpoint is not supported for this adapter.")
        endpoint = _service_endpoint(endpoint, allowed_roots=roots)
    reader_endpoint = normalized_options.get("reader_endpoint")
    if reader_endpoint is not None:
        if adapter_type != "jina_search_reader" or not isinstance(reader_endpoint, str):
            raise UnsafeUrlError("Reader endpoint is only valid for Jina Search & Reader.")
        normalized_options["reader_endpoint"] = _service_endpoint(
            reader_endpoint,
            allowed_roots=frozenset({"r.jina.ai"}),
        )
    return endpoint, normalized_options


def _validated_connection_transport(request: ToolConnectionCreate) -> tuple[str | None, JsonObject]:
    return _validated_tool_transport(
        adapter_type=request.adapter_type,
        endpoint=request.endpoint,
        options=request.options.model_dump(mode="json", exclude_none=True),
    )


def _replacement_tool_credentials(
    connection: ToolConnection,
    credentials: dict[str, Any],
) -> dict[str, Any]:
    if connection.adapter_type in {
        "google_books",
        "book_catalogues",
        "jina_search_reader",
        "jina_search",
    }:
        api_key = credentials.get("api_key") or credentials.get("google_books_api_key")
        if not isinstance(api_key, str) or not api_key.strip():
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Replacement credentials must contain a non-empty API key",
            )
    elif not any(isinstance(value, str) and value.strip() for value in credentials.values()):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Replacement credentials must contain a non-empty secret",
        )
    return credentials


def _bounded_replacement_tool_view(result: ToolConnectionTestResult) -> ConnectionTestView:
    status_code = result.status_code if result.status_code is not None else None
    if status_code is not None and not 100 <= status_code <= 599:
        status_code = None
    return ConnectionTestView(
        success=result.success,
        detail=(
            "Replacement credentials were validated."
            if result.success
            else "Replacement credentials could not be validated."
        ),
        latency_ms=min(max(result.latency_ms, 0), 600_000),
        status_code=status_code,
    )


def _normalized_policy_domains(values: list[str]) -> list[str]:
    domains: list[str] = []
    for value in values:
        candidate = value.strip().casefold().rstrip(".")
        if not candidate or any(character in candidate for character in "/:@?#"):
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid permitted domain: {value!r}",
            )
        try:
            hostname = validate_public_https_url(f"https://{candidate}/").hostname
        except UnsafeUrlError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Invalid permitted domain: {value!r}",
            ) from error
        if hostname not in domains:
            domains.append(hostname)
    return domains


@connections_router.get("", response_model=list[ToolConnectionView])
async def list_tool_connections(
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> list[ToolConnectionView]:
    connections = (
        await session.scalars(
            select(ToolConnection)
            .where(ToolConnection.workspace_id == principal.workspace_id)
            .order_by(ToolConnection.display_name)
        )
    ).all()
    return [_connection_view(connection) for connection in connections]


@connections_router.post("", response_model=ToolConnectionView, status_code=status.HTTP_201_CREATED)
async def create_tool_connection(
    request: ToolConnectionCreate,
    principal: AdminCsrfPrincipal,
    settings: SettingsDependency,
    session: DatabaseSession,
) -> ToolConnectionView:
    try:
        endpoint, options = _validated_connection_transport(request)
    except UnsafeUrlError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)
        ) from error
    connection = ToolConnection(
        id=request.id,
        workspace_id=principal.workspace_id,
        adapter_type=request.adapter_type,
        display_name=request.display_name.strip(),
        endpoint=endpoint,
        options=options,
        rate_limits=request.rate_limits.model_dump(exclude_none=True),
        cache_policy=request.cache_policy.model_dump(exclude_none=True),
        attribution_requirements=request.attribution_requirements,
        privacy_notes=request.privacy_notes,
        lifecycle_state="draft",
        health_state="unknown",
    )
    if request.credentials is not None:
        ciphertext, key_id, envelope_version = encrypt_connection_credentials(
            request.credentials,
            settings=settings,
            workspace_id=principal.workspace_id,
            record_id=connection.id,
            record_type="tool_connection",
        )
        connection.credential_ciphertext = ciphertext
        connection.credential_key_id = key_id
        connection.credential_envelope_version = envelope_version
        connection.credential_key_version = envelope_version
    session.add(connection)
    _audit(
        session,
        principal=principal,
        action="tool_connection.created",
        subject_type="tool_connection",
        subject_id=connection.id,
        detail={"adapter_type": connection.adapter_type},
    )
    await session.commit()
    await session.refresh(connection)
    return _connection_view(connection)


@connections_router.patch("/{connection_id}", response_model=ToolConnectionView)
async def update_tool_connection(
    connection_id: uuid.UUID,
    request: ToolConnectionPatch,
    principal: AdminCsrfPrincipal,
    settings: SettingsDependency,
    session: DatabaseSession,
) -> ToolConnectionView:
    connection = await _load_connection(
        session,
        principal.workspace_id,
        connection_id,
        for_update=True,
    )
    if request.expected_version is not None:
        assert_expected_version(
            current_version=connection.version,
            expected_version=request.expected_version,
        )
    changed_fields = request.model_fields_set - {"expected_version"}
    if not changed_fields:
        return _connection_view(connection)
    if connection.lifecycle_state == "retired":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Retired tool connections are immutable; restore the connection first",
        )
    if connection.lifecycle_state == "active":
        if changed_fields == {"display_name"} and request.display_name is not None:
            connection.display_name = request.display_name.strip()
            connection.version += 1
            _audit(
                session,
                principal=principal,
                action="tool_connection.updated",
                subject_type="tool_connection",
                subject_id=connection.id,
                detail={"changed_fields": ["display_name"], "version": connection.version},
            )
            await session.commit()
            await session.refresh(connection)
            return _connection_view(connection)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Active tool connections can only be renamed; add a new connection "
                "and retire the old one to change any other setting"
            ),
        )
    settings_changed = changed_fields - {"display_name"}
    endpoint = request.endpoint if "endpoint" in changed_fields else connection.endpoint
    options: JsonObject = (
        request.options.model_dump(mode="json", exclude_none=True)
        if request.options is not None
        else dict(connection.options)
    )
    normalized_endpoint = connection.endpoint
    normalized_options: JsonObject = dict(connection.options)
    if "endpoint" in changed_fields or "options" in changed_fields:
        try:
            normalized_endpoint, normalized_options = _validated_tool_transport(
                adapter_type=connection.adapter_type,
                endpoint=endpoint,
                options=options,
            )
        except UnsafeUrlError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)
            ) from error
    if "options" in changed_fields:
        try:
            _validate_tool_adapter_identity(
                connection.adapter_type,
                _connection_credentials(connection, settings=settings),
                normalized_options,
            )
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)
            ) from error
    if "display_name" in changed_fields and request.display_name is not None:
        connection.display_name = request.display_name.strip()
    if "endpoint" in changed_fields:
        connection.endpoint = normalized_endpoint
    if "options" in changed_fields:
        connection.options = normalized_options
    if "rate_limits" in changed_fields and request.rate_limits is not None:
        connection.rate_limits = request.rate_limits.model_dump(exclude_none=True)
    if "cache_policy" in changed_fields and request.cache_policy is not None:
        connection.cache_policy = request.cache_policy.model_dump(exclude_none=True)
    if "attribution_requirements" in changed_fields:
        connection.attribution_requirements = request.attribution_requirements
    if "privacy_notes" in changed_fields:
        connection.privacy_notes = request.privacy_notes
    if settings_changed:
        connection.lifecycle_state = "draft"
        connection.health_state = "unknown"
        connection.last_tested_at = None
    connection.version += 1
    _audit(
        session,
        principal=principal,
        action="tool_connection.updated",
        subject_type="tool_connection",
        subject_id=connection.id,
        detail={"changed_fields": sorted(changed_fields), "version": connection.version},
    )
    await session.commit()
    await session.refresh(connection)
    return _connection_view(connection)


@connections_router.post("/{connection_id}/rotate-credentials", response_model=ConnectionTestView)
async def rotate_tool_connection_credentials(
    connection_id: uuid.UUID,
    request_body: ToolConnectionCredentialRotation,
    request: Request,
    principal: AdminCsrfPrincipal,
    settings: SettingsDependency,
    session: DatabaseSession,
) -> ConnectionTestView:
    connection = await _load_connection(session, principal.workspace_id, connection_id)
    if request_body.expected_version is not None:
        assert_expected_version(
            current_version=connection.version,
            expected_version=request_body.expected_version,
        )
    if connection.lifecycle_state == "retired":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Connection is retired")
    replacement_credentials = _replacement_tool_credentials(connection, request_body.credentials)
    result = await test_tool_connection(
        request.app.state.external_http,
        ToolConnectionConfig(
            adapter_type=connection.adapter_type,
            endpoint=connection.endpoint,
            credentials=replacement_credentials,
            options=connection.options,
        ),
    )
    bounded_result = _bounded_replacement_tool_view(result)
    if not result.success:
        return bounded_result
    connection = await _load_connection(
        session,
        principal.workspace_id,
        connection_id,
        for_update=True,
    )
    if request_body.expected_version is not None:
        assert_expected_version(
            current_version=connection.version,
            expected_version=request_body.expected_version,
        )
    if connection.lifecycle_state == "retired":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Connection is retired")
    ciphertext, key_id, envelope_version = encrypt_connection_credentials(
        replacement_credentials,
        settings=settings,
        workspace_id=principal.workspace_id,
        record_id=connection.id,
        record_type="tool_connection",
    )
    connection.credential_ciphertext = ciphertext
    connection.credential_key_id = key_id
    connection.credential_envelope_version = envelope_version
    connection.credential_key_version = envelope_version
    connection.last_tested_at = datetime.now(UTC)
    connection.health_state = "healthy"
    connection.version += 1
    _audit(
        session,
        principal=principal,
        action="tool_connection.credentials_rotated",
        subject_type="tool_connection",
        subject_id=connection.id,
        detail={
            "status_code": bounded_result.status_code,
            "latency_ms": bounded_result.latency_ms,
            "adapter_type": connection.adapter_type,
            "version": connection.version,
        },
    )
    await session.commit()
    return bounded_result


@connections_router.post("/{connection_id}/retire", response_model=ToolConnectionView)
async def retire_tool_connection(
    connection_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ToolConnectionView:
    connection = await _load_connection(
        session,
        principal.workspace_id,
        connection_id,
        for_update=True,
    )
    if connection.lifecycle_state == "retired":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Connection is already retired"
        )
    policies = (
        await session.execute(
            select(
                ToolPolicyRevision.id,
                ToolPolicyRevision.stable_key,
                ToolPolicyRevision.revision,
                ToolPolicyRevision.display_name,
            )
            .join(
                ToolPolicyGrant,
                ToolPolicyGrant.policy_revision_id == ToolPolicyRevision.id,
            )
            .where(
                ToolPolicyRevision.workspace_id == principal.workspace_id,
                ToolPolicyGrant.workspace_id == principal.workspace_id,
                ToolPolicyRevision.lifecycle_state == "active",
                ToolPolicyGrant.tool_connection_id == connection.id,
            )
            .distinct()
            .order_by(ToolPolicyRevision.stable_key, ToolPolicyRevision.revision)
        )
    ).all()
    if policies:
        names = ", ".join(
            f"{policy.display_name} ({policy.stable_key} revision {policy.revision})"
            for policy in policies
        )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "tool_connection_in_use",
                "message": (
                    f"This tool connection is granted by active tool policies: {names}; "
                    "retire or change those policies before retiring the connection"
                ),
                "policies": [
                    {
                        "id": str(policy.id),
                        "stable_key": policy.stable_key,
                        "revision": policy.revision,
                        "display_name": policy.display_name,
                    }
                    for policy in policies
                ],
            },
        )
    connection.lifecycle_state = "retired"
    connection.version += 1
    _audit(
        session,
        principal=principal,
        action="tool_connection.retired",
        subject_type="tool_connection",
        subject_id=connection.id,
        detail={"version": connection.version},
    )
    await session.commit()
    await session.refresh(connection)
    return _connection_view(connection)


@connections_router.post("/{connection_id}/restore", response_model=ToolConnectionView)
async def restore_tool_connection(
    connection_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ToolConnectionView:
    connection = await _load_connection(
        session,
        principal.workspace_id,
        connection_id,
        for_update=True,
    )
    if connection.lifecycle_state != "retired":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT, detail="Connection is not retired"
        )
    connection.lifecycle_state = "draft"
    connection.health_state = "unknown"
    connection.last_tested_at = None
    connection.version += 1
    _audit(
        session,
        principal=principal,
        action="tool_connection.restored",
        subject_type="tool_connection",
        subject_id=connection.id,
        detail={"version": connection.version},
    )
    await session.commit()
    await session.refresh(connection)
    return _connection_view(connection)


@connections_router.post("/{connection_id}/test", response_model=ConnectionTestView)
async def test_configured_tool_connection(
    connection_id: uuid.UUID,
    request: Request,
    principal: AdminCsrfPrincipal,
    settings: SettingsDependency,
    session: DatabaseSession,
) -> ConnectionTestView:
    connection = await _load_connection(session, principal.workspace_id, connection_id)
    if connection.lifecycle_state == "retired":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Connection is retired")
    tested_version = connection.version
    result = await test_tool_connection(
        request.app.state.external_http,
        _connection_config(connection, settings=settings),
    )
    # The answer is about the settings that were tested, not about newer ones.
    connection = await _load_connection(
        session, principal.workspace_id, connection_id, for_update=True
    )
    assert_expected_version(
        current_version=connection.version,
        expected_version=tested_version,
    )
    connection.last_tested_at = datetime.now(UTC)
    connection.health_state = "healthy" if result.success else "unhealthy"
    if result.success and connection.lifecycle_state == "draft":
        connection.lifecycle_state = "tested"
    connection.version += 1
    _audit(
        session,
        principal=principal,
        action="tool_connection.tested",
        subject_type="tool_connection",
        subject_id=connection.id,
        detail={
            "success": result.success,
            "status_code": result.status_code,
            "version": connection.version,
        },
    )
    await session.commit()
    return _test_view(result)


@connections_router.post("/{connection_id}/activate", response_model=ToolConnectionView)
async def activate_tool_connection(
    connection_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ToolConnectionView:
    connection = await _load_connection(
        session, principal.workspace_id, connection_id, for_update=True
    )
    if connection.lifecycle_state != "tested":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Test the connection successfully before activation",
        )
    connection.lifecycle_state = "active"
    connection.version += 1
    _audit(
        session,
        principal=principal,
        action="tool_connection.activated",
        subject_type="tool_connection",
        subject_id=connection.id,
        detail={"version": connection.version},
    )
    await session.commit()
    await session.refresh(connection)
    return _connection_view(connection)


@policies_router.get("", response_model=list[ToolPolicyView])
async def list_tool_policies(
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> list[ToolPolicyView]:
    policies = (
        await session.scalars(
            select(ToolPolicyRevision)
            .where(ToolPolicyRevision.workspace_id == principal.workspace_id)
            .order_by(ToolPolicyRevision.stable_key, ToolPolicyRevision.revision.desc())
        )
    ).all()
    return [await _policy_view(session, policy) for policy in policies]


@policies_router.post("", response_model=ToolPolicyView, status_code=status.HTTP_201_CREATED)
async def create_tool_policy(
    request: ToolPolicyCreate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ToolPolicyView:
    normalized_key = request.stable_key.strip().casefold()
    if len({grant.tool_name for grant in request.grants}) != len(request.grants):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A tool may appear only once in a policy revision",
        )
    await _lock_policy_key(session, principal.workspace_id, normalized_key)
    latest = await session.scalar(
        select(func.coalesce(func.max(ToolPolicyRevision.revision), 0)).where(
            ToolPolicyRevision.workspace_id == principal.workspace_id,
            ToolPolicyRevision.stable_key == normalized_key,
        )
    )
    policy = ToolPolicyRevision(
        id=uuid.uuid7(),
        workspace_id=principal.workspace_id,
        stable_key=normalized_key,
        revision=(latest or 0) + 1,
        display_name=request.display_name.strip(),
        maximum_calls=request.maximum_calls,
        maximum_wall_time_ms=request.maximum_wall_time_ms,
        maximum_input_bytes=request.maximum_input_bytes,
        maximum_output_bytes=request.maximum_output_bytes,
        maximum_estimated_cost=request.maximum_estimated_cost,
        permitted_domains=_normalized_policy_domains(request.permitted_domains),
        privacy_rules=request.privacy_rules.model_dump(),
        lifecycle_state="draft",
    )
    session.add(policy)
    await session.flush()
    for grant_input in request.grants:
        definition = await session.scalar(
            select(ToolDefinitionRevision)
            .where(
                ToolDefinitionRevision.stable_name == grant_input.tool_name,
                ToolDefinitionRevision.activated_at.is_not(None),
                ToolDefinitionRevision.retired_at.is_(None),
            )
            .order_by(ToolDefinitionRevision.revision.desc())
            .limit(1)
        )
        if definition is None:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail=f"Unknown active tool: {grant_input.tool_name}",
            )
        if grant_input.tool_connection_id is not None:
            await _load_connection(session, principal.workspace_id, grant_input.tool_connection_id)
        session.add(
            ToolPolicyGrant(
                workspace_id=principal.workspace_id,
                policy_revision_id=policy.id,
                tool_definition_revision_id=definition.id,
                tool_connection_id=grant_input.tool_connection_id,
                execution_mode=grant_input.execution_mode,
                overrides=grant_input.overrides,
            )
        )
    _audit(
        session,
        principal=principal,
        action="tool_policy.created",
        subject_type="tool_policy",
        subject_id=policy.id,
        detail={"stable_key": normalized_key, "revision": policy.revision},
    )
    await session.commit()
    return await _policy_view(session, policy)


@policies_router.post("/{policy_id}/test", response_model=PolicyTestResult)
async def test_tool_policy(
    policy_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    settings: SettingsDependency,
    session: DatabaseSession,
) -> PolicyTestResult:
    policy = await _load_policy(session, principal.workspace_id, policy_id)
    if policy.lifecycle_state == "retired":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Policy is retired")
    rows = (
        await session.execute(
            select(ToolPolicyGrant, ToolDefinitionRevision, ToolConnection)
            .join(
                ToolDefinitionRevision,
                ToolDefinitionRevision.id == ToolPolicyGrant.tool_definition_revision_id,
            )
            .outerjoin(ToolConnection, ToolConnection.id == ToolPolicyGrant.tool_connection_id)
            .where(
                ToolPolicyGrant.workspace_id == principal.workspace_id,
                or_(
                    ToolConnection.id.is_(None),
                    ToolConnection.workspace_id == principal.workspace_id,
                ),
                ToolPolicyGrant.policy_revision_id == policy.id,
            )
        )
    ).all()
    issues: list[str] = []
    if policy.maximum_calls <= 0:
        issues.append("maximum_calls must permit at least one call")
    if (
        policy.maximum_wall_time_ms <= 0
        or policy.maximum_input_bytes <= 0
        or policy.maximum_output_bytes <= 0
    ):
        issues.append("wall-time, input, and output budgets must be positive")
    allowed_adapters = {
        "books.lookup": {"book_catalogues", "google_books", "open_library"},
        "web.search": {"jina_search_reader", "jina_search"},
        "web.read": {"jina_search_reader"},
    }
    for grant, definition, connection in rows:
        if grant.execution_mode != "denied" and connection is None:
            if definition.stable_name in {"web.search", "web.read"}:
                issues.append(f"{definition.stable_name} requires an external connection")
            elif definition.stable_name == "books.lookup" and not (
                settings.google_books_api_key is not None or settings.open_library_contact
            ):
                issues.append(
                    "Application-default books.lookup requires a configured Google Books key "
                    "or Open Library contact"
                )
        if (
            grant.execution_mode != "denied"
            and connection is not None
            and (connection.lifecycle_state != "active" or connection.health_state != "healthy")
        ):
            issues.append(f"Tool connection {connection.display_name!r} is not active and healthy")
        if (
            grant.execution_mode != "denied"
            and connection is not None
            and connection.adapter_type not in allowed_adapters.get(definition.stable_name, set())
        ):
            issues.append(
                f"Tool connection {connection.display_name!r} is incompatible with "
                f"{definition.stable_name}"
            )
        if (
            grant.execution_mode == "automatic"
            and definition.privacy_class == "sensitive_query"
            and policy.privacy_rules.get("allow_sensitive_queries") is not True
            and not (
                definition.stable_name == "web.search"
                and policy.privacy_rules.get("allow_automatic_book_fallback_queries") is True
            )
        ):
            issues.append(
                f"Automatic {definition.stable_name} requires an explicit privacy allowance"
            )
        if (
            grant.execution_mode != "denied"
            and policy.maximum_estimated_cost is not None
            and connection is not None
            and connection.adapter_type.startswith("jina")
            and connection.options.get("estimated_cost_per_call") is None
        ):
            issues.append(
                f"Tool connection {connection.display_name!r} needs estimated_cost_per_call "
                "for this cost-capped policy"
            )
    if not issues and policy.lifecycle_state == "draft":
        policy.lifecycle_state = "tested"
    _audit(
        session,
        principal=principal,
        action="tool_policy.tested",
        subject_type="tool_policy",
        subject_id=policy.id,
        detail={"valid": not issues},
    )
    await session.commit()
    return PolicyTestResult(valid=not issues, issues=issues)


@policies_router.post("/{policy_id}/activate", response_model=ToolPolicyView)
async def activate_tool_policy(
    policy_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ToolPolicyView:
    policy = await _load_policy(session, principal.workspace_id, policy_id)
    # Two activations of one key must not both leave a revision active.
    await _lock_policy_key(session, principal.workspace_id, policy.stable_key)
    await session.refresh(policy)
    if policy.lifecycle_state != "tested":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Test the policy successfully before activation",
        )
    # Retiring a connection takes the same row lock and then looks for active policies.
    connections = (
        await session.scalars(
            select(ToolConnection)
            .join(ToolPolicyGrant, ToolPolicyGrant.tool_connection_id == ToolConnection.id)
            .where(
                ToolPolicyGrant.policy_revision_id == policy.id,
                ToolPolicyGrant.workspace_id == principal.workspace_id,
                ToolPolicyGrant.execution_mode != "denied",
                ToolConnection.workspace_id == principal.workspace_id,
            )
            .order_by(ToolConnection.id)
            .with_for_update(of=ToolConnection)
            .execution_options(populate_existing=True)
        )
    ).all()
    unusable = sorted(
        {value.display_name for value in connections if value.lifecycle_state != "active"}
    )
    if unusable:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=phrase(
                "Activate {tools} first, then test the policy again", tools=", ".join(unusable)
            ),
        )
    previous = (
        await session.scalars(
            select(ToolPolicyRevision).where(
                ToolPolicyRevision.workspace_id == principal.workspace_id,
                ToolPolicyRevision.stable_key == policy.stable_key,
                ToolPolicyRevision.lifecycle_state == "active",
                ToolPolicyRevision.id != policy.id,
            )
        )
    ).all()
    now = datetime.now(UTC)
    for old_policy in previous:
        old_policy.lifecycle_state = "retired"
        old_policy.retired_at = now
    policy.lifecycle_state = "active"
    policy.activated_at = now
    _audit(
        session,
        principal=principal,
        action="tool_policy.activated",
        subject_type="tool_policy",
        subject_id=policy.id,
        detail={"revision": policy.revision},
    )
    await session.commit()
    return await _policy_view(session, policy)
