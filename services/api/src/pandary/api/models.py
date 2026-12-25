import uuid
from typing import Literal

from pydantic import BaseModel

from pandary.tools.catalogue import ToolDefinition


class HealthResponse(BaseModel):
    status: Literal["ok"] = "ok"
    service: str = "pandary-api"
    version: str


class ServiceMetadata(BaseModel):
    name: str
    descriptor: str
    service: Literal["pandary-api"] = "pandary-api"
    version: str
    api_version: str
    python_target: str
    instance_id: uuid.UUID
    discovery_protocol: Literal[2] = 2


class ToolCatalogueResponse(BaseModel):
    tools: list[ToolDefinition]


class ReadinessResponse(BaseModel):
    status: Literal["ready", "not_ready"]
    checks: dict[str, Literal["ok", "failed"]]
