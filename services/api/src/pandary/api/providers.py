import uuid
from datetime import UTC, datetime
from decimal import Decimal
from typing import Any, Literal
from urllib.parse import urlsplit

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field, ValidationError, model_validator
from sqlalchemy import select

from pandary.ai.budgets import (
    ProviderBudgetPolicy,
    ProviderGuardrailError,
    ProviderRateLimitExceeded,
    finalize_provider_invocation,
    mark_provider_invocation_sent,
    normalized_budget_policy,
    normalized_endpoint_rate_limits,
    provider_budget_summary,
    provider_capacity_slot,
    reserve_provider_invocation,
)
from pandary.ai.capabilities import (
    CAPABILITY_CATALOGUE,
    InvalidCapability,
    effective_capability,
    validate_capability,
)
from pandary.ai.invoke import endpoint_generation_request_parameters
from pandary.ai.media_policy import (
    MEDIA_POLICY_PARAMETER,
    connection_compatibility_profile,
    image_policy_descriptor,
    media_policy_control_aliases,
)
from pandary.ai.model_presets import MODEL_PRESETS
from pandary.ai.provider_probe import (
    DiscoveredProviderModel,
    ModelDiscoveryResult,
    ProbeConfigurationError,
    ProbeResult,
    ProviderProbeConfig,
    discover_provider_models,
    probe_connection,
    probe_model_endpoint,
)
from pandary.api.conflicts import assert_expected_version
from pandary.api.patching import reject_explicit_nulls
from pandary.db.models import (
    AuditEvent,
    CapabilityDeclaration,
    EmbeddingModelRevision,
    EmbeddingProjectionBuild,
    ModelEndpoint,
    ModelRoleRevision,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingStageRevision,
    ProviderConnection,
    TranscriptionSetting,
    Workspace,
)
from pandary.dependencies import (
    AdminCsrfPrincipal,
    AdminPrincipal,
    DatabaseSession,
    SettingsDependency,
)
from pandary.search.embeddings import lock_embedding_projection
from pandary.secret_vault import (
    SecretDecryptionError,
    credential_envelope_version,
    decrypt_connection_credentials,
    encrypt_connection_credentials,
)
from pandary.tools.url_policy import UnsafeUrlError, validate_public_https_url

providers_router = APIRouter(prefix="/providers", tags=["model providers"])
models_router = APIRouter(prefix="/models", tags=["model providers"])
capabilities_router = APIRouter(prefix="/capabilities", tags=["model providers"])

ProviderType = Literal[
    "openai",
    "anthropic",
    "vertex",
    "openrouter",
    "opencode_go",
    "lm_studio",
    "llama_cpp",
    "openai_compatible",
]
AuthStrategy = Literal["api_key", "bearer_token", "service_account", "none"]
ApiDialect = Literal[
    "openai_responses",
    "openai_chat",
    "anthropic_messages",
    "vertex_generate_content",
    "openai_embeddings",
    "vertex_predict",
    "vertex_embed_content",
]


class CapabilitySpecView(BaseModel):
    key: str
    display_name: str
    category: str
    value_type: str
    description: str


class CapabilityInput(BaseModel):
    key: str = Field(min_length=1, max_length=160)
    value: Any
    administrator_override: bool = False


class CapabilityUpdate(BaseModel):
    expected_version: int = Field(ge=1)
    value: Any
    administrator_override: bool = False


class CapabilityView(BaseModel):
    id: uuid.UUID
    key: str
    declared_value: Any
    observed_value: Any
    effective_value: Any
    administrator_override: bool
    test_status: str
    last_verified_at: datetime | None
    test_detail: dict[str, object]


