from __future__ import annotations

import uuid
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Header, HTTPException, Query, status
from pydantic import BaseModel, Field, model_validator
from sqlalchemy import (
    DateTime,
    Numeric,
    Select,
    Uuid,
    func,
    literal,
    select,
    true,
    tuple_,
    union_all,
)
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import InstrumentedAttribute
from sqlalchemy.sql.elements import ColumnElement

from pandary.api.metadata import _normalized_attribute_parts, _validate_attribute_value
from pandary.api.node_events import record_node_change as _record_node_change
from pandary.api.node_models import NodeDetail
from pandary.api.node_reads import node_detail
from pandary.api.pagination import (
    CursorQuery,
    cursor_instant,
    cursor_uuid,
    decode_position,
    encode_position,
    invalid_cursor,
)
from pandary.books.review import (
    BookBindingKindConflict,
    apply_reviewed_book_kind,
    proposed_edition_details,
    set_model_candidate_fact_state,
)
from pandary.db.base import JsonValue
from pandary.db.models import (
    AttributeDefinition,
    BookEdition,
    CatalogueDocument,
    DocumentRevision,
    MediaAsset,
    Node,
    NodeAttributeValue,
    NodeBookBinding,
    NodeDecompositionProposal,
    NodeFieldValue,
    NodeKind,
    NodeTag,
    NodeTaxonValue,
    Observation,
    ObservationMedia,
    ReviewDecision,
    Tag,
    Taxon,
)
from pandary.dependencies import CsrfPrincipal, DatabaseSession, PrincipalDependency
from pandary.documents.service import decide_document_revision
from pandary.domain.operations import (
    begin_idempotent_operation,
    complete_idempotent_operation,
    request_digest,
)
from pandary.domain.projection import project_catalogue_node
from pandary.domain.requests import ready_requests
from pandary.domain.tags import normalized_tag_name, resolve_tag, tag_proposal_id
from pandary.domain.taxonomy import lock_category_tree, require_active_category

router = APIRouter(prefix="/review", tags=["review"])

SubjectType = Literal[
    "field", "attribute", "taxon", "tag", "book_binding", "decomposition", "document"
]
DecisionType = Literal["accept", "edit", "reject", "good_enough"]


class ReviewEvidenceMediaView(BaseModel):
    id: uuid.UUID
    mime_type: str


class ReviewProposalView(BaseModel):
    id: uuid.UUID
    node_id: uuid.UUID
    node_title: str
    node_kind: str
    representative_media_id: uuid.UUID | None
    subject_type: SubjectType
    field_key: str
    value: Any
    unit: str | None = None
    value_type: str
    value_schema: dict[str, object] = Field(default_factory=dict)
    previous_value: Any | None = None
    source_kind: str
    confidence: float | None
    evidence_note: str | None = None
    evidence_media: list[ReviewEvidenceMediaView] = Field(default_factory=list)
    created_at: datetime


class ReviewInbox(BaseModel):
    proposals: list[ReviewProposalView]
    affected_record_count: int
    pending_count: int
    #: Requests with a plan that waits for a yes, in the whole workspace.
    ready_request_count: int = 0
    next_cursor: str | None = None
    has_more: bool = False


class ReviewAction(BaseModel):
    operation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    subject_type: SubjectType
    decision: DecisionType
    edited_value: Any | None = None
    edited_unit: str | None = Field(default=None, max_length=40)
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_edit(self) -> ReviewAction:
        if self.decision == "edit" and self.edited_value is None:
            raise ValueError("An edited review decision requires edited_value")
        if self.decision != "edit" and self.edited_value is not None:
            raise ValueError("edited_value is valid only for an edit decision")
        return self


class ReviewBatchDecision(BaseModel):
    proposal_id: uuid.UUID
    subject_type: SubjectType
    decision: DecisionType
    edited_value: Any | None = None
    edited_unit: str | None = Field(default=None, max_length=40)
    note: str | None = Field(default=None, max_length=2000)

    @model_validator(mode="after")
    def validate_edit(self) -> ReviewBatchDecision:
        if self.decision == "edit" and self.edited_value is None:
            raise ValueError("An edited review decision requires edited_value")
        if self.decision != "edit" and self.edited_value is not None:
            raise ValueError("edited_value is valid only for an edit decision")
        return self


class ReviewBatchAction(BaseModel):
    operation_id: uuid.UUID = Field(default_factory=uuid.uuid7)
    actions: list[ReviewBatchDecision] = Field(min_length=1, max_length=100)

    @model_validator(mode="after")
    def unique_proposals(self) -> ReviewBatchAction:
        identifiers = [action.proposal_id for action in self.actions]
        if len(set(identifiers)) != len(identifiers):
            raise ValueError("A proposal can appear only once in one review batch")
        return self


class ReviewBatchResult(BaseModel):
    operation_id: uuid.UUID
    decided: int
    affected_node_ids: list[uuid.UUID]


_ReviewKey = tuple[Decimal, datetime, uuid.UUID, uuid.UUID]
_NO_SECOND_ID = uuid.UUID(int=0)


def _review_key(
    confidence: Decimal | None, created_at: datetime, first: uuid.UUID, second: uuid.UUID
) -> _ReviewKey:
    return (confidence if confidence is not None else Decimal(-1), created_at, first, second)


def _encode_review_position(key: _ReviewKey) -> str:
    return encode_position([str(key[0]), key[1].isoformat(), str(key[2]), str(key[3])])


def _decode_review_position(value: str | None) -> _ReviewKey | None:
    parts = decode_position(value, 4)
    if parts is None:
        return None
    try:
        confidence = Decimal(parts[0])
    except ArithmeticError as error:
        raise invalid_cursor() from error
    # Confidence is a probability, and -1 stands for none.
    if not confidence.is_finite() or not Decimal(-1) <= confidence <= Decimal(1):
        raise invalid_cursor()
    return (
        confidence,
        cursor_instant(parts[1]),
        cursor_uuid(parts[2]),
        cursor_uuid(parts[3]),
    )


def _review_page[T: tuple[Any, ...]](
    query: Select[T],
    *,
    confidence: InstrumentedAttribute[Decimal | None] | None,
    created_at: InstrumentedAttribute[datetime],
    first: InstrumentedAttribute[uuid.UUID],
    second: InstrumentedAttribute[uuid.UUID] | None,
    after: _ReviewKey | None,
    limit: int,
) -> Select[T]:
    """Order one source by the inbox key and continue after ``after``."""

    confidence_key = (
        func.coalesce(confidence, literal(Decimal(-1), Numeric()))
        if confidence is not None
        else literal(Decimal(-1), Numeric())
    )
    second_key = second if second is not None else literal(_NO_SECOND_ID, Uuid())
    if after is not None:
        query = query.where(
            tuple_(confidence_key, created_at, first, second_key)
            > tuple_(
                literal(after[0], Numeric()),
                literal(after[1], DateTime(timezone=True)),
                literal(after[2], Uuid()),
                literal(after[3], Uuid()),
            )
        )
    query = query.order_by(confidence_key.asc(), created_at.asc(), first.asc())
    if second is not None:
        query = query.order_by(second.asc())
    return query.limit(limit + 1)


