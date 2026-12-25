import uuid
from datetime import datetime
from decimal import Decimal
from typing import Literal

from pgvector.sqlalchemy import Vector
from sqlalchemy import (
    BigInteger,
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    Numeric,
    PrimaryKeyConstraint,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB, UUID
from sqlalchemy.orm import Mapped, mapped_column

from pandary.db.base import (
    Base,
    JsonObject,
    JsonValue,
    TimestampMixin,
    UuidPrimaryKeyMixin,
    WorkspaceScopedMixin,
    json_list_column,
    json_object_column,
)

type DecompositionPolicy = Literal["off", "suggest"]


class ProviderConnection(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "provider_connections"
    __table_args__ = (
        UniqueConstraint("workspace_id", "display_name"),
        CheckConstraint(
            "lifecycle_state IN ('draft', 'tested', 'active', 'retired')",
            name="provider_connection_lifecycle",
        ),
        CheckConstraint(
            "(credential_ciphertext IS NULL AND credential_key_version IS NULL "
            "AND credential_key_id IS NULL AND credential_envelope_version IS NULL) OR "
            "(credential_ciphertext IS NOT NULL AND credential_key_version IS NOT NULL "
            "AND credential_key_id IS NOT NULL AND credential_envelope_version IN (1, 2) "
            "AND credential_key_version = credential_envelope_version)",
            name="provider_connection_credential_envelope",
        ),
    )

    provider_type: Mapped[str] = mapped_column(String(80), nullable=False)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    base_url: Mapped[str | None] = mapped_column(Text)
    project: Mapped[str | None] = mapped_column(String(320))
    location: Mapped[str | None] = mapped_column(String(160))
    auth_strategy: Mapped[str] = mapped_column(String(80), nullable=False)
    credential_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    credential_key_version: Mapped[int | None] = mapped_column(Integer)
    credential_key_id: Mapped[str | None] = mapped_column(String(64))
    credential_envelope_version: Mapped[int | None] = mapped_column(Integer)
    transport_settings: Mapped[JsonObject] = json_object_column()
    budget_policy: Mapped[JsonObject] = json_object_column()
    privacy_notes: Mapped[str | None] = mapped_column(Text)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=60)
    concurrency_limit: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    lifecycle_state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )
    health_state: Mapped[str] = mapped_column(
        String(24), nullable=False, default="unknown", server_default="unknown"
    )
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProviderInvocation(UuidPrimaryKeyMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "provider_invocations"
    __table_args__ = (
        CheckConstraint(
            "state IN ('reserved', 'running', 'succeeded', 'failed', "
            "'outcome_unknown', 'denied', 'expired')",
            name="provider_invocation_state",
        ),
        CheckConstraint(
            "reserved_input_tokens >= 0 AND reserved_output_tokens >= 0 "
            "AND reserved_total_tokens >= 0",
            name="provider_invocation_reserved_tokens",
        ),
        Index(
            "ix_provider_invocations_connection_window",
            "workspace_id",
            "connection_id",
            "reserved_at",
        ),
        Index(
            "ix_provider_invocations_endpoint_window",
            "workspace_id",
            "endpoint_id",
            "reserved_at",
        ),
    )

    connection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("provider_connections.id", ondelete="RESTRICT"),
        nullable=False,
    )
    endpoint_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("model_endpoints.id", ondelete="RESTRICT"), nullable=False
    )
    stage_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("stage_runs.id", ondelete="SET NULL")
    )
    purpose: Mapped[str] = mapped_column(String(80), nullable=False)
    idempotency_key: Mapped[str | None] = mapped_column(String(500))
    state: Mapped[str] = mapped_column(String(24), nullable=False)
    reserved_input_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reserved_output_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    reserved_total_tokens: Mapped[int] = mapped_column(BigInteger, nullable=False)
    actual_input_tokens: Mapped[int | None] = mapped_column(BigInteger)
    actual_output_tokens: Mapped[int | None] = mapped_column(BigInteger)
    actual_total_tokens: Mapped[int | None] = mapped_column(BigInteger)
    reserved_cost: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    actual_cost: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    accounted_cost: Mapped[Decimal | None] = mapped_column(Numeric(18, 8))
    reserved_currency: Mapped[str | None] = mapped_column(String(8))
    actual_currency: Mapped[str | None] = mapped_column(String(8))
    accounted_currency: Mapped[str | None] = mapped_column(String(8))
    policy_snapshot: Mapped[JsonObject] = json_object_column()
    policy_decision: Mapped[JsonObject] = json_object_column()
    usage: Mapped[JsonObject] = json_object_column()
    failure_code: Mapped[str | None] = mapped_column(String(120))
    failure_detail: Mapped[str | None] = mapped_column(Text)
    reserved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    sent_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ModelEndpoint(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "model_endpoints"
    __table_args__ = (
        UniqueConstraint("workspace_id", "display_alias", "revision"),
        CheckConstraint("revision > 0", name="model_endpoint_positive_revision"),
        CheckConstraint(
            "lifecycle_state IN ('draft', 'tested', 'active', 'retired')",
            name="model_endpoint_lifecycle",
        ),
    )

    connection_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("provider_connections.id", ondelete="RESTRICT"),
        nullable=False,
    )
    provider_model_id: Mapped[str] = mapped_column(String(500), nullable=False)
    display_alias: Mapped[str] = mapped_column(String(160), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    api_dialect: Mapped[str] = mapped_column(String(80), nullable=False)
    lifecycle_state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )
    context_limit: Mapped[int | None] = mapped_column(Integer)
    output_limit: Mapped[int | None] = mapped_column(Integer)
    pricing: Mapped[JsonObject] = json_object_column()
    rate_limits: Mapped[JsonObject] = json_object_column()
    reasoning_mapping: Mapped[JsonObject] = json_object_column()
    default_parameters: Mapped[JsonObject] = json_object_column()
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class CapabilityDeclaration(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "capability_declarations"
    __table_args__ = (
        UniqueConstraint("endpoint_id", "capability_key"),
        CheckConstraint(
            "test_status IN ('untested', 'passed', 'failed', 'inconclusive')",
            name="capability_test_status",
        ),
    )

    endpoint_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("model_endpoints.id", ondelete="CASCADE"), nullable=False
    )
    capability_key: Mapped[str] = mapped_column(String(160), nullable=False)
    declared_value: Mapped[JsonValue | None] = mapped_column(JSONB)
    observed_value: Mapped[JsonValue | None] = mapped_column(JSONB)
    effective_value: Mapped[JsonValue | None] = mapped_column(JSONB)
    administrator_override: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )
    test_status: Mapped[str] = mapped_column(
        String(20), nullable=False, default="untested", server_default="untested"
    )
    last_verified_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    test_detail: Mapped[JsonObject] = json_object_column()