class ProviderCreate(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    provider_type: ProviderType
    display_name: str = Field(min_length=1, max_length=160)
    base_url: str | None = Field(default=None, max_length=2048)
    project: str | None = Field(default=None, max_length=320)
    location: str | None = Field(default=None, max_length=160)
    auth_strategy: AuthStrategy
    credentials: dict[str, Any] | None = None
    transport_settings: dict[str, object] = Field(default_factory=dict)
    budget_policy: ProviderBudgetPolicy = Field(default_factory=ProviderBudgetPolicy)
    privacy_notes: str | None = None
    timeout_seconds: int = Field(default=60, ge=1, le=600)
    concurrency_limit: int = Field(default=1, ge=1, le=100)


class ProviderPatch(BaseModel):
    expected_version: int = Field(ge=1)
    display_name: str | None = Field(default=None, min_length=1, max_length=160)
    base_url: str | None = Field(default=None, max_length=2048)
    project: str | None = Field(default=None, max_length=320)
    location: str | None = Field(default=None, max_length=160)
    auth_strategy: AuthStrategy | None = None
    credentials: dict[str, Any] | None = None
    transport_settings: dict[str, object] | None = None
    privacy_notes: str | None = None
    timeout_seconds: int | None = Field(default=None, ge=1, le=600)
    concurrency_limit: int | None = Field(default=None, ge=1, le=100)

    @model_validator(mode="after")
    def _no_null_for_required_columns(self) -> ProviderPatch:
        reject_explicit_nulls(
            self,
            "auth_strategy",
            "concurrency_limit",
            "display_name",
            "timeout_seconds",
            "transport_settings",
        )
        return self


class ProviderCredentialRotation(BaseModel):
    """A write-only credential replacement for an otherwise fixed provider."""

    expected_version: int = Field(ge=1)
    credentials: dict[str, Any] = Field(min_length=1)


class ProviderView(BaseModel):
    id: uuid.UUID
    version: int
    provider_type: str
    display_name: str
    base_url: str | None
    project: str | None
    location: str | None
    auth_strategy: str
    credential_present: bool
    transport_settings: dict[str, object]
    budget_policy: ProviderBudgetPolicy
    privacy_notes: str | None
    timeout_seconds: int
    concurrency_limit: int
    lifecycle_state: str
    health_state: str
    last_tested_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ProviderBudgetUpdate(BaseModel):
    expected_version: int = Field(ge=1)
    policy: ProviderBudgetPolicy


class ProviderBudgetDenialView(BaseModel):
    id: uuid.UUID
    purpose: str
    failure_code: str | None
    failure_detail: str | None
    reserved_at: datetime


class ProviderBudgetUsageView(BaseModel):
    requests_last_minute: int
    tokens_last_minute: int
    spent_today_usd: Decimal
    spent_month_usd: Decimal
    remaining_today_usd: Decimal | None
    remaining_month_usd: Decimal | None
    active_reservations: int
    denied_today: int
    daily_resets_at: datetime
    monthly_resets_at: datetime
    recent_denials: list[ProviderBudgetDenialView]


class ProviderBudgetView(BaseModel):
    provider_id: uuid.UUID
    version: int
    policy: ProviderBudgetPolicy
    usage: ProviderBudgetUsageView


class ModelEndpointCreate(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    connection_id: uuid.UUID
    provider_model_id: str = Field(min_length=1, max_length=500)
    display_alias: str = Field(min_length=1, max_length=160)
    revision: int = Field(default=1, ge=1)
    api_dialect: ApiDialect
    context_limit: int | None = Field(default=None, ge=1)
    output_limit: int | None = Field(default=None, ge=1)
    pricing: dict[str, object] = Field(default_factory=dict)
    rate_limits: dict[str, object] = Field(default_factory=dict)
    reasoning_mapping: dict[str, object] = Field(default_factory=dict)
    default_parameters: dict[str, object] = Field(default_factory=dict)
    capabilities: list[CapabilityInput] = Field(default_factory=list)


class ImagePolicyDescriptorView(BaseModel):
    allowed_intents: list[Literal["native", "low", "balanced", "high"]]
    default_intent: Literal["native", "low", "balanced", "high"]
    current_intent: Literal["native", "low", "balanced", "high"]
    scope: Literal["global", "per_part", "provider_native"]
    surface: Literal["request", "runtime", "native"]
    explanation: str


class ModelEndpointView(BaseModel):
    id: uuid.UUID
    version: int
    connection_id: uuid.UUID
    provider_model_id: str
    display_alias: str
    revision: int
    api_dialect: str
    lifecycle_state: str
    context_limit: int | None
    output_limit: int | None
    pricing: dict[str, object]
    rate_limits: dict[str, object]
    reasoning_mapping: dict[str, object]
    default_parameters: dict[str, object]
    image_policy: ImagePolicyDescriptorView
    capabilities: list[CapabilityView]
    activated_at: datetime | None
    retired_at: datetime | None
    created_at: datetime
    updated_at: datetime


class ProbeView(BaseModel):
    success: bool
    detail: str
    latency_ms: int
    status_code: int | None
    observed_capabilities: dict[str, object]
    diagnostics: dict[str, object]


class DiscoveredModelView(BaseModel):
    provider_model_id: str
    display_name: str
    suggested_api_dialect: str | None
    owned_by: str | None
    lifecycle_state: str | None
    metadata: dict[str, object]
    image_policy: ImagePolicyDescriptorView


class ModelDiscoveryView(BaseModel):
    success: bool
    detail: str
    latency_ms: int
    status_code: int | None
    models: list[DiscoveredModelView]
    truncated: bool
    diagnostics: dict[str, object]


class ModelPresetView(BaseModel):
    key: str
    display_name: str
    provider_types: list[str]
    provider_model_ids: list[str]
    api_dialect: str
    context_limit: int | None
    output_limit: int | None
    capabilities: dict[str, object]
    pricing: dict[str, object]
    rate_limits: dict[str, object]
    reasoning_mapping: dict[str, object]
    default_parameters: dict[str, object]
    image_policy: ImagePolicyDescriptorView
    evidence: dict[str, object]


def _provider_view(connection: ProviderConnection) -> ProviderView:
    return ProviderView(
        id=connection.id,
        version=connection.version,
        provider_type=connection.provider_type,
        display_name=connection.display_name,
        base_url=connection.base_url,
        project=connection.project,
        location=connection.location,
        auth_strategy=connection.auth_strategy,
        credential_present=connection.credential_ciphertext is not None,
        transport_settings=connection.transport_settings,
        budget_policy=normalized_budget_policy(connection.budget_policy),
        privacy_notes=connection.privacy_notes,
        timeout_seconds=connection.timeout_seconds,
        concurrency_limit=connection.concurrency_limit,
        lifecycle_state=connection.lifecycle_state,
        health_state=connection.health_state,
        last_tested_at=connection.last_tested_at,
        created_at=connection.created_at,
        updated_at=connection.updated_at,
    )


def _probe_view(result: ProbeResult) -> ProbeView:
    return ProbeView(
        success=result.success,
        detail=result.detail,
        latency_ms=result.latency_ms,
        status_code=result.status_code,
        observed_capabilities=result.observed_capabilities,
        diagnostics=result.diagnostics,
    )


def _discovered_model_view(
    model: DiscoveredProviderModel,
    *,
    provider_type: str,
    compatibility_profile: str | None = None,
) -> DiscoveredModelView:
    return DiscoveredModelView(
        provider_model_id=model.provider_model_id,
        display_name=model.display_name,
        suggested_api_dialect=model.suggested_api_dialect,
        owned_by=model.owned_by,
        lifecycle_state=model.lifecycle_state,
        metadata=model.metadata,
        image_policy=ImagePolicyDescriptorView.model_validate(
            image_policy_descriptor(
                provider_type=provider_type,
                api_dialect=model.suggested_api_dialect or "",
                provider_model_id=model.provider_model_id,
                compatibility_profile=compatibility_profile,
            ).as_json()
        ),
    )


def _discovery_view(
    result: ModelDiscoveryResult,
    *,
    provider_type: str,
    compatibility_profile: str | None = None,
) -> ModelDiscoveryView:
    return ModelDiscoveryView(
        success=result.success,
        detail=result.detail,
        latency_ms=result.latency_ms,
        status_code=result.status_code,
        models=[
            _discovered_model_view(
                model,
                provider_type=provider_type,
                compatibility_profile=compatibility_profile,
            )
            for model in result.models
        ],
        truncated=result.truncated,
        diagnostics=result.diagnostics,
    )


def _resolve_vertex_project(
    *,
    provider_type: str,
    auth_strategy: str,
    project: str | None,
    credentials: dict[str, Any] | None,
) -> str | None:
    explicit_project = project.strip() if project and project.strip() else None
    if provider_type != "vertex" or auth_strategy != "service_account":
        return explicit_project
    service_account = credentials.get("service_account") if credentials else None
    if not isinstance(service_account, dict):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Vertex service-account authentication requires a service account JSON object",
        )
    credential_project = service_account.get("project_id")
    if not isinstance(credential_project, str) or not credential_project.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The Vertex service account JSON does not contain project_id",
        )
    credential_project = credential_project.strip()
    if explicit_project is not None and explicit_project != credential_project:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "The submitted Vertex project conflicts with project_id in the service account JSON"
            ),
        )
    return credential_project


def _validate_connection_settings(
    *,
    provider_type: str,
    base_url: str | None,
    project: str | None,
    location: str | None,
    transport_settings: dict[str, object],
) -> str | None:
    compatibility_profile = transport_settings.get("compatibility_profile")
    if compatibility_profile is not None and (
        provider_type != "openai_compatible"
        or not isinstance(compatibility_profile, str)
        or compatibility_profile not in {"xiaomi_mimo", "minimax"}
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=(
                "compatibility_profile is only xiaomi_mimo or minimax on OpenAI-compatible "
                "connections"
            ),
        )
    if provider_type == "vertex":
        if not project or not location:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Vertex connections require project and location",
            )
        if base_url is None:
            return None
    elif provider_type in {"openai", "anthropic", "openrouter", "opencode_go"}:
        if base_url is None:
            return None
    elif base_url is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="This provider profile requires a base URL",
        )

    assert base_url is not None
    parsed = urlsplit(base_url)
    if parsed.username is not None or parsed.password is not None or parsed.hostname is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="The provider base URL is invalid or contains credentials",
        )
    allow_private = transport_settings.get("allow_private_network") is True
    if allow_private:
        if parsed.scheme not in {"http", "https"}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                detail="Private model endpoints must use HTTP or HTTPS",
            )
        return base_url.rstrip("/")
    try:
        return validate_public_https_url(base_url).url.rstrip("/")
    except UnsafeUrlError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)
        ) from error


