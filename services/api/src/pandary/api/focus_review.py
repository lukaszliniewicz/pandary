"""Read-only, evidence-first inbox for the keyboard-focused review workspace.

This deliberately does not blend proposal or reclassification state into the
slide stream.  Those remain owned by their dedicated review surfaces.  A slide
is one durable ``(node_id, observation_id)`` evidence association.
"""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import math
import uuid
from collections.abc import Collection, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from itertools import islice
from typing import Annotated, Literal
from typing import cast as type_cast

from fastapi import APIRouter, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import String, and_, cast, func, literal, or_, select, union
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql.elements import ColumnElement, SQLColumnExpression
from sqlalchemy.sql.selectable import Select, Subquery
from sqlalchemy.types import UserDefinedType

from pandary.api.media import (
    UploadSessionManifest,
    UploadSessionView,
    create_upload_session_for_entry,
)
from pandary.config import Settings
from pandary.db.models import (
    DocumentRevision,
    IngestionBatch,
    IngestionEntry,
    MediaAsset,
    Node,
    NodeDecompositionProposal,
    NodeKind,
    Observation,
    ObservationMedia,
    ObservationNodeLink,
    ProcessingRun,
)
from pandary.dependencies import (
    CsrfPrincipal,
    DatabaseSession,
    PrincipalDependency,
    SettingsDependency,
)
from pandary.domain.display_titles import (
    DisplayTitle,
    resolve_display_descriptions,
    resolve_display_titles,
)
from pandary.domain.requests import has_open_request
from pandary.media.derivatives import CropIntentError, parse_crop_intent

router = APIRouter(prefix="/review", tags=["review"])

FocusFilter = Literal["later", "needs_review", "all_editable"]
_CURSOR_VERSION = 3
# A PostgreSQL snapshot carries an in-progress transaction list.  Eight KiB stays
# within common request-target limits while bounding parser/signing work.
_CURSOR_MAX_LENGTH = 8_192
_CURSOR_SNAPSHOT_MAX_LENGTH = 5_500
_MEDIA_PREVIEW_LIMIT = 4
_DECOMPOSITION_MAX_ITEMS = 50
_DECOMPOSITION_IMAGE_MEDIA_LIMIT = 50
_DECOMPOSITION_ITEM_MAX_BYTES = 16 * 1024
_DECOMPOSITION_TOTAL_MAX_BYTES = 128 * 1024
_RAW_USER_TEXT_MAX_BYTES = 2_000
_NODE_DESCRIPTION_MAX_BYTES = 4_000
_NODE_PROPERTIES_MAX_BYTES = 4_000
_PROPERTIES_MAX_DEPTH = 4
_PROPERTIES_MAX_ITEMS = 20
_PROPERTIES_MAX_STRING_BYTES = 512
_ACTIVE_RUN_STATES = frozenset({"pending", "runnable", "running", "retry_wait", "waiting_external"})
_TERMINAL_RUN_STATES = frozenset(
    {
        "succeeded",
        "partially_succeeded",
        "needs_review",
        "failed_permanent",
        "cancelled",
        "superseded",
    }
)


class FocusReviewMediaView(BaseModel):
    media_asset_id: uuid.UUID
    mime_type: str
    byte_size: int
    width: int | None = Field(ge=1)
    height: int | None = Field(ge=1)
    role: str
    position: int
    content_url: str


class FocusReviewProcessingRunView(BaseModel):
    run_id: uuid.UUID
    state: str
    active: bool
    terminal: bool
    requested_at: datetime
    finished_at: datetime | None


class FocusReviewDecompositionProposalView(BaseModel):
    """Safe, proposal-only split hint for one exact Focus evidence pair.

    This is deliberately not a generic serialization of the persisted proposal.
    Lifecycle and provenance internals stay on the review/lineage endpoints; the
    Focus client receives only the information it needs to populate a split
    editor for the evidence currently on screen.
    """

    id: uuid.UUID
    evidence_observation_id: uuid.UUID
    items: list[dict[str, object]] = Field(
        min_length=2,
        max_length=_DECOMPOSITION_MAX_ITEMS,
    )
    evidence_media_ids: list[uuid.UUID] = Field(
        max_length=_DECOMPOSITION_IMAGE_MEDIA_LIMIT,
    )
    confidence: float | None
    source_kind: str = Field(max_length=32)
    created_at: datetime


class FocusReviewSlideView(BaseModel):
    """Bounded projection for an evidence-centric Focus Review slide.

    ``parent_id`` is intentionally exposed instead of a recursive placement path.
    A future path projection can be batch-loaded once the Focus workspace consumes
    it; doing that here would make the hot inbox query recursively proportional to
    every slide's containment depth.
    """

    slide_id: str
    node_id: uuid.UUID
    observation_id: uuid.UUID
    fifo_at: datetime
    observed_at: datetime | None
    received_at: datetime
    node_version: int
    node_state: str
    node_kind: str
    node_title: str
    node_title_suggested: bool = Field(
        default=False,
        description="The title is an unreviewed proposal, shown until one is accepted.",
    )
    node_description: str | None = Field(max_length=_NODE_DESCRIPTION_MAX_BYTES)
    node_description_truncated: bool
    node_description_suggested: bool = Field(
        default=False,
        description="The description is an unreviewed proposal, shown until one is accepted.",
    )
    node_properties: dict[str, object] = Field(
        description="Deterministic, bounded preview of the stored node properties."
    )
    node_properties_truncated: bool
    parent_id: uuid.UUID | None
    representative_media_id: uuid.UUID | None
    raw_user_text: str | None = Field(max_length=_RAW_USER_TEXT_MAX_BYTES)
    raw_user_text_truncated: bool
    barcode_value: str | None
    media: list[FocusReviewMediaView] = Field(
        default_factory=list,
        max_length=_MEDIA_PREVIEW_LIMIT,
    )
    available_media_count: int
    available_media_truncated: bool
    processing_run: FocusReviewProcessingRunView | None = None
    decomposition_proposal: FocusReviewDecompositionProposalView | None
    pending_document_revision_count: int = 0
    latest_document_revision_id: uuid.UUID | None = None
    manual_split_allowed: bool