class TaskContractRevision(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "task_contract_revisions"
    __table_args__ = (
        UniqueConstraint("workspace_id", "stable_key", "revision"),
        CheckConstraint("revision > 0", name="task_contract_positive_revision"),
    )

    stable_key: Mapped[str] = mapped_column(String(160), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    display_name: Mapped[str] = mapped_column(String(240), nullable=False)
    input_schema: Mapped[JsonObject] = json_object_column()
    output_schema: Mapped[JsonObject] = json_object_column()
    capability_requirements: Mapped[JsonObject] = json_object_column()
    validation_policy: Mapped[JsonObject] = json_object_column()
    resource_policy: Mapped[JsonObject] = json_object_column()
    privacy_class: Mapped[str] = mapped_column(String(80), nullable=False, default="private")
    partial_output_useful: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ModelRole(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "model_roles"
    __table_args__ = (UniqueConstraint("workspace_id", "stable_key"),)

    stable_key: Mapped[str] = mapped_column(String(160), nullable=False)
    display_name: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)


class ModelRoleRevision(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "model_role_revisions"
    __table_args__ = (
        UniqueConstraint("role_id", "revision"),
        CheckConstraint("revision > 0", name="model_role_positive_revision"),
        CheckConstraint(
            "lifecycle_state IN ('draft', 'tested', 'active', 'retired')",
            name="model_role_lifecycle",
        ),
    )

    role_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("model_roles.id", ondelete="CASCADE"), nullable=False
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    primary_endpoint_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("model_endpoints.id", ondelete="RESTRICT"), nullable=False
    )
    fallback_endpoint_ids: Mapped[list[object]] = json_list_column()
    lifecycle_state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ToolDefinitionRevision(UuidPrimaryKeyMixin, TimestampMixin, Base):
    __tablename__ = "tool_definition_revisions"
    __table_args__ = (
        UniqueConstraint("stable_name", "revision"),
        CheckConstraint("revision > 0", name="tool_definition_positive_revision"),
    )

    stable_name: Mapped[str] = mapped_column(String(160), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    description: Mapped[str] = mapped_column(Text, nullable=False)
    input_schema: Mapped[JsonObject] = json_object_column()
    output_schema: Mapped[JsonObject] = json_object_column()
    privacy_class: Mapped[str] = mapped_column(String(80), nullable=False)
    adapter_requirements: Mapped[JsonObject] = json_object_column()
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ToolConnection(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "tool_connections"
    __table_args__ = (
        UniqueConstraint("workspace_id", "display_name"),
        CheckConstraint(
            "lifecycle_state IN ('draft', 'tested', 'active', 'retired')",
            name="tool_connection_lifecycle",
        ),
        CheckConstraint(
            "(credential_ciphertext IS NULL AND credential_key_version IS NULL "
            "AND credential_key_id IS NULL AND credential_envelope_version IS NULL) OR "
            "(credential_ciphertext IS NOT NULL AND credential_key_version IS NOT NULL "
            "AND credential_key_id IS NOT NULL AND credential_envelope_version IN (1, 2) "
            "AND credential_key_version = credential_envelope_version)",
            name="tool_connection_credential_envelope",
        ),
    )

    adapter_type: Mapped[str] = mapped_column(String(120), nullable=False)
    display_name: Mapped[str] = mapped_column(String(160), nullable=False)
    endpoint: Mapped[str | None] = mapped_column(Text)
    credential_ciphertext: Mapped[bytes | None] = mapped_column(LargeBinary)
    credential_key_version: Mapped[int | None] = mapped_column(Integer)
    credential_key_id: Mapped[str | None] = mapped_column(String(64))
    credential_envelope_version: Mapped[int | None] = mapped_column(Integer)
    options: Mapped[JsonObject] = json_object_column()
    rate_limits: Mapped[JsonObject] = json_object_column()
    cache_policy: Mapped[JsonObject] = json_object_column()
    attribution_requirements: Mapped[str | None] = mapped_column(Text)
    privacy_notes: Mapped[str | None] = mapped_column(Text)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1, server_default="1")
    lifecycle_state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )
    health_state: Mapped[str] = mapped_column(
        String(24), nullable=False, default="unknown", server_default="unknown"
    )
    last_tested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ToolPolicyRevision(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "tool_policy_revisions"
    __table_args__ = (
        UniqueConstraint("workspace_id", "stable_key", "revision"),
        CheckConstraint("revision > 0", name="tool_policy_positive_revision"),
        CheckConstraint(
            "lifecycle_state IN ('draft', 'tested', 'active', 'retired')",
            name="tool_policy_lifecycle",
        ),
    )

    stable_key: Mapped[str] = mapped_column(String(160), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    display_name: Mapped[str] = mapped_column(String(240), nullable=False)
    maximum_calls: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    maximum_wall_time_ms: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    maximum_input_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    maximum_output_bytes: Mapped[int] = mapped_column(BigInteger, nullable=False, default=0)
    maximum_estimated_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    permitted_domains: Mapped[list[object]] = json_list_column()
    privacy_rules: Mapped[JsonObject] = json_object_column()
    lifecycle_state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ToolPolicyGrant(WorkspaceScopedMixin, Base):
    __tablename__ = "tool_policy_grants"
    __table_args__ = (
        PrimaryKeyConstraint("policy_revision_id", "tool_definition_revision_id"),
        CheckConstraint(
            "execution_mode IN ('automatic', 'explicit_request', 'test_lab_only', 'denied')",
            name="tool_grant_execution_mode",
        ),
    )

    policy_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tool_policy_revisions.id", ondelete="CASCADE"),
        nullable=False,
    )
    tool_definition_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tool_definition_revisions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    tool_connection_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tool_connections.id", ondelete="RESTRICT")
    )
    execution_mode: Mapped[Literal["automatic", "explicit_request", "test_lab_only", "denied"]] = (
        mapped_column(String(24), nullable=False, default="denied", server_default="denied")
    )
    overrides: Mapped[JsonObject] = json_object_column()


class ProcessingProfile(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "processing_profiles"
    __table_args__ = (
        UniqueConstraint("workspace_id", "stable_key"),
        Index(
            "uq_processing_profiles_workspace_capture_default",
            "workspace_id",
            unique=True,
            postgresql_where=text("is_capture_default"),
        ),
    )

    stable_key: Mapped[str] = mapped_column(String(160), nullable=False)
    display_name: Mapped[str] = mapped_column(String(240), nullable=False)
    description: Mapped[str | None] = mapped_column(Text)
    is_capture_default: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=False, server_default="false"
    )


class ProcessingProfileRevision(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "processing_profile_revisions"
    __table_args__ = (
        UniqueConstraint("profile_id", "revision"),
        CheckConstraint(
            "execution_mode IN ('provider', 'passive')", name="processing_profile_execution_mode"
        ),
        CheckConstraint("revision > 0", name="processing_profile_positive_revision"),
        CheckConstraint(
            "execution_policy IN ('unified', 'decomposed', 'adaptive')",
            name="processing_profile_execution_policy",
        ),
        CheckConstraint(
            "decomposition_policy IN ('off', 'suggest')",
            name="processing_profile_decomposition_policy",
        ),
        CheckConstraint(
            "lifecycle_state IN ('draft', 'tested', 'active', 'retired')",
            name="processing_profile_lifecycle",
        ),
    )

    profile_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("processing_profiles.id", ondelete="CASCADE"), nullable=False
    )
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    execution_mode: Mapped[Literal["provider", "passive"]] = mapped_column(
        String(16), nullable=False, default="provider", server_default="provider"
    )
    execution_policy: Mapped[str] = mapped_column(String(24), nullable=False)
    decomposition_policy: Mapped[DecompositionPolicy] = mapped_column(
        String(16), nullable=False, default="suggest", server_default="suggest"
    )
    lifecycle_state: Mapped[str] = mapped_column(
        String(16), nullable=False, default="draft", server_default="draft"
    )
    resource_policy: Mapped[JsonObject] = json_object_column()
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ProcessingStageRevision(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "processing_stage_revisions"
    __table_args__ = (
        UniqueConstraint("profile_revision_id", "position"),
        CheckConstraint("position >= 0", name="processing_stage_position"),
        CheckConstraint("maximum_attempts > 0", name="processing_stage_attempts"),
    )

    profile_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("processing_profile_revisions.id", ondelete="CASCADE"),
        nullable=False,
    )
    role_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("model_role_revisions.id", ondelete="RESTRICT"),
        nullable=True,
    )
    tool_policy_revision_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tool_policy_revisions.id", ondelete="RESTRICT")
    )
    stable_key: Mapped[str] = mapped_column(String(160), nullable=False)
    position: Mapped[int] = mapped_column(Integer, nullable=False)
    reasoning_preset: Mapped[str] = mapped_column(String(24), nullable=False, default="balanced")
    prompt_revision: Mapped[str] = mapped_column(String(80), nullable=False)
    schema_revision: Mapped[str] = mapped_column(String(80), nullable=False)
    timeout_seconds: Mapped[int] = mapped_column(Integer, nullable=False, default=90)
    maximum_attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=2)
    stage_policy: Mapped[JsonObject] = json_object_column()