async def _load_provider(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    connection_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> ProviderConnection:
    query = select(ProviderConnection).where(
        ProviderConnection.id == connection_id,
        ProviderConnection.workspace_id == workspace_id,
    )
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    connection = await session.scalar(query)
    if connection is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Provider not found")
    return connection


async def _load_endpoint(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    endpoint_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> ModelEndpoint:
    query = select(ModelEndpoint).where(
        ModelEndpoint.id == endpoint_id,
        ModelEndpoint.workspace_id == workspace_id,
    )
    if for_update:
        query = query.with_for_update().execution_options(populate_existing=True)
    endpoint = await session.scalar(query)
    if endpoint is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model not found")
    return endpoint


def _credentials(
    connection: ProviderConnection,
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
            record_type="provider_connection",
            envelope_version=credential_envelope_version(connection),
            key_id=connection.credential_key_id,
        )
    except SecretDecryptionError as error:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Stored provider credentials cannot be decrypted with the active key",
        ) from error


def _probe_config(
    connection: ProviderConnection,
    *,
    settings: SettingsDependency,
) -> ProviderProbeConfig:
    return ProviderProbeConfig(
        provider_type=connection.provider_type,
        base_url=connection.base_url,
        project=connection.project,
        location=connection.location,
        auth_strategy=connection.auth_strategy,
        credentials=_credentials(connection, settings=settings),
        timeout_seconds=connection.timeout_seconds,
        transport_settings=connection.transport_settings,
    )


def _replacement_credentials(
    connection: ProviderConnection,
    credentials: dict[str, Any],
) -> dict[str, Any]:
    """Validate the credential shape without changing the fixed provider configuration."""

    if connection.auth_strategy == "none":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This provider does not use replaceable authentication credentials",
        )
    if connection.auth_strategy == "service_account":
        if connection.provider_type != "vertex" or set(credentials) != {"service_account"}:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="This provider requires a Vertex service account credential object",
            )
        resolved_project = _resolve_vertex_project(
            provider_type=connection.provider_type,
            auth_strategy=connection.auth_strategy,
            project=connection.project,
            credentials=credentials,
        )
        if resolved_project != connection.project:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Replacement credentials cannot change the configured Vertex project",
            )
        return credentials

    credential_key = {
        "api_key": "api_key",
        "bearer_token": "bearer_token",
    }.get(connection.auth_strategy)
    if credential_key is None or set(credentials) != {credential_key}:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Replacement credentials do not match this provider authentication strategy",
        )
    value = credentials.get(credential_key)
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Replacement authentication credentials must contain a non-empty secret",
        )
    # Whitespace-only values are invalid, but otherwise credentials are opaque.
    # Trimming a valid caller-supplied secret would silently change authentication.
    return {credential_key: value}


def _replacement_probe_config(
    connection: ProviderConnection,
    *,
    credentials: dict[str, Any],
) -> ProviderProbeConfig:
    return ProviderProbeConfig(
        provider_type=connection.provider_type,
        base_url=connection.base_url,
        project=connection.project,
        location=connection.location,
        auth_strategy=connection.auth_strategy,
        credentials=credentials,
        timeout_seconds=connection.timeout_seconds,
        transport_settings=connection.transport_settings,
    )


def _bounded_replacement_probe_view(result: ProbeResult) -> ProbeView:
    """Do not expose provider-controlled diagnostics while credential replacement is pending."""

    status_code = result.status_code if result.status_code is not None else None
    if status_code is not None and not 100 <= status_code <= 599:
        status_code = None
    return ProbeView(
        success=result.success,
        detail=(
            "Replacement credentials were validated."
            if result.success
            else "Replacement credentials could not be validated."
        ),
        latency_ms=min(max(result.latency_ms, 0), 600_000),
        status_code=status_code,
        observed_capabilities={},
        diagnostics={},
    )


