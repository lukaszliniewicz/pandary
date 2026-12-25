import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, HTTPException, status
from pydantic import BaseModel, Field
from sqlalchemy import func, select

from pandary.ai.capabilities import merge_requirements, requirement_failures
from pandary.db.models import (
    AuditEvent,
    CapabilityDeclaration,
    ModelEndpoint,
    ModelRole,
    ModelRoleRevision,
    ProcessingProfile,
    ProcessingProfileRevision,
    ProcessingStageRevision,
    StageTask,
    TaskContractRevision,
    ToolPolicyRevision,
    Workspace,
)
from pandary.db.models.processing import DecompositionPolicy
from pandary.dependencies import AdminCsrfPrincipal, AdminPrincipal, DatabaseSession

roles_router = APIRouter(prefix="/model-roles", tags=["processing configuration"])
tasks_router = APIRouter(prefix="/task-contracts", tags=["processing configuration"])
profiles_router = APIRouter(prefix="/processing-profiles", tags=["processing configuration"])


class ModelRoleCreate(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    stable_key: str = Field(min_length=1, max_length=160)
    display_name: str = Field(min_length=1, max_length=240)
    description: str | None = None


class RoleRevisionCreate(BaseModel):
    primary_endpoint_id: uuid.UUID
    fallback_endpoint_ids: list[uuid.UUID] = Field(default_factory=list, max_length=10)


class RoleRevisionView(BaseModel):
    id: uuid.UUID
    revision: int
    primary_endpoint_id: uuid.UUID
    fallback_endpoint_ids: list[uuid.UUID]
    lifecycle_state: str
    activated_at: datetime | None
    retired_at: datetime | None
    created_at: datetime


class ModelRoleView(BaseModel):
    id: uuid.UUID
    key: str
    display_name: str
    description: str | None
    revisions: list[RoleRevisionView]


class TaskContractView(BaseModel):
    id: uuid.UUID
    key: str
    revision: int
    display_name: str
    input_schema: dict[str, object]
    output_schema: dict[str, object]
    capability_requirements: dict[str, object]
    validation_policy: dict[str, object]
    resource_policy: dict[str, object]
    privacy_class: str
    partial_output_useful: bool


class ProfileStageInput(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    stable_key: str = Field(min_length=1, max_length=160)
    role_revision_id: uuid.UUID | None = None
    task_contract_keys: list[str] = Field(min_length=1, max_length=20)
    tool_policy_revision_id: uuid.UUID | None = None
    reasoning_preset: str = Field(default="balanced", min_length=1, max_length=24)
    prompt_revision: str = Field(default="v1", min_length=1, max_length=80)
    schema_revision: str = Field(default="v1", min_length=1, max_length=80)
    timeout_seconds: int = Field(default=90, ge=1, le=900)
    maximum_attempts: int = Field(default=2, ge=1, le=10)
    stage_policy: dict[str, object] = Field(default_factory=dict)


class ProcessingProfileCreate(BaseModel):
    id: uuid.UUID = Field(default_factory=uuid.uuid7)
    stable_key: str = Field(min_length=1, max_length=160)
    display_name: str = Field(min_length=1, max_length=240)
    description: str | None = None
    execution_mode: Literal["provider", "passive"] = "provider"
    execution_policy: Literal["unified", "decomposed", "adaptive"]
    decomposition_policy: DecompositionPolicy = "suggest"
    resource_policy: dict[str, object] = Field(default_factory=dict)
    document_support: bool = True
    stages: list[ProfileStageInput] = Field(min_length=1, max_length=20)


class ProcessingProfileRevisionCreate(BaseModel):
    execution_mode: Literal["provider", "passive"] = "provider"
    execution_policy: Literal["unified", "decomposed", "adaptive"]
    decomposition_policy: DecompositionPolicy = "suggest"
    resource_policy: dict[str, object] = Field(default_factory=dict)
    document_support: bool = True
    stages: list[ProfileStageInput] = Field(min_length=1, max_length=20)


class ProfileStageView(BaseModel):
    id: uuid.UUID
    key: str
    position: int
    role_revision_id: uuid.UUID | None = None
    task_contracts: list[TaskContractView]
    tool_policy_revision_id: uuid.UUID | None
    reasoning_preset: str
    prompt_revision: str
    schema_revision: str
    timeout_seconds: int
    maximum_attempts: int
    stage_policy: dict[str, object]


class ProcessingProfileRevisionView(BaseModel):
    id: uuid.UUID
    revision: int
    execution_mode: Literal["provider", "passive"]
    execution_policy: str
    decomposition_policy: DecompositionPolicy
    lifecycle_state: str
    resource_policy: dict[str, object]
    stages: list[ProfileStageView]
    activated_at: datetime | None
    retired_at: datetime | None
    created_at: datetime


class ProcessingProfileView(BaseModel):
    id: uuid.UUID
    key: str
    display_name: str
    description: str | None
    is_capture_default: bool
    revisions: list[ProcessingProfileRevisionView]


class ConfigurationIssue(BaseModel):
    stage_key: str
    endpoint_id: uuid.UUID | None = None
    detail: str


class ConfigurationTestResult(BaseModel):
    valid: bool
    issues: list[ConfigurationIssue]
    document_ready: bool = True
    document_issues: list[ConfigurationIssue] = Field(default_factory=list)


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


def _parse_endpoint_ids(values: list[object]) -> list[uuid.UUID]:
    parsed: list[uuid.UUID] = []
    for value in values:
        try:
            parsed.append(uuid.UUID(str(value)))
        except ValueError:
            continue
    return parsed


def _role_revision_view(revision: ModelRoleRevision) -> RoleRevisionView:
    return RoleRevisionView(
        id=revision.id,
        revision=revision.revision,
        primary_endpoint_id=revision.primary_endpoint_id,
        fallback_endpoint_ids=_parse_endpoint_ids(revision.fallback_endpoint_ids),
        lifecycle_state=revision.lifecycle_state,
        activated_at=revision.activated_at,
        retired_at=revision.retired_at,
        created_at=revision.created_at,
    )


async def _role_view(session: DatabaseSession, role: ModelRole) -> ModelRoleView:
    revisions = (
        await session.scalars(
            select(ModelRoleRevision)
            .where(
                ModelRoleRevision.workspace_id == role.workspace_id,
                ModelRoleRevision.role_id == role.id,
            )
            .order_by(ModelRoleRevision.revision.desc())
        )
    ).all()
    return ModelRoleView(
        id=role.id,
        key=role.stable_key,
        display_name=role.display_name,
        description=role.description,
        revisions=[_role_revision_view(revision) for revision in revisions],
    )


def _task_view(task: TaskContractRevision) -> TaskContractView:
    return TaskContractView(
        id=task.id,
        key=task.stable_key,
        revision=task.revision,
        display_name=task.display_name,
        input_schema=task.input_schema,
        output_schema=task.output_schema,
        capability_requirements=task.capability_requirements,
        validation_policy=task.validation_policy,
        resource_policy=task.resource_policy,
        privacy_class=task.privacy_class,
        partial_output_useful=task.partial_output_useful,
    )


async def _load_role(
    session: DatabaseSession, workspace_id: uuid.UUID, role_id: uuid.UUID
) -> ModelRole:
    role = await session.scalar(
        select(ModelRole).where(ModelRole.id == role_id, ModelRole.workspace_id == workspace_id)
    )
    if role is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Model role not found")
    return role


async def _load_role_revision(
    session: DatabaseSession, workspace_id: uuid.UUID, revision_id: uuid.UUID
) -> ModelRoleRevision:
    revision = await session.scalar(
        select(ModelRoleRevision).where(
            ModelRoleRevision.id == revision_id,
            ModelRoleRevision.workspace_id == workspace_id,
        )
    )
    if revision is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Model role revision not found"
        )
    return revision


async def _load_endpoint(
    session: DatabaseSession, workspace_id: uuid.UUID, endpoint_id: uuid.UUID
) -> ModelEndpoint:
    endpoint = await session.scalar(
        select(ModelEndpoint).where(
            ModelEndpoint.id == endpoint_id,
            ModelEndpoint.workspace_id == workspace_id,
        )
    )
    if endpoint is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Model endpoint not found"
        )
    return endpoint


