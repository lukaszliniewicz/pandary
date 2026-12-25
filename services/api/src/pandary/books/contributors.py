"""Find or create workspace book contributors by normalised display name."""

from __future__ import annotations

import unicodedata
import uuid

from sqlalchemy import func, select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models.bibliography import BookContributor


def normalize_contributor_name(name: str) -> str:
    return unicodedata.normalize("NFKC", name).strip()


async def find_or_create_contributor(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    name: str,
) -> BookContributor:
    cleaned = normalize_contributor_name(name)
    # The unique index is on lower(display_name).  Serialise creators of the same
    # lowered name in this workspace, using PostgreSQL's lower() on both sides so
    # that the lock, the lookup and the index always agree.
    await session.execute(
        text(
            "SELECT pg_advisory_xact_lock(hashtextextended("
            "CAST(:prefix AS text) || lower(CAST(:name AS text)), 8))"
        ),
        {"prefix": f"{workspace_id}:book-contributor:", "name": cleaned},
    )
    contributor = await session.scalar(
        select(BookContributor)
        .where(
            BookContributor.workspace_id == workspace_id,
            func.lower(BookContributor.display_name) == func.lower(cleaned),
        )
        .order_by(BookContributor.created_at, BookContributor.id)
        .limit(1)
    )
    if contributor is not None:
        return contributor
    contributor = BookContributor(
        id=uuid.uuid7(),
        workspace_id=workspace_id,
        display_name=cleaned,
    )
    session.add(contributor)
    await session.flush()
    return contributor