def _audit_configuration(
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


async def _endpoint_view(session: DatabaseSession, endpoint: ModelEndpoint) -> ModelEndpointView:
    await session.refresh(endpoint)
    connection = await session.scalar(
        select(ProviderConnection).where(
            ProviderConnection.id == endpoint.connection_id,
            ProviderConnection.workspace_id == endpoint.workspace_id,
        )
    )
    if connection is None:
        raise RuntimeError("Model endpoint references a missing provider connection")
    declarations = list(
        (
            await session.scalars(
                select(CapabilityDeclaration)
                .where(
                    CapabilityDeclaration.workspace_id == endpoint.workspace_id,
                    CapabilityDeclaration.endpoint_id == endpoint.id,
                )
                .order_by(CapabilityDeclaration.capability_key)
            )
        ).all()
    )
    return ModelEndpointView(
        id=endpoint.id,
        version=endpoint.version,
        connection_id=endpoint.connection_id,
        provider_model_id=endpoint.provider_model_id,
        display_alias=endpoint.display_alias,
        revision=endpoint.revision,
        api_dialect=endpoint.api_dialect,
        lifecycle_state=endpoint.lifecycle_state,
        context_limit=endpoint.context_limit,
        output_limit=endpoint.output_limit,
        pricing=endpoint.pricing,
        rate_limits=endpoint.rate_limits,
        reasoning_mapping=endpoint.reasoning_mapping,
        default_parameters=endpoint.default_parameters,
        image_policy=ImagePolicyDescriptorView.model_validate(
            image_policy_descriptor(
                provider_type=connection.provider_type,
                api_dialect=endpoint.api_dialect,
                provider_model_id=endpoint.provider_model_id,
                default_parameters=endpoint.default_parameters,
                compatibility_profile=connection_compatibility_profile(
                    connection.provider_type,
                    connection.transport_settings,
                ),
            ).as_json()
        ),
        capabilities=[
            CapabilityView(
                id=declaration.id,
                key=declaration.capability_key,
                declared_value=declaration.declared_value,
                observed_value=declaration.observed_value,
                effective_value=declaration.effective_value,
                administrator_override=declaration.administrator_override,
                test_status=declaration.test_status,
                last_verified_at=declaration.last_verified_at,
                test_detail=declaration.test_detail,
            )
            for declaration in declarations
        ],
        activated_at=endpoint.activated_at,
        retired_at=endpoint.retired_at,
        created_at=endpoint.created_at,
        updated_at=endpoint.updated_at,
    )


@capabilities_router.get("", response_model=list[CapabilitySpecView])
async def capability_catalogue(principal: AdminPrincipal) -> list[CapabilitySpecView]:
    del principal
    return [
        CapabilitySpecView(
            key=spec.key,
            display_name=spec.display_name,
            category=spec.category,
            value_type=spec.value_type,
            description=spec.description,
        )
        for spec in CAPABILITY_CATALOGUE
    ]


@providers_router.get("", response_model=list[ProviderView])
async def list_providers(
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> list[ProviderView]:
    connections = (
        await session.scalars(
            select(ProviderConnection)
            .where(ProviderConnection.workspace_id == principal.workspace_id)
            .order_by(ProviderConnection.display_name)
        )
    ).all()
    return [_provider_view(connection) for connection in connections]


@providers_router.post("", response_model=ProviderView, status_code=status.HTTP_201_CREATED)
async def create_provider(
    request: ProviderCreate,
    principal: AdminCsrfPrincipal,
    settings: SettingsDependency,
    session: DatabaseSession,
) -> ProviderView:
    resolved_project = _resolve_vertex_project(
        provider_type=request.provider_type,
        auth_strategy=request.auth_strategy,
        project=request.project,
        credentials=request.credentials,
    )
    base_url = _validate_connection_settings(
        provider_type=request.provider_type,
        base_url=request.base_url,
        project=resolved_project,
        location=request.location,
        transport_settings=request.transport_settings,
    )
    connection = ProviderConnection(
        id=request.id,
        workspace_id=principal.workspace_id,
        provider_type=request.provider_type,
        display_name=request.display_name.strip(),
        base_url=base_url,
        project=resolved_project,
        location=request.location,
        auth_strategy=request.auth_strategy,
        transport_settings=request.transport_settings,
        budget_policy=request.budget_policy.as_json(),
        privacy_notes=request.privacy_notes,
        timeout_seconds=request.timeout_seconds,
        concurrency_limit=request.concurrency_limit,
        lifecycle_state="draft",
        health_state="unknown",
    )
    if request.credentials is not None:
        ciphertext, key_id, envelope_version = encrypt_connection_credentials(
            request.credentials,
            settings=settings,
            workspace_id=principal.workspace_id,
            record_id=connection.id,
            record_type="provider_connection",
        )
        connection.credential_ciphertext = ciphertext
        connection.credential_key_id = key_id
        connection.credential_envelope_version = envelope_version
        connection.credential_key_version = envelope_version
    session.add(connection)
    _audit_configuration(
        session,
        principal=principal,
        action="provider.created",
        subject_type="provider_connection",
        subject_id=connection.id,
        detail={"provider_type": request.provider_type, "display_name": connection.display_name},
    )
    await session.commit()
    await session.refresh(connection)
    return _provider_view(connection)


@providers_router.get("/{connection_id}", response_model=ProviderView)
async def get_provider(
    connection_id: uuid.UUID,
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> ProviderView:
    return _provider_view(await _load_provider(session, principal.workspace_id, connection_id))


def _origin(url: str | None) -> tuple[str, str | None, int | None] | None:
    if url is None:
        return None
    parts = urlsplit(url)
    default_port = {"https": 443, "http": 80}.get(parts.scheme)
    return parts.scheme, parts.hostname, parts.port or default_port


@providers_router.patch("/{connection_id}", response_model=ProviderView)
async def update_provider(
    connection_id: uuid.UUID,
    request: ProviderPatch,
    principal: AdminCsrfPrincipal,
    settings: SettingsDependency,
    session: DatabaseSession,
) -> ProviderView:
    connection = await _load_provider(
        session,
        principal.workspace_id,
        connection_id,
        for_update=True,
    )
    assert_expected_version(
        current_version=connection.version,
        expected_version=request.expected_version,
    )
    if connection.lifecycle_state == "retired":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Retired provider connections are immutable; restore the connection first",
        )
    changed_fields = request.model_fields_set - {"expected_version"}
    if not changed_fields:
        return _provider_view(connection)
    if connection.lifecycle_state == "active":
        if changed_fields == {"display_name"} and request.display_name is not None:
            connection.display_name = request.display_name.strip()
            connection.version += 1
            _audit_configuration(
                session,
                principal=principal,
                action="provider.updated",
                subject_type="provider_connection",
                subject_id=connection.id,
                detail={"changed_fields": ["display_name"]},
            )
            await session.commit()
            await session.refresh(connection)
            return _provider_view(connection)
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "Active provider connections can only be renamed; add a new connection "
                "and retire the old one to change any other setting"
            ),
        )
    values = request.model_dump(
        mode="json",
        exclude_unset=True,
        exclude={"credentials", "expected_version"},
    )
    prospective_transport = (
        request.transport_settings
        if "transport_settings" in request.model_fields_set
        else connection.transport_settings
    )
    assert prospective_transport is not None
    prospective_base_url = (
        request.base_url if "base_url" in request.model_fields_set else connection.base_url
    )
    prospective_auth = (
        request.auth_strategy
        if "auth_strategy" in request.model_fields_set
        else connection.auth_strategy
    )
    assert prospective_auth is not None
    prospective_credentials = (
        request.credentials
        if "credentials" in request.model_fields_set
        else _credentials(connection, settings=settings)
    )
    resolved_project = _resolve_vertex_project(
        provider_type=connection.provider_type,
        auth_strategy=prospective_auth,
        project=request.project if "project" in request.model_fields_set else connection.project,
        credentials=prospective_credentials,
    )
    normalized_base_url = _validate_connection_settings(
        provider_type=connection.provider_type,
        base_url=prospective_base_url,
        project=resolved_project,
        location=(
            request.location if "location" in request.model_fields_set else connection.location
        ),
        transport_settings=prospective_transport,
    )
    if (
        connection.credential_ciphertext is not None
        and "credentials" not in request.model_fields_set
        and _origin(normalized_base_url) != _origin(connection.base_url)
    ):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail={
                "code": "credentials_required",
                "message": (
                    "Enter the key again to change the address. "
                    "A stored key is only sent to the address it was saved for."
                ),
            },
        )
    for field_name, value in values.items():
        setattr(connection, field_name, value)
    connection.base_url = normalized_base_url
    connection.project = resolved_project
    if "credentials" in request.model_fields_set:
        if request.credentials is not None:
            ciphertext, key_id, envelope_version = encrypt_connection_credentials(
                request.credentials,
                settings=settings,
                workspace_id=principal.workspace_id,
                record_id=connection.id,
                record_type="provider_connection",
            )
            connection.credential_ciphertext = ciphertext
            connection.credential_key_id = key_id
            connection.credential_envelope_version = envelope_version
            connection.credential_key_version = envelope_version
        else:
            connection.credential_ciphertext = None
            connection.credential_key_id = None
            connection.credential_envelope_version = None
            connection.credential_key_version = None
    connection.lifecycle_state = "draft"
    connection.health_state = "unknown"
    connection.version += 1
    _audit_configuration(
        session,
        principal=principal,
        action="provider.updated",
        subject_type="provider_connection",
        subject_id=connection.id,
        detail={"changed_fields": sorted(changed_fields - {"credentials"})},
    )
    await session.commit()
    await session.refresh(connection)
    return _provider_view(connection)


@providers_router.get("/{connection_id}/budget", response_model=ProviderBudgetView)
async def get_provider_budget(
    connection_id: uuid.UUID,
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> ProviderBudgetView:
    connection = await _load_provider(session, principal.workspace_id, connection_id)
    return ProviderBudgetView(
        provider_id=connection.id,
        version=connection.version,
        policy=normalized_budget_policy(connection.budget_policy),
        usage=ProviderBudgetUsageView.model_validate(
            await provider_budget_summary(session, connection=connection)
        ),
    )


@providers_router.put("/{connection_id}/budget", response_model=ProviderBudgetView)
async def update_provider_budget(
    connection_id: uuid.UUID,
    request: ProviderBudgetUpdate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ProviderBudgetView:
    connection = await _load_provider(
        session,
        principal.workspace_id,
        connection_id,
        for_update=True,
    )
    assert_expected_version(
        current_version=connection.version,
        expected_version=request.expected_version,
    )
    if connection.lifecycle_state == "retired":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="A retired provider budget cannot be changed",
        )
    previous = normalized_budget_policy(connection.budget_policy)
    connection.budget_policy = request.policy.as_json()
    connection.version += 1
    _audit_configuration(
        session,
        principal=principal,
        action="provider.budget_updated",
        subject_type="provider_connection",
        subject_id=connection.id,
        detail={
            "previous_mode": previous.enforcement_mode,
            "enforcement_mode": request.policy.enforcement_mode,
            "requests_per_minute": request.policy.requests_per_minute,
            "tokens_per_minute": request.policy.tokens_per_minute,
            "daily_spend_limit_usd": (
                format(request.policy.daily_spend_limit_usd, "f")
                if request.policy.daily_spend_limit_usd is not None
                else None
            ),
            "monthly_spend_limit_usd": (
                format(request.policy.monthly_spend_limit_usd, "f")
                if request.policy.monthly_spend_limit_usd is not None
                else None
            ),
        },
    )
    await session.commit()
    await session.refresh(connection)
    return ProviderBudgetView(
        provider_id=connection.id,
        version=connection.version,
        policy=normalized_budget_policy(connection.budget_policy),
        usage=ProviderBudgetUsageView.model_validate(
            await provider_budget_summary(session, connection=connection)
        ),
    )


@providers_router.post("/{connection_id}/test", response_model=ProbeView)
async def test_provider(
    connection_id: uuid.UUID,
    request: Request,
    principal: AdminCsrfPrincipal,
    settings: SettingsDependency,
    session: DatabaseSession,
) -> ProbeView:
    connection = await _load_provider(
        session,
        principal.workspace_id,
        connection_id,
        for_update=True,
    )
    try:
        result = await probe_connection(
            request.app.state.external_http,
            _probe_config(connection, settings=settings),
        )
    except ProbeConfigurationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)
        ) from error
    connection.last_tested_at = datetime.now(UTC)
    connection.health_state = "healthy" if result.success else "unhealthy"
    if result.success and connection.lifecycle_state == "draft":
        connection.lifecycle_state = "tested"
    connection.version += 1
    _audit_configuration(
        session,
        principal=principal,
        action="provider.tested",
        subject_type="provider_connection",
        subject_id=connection.id,
        detail={
            "success": result.success,
            "status_code": result.status_code,
            "latency_ms": result.latency_ms,
            "message": result.detail,
            "diagnostics": result.diagnostics,
            "provider_type": connection.provider_type,
            "provider_name": connection.display_name,
            "location": connection.location,
        },
    )
    await session.commit()
    return _probe_view(result)