async def _load_profile(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    profile_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> ProcessingProfile:
    statement = select(ProcessingProfile).where(
        ProcessingProfile.id == profile_id,
        ProcessingProfile.workspace_id == workspace_id,
    )
    if for_update:
        statement = statement.with_for_update()
    profile = await session.scalar(statement)
    if profile is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND, detail="Processing profile not found"
        )
    return profile


async def _load_profile_revision(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    revision_id: uuid.UUID,
    *,
    for_update: bool = False,
) -> ProcessingProfileRevision:
    statement = select(ProcessingProfileRevision).where(
        ProcessingProfileRevision.id == revision_id,
        ProcessingProfileRevision.workspace_id == workspace_id,
    )
    if for_update:
        statement = statement.with_for_update()
    revision = await session.scalar(statement)
    if revision is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Processing profile revision not found",
        )
    return revision


async def _latest_task(
    session: DatabaseSession, workspace_id: uuid.UUID, stable_key: str
) -> TaskContractRevision:
    task = await session.scalar(
        select(TaskContractRevision)
        .where(
            TaskContractRevision.workspace_id == workspace_id,
            TaskContractRevision.stable_key == stable_key,
            TaskContractRevision.activated_at.is_not(None),
            TaskContractRevision.retired_at.is_(None),
        )
        .order_by(TaskContractRevision.revision.desc())
        .limit(1)
    )
    if task is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=f"Unknown active task contract: {stable_key}",
        )
    return task