class StageTask(WorkspaceScopedMixin, Base):
    __tablename__ = "stage_tasks"
    __table_args__ = (PrimaryKeyConstraint("stage_revision_id", "task_contract_revision_id"),)

    stage_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("processing_stage_revisions.id", ondelete="CASCADE"),
        nullable=False,
    )
    task_contract_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("task_contract_revisions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    position: Mapped[int] = mapped_column(Integer, nullable=False, default=0)


class ProcessingRun(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "processing_runs"
    __table_args__ = (
        UniqueConstraint("workspace_id", "idempotency_key"),
        CheckConstraint(
            "state IN ('pending', 'runnable', 'running', 'succeeded', 'partially_succeeded', "
            "'retry_wait', 'waiting_external', 'needs_review', 'failed_permanent', "
            "'cancelled', 'superseded')",
            name="processing_run_state",
        ),
        Index("ix_processing_runs_workspace_state", "workspace_id", "state"),
        Index(
            "ix_processing_runs_workspace_created_at",
            "workspace_id",
            text("created_at DESC"),
            text("id DESC"),
        ),
        Index(
            "ix_processing_runs_focus_review_latest",
            "workspace_id",
            "observation_id",
            text("input_manifest ->> 'source'"),
            text("input_manifest ->> 'target_node_id'"),
            text("created_at DESC"),
            text("id DESC"),
            postgresql_where=text(
                "observation_id IS NOT NULL "
                "AND input_manifest ->> 'source' IN ('ingestion', 'node_process', 'rerun')"
            ),
        ),
    )

    profile_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("processing_profile_revisions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    observation_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("observations.id", ondelete="SET NULL")
    )
    ingestion_entry_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("ingestion_entries.id", ondelete="SET NULL")
    )
    requested_by_account_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("accounts.id", ondelete="RESTRICT"), nullable=False
    )
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    state: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending", server_default="pending"
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    input_manifest: Mapped[JsonObject] = json_object_column()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_code: Mapped[str | None] = mapped_column(String(120))
    failure_detail: Mapped[str | None] = mapped_column(Text)