@dataclass(frozen=True, slots=True)
class _PendingProposal:
    id: uuid.UUID
    node_id: uuid.UUID
    subject_type: SubjectType
    field_key: str
    value: JsonValue
    value_type: str
    value_schema: dict[str, object]
    source_kind: str
    confidence: float | None
    evidence_observation_id: uuid.UUID | None
    created_at: datetime
    unit: str | None = None
    # Position in the inbox: (confidence or -1, created_at, row id, second id). Tags
    # have no row id, so they use (node id, tag id); every other source uses
    # (row id, zero).
    sort_key: _ReviewKey = (Decimal(-1), datetime.min, uuid.UUID(int=0), uuid.UUID(int=0))


def _tag_proposal_id(value: NodeTag) -> uuid.UUID:
    return tag_proposal_id(value.node_id, value.tag_id)


def _target_filter(
    column: InstrumentedAttribute[uuid.UUID],
    node_id: uuid.UUID | None,
    node_ids: list[uuid.UUID] | None,
) -> ColumnElement[bool]:
    if node_id is not None:
        return column == node_id
    if node_ids is not None:
        return column.in_(node_ids)
    return true()


async def _pending_proposals(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    limit: int,
    node_id: uuid.UUID | None = None,
    node_ids: list[uuid.UUID] | None = None,
    after: _ReviewKey | None = None,
) -> tuple[list[_PendingProposal], str | None]:
    field_values = list(
        (
            await session.scalars(
                _review_page(
                    select(NodeFieldValue)
                    .join(Node, Node.id == NodeFieldValue.node_id)
                    .where(
                        NodeFieldValue.workspace_id == workspace_id,
                        _target_filter(NodeFieldValue.node_id, node_id, node_ids),
                        NodeFieldValue.review_state == "proposed",
                        NodeFieldValue.is_current,
                        Node.workspace_id == workspace_id,
                        Node.archived_at.is_(None),
                        Node.deleted_at.is_(None),
                    ),
                    confidence=NodeFieldValue.confidence,
                    created_at=NodeFieldValue.created_at,
                    first=NodeFieldValue.id,
                    second=None,
                    after=after,
                    limit=limit,
                )
            )
        ).all()
    )
    attribute_rows = list(
        (
            await session.execute(
                _review_page(
                    select(NodeAttributeValue, AttributeDefinition)
                    .join(
                        AttributeDefinition,
                        AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
                    )
                    .join(Node, Node.id == NodeAttributeValue.node_id)
                    .where(
                        NodeAttributeValue.workspace_id == workspace_id,
                        _target_filter(NodeAttributeValue.node_id, node_id, node_ids),
                        AttributeDefinition.workspace_id == workspace_id,
                        NodeAttributeValue.review_state == "proposed",
                        NodeAttributeValue.is_current,
                        Node.workspace_id == workspace_id,
                        Node.archived_at.is_(None),
                        Node.deleted_at.is_(None),
                    ),
                    confidence=NodeAttributeValue.confidence,
                    created_at=NodeAttributeValue.created_at,
                    first=NodeAttributeValue.id,
                    second=None,
                    after=after,
                    limit=limit,
                )
            )
        ).all()
    )
    taxon_rows = list(
        (
            await session.execute(
                _review_page(
                    select(NodeTaxonValue, Taxon)
                    .join(Taxon, Taxon.id == NodeTaxonValue.taxon_id)
                    .join(Node, Node.id == NodeTaxonValue.node_id)
                    .where(
                        NodeTaxonValue.workspace_id == workspace_id,
                        _target_filter(NodeTaxonValue.node_id, node_id, node_ids),
                        Taxon.workspace_id == workspace_id,
                        NodeTaxonValue.review_state == "proposed",
                        NodeTaxonValue.is_current,
                        Node.workspace_id == workspace_id,
                        Node.archived_at.is_(None),
                        Node.deleted_at.is_(None),
                    ),
                    confidence=NodeTaxonValue.confidence,
                    created_at=NodeTaxonValue.created_at,
                    first=NodeTaxonValue.id,
                    second=None,
                    after=after,
                    limit=limit,
                )
            )
        ).all()
    )
    tag_rows = list(
        (
            await session.execute(
                _review_page(
                    select(NodeTag, Tag)
                    .join(Tag, Tag.id == NodeTag.tag_id)
                    .join(Node, Node.id == NodeTag.node_id)
                    .where(
                        NodeTag.workspace_id == workspace_id,
                        _target_filter(NodeTag.node_id, node_id, node_ids),
                        Tag.workspace_id == workspace_id,
                        NodeTag.review_state == "proposed",
                        Node.workspace_id == workspace_id,
                        Node.archived_at.is_(None),
                        Node.deleted_at.is_(None),
                    ),
                    confidence=None,
                    created_at=Tag.created_at,
                    first=NodeTag.node_id,
                    second=NodeTag.tag_id,
                    after=after,
                    limit=limit,
                )
            )
        ).all()
    )
    book_rows = list(
        (
            await session.scalars(
                _review_page(
                    select(NodeBookBinding)
                    .join(Node, Node.id == NodeBookBinding.node_id)
                    .where(
                        NodeBookBinding.workspace_id == workspace_id,
                        _target_filter(NodeBookBinding.node_id, node_id, node_ids),
                        NodeBookBinding.review_state == "proposed",
                        NodeBookBinding.is_current,
                        Node.workspace_id == workspace_id,
                        Node.archived_at.is_(None),
                        Node.deleted_at.is_(None),
                    ),
                    confidence=NodeBookBinding.confidence,
                    created_at=NodeBookBinding.created_at,
                    first=NodeBookBinding.id,
                    second=None,
                    after=after,
                    limit=limit,
                )
            )
        ).all()
    )
    book_details = await proposed_edition_details(
        session,
        workspace_id=workspace_id,
        edition_ids={binding.edition_id for binding in book_rows},
    )
    decomposition_values = list(
        (
            await session.scalars(
                _review_page(
                    select(NodeDecompositionProposal)
                    .join(Node, Node.id == NodeDecompositionProposal.node_id)
                    .where(
                        NodeDecompositionProposal.workspace_id == workspace_id,
                        _target_filter(NodeDecompositionProposal.node_id, node_id, node_ids),
                        NodeDecompositionProposal.review_state == "proposed",
                        NodeDecompositionProposal.is_current,
                        Node.workspace_id == workspace_id,
                        Node.archived_at.is_(None),
                        Node.deleted_at.is_(None),
                    ),
                    confidence=NodeDecompositionProposal.confidence,
                    created_at=NodeDecompositionProposal.created_at,
                    first=NodeDecompositionProposal.id,
                    second=None,
                    after=after,
                    limit=limit,
                )
            )
        ).all()
    )
    document_rows = list(
        (
            await session.scalars(
                _review_page(
                    select(DocumentRevision)
                    .join(Node, Node.id == DocumentRevision.node_id)
                    .where(
                        DocumentRevision.workspace_id == workspace_id,
                        _target_filter(DocumentRevision.node_id, node_id, node_ids),
                        DocumentRevision.review_state == "proposed",
                        Node.workspace_id == workspace_id,
                        Node.archived_at.is_(None),
                        Node.deleted_at.is_(None),
                    ),
                    confidence=None,
                    created_at=DocumentRevision.created_at,
                    first=DocumentRevision.id,
                    second=None,
                    after=after,
                    limit=limit,
                )
            )
        ).all()
    )
    proposals = [
        _PendingProposal(
            id=value.id,
            node_id=value.node_id,
            subject_type="field",
            field_key=value.field_key,
            value=value.value,
            value_type="text",
            value_schema={},
            source_kind=value.source_kind,
            confidence=float(value.confidence) if value.confidence is not None else None,
            evidence_observation_id=value.evidence_observation_id,
            created_at=value.created_at,
            sort_key=_review_key(value.confidence, value.created_at, value.id, _NO_SECOND_ID),
        )
        for value in field_values
    ]
    proposals.extend(
        _PendingProposal(
            id=value.id,
            node_id=value.node_id,
            subject_type="attribute",
            field_key=definition.stable_key,
            value=value.value,
            unit=value.unit,
            value_type=definition.value_type,
            value_schema=definition.value_schema,
            source_kind=value.source_kind,
            confidence=float(value.confidence) if value.confidence is not None else None,
            evidence_observation_id=value.evidence_observation_id,
            created_at=value.created_at,
            sort_key=_review_key(value.confidence, value.created_at, value.id, _NO_SECOND_ID),
        )
        for value, definition in attribute_rows
    )
    proposals.extend(
        _PendingProposal(
            id=value.id,
            node_id=value.node_id,
            subject_type="taxon",
            field_key="taxonomy",
            value={"taxon_id": str(taxon.id), "display_name": taxon.display_name},
            value_type="taxon",
            value_schema={},
            source_kind=value.source_kind,
            confidence=float(value.confidence) if value.confidence is not None else None,
            evidence_observation_id=value.evidence_observation_id,
            created_at=value.created_at,
            sort_key=_review_key(value.confidence, value.created_at, value.id, _NO_SECOND_ID),
        )
        for value, taxon in taxon_rows
    )
    proposals.extend(
        _PendingProposal(
            id=_tag_proposal_id(value),
            node_id=value.node_id,
            subject_type="tag",
            field_key="tag",
            value=tag.name,
            value_type="text",
            value_schema={},
            source_kind=value.source_kind,
            confidence=None,
            evidence_observation_id=None,
            created_at=tag.created_at,
            sort_key=_review_key(None, tag.created_at, value.node_id, value.tag_id),
        )
        for value, tag in tag_rows
    )
    proposals.extend(
        _PendingProposal(
            id=value.id,
            node_id=value.node_id,
            subject_type="book_binding",
            field_key="book_edition",
            value=book_details[value.edition_id],
            value_type="book",
            value_schema={},
            source_kind=value.source_kind,
            confidence=float(value.confidence) if value.confidence is not None else None,
            evidence_observation_id=value.evidence_observation_id,
            created_at=value.created_at,
            sort_key=_review_key(value.confidence, value.created_at, value.id, _NO_SECOND_ID),
        )
        for value in book_rows
        if value.edition_id in book_details
    )
    proposals.extend(
        _PendingProposal(
            id=value.id,
            node_id=value.node_id,
            subject_type="decomposition",
            field_key="record_split",
            value=value.items,
            value_type="item_list",
            value_schema={"minimum_items": 2, "maximum_items": 50},
            source_kind=value.source_kind,
            confidence=float(value.confidence) if value.confidence is not None else None,
            evidence_observation_id=value.evidence_observation_id,
            created_at=value.created_at,
            sort_key=_review_key(value.confidence, value.created_at, value.id, _NO_SECOND_ID),
        )
        for value in decomposition_values
    )
    proposals.extend(
        _PendingProposal(
            id=value.id,
            node_id=value.node_id,
            subject_type="document",
            field_key="document",
            value={
                "revision_id": str(value.id),
                "completeness": value.completeness,
                "page_count": len(value.pages),
            },
            value_type="document",
            value_schema={},
            source_kind=value.source_kind,
            confidence=None,
            evidence_observation_id=None,
            created_at=value.created_at,
            sort_key=_review_key(None, value.created_at, value.id, _NO_SECOND_ID),
        )
        for value in document_rows
    )
    proposals.sort(key=lambda proposal: proposal.sort_key)
    has_more = len(proposals) > limit
    proposals = proposals[:limit]
    next_cursor = (
        _encode_review_position(proposals[-1].sort_key) if has_more and proposals else None
    )
    return proposals, next_cursor