async def _stage_view(session: DatabaseSession, stage: ProcessingStageRevision) -> ProfileStageView:
    tasks = list(
        (
            await session.scalars(
                select(TaskContractRevision)
                .join(StageTask, StageTask.task_contract_revision_id == TaskContractRevision.id)
                .where(
                    StageTask.workspace_id == stage.workspace_id,
                    TaskContractRevision.workspace_id == stage.workspace_id,
                    StageTask.stage_revision_id == stage.id,
                )
                .order_by(StageTask.position)
            )
        ).all()
    )
    return ProfileStageView(
        id=stage.id,
        key=stage.stable_key,
        position=stage.position,
        role_revision_id=stage.role_revision_id,
        task_contracts=[_task_view(task) for task in tasks],
        tool_policy_revision_id=stage.tool_policy_revision_id,
        reasoning_preset=stage.reasoning_preset,
        prompt_revision=stage.prompt_revision,
        schema_revision=stage.schema_revision,
        timeout_seconds=stage.timeout_seconds,
        maximum_attempts=stage.maximum_attempts,
        stage_policy=stage.stage_policy,
    )


async def _profile_revision_view(
    session: DatabaseSession, revision: ProcessingProfileRevision
) -> ProcessingProfileRevisionView:
    stages = (
        await session.scalars(
            select(ProcessingStageRevision)
            .where(
                ProcessingStageRevision.workspace_id == revision.workspace_id,
                ProcessingStageRevision.profile_revision_id == revision.id,
            )
            .order_by(ProcessingStageRevision.position)
        )
    ).all()
    return ProcessingProfileRevisionView(
        id=revision.id,
        revision=revision.revision,
        execution_mode=revision.execution_mode,
        execution_policy=revision.execution_policy,
        decomposition_policy=revision.decomposition_policy,
        lifecycle_state=revision.lifecycle_state,
        resource_policy=revision.resource_policy,
        stages=[await _stage_view(session, stage) for stage in stages],
        activated_at=revision.activated_at,
        retired_at=revision.retired_at,
        created_at=revision.created_at,
    )


async def _profile_view(
    session: DatabaseSession, profile: ProcessingProfile
) -> ProcessingProfileView:
    revisions = (
        await session.scalars(
            select(ProcessingProfileRevision)
            .where(
                ProcessingProfileRevision.workspace_id == profile.workspace_id,
                ProcessingProfileRevision.profile_id == profile.id,
            )
            .order_by(ProcessingProfileRevision.revision.desc())
        )
    ).all()
    return ProcessingProfileView(
        id=profile.id,
        key=profile.stable_key,
        display_name=profile.display_name,
        description=profile.description,
        is_capture_default=profile.is_capture_default,
        revisions=[await _profile_revision_view(session, revision) for revision in revisions],
    )


async def _lock_workspace(session: DatabaseSession, workspace_id: uuid.UUID) -> None:
    """Serialize capture-default changes even when a workspace has no default yet."""

    workspace = await session.scalar(
        select(Workspace).where(Workspace.id == workspace_id).with_for_update()
    )
    if workspace is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Workspace not found")