class FocusReviewInbox(BaseModel):
    slides: list[FocusReviewSlideView]
    next_cursor: str | None = Field(default=None, max_length=_CURSOR_MAX_LENGTH)
    total: int | None = Field(
        default=None,
        description="Slides matching the filter on the first page; null on later pages.",
    )
    skipped_node_ids: list[uuid.UUID] = Field(
        default_factory=list,
        description=(
            "Requested records with no slide: no associated observation, or archived,"
            " deleted or outside the workspace."
        ),
    )


class FocusReviewEvidenceUploadCreate(UploadSessionManifest):
    """Browser audio upload manifest for one server-resolved Later capture."""

    model_config = ConfigDict(extra="forbid")

    node_id: uuid.UUID
    observation_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class _FocusCursor:
    workspace_id: uuid.UUID
    filter: FocusFilter
    snapshot: str
    fifo_at: datetime
    node_id: uuid.UUID
    observation_id: uuid.UUID


@dataclass(frozen=True, slots=True)
class _FocusRow:
    node: Node
    observation: Observation
    kind: NodeKind
    fifo_at: datetime


class _PostgresXid8(UserDefinedType[str]):
    """PostgreSQL's full-width transaction-ID type, used only in SQL casts."""

    cache_ok = True

    def get_col_spec(self, **_kw: object) -> str:
        return "xid8"


class _PostgresSnapshot(UserDefinedType[str]):
    """PostgreSQL snapshot token type, used only in SQL casts."""

    cache_ok = True

    def get_col_spec(self, **_kw: object) -> str:
        return "pg_snapshot"


def _cursor_key(settings: Settings) -> bytes:
    """Derive a purpose-specific signing key without adding operator config."""

    material = settings.auth_active_key
    if isinstance(material, str):
        material = material.encode("utf-8")
    return hmac.digest(material, b"pandary/focus-review-cursor/v1", hashlib.sha256)


def _encode_cursor(cursor: _FocusCursor, *, settings: Settings) -> str:
    payload = {
        "v": _CURSOR_VERSION,
        "w": str(cursor.workspace_id),
        "f": cursor.filter,
        "s": cursor.snapshot,
        "t": _canonical_datetime(cursor.fifo_at),
        "n": str(cursor.node_id),
        "o": str(cursor.observation_id),
    }
    encoded = base64.urlsafe_b64encode(
        json.dumps(payload, separators=(",", ":"), sort_keys=True).encode("utf-8")
    ).rstrip(b"=")
    signature = base64.urlsafe_b64encode(
        hmac.digest(_cursor_key(settings), encoded, hashlib.sha256)
    ).rstrip(b"=")
    return f"{encoded.decode('ascii')}.{signature.decode('ascii')}"


def _invalid_cursor() -> HTTPException:
    return HTTPException(
        status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
        detail="Invalid focus review cursor",
    )


def _decode_cursor(
    value: str,
    *,
    settings: Settings,
    workspace_id: uuid.UUID,
    filter: FocusFilter,
) -> _FocusCursor:
    if not value or not value.isascii() or len(value) > _CURSOR_MAX_LENGTH or value.count(".") != 1:
        raise _invalid_cursor()
    encoded, supplied_signature = value.encode("ascii").split(b".", maxsplit=1)
    if not encoded or not supplied_signature:
        raise _invalid_cursor()
    expected_signature = base64.urlsafe_b64encode(
        hmac.digest(_cursor_key(settings), encoded, hashlib.sha256)
    ).rstrip(b"=")
    if not hmac.compare_digest(supplied_signature, expected_signature):
        raise _invalid_cursor()
    try:
        padding = b"=" * (-len(encoded) % 4)
        decoded = base64.urlsafe_b64decode(encoded + padding)
        if base64.urlsafe_b64encode(decoded).rstrip(b"=") != encoded:
            raise ValueError("non-canonical cursor payload encoding")
        payload = json.loads(decoded)
        if not isinstance(payload, dict) or set(payload) != {"v", "w", "f", "s", "t", "n", "o"}:
            raise ValueError("invalid cursor payload")
        encoded_workspace_id = payload["w"]
        encoded_filter = payload["f"]
        encoded_snapshot = payload["s"]
        encoded_fifo = payload["t"]
        encoded_node_id = payload["n"]
        encoded_observation_id = payload["o"]
        if not all(
            isinstance(item, str)
            for item in (
                encoded_workspace_id,
                encoded_filter,
                encoded_snapshot,
                encoded_fifo,
                encoded_node_id,
                encoded_observation_id,
            )
        ):
            raise ValueError("invalid cursor value type")
        parsed_workspace_id = uuid.UUID(encoded_workspace_id)
        parsed_fifo = datetime.fromisoformat(encoded_fifo)
        parsed_node_id = uuid.UUID(encoded_node_id)
        parsed_observation_id = uuid.UUID(encoded_observation_id)
        if (
            encoded_workspace_id != str(parsed_workspace_id)
            or not _is_canonical_postgres_snapshot(encoded_snapshot)
            or encoded_fifo != _canonical_datetime(parsed_fifo)
            or encoded_node_id != str(parsed_node_id)
            or encoded_observation_id != str(parsed_observation_id)
        ):
            raise ValueError("non-canonical cursor value")
        cursor = _FocusCursor(
            workspace_id=parsed_workspace_id,
            filter=encoded_filter,
            snapshot=encoded_snapshot,
            fifo_at=parsed_fifo,
            node_id=parsed_node_id,
            observation_id=parsed_observation_id,
        )
    except (KeyError, TypeError, ValueError, json.JSONDecodeError) as error:
        raise _invalid_cursor() from error
    if (
        payload.get("v") != _CURSOR_VERSION
        or cursor.workspace_id != workspace_id
        or cursor.filter != filter
        or cursor.fifo_at.tzinfo is None
    ):
        raise _invalid_cursor()
    return cursor


def _canonical_datetime(value: datetime) -> str:
    if value.tzinfo is None:
        raise ValueError("Focus Review cursors require timezone-aware timestamps")
    return value.astimezone(UTC).isoformat()


