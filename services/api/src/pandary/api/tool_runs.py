import uuid
from typing import Any, Literal

from fastapi import APIRouter, Request
from pydantic import BaseModel, Field

from pandary.dependencies import AdminCsrfPrincipal, DatabaseSession, SettingsDependency
from pandary.tools.gateway import ToolExecutionResult, execute_tool

router = APIRouter(prefix="/tool-runs", tags=["guarded tools"])


class ToolExecutionRequest(BaseModel):
    policy_id: uuid.UUID
    tool_name: str = Field(min_length=1, max_length=160)
    arguments: dict[str, Any]
    idempotency_key: str = Field(min_length=1, max_length=200)
    execution_context: Literal["explicit_request", "test_lab"] = "test_lab"


class ToolExecutionView(BaseModel):
    tool_run_id: uuid.UUID
    evidence_artifact_id: uuid.UUID
    tool_name: str
    normalized_result: Any
    source_adapter: str
    untrusted_external_evidence: bool
    cache_status: str


def _view(result: ToolExecutionResult) -> ToolExecutionView:
    return ToolExecutionView(
        tool_run_id=result.tool_run_id,
        evidence_artifact_id=result.evidence_artifact_id,
        tool_name=result.tool_name,
        normalized_result=result.normalized_result,
        source_adapter=result.source_adapter,
        untrusted_external_evidence=result.untrusted_external_evidence,
        cache_status=result.cache_status,
    )


@router.post("/execute", response_model=ToolExecutionView)
async def execute_tool_in_test_lab(
    execution: ToolExecutionRequest,
    request: Request,
    principal: AdminCsrfPrincipal,
    settings: SettingsDependency,
    session: DatabaseSession,
) -> ToolExecutionView:
    result = await execute_tool(
        session,
        client=request.app.state.external_http,
        settings=settings,
        workspace_id=principal.workspace_id,
        policy_id=execution.policy_id,
        tool_name=execution.tool_name,
        arguments=execution.arguments,
        idempotency_key=execution.idempotency_key,
        context=execution.execution_context,
    )
    return _view(result)