async def _pending_proposal_count(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID | None = None,
    node_ids: list[uuid.UUID] | None = None,
) -> int:
    """Count pending proposals across every inbox subject before pagination."""
    field_count = await session.scalar(
        select(func.count(NodeFieldValue.id))
        .join(Node, Node.id == NodeFieldValue.node_id)
        .where(
            NodeFieldValue.workspace_id == workspace_id,
            _target_filter(NodeFieldValue.node_id, node_id, node_ids),
            NodeFieldValue.review_state == "proposed",
            NodeFieldValue.is_current,
            Node.workspace_id == workspace_id,
            Node.archived_at.is_(None),
            Node.deleted_at.is_(None),
        )
    )
    attribute_count = await session.scalar(
        select(func.count(NodeAttributeValue.id))
        .join(
            AttributeDefinition,
            AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
        )
        .join(Node, Node.id == NodeAttributeValue.node_id)
        .where(
            NodeAttributeValue.workspace_id == workspace_id,
            _target_filter(NodeAttributeValue.node_id, node_id, node_ids),
            AttributeDefinition.workspace_id == workspace_id,
            NodeAttributeValue.review_state == "proposed",
            NodeAttributeValue.is_current,
            Node.workspace_id == workspace_id,
            Node.archived_at.is_(None),
            Node.deleted_at.is_(None),
        )
    )
    taxon_count = await session.scalar(
        select(func.count(NodeTaxonValue.id))
        .join(Taxon, Taxon.id == NodeTaxonValue.taxon_id)
        .join(Node, Node.id == NodeTaxonValue.node_id)
        .where(
            NodeTaxonValue.workspace_id == workspace_id,
            _target_filter(NodeTaxonValue.node_id, node_id, node_ids),
            Taxon.workspace_id == workspace_id,
            NodeTaxonValue.review_state == "proposed",
            NodeTaxonValue.is_current,
            Node.workspace_id == workspace_id,
            Node.archived_at.is_(None),
            Node.deleted_at.is_(None),
        )
    )
    tag_count = await session.scalar(
        select(func.count(NodeTag.node_id))
        .join(Tag, Tag.id == NodeTag.tag_id)
        .join(Node, Node.id == NodeTag.node_id)
        .where(
            NodeTag.workspace_id == workspace_id,
            _target_filter(NodeTag.node_id, node_id, node_ids),
            Tag.workspace_id == workspace_id,
            NodeTag.review_state == "proposed",
            Node.workspace_id == workspace_id,
            Node.archived_at.is_(None),
            Node.deleted_at.is_(None),
        )
    )
    book_count = await session.scalar(
        select(func.count(NodeBookBinding.id))
        .join(BookEdition, BookEdition.id == NodeBookBinding.edition_id)
        .join(Node, Node.id == NodeBookBinding.node_id)
        .where(
            NodeBookBinding.workspace_id == workspace_id,
            _target_filter(NodeBookBinding.node_id, node_id, node_ids),
            BookEdition.workspace_id == workspace_id,
            NodeBookBinding.review_state == "proposed",
            NodeBookBinding.is_current,
            Node.workspace_id == workspace_id,
            Node.archived_at.is_(None),
            Node.deleted_at.is_(None),
        )
    )
    decomposition_count = await session.scalar(
        select(func.count(NodeDecompositionProposal.id))
        .join(Node, Node.id == NodeDecompositionProposal.node_id)
        .where(
            NodeDecompositionProposal.workspace_id == workspace_id,
            _target_filter(NodeDecompositionProposal.node_id, node_id, node_ids),
            NodeDecompositionProposal.review_state == "proposed",
            NodeDecompositionProposal.is_current,
            Node.workspace_id == workspace_id,
            Node.archived_at.is_(None),
            Node.deleted_at.is_(None),
        )
    )
    document_count = await session.scalar(
        select(func.count(DocumentRevision.id))
        .join(Node, Node.id == DocumentRevision.node_id)
        .where(
            DocumentRevision.workspace_id == workspace_id,
            _target_filter(DocumentRevision.node_id, node_id, node_ids),
            DocumentRevision.review_state == "proposed",
            Node.workspace_id == workspace_id,
            Node.archived_at.is_(None),
            Node.deleted_at.is_(None),
        )
    )
    return sum(
        int(count or 0)
        for count in (
            field_count,
            attribute_count,
            taxon_count,
            tag_count,
            book_count,
            decomposition_count,
            document_count,
        )
    )