def _is_canonical_postgres_snapshot(value: str) -> bool:
    """Accept PostgreSQL's canonical ``xmin:xmax:xip_list`` wire form only."""

    if not value or not value.isascii() or len(value) > _CURSOR_SNAPSHOT_MAX_LENGTH:
        return False
    components = value.split(":")
    if len(components) != 3 or not components[0].isdigit() or not components[1].isdigit():
        return False
    xmin = int(components[0])
    xmax = int(components[1])
    if components[0] != str(xmin) or components[1] != str(xmax) or xmin > xmax:
        return False
    if not components[2]:
        return True
    xips = components[2].split(",")
    if not all(xip.isdigit() and xip == str(int(xip)) for xip in xips):
        return False
    xip_numbers = [int(xip) for xip in xips]
    return (
        all(xmin <= xip < xmax for xip in xip_numbers)
        and xip_numbers == sorted(xip_numbers)
        and len(xip_numbers) == len(set(xip_numbers))
    )


def _bounded_text(value: str | None, *, max_bytes: int) -> tuple[str | None, bool]:
    if value is None:
        return None, False
    encoded = value.encode("utf-8")
    if len(encoded) <= max_bytes:
        return value, False
    return encoded[:max_bytes].decode("utf-8", errors="ignore"), True


def _bounded_json_value(value: object, *, depth: int = 0) -> tuple[object, bool]:
    if depth >= _PROPERTIES_MAX_DEPTH:
        return None, True
    if value is None or isinstance(value, bool | int):
        return value, False
    if isinstance(value, float):
        return (value, False) if math.isfinite(value) else (None, True)
    if isinstance(value, str):
        return _bounded_text(value, max_bytes=_PROPERTIES_MAX_STRING_BYTES)
    if isinstance(value, dict):
        preview: dict[str, object] = {}
        truncated = len(value) > _PROPERTIES_MAX_ITEMS
        selected = list(islice(value.items(), _PROPERTIES_MAX_ITEMS))
        for key, child in sorted(selected, key=lambda item: str(item[0])):
            preview_value, preview_truncated = _bounded_json_value(child, depth=depth + 1)
            preview[str(key)] = preview_value
            truncated = truncated or preview_truncated
        return preview, truncated
    if isinstance(value, list):
        preview_list: list[object] = []
        truncated = len(value) > _PROPERTIES_MAX_ITEMS
        for child in islice(value, _PROPERTIES_MAX_ITEMS):
            preview_value, preview_truncated = _bounded_json_value(child, depth=depth + 1)
            preview_list.append(preview_value)
            truncated = truncated or preview_truncated
        return preview_list, truncated
    return None, True


def _bounded_properties(value: Mapping[str, object]) -> tuple[dict[str, object], bool]:
    preview, truncated = _bounded_json_value(value)
    if not isinstance(preview, dict):
        return {}, True
    try:
        encoded = json.dumps(
            preview,
            ensure_ascii=False,
            allow_nan=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode("utf-8")
    except TypeError, ValueError:
        return {}, True
    if len(encoded) > _NODE_PROPERTIES_MAX_BYTES:
        return {}, True
    return preview, truncated


def _node_title(display: DisplayTitle | None, kind: NodeKind) -> str:
    title = display.title.strip() if display is not None and display.title else ""
    return title or f"Unclassified {kind.display_name.casefold()}"


def _title_is_suggestion(display: DisplayTitle | None) -> bool:
    return bool(display and display.suggested and display.title and display.title.strip())


def _slide_id(node_id: uuid.UUID, observation_id: uuid.UUID) -> str:
    return f"{node_id}:{observation_id}"


def _snapshot_visible(
    insert_xid: SQLColumnExpression[str | None], snapshot: str
) -> ColumnElement[bool]:
    """Return a durable PG17 snapshot predicate for a persisted insertion XID.

    A NULL identity denotes evidence created before this feature and is baseline
    visible.  We never inspect the mutable system ``xmin`` column: the persisted
    full-width XID lets a signed snapshot remain meaningful across requests.
    """

    return or_(
        insert_xid.is_(None),
        func.pg_visible_in_snapshot(
            cast(insert_xid, _PostgresXid8()),
            cast(literal(snapshot), _PostgresSnapshot()),
        ),
    )


def _associated_pairs(
    *,
    workspace_id: uuid.UUID,
    snapshot: str,
    node_ids: Collection[uuid.UUID] | None = None,
) -> Subquery:
    """A UNION (not UNION ALL) de-duplicates direct and origin-link associations.

    ``node_ids`` bounds both branches, so a lookup for a few records does not
    build every pair in the workspace.
    """

    direct_pairs = select(
        Observation.node_id.label("node_id"),
        Observation.id.label("observation_id"),
    ).where(
        Observation.workspace_id == workspace_id,
        Observation.node_id.is_not(None),
        _snapshot_visible(Observation.insert_xid, snapshot),
    )
    linked_pairs = (
        select(
            ObservationNodeLink.node_id.label("node_id"),
            ObservationNodeLink.observation_id.label("observation_id"),
        )
        .join(
            Observation,
            (Observation.id == ObservationNodeLink.observation_id)
            & (Observation.workspace_id == ObservationNodeLink.workspace_id),
        )
        .where(
            ObservationNodeLink.workspace_id == workspace_id,
            _snapshot_visible(Observation.insert_xid, snapshot),
            _snapshot_visible(ObservationNodeLink.insert_xid, snapshot),
        )
    )
    if node_ids is not None:
        direct_pairs = direct_pairs.where(Observation.node_id.in_(node_ids))
        linked_pairs = linked_pairs.where(ObservationNodeLink.node_id.in_(node_ids))
    return union(direct_pairs, linked_pairs).subquery("focus_review_observation_node_pairs")


def _deferred_entry_pairs(*, workspace_id: uuid.UUID) -> Subquery:
    return (
        select(
            IngestionEntry.node_id.label("node_id"),
            IngestionEntry.observation_id.label("observation_id"),
        )
        .join(
            IngestionBatch,
            (IngestionBatch.id == IngestionEntry.batch_id)
            & (IngestionBatch.workspace_id == IngestionEntry.workspace_id),
        )
        .where(
            IngestionEntry.workspace_id == workspace_id,
            IngestionEntry.node_id.is_not(None),
            IngestionEntry.observation_id.is_not(None),
            IngestionBatch.manifest["processing_intent"].as_string() == "none",
        )
        .distinct()
        .subquery("focus_review_deferred_ingestion_pairs")
    )


async def _later_entry_for_evidence_upload(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    observation_id: uuid.UUID,
) -> IngestionEntry:
    """Resolve the one deterministic deferred-ingestion authority for a slide.

    The browser submits only the durable slide identity.  This query establishes
    the ingestion entry server-side, so a client cannot attach bytes to a
    different capture by supplying an arbitrary entry ID.  A broad 422 response
    intentionally covers absent, cross-workspace, and mismatched identities.
    """

    entry = await session.scalar(
        select(IngestionEntry)
        .join(
            IngestionBatch,
            (IngestionBatch.id == IngestionEntry.batch_id)
            & (IngestionBatch.workspace_id == IngestionEntry.workspace_id),
        )
        .join(
            Node,
            (Node.id == IngestionEntry.node_id)
            & (Node.workspace_id == IngestionEntry.workspace_id),
        )
        .join(
            Observation,
            (Observation.id == IngestionEntry.observation_id)
            & (Observation.workspace_id == IngestionEntry.workspace_id),
        )
        .where(
            IngestionEntry.workspace_id == workspace_id,
            IngestionEntry.node_id == node_id,
            IngestionEntry.observation_id == observation_id,
            IngestionBatch.manifest["processing_intent"].as_string() == "none",
            Node.id == node_id,
            Node.workspace_id == workspace_id,
            Node.record_state == "captured",
            Node.archived_at.is_(None),
            Node.deleted_at.is_(None),
            Observation.id == observation_id,
            Observation.workspace_id == workspace_id,
        )
        .order_by(IngestionEntry.created_at, IngestionEntry.id)
        .limit(1)
    )
    if entry is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="The capture cannot accept Later evidence",
        )
    return entry


