"""Workspace-level record code settings.

A missing settings row means the documented defaults, so a workspace that never
opened this screen behaves exactly like one that accepted them.  The first save
materialises that row at version 1 (the implicit default) with an
``ON CONFLICT DO NOTHING`` insert, so two concurrent first saves cannot race a
primary-key failure.
"""

from __future__ import annotations

import uuid
from datetime import UTC, datetime
from typing import Literal

from fastapi import APIRouter, Header, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert as postgres_insert

from pandary.api.conflicts import assert_expected_version
from pandary.db.models import AuditEvent, RecordCodeSettings
from pandary.dependencies import AdminCsrfPrincipal, DatabaseSession, PrincipalDependency
from pandary.domain.operations import (
    begin_idempotent_operation,
    canonical_uuid_parameter,
    complete_idempotent_operation,
    request_digest,
)

router = APIRouter(prefix="/catalogue", tags=["catalogue"])

DefaultCodeStyle = Literal["number", "prefixed"]
IMPLICIT_DEFAULT_STYLE: DefaultCodeStyle = "number"
IMPLICIT_AUTO_ASSIGN_CONTAINERS = True
IMPLICIT_SETTINGS_VERSION = 1


class RecordCodeSettingsView(BaseModel):
    default_style: DefaultCodeStyle
    auto_assign_containers: bool
    version: int


class RecordCodeSettingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")

    expected_version: int = Field(ge=1)
    default_style: DefaultCodeStyle
    auto_assign_containers: bool
    operation_id: uuid.UUID | None = None


def _settings_operation_id(
    *,
    operation_id: uuid.UUID | None,
    idempotency_key: str | None,
) -> uuid.UUID:
    """One durable identity for a retried save, whichever way the client sends it."""

    header_operation_id = (
        canonical_uuid_parameter(idempotency_key, parameter_name="Idempotency-Key")
        if idempotency_key is not None
        else None
    )
    if operation_id is not None and header_operation_id is not None:
        if operation_id != header_operation_id:
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="operation_id and Idempotency-Key must be the same canonical UUID",
            )
        return operation_id
    return operation_id or header_operation_id or uuid.uuid7()


def _settings_view(row: RecordCodeSettings | None) -> RecordCodeSettingsView:
    if row is None:
        return RecordCodeSettingsView(
            default_style=IMPLICIT_DEFAULT_STYLE,
            auto_assign_containers=IMPLICIT_AUTO_ASSIGN_CONTAINERS,
            version=IMPLICIT_SETTINGS_VERSION,
        )
    return RecordCodeSettingsView(
        default_style=row.default_style,
        auto_assign_containers=row.auto_assign_containers,
        version=row.version,
    )


@router.get("/code-settings", response_model=RecordCodeSettingsView)
async def read_code_settings(
    principal: PrincipalDependency,
    session: DatabaseSession,
) -> RecordCodeSettingsView:
    return _settings_view(
        await session.scalar(
            select(RecordCodeSettings).where(
                RecordCodeSettings.workspace_id == principal.workspace_id
            )
        )
    )


@router.put("/code-settings", response_model=RecordCodeSettingsView)
async def update_code_settings(
    request: RecordCodeSettingsUpdate,
    principal: AdminCsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> RecordCodeSettingsView:
    operation_id = _settings_operation_id(
        operation_id=request.operation_id,
        idempotency_key=idempotency_key,
    )
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:record-code-settings",
        idempotency_key=str(operation_id),
        http_method="PUT",
        request_path="/api/v1/catalogue/code-settings",
        digest=request_digest(request.model_dump_json(exclude_none=False).encode()),
    )
    if attempt.replay_body is not None:
        return RecordCodeSettingsView.model_validate(attempt.replay_body)
    # Materialise the implicit defaults at version 1 first: the locked read below
    # then always has a row to lock, so two first saves serialise instead of
    # racing a primary-key insert.
    await session.execute(
        postgres_insert(RecordCodeSettings)
        .values(
            workspace_id=principal.workspace_id,
            default_style=IMPLICIT_DEFAULT_STYLE,
            auto_assign_containers=IMPLICIT_AUTO_ASSIGN_CONTAINERS,
            version=IMPLICIT_SETTINGS_VERSION,
        )
        .on_conflict_do_nothing(index_elements=["workspace_id"])
    )
    row = await session.scalar(
        select(RecordCodeSettings)
        .where(RecordCodeSettings.workspace_id == principal.workspace_id)
        .with_for_update()
    )
    if row is None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="The record code settings could not be materialised",
        )
    assert_expected_version(
        current_version=row.version,
        expected_version=request.expected_version,
    )
    changed_fields = [
        field
        for field, changed in (
            ("default_style", request.default_style != row.default_style),
            (
                "auto_assign_containers",
                request.auto_assign_containers != row.auto_assign_containers,
            ),
        )
        if changed
    ]
    if not changed_fields:
        response = _settings_view(row)
        complete_idempotent_operation(
            attempt,
            response_status=status.HTTP_200_OK,
            response_body=response.model_dump(mode="json"),
            resource_type="record_code_settings",
            resource_id=principal.workspace_id,
        )
        await session.commit()
        return response
    # The materialised row was version 1, so this first real change is version 2
    # and a concurrent save that read version 1 sees a stale expected_version.
    row.default_style = request.default_style
    row.auto_assign_containers = request.auto_assign_containers
    row.version += 1
    await session.flush()
    session.add(
        AuditEvent(
            id=uuid.uuid7(),
            workspace_id=principal.workspace_id,
            actor_account_id=principal.account_id,
            device_id=principal.device_id,
            action="catalogue.record_code_settings_updated",
            subject_type="record_code_settings",
            subject_id=principal.workspace_id,
            detail={"changed_fields": changed_fields, "version": row.version},
            occurred_at=datetime.now(UTC),
        )
    )
    response = _settings_view(row)
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="record_code_settings",
        resource_id=principal.workspace_id,
    )
    await session.commit()
    return response