async def _pending_affected_record_count(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID | None = None,
    node_ids: list[uuid.UUID] | None = None,
) -> int:
    """Count active records with pending proposals without applying inbox pagination."""
    pending_node_ids = union_all(
        select(NodeFieldValue.node_id).where(
            NodeFieldValue.workspace_id == workspace_id,
            _target_filter(NodeFieldValue.node_id, node_id, node_ids),
            NodeFieldValue.review_state == "proposed",
            NodeFieldValue.is_current,
        ),
        select(NodeAttributeValue.node_id).where(
            NodeAttributeValue.workspace_id == workspace_id,
            _target_filter(NodeAttributeValue.node_id, node_id, node_ids),
            NodeAttributeValue.review_state == "proposed",
            NodeAttributeValue.is_current,
        ),
        select(NodeTaxonValue.node_id).where(
            NodeTaxonValue.workspace_id == workspace_id,
            _target_filter(NodeTaxonValue.node_id, node_id, node_ids),
            NodeTaxonValue.review_state == "proposed",
            NodeTaxonValue.is_current,
        ),
        select(NodeTag.node_id).where(
            NodeTag.workspace_id == workspace_id,
            _target_filter(NodeTag.node_id, node_id, node_ids),
            NodeTag.review_state == "proposed",
        ),
        select(NodeBookBinding.node_id).where(
            NodeBookBinding.workspace_id == workspace_id,
            _target_filter(NodeBookBinding.node_id, node_id, node_ids),
            NodeBookBinding.review_state == "proposed",
            NodeBookBinding.is_current,
        ),
        select(DocumentRevision.node_id).where(
            DocumentRevision.workspace_id == workspace_id,
            _target_filter(DocumentRevision.node_id, node_id, node_ids),
            DocumentRevision.review_state == "proposed",
        ),
        select(NodeDecompositionProposal.node_id).where(
            NodeDecompositionProposal.workspace_id == workspace_id,
            _target_filter(NodeDecompositionProposal.node_id, node_id, node_ids),
            NodeDecompositionProposal.review_state == "proposed",
            NodeDecompositionProposal.is_current,
        ),
    ).subquery()
    count = await session.scalar(
        select(func.count(func.distinct(pending_node_ids.c.node_id)))
        .join(Node, Node.id == pending_node_ids.c.node_id)
        .where(
            Node.workspace_id == workspace_id,
            Node.archived_at.is_(None),
            Node.deleted_at.is_(None),
        )
    )
    return int(count or 0)