async def _create_profile_revision(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    profile: ProcessingProfile,
    revision_number: int,
    request: ProcessingProfileRevisionCreate,
) -> ProcessingProfileRevision:
    ordinary_stages = [stage for stage in request.stages if stage.stable_key != "document_extract"]
    explicit_document_stages = [
        stage for stage in request.stages if stage.stable_key == "document_extract"
    ]
    if len({stage.stable_key for stage in request.stages}) != len(request.stages):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Stage keys must be unique within a profile revision",
        )
    if not ordinary_stages:
        raise HTTPException(status_code=422, detail="Profile needs an ordinary stage")
    if explicit_document_stages and not request.document_support:
        raise HTTPException(status_code=422, detail="document_extract requires document support")
    explicit_document = explicit_document_stages[0] if explicit_document_stages else None
    if explicit_document is not None:
        if explicit_document.task_contract_keys != ["document_extract"]:
            raise HTTPException(
                status_code=422,
                detail="document_extract requires its sole document_extract task contract",
            )
        if explicit_document.tool_policy_revision_id is not None:
            raise HTTPException(status_code=422, detail="document_extract cannot use a tool policy")
        if explicit_document.role_revision_id is not None:
            await _load_role_revision(session, workspace_id, explicit_document.role_revision_id)
    if request.execution_policy == "unified" and len(ordinary_stages) != 1:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="A unified profile has exactly one fused stage",
        )
    revision = ProcessingProfileRevision(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        profile_id=profile.id,
        revision=revision_number,
        execution_mode=request.execution_mode,
        execution_policy=request.execution_policy,
        decomposition_policy=request.decomposition_policy,
        lifecycle_state="draft",
        resource_policy={**request.resource_policy, "document_support": request.document_support},
    )
    session.add(revision)
    await session.flush()
    document_source: ProfileStageInput | None = None
    for position, stage_input in enumerate(ordinary_stages):
        if "document_extract" in stage_input.task_contract_keys:
            raise HTTPException(
                status_code=422,
                detail="document_extract task contract belongs only to the conditional stage",
            )
        if request.execution_mode == "provider" and stage_input.role_revision_id is None:
            raise HTTPException(status_code=422, detail="Provider stages require a model role")
        if stage_input.role_revision_id is not None:
            await _load_role_revision(session, workspace_id, stage_input.role_revision_id)
        if request.execution_mode == "passive" and stage_input.tool_policy_revision_id is not None:
            raise HTTPException(
                status_code=422, detail="Passive stages do not execute server research tools"
            )
        if stage_input.tool_policy_revision_id is not None:
            policy = await session.scalar(
                select(ToolPolicyRevision).where(
                    ToolPolicyRevision.id == stage_input.tool_policy_revision_id,
                    ToolPolicyRevision.workspace_id == workspace_id,
                )
            )
            if policy is None:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                    detail=f"Unknown tool policy for stage {stage_input.stable_key}",
                )
        tasks = [
            await _latest_task(session, workspace_id, task_key)
            for task_key in stage_input.task_contract_keys
        ]
        if document_source is None and any(
            task.capability_requirements.get("all_of", {}).get("input.image") is True
            for task in tasks
        ):
            document_source = stage_input
        stage = ProcessingStageRevision(
            id=stage_input.id,
            workspace_id=workspace_id,
            profile_revision_id=revision.id,
            role_revision_id=stage_input.role_revision_id,
            tool_policy_revision_id=stage_input.tool_policy_revision_id,
            stable_key=stage_input.stable_key,
            position=position,
            reasoning_preset=stage_input.reasoning_preset,
            prompt_revision=stage_input.prompt_revision,
            schema_revision=(
                "v2-documents" if request.document_support else stage_input.schema_revision
            ),
            timeout_seconds=stage_input.timeout_seconds,
            maximum_attempts=stage_input.maximum_attempts,
            stage_policy=stage_input.stage_policy,
        )
        session.add(stage)
        await session.flush()
        for task_position, task in enumerate(tasks):
            session.add(
                StageTask(
                    workspace_id=workspace_id,
                    stage_revision_id=stage.id,
                    task_contract_revision_id=task.id,
                    position=task_position,
                )
            )
    if request.document_support:
        template = explicit_document or document_source or ordinary_stages[0]
        document_role_id = (
            explicit_document.role_revision_id
            if explicit_document is not None
            else document_source.role_revision_id
            if document_source is not None
            else None
        )
        document_task = await _latest_task(session, workspace_id, "document_extract")
        document_stage = ProcessingStageRevision(
            id=explicit_document.id if explicit_document is not None else uuid.uuid7(),
            workspace_id=workspace_id,
            profile_revision_id=revision.id,
            role_revision_id=document_role_id,
            tool_policy_revision_id=None,
            stable_key="document_extract",
            position=len(ordinary_stages),
            reasoning_preset=template.reasoning_preset,
            prompt_revision="document-v1",
            schema_revision="pandary.document.v1",
            timeout_seconds=template.timeout_seconds,
            maximum_attempts=template.maximum_attempts,
            stage_policy={
                **template.stage_policy,
                "missing_image_executor": document_role_id is None,
            },
        )
        session.add(document_stage)
        await session.flush()
        session.add(
            StageTask(
                workspace_id=workspace_id,
                stage_revision_id=document_stage.id,
                task_contract_revision_id=document_task.id,
                position=0,
            )
        )
    return revision


async def _endpoint_capabilities(
    session: DatabaseSession,
    workspace_id: uuid.UUID,
    endpoint_id: uuid.UUID,
) -> dict[str, object]:
    declarations = (
        await session.scalars(
            select(CapabilityDeclaration).where(
                CapabilityDeclaration.workspace_id == workspace_id,
                CapabilityDeclaration.endpoint_id == endpoint_id,
            )
        )
    ).all()
    return {
        declaration.capability_key: declaration.effective_value
        for declaration in declarations
        if declaration.effective_value is not None
    }