async def _current_snapshot(session: AsyncSession) -> str:
    """Establish the one PostgreSQL snapshot shared by every read of a request."""

    snapshot = await session.scalar(select(cast(func.pg_current_snapshot(), String)))
    if snapshot is None:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to establish Focus Review snapshot",
        )
    if len(snapshot) > _CURSOR_SNAPSHOT_MAX_LENGTH:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Focus Review snapshot is too large; retry shortly",
        )
    if not _is_canonical_postgres_snapshot(snapshot):
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Unable to establish Focus Review snapshot",
        )
    return snapshot


def _focus_query(
    *,
    workspace_id: uuid.UUID,
    filter: FocusFilter,
    snapshot: str,
) -> tuple[Select[tuple[Node, Observation, NodeKind, datetime]], ColumnElement[datetime]]:
    """Build the shared row source so a page and its total cannot drift apart."""

    pairs = _associated_pairs(workspace_id=workspace_id, snapshot=snapshot)
    fifo_at = func.coalesce(Observation.captured_at, Observation.received_at).label("fifo_at")
    query = (
        select(Node, Observation, NodeKind, fifo_at)
        .join(pairs, pairs.c.node_id == Node.id)
        .join(
            Observation,
            (Observation.id == pairs.c.observation_id)
            & (Observation.workspace_id == Node.workspace_id),
        )
        .join(
            NodeKind,
            (NodeKind.id == Node.kind_id) & (NodeKind.workspace_id == Node.workspace_id),
        )
        .where(
            Node.workspace_id == workspace_id,
            Node.archived_at.is_(None),
            Node.deleted_at.is_(None),
        )
    )
    if filter == "later":
        deferred_pairs = _deferred_entry_pairs(workspace_id=workspace_id)
        query = query.join(
            deferred_pairs,
            (deferred_pairs.c.node_id == pairs.c.node_id)
            & (deferred_pairs.c.observation_id == pairs.c.observation_id),
        ).where(Node.record_state == "captured", ~has_open_request(workspace_id, Node.id))
    else:
        query = query.where(~NodeKind.is_structural, NodeKind.archived_at.is_(None))
        if filter == "needs_review":
            query = query.where(Node.record_state == "needs_review")
    return query, fifo_at


async def _focus_rows(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    filter: FocusFilter,
    limit: int,
    cursor: _FocusCursor | None,
    snapshot: str,
) -> list[_FocusRow]:
    query, fifo_at = _focus_query(workspace_id=workspace_id, filter=filter, snapshot=snapshot)
    if cursor is not None:
        query = query.where(
            or_(
                fifo_at > cursor.fifo_at,
                and_(fifo_at == cursor.fifo_at, Node.id > cursor.node_id),
                and_(
                    fifo_at == cursor.fifo_at,
                    Node.id == cursor.node_id,
                    Observation.id > cursor.observation_id,
                ),
            )
        )
    result = await session.execute(
        query.order_by(fifo_at, Node.id, Observation.id).limit(limit + 1)
    )
    return [
        _FocusRow(node=node, observation=observation, kind=kind, fifo_at=order_time)
        for node, observation, kind, order_time in result.tuples().all()
    ]


async def _focus_total(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    filter: FocusFilter,
    snapshot: str,
) -> int:
    """Count the same rows as the first page, without its cursor or limit."""

    query, _fifo_at = _focus_query(workspace_id=workspace_id, filter=filter, snapshot=snapshot)
    total = await session.scalar(select(func.count()).select_from(query.subquery()))
    return int(total or 0)


