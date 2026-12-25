"""Transaction-scoped advisory locks shared by catalogue writers."""

from __future__ import annotations

import json
import uuid
from collections.abc import Sequence

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession


async def lock_advisory_keys(session: AsyncSession, *, keys: Sequence[str], seed: int) -> None:
    """Take advisory transaction locks for a set of keys in deterministic order."""

    if not keys:
        return
    ordered = sorted(keys)
    await session.execute(
        text(
            f"SELECT pg_advisory_xact_lock(hashtextextended(k, {int(seed)})) "
            "FROM jsonb_array_elements_text(CAST(:keys AS jsonb)) AS k "
            'ORDER BY k COLLATE "C"'
        ),
        {"keys": json.dumps(ordered)},
    )


async def lock_containment(session: AsyncSession, *, workspace_id: uuid.UUID) -> None:
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 0))"),
        {"key": str(workspace_id)},
    )


__all__ = ["lock_advisory_keys", "lock_containment"]