@router.get("", response_model=ReviewInbox)
async def review_inbox(
    principal: PrincipalDependency,
    session: DatabaseSession,
    limit: int = Query(default=100, ge=1, le=500),
    node_id: uuid.UUID | None = None,
    node_ids: Annotated[list[uuid.UUID] | None, Query(max_length=20)] = None,
    cursor: CursorQuery = None,
) -> ReviewInbox:
    if node_id is not None and node_ids is not None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Use either node_id or node_ids, not both",
        )
    affected_record_count = await _pending_affected_record_count(
        session,
        workspace_id=principal.workspace_id,
        node_id=node_id,
        node_ids=node_ids,
    )
    pending_count = await _pending_proposal_count(
        session,
        workspace_id=principal.workspace_id,
        node_id=node_id,
        node_ids=node_ids,
    )
    proposals, next_cursor = await _pending_proposals(
        session,
        workspace_id=principal.workspace_id,
        node_id=node_id,
        node_ids=node_ids,
        limit=limit,
        after=_decode_review_position(cursor),
    )
    ready_request_count = await ready_requests(session, principal.workspace_id)
    if not proposals:
        return ReviewInbox(
            proposals=[],
            affected_record_count=affected_record_count,
            pending_count=pending_count,
            ready_request_count=ready_request_count,
        )
    proposed_node_ids = {proposal.node_id for proposal in proposals}
    node_rows = (
        await session.execute(
            select(Node, NodeKind, CatalogueDocument)
            .join(NodeKind, NodeKind.id == Node.kind_id)
            .outerjoin(
                CatalogueDocument,
                (CatalogueDocument.node_id == Node.id)
                & (CatalogueDocument.workspace_id == principal.workspace_id),
            )
            .where(
                Node.workspace_id == principal.workspace_id,
                NodeKind.workspace_id == principal.workspace_id,
                Node.id.in_(proposed_node_ids),
                Node.archived_at.is_(None),
                Node.deleted_at.is_(None),
            )
        )
    ).all()
    node_context = {node.id: (node, kind, document) for node, kind, document in node_rows}
    observation_ids = {
        proposal.evidence_observation_id
        for proposal in proposals
        if proposal.evidence_observation_id is not None
    }
    observations = {
        observation.id: observation
        for observation in (
            await session.scalars(
                select(Observation).where(
                    Observation.workspace_id == principal.workspace_id,
                    Observation.id.in_(observation_ids),
                )
            )
        ).all()
    }
    media_by_observation: dict[uuid.UUID, list[ReviewEvidenceMediaView]] = {
        observation_id: [] for observation_id in observation_ids
    }
    if observation_ids:
        media_rows = (
            await session.execute(
                select(ObservationMedia, MediaAsset)
                .join(MediaAsset, MediaAsset.id == ObservationMedia.media_asset_id)
                .where(
                    ObservationMedia.workspace_id == principal.workspace_id,
                    MediaAsset.workspace_id == principal.workspace_id,
                    MediaAsset.status == "available",
                    ObservationMedia.observation_id.in_(observation_ids),
                )
                .order_by(ObservationMedia.observation_id, ObservationMedia.position)
            )
        ).all()
        for association, media in media_rows:
            bucket = media_by_observation[association.observation_id]
            if len(bucket) < 20:
                bucket.append(ReviewEvidenceMediaView(id=media.id, mime_type=media.mime_type))

    views: list[ReviewProposalView] = []
    for proposal in proposals:
        context = node_context.get(proposal.node_id)
        if context is None:
            continue
        node, kind, document = context
        observation = (
            observations.get(proposal.evidence_observation_id)
            if proposal.evidence_observation_id is not None
            else None
        )
        previous_value: JsonValue | None = None
        if proposal.subject_type == "field" and proposal.field_key == "title":
            previous_value = node.provisional_name
        elif proposal.subject_type == "field" and proposal.field_key == "description":
            previous_value = node.description
        views.append(
            ReviewProposalView(
                id=proposal.id,
                node_id=proposal.node_id,
                node_title=(
                    document.title
                    if document is not None and document.title
                    else node.provisional_name or f"Unnamed {kind.display_name.casefold()}"
                ),
                node_kind=kind.stable_key,
                representative_media_id=(
                    document.representative_media_id if document is not None else None
                ),
                subject_type=proposal.subject_type,
                field_key=proposal.field_key,
                value=proposal.value,
                unit=proposal.unit,
                value_type=proposal.value_type,
                value_schema=proposal.value_schema,
                previous_value=previous_value,
                source_kind=proposal.source_kind,
                confidence=proposal.confidence,
                evidence_note=observation.raw_user_text if observation is not None else None,
                evidence_media=(
                    media_by_observation.get(proposal.evidence_observation_id, [])
                    if proposal.evidence_observation_id is not None
                    else []
                ),
                created_at=proposal.created_at,
            )
        )
    return ReviewInbox(
        proposals=views,
        ready_request_count=ready_request_count,
        affected_record_count=affected_record_count,
        pending_count=pending_count,
        next_cursor=next_cursor,
        has_more=next_cursor is not None,
    )


async def _load_proposed_tag_bindings(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
) -> dict[uuid.UUID, tuple[NodeTag, Tag]]:
    rows = (
        await session.execute(
            select(NodeTag, Tag)
            .join(Tag, Tag.id == NodeTag.tag_id)
            .where(
                NodeTag.workspace_id == workspace_id,
                Tag.workspace_id == workspace_id,
                NodeTag.review_state == "proposed",
            )
        )
    ).all()
    return {_tag_proposal_id(value): (value, tag) for value, tag in rows}


async def _proposal_node_id(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    action: ReviewBatchDecision,
    tag_bindings: Mapping[uuid.UUID, tuple[NodeTag, Tag]],
) -> uuid.UUID:
    record: (
        NodeFieldValue
        | NodeAttributeValue
        | NodeTaxonValue
        | NodeBookBinding
        | NodeDecompositionProposal
        | DocumentRevision
        | None
    )
    if action.subject_type == "field":
        record = await session.scalar(
            select(NodeFieldValue).where(
                NodeFieldValue.id == action.proposal_id,
                NodeFieldValue.workspace_id == workspace_id,
                NodeFieldValue.review_state == "proposed",
                NodeFieldValue.is_current,
            )
        )
    elif action.subject_type == "attribute":
        record = await session.scalar(
            select(NodeAttributeValue).where(
                NodeAttributeValue.id == action.proposal_id,
                NodeAttributeValue.workspace_id == workspace_id,
                NodeAttributeValue.review_state == "proposed",
                NodeAttributeValue.is_current,
            )
        )
    elif action.subject_type == "taxon":
        record = await session.scalar(
            select(NodeTaxonValue).where(
                NodeTaxonValue.id == action.proposal_id,
                NodeTaxonValue.workspace_id == workspace_id,
                NodeTaxonValue.review_state == "proposed",
                NodeTaxonValue.is_current,
            )
        )
    elif action.subject_type == "book_binding":
        record = await session.scalar(
            select(NodeBookBinding).where(
                NodeBookBinding.id == action.proposal_id,
                NodeBookBinding.workspace_id == workspace_id,
                NodeBookBinding.review_state == "proposed",
                NodeBookBinding.is_current,
            )
        )
    elif action.subject_type == "document":
        record = await session.scalar(
            select(DocumentRevision).where(
                DocumentRevision.id == action.proposal_id,
                DocumentRevision.workspace_id == workspace_id,
                DocumentRevision.review_state == "proposed",
            )
        )
    elif action.subject_type == "decomposition":
        record = await session.scalar(
            select(NodeDecompositionProposal).where(
                NodeDecompositionProposal.id == action.proposal_id,
                NodeDecompositionProposal.workspace_id == workspace_id,
                NodeDecompositionProposal.review_state == "proposed",
                NodeDecompositionProposal.is_current,
            )
        )
    else:
        binding = tag_bindings.get(action.proposal_id)
        if binding is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
        return binding[0].node_id
    if record is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
    return record.node_id