async def _focus_rows_for_nodes(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_ids: list[uuid.UUID],
    snapshot: str,
) -> list[_FocusRow]:
    """Choose one associated observation per requested record, in request order.

    Representative media wins over recency so a Find result opens on the
    evidence the catalogue already shows for it; otherwise the newest
    observation is used.
    """

    if not node_ids:
        return []
    pairs = _associated_pairs(workspace_id=workspace_id, snapshot=snapshot, node_ids=node_ids)
    fifo_at = func.coalesce(Observation.captured_at, Observation.received_at)
    holds_representative_media = (
        select(literal(1))
        .select_from(ObservationMedia)
        .where(
            ObservationMedia.workspace_id == workspace_id,
            ObservationMedia.observation_id == Observation.id,
            ObservationMedia.media_asset_id == Node.representative_media_id,
        )
        .exists()
    )
    ranked = (
        select(
            Node.id.label("node_id"),
            Observation.id.label("observation_id"),
            NodeKind.id.label("kind_id"),
            fifo_at.label("fifo_at"),
            func.row_number()
            .over(
                partition_by=Node.id,
                order_by=(
                    holds_representative_media.desc(),
                    fifo_at.desc(),
                    Observation.id.desc(),
                ),
            )
            .label("rank"),
        )
        .join(pairs, pairs.c.node_id == Node.id)
        .join(
            Observation,
            (Observation.id == pairs.c.observation_id)
            & (Observation.workspace_id == Node.workspace_id),
        )
        .join(
            NodeKind,
            (NodeKind.id == Node.kind_id) & (NodeKind.workspace_id == Node.workspace_id),
        )
        .where(
            Node.workspace_id == workspace_id,
            Node.archived_at.is_(None),
            Node.deleted_at.is_(None),
            Node.id.in_(node_ids),
        )
        .subquery("focus_review_requested_node_ranked")
    )
    result = await session.execute(
        select(Node, Observation, NodeKind, ranked.c.fifo_at)
        .join(ranked, ranked.c.node_id == Node.id)
        .join(Observation, Observation.id == ranked.c.observation_id)
        .join(NodeKind, NodeKind.id == ranked.c.kind_id)
        .where(ranked.c.rank == 1)
    )
    rows_by_node = {
        node.id: _FocusRow(node=node, observation=observation, kind=kind, fifo_at=order_time)
        for node, observation, kind, order_time in result.tuples().all()
    }
    return [rows_by_node[node_id] for node_id in node_ids if node_id in rows_by_node]


async def _media_by_observation(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    observation_ids: set[uuid.UUID],
) -> tuple[dict[uuid.UUID, list[FocusReviewMediaView]], dict[uuid.UUID, int]]:
    previews: dict[uuid.UUID, list[FocusReviewMediaView]] = {
        observation_id: [] for observation_id in observation_ids
    }
    counts: dict[uuid.UUID, int] = dict.fromkeys(observation_ids, 0)
    if not observation_ids:
        return previews, counts
    ranked_media = (
        select(
            ObservationMedia.observation_id.label("observation_id"),
            ObservationMedia.media_asset_id.label("media_asset_id"),
            ObservationMedia.role.label("role"),
            ObservationMedia.position.label("position"),
            MediaAsset.mime_type.label("mime_type"),
            MediaAsset.byte_size.label("byte_size"),
            MediaAsset.width.label("width"),
            MediaAsset.height.label("height"),
            func.count()
            .over(partition_by=ObservationMedia.observation_id)
            .label("available_count"),
            func.row_number()
            .over(
                partition_by=ObservationMedia.observation_id,
                order_by=(ObservationMedia.position, ObservationMedia.media_asset_id),
            )
            .label("rank"),
        )
        .join(
            MediaAsset,
            (MediaAsset.id == ObservationMedia.media_asset_id)
            & (MediaAsset.workspace_id == ObservationMedia.workspace_id),
        )
        .where(
            ObservationMedia.workspace_id == workspace_id,
            ObservationMedia.observation_id.in_(observation_ids),
            MediaAsset.status == "available",
        )
        .subquery("focus_review_ranked_media")
    )
    rows = (
        (
            await session.execute(
                select(ranked_media)
                .where(ranked_media.c.rank <= _MEDIA_PREVIEW_LIMIT)
                .order_by(ranked_media.c.observation_id, ranked_media.c.rank)
            )
        )
        .mappings()
        .all()
    )
    for row in rows:
        observation_id = row["observation_id"]
        counts[observation_id] = int(row["available_count"])
        media_asset_id = row["media_asset_id"]
        previews[observation_id].append(
            FocusReviewMediaView(
                media_asset_id=media_asset_id,
                mime_type=row["mime_type"],
                byte_size=row["byte_size"],
                width=row["width"],
                height=row["height"],
                role=row["role"],
                position=row["position"],
                content_url=f"/api/v1/media/assets/{media_asset_id}",
            )
        )
    return previews, counts


_DECOMPOSITION_ITEM_KEYS = frozenset(
    {
        "title",
        "description",
        "search_description",
        "transcription",
        "ocr_text",
        "attributes",
        "taxonomy_paths",
        "tags",
        "kind_key",
        "media_asset_ids",
        "crop",
    }
)


def _decomposition_item_has_title(item: Mapping[str, object]) -> bool:
    """Recognize the normalized title form without trusting arbitrary JSON."""

    title = item.get("title")
    if isinstance(title, str):
        return bool(title.strip())
    if isinstance(title, dict):
        value = title.get("value")
        return isinstance(value, str) and bool(value.strip())
    return False


