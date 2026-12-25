"""Governed Categories backed by the historical ``taxons`` table.

Taxon IDs remain durable public history.  New writes deliberately use category
keys, never arbitrary display paths, so model output cannot manufacture a
parallel taxonomy.
"""

import re
import unicodedata
import uuid

from fastapi import HTTPException, status
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import Taxon


def normalized_category_name(value: str) -> str:
    normalized = " ".join(unicodedata.normalize("NFC", value).strip().split())
    if not normalized:
        raise ValueError("Category name must not be blank")
    return normalized.casefold()


def normalized_category_key(value: str) -> str:
    key = value.strip().casefold()
    if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,159}", key):
        raise ValueError("Category key must contain lowercase letters, numbers, _ or -")
    return key


async def lock_category_tree(session: AsyncSession, workspace_id: uuid.UUID) -> None:
    """Serialize structural edits and assignments against lifecycle changes."""

    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 7))"),
        {"key": f"{workspace_id}:category-tree"},
    )


async def category_paths(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    category_ids: list[uuid.UUID] | None = None,
) -> dict[uuid.UUID, tuple[str, ...]]:
    """Render canonical root-to-leaf paths from durable IDs."""

    categories = list(
        await session.scalars(select(Taxon).where(Taxon.workspace_id == workspace_id))
    )
    by_id = {category.id: category for category in categories}
    leaves = category_ids or list(by_id)
    result: dict[uuid.UUID, tuple[str, ...]] = {}
    for category_id in leaves:
        current = by_id.get(category_id)
        if current is None:
            continue
        path: list[str] = []
        visited: set[uuid.UUID] = set()
        while current.id not in visited:
            visited.add(current.id)
            path.append(current.display_name)
            if current.parent_id is None:
                break
            parent = by_id.get(current.parent_id)
            if parent is None:
                break
            current = parent
        result[category_id] = tuple(reversed(path))
    return result


async def active_category_by_key(
    session: AsyncSession, *, workspace_id: uuid.UUID, stable_key: str
) -> Taxon | None:
    value = await session.scalar(
        select(Taxon).where(
            Taxon.workspace_id == workspace_id,
            Taxon.stable_key == stable_key,
            Taxon.governance_state == "governed",
            Taxon.archived_at.is_(None),
        )
    )
    return value


async def require_active_category(
    session: AsyncSession, *, workspace_id: uuid.UUID, category_id: uuid.UUID
) -> Taxon:
    await lock_category_tree(session, workspace_id)
    category = await session.scalar(
        select(Taxon)
        .where(Taxon.workspace_id == workspace_id, Taxon.id == category_id)
        .with_for_update()
    )
    if category is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Category not found")
    if category.archived_at is not None or category.governance_state != "governed":
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Category is not active and governed",
        )
    return category


async def resolve_category_key(
    session: AsyncSession, *, workspace_id: uuid.UUID, stable_key: str
) -> Taxon | None:
    """Resolve a model selection without creating any Category."""

    await lock_category_tree(session, workspace_id)
    return await active_category_by_key(session, workspace_id=workspace_id, stable_key=stable_key)


async def resolve_taxon_path(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    path: tuple[str, ...],
    provenance: str,
    source_id: uuid.UUID,
) -> Taxon:
    """Compatibility resolver for old callers; it never creates a Taxon.

    New model and client paths use stable category keys/IDs.  This only lets an
    older, already-versioned server workflow recognise an exact canonical path
    during the transition; provenance/source are intentionally no longer used
    to create an ``ai:`` category.
    """

    del provenance, source_id
    await lock_category_tree(session, workspace_id)
    paths = await category_paths(session, workspace_id=workspace_id)
    for category_id, rendered in paths.items():
        if rendered == path:
            category = await active_category_by_key(
                session,
                workspace_id=workspace_id,
                stable_key=(
                    await session.scalar(select(Taxon.stable_key).where(Taxon.id == category_id))
                )
                or "",
            )
            if category is not None:
                return category
    raise HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail="Category path is not an active governed category",
    )
