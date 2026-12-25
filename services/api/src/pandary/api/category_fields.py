"""Read and replace the property suggestions attached to a governed category."""

from __future__ import annotations

import json
import uuid
from datetime import UTC, datetime
from typing import Any, NoReturn

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field, model_validator

from pandary.db.models import AuditEvent
from pandary.dependencies import AdminCsrfPrincipal, DatabaseSession, PrincipalDependency
from pandary.domain.category_fields import (
    CategoryFieldInput,
    CategoryFieldsError,
    CategoryFieldSet,
    get_category_properties,
    replace_category_properties,
)
from pandary.domain.operations import (
    begin_idempotent_operation,
    complete_idempotent_operation,
    request_digest,
)
from pandary.domain.taxonomy import lock_category_tree

router = APIRouter(prefix="/metadata/categories", tags=["category properties"])


class CategoryPropertyInput(BaseModel):
    model_config = ConfigDict(extra="forbid")

    definition_id: uuid.UUID
    importance: int = Field(default=0, ge=-1000, le=1000)
    inherited: bool = True


class CategoryPropertiesReplaceRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_revision: int = Field(ge=1)
    operation_id: uuid.UUID
    properties: list[CategoryPropertyInput] = Field(max_length=50)

    @model_validator(mode="after")
    def distinct_definitions(self) -> CategoryPropertiesReplaceRequest:
        definition_ids = [item.definition_id for item in self.properties]
        if len(set(definition_ids)) != len(definition_ids):
            raise ValueError("properties must contain distinct definitions")
        return self


class CategoryPropertyView(BaseModel):
    definition_id: uuid.UUID
    key: str
    display_name: str
    value_type: str
    value_schema: dict[str, Any]
    importance: int
    inherited: bool
    from_category_id: uuid.UUID


class CategoryPropertiesView(BaseModel):
    category_id: uuid.UUID
    category_revision: int
    properties: list[CategoryPropertyView]


def _view(field_set: CategoryFieldSet) -> CategoryPropertiesView:
    return CategoryPropertiesView(
        category_id=field_set.category_id,
        category_revision=field_set.category_revision,
        properties=[
            CategoryPropertyView(
                definition_id=field.definition_id,
                key=field.key,
                display_name=field.display_name,
                value_type=field.value_type,
                value_schema=field.value_schema,
                importance=field.importance,
                inherited=field.inherited,
                from_category_id=field.from_category_id,
            )
            for field in field_set.properties
        ],
    )


def _raise_http(error: CategoryFieldsError) -> NoReturn:
    statuses = {
        "category_not_found": status.HTTP_404_NOT_FOUND,
        "category_inactive": status.HTTP_422_UNPROCESSABLE_CONTENT,
        "revision_conflict": status.HTTP_409_CONFLICT,
        "definition_not_found": status.HTTP_404_NOT_FOUND,
        "definition_retired": status.HTTP_422_UNPROCESSABLE_CONTENT,
        "duplicate_definition": status.HTTP_422_UNPROCESSABLE_CONTENT,
        "too_many_definitions": status.HTTP_422_UNPROCESSABLE_CONTENT,
        "invalid_importance": status.HTTP_422_UNPROCESSABLE_CONTENT,
    }
    messages = {
        "category_not_found": "Category not found",
        "category_inactive": "Category is not active and governed",
        "revision_conflict": "Category revision changed",
        "definition_not_found": "Attribute definition not found in this workspace",
        "definition_retired": "Retired attribute definitions cannot be assigned",
        "duplicate_definition": "Properties must use distinct active definitions",
        "too_many_definitions": "At most 50 properties may be assigned",
        "invalid_importance": "Importance must be between -1000 and 1000",
    }
    raise HTTPException(
        status_code=statuses[error.reason], detail=messages[error.reason]
    ) from error


@router.get("/{category_id}/properties", response_model=CategoryPropertiesView)
async def read_category_properties(
    category_id: uuid.UUID,
    principal: PrincipalDependency,
    session: DatabaseSession,
    inherited: bool = Query(default=True),
) -> CategoryPropertiesView:
    try:
        field_set = await get_category_properties(
            session,
            workspace_id=principal.workspace_id,
            category_id=category_id,
            include_inherited=inherited,
        )
    except CategoryFieldsError as error:
        _raise_http(error)
    return _view(field_set)


@router.put("/{category_id}/properties", response_model=CategoryPropertiesView)
async def put_category_properties(
    category_id: uuid.UUID,
    request: CategoryPropertiesReplaceRequest,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
) -> CategoryPropertiesView:
    await lock_category_tree(session, principal.workspace_id)
    request_path = f"/api/v1/metadata/categories/{category_id}/properties"
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:category-properties",
        idempotency_key=str(request.operation_id),
        http_method="PUT",
        request_path=request_path,
        digest=request_digest(
            json.dumps(
                request.model_dump(mode="json"),
                sort_keys=True,
                separators=(",", ":"),
            ).encode()
        ),
    )
    if attempt.replay_body is not None:
        return CategoryPropertiesView.model_validate(attempt.replay_body)

    fields = tuple(
        CategoryFieldInput(
            definition_id=field.definition_id,
            importance=field.importance,
            inherited=field.inherited,
        )
        for field in request.properties
    )
    try:
        field_set = await replace_category_properties(
            session,
            workspace_id=principal.workspace_id,
            category_id=category_id,
            expected_revision=request.expected_revision,
            properties=fields,
        )
    except CategoryFieldsError as error:
        _raise_http(error)
    response = _view(field_set)
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action="category.properties.updated",
            subject_type="taxon",
            subject_id=category_id,
            operation_id=request.operation_id,
            detail={"definition_ids": [str(field.definition_id) for field in fields]},
            occurred_at=datetime.now(UTC),
        )
    )
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="taxon",
        resource_id=category_id,
    )
    await session.commit()
    return response