class ProcessingRunCommand(UuidPrimaryKeyMixin, WorkspaceScopedMixin, Base):
    """Out-of-band commands deliberately avoid a FK lock on a running job row."""

    __tablename__ = "processing_run_commands"
    __table_args__ = (
        UniqueConstraint(
            "workspace_id",
            "processing_run_id",
            "command_type",
            name="uq_run_commands_workspace_run_type",
        ),
        CheckConstraint("command_type IN ('cancel')", name="processing_run_command_type"),
        Index("ix_processing_run_commands_run", "workspace_id", "processing_run_id"),
    )

    processing_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    command_type: Mapped[str] = mapped_column(String(24), nullable=False)
    requested_by_account_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    reason: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class ProcessingRunLease(WorkspaceScopedMixin, Base):
    """Crash-expiring execution ownership without a FK to the locked run row."""

    __tablename__ = "processing_run_leases"
    __table_args__ = (Index("ix_processing_run_leases_expiry", "lease_until"),)

    processing_run_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), primary_key=True)
    owner_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    acquired_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    lease_until: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)


class StageRun(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "stage_runs"
    __table_args__ = (
        UniqueConstraint("processing_run_id", "stage_revision_id", "attempt"),
        CheckConstraint("attempt > 0", name="stage_run_positive_attempt"),
        CheckConstraint("retry_generation >= 0", name="stage_run_retry_generation"),
        CheckConstraint(
            "state IN ('pending', 'runnable', 'running', 'succeeded', 'partially_succeeded', "
            "'retry_wait', 'waiting_external', 'needs_review', 'failed_permanent', "
            "'cancelled', 'superseded')",
            name="stage_run_state",
        ),
        Index("ix_stage_runs_runnable", "state", "available_at", "priority"),
    )

    processing_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("processing_runs.id", ondelete="CASCADE"), nullable=False
    )
    stage_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("processing_stage_revisions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    endpoint_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("model_endpoints.id", ondelete="RESTRICT"), nullable=True
    )
    attempt: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    retry_generation: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    state: Mapped[str] = mapped_column(
        String(24), nullable=False, default="pending", server_default="pending"
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False, unique=True)
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    latency_ms: Mapped[int | None] = mapped_column(BigInteger)
    usage: Mapped[JsonObject] = json_object_column()
    estimated_cost: Mapped[Decimal | None] = mapped_column(Numeric(14, 6))
    validation_report: Mapped[JsonObject] = json_object_column()
    failure_code: Mapped[str | None] = mapped_column(String(120))
    failure_detail: Mapped[str | None] = mapped_column(Text)