def _safe_decomposition_items(
    value: object,
    *,
    evidence_media_ids: frozenset[uuid.UUID],
) -> list[dict[str, object]] | None:
    """Bound persisted item groups to the Focus contract, or fail closed.

    Processing normally writes normalized item dictionaries, but this read path
    remains defensive because historical/manual rows are JSONB.  It exposes only
    known proposal content and accepts media references only when they identify
    currently available image evidence from this very observation.
    """

    if not isinstance(value, list) or not 2 <= len(value) <= _DECOMPOSITION_MAX_ITEMS:
        return None
    items: list[dict[str, object]] = []
    total_bytes = 2  # JSON array delimiters.
    for raw_item in value:
        if not isinstance(raw_item, dict):
            return None
        item: dict[str, object] = {}
        for key in _DECOMPOSITION_ITEM_KEYS:
            if key not in raw_item:
                continue
            raw_field = raw_item[key]
            if key == "media_asset_ids":
                if not isinstance(raw_field, list):
                    continue
                media_ids: list[str] = []
                for raw_media_id in raw_field[:_DECOMPOSITION_IMAGE_MEDIA_LIMIT]:
                    if not isinstance(raw_media_id, str):
                        continue
                    try:
                        media_id = uuid.UUID(raw_media_id)
                    except ValueError:
                        continue
                    if media_id in evidence_media_ids and str(media_id) not in media_ids:
                        media_ids.append(str(media_id))
                if media_ids:
                    item[key] = media_ids
                continue
            if key == "crop":
                continue
            bounded, _truncated = _bounded_json_value(raw_field)
            item[key] = bounded
        raw_item_media_ids = item.get("media_asset_ids")
        item_media_ids = (
            frozenset(media_id for media_id in raw_item_media_ids if isinstance(media_id, str))
            if isinstance(raw_item_media_ids, list)
            else frozenset()
        )
        crop = _safe_decomposition_crop(
            raw_item.get("crop"),
            item_media_ids=item_media_ids,
            evidence_media_ids=evidence_media_ids,
        )
        if crop is not None:
            item["crop"] = crop
        if not _decomposition_item_has_title(item):
            return None
        try:
            encoded = json.dumps(
                item,
                ensure_ascii=False,
                allow_nan=False,
                separators=(",", ":"),
                sort_keys=True,
            ).encode("utf-8")
        except TypeError, ValueError:
            return None
        if len(encoded) > _DECOMPOSITION_ITEM_MAX_BYTES:
            return None
        total_bytes += len(encoded) + 1  # A comma between each serialized item.
        if total_bytes > _DECOMPOSITION_TOTAL_MAX_BYTES:
            return None
        items.append(item)
    return items


def _safe_decomposition_crop(
    raw_crop: object,
    *,
    item_media_ids: frozenset[str],
    evidence_media_ids: frozenset[uuid.UUID],
) -> dict[str, object] | None:
    """Project a persisted crop only when it names this item's exact image evidence."""

    if not isinstance(raw_crop, Mapping):
        return None
    try:
        crop = parse_crop_intent(type_cast(Mapping[str, object], raw_crop))
    except CropIntentError:
        return None
    source_media_id = str(crop.source_media_id)
    if source_media_id not in item_media_ids or crop.source_media_id not in evidence_media_ids:
        return None
    return crop.detail()


async def _available_image_media_ids_by_observation(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    observation_ids: set[uuid.UUID],
) -> dict[uuid.UUID, list[uuid.UUID] | None]:
    """Return at most one bounded exact image-evidence set per observation.

    An over-limit set is represented by ``None``.  The Focus view then
    drops the proposal rather than presenting a partial, misleading media choice.
    """

    result: dict[uuid.UUID, list[uuid.UUID] | None] = {
        observation_id: [] for observation_id in observation_ids
    }
    if not observation_ids:
        return result
    ranked_media = (
        select(
            ObservationMedia.observation_id.label("observation_id"),
            MediaAsset.id.label("media_asset_id"),
            func.row_number()
            .over(
                partition_by=ObservationMedia.observation_id,
                order_by=(ObservationMedia.position, ObservationMedia.media_asset_id),
            )
            .label("rank"),
        )
        .join(
            MediaAsset,
            (MediaAsset.id == ObservationMedia.media_asset_id)
            & (MediaAsset.workspace_id == ObservationMedia.workspace_id),
        )
        .where(
            ObservationMedia.workspace_id == workspace_id,
            ObservationMedia.observation_id.in_(observation_ids),
            MediaAsset.status == "available",
            MediaAsset.mime_type.like("image/%"),
        )
        .subquery("focus_review_ranked_decomposition_images")
    )
    rows = (
        await session.execute(
            select(ranked_media.c.observation_id, ranked_media.c.media_asset_id)
            .where(ranked_media.c.rank <= _DECOMPOSITION_IMAGE_MEDIA_LIMIT + 1)
            .order_by(ranked_media.c.observation_id, ranked_media.c.rank)
        )
    ).all()
    oversized: set[uuid.UUID] = set()
    for observation_id, media_asset_id in rows:
        if observation_id in oversized:
            continue
        image_ids = result[observation_id]
        if image_ids is None:
            continue
        if len(image_ids) >= _DECOMPOSITION_IMAGE_MEDIA_LIMIT:
            result[observation_id] = None
            oversized.add(observation_id)
            continue
        image_ids.append(media_asset_id)
    return result


async def _decomposition_proposals_by_pair(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    pairs: set[tuple[uuid.UUID, uuid.UUID]],
) -> dict[tuple[uuid.UUID, uuid.UUID], FocusReviewDecompositionProposalView]:
    """Batch-load current proposed splits for the page's exact evidence pairs."""

    if not pairs:
        return {}
    exact_pair = or_(
        *(
            and_(
                NodeDecompositionProposal.node_id == node_id,
                NodeDecompositionProposal.evidence_observation_id == observation_id,
            )
            for node_id, observation_id in pairs
        )
    )
    proposals = list(
        await session.scalars(
            select(NodeDecompositionProposal).where(
                NodeDecompositionProposal.workspace_id == workspace_id,
                NodeDecompositionProposal.review_state == "proposed",
                NodeDecompositionProposal.is_current,
                exact_pair,
            )
        )
    )
    image_ids_by_observation = await _available_image_media_ids_by_observation(
        session,
        workspace_id=workspace_id,
        observation_ids={observation_id for _node_id, observation_id in pairs},
    )
    views: dict[tuple[uuid.UUID, uuid.UUID], FocusReviewDecompositionProposalView] = {}
    for proposal in proposals:
        pair = (proposal.node_id, proposal.evidence_observation_id)
        # The SQL predicate is intentionally redundant with this check: malformed
        # rows must never become an accidental cross-pair projection.
        if pair not in pairs:
            continue
        image_ids = image_ids_by_observation.get(proposal.evidence_observation_id)
        if image_ids is None:
            # A proposal may be valid with no image evidence, but an over-limit
            # collection is ambiguous.  Omit the whole hint rather than expose a
            # partial media choice without a truncation contract.
            continue
        items = _safe_decomposition_items(
            proposal.items,
            evidence_media_ids=frozenset(image_ids),
        )
        if items is None or not proposal.source_kind.strip():
            continue
        try:
            views[pair] = FocusReviewDecompositionProposalView(
                id=proposal.id,
                evidence_observation_id=proposal.evidence_observation_id,
                items=items,
                evidence_media_ids=image_ids,
                confidence=float(proposal.confidence) if proposal.confidence is not None else None,
                source_kind=proposal.source_kind,
                created_at=proposal.created_at,
            )
        except TypeError, ValueError:
            # JSONB proposal data is not a reason to fail an inbox page.
            continue
    return views