async def _validate_profile_revision(
    session: DatabaseSession,
    *,
    workspace_id: uuid.UUID,
    revision: ProcessingProfileRevision,
) -> list[ConfigurationIssue]:
    issues: list[ConfigurationIssue] = []
    stages = (
        await session.scalars(
            select(ProcessingStageRevision)
            .where(
                ProcessingStageRevision.workspace_id == workspace_id,
                ProcessingStageRevision.profile_revision_id == revision.id,
            )
            .order_by(ProcessingStageRevision.position)
        )
    ).all()
    if (
        revision.execution_policy == "unified"
        and len([stage for stage in stages if stage.stable_key != "document_extract"]) != 1
    ):
        issues.append(ConfigurationIssue(stage_key="profile", detail="Unified needs one stage"))
    for stage in stages:
        if revision.execution_mode == "passive":
            continue
        if stage.role_revision_id is None:
            if stage.stable_key == "document_extract":
                continue
            issues.append(
                ConfigurationIssue(
                    stage_key=stage.stable_key,
                    detail="Model role required",
                )
            )
            continue
        role_revision = await _load_role_revision(session, workspace_id, stage.role_revision_id)
        if role_revision.lifecycle_state != "active":
            issues.append(
                ConfigurationIssue(
                    stage_key=stage.stable_key,
                    detail="The assigned model role revision is not active",
                )
            )
        tasks = (
            await session.scalars(
                select(TaskContractRevision)
                .join(StageTask, StageTask.task_contract_revision_id == TaskContractRevision.id)
                .where(
                    StageTask.workspace_id == workspace_id,
                    TaskContractRevision.workspace_id == workspace_id,
                    StageTask.stage_revision_id == stage.id,
                )
                .order_by(StageTask.position)
            )
        ).all()
        requirements = merge_requirements([task.capability_requirements for task in tasks])
        endpoint_ids = [
            role_revision.primary_endpoint_id,
            *_parse_endpoint_ids(role_revision.fallback_endpoint_ids),
        ]
        for endpoint_id in endpoint_ids:
            endpoint = await _load_endpoint(session, workspace_id, endpoint_id)
            if endpoint.lifecycle_state != "active":
                issues.append(
                    ConfigurationIssue(
                        stage_key=stage.stable_key,
                        endpoint_id=endpoint.id,
                        detail="Endpoint is not active",
                    )
                )
                continue
            capabilities = await _endpoint_capabilities(
                session,
                workspace_id,
                endpoint.id,
            )
            for failure in requirement_failures(capabilities, requirements):
                issues.append(
                    ConfigurationIssue(
                        stage_key=stage.stable_key,
                        endpoint_id=endpoint.id,
                        detail=failure,
                    )
                )
            levels = capabilities.get("reasoning.levels")
            if (
                stage.stage_policy.get("require_reasoning_control") is True
                and stage.reasoning_preset != "none"
                and (not isinstance(levels, list) or stage.reasoning_preset not in levels)
            ):
                issues.append(
                    ConfigurationIssue(
                        stage_key=stage.stable_key,
                        endpoint_id=endpoint.id,
                        detail=f"Reasoning preset {stage.reasoning_preset!r} is unsupported",
                    )
                )
        if stage.tool_policy_revision_id is not None:
            policy = await session.scalar(
                select(ToolPolicyRevision).where(
                    ToolPolicyRevision.id == stage.tool_policy_revision_id,
                    ToolPolicyRevision.workspace_id == workspace_id,
                )
            )
            if policy is None or policy.lifecycle_state != "active":
                issues.append(
                    ConfigurationIssue(
                        stage_key=stage.stable_key,
                        detail="The stage tool policy is not active",
                    )
                )
    return issues


@roles_router.get("", response_model=list[ModelRoleView])
async def list_model_roles(
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> list[ModelRoleView]:
    roles = (
        await session.scalars(
            select(ModelRole)
            .where(ModelRole.workspace_id == principal.workspace_id)
            .order_by(ModelRole.display_name)
        )
    ).all()
    return [await _role_view(session, role) for role in roles]


@roles_router.post("", response_model=ModelRoleView, status_code=status.HTTP_201_CREATED)
async def create_model_role(
    request: ModelRoleCreate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ModelRoleView:
    role = ModelRole(
        id=request.id,
        workspace_id=principal.workspace_id,
        stable_key=request.stable_key.strip().casefold(),
        display_name=request.display_name.strip(),
        description=request.description,
    )
    session.add(role)
    _audit(
        session,
        principal=principal,
        action="model_role.created",
        subject_type="model_role",
        subject_id=role.id,
        detail={"stable_key": role.stable_key},
    )
    await session.commit()
    return await _role_view(session, role)


@roles_router.post(
    "/{role_id}/revisions", response_model=RoleRevisionView, status_code=status.HTTP_201_CREATED
)
async def create_role_revision(
    role_id: uuid.UUID,
    request: RoleRevisionCreate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> RoleRevisionView:
    role = await _load_role(session, principal.workspace_id, role_id)
    endpoint_ids = [request.primary_endpoint_id, *request.fallback_endpoint_ids]
    if len(set(endpoint_ids)) != len(endpoint_ids):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail="Primary and fallback endpoints must be unique",
        )
    for endpoint_id in endpoint_ids:
        endpoint = await _load_endpoint(session, principal.workspace_id, endpoint_id)
        if endpoint.lifecycle_state != "active":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail=f"Endpoint {endpoint_id} must be active before role assignment",
            )
    latest_revision = await session.scalar(
        select(func.coalesce(func.max(ModelRoleRevision.revision), 0)).where(
            ModelRoleRevision.workspace_id == principal.workspace_id,
            ModelRoleRevision.role_id == role.id,
        )
    )
    next_revision = (latest_revision or 0) + 1
    revision = ModelRoleRevision(
        id=uuid.uuid7(),
        workspace_id=principal.workspace_id,
        role_id=role.id,
        revision=next_revision,
        primary_endpoint_id=request.primary_endpoint_id,
        fallback_endpoint_ids=[str(value) for value in request.fallback_endpoint_ids],
        lifecycle_state="tested",
    )
    session.add(revision)
    _audit(
        session,
        principal=principal,
        action="model_role.revision_created",
        subject_type="model_role",
        subject_id=role.id,
        detail={"revision": next_revision},
    )
    await session.commit()
    return _role_revision_view(revision)


@roles_router.post("/{role_id}/revisions/{revision_id}/activate", response_model=RoleRevisionView)
async def activate_role_revision(
    role_id: uuid.UUID,
    revision_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> RoleRevisionView:
    role = await _load_role(session, principal.workspace_id, role_id)
    revision = await _load_role_revision(session, principal.workspace_id, revision_id)
    if revision.role_id != role.id or revision.lifecycle_state != "tested":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only a tested revision belonging to this role can be activated",
        )
    endpoint_ids = [
        revision.primary_endpoint_id,
        *_parse_endpoint_ids(revision.fallback_endpoint_ids),
    ]
    for endpoint_id in endpoint_ids:
        endpoint = await _load_endpoint(session, principal.workspace_id, endpoint_id)
        if endpoint.lifecycle_state != "active":
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="Every role endpoint must remain active",
            )
    previous = (
        await session.scalars(
            select(ModelRoleRevision).where(
                ModelRoleRevision.workspace_id == principal.workspace_id,
                ModelRoleRevision.role_id == role.id,
                ModelRoleRevision.lifecycle_state == "active",
                ModelRoleRevision.id != revision.id,
            )
        )
    ).all()
    now = datetime.now(UTC)
    for old_revision in previous:
        old_revision.lifecycle_state = "retired"
        old_revision.retired_at = now
    revision.lifecycle_state = "active"
    revision.activated_at = now
    _audit(
        session,
        principal=principal,
        action="model_role.activated",
        subject_type="model_role",
        subject_id=role.id,
        detail={"revision": revision.revision},
    )
    await session.commit()
    return _role_revision_view(revision)


