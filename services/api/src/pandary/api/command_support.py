"""Glue between the API layer and the catalogue command functions."""

from __future__ import annotations

import uuid
from datetime import UTC, datetime

from fastapi import HTTPException
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import Node
from pandary.dependencies import Principal
from pandary.domain.commands import CommandContext, CommandError, CommandOutcome
from pandary.domain.node_commands import code_command_error
from pandary.domain.node_events import enqueue_subtree_reprojection
from pandary.domain.record_codes import RecordCodeError


def command_context(
    session: AsyncSession,
    principal: Principal,
    *,
    operation_id: uuid.UUID,
    now: datetime | None = None,
) -> CommandContext:
    return CommandContext(
        session=session,
        workspace_id=principal.workspace_id,
        actor_account_id=principal.account_id,
        device_id=principal.device_id,
        operation_id=operation_id,
        now=now or datetime.now(UTC),
    )


def command_http_exception(error: CommandError) -> HTTPException:
    """Translate a command refusal into the REST error contract."""

    return HTTPException(status_code=error.status, detail=error.reason)


def record_code_http_exception(error: RecordCodeError) -> HTTPException:
    """Map a code rejection exactly as the command layer reports it."""

    return command_http_exception(code_command_error(error))


def enqueue_subtree_if_requested(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node: Node,
    outcome: CommandOutcome,
) -> None:
    if outcome.reproject_subtree:
        enqueue_subtree_reprojection(session, workspace_id=workspace_id, node=node)


__all__ = [
    "command_context",
    "command_http_exception",
    "enqueue_subtree_if_requested",
    "record_code_http_exception",
]