def _text_edit(value: Any, *, maximum: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The edited value must contain text",
        )
    return value.strip()[:maximum]


async def _apply_one_decision(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    principal: CsrfPrincipal,
    action: ReviewBatchDecision,
    node: Node,
    expected_node_id: uuid.UUID,
    tag_bindings: Mapping[uuid.UUID, tuple[NodeTag, Tag]],
) -> None:
    before_value: JsonValue
    after_value: JsonValue | None
    if action.subject_type == "document":
        before_value = {"revision_id": str(action.proposal_id)}
        _, after_value = await decide_document_revision(
            session,
            workspace_id,
            node,
            action.proposal_id,
            action.decision,
            action.edited_value if isinstance(action.edited_value, dict) else None,
            principal.account_id,
        )
    elif action.subject_type == "decomposition":
        decomposition_record = await session.scalar(
            select(NodeDecompositionProposal)
            .where(
                NodeDecompositionProposal.id == action.proposal_id,
                NodeDecompositionProposal.workspace_id == workspace_id,
                NodeDecompositionProposal.review_state == "proposed",
                NodeDecompositionProposal.is_current,
            )
            .with_for_update()
        )
        if decomposition_record is None or decomposition_record.node_id != expected_node_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
        if action.decision != "reject":
            raise HTTPException(
                status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                detail="Use the split-record action to accept or edit a multi-item proposal",
            )
        before_value = decomposition_record.items
        decomposition_record.is_current = False
        decomposition_record.review_state = "rejected"
        after_value = None
    elif action.subject_type == "field":
        field_record = await session.scalar(
            select(NodeFieldValue)
            .where(
                NodeFieldValue.id == action.proposal_id,
                NodeFieldValue.workspace_id == workspace_id,
                NodeFieldValue.review_state == "proposed",
                NodeFieldValue.is_current,
            )
            .with_for_update()
        )
        if field_record is None or field_record.node_id != expected_node_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
        before_value = field_record.value
        if action.decision == "edit":
            edited_text = _text_edit(
                action.edited_value,
                maximum=1_000 if field_record.field_key == "title" else 20_000,
            )
            field_record.is_current = False
            field_record.review_state = "superseded"
            await session.flush()
            session.add(
                NodeFieldValue(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=field_record.node_id,
                    field_key=field_record.field_key,
                    value=edited_text,
                    source_kind="user",
                    confidence=None,
                    review_state="edited",
                    evidence_observation_id=field_record.evidence_observation_id,
                    stage_run_id=field_record.stage_run_id,
                    supersedes_id=field_record.id,
                    is_current=True,
                )
            )
            after_value = edited_text
        elif action.decision == "reject":
            field_record.is_current = False
            field_record.review_state = "rejected"
            after_value = None
        else:
            field_record.review_state = "accepted"
            after_value = field_record.value
        if action.decision != "reject" and isinstance(after_value, str):
            if field_record.field_key == "title":
                node.provisional_name = after_value.strip()[:320] or None
            elif field_record.field_key == "description":
                node.description = after_value
    elif action.subject_type == "attribute":
        row = (
            await session.execute(
                select(NodeAttributeValue, AttributeDefinition)
                .join(
                    AttributeDefinition,
                    AttributeDefinition.id == NodeAttributeValue.attribute_definition_id,
                )
                .where(
                    NodeAttributeValue.id == action.proposal_id,
                    NodeAttributeValue.workspace_id == workspace_id,
                    AttributeDefinition.workspace_id == workspace_id,
                    NodeAttributeValue.review_state == "proposed",
                    NodeAttributeValue.is_current,
                )
                .with_for_update()
            )
        ).one_or_none()
        if row is None or row[0].node_id != expected_node_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
        attribute_record, definition = row
        before_value = attribute_record.value
        if action.decision == "edit":
            edited_unit = (
                action.edited_unit if action.edited_unit is not None else attribute_record.unit
            )
            if edited_unit is None:
                default_unit = definition.value_schema.get("default_unit")
                if isinstance(default_unit, str) and default_unit:
                    edited_unit = default_unit
            _validate_attribute_value(definition, action.edited_value, edited_unit)
            normalized_text, numeric_value, boolean_value, date_value = _normalized_attribute_parts(
                action.edited_value
            )
            attribute_record.is_current = False
            attribute_record.review_state = "superseded"
            await session.flush()
            session.add(
                NodeAttributeValue(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=attribute_record.node_id,
                    attribute_definition_id=attribute_record.attribute_definition_id,
                    value=action.edited_value,
                    normalized_text=normalized_text,
                    numeric_value=numeric_value,
                    boolean_value=boolean_value,
                    date_value=date_value,
                    unit=edited_unit,
                    source_kind="user",
                    confidence=None,
                    review_state="edited",
                    evidence_observation_id=attribute_record.evidence_observation_id,
                    stage_run_id=attribute_record.stage_run_id,
                    supersedes_id=attribute_record.id,
                    is_current=True,
                )
            )
            after_value = action.edited_value
        elif action.decision == "reject":
            attribute_record.is_current = False
            attribute_record.review_state = "rejected"
            after_value = None
        else:
            attribute_record.review_state = "accepted"
            after_value = attribute_record.value
    elif action.subject_type == "taxon":
        taxon_record = await session.scalar(
            select(NodeTaxonValue)
            .where(
                NodeTaxonValue.id == action.proposal_id,
                NodeTaxonValue.workspace_id == workspace_id,
                NodeTaxonValue.review_state == "proposed",
                NodeTaxonValue.is_current,
            )
            .with_for_update()
        )
        if taxon_record is None or taxon_record.node_id != expected_node_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
        before_value = {"taxon_id": str(taxon_record.taxon_id)}
        if action.decision == "edit":
            taxonomy_edit = action.edited_value
            raw_taxon_id = (
                taxonomy_edit.get("taxon_id") if isinstance(taxonomy_edit, dict) else taxonomy_edit
            )
            try:
                taxon_id = uuid.UUID(str(raw_taxon_id))
            except (TypeError, ValueError) as error:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="A taxonomy edit requires an existing taxon_id",
                ) from error
            taxon = await require_active_category(
                session, workspace_id=workspace_id, category_id=taxon_id
            )
            duplicate = await session.scalar(
                select(NodeTaxonValue.id).where(
                    NodeTaxonValue.workspace_id == workspace_id,
                    NodeTaxonValue.node_id == taxon_record.node_id,
                    NodeTaxonValue.taxon_id == taxon.id,
                    NodeTaxonValue.is_current,
                    NodeTaxonValue.id != taxon_record.id,
                )
            )
            if duplicate is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="That taxonomy value is already attached to this record",
                )
            taxon_record.is_current = False
            taxon_record.review_state = "superseded"
            await session.flush()
            session.add(
                NodeTaxonValue(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=taxon_record.node_id,
                    taxon_id=taxon.id,
                    source_kind="user",
                    confidence=None,
                    review_state="edited",
                    evidence_observation_id=taxon_record.evidence_observation_id,
                    stage_run_id=taxon_record.stage_run_id,
                    supersedes_id=taxon_record.id,
                    is_current=True,
                )
            )
            after_value = {"taxon_id": str(taxon.id), "display_name": taxon.display_name}
        elif action.decision == "reject":
            taxon_record.is_current = False
            taxon_record.review_state = "rejected"
            after_value = None
        else:
            await require_active_category(
                session, workspace_id=workspace_id, category_id=taxon_record.taxon_id
            )
            taxon_record.review_state = "accepted"
            after_value = before_value
    elif action.subject_type == "book_binding":
        book_record = await session.scalar(
            select(NodeBookBinding)
            .where(
                NodeBookBinding.id == action.proposal_id,
                NodeBookBinding.workspace_id == workspace_id,
                NodeBookBinding.review_state == "proposed",
                NodeBookBinding.is_current,
            )
            .with_for_update()
        )
        if book_record is None or book_record.node_id != expected_node_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
        before_value = {"edition_id": str(book_record.edition_id)}
        if action.decision == "edit":
            book_edit = action.edited_value
            raw_edition_id = (
                book_edit.get("edition_id") if isinstance(book_edit, dict) else book_edit
            )
            try:
                edition_id = uuid.UUID(str(raw_edition_id))
            except (TypeError, ValueError) as error:
                raise HTTPException(
                    status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
                    detail="A book edit requires an existing edition_id",
                ) from error
            edition = await session.scalar(
                select(BookEdition).where(
                    BookEdition.id == edition_id,
                    BookEdition.workspace_id == workspace_id,
                )
            )
            if edition is None:
                raise HTTPException(
                    status_code=status.HTTP_404_NOT_FOUND,
                    detail="Book edition not found",
                )
            try:
                await apply_reviewed_book_kind(session, workspace_id=workspace_id, node=node)
            except BookBindingKindConflict as error:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT, detail=str(error)
                ) from error
            book_record.is_current = False
            book_record.review_state = "superseded"
            await set_model_candidate_fact_state(
                session, workspace_id=workspace_id, binding=book_record, state="superseded"
            )
            await session.flush()
            session.add(
                NodeBookBinding(
                    id=uuid.uuid7(),
                    workspace_id=workspace_id,
                    node_id=book_record.node_id,
                    edition_id=edition.id,
                    source_kind="user",
                    confidence=None,
                    review_state="edited",
                    evidence_observation_id=book_record.evidence_observation_id,
                    stage_run_id=book_record.stage_run_id,
                    supersedes_id=book_record.id,
                    is_current=True,
                )
            )
            after_value = {"edition_id": str(edition.id), "title": edition.title}
        elif action.decision == "reject":
            book_record.is_current = False
            book_record.review_state = "rejected"
            await set_model_candidate_fact_state(
                session, workspace_id=workspace_id, binding=book_record, state="rejected"
            )
            after_value = None
        else:
            try:
                await apply_reviewed_book_kind(session, workspace_id=workspace_id, node=node)
            except BookBindingKindConflict as error:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT, detail=str(error)
                ) from error
            book_record.review_state = "accepted"
            await set_model_candidate_fact_state(
                session, workspace_id=workspace_id, binding=book_record, state="accepted"
            )
            after_value = before_value
    else:
        binding = tag_bindings.get(action.proposal_id)
        if binding is None or binding[0].node_id != expected_node_id:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
        value, tag = binding
        tag_record = await session.scalar(
            select(NodeTag)
            .where(
                NodeTag.workspace_id == workspace_id,
                NodeTag.node_id == value.node_id,
                NodeTag.tag_id == value.tag_id,
                NodeTag.review_state == "proposed",
            )
            .with_for_update()
        )
        if tag_record is None:
            raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Proposal not found")
        before_value = tag.name
        if action.decision == "edit":
            edited_name = _text_edit(action.edited_value, maximum=160)
            replacement = await resolve_tag(
                session,
                workspace_id=workspace_id,
                name=edited_name,
            )
            existing = await session.scalar(
                select(NodeTag).where(
                    NodeTag.workspace_id == workspace_id,
                    NodeTag.node_id == tag_record.node_id,
                    NodeTag.tag_id == replacement.id,
                )
            )
            if existing is tag_record:
                tag_record.source_kind = "user"
                tag_record.review_state = "edited"
                after_value = replacement.name
            elif existing is not None:
                raise HTTPException(
                    status_code=status.HTTP_409_CONFLICT,
                    detail="That tag is already attached to this record",
                )
            else:
                await session.delete(tag_record)
                await session.flush()
                session.add(
                    NodeTag(
                        workspace_id=workspace_id,
                        node_id=expected_node_id,
                        tag_id=replacement.id,
                        source_kind="user",
                        review_state="edited",
                    )
                )
                after_value = replacement.name
        elif action.decision == "reject":
            await session.delete(tag_record)
            after_value = None
        else:
            tag_record.review_state = "accepted"
            after_value = tag.name

    session.add(
        ReviewDecision(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            subject_type=action.subject_type,
            subject_id=action.proposal_id,
            decision=action.decision,
            reviewer_account_id=principal.account_id,
            before_value=before_value,
            after_value=after_value,
            note=action.note,
            decided_at=datetime.now(UTC),
        )
    )


