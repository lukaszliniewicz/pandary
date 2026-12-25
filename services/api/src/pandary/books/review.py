"""Book proposal read and review operations shared by catalogue APIs."""

from __future__ import annotations

import uuid
from collections.abc import Collection
from typing import Any, Literal

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import Node, NodeKind
from pandary.db.models.bibliography import (
    BookContributor,
    BookEdition,
    BookEditionContributor,
    BookIdentifier,
    ExternalMetadataAssertion,
    NodeBookBinding,
)


class BookBindingKindConflict(ValueError):
    """The node's active kind cannot accept a reviewed book binding."""


async def apply_reviewed_book_kind(
    session: AsyncSession, *, workspace_id: uuid.UUID, node: Node
) -> bool:
    """Change an Item to Book under the caller's node lock and transaction."""
    kinds = list(
        await session.scalars(
            select(NodeKind).where(
                NodeKind.workspace_id == workspace_id,
                NodeKind.stable_key.in_(("item", "book")),
                NodeKind.archived_at.is_(None),
            )
        )
    )
    by_key = {kind.stable_key: kind for kind in kinds}
    if node.workspace_id != workspace_id or node.kind_id not in {kind.id for kind in kinds}:
        raise BookBindingKindConflict("Book binding requires an active Item or Book kind")
    book_kind = by_key.get("book")
    if book_kind is None:
        raise BookBindingKindConflict("The Book kind is unavailable")
    if node.kind_id == book_kind.id:
        return False
    node.kind_id = book_kind.id
    return True


async def set_model_candidate_fact_state(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    binding: NodeBookBinding,
    state: Literal["accepted", "rejected", "superseded"],
) -> None:
    """Transition only this model candidate's unreviewed facts."""
    if binding.source_kind != "model" or binding.workspace_id != workspace_id:
        return
    await session.execute(
        update(BookIdentifier)
        .where(
            BookIdentifier.workspace_id == workspace_id,
            BookIdentifier.edition_id == binding.edition_id,
            BookIdentifier.source_kind == "model",
            BookIdentifier.review_state == "proposed",
        )
        .values(review_state=state)
    )
    if binding.stage_run_id is not None:
        await session.execute(
            update(ExternalMetadataAssertion)
            .where(
                ExternalMetadataAssertion.workspace_id == workspace_id,
                ExternalMetadataAssertion.subject_type == "book_edition",
                ExternalMetadataAssertion.subject_id == binding.edition_id,
                ExternalMetadataAssertion.source_adapter == "capture_model",
                ExternalMetadataAssertion.source_record_id == str(binding.stage_run_id),
                ExternalMetadataAssertion.review_state == "proposed",
            )
            .values(review_state=state)
        )


async def proposed_edition_details(
    session: AsyncSession, *, workspace_id: uuid.UUID, edition_ids: Collection[uuid.UUID]
) -> dict[uuid.UUID, dict[str, Any]]:
    """Load edition, ordered contributors, and identifiers in three bounded queries."""
    if not edition_ids:
        return {}
    editions = list(
        await session.scalars(
            select(BookEdition).where(
                BookEdition.workspace_id == workspace_id,
                BookEdition.id.in_(edition_ids),
            )
        )
    )
    details: dict[uuid.UUID, dict[str, Any]] = {
        edition.id: {
            "edition_id": str(edition.id),
            "title": edition.title,
            "subtitle": edition.subtitle,
            "edition_statement": edition.edition_statement,
            "publisher": edition.publisher,
            "publication_date_text": edition.publication_date_text,
            "languages": edition.languages,
            "page_count": edition.page_count,
            "physical_format": edition.physical_format,
            "series": edition.series,
            "series_volume": edition.series_volume,
            "description": edition.description,
            "subjects": edition.subjects,
            "contributors": [],
            "identifiers": [],
        }
        for edition in editions
    }
    if not details:
        return {}
    contributor_rows = (
        await session.execute(
            select(BookEditionContributor, BookContributor)
            .join(
                BookContributor,
                BookContributor.id == BookEditionContributor.contributor_id,
            )
            .where(
                BookEditionContributor.workspace_id == workspace_id,
                BookContributor.workspace_id == workspace_id,
                BookEditionContributor.edition_id.in_(details),
            )
            .order_by(BookEditionContributor.edition_id, BookEditionContributor.position)
        )
    ).all()
    for association, contributor in contributor_rows:
        details[association.edition_id]["contributors"].append(
            {
                "name": contributor.display_name,
                "role": association.role,
                "credited_as": association.credited_as,
            }
        )
    identifiers = list(
        await session.scalars(
            select(BookIdentifier)
            .where(
                BookIdentifier.workspace_id == workspace_id,
                BookIdentifier.edition_id.in_(details),
                BookIdentifier.review_state.not_in(("rejected", "superseded")),
            )
            .order_by(BookIdentifier.edition_id, BookIdentifier.created_at, BookIdentifier.id)
        )
    )
    for identifier in identifiers:
        if identifier.edition_id is not None:
            details[identifier.edition_id]["identifiers"].append(
                {"scheme": identifier.identifier_type, "value": identifier.normalized_value}
            )
    return details