async def _active_child_node_ids(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    parent_ids: set[uuid.UUID],
) -> set[uuid.UUID]:
    """Batch-identify parents that cannot be split because a child still exists."""

    if not parent_ids:
        return set()
    values = await session.scalars(
        select(Node.parent_id).where(
            Node.workspace_id == workspace_id,
            Node.parent_id.in_(parent_ids),
            Node.deleted_at.is_(None),
        )
    )
    return {parent_id for parent_id in values if parent_id is not None}


async def _latest_processing_runs_by_pair(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    pairs: set[tuple[uuid.UUID, uuid.UUID]],
) -> dict[tuple[uuid.UUID, uuid.UUID], FocusReviewProcessingRunView]:
    """Batch-load the latest ordinary Focus run without exposing its manifest.

    Automatic ingestion runs predate explicit target-node manifests.  Their only
    safe fallback is their observation's direct node, never a later node link.
    Explicit targets always win that association rule, while correction runs stay
    exclusively on the Corrections surface.
    """

    if not pairs:
        return {}
    source = ProcessingRun.input_manifest["source"].as_string()
    target_node_id = ProcessingRun.input_manifest["target_node_id"].as_string()
    resolved_node_id = func.coalesce(target_node_id, Observation.node_id.cast(String))
    exact_pair = or_(
        *(
            and_(
                ProcessingRun.observation_id == observation_id,
                resolved_node_id == str(node_id),
            )
            for node_id, observation_id in pairs
        )
    )
    ranked = (
        select(
            ProcessingRun.id.label("run_id"),
            ProcessingRun.observation_id.label("observation_id"),
            resolved_node_id.label("resolved_node_id"),
            func.row_number()
            .over(
                partition_by=(ProcessingRun.observation_id, resolved_node_id),
                order_by=(ProcessingRun.created_at.desc(), ProcessingRun.id.desc()),
            )
            .label("rank"),
        )
        .join(
            Observation,
            (Observation.id == ProcessingRun.observation_id)
            & (Observation.workspace_id == ProcessingRun.workspace_id),
        )
        .where(
            ProcessingRun.workspace_id == workspace_id,
            source.in_(("ingestion", "node_process")),
            or_(
                target_node_id.is_not(None),
                and_(source == "ingestion", target_node_id.is_(None)),
            ),
            exact_pair,
        )
        .subquery("focus_review_latest_processing_run")
    )
    rows = (
        await session.execute(
            select(
                ProcessingRun.id,
                ranked.c.observation_id,
                ranked.c.resolved_node_id,
                ProcessingRun.state,
                ProcessingRun.created_at,
                ProcessingRun.completed_at,
            )
            .join(ranked, ranked.c.run_id == ProcessingRun.id)
            .where(ranked.c.rank == 1)
        )
    ).all()
    latest: dict[tuple[uuid.UUID, uuid.UUID], FocusReviewProcessingRunView] = {}
    for run_id, observation_id, resolved_node_id_value, state, requested_at, finished_at in rows:
        if observation_id is None or not isinstance(resolved_node_id_value, str):
            continue
        try:
            pair = (uuid.UUID(resolved_node_id_value), observation_id)
        except ValueError:
            continue
        if pair in pairs:
            latest[pair] = FocusReviewProcessingRunView(
                run_id=run_id,
                state=state,
                active=state in _ACTIVE_RUN_STATES,
                terminal=state in _TERMINAL_RUN_STATES,
                requested_at=requested_at,
                finished_at=finished_at,
            )
    return latest


@router.post(
    "/focus/evidence/uploads",
    response_model=UploadSessionView,
    status_code=status.HTTP_201_CREATED,
)
async def create_focus_review_evidence_upload(
    request: FocusReviewEvidenceUploadCreate,
    principal: CsrfPrincipal,
    session: DatabaseSession,
    settings: SettingsDependency,
) -> UploadSessionView:
    """Create or replay an audio upload session for one active Later capture."""

    if not request.mime_type.startswith("audio/"):
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail="Focus Review evidence uploads must be audio",
        )
    entry = await _later_entry_for_evidence_upload(
        session,
        workspace_id=principal.workspace_id,
        node_id=request.node_id,
        observation_id=request.observation_id,
    )
    return await create_upload_session_for_entry(
        request,
        principal,
        session,
        settings,
        entry=entry,
        require_focus_later=True,
    )