async def _pending_node_ids(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: set[uuid.UUID],
) -> set[uuid.UUID]:
    pending: set[uuid.UUID] = set()
    for model in (NodeFieldValue, NodeAttributeValue, NodeTaxonValue, NodeBookBinding):
        pending.update(
            (
                await session.scalars(
                    select(model.node_id).where(
                        model.workspace_id == workspace_id,
                        model.node_id.in_(node_ids),
                        model.review_state == "proposed",
                        model.is_current,
                    )
                )
            ).all()
        )
    pending.update(
        (
            await session.scalars(
                select(NodeTag.node_id).where(
                    NodeTag.workspace_id == workspace_id,
                    NodeTag.node_id.in_(node_ids),
                    NodeTag.review_state == "proposed",
                )
            )
        ).all()
    )
    pending.update(
        (
            await session.scalars(
                select(NodeDecompositionProposal.node_id).where(
                    NodeDecompositionProposal.workspace_id == workspace_id,
                    NodeDecompositionProposal.node_id.in_(node_ids),
                    NodeDecompositionProposal.review_state == "proposed",
                    NodeDecompositionProposal.is_current,
                )
            )
        ).all()
    )
    pending.update(
        (
            await session.scalars(
                select(DocumentRevision.node_id).where(
                    DocumentRevision.workspace_id == workspace_id,
                    DocumentRevision.node_id.in_(node_ids),
                    DocumentRevision.review_state == "proposed",
                )
            )
        ).all()
    )
    return pending