class Artifact(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "artifacts"
    __table_args__ = (
        UniqueConstraint("stage_run_id", "artifact_type", "revision"),
        CheckConstraint("revision > 0", name="artifact_positive_revision"),
        CheckConstraint("octet_length(content_checksum) = 64", name="artifact_checksum_length"),
    )

    stage_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("stage_runs.id", ondelete="CASCADE"), nullable=False
    )
    artifact_type: Mapped[str] = mapped_column(String(160), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    content: Mapped[JsonValue] = mapped_column(JSONB, nullable=False)
    content_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    schema_revision: Mapped[str] = mapped_column(String(80), nullable=False)
    is_valid: Mapped[bool] = mapped_column(Boolean, nullable=False)
    validation_report: Mapped[JsonObject] = json_object_column()


class OutboxEvent(UuidPrimaryKeyMixin, Base):
    __tablename__ = "outbox_events"
    __table_args__ = (
        UniqueConstraint("event_key"),
        CheckConstraint(
            "state IN ('pending', 'publishing', 'published', 'completed', "
            "'retry_wait', 'dead_letter')",
            name="outbox_state",
        ),
        CheckConstraint("retry_generation >= 0", name="outbox_retry_generation"),
        Index("ix_outbox_events_dispatch", "state", "available_at", "priority"),
        Index(
            "ix_outbox_events_workspace_created_at",
            "workspace_id",
            text("created_at DESC"),
            text("id DESC"),
        ),
    )

    workspace_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("workspaces.id", ondelete="CASCADE"), nullable=False
    )
    event_key: Mapped[str] = mapped_column(String(240), nullable=False)
    topic: Mapped[str] = mapped_column(String(160), nullable=False)
    aggregate_type: Mapped[str] = mapped_column(String(80), nullable=False)
    aggregate_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    payload: Mapped[JsonObject] = json_object_column()
    state: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", server_default="pending"
    )
    priority: Mapped[int] = mapped_column(Integer, nullable=False, default=100)
    attempts: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    retry_generation: Mapped[int] = mapped_column(
        Integer, nullable=False, default=0, server_default="0"
    )
    current_delivery_attempt_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    available_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )
    locked_until: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_error_code: Mapped[str | None] = mapped_column(String(120))
    last_error: Mapped[str | None] = mapped_column(Text)
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True), nullable=False, server_default=text("CURRENT_TIMESTAMP")
    )


