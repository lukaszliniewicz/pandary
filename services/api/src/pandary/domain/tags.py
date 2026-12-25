from __future__ import annotations

import uuid
from collections.abc import Sequence

from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import Tag
from pandary.domain.locks import lock_advisory_keys


def tag_proposal_id(node_id: uuid.UUID, tag_id: uuid.UUID) -> uuid.UUID:
    """Return the review proposal id for a node's tag assignment."""

    return uuid.uuid5(uuid.NAMESPACE_URL, f"pandary:node-tag:{node_id}:{tag_id}")


def normalized_tag_name(name: str) -> str:
    """Return the one workspace-local identity used for every tag writer."""

    return name.strip().casefold()


async def lock_tag_names(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    names: Sequence[str],
) -> None:
    """Pre-lock tags in ascending normalized-name order across a whole batch."""

    normalized_names = sorted({normalized_tag_name(name) for name in names})
    if not normalized_names:
        return
    await lock_advisory_keys(
        session,
        keys=[f"{workspace_id}:tag:{name}" for name in normalized_names],
        seed=5,
    )


async def resolve_tag(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    name: str,
) -> Tag:
    """Lock, look up, and if needed create a tag by its canonical identity.

    The advisory lock is shared by every code path that can create a tag.  It
    closes the gap between a missing-row lookup and the workspace-local unique
    constraint while retaining the first validated display spelling as `name`.
    Callers which acquire multiple tags must call this helper in ascending
    `normalized_tag_name` order.
    """

    display_name = name.strip()
    normalized_name = normalized_tag_name(display_name)
    if not normalized_name or len(display_name) > 160:
        raise ValueError("Tag names must be non-empty text of at most 160 characters")
    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 5))"),
        {"key": f"{workspace_id}:tag:{normalized_name}"},
    )
    tag = await session.scalar(
        select(Tag).where(
            Tag.workspace_id == workspace_id,
            Tag.normalized_name == normalized_name,
        )
    )
    if tag is None:
        tag = Tag(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            name=display_name,
            normalized_name=normalized_name,
        )
        session.add(tag)
        await session.flush()
    return tag