@providers_router.post("/{connection_id}/rotate-credentials", response_model=ProbeView)
async def rotate_provider_credentials(
    connection_id: uuid.UUID,
    request_body: ProviderCredentialRotation,
    request: Request,
    principal: AdminCsrfPrincipal,
    settings: SettingsDependency,
    session: DatabaseSession,
) -> ProbeView:
    """Replace authentication only after the replacement passes a bounded probe.

    The first read deliberately takes no row lock: the network operation may take up to
    the configured timeout.  A successful probe then reloads the row under a lock and
    rechecks its version before any ciphertext is created or persisted.
    """

    connection = await _load_provider(session, principal.workspace_id, connection_id)
    assert_expected_version(
        current_version=connection.version,
        expected_version=request_body.expected_version,
    )
    if connection.lifecycle_state == "retired":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Provider is retired")
    try:
        replacement_credentials = _replacement_credentials(connection, request_body.credentials)
        probe_config = _replacement_probe_config(
            connection,
            credentials=replacement_credentials,
        )
        result = await probe_connection(request.app.state.external_http, probe_config)
    except ProbeConfigurationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Replacement credentials cannot be used with this provider configuration",
        ) from error

    bounded_result = _bounded_replacement_probe_view(result)
    if not result.success:
        return bounded_result

    connection = await _load_provider(
        session,
        principal.workspace_id,
        connection_id,
        for_update=True,
    )
    assert_expected_version(
        current_version=connection.version,
        expected_version=request_body.expected_version,
    )
    if connection.lifecycle_state == "retired":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Provider is retired")

    ciphertext, key_id, envelope_version = encrypt_connection_credentials(
        replacement_credentials,
        settings=settings,
        workspace_id=principal.workspace_id,
        record_id=connection.id,
        record_type="provider_connection",
    )
    connection.credential_ciphertext = ciphertext
    connection.credential_key_id = key_id
    connection.credential_envelope_version = envelope_version
    connection.credential_key_version = envelope_version
    connection.last_tested_at = datetime.now(UTC)
    connection.health_state = "healthy"
    connection.version += 1
    _audit_configuration(
        session,
        principal=principal,
        action="provider.credentials_rotated",
        subject_type="provider_connection",
        subject_id=connection.id,
        detail={
            "status_code": bounded_result.status_code,
            "latency_ms": bounded_result.latency_ms,
            "provider_type": connection.provider_type,
        },
    )
    await session.commit()
    return bounded_result


@providers_router.post("/{connection_id}/discover-models", response_model=ModelDiscoveryView)
async def discover_models(
    connection_id: uuid.UUID,
    request: Request,
    principal: AdminCsrfPrincipal,
    settings: SettingsDependency,
    session: DatabaseSession,
) -> ModelDiscoveryView:
    connection = await _load_provider(
        session,
        principal.workspace_id,
        connection_id,
        for_update=True,
    )
    if connection.lifecycle_state == "retired":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Provider is retired")
    try:
        result = await discover_provider_models(
            request.app.state.external_http,
            _probe_config(connection, settings=settings),
        )
    except ProbeConfigurationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)
        ) from error
    connection.last_tested_at = datetime.now(UTC)
    connection.health_state = "healthy" if result.success else "unhealthy"
    if result.success and connection.lifecycle_state == "draft":
        connection.lifecycle_state = "tested"
    connection.version += 1
    _audit_configuration(
        session,
        principal=principal,
        action="provider.models_discovered",
        subject_type="provider_connection",
        subject_id=connection.id,
        detail={
            "success": result.success,
            "status_code": result.status_code,
            "latency_ms": result.latency_ms,
            "message": result.detail,
            "diagnostics": result.diagnostics,
            "model_count": len(result.models),
            "truncated": result.truncated,
            "provider_type": connection.provider_type,
            "provider_name": connection.display_name,
            "location": connection.location,
        },
    )
    await session.commit()
    return _discovery_view(
        result,
        provider_type=connection.provider_type,
        compatibility_profile=connection_compatibility_profile(
            connection.provider_type,
            connection.transport_settings,
        ),
    )


@providers_router.post("/{connection_id}/retire", response_model=ProviderView)
async def retire_provider(
    connection_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ProviderView:
    connection = await _load_provider(
        session,
        principal.workspace_id,
        connection_id,
        for_update=True,
    )
    if connection.lifecycle_state == "retired":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Provider is already retired",
        )
    active_models = (
        await session.execute(
            select(
                ModelEndpoint.id,
                ModelEndpoint.display_alias,
                ModelEndpoint.revision,
                ModelEndpoint.provider_model_id,
            )
            .where(
                ModelEndpoint.workspace_id == principal.workspace_id,
                ModelEndpoint.connection_id == connection.id,
                ModelEndpoint.lifecycle_state == "active",
            )
            .order_by(ModelEndpoint.display_alias, ModelEndpoint.revision)
        )
    ).all()
    transcription_setting = await session.scalar(
        select(TranscriptionSetting).where(
            TranscriptionSetting.workspace_id == principal.workspace_id,
            TranscriptionSetting.provider_connection_id == connection.id,
        )
    )
    if active_models or transcription_setting is not None:
        users: list[str] = []
        if active_models:
            users.append(
                "active model endpoints "
                + ", ".join(
                    f"{row.display_alias} (revision {row.revision})" for row in active_models
                )
            )
        if transcription_setting is not None:
            users.append(
                "the remote transcription setting "
                f"(model {transcription_setting.model_id or 'unspecified'})"
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "provider_in_use",
                "message": (
                    "This provider is still used by "
                    + " and ".join(users)
                    + "; retire or change those before retiring the provider"
                ),
                "active_models": [
                    {
                        "id": str(row.id),
                        "display_alias": row.display_alias,
                        "revision": row.revision,
                        "provider_model_id": row.provider_model_id,
                    }
                    for row in active_models
                ],
                "transcription_settings": (
                    {
                        "mode": transcription_setting.mode,
                        "model_id": transcription_setting.model_id,
                    }
                    if transcription_setting is not None
                    else None
                ),
            },
        )
    connection.lifecycle_state = "retired"
    connection.version += 1
    _audit_configuration(
        session,
        principal=principal,
        action="provider.retired",
        subject_type="provider_connection",
        subject_id=connection.id,
        detail={},
    )
    await session.commit()
    await session.refresh(connection)
    return _provider_view(connection)