class OutboxDeliveryAttempt(UuidPrimaryKeyMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "outbox_delivery_attempts"
    __table_args__ = (
        UniqueConstraint(
            "outbox_event_id",
            "retry_generation",
            "attempt_number",
            name="uq_outbox_attempt_event_generation_number",
        ),
        CheckConstraint("retry_generation >= 0", name="outbox_attempt_retry_generation"),
        CheckConstraint("attempt_number > 0", name="outbox_attempt_positive_number"),
        CheckConstraint(
            "state IN ('claimed', 'published', 'running', 'succeeded', 'failed', "
            "'interrupted', 'superseded')",
            name="outbox_attempt_state",
        ),
        Index(
            "ix_outbox_delivery_attempts_event",
            "workspace_id",
            "outbox_event_id",
            "retry_generation",
            "attempt_number",
        ),
    )

    outbox_event_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("outbox_events.id", ondelete="CASCADE"), nullable=False
    )
    retry_generation: Mapped[int] = mapped_column(Integer, nullable=False)
    attempt_number: Mapped[int] = mapped_column(Integer, nullable=False)
    state: Mapped[str] = mapped_column(String(20), nullable=False)
    failure_code: Mapped[str | None] = mapped_column(String(120))
    failure_detail: Mapped[str | None] = mapped_column(Text)
    claimed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    published_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ToolRun(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "tool_runs"
    __table_args__ = (
        UniqueConstraint("workspace_id", "idempotency_key"),
        CheckConstraint(
            "state IN ('pending', 'running', 'succeeded', 'failed', 'denied', 'cancelled')",
            name="tool_run_state",
        ),
        Index("ix_tool_runs_stage", "stage_run_id", "started_at"),
    )

    stage_run_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("stage_runs.id", ondelete="SET NULL")
    )
    tool_definition_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tool_definition_revisions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    tool_connection_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tool_connections.id", ondelete="RESTRICT")
    )
    policy_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        ForeignKey("tool_policy_revisions.id", ondelete="RESTRICT"),
        nullable=False,
    )
    idempotency_key: Mapped[str] = mapped_column(String(200), nullable=False)
    state: Mapped[str] = mapped_column(
        String(20), nullable=False, default="pending", server_default="pending"
    )
    arguments_redacted: Mapped[JsonObject] = json_object_column()
    arguments_hash: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    cache_status: Mapped[str] = mapped_column(
        String(24), nullable=False, default="miss", server_default="miss"
    )
    usage: Mapped[JsonObject] = json_object_column()
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_code: Mapped[str | None] = mapped_column(String(120))
    failure_detail: Mapped[str | None] = mapped_column(Text)