@tasks_router.get("", response_model=list[TaskContractView])
async def list_task_contracts(
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> list[TaskContractView]:
    tasks = (
        await session.scalars(
            select(TaskContractRevision)
            .where(
                TaskContractRevision.workspace_id == principal.workspace_id,
                TaskContractRevision.retired_at.is_(None),
            )
            .order_by(TaskContractRevision.display_name, TaskContractRevision.revision.desc())
        )
    ).all()
    return [_task_view(task) for task in tasks]


@profiles_router.get("", response_model=list[ProcessingProfileView])
async def list_processing_profiles(
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> list[ProcessingProfileView]:
    profiles = (
        await session.scalars(
            select(ProcessingProfile)
            .where(ProcessingProfile.workspace_id == principal.workspace_id)
            .order_by(ProcessingProfile.display_name)
        )
    ).all()
    return [await _profile_view(session, profile) for profile in profiles]


@profiles_router.post("", response_model=ProcessingProfileView, status_code=status.HTTP_201_CREATED)
async def create_processing_profile(
    request: ProcessingProfileCreate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ProcessingProfileView:
    profile = ProcessingProfile(
        id=request.id,
        workspace_id=principal.workspace_id,
        stable_key=request.stable_key.strip().casefold(),
        display_name=request.display_name.strip(),
        description=request.description,
    )
    session.add(profile)
    await session.flush()
    revision_request = ProcessingProfileRevisionCreate(
        execution_mode=request.execution_mode,
        execution_policy=request.execution_policy,
        decomposition_policy=request.decomposition_policy,
        resource_policy=request.resource_policy,
        document_support=request.document_support,
        stages=request.stages,
    )
    await _create_profile_revision(
        session,
        workspace_id=principal.workspace_id,
        profile=profile,
        revision_number=1,
        request=revision_request,
    )
    _audit(
        session,
        principal=principal,
        action="processing_profile.created",
        subject_type="processing_profile",
        subject_id=profile.id,
        detail={
            "execution_policy": request.execution_policy,
            "decomposition_policy": request.decomposition_policy,
        },
    )
    await session.commit()
    return await _profile_view(session, profile)


@profiles_router.get("/{profile_id}", response_model=ProcessingProfileView)
async def get_processing_profile(
    profile_id: uuid.UUID,
    principal: AdminPrincipal,
    session: DatabaseSession,
) -> ProcessingProfileView:
    profile = await _load_profile(session, principal.workspace_id, profile_id)
    return await _profile_view(session, profile)


@profiles_router.post(
    "/{profile_id}/revisions",
    response_model=ProcessingProfileRevisionView,
    status_code=status.HTTP_201_CREATED,
)
async def create_processing_profile_revision(
    profile_id: uuid.UUID,
    request: ProcessingProfileRevisionCreate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ProcessingProfileRevisionView:
    profile = await _load_profile(session, principal.workspace_id, profile_id)
    latest_revision = await session.scalar(
        select(func.coalesce(func.max(ProcessingProfileRevision.revision), 0)).where(
            ProcessingProfileRevision.workspace_id == principal.workspace_id,
            ProcessingProfileRevision.profile_id == profile.id,
        )
    )
    next_revision = (latest_revision or 0) + 1
    revision = await _create_profile_revision(
        session,
        workspace_id=principal.workspace_id,
        profile=profile,
        revision_number=next_revision,
        request=request,
    )
    _audit(
        session,
        principal=principal,
        action="processing_profile.revision_created",
        subject_type="processing_profile",
        subject_id=profile.id,
        detail={"revision": next_revision},
    )
    await session.commit()
    return await _profile_revision_view(session, revision)


@profiles_router.post(
    "/{profile_id}/document-successor", response_model=ProcessingProfileRevisionView
)
async def create_document_successor(
    profile_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ProcessingProfileRevisionView:
    """Clone pinned normal stages into one reusable draft with document support."""
    await _lock_workspace(session, principal.workspace_id)
    profile = await _load_profile(session, principal.workspace_id, profile_id, for_update=True)
    revisions = list(
        (
            await session.scalars(
                select(ProcessingProfileRevision)
                .where(
                    ProcessingProfileRevision.workspace_id == principal.workspace_id,
                    ProcessingProfileRevision.profile_id == profile.id,
                )
                .order_by(ProcessingProfileRevision.revision.desc())
            )
        ).all()
    )
    if not revisions:
        raise HTTPException(status_code=409, detail="Profile has no revision to clone")
    for revision in revisions:
        if (
            revision.resource_policy.get("document_support") is True
            and revision.lifecycle_state == "active"
        ):
            return await _profile_revision_view(session, revision)
    for revision in revisions:
        if (
            revision.resource_policy.get("document_support") is True
            and revision.lifecycle_state == "draft"
        ):
            return await _profile_revision_view(session, revision)
    source = next(
        (revision for revision in revisions if revision.lifecycle_state == "active"), revisions[0]
    )
    source_stages = list(
        (
            await session.scalars(
                select(ProcessingStageRevision)
                .where(
                    ProcessingStageRevision.workspace_id == principal.workspace_id,
                    ProcessingStageRevision.profile_revision_id == source.id,
                    ProcessingStageRevision.stable_key != "document_extract",
                )
                .order_by(ProcessingStageRevision.position)
            )
        ).all()
    )
    if not source_stages:
        raise HTTPException(status_code=409, detail="Profile has no ordinary stages")
    stages: list[tuple[ProcessingStageRevision, list[StageTask]]] = []
    document_source: ProcessingStageRevision | None = None
    for stage in source_stages:
        assignments = list(
            (
                await session.scalars(
                    select(StageTask)
                    .where(
                        StageTask.workspace_id == principal.workspace_id,
                        StageTask.stage_revision_id == stage.id,
                    )
                    .order_by(StageTask.position)
                )
            ).all()
        )
        stages.append((stage, assignments))
        if document_source is None:
            tasks = [
                await session.get(TaskContractRevision, item.task_contract_revision_id)
                for item in assignments
            ]
            if any(
                task is not None
                and task.capability_requirements.get("all_of", {}).get("input.image") is True
                for task in tasks
            ):
                document_source = stage
    template_stage = document_source or source_stages[0]
    successor = ProcessingProfileRevision(
        id=uuid.uuid7(),
        workspace_id=principal.workspace_id,
        profile_id=profile.id,
        revision=revisions[0].revision + 1,
        execution_mode=source.execution_mode,
        execution_policy=source.execution_policy,
        decomposition_policy=source.decomposition_policy,
        lifecycle_state="draft",
        resource_policy={**source.resource_policy, "document_support": True},
    )
    session.add(successor)
    await session.flush()
    for position, (stage, assignments) in enumerate(stages):
        clone = ProcessingStageRevision(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            profile_revision_id=successor.id,
            role_revision_id=stage.role_revision_id,
            tool_policy_revision_id=stage.tool_policy_revision_id,
            stable_key=stage.stable_key,
            position=position,
            reasoning_preset=stage.reasoning_preset,
            prompt_revision=stage.prompt_revision,
            schema_revision="v2-documents",
            timeout_seconds=stage.timeout_seconds,
            maximum_attempts=stage.maximum_attempts,
            stage_policy=dict(stage.stage_policy),
        )
        session.add(clone)
        await session.flush()
        for assignment in assignments:
            session.add(
                StageTask(
                    workspace_id=principal.workspace_id,
                    stage_revision_id=clone.id,
                    task_contract_revision_id=assignment.task_contract_revision_id,
                    position=assignment.position,
                )
            )
    document_task = await _latest_task(session, principal.workspace_id, "document_extract")
    document_stage = ProcessingStageRevision(
        id=uuid.uuid7(),
        workspace_id=principal.workspace_id,
        profile_revision_id=successor.id,
        role_revision_id=document_source.role_revision_id if document_source else None,
        tool_policy_revision_id=None,
        stable_key="document_extract",
        position=len(stages),
        reasoning_preset=template_stage.reasoning_preset,
        prompt_revision="document-v1",
        schema_revision="pandary.document.v1",
        timeout_seconds=template_stage.timeout_seconds,
        maximum_attempts=template_stage.maximum_attempts,
        stage_policy={
            **template_stage.stage_policy,
            "missing_image_executor": document_source is None,
        },
    )
    session.add(document_stage)
    await session.flush()
    session.add(
        StageTask(
            workspace_id=principal.workspace_id,
            stage_revision_id=document_stage.id,
            task_contract_revision_id=document_task.id,
            position=0,
        )
    )
    _audit(
        session,
        principal=principal,
        action="processing_profile.document_successor_created",
        subject_type="processing_profile",
        subject_id=profile.id,
        detail={"revision": successor.revision, "source_revision": source.revision},
    )
    await session.commit()
    return await _profile_revision_view(session, successor)


@profiles_router.post(
    "/{profile_id}/revisions/{revision_id}/test", response_model=ConfigurationTestResult
)
async def test_processing_profile_revision(
    profile_id: uuid.UUID,
    revision_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ConfigurationTestResult:
    profile = await _load_profile(session, principal.workspace_id, profile_id)
    revision = await _load_profile_revision(session, principal.workspace_id, revision_id)
    if revision.profile_id != profile.id or revision.lifecycle_state == "retired":
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Revision not found")
    issues = await _validate_profile_revision(
        session,
        workspace_id=principal.workspace_id,
        revision=revision,
    )
    document_issues: list[ConfigurationIssue] = []
    if (
        revision.execution_mode == "provider"
        and revision.resource_policy.get("document_support") is True
    ):
        document_stage = await session.scalar(
            select(ProcessingStageRevision).where(
                ProcessingStageRevision.workspace_id == principal.workspace_id,
                ProcessingStageRevision.profile_revision_id == revision.id,
                ProcessingStageRevision.stable_key == "document_extract",
            )
        )
        if document_stage is None or document_stage.role_revision_id is None:
            document_issues.append(
                ConfigurationIssue(
                    stage_key="document_extract",
                    detail="Documents need an image-compatible pinned model role",
                )
            )
    if not issues and revision.lifecycle_state == "draft":
        revision.lifecycle_state = "tested"
    _audit(
        session,
        principal=principal,
        action="processing_profile.tested",
        subject_type="processing_profile",
        subject_id=profile.id,
        detail={"revision": revision.revision, "valid": not issues},
    )
    await session.commit()
    return ConfigurationTestResult(
        valid=not issues,
        issues=issues,
        document_ready=not document_issues,
        document_issues=document_issues,
    )


@profiles_router.post(
    "/{profile_id}/revisions/{revision_id}/activate",
    response_model=ProcessingProfileRevisionView,
)
async def activate_processing_profile_revision(
    profile_id: uuid.UUID,
    revision_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ProcessingProfileRevisionView:
    await _lock_workspace(session, principal.workspace_id)
    profile = await _load_profile(session, principal.workspace_id, profile_id, for_update=True)
    revision = await _load_profile_revision(
        session, principal.workspace_id, revision_id, for_update=True
    )
    if revision.profile_id != profile.id or revision.lifecycle_state != "tested":
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Only a tested revision belonging to this profile can be activated",
        )
    issues = await _validate_profile_revision(
        session,
        workspace_id=principal.workspace_id,
        revision=revision,
    )
    if issues:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail={
                "code": "incompatible_profile",
                "issues": [issue.model_dump(mode="json") for issue in issues],
            },
        )
    previous = (
        await session.scalars(
            select(ProcessingProfileRevision).where(
                ProcessingProfileRevision.workspace_id == principal.workspace_id,
                ProcessingProfileRevision.profile_id == profile.id,
                ProcessingProfileRevision.lifecycle_state == "active",
                ProcessingProfileRevision.id != revision.id,
            )
        )
    ).all()
    now = datetime.now(UTC)
    for old_revision in previous:
        old_revision.lifecycle_state = "retired"
        old_revision.retired_at = now
    revision.lifecycle_state = "active"
    revision.activated_at = now
    capture_default = await session.scalar(
        select(ProcessingProfile)
        .where(
            ProcessingProfile.workspace_id == principal.workspace_id,
            ProcessingProfile.is_capture_default,
        )
        .with_for_update()
    )
    if capture_default is None:
        profile.is_capture_default = True
    _audit(
        session,
        principal=principal,
        action="processing_profile.activated",
        subject_type="processing_profile",
        subject_id=profile.id,
        detail={"revision": revision.revision},
    )
    await session.commit()
    return await _profile_revision_view(session, revision)


@profiles_router.post("/{profile_id}/capture-default", response_model=ProcessingProfileView)
async def set_capture_default_processing_profile(
    profile_id: uuid.UUID,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> ProcessingProfileView:
    """Choose the active profile used by capture clients that request the default."""

    await _lock_workspace(session, principal.workspace_id)
    profile = await _load_profile(session, principal.workspace_id, profile_id, for_update=True)
    active_revision = await session.scalar(
        select(ProcessingProfileRevision)
        .where(
            ProcessingProfileRevision.workspace_id == principal.workspace_id,
            ProcessingProfileRevision.profile_id == profile.id,
            ProcessingProfileRevision.lifecycle_state == "active",
        )
        .with_for_update()
    )
    if active_revision is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Activate a processing profile revision before using this profile for capture",
        )
    previous = await session.scalar(
        select(ProcessingProfile)
        .where(
            ProcessingProfile.workspace_id == principal.workspace_id,
            ProcessingProfile.is_capture_default,
        )
        .with_for_update()
    )
    if previous is None or previous.id != profile.id:
        if previous is not None:
            previous.is_capture_default = False
            # The database enforces one capture default with a partial unique
            # index. Flush the removal first so SQLAlchemy cannot batch the two
            # updates in an order that briefly violates that invariant.
            await session.flush()
        profile.is_capture_default = True
    _audit(
        session,
        principal=principal,
        action="processing_profile.capture_default_set",
        subject_type="processing_profile",
        subject_id=profile.id,
        detail={
            "old_profile_id": str(previous.id) if previous is not None else None,
            "new_profile_id": str(profile.id),
        },
    )
    await session.commit()
    return await _profile_view(session, profile)