@providers_router.post("/{connection_id}/restore", response_model=ProviderView)
async def restore_provider(
    connection_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ProviderView:
    connection = await _load_provider(
        session,
        principal.workspace_id,
        connection_id,
        for_update=True,
    )
    if connection.lifecycle_state != "retired":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Provider is not retired",
        )
    connection.lifecycle_state = "draft"
    connection.health_state = "unknown"
    connection.last_tested_at = None
    connection.version += 1
    _audit_configuration(
        session,
        principal=principal,
        action="provider.restored",
        subject_type="provider_connection",
        subject_id=connection.id,
        detail={},
    )
    await session.commit()
    await session.refresh(connection)
    return _provider_view(connection)


@models_router.get("", response_model=list[ModelEndpointView])
async def list_models(
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> list[ModelEndpointView]:
    endpoints = (
        await session.scalars(
            select(ModelEndpoint)
            .where(ModelEndpoint.workspace_id == principal.workspace_id)
            .order_by(ModelEndpoint.display_alias, ModelEndpoint.revision.desc())
        )
    ).all()
    return [await _endpoint_view(session, endpoint) for endpoint in endpoints]


def _validate_endpoint_parameter_configuration(
    *,
    provider_type: str,
    api_dialect: str,
    provider_model_id: str,
    default_parameters: dict[str, object],
    reasoning_mapping: dict[str, object],
    compatibility_profile: str | None = None,
) -> None:
    """Validate persisted defaults and every reasoning override before endpoint creation."""

    endpoint_generation_request_parameters(
        provider_type,
        api_dialect,
        default_parameters,
        provider_model_id=provider_model_id,
        compatibility_profile=compatibility_profile,
    )
    for reasoning_preset, mapped_parameters in reasoning_mapping.items():
        if not isinstance(mapped_parameters, dict):
            continue
        aliases = media_policy_control_aliases(mapped_parameters)
        if aliases:
            raise ValueError(
                "Pandary media-policy controls must use their exact canonical key; "
                f"reasoning_mapping[{reasoning_preset!r}] contains aliases: "
                + ", ".join(sorted(aliases))
            )
        if MEDIA_POLICY_PARAMETER in mapped_parameters:
            raise ValueError(
                f"{MEDIA_POLICY_PARAMETER} must be configured in default_parameters, not "
                f"reasoning_mapping[{reasoning_preset!r}]"
            )
        endpoint_generation_request_parameters(
            provider_type,
            api_dialect,
            mapped_parameters,
            provider_model_id=provider_model_id,
            compatibility_profile=compatibility_profile,
        )


@models_router.post("", response_model=ModelEndpointView, status_code=status.HTTP_201_CREATED)
async def create_model(
    request: ModelEndpointCreate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ModelEndpointView:
    connection = await _load_provider(session, principal.workspace_id, request.connection_id)
    if connection.lifecycle_state == "retired":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Provider is retired")
    try:
        _validate_endpoint_parameter_configuration(
            provider_type=connection.provider_type,
            api_dialect=request.api_dialect,
            provider_model_id=request.provider_model_id,
            default_parameters=request.default_parameters,
            reasoning_mapping=request.reasoning_mapping,
            compatibility_profile=connection_compatibility_profile(
                connection.provider_type,
                connection.transport_settings,
            ),
        )
    except ValueError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=str(error),
        ) from error
    if len({capability.key for capability in request.capabilities}) != len(request.capabilities):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Capability keys must be unique",
        )
    for capability in request.capabilities:
        try:
            validate_capability(capability.key, capability.value)
        except InvalidCapability as error:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)
            ) from error
    duplicate = await session.scalar(
        select(ModelEndpoint.id).where(
            ModelEndpoint.workspace_id == principal.workspace_id,
            ModelEndpoint.display_alias == request.display_alias.strip(),
            ModelEndpoint.revision == request.revision,
        )
    )
    if duplicate is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="That model alias revision already exists",
        )
    try:
        rate_limits = normalized_endpoint_rate_limits(request.rate_limits)
    except ValidationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"Invalid rate limits: {error.errors()[0]['msg']}",
        ) from error
    endpoint = ModelEndpoint(
        id=request.id,
        workspace_id=principal.workspace_id,
        connection_id=request.connection_id,
        provider_model_id=request.provider_model_id,
        display_alias=request.display_alias.strip(),
        revision=request.revision,
        api_dialect=request.api_dialect,
        context_limit=request.context_limit,
        output_limit=request.output_limit,
        pricing=request.pricing,
        rate_limits=rate_limits.model_dump(mode="json", exclude_none=True),
        reasoning_mapping=request.reasoning_mapping,
        default_parameters=request.default_parameters,
        lifecycle_state="draft",
    )
    session.add(endpoint)
    await session.flush()
    for capability in request.capabilities:
        session.add(
            CapabilityDeclaration(
                id=uuid.uuid7(),
                workspace_id=principal.workspace_id,
                endpoint_id=endpoint.id,
                capability_key=capability.key,
                declared_value=capability.value,
                effective_value=capability.value,
                administrator_override=capability.administrator_override,
                test_status="untested",
            )
        )
    _audit_configuration(
        session,
        principal=principal,
        action="model.created",
        subject_type="model_endpoint",
        subject_id=endpoint.id,
        detail={"alias": endpoint.display_alias, "revision": endpoint.revision},
    )
    await session.commit()
    return await _endpoint_view(session, endpoint)


@models_router.get("/presets", response_model=list[ModelPresetView])
async def list_model_presets(principal: AdminPrincipal) -> list[ModelPresetView]:
    del principal
    return [ModelPresetView.model_validate(preset.as_json()) for preset in MODEL_PRESETS]


@models_router.get("/image-policy", response_model=ImagePolicyDescriptorView)
async def get_model_image_policy(
    connection_id: uuid.UUID,
    provider_model_id: str,
    api_dialect: ApiDialect,
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> ImagePolicyDescriptorView:
    if not provider_model_id.strip() or len(provider_model_id.strip()) > 500:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="provider_model_id must be between 1 and 500 characters",
        )
    connection = await _load_provider(session, principal.workspace_id, connection_id)
    return ImagePolicyDescriptorView.model_validate(
        image_policy_descriptor(
            provider_type=connection.provider_type,
            api_dialect=api_dialect,
            provider_model_id=provider_model_id,
            compatibility_profile=connection_compatibility_profile(
                connection.provider_type,
                connection.transport_settings,
            ),
        ).as_json()
    )