class ExternalEvidenceArtifact(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "external_evidence_artifacts"
    __table_args__ = (
        UniqueConstraint("workspace_id", "content_checksum"),
        CheckConstraint(
            "retention_class IN ('cache', 'short', 'catalogue', 'preserved')",
            name="external_evidence_retention",
        ),
        Index("ix_external_evidence_source", "source_adapter", "source_record_id"),
    )

    tool_run_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True), ForeignKey("tool_runs.id", ondelete="CASCADE"), nullable=False
    )
    source_adapter: Mapped[str] = mapped_column(String(120), nullable=False)
    source_record_id: Mapped[str | None] = mapped_column(String(1000))
    source_url: Mapped[str | None] = mapped_column(Text)
    retrieved_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), nullable=False)
    content_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    normalized_result: Mapped[JsonValue] = mapped_column(JSONB, nullable=False)
    evidence_excerpt: Mapped[str | None] = mapped_column(Text)
    attribution: Mapped[str | None] = mapped_column(Text)
    retention_class: Mapped[str] = mapped_column(
        String(24), nullable=False, default="short", server_default="short"
    )
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EmbeddingModelRevision(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "embedding_model_revisions"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        UniqueConstraint("workspace_id", "stable_key", "revision"),
        CheckConstraint("dimensions > 0", name="embedding_dimensions"),
        CheckConstraint("revision > 0", name="embedding_model_positive_revision"),
        CheckConstraint(
            "modality IN ('text', 'image', 'multimodal')", name="embedding_model_modality"
        ),
        CheckConstraint(
            "distance_metric IN ('cosine', 'inner_product', 'l2')",
            name="embedding_distance_metric",
        ),
    )

    stable_key: Mapped[str] = mapped_column(String(160), nullable=False)
    revision: Mapped[int] = mapped_column(Integer, nullable=False)
    endpoint_id: Mapped[uuid.UUID | None] = mapped_column(
        UUID(as_uuid=True), ForeignKey("model_endpoints.id", ondelete="SET NULL")
    )
    model_identifier: Mapped[str] = mapped_column(String(500), nullable=False)
    modality: Mapped[str] = mapped_column(String(24), nullable=False)
    dimensions: Mapped[int] = mapped_column(Integer, nullable=False)
    normalized: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True)
    distance_metric: Mapped[str] = mapped_column(String(24), nullable=False)
    license_metadata: Mapped[JsonObject] = json_object_column()
    active_generation: Mapped[int | None] = mapped_column(Integer)
    activated_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    retired_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class EmbeddingProjectionBuild(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "embedding_projection_builds"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        UniqueConstraint("workspace_id", "generation"),
        UniqueConstraint("model_revision_id", "generation"),
        ForeignKeyConstraint(
            ["workspace_id", "model_revision_id"],
            ["embedding_model_revisions.workspace_id", "embedding_model_revisions.id"],
            name="fk_embedding_projection_builds_workspace_revision",
            ondelete="RESTRICT",
        ),
        CheckConstraint("generation > 0", name="embedding_build_positive_generation"),
        CheckConstraint("operation IN ('activate', 'rebuild')", name="embedding_build_operation"),
        CheckConstraint(
            "status IN ('building', 'serving', 'failed', 'retired', 'superseded')",
            name="embedding_build_status",
        ),
        CheckConstraint("expected_nodes >= 0", name="embedding_build_expected_nodes"),
        CheckConstraint("completed_nodes >= 0", name="embedding_build_completed_nodes"),
        CheckConstraint("failed_nodes >= 0", name="embedding_build_failed_nodes"),
        CheckConstraint(
            "completed_nodes + failed_nodes <= expected_nodes",
            name="embedding_build_accounting",
        ),
        Index(
            "uq_embedding_projection_builds_revision_building",
            "model_revision_id",
            unique=True,
            postgresql_where=text("status = 'building'"),
        ),
        Index(
            "ix_embedding_projection_builds_workspace_status",
            "workspace_id",
            "status",
        ),
    )

    model_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    generation: Mapped[int] = mapped_column(Integer, nullable=False)
    operation: Mapped[str] = mapped_column(String(16), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    expected_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    completed_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failed_nodes: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    progress_known: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    purged_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_detail: Mapped[str | None] = mapped_column(Text)


class EmbeddingProjectionBuildNode(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "embedding_projection_build_nodes"
    __table_args__ = (
        UniqueConstraint("build_id", "node_id"),
        ForeignKeyConstraint(
            ["workspace_id", "build_id"],
            ["embedding_projection_builds.workspace_id", "embedding_projection_builds.id"],
            name="fk_embedding_projection_build_nodes_workspace_build",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            name="fk_embedding_projection_build_nodes_workspace_node",
            ondelete="CASCADE",
        ),
        CheckConstraint("source_version > 0", name="embedding_build_node_source_version"),
        CheckConstraint(
            "status IN ('pending', 'completed', 'failed')",
            name="embedding_build_node_status",
        ),
        Index(
            "ix_embedding_projection_build_nodes_build_status",
            "build_id",
            "status",
        ),
    )

    build_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    node_id: Mapped[uuid.UUID] = mapped_column(UUID(as_uuid=True), nullable=False)
    source_version: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, default="pending")
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    failure_detail: Mapped[str | None] = mapped_column(Text)


class Embedding(UuidPrimaryKeyMixin, TimestampMixin, WorkspaceScopedMixin, Base):
    __tablename__ = "embeddings"
    __table_args__ = (
        CheckConstraint("num_nonnulls(node_id, media_asset_id) = 1", name="embedding_one_subject"),
        CheckConstraint("octet_length(source_checksum) = 64", name="embedding_checksum_length"),
        UniqueConstraint(
            "model_revision_id",
            "node_id",
            "media_asset_id",
            "source_checksum",
            "index_generation",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "model_revision_id"],
            ["embedding_model_revisions.workspace_id", "embedding_model_revisions.id"],
            name="fk_embeddings_workspace_revision",
            ondelete="RESTRICT",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "node_id"],
            ["nodes.workspace_id", "nodes.id"],
            name="fk_embeddings_workspace_node",
            ondelete="CASCADE",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "media_asset_id"],
            ["media_assets.workspace_id", "media_assets.id"],
            name="fk_embeddings_workspace_media",
            ondelete="CASCADE",
        ),
        Index("ix_embeddings_node", "node_id", "model_revision_id"),
        Index("ix_embeddings_media", "media_asset_id", "model_revision_id"),
        Index(
            "uq_embeddings_node_generation_subject",
            "model_revision_id",
            "index_generation",
            "node_id",
            unique=True,
            postgresql_where=text("node_id IS NOT NULL"),
        ),
        Index(
            "uq_embeddings_media_generation_subject",
            "model_revision_id",
            "index_generation",
            "media_asset_id",
            unique=True,
            postgresql_where=text("media_asset_id IS NOT NULL"),
        ),
    )

    model_revision_id: Mapped[uuid.UUID] = mapped_column(
        UUID(as_uuid=True),
        nullable=False,
    )
    node_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    media_asset_id: Mapped[uuid.UUID | None] = mapped_column(UUID(as_uuid=True))
    source_checksum: Mapped[str] = mapped_column(String(64), nullable=False)
    vector: Mapped[list[float]] = mapped_column(Vector(), nullable=False)
    index_generation: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    is_active: Mapped[bool] = mapped_column(
        Boolean, nullable=False, default=True, server_default="true"
    )
