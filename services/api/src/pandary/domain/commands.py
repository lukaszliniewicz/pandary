"""The shared vocabulary of catalogue command functions.

The context carries the ids a command needs instead of a request principal, so the
same functions serve the REST routes and the batch endpoint.  A command never
commits, never owns an idempotency record and never projects the catalogue.
"""

from __future__ import annotations

import uuid
from dataclasses import dataclass, field
from datetime import datetime

from sqlalchemy.ext.asyncio import AsyncSession


class CommandError(Exception):
    """A refusal a caller maps to an HTTP status and a human reason."""

    def __init__(self, status: int, reason: str) -> None:
        super().__init__(reason)
        self.status = status
        self.reason = reason


@dataclass(frozen=True, slots=True)
class CommandContext:
    session: AsyncSession
    workspace_id: uuid.UUID
    actor_account_id: uuid.UUID
    device_id: uuid.UUID | None
    operation_id: uuid.UUID
    now: datetime


@dataclass(frozen=True, slots=True)
class CommandOutcome:
    changed: bool
    summary: str
    reproject_subtree: bool = False
    details: dict[str, object] = field(default_factory=dict)
    kept_confirmed: bool = False
    replaced_confirmed: bool = False
    replaced_suggestion: bool = False


__all__ = ["CommandContext", "CommandError", "CommandOutcome"]