async def _slides_for_rows(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    rows: list[_FocusRow],
) -> list[FocusReviewSlideView]:
    """Project durable evidence rows into bounded slides, preserving row order."""

    if not rows:
        return []
    observation_ids = {row.observation.id for row in rows}
    pair_ids = {(row.node.id, row.observation.id) for row in rows}
    media_by_observation, media_counts = await _media_by_observation(
        session,
        workspace_id=workspace_id,
        observation_ids=observation_ids,
    )
    latest_runs = await _latest_processing_runs_by_pair(
        session,
        workspace_id=workspace_id,
        pairs=pair_ids,
    )
    decomposition_proposals = await _decomposition_proposals_by_pair(
        session,
        workspace_id=workspace_id,
        pairs=pair_ids,
    )
    parents_with_children = await _active_child_node_ids(
        session,
        workspace_id=workspace_id,
        parent_ids={row.node.id for row in rows},
    )
    pending_documents = (
        select(
            DocumentRevision.node_id.label("node_id"),
            DocumentRevision.id.label("id"),
            func.row_number()
            .over(
                partition_by=DocumentRevision.node_id,
                order_by=(DocumentRevision.created_at.desc(), DocumentRevision.id.desc()),
            )
            .label("position"),
            func.count().over(partition_by=DocumentRevision.node_id).label("revision_count"),
        )
        .where(
            DocumentRevision.workspace_id == workspace_id,
            DocumentRevision.node_id.in_({row.node.id for row in rows}),
            DocumentRevision.review_state == "proposed",
        )
        .subquery("pending_document_revisions")
    )
    document_counts: dict[uuid.UUID, int] = {}
    latest_document_ids: dict[uuid.UUID, uuid.UUID] = {}
    pending_document_rows = (
        await session.execute(
            select(
                pending_documents.c.node_id,
                pending_documents.c.id,
                pending_documents.c.revision_count,
            ).where(pending_documents.c.position == 1)
        )
    ).all()
    for node_id, revision_id, revision_count in pending_document_rows:
        document_counts[node_id] = int(revision_count)
        latest_document_ids[node_id] = revision_id
    titles = await resolve_display_titles(session, workspace_id, [row.node for row in rows])
    descriptions = await resolve_display_descriptions(
        session, workspace_id, [row.node for row in rows]
    )
    slides: list[FocusReviewSlideView] = []
    for row in rows:
        title = titles.get(row.node.id)
        description = descriptions.get(row.node.id)
        node_description, node_description_truncated = _bounded_text(
            description.text if description is not None else row.node.description,
            max_bytes=_NODE_DESCRIPTION_MAX_BYTES,
        )
        raw_user_text, raw_user_text_truncated = _bounded_text(
            row.observation.raw_user_text,
            max_bytes=_RAW_USER_TEXT_MAX_BYTES,
        )
        node_properties, node_properties_truncated = _bounded_properties(row.node.properties)
        slides.append(
            FocusReviewSlideView(
                slide_id=_slide_id(row.node.id, row.observation.id),
                node_id=row.node.id,
                observation_id=row.observation.id,
                fifo_at=row.fifo_at,
                observed_at=row.observation.captured_at,
                received_at=row.observation.received_at,
                node_version=row.node.version,
                node_state=row.node.record_state,
                node_kind=row.kind.stable_key,
                node_title=_node_title(title, row.kind),
                node_title_suggested=_title_is_suggestion(title),
                node_description=node_description,
                node_description_truncated=node_description_truncated,
                node_description_suggested=description.suggested if description else False,
                node_properties=node_properties,
                node_properties_truncated=node_properties_truncated,
                parent_id=row.node.parent_id,
                representative_media_id=row.node.representative_media_id,
                raw_user_text=raw_user_text,
                raw_user_text_truncated=raw_user_text_truncated,
                barcode_value=row.observation.barcode_value,
                media=media_by_observation[row.observation.id],
                available_media_count=media_counts[row.observation.id],
                available_media_truncated=media_counts[row.observation.id] > _MEDIA_PREVIEW_LIMIT,
                processing_run=latest_runs.get((row.node.id, row.observation.id)),
                decomposition_proposal=(
                    decomposition_proposals.get((row.node.id, row.observation.id))
                    if row.node.record_state in {"ready", "needs_review"}
                    else None
                ),
                pending_document_revision_count=document_counts.get(row.node.id, 0),
                latest_document_revision_id=latest_document_ids.get(row.node.id),
                manual_split_allowed=(
                    row.node.record_state in {"ready", "needs_review"}
                    and not row.kind.is_structural
                    and row.node.id not in parents_with_children
                ),
            )
        )
    return slides


@router.get("/focus", response_model=FocusReviewInbox)
async def focus_review_inbox(
    principal: PrincipalDependency,
    session: DatabaseSession,
    settings: SettingsDependency,
    filter: Annotated[FocusFilter, Query()] = "later",
    limit: Annotated[int, Query(ge=1, le=50)] = 20,
    cursor: Annotated[str | None, Query(max_length=_CURSOR_MAX_LENGTH)] = None,
) -> FocusReviewInbox:
    """List evidence-bearing Focus Review slides in immutable FIFO order."""

    parsed_cursor = (
        _decode_cursor(
            cursor,
            settings=settings,
            workspace_id=principal.workspace_id,
            filter=filter,
        )
        if cursor is not None
        else None
    )
    snapshot = (
        parsed_cursor.snapshot if parsed_cursor is not None else await _current_snapshot(session)
    )
    rows = await _focus_rows(
        session,
        workspace_id=principal.workspace_id,
        filter=filter,
        limit=limit,
        cursor=parsed_cursor,
        snapshot=snapshot,
    )
    has_next = len(rows) > limit
    page_rows = rows[:limit]
    slides = await _slides_for_rows(
        session,
        workspace_id=principal.workspace_id,
        rows=page_rows,
    )
    total = (
        await _focus_total(
            session,
            workspace_id=principal.workspace_id,
            filter=filter,
            snapshot=snapshot,
        )
        if parsed_cursor is None
        else None
    )
    next_cursor = None
    if has_next:
        last = page_rows[-1]
        next_cursor = _encode_cursor(
            _FocusCursor(
                workspace_id=principal.workspace_id,
                filter=filter,
                snapshot=snapshot,
                fifo_at=last.fifo_at,
                node_id=last.node.id,
                observation_id=last.observation.id,
            ),
            settings=settings,
        )
    return FocusReviewInbox(slides=slides, next_cursor=next_cursor, total=total)


@router.get("/focus/nodes", response_model=FocusReviewInbox)
async def focus_review_nodes(
    principal: PrincipalDependency,
    session: DatabaseSession,
    node_id: Annotated[list[uuid.UUID], Query(min_length=1, max_length=50)],
) -> FocusReviewInbox:
    """List at most one Focus Review slide per requested record, in request order."""

    requested_node_ids = list(dict.fromkeys(node_id))
    snapshot = await _current_snapshot(session)
    rows = await _focus_rows_for_nodes(
        session,
        workspace_id=principal.workspace_id,
        node_ids=requested_node_ids,
        snapshot=snapshot,
    )
    slides = await _slides_for_rows(
        session,
        workspace_id=principal.workspace_id,
        rows=rows,
    )
    returned_node_ids = {row.node.id for row in rows}
    return FocusReviewInbox(
        slides=slides,
        total=len(slides),
        skipped_node_ids=[
            requested_id
            for requested_id in requested_node_ids
            if requested_id not in returned_node_ids
        ],
    )