@models_router.get("/{endpoint_id}", response_model=ModelEndpointView)
async def get_model(
    endpoint_id: uuid.UUID,
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> ModelEndpointView:
    return await _endpoint_view(
        session, await _load_endpoint(session, principal.workspace_id, endpoint_id)
    )


@models_router.put("/{endpoint_id}/capabilities/{capability_key}", response_model=ModelEndpointView)
async def update_model_capability(
    endpoint_id: uuid.UUID,
    capability_key: str,
    request: CapabilityUpdate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ModelEndpointView:
    endpoint = await _load_endpoint(
        session,
        principal.workspace_id,
        endpoint_id,
    )
    assert_expected_version(
        current_version=endpoint.version,
        expected_version=request.expected_version,
    )
    if endpoint.lifecycle_state in {"active", "retired"}:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Active or retired model revisions are immutable; create a new revision",
        )
    try:
        validate_capability(capability_key, request.value)
    except InvalidCapability as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)
        ) from error
    declaration = await session.scalar(
        select(CapabilityDeclaration).where(
            CapabilityDeclaration.workspace_id == principal.workspace_id,
            CapabilityDeclaration.endpoint_id == endpoint.id,
            CapabilityDeclaration.capability_key == capability_key,
        )
    )
    if declaration is None:
        declaration = CapabilityDeclaration(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            endpoint_id=endpoint.id,
            capability_key=capability_key,
            declared_value=request.value,
            effective_value=request.value,
            administrator_override=request.administrator_override,
            test_status="untested",
        )
        session.add(declaration)
    else:
        declaration.declared_value = request.value
        declaration.administrator_override = request.administrator_override
        declaration.effective_value = effective_capability(
            declared=request.value,
            observed=declaration.observed_value,
            test_status=declaration.test_status,
            administrator_override=request.administrator_override,
        )
    endpoint.version += 1
    _audit_configuration(
        session,
        principal=principal,
        action="model.capability_updated",
        subject_type="model_endpoint",
        subject_id=endpoint.id,
        detail={
            "capability_key": capability_key,
            "administrator_override": request.administrator_override,
        },
    )
    await session.commit()
    return await _endpoint_view(session, endpoint)


@models_router.post("/{endpoint_id}/test", response_model=ProbeView)
async def test_model(
    endpoint_id: uuid.UUID,
    request: Request,
    principal: AdminCsrfPrincipal,
    settings: SettingsDependency,
    session: DatabaseSession,
) -> ProbeView:
    endpoint = await _load_endpoint(
        session,
        principal.workspace_id,
        endpoint_id,
    )
    if endpoint.lifecycle_state == "retired":
        raise HTTPException(status_code=status.HTTP_409_CONFLICT, detail="Model is retired")
    connection = await _load_provider(
        session,
        principal.workspace_id,
        endpoint.connection_id,
    )
    endpoint_version = endpoint.version
    connection_version = connection.version
    resolved_probe_config = _probe_config(
        connection,
        settings=settings,
    )
    # The probe is a model call: end the request transaction and drop the loaded rows
    # (their values stay readable) so nothing is held, or stale, while it runs. The
    # result is applied below against freshly locked rows.
    await session.commit()
    session.expunge_all()
    try:
        async with provider_capacity_slot(
            request.app.state.db_engine,
            workspace_id=principal.workspace_id,
            provider_id=connection.id,
            concurrency_limit=connection.concurrency_limit,
        ):
            reservation = await reserve_provider_invocation(
                request.app.state.session_factory,
                workspace_id=principal.workspace_id,
                connection_id=connection.id,
                endpoint_id=endpoint.id,
                stage_run_id=None,
                purpose="model_probe",
                idempotency_key=f"model-probe-{endpoint.id}-{uuid.uuid7()}",
                text_characters=len("Reply with the single word OK."),
                media_byte_sizes=[],
                generation=endpoint.api_dialect
                not in {"openai_embeddings", "vertex_predict", "vertex_embed_content"},
                reservation_ttl_seconds=connection.timeout_seconds + 120,
                output_token_reservation=8,
            )
            await mark_provider_invocation_sent(
                request.app.state.session_factory,
                reservation.invocation_id,
            )
            try:
                result = await probe_model_endpoint(
                    request.app.state.external_http,
                    resolved_probe_config,
                    provider_model_id=endpoint.provider_model_id,
                    api_dialect=endpoint.api_dialect,
                    default_parameters=endpoint.default_parameters,
                )
            except BaseException as error:
                await finalize_provider_invocation(
                    request.app.state.session_factory,
                    invocation_id=reservation.invocation_id,
                    provider_usage={},
                    pricing=endpoint.pricing,
                    failure=error,
                )
                raise
            await finalize_provider_invocation(
                request.app.state.session_factory,
                invocation_id=reservation.invocation_id,
                provider_usage={},
                pricing=endpoint.pricing,
                failure=None if result.success else RuntimeError("The model probe failed"),
            )
    except ProviderGuardrailError as error:
        headers = (
            {"Retry-After": str(max(1, round(error.retry_after_seconds)))}
            if error.retry_after_seconds is not None
            else None
        )
        raise HTTPException(
            status_code=(
                status.HTTP_429_TOO_MANY_REQUESTS
                if isinstance(error, ProviderRateLimitExceeded)
                else status.HTTP_409_CONFLICT
            ),
            detail={"code": error.code, "message": error.detail},
            headers=headers,
        ) from error
    except ProbeConfigurationError as error:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY, detail=str(error)
        ) from error
    endpoint = await _load_endpoint(
        session,
        principal.workspace_id,
        endpoint_id,
        for_update=True,
    )
    connection = await _load_provider(
        session,
        principal.workspace_id,
        endpoint.connection_id,
        for_update=True,
    )
    if endpoint.version != endpoint_version or connection.version != connection_version:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                "The provider or model changed while its probe was running; "
                "the probe result was not applied."
            ),
        )
    if endpoint.lifecycle_state == "retired" or connection.lifecycle_state == "retired":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The provider or model was retired while its probe was running",
        )
    now = datetime.now(UTC)
    connection.last_tested_at = now
    connection.health_state = "healthy" if result.success else "unhealthy"
    if result.success and connection.lifecycle_state == "draft":
        connection.lifecycle_state = "tested"
    if result.success and endpoint.lifecycle_state == "draft":
        endpoint.lifecycle_state = "tested"
    connection.version += 1
    endpoint.version += 1
    for key, observed in result.observed_capabilities.items():
        declaration = await session.scalar(
            select(CapabilityDeclaration).where(
                CapabilityDeclaration.workspace_id == principal.workspace_id,
                CapabilityDeclaration.endpoint_id == endpoint.id,
                CapabilityDeclaration.capability_key == key,
            )
        )
        if declaration is None:
            declaration = CapabilityDeclaration(
                id=uuid.uuid7(),
                workspace_id=principal.workspace_id,
                endpoint_id=endpoint.id,
                capability_key=key,
                declared_value=observed,
            )
            session.add(declaration)
        declaration.observed_value = observed
        declaration.test_status = "passed" if result.success else "failed"
        declaration.last_verified_at = now
        declaration.test_detail = {
            "probe": "bounded_text_generation",
            "latency_ms": result.latency_ms,
            "message": result.detail,
            "diagnostics": result.diagnostics,
        }
        declaration.effective_value = effective_capability(
            declared=declaration.declared_value,
            observed=declaration.observed_value,
            test_status=declaration.test_status,
            administrator_override=declaration.administrator_override,
        )
    _audit_configuration(
        session,
        principal=principal,
        action="model.tested",
        subject_type="model_endpoint",
        subject_id=endpoint.id,
        detail={
            "success": result.success,
            "status_code": result.status_code,
            "latency_ms": result.latency_ms,
            "message": result.detail,
            "diagnostics": result.diagnostics,
            "provider_type": connection.provider_type,
            "provider_name": connection.display_name,
            "provider_model_id": endpoint.provider_model_id,
            "api_dialect": endpoint.api_dialect,
            "location": connection.location,
        },
    )
    await session.commit()
    return _probe_view(result)