async def _resolve_edited_review_tags(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    actions: list[ReviewBatchDecision],
) -> None:
    """Acquire batch tag locks in one canonical order before applying reviews."""

    edited_names = [
        _text_edit(action.edited_value, maximum=160)
        for action in actions
        if action.subject_type == "tag" and action.decision == "edit"
    ]
    for name in sorted(edited_names, key=normalized_tag_name):
        await resolve_tag(session, workspace_id=workspace_id, name=name)


async def _decide_actions(
    session: AsyncSession,
    *,
    principal: CsrfPrincipal,
    operation_id: uuid.UUID,
    actions: list[ReviewBatchDecision],
) -> list[Node]:
    ordered_actions = sorted(actions, key=lambda action: str(action.proposal_id))
    tag_bindings = (
        await _load_proposed_tag_bindings(
            session,
            workspace_id=principal.workspace_id,
        )
        if any(action.subject_type == "tag" for action in ordered_actions)
        else {}
    )
    proposal_nodes = {
        action.proposal_id: await _proposal_node_id(
            session,
            workspace_id=principal.workspace_id,
            action=action,
            tag_bindings=tag_bindings,
        )
        for action in ordered_actions
    }
    node_ids = set(proposal_nodes.values())
    nodes = list(
        (
            await session.scalars(
                select(Node)
                .where(
                    Node.workspace_id == principal.workspace_id,
                    Node.id.in_(node_ids),
                    Node.deleted_at.is_(None),
                )
                .order_by(Node.id)
                .with_for_update()
            )
        ).all()
    )
    node_by_id = {node.id: node for node in nodes}
    if node_ids != node_by_id.keys():
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Record not found")
    await _resolve_edited_review_tags(
        session,
        workspace_id=principal.workspace_id,
        actions=ordered_actions,
    )
    for action in ordered_actions:
        await _apply_one_decision(
            session,
            workspace_id=principal.workspace_id,
            principal=principal,
            action=action,
            node=node_by_id[proposal_nodes[action.proposal_id]],
            expected_node_id=proposal_nodes[action.proposal_id],
            tag_bindings=tag_bindings,
        )
    await session.flush()
    pending = await _pending_node_ids(
        session,
        workspace_id=principal.workspace_id,
        node_ids=node_ids,
    )
    actions_by_node: dict[uuid.UUID, list[ReviewBatchDecision]] = {
        node_id: [] for node_id in node_ids
    }
    for action in actions:
        actions_by_node[proposal_nodes[action.proposal_id]].append(action)
    for node in nodes:
        if node.archived_at is None:
            node.record_state = "needs_review" if node.id in pending else "ready"
        node.version += 1
        node_operation_id = uuid.uuid5(operation_id, str(node.id))
        _record_node_change(
            session,
            node=node,
            principal=principal,
            operation="proposals_reviewed",
            operation_id=node_operation_id,
            changed_fields={
                "review_operation_id": str(operation_id),
                "decisions": [
                    {
                        "proposal_id": str(action.proposal_id),
                        "subject_type": action.subject_type,
                        "decision": action.decision,
                    }
                    for action in actions_by_node[node.id]
                ],
            },
        )
    await session.flush()
    for node in nodes:
        await project_catalogue_node(
            session,
            workspace_id=principal.workspace_id,
            node_id=node.id,
            source_version=node.version,
        )
    return nodes


@router.post("/decisions", response_model=ReviewBatchResult)
async def decide_proposals(
    request: ReviewBatchAction,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> ReviewBatchResult:
    serialized = request.model_dump_json(exclude={"operation_id"}, exclude_none=False).encode()
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:review-decisions",
        idempotency_key=idempotency_key or str(request.operation_id),
        http_method="POST",
        request_path="/api/v1/review/decisions",
        digest=request_digest(serialized),
    )
    if attempt.replay_body is not None:
        return ReviewBatchResult.model_validate(attempt.replay_body)
    await lock_category_tree(session, principal.workspace_id)
    nodes = await _decide_actions(
        session,
        principal=principal,
        operation_id=request.operation_id,
        actions=request.actions,
    )
    response = ReviewBatchResult(
        operation_id=request.operation_id,
        decided=len(request.actions),
        affected_node_ids=sorted((node.id for node in nodes), key=str),
    )
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="review_batch",
        resource_id=request.operation_id,
    )
    await session.commit()
    return response


@router.post("/{proposal_id}/decide", response_model=NodeDetail)
async def decide_proposal(
    proposal_id: uuid.UUID,
    request: ReviewAction,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    idempotency_key: str | None = Header(default=None, alias="Idempotency-Key", max_length=128),
) -> NodeDetail:
    serialized = request.model_dump_json(exclude={"operation_id"}, exclude_none=False).encode()
    attempt = await begin_idempotent_operation(
        session,
        workspace_id=principal.workspace_id,
        scope_key="workspace:review-decision",
        idempotency_key=idempotency_key or str(request.operation_id),
        http_method="POST",
        request_path=f"/api/v1/review/{proposal_id}/decide",
        digest=request_digest(f"{proposal_id}:".encode() + serialized),
    )
    if attempt.replay_body is not None:
        return NodeDetail.model_validate(attempt.replay_body)
    await lock_category_tree(session, principal.workspace_id)
    action = ReviewBatchDecision(
        proposal_id=proposal_id,
        subject_type=request.subject_type,
        decision=request.decision,
        edited_value=request.edited_value,
        edited_unit=request.edited_unit,
        note=request.note,
    )
    nodes = await _decide_actions(
        session,
        principal=principal,
        operation_id=request.operation_id,
        actions=[action],
    )
    response = await node_detail(session, principal.workspace_id, nodes[0].id)
    complete_idempotent_operation(
        attempt,
        response_status=status.HTTP_200_OK,
        response_body=response.model_dump(mode="json"),
        resource_type="node",
        resource_id=nodes[0].id,
    )
    await session.commit()
    return response
