"""Persist a model's book edition as a reviewable proposal under a caller-held node lock."""

from __future__ import annotations

import hashlib
import json
import uuid
from datetime import UTC, datetime
from decimal import Decimal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.books.contributors import find_or_create_contributor
from pandary.db.models.bibliography import (
    BookEdition,
    BookEditionContributor,
    BookIdentifier,
    BookWork,
    ExternalMetadataAssertion,
    NodeBookBinding,
)
from pandary.processing.book_contract import BookProposal

_NAMESPACE = uuid.UUID("e28e5807-a724-45f3-9503-2a97beec357e")


def _identity(
    workspace_id: uuid.UUID, stage_run_id: uuid.UUID, node_id: uuid.UUID, part: str
) -> uuid.UUID:
    return uuid.uuid5(_NAMESPACE, f"{workspace_id}:{stage_run_id}:{node_id}:{part}")


async def persist_proposed_book(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    stage_run_id: uuid.UUID,
    observation_id: uuid.UUID,
    proposal: BookProposal,
    issues: list[str],
) -> int:
    """Create a separate edition and binding; the caller owns locks and commit."""
    binding_id = _identity(workspace_id, stage_run_id, node_id, "binding")
    replay = await session.get(NodeBookBinding, binding_id)
    if replay is not None:
        return 0
    current = await session.scalar(
        select(NodeBookBinding).where(
            NodeBookBinding.workspace_id == workspace_id,
            NodeBookBinding.node_id == node_id,
            NodeBookBinding.is_current,
        )
    )
    if current is not None and (
        current.review_state in {"accepted", "edited"} or current.source_kind == "user"
    ):
        issues.append("Existing reviewed book binding preserved")
        return 0
    if current is not None:
        current.is_current = False
        current.review_state = "superseded"
        await session.flush()

    work_id = _identity(workspace_id, stage_run_id, node_id, "work")
    edition_id = _identity(workspace_id, stage_run_id, node_id, "edition")
    session.add(BookWork(id=work_id, workspace_id=workspace_id, canonical_title=proposal.title))
    await session.flush()
    edition_fields = proposal.model_dump(
        mode="json", exclude={"contributors", "identifiers", "confidence"}, exclude_none=True
    )
    session.add(
        BookEdition(
            id=edition_id,
            workspace_id=workspace_id,
            work_id=work_id,
            **edition_fields,
            metadata_state="enriched",
        )
    )
    await session.flush()
    for position, contributor in enumerate(proposal.contributors):
        contributor_row = await find_or_create_contributor(
            session,
            workspace_id=workspace_id,
            name=contributor.name,
        )
        session.add(
            BookEditionContributor(
                workspace_id=workspace_id,
                edition_id=edition_id,
                contributor_id=contributor_row.id,
                role=contributor.role.casefold(),
                position=position,
                credited_as=contributor.credited_as,
            )
        )
    for position, identifier in enumerate(proposal.identifiers):
        session.add(
            BookIdentifier(
                id=_identity(workspace_id, stage_run_id, node_id, f"identifier:{position}"),
                workspace_id=workspace_id,
                edition_id=edition_id,
                identifier_type=identifier.scheme.value,
                normalized_value=identifier.value,
                observed_value=identifier.value,
                checksum_valid=(True if identifier.scheme.value.startswith("isbn_") else None),
                source_kind="model",
                confidence=Decimal(str(proposal.confidence))
                if proposal.confidence is not None
                else None,
                review_state="proposed",
            )
        )
    checksum = hashlib.sha256(
        json.dumps(proposal.model_dump(mode="json"), sort_keys=True, separators=(",", ":")).encode()
    ).hexdigest()
    for field_path, value in edition_fields.items():
        if value is None or value == []:
            continue
        session.add(
            ExternalMetadataAssertion(
                id=_identity(workspace_id, stage_run_id, node_id, f"assertion:{field_path}"),
                workspace_id=workspace_id,
                subject_type="book_edition",
                subject_id=edition_id,
                field_path=field_path,
                value=value,
                normalized_value=str(value) if isinstance(value, str | int) else None,
                source_adapter="capture_model",
                source_record_id=str(stage_run_id),
                retrieved_at=datetime.now(UTC),
                adapter_revision="1",
                raw_artifact_checksum=checksum,
                confidence=Decimal(str(proposal.confidence))
                if proposal.confidence is not None
                else None,
                review_state="proposed",
            )
        )
    session.add(
        NodeBookBinding(
            id=binding_id,
            workspace_id=workspace_id,
            node_id=node_id,
            edition_id=edition_id,
            source_kind="model",
            confidence=Decimal(str(proposal.confidence))
            if proposal.confidence is not None
            else None,
            review_state="proposed",
            evidence_observation_id=observation_id,
            stage_run_id=stage_run_id,
            supersedes_id=current.id if current is not None else None,
            is_current=True,
        )
    )
    await session.flush()
    return 1