@models_router.post("/{endpoint_id}/activate", response_model=ModelEndpointView)
async def activate_model(
    endpoint_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ModelEndpointView:
    endpoint = await _load_endpoint(
        session,
        principal.workspace_id,
        endpoint_id,
        for_update=True,
    )
    connection = await _load_provider(
        session,
        principal.workspace_id,
        endpoint.connection_id,
        for_update=True,
    )
    if connection.lifecycle_state == "retired":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The model's provider connection is retired; restore the connection first",
        )
    if endpoint.lifecycle_state != "tested" or connection.lifecycle_state not in {
        "tested",
        "active",
    }:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Test the provider and model endpoint successfully before activation",
        )
    previous = (
        await session.scalars(
            select(ModelEndpoint)
            .where(
                ModelEndpoint.workspace_id == principal.workspace_id,
                ModelEndpoint.display_alias == endpoint.display_alias,
                ModelEndpoint.lifecycle_state == "active",
                ModelEndpoint.id != endpoint.id,
            )
            .with_for_update()
        )
    ).all()
    now = datetime.now(UTC)
    for old_endpoint in previous:
        old_endpoint.lifecycle_state = "retired"
        old_endpoint.retired_at = now
        old_endpoint.version += 1
    endpoint.lifecycle_state = "active"
    endpoint.activated_at = now
    endpoint.version += 1
    connection.lifecycle_state = "active"
    connection.version += 1
    _audit_configuration(
        session,
        principal=principal,
        action="model.activated",
        subject_type="model_endpoint",
        subject_id=endpoint.id,
        detail={"replaced_endpoint_ids": [str(value.id) for value in previous]},
    )
    await session.commit()
    return await _endpoint_view(session, endpoint)


@models_router.post("/{endpoint_id}/retire", response_model=ModelEndpointView)
async def retire_model(
    endpoint_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ModelEndpointView:
    # Activating a profile or a search model reads the endpoint under these locks,
    # so neither can start using it between the checks below and the commit.
    await session.execute(
        select(Workspace.id).where(Workspace.id == principal.workspace_id).with_for_update()
    )
    await lock_embedding_projection(session, workspace_id=principal.workspace_id)
    endpoint = await _load_endpoint(
        session,
        principal.workspace_id,
        endpoint_id,
        for_update=True,
    )
    if endpoint.lifecycle_state == "retired":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Model is already retired",
        )
    stage_rows = (
        await session.execute(
            select(
                ProcessingProfile.id.label("profile_id"),
                ProcessingProfile.stable_key.label("profile_stable_key"),
                ProcessingProfile.display_name.label("profile_display_name"),
                ProcessingProfileRevision.id.label("profile_revision_id"),
                ProcessingProfileRevision.revision.label("profile_revision"),
                ProcessingStageRevision.stable_key.label("stage_key"),
                ModelRoleRevision.primary_endpoint_id.label("primary_endpoint_id"),
                ModelRoleRevision.fallback_endpoint_ids.label("fallback_endpoint_ids"),
            )
            .join(
                ProcessingProfileRevision,
                ProcessingProfileRevision.profile_id == ProcessingProfile.id,
            )
            .join(
                ProcessingStageRevision,
                ProcessingStageRevision.profile_revision_id == ProcessingProfileRevision.id,
            )
            .join(
                ModelRoleRevision,
                ModelRoleRevision.id == ProcessingStageRevision.role_revision_id,
            )
            .where(
                ProcessingProfile.workspace_id == principal.workspace_id,
                ProcessingProfileRevision.workspace_id == principal.workspace_id,
                ProcessingStageRevision.workspace_id == principal.workspace_id,
                ModelRoleRevision.workspace_id == principal.workspace_id,
                ProcessingProfileRevision.lifecycle_state == "active",
            )
            .order_by(
                ProcessingProfile.display_name,
                ProcessingProfileRevision.revision,
                ProcessingStageRevision.position,
            )
        )
    ).all()
    profiles_by_revision: dict[uuid.UUID, dict[str, object]] = {}
    for row in stage_rows:
        fallback_ids = [str(value) for value in row.fallback_endpoint_ids if isinstance(value, str)]
        if row.primary_endpoint_id != endpoint.id and str(endpoint.id) not in fallback_ids:
            continue
        profile = profiles_by_revision.setdefault(
            row.profile_revision_id,
            {
                "id": str(row.profile_id),
                "stable_key": row.profile_stable_key,
                "display_name": row.profile_display_name,
                "revision": row.profile_revision,
                "stage_keys": [],
            },
        )
        stage_keys = profile["stage_keys"]
        assert isinstance(stage_keys, list)
        if row.stage_key not in stage_keys:
            stage_keys.append(row.stage_key)
    embedding_revisions = list(
        (
            await session.scalars(
                select(EmbeddingModelRevision)
                .where(
                    EmbeddingModelRevision.workspace_id == principal.workspace_id,
                    EmbeddingModelRevision.endpoint_id == endpoint.id,
                    EmbeddingModelRevision.retired_at.is_(None),
                )
                .order_by(EmbeddingModelRevision.stable_key, EmbeddingModelRevision.revision.desc())
            )
        ).all()
    )
    embedding_usage: list[dict[str, object]] = []
    for revision in embedding_revisions:
        building = await session.scalar(
            select(EmbeddingProjectionBuild.id)
            .where(
                EmbeddingProjectionBuild.workspace_id == principal.workspace_id,
                EmbeddingProjectionBuild.model_revision_id == revision.id,
                EmbeddingProjectionBuild.status == "building",
            )
            .limit(1)
        )
        if revision.active_generation is not None:
            lifecycle = "active"
        elif building is not None:
            lifecycle = "building"
        else:
            continue
        embedding_usage.append(
            {
                "id": str(revision.id),
                "stable_key": revision.stable_key,
                "revision": revision.revision,
                "lifecycle_state": lifecycle,
            }
        )
    if profiles_by_revision or embedding_usage:
        users: list[str] = []
        if profiles_by_revision:
            profile_labels: list[str] = []
            for profile in profiles_by_revision.values():
                stage_keys = profile["stage_keys"]
                assert isinstance(stage_keys, list)
                profile_labels.append(
                    f"{profile['display_name']} ({profile['stable_key']} revision "
                    f"{profile['revision']}, stages "
                    f"{', '.join(str(stage_key) for stage_key in stage_keys)})"
                )
            users.append("active processing profiles " + ", ".join(profile_labels))
        if embedding_usage:
            users.append(
                "embedding model revisions "
                + ", ".join(
                    f"{revision['stable_key']} revision {revision['revision']} "
                    f"({revision['lifecycle_state']})"
                    for revision in embedding_usage
                )
            )
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "model_in_use",
                "message": (
                    "This model is still used by "
                    + " and ".join(users)
                    + "; retire or change those before retiring the model"
                ),
                "processing_profiles": list(profiles_by_revision.values()),
                "embedding_model_revisions": embedding_usage,
            },
        )
    endpoint.lifecycle_state = "retired"
    endpoint.retired_at = datetime.now(UTC)
    endpoint.version += 1
    _audit_configuration(
        session,
        principal=principal,
        action="model.retired",
        subject_type="model_endpoint",
        subject_id=endpoint.id,
        detail={},
    )
    await session.commit()
    return await _endpoint_view(session, endpoint)
