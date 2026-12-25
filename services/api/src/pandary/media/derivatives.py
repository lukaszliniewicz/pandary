"""Asynchronous, provenance-bound image crop derivation.

Derivatives are deliberately *not* observation media.  A split result may use a
crop as its representative image, while the source observation continues to own
the original evidence shared by all split siblings.
"""

from __future__ import annotations

import asyncio
import hashlib
import io
import math
import os
import tempfile
import uuid
import warnings
from collections.abc import Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import IO, Literal, cast

from PIL import Image, ImageOps, UnidentifiedImageError
from sqlalchemy import and_, or_, select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from pandary.db.models import (
    AuditEvent,
    ChangeEvent,
    MediaAsset,
    Node,
    NodeLineageEvent,
    NodeLineageMember,
    ObservationMedia,
    ObservationNodeLink,
    OutboxEvent,
)
from pandary.domain.operations import enqueue_outbox
from pandary.media.storage import (
    content_addressed_storage_key,
    promote_temporary_file,
    remove_if_present,
    safe_media_path,
)

CROP_COORDINATE_SPACE = "normalized_orientation_v1"
CROP_DERIVATION_SCHEMA = "crop_v1"
CROP_DERIVATION_ALGORITHM = "pillow_orientation_crop_v1"
_MAX_IMAGE_PIXELS = 50_000_000
_MAX_DERIVATIVE_PIXELS = 20_000_000
_MAX_DERIVATIVE_BYTES = 25 * 1024 * 1024
_MAX_CROP_DECIMAL_PLACES = 8
_SUPPORTED_CROP_MIME_TYPES = frozenset({"image/jpeg", "image/png", "image/webp"})
_PIL_FORMAT_BY_MIME = {"image/jpeg": "JPEG", "image/png": "PNG", "image/webp": "WEBP"}

CropDerivativeState = Literal["pending", "ready", "fallback", "superseded"]
OutboxState = Literal[
    "pending",
    "publishing",
    "published",
    "completed",
    "retry_wait",
    "dead_letter",
]
_OUTBOX_STATES = frozenset(
    {
        "pending",
        "publishing",
        "published",
        "completed",
        "retry_wait",
        "dead_letter",
    }
)


@dataclass(frozen=True, slots=True)
class CropDerivativeStatus:
    """A bounded, read-only projection of one accepted lineage crop.

    The immutable lineage event remains the source of truth.  This object
    intentionally exposes enough delivery state for the review UI to explain a
    missing crop, but never exposes worker error details or storage paths.
    """

    state: CropDerivativeState
    lineage_event_id: uuid.UUID | None
    source_media_id: uuid.UUID | None
    derivative_media_id: uuid.UUID | None
    active_representative: bool
    outbox_event_id: uuid.UUID | None
    outbox_state: OutboxState | None
    attempts: int
    retry_generation: int
    next_attempt_at: datetime | None
    failure_code: str | None
    retryable: bool


class CropIntentError(ValueError):
    """An untrusted crop intent is malformed or violates the canonical bounds."""


class _BoundedWriter:
    """File wrapper that refuses oversized derivative output during encoding."""

    def __init__(self, output: IO[bytes], *, maximum_bytes: int) -> None:
        self._output = output
        self._maximum_bytes = maximum_bytes
        self.byte_size = 0

    def write(self, data: bytes) -> int:
        next_size = self.byte_size + len(data)
        if next_size > self._maximum_bytes:
            raise CropIntentError("Derived crop exceeds the configured byte limit")
        written = self._output.write(data)
        self.byte_size += written
        return written

    def fileno(self) -> int:
        # Pillow otherwise writes encoded image bytes directly to the wrapped
        # descriptor. That bypasses both the byte limit and byte_size accounting.
        raise io.UnsupportedOperation("bounded image output has no direct descriptor")

    def __getattr__(self, name: str) -> object:
        return getattr(self._output, name)


@dataclass(frozen=True, slots=True)
class CropIntent:
    source_media_id: uuid.UUID
    x: str
    y: str
    width: str
    height: str
    coordinate_space: str = CROP_COORDINATE_SPACE

    def detail(self) -> dict[str, object]:
        return {
            "source_media_id": str(self.source_media_id),
            "rect": {
                "x": self.x,
                "y": self.y,
                "width": self.width,
                "height": self.height,
            },
            "coordinate_space": self.coordinate_space,
        }

    @property
    def derivation_key(self) -> str:
        return (
            f"{CROP_DERIVATION_SCHEMA}:{CROP_DERIVATION_ALGORITHM}:{self.source_media_id}:"
            f"{self.x}:{self.y}:{self.width}:{self.height}"
        )

    @property
    def derivation(self) -> dict[str, object]:
        return {
            "schema": CROP_DERIVATION_SCHEMA,
            "algorithm": CROP_DERIVATION_ALGORITHM,
            **self.detail(),
        }


def _canonical_decimal(value: object, *, field_name: str) -> tuple[Decimal, str]:
    if isinstance(value, bool) or not isinstance(value, (str, int, float, Decimal)):
        raise CropIntentError(f"{field_name} must be a finite number")
    try:
        parsed = Decimal(str(value))
    except (InvalidOperation, ValueError) as error:
        raise CropIntentError(f"{field_name} must be a finite number") from error
    if not parsed.is_finite():
        raise CropIntentError(f"{field_name} must be a finite number")
    if parsed == 0:
        parsed = Decimal(0)
    normalised = parsed.normalize()
    exponent = normalised.as_tuple().exponent
    places = max(-exponent, 0) if isinstance(exponent, int) else 0
    if places > _MAX_CROP_DECIMAL_PLACES:
        raise CropIntentError(f"{field_name} may have at most 8 decimal places")
    rendered = format(normalised, "f")
    return parsed, rendered


def canonical_crop_rect(value: Mapping[str, object]) -> dict[str, str]:
    """Validate and canonicalize an orientation-normalized crop rectangle.

    This is intentionally source-agnostic so model proposals can validate their
    attachment-index form before the processing engine resolves that index to a
    trusted media UUID.  Persisted/API crop intents still use ``parse_crop_intent``
    below, which binds the same canonical rectangle to a concrete source asset.
    """

    if set(value) != {"x", "y", "width", "height"}:
        raise CropIntentError("rect must contain x, y, width, and height")
    x_value, x = _canonical_decimal(value["x"], field_name="rect.x")
    y_value, y = _canonical_decimal(value["y"], field_name="rect.y")
    width_value, width = _canonical_decimal(value["width"], field_name="rect.width")
    height_value, height = _canonical_decimal(value["height"], field_name="rect.height")
    if x_value < 0 or y_value < 0 or width_value <= 0 or height_value <= 0:
        raise CropIntentError("Crop coordinates must be non-negative and dimensions positive")
    if x_value > 1 or y_value > 1 or width_value > 1 or height_value > 1:
        raise CropIntentError("Crop coordinates must not exceed 1")
    if x_value + width_value > 1 or y_value + height_value > 1:
        raise CropIntentError("Crop rectangle must stay within the source image")
    return {"x": x, "y": y, "width": width, "height": height}


def parse_crop_intent(value: Mapping[str, object]) -> CropIntent:
    """Validate and canonicalize the storage/API crop shape.

    Decimals are stored as canonical strings in lineage metadata so the event
    and derivation identity do not depend on JSON float spelling.
    """

    if set(value) != {"source_media_id", "rect", "coordinate_space"}:
        raise CropIntentError("Crop intent has unsupported fields")
    raw_source = value.get("source_media_id")
    try:
        source_media_id = uuid.UUID(str(raw_source))
    except (ValueError, TypeError, AttributeError) as error:
        raise CropIntentError("source_media_id must be a UUID") from error
    if str(source_media_id) != str(raw_source):
        raise CropIntentError("source_media_id must be a canonical UUID")
    coordinate_space = value.get("coordinate_space")
    if coordinate_space != CROP_COORDINATE_SPACE:
        raise CropIntentError("coordinate_space is unsupported")
    rect = value.get("rect")
    if not isinstance(rect, Mapping):
        raise CropIntentError("rect must contain x, y, width, and height")
    canonical_rect = canonical_crop_rect(rect)
    return CropIntent(
        source_media_id=source_media_id,
        x=canonical_rect["x"],
        y=canonical_rect["y"],
        width=canonical_rect["width"],
        height=canonical_rect["height"],
    )


def crop_intent_from_request(value: Mapping[str, object]) -> CropIntent:
    """Strict API entry point shared by the Pydantic request validator."""

    return parse_crop_intent(value)


def crop_intent_matches_media(media: MediaAsset, intent: CropIntent) -> bool:
    if (
        media.original_asset_id != intent.source_media_id
        or media.derivation_key != intent.derivation_key
    ):
        return False
    return media.derivation == intent.derivation


def _crop_apply_conditions_from_lineage(
    detail: Mapping[str, object],
    *,
    result_node_id: uuid.UUID,
    event_type: str,
) -> tuple[int | None, uuid.UUID | None]:
    """Load the immutable conditions that guard an accepted crop application.

    The worker and the read model use the same strict parser.  A malformed
    historical event therefore cannot become a plausible-looking ready crop in
    the UI merely because a loosely matching media row happens to exist.  Split
    crops guard the result's birth version; a crop of an existing record is
    guarded by the representative alone because later edits must not block it.
    """

    raw_conditions = detail.get("crop_apply_conditions")
    raw_condition = (
        raw_conditions.get(str(result_node_id)) if isinstance(raw_conditions, Mapping) else None
    )
    if not isinstance(raw_condition, Mapping):
        raise ValueError("Lineage crop apply condition is unavailable")
    raw_version = raw_condition.get("expected_result_version")
    expected_version: int | None
    if event_type == "crop":
        if (
            "expected_result_version" not in raw_condition
            or raw_condition["expected_result_version"] is not None
        ):
            raise ValueError("Crop lineage expected version must be absent")
        expected_version = None
    else:
        if isinstance(raw_version, bool) or not isinstance(raw_version, int) or raw_version < 1:
            raise ValueError("Split lineage crop expected version is invalid")
        expected_version = raw_version
    raw_representative = raw_condition.get("expected_representative_media_id")
    if raw_representative is None:
        return expected_version, None
    try:
        expected_representative_media_id = uuid.UUID(str(raw_representative))
    except (AttributeError, TypeError, ValueError) as error:
        raise ValueError("Lineage crop expected representative is invalid") from error
    if str(expected_representative_media_id) != str(raw_representative):
        raise ValueError("Lineage crop expected representative is invalid")
    return expected_version, expected_representative_media_id


def _crop_status(
    *,
    state: CropDerivativeState,
    lineage_event_id: uuid.UUID | None,
    source_media_id: uuid.UUID | None,
    derivative_media_id: uuid.UUID | None = None,
    active_representative: bool = False,
    outbox: OutboxEvent | None = None,
    retryable: bool = False,
) -> CropDerivativeStatus:
    """Construct a safe crop-delivery view from a trusted outbox row, if any."""

    outbox_state: OutboxState | None = None
    if outbox is not None and outbox.state in _OUTBOX_STATES:
        outbox_state = cast(OutboxState, outbox.state)
    return CropDerivativeStatus(
        state=state,
        lineage_event_id=lineage_event_id,
        source_media_id=source_media_id,
        derivative_media_id=derivative_media_id,
        active_representative=active_representative,
        outbox_event_id=outbox.id if outbox is not None else None,
        outbox_state=outbox_state,
        attempts=max(outbox.attempts, 0) if outbox is not None else 0,
        retry_generation=max(outbox.retry_generation, 0) if outbox is not None else 0,
        next_attempt_at=(
            outbox.available_at
            if outbox is not None and outbox_state in {"pending", "retry_wait"}
            else None
        ),
        failure_code=outbox.last_error_code if outbox is not None else None,
        retryable=retryable,
    )


async def resolve_crop_derivative_status(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node: Node,
) -> CropDerivativeStatus | None:
    """Resolve the latest accepted split or crop event's delivery status for one node.

    This remains deliberately small and read-only: its identity comes from the
    node's immutable lineage membership, the derivation from that event's exact
    crop intent, and the outbox row from its deterministic event key.  Historical
    gaps degrade to ``fallback`` (or ``None`` when no crop was requested), never
    to a guessed ready state.
    """

    rows = (
        await session.execute(
            select(NodeLineageEvent, NodeLineageMember)
            .join(
                NodeLineageMember,
                (NodeLineageMember.event_id == NodeLineageEvent.id)
                & (NodeLineageMember.workspace_id == NodeLineageEvent.workspace_id),
            )
            .where(
                NodeLineageEvent.workspace_id == workspace_id,
                NodeLineageEvent.event_type.in_(("split", "crop")),
                NodeLineageMember.workspace_id == workspace_id,
                NodeLineageMember.node_id == node.id,
                NodeLineageMember.role == "result",
                NodeLineageEvent.detail["crop_intents"].has_key(str(node.id)),
            )
            .order_by(NodeLineageEvent.occurred_at.desc(), NodeLineageEvent.id.desc())
            # A node can accumulate several crop events; the latest describes it.
            .limit(1)
        )
    ).all()

    if not rows:
        return None
    lineage_event, result_member = rows[0]
    # A record is born from at most one split.  If a damaged historic ledger
    # says otherwise, selecting one would invent lineage.  Two rows are enough
    # to detect that without materialising unbounded history.
    split_births = (
        await session.scalars(
            select(NodeLineageEvent.id)
            .join(
                NodeLineageMember,
                (NodeLineageMember.event_id == NodeLineageEvent.id)
                & (NodeLineageMember.workspace_id == NodeLineageEvent.workspace_id),
            )
            .where(
                NodeLineageEvent.workspace_id == workspace_id,
                NodeLineageEvent.event_type == "split",
                NodeLineageMember.workspace_id == workspace_id,
                NodeLineageMember.node_id == node.id,
                NodeLineageMember.role == "result",
                NodeLineageEvent.detail["crop_intents"].has_key(str(node.id)),
            )
            .limit(2)
        )
    ).all()
    if len(split_births) > 1:
        return await _fallback_crop_status(
            session,
            workspace_id=workspace_id,
            node=node,
            lineage_event=lineage_event,
            source_media_id=None,
        )
    snapshot_version = (
        result_member.snapshot.get("version") if isinstance(result_member.snapshot, dict) else None
    )
    valid_snapshot = (
        not isinstance(snapshot_version, bool)
        and isinstance(snapshot_version, int)
        and (
            snapshot_version == 1 if lineage_event.event_type == "split" else snapshot_version >= 1
        )
    )
    # A split result is born at version one.  A crop event is a recorded change
    # of an older record, so any positive snapshot version is legitimate.  A
    # malformed exact-key member must be surfaced as a safe fallback either way.
    if not valid_snapshot:
        return await _fallback_crop_status(
            session,
            workspace_id=workspace_id,
            node=node,
            lineage_event=lineage_event,
            source_media_id=None,
        )
    if not isinstance(lineage_event.detail, dict):
        return await _fallback_crop_status(
            session,
            workspace_id=workspace_id,
            node=node,
            lineage_event=lineage_event,
            source_media_id=None,
        )
    raw_intents = lineage_event.detail.get("crop_intents")
    if not isinstance(raw_intents, Mapping):
        return await _fallback_crop_status(
            session,
            workspace_id=workspace_id,
            node=node,
            lineage_event=lineage_event,
            source_media_id=None,
        )
    raw_intent = raw_intents.get(str(node.id))
    source_media_id: uuid.UUID | None = None
    try:
        if not isinstance(raw_intent, Mapping):
            raise CropIntentError("Lineage crop intent is invalid")
        intent = parse_crop_intent(raw_intent)
        source_media_id = intent.source_media_id
        _crop_apply_conditions_from_lineage(
            lineage_event.detail,
            result_node_id=node.id,
            event_type=lineage_event.event_type,
        )
    except CropIntentError, ValueError:
        return await _fallback_crop_status(
            session,
            workspace_id=workspace_id,
            node=node,
            lineage_event=lineage_event,
            source_media_id=source_media_id,
        )

    outbox = await _crop_outbox_event(
        session,
        workspace_id=workspace_id,
        lineage_event_id=lineage_event.id,
        result_node_id=node.id,
    )
    terminal_lifecycle = (
        node.deleted_at is not None
        or node.archived_at is not None
        or node.record_state == "archived"
    )
    if terminal_lifecycle:
        return _crop_status(
            state="superseded",
            lineage_event_id=lineage_event.id,
            source_media_id=source_media_id,
            outbox=outbox if outbox is None or outbox.state in _OUTBOX_STATES else None,
        )
    if outbox is not None and outbox.state not in _OUTBOX_STATES:
        return _crop_status(
            state="fallback",
            lineage_event_id=lineage_event.id,
            source_media_id=source_media_id,
            outbox=outbox,
        )

    derivative = await session.scalar(
        select(MediaAsset).where(
            MediaAsset.workspace_id == workspace_id,
            MediaAsset.derivation_key == intent.derivation_key,
            MediaAsset.status == "available",
        )
    )
    matching_derivative = (
        derivative
        if derivative is not None and crop_intent_matches_media(derivative, intent)
        else None
    )
    source_is_exact_evidence = await _source_is_exact_lineage_evidence(
        session,
        workspace_id=workspace_id,
        lineage_event_id=lineage_event.id,
        source_media_id=source_media_id,
    )
    if not source_is_exact_evidence:
        return _crop_status(
            state="fallback",
            lineage_event_id=lineage_event.id,
            source_media_id=source_media_id,
            outbox=outbox,
        )

    if matching_derivative is not None:
        return _crop_status(
            state="ready",
            lineage_event_id=lineage_event.id,
            source_media_id=source_media_id,
            derivative_media_id=matching_derivative.id,
            active_representative=node.representative_media_id == matching_derivative.id,
            outbox=outbox,
        )
    if outbox is not None and outbox.state in {
        "pending",
        "publishing",
        "published",
        "retry_wait",
    }:
        return _crop_status(
            state="pending",
            lineage_event_id=lineage_event.id,
            source_media_id=source_media_id,
            outbox=outbox,
        )
    return _crop_status(
        state="fallback",
        lineage_event_id=lineage_event.id,
        source_media_id=source_media_id,
        outbox=outbox,
        # This is intentionally identical to the Jobs retry policy for ordinary
        # outbox work.  Crop derivation is not one of the special projection jobs
        # whose failed deliveries must be replaced by a new generation.
        retryable=outbox is not None and outbox.state == "dead_letter",
    )


async def _crop_outbox_event(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    lineage_event_id: uuid.UUID,
    result_node_id: uuid.UUID,
) -> OutboxEvent | None:
    """Find the one delivery by immutable event key, never by an attempt UUID."""

    return cast(
        OutboxEvent | None,
        await session.scalar(
            select(OutboxEvent).where(
                OutboxEvent.workspace_id == workspace_id,
                OutboxEvent.event_key == f"lineage:{lineage_event_id}:derive-crop:{result_node_id}",
                OutboxEvent.topic == "media.derive_crop",
                OutboxEvent.aggregate_type == "node_lineage_event",
                OutboxEvent.aggregate_id == lineage_event_id,
            )
        ),
    )


async def _fallback_crop_status(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node: Node,
    lineage_event: NodeLineageEvent,
    source_media_id: uuid.UUID | None,
) -> CropDerivativeStatus:
    """Return a safe fallback for malformed/missing historical crop state."""

    outbox = await _crop_outbox_event(
        session,
        workspace_id=workspace_id,
        lineage_event_id=lineage_event.id,
        result_node_id=node.id,
    )
    terminal_lifecycle = (
        node.deleted_at is not None
        or node.archived_at is not None
        or node.record_state == "archived"
    )
    return _crop_status(
        state="superseded" if terminal_lifecycle else "fallback",
        lineage_event_id=lineage_event.id,
        source_media_id=source_media_id,
        outbox=outbox,
        retryable=(not terminal_lifecycle and outbox is not None and outbox.state == "dead_letter"),
    )


def _file_sha256(path: Path) -> str:
    """Hash a server-owned source file before a worker derives from it."""

    try:
        with path.open("rb") as source_file:
            return hashlib.file_digest(source_file, "sha256").hexdigest()
    except OSError as error:
        raise ValueError("The crop source content is unavailable") from error


def trusted_image_dimensions(path: Path, mime_type: str) -> tuple[int, int] | None:
    """Read server-trusted orientation-normalized image dimensions without mutation."""

    if mime_type not in _SUPPORTED_CROP_MIME_TYPES:
        return None
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            # Only the declared format's decoder may look at the file.
            formats = (_PIL_FORMAT_BY_MIME[mime_type],)
            with Image.open(path, formats=formats) as probe:
                if probe.format != _PIL_FORMAT_BY_MIME[mime_type]:
                    return None
                width, height = probe.size
                if width <= 0 or height <= 0 or width * height > _MAX_IMAGE_PIXELS:
                    return None
                probe.verify()
            with Image.open(path, formats=formats) as image:
                if image.format != _PIL_FORMAT_BY_MIME[mime_type]:
                    return None
                raw_width, raw_height = image.size
                if raw_width <= 0 or raw_height <= 0 or raw_width * raw_height > _MAX_IMAGE_PIXELS:
                    return None
                normalised = ImageOps.exif_transpose(image)
                normalised.load()
                width, height = normalised.size
                if width <= 0 or height <= 0 or width * height > _MAX_IMAGE_PIXELS:
                    return None
                return width, height
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        UnidentifiedImageError,
        ValueError,
    ):
        return None


def verified_image_dimensions(
    path: Path, mime_type: str, expected_sha256: str
) -> tuple[int, int] | None:
    """Verify immutable bytes, then return trusted normalized image dimensions."""

    try:
        if _file_sha256(path) != expected_sha256:
            return None
    except ValueError:
        return None
    return trusted_image_dimensions(path, mime_type)


def _crop_bounds(intent: CropIntent, *, width: int, height: int) -> tuple[int, int, int, int]:
    x = Decimal(intent.x)
    y = Decimal(intent.y)
    crop_width = Decimal(intent.width)
    crop_height = Decimal(intent.height)
    left = math.floor(Decimal(width) * x)
    top = math.floor(Decimal(height) * y)
    right = math.ceil(Decimal(width) * (x + crop_width))
    bottom = math.ceil(Decimal(height) * (y + crop_height))
    if not (0 <= left < right <= width and 0 <= top < bottom <= height):
        raise CropIntentError("Crop resolves outside the source image")
    if (right - left) * (bottom - top) > _MAX_DERIVATIVE_PIXELS:
        raise CropIntentError("Crop exceeds the configured pixel limit")
    return left, top, right, bottom


def _render_derivative(
    *,
    source_path: Path,
    source_mime_type: str,
    expected_dimensions: tuple[int, int],
    intent: CropIntent,
    output_path: Path,
) -> tuple[str, int, int, int]:
    """Synchronously render one normalized crop into an operation-owned temp file."""

    if source_mime_type not in _SUPPORTED_CROP_MIME_TYPES:
        raise CropIntentError("The source image format cannot be cropped")
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("error", Image.DecompressionBombWarning)
            with Image.open(
                source_path, formats=(_PIL_FORMAT_BY_MIME[source_mime_type],)
            ) as opened:
                if opened.format != _PIL_FORMAT_BY_MIME[source_mime_type]:
                    raise CropIntentError("The source image format cannot be cropped")
                raw_width, raw_height = opened.size
                if raw_width <= 0 or raw_height <= 0 or raw_width * raw_height > _MAX_IMAGE_PIXELS:
                    raise CropIntentError("The source image exceeds the configured pixel limit")
                image = ImageOps.exif_transpose(opened)
                image.load()
                if image.size != expected_dimensions:
                    raise CropIntentError(
                        "The source image dimensions no longer match trusted metadata"
                    )
                crop = image.crop(_crop_bounds(intent, width=image.width, height=image.height))
                if source_mime_type == "image/jpeg" and crop.mode not in {"RGB", "L"}:
                    crop = crop.convert("RGB")
                save_options: dict[str, object]
                if source_mime_type == "image/jpeg":
                    save_options = {"quality": 92, "optimize": False, "progressive": False}
                elif source_mime_type == "image/webp":
                    save_options = {"quality": 90, "method": 4}
                else:
                    save_options = {"compress_level": 6, "optimize": False}
                with output_path.open("wb") as output:
                    bounded_output = _BoundedWriter(
                        output,
                        maximum_bytes=_MAX_DERIVATIVE_BYTES,
                    )
                    crop.save(
                        cast(IO[bytes], bounded_output),
                        format=_PIL_FORMAT_BY_MIME[source_mime_type],
                        **save_options,
                    )
                byte_size = bounded_output.byte_size
                if byte_size <= 0:
                    raise CropIntentError("Derived crop exceeds the configured byte limit")
                with output_path.open("rb") as output:
                    digest = hashlib.file_digest(output, "sha256").hexdigest()
                return digest, byte_size, crop.width, crop.height
    except (
        Image.DecompressionBombError,
        Image.DecompressionBombWarning,
        OSError,
        UnidentifiedImageError,
        ValueError,
    ) as error:
        if isinstance(error, CropIntentError):
            raise
        raise CropIntentError("The source image cannot be safely cropped") from error


async def _source_is_exact_lineage_evidence(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    lineage_event_id: uuid.UUID,
    source_media_id: uuid.UUID,
) -> bool:
    """Ensure the selected original belongs to this lineage event's source record."""

    row = await session.scalar(
        select(ObservationMedia.media_asset_id)
        .join(
            ObservationNodeLink,
            (ObservationNodeLink.observation_id == ObservationMedia.observation_id)
            & (ObservationNodeLink.workspace_id == ObservationMedia.workspace_id),
        )
        .join(
            NodeLineageMember,
            (NodeLineageMember.node_id == ObservationNodeLink.node_id)
            & (NodeLineageMember.workspace_id == ObservationNodeLink.workspace_id),
        )
        .where(
            ObservationMedia.workspace_id == workspace_id,
            ObservationMedia.media_asset_id == source_media_id,
            ObservationNodeLink.workspace_id == workspace_id,
            NodeLineageMember.workspace_id == workspace_id,
            NodeLineageMember.event_id == lineage_event_id,
            NodeLineageMember.role == "source",
        )
        .limit(1)
    )
    return row is not None


async def media_is_valid_representative(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    media_id: uuid.UUID,
) -> bool:
    """Return whether an original or exact split/crop derivative may represent a node."""

    media = await session.scalar(
        select(MediaAsset).where(
            MediaAsset.id == media_id,
            MediaAsset.workspace_id == workspace_id,
            MediaAsset.status == "available",
            MediaAsset.mime_type.like("image/%"),
        )
    )
    if media is None:
        return False
    if media.original_asset_id is None:
        linked = await session.scalar(
            select(ObservationMedia.media_asset_id)
            .join(
                ObservationNodeLink,
                (ObservationNodeLink.observation_id == ObservationMedia.observation_id)
                & (ObservationNodeLink.workspace_id == ObservationMedia.workspace_id),
            )
            .where(
                ObservationMedia.workspace_id == workspace_id,
                ObservationMedia.media_asset_id == media.id,
                ObservationNodeLink.workspace_id == workspace_id,
                ObservationNodeLink.node_id == node_id,
            )
            .limit(1)
        )
        return linked is not None
    if not isinstance(media.derivation, dict):
        return False
    rows = (
        (
            await session.execute(
                select(NodeLineageEvent)
                .join(
                    NodeLineageMember,
                    (NodeLineageMember.event_id == NodeLineageEvent.id)
                    & (NodeLineageMember.workspace_id == NodeLineageEvent.workspace_id),
                )
                .where(
                    NodeLineageEvent.workspace_id == workspace_id,
                    NodeLineageEvent.event_type.in_(("split", "crop")),
                    NodeLineageMember.workspace_id == workspace_id,
                    NodeLineageMember.node_id == node_id,
                    NodeLineageMember.role == "result",
                )
            )
        )
        .scalars()
        .all()
    )
    for event in rows:
        raw_intents = event.detail.get("crop_intents") if isinstance(event.detail, dict) else None
        raw_intent = raw_intents.get(str(node_id)) if isinstance(raw_intents, dict) else None
        if not isinstance(raw_intent, Mapping):
            continue
        try:
            intent = parse_crop_intent(raw_intent)
        except CropIntentError:
            continue
        if crop_intent_matches_media(media, intent) and await _source_is_exact_lineage_evidence(
            session,
            workspace_id=workspace_id,
            lineage_event_id=event.id,
            source_media_id=intent.source_media_id,
        ):
            return True
    return False


async def _load_crop_work(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    lineage_event_id: uuid.UUID,
    result_node_id: uuid.UUID,
) -> tuple[NodeLineageEvent, Node, CropIntent, MediaAsset, int | None, uuid.UUID | None] | None:
    event = await session.scalar(
        select(NodeLineageEvent)
        .where(
            NodeLineageEvent.id == lineage_event_id,
            NodeLineageEvent.workspace_id == workspace_id,
            NodeLineageEvent.event_type.in_(("split", "crop")),
        )
        .with_for_update(read=True)
    )
    if event is None:
        raise ValueError("Lineage event is unavailable")
    result_member = await session.scalar(
        select(NodeLineageMember.node_id)
        .where(
            NodeLineageMember.workspace_id == workspace_id,
            NodeLineageMember.event_id == event.id,
            NodeLineageMember.node_id == result_node_id,
            NodeLineageMember.role == "result",
        )
        .with_for_update(read=True)
    )
    if result_member is None:
        raise ValueError("Crop result is not a member of the lineage event")
    node = await session.scalar(
        select(Node)
        .where(
            Node.id == result_node_id,
            Node.workspace_id == workspace_id,
        )
        .with_for_update()
    )
    if node is None:
        raise ValueError("Crop result is unavailable")
    if node.deleted_at is not None or node.archived_at is not None:
        # A result can be legitimately superseded before an asynchronous crop
        # starts.  Its outbox event is terminally acknowledged without creating
        # otherwise unreachable media or consuming retries.
        return None
    raw_intents = event.detail.get("crop_intents") if isinstance(event.detail, dict) else None
    raw_intent = raw_intents.get(str(node.id)) if isinstance(raw_intents, dict) else None
    if not isinstance(raw_intent, Mapping):
        raise ValueError("Lineage crop intent is unavailable")
    intent = parse_crop_intent(raw_intent)
    if not isinstance(event.detail, dict):
        raise ValueError("Lineage crop apply condition is unavailable")
    expected_version, expected_representative_media_id = _crop_apply_conditions_from_lineage(
        event.detail,
        result_node_id=node.id,
        event_type=event.event_type,
    )
    source = await session.scalar(
        select(MediaAsset)
        .where(
            MediaAsset.id == intent.source_media_id,
            MediaAsset.workspace_id == workspace_id,
            MediaAsset.status == "available",
            MediaAsset.mime_type.in_(_SUPPORTED_CROP_MIME_TYPES),
        )
        .with_for_update(read=True)
    )
    if source is None or source.width is None or source.height is None:
        raise ValueError("Crop source has no trusted image dimensions")
    if source.width <= 0 or source.height <= 0 or source.width * source.height > _MAX_IMAGE_PIXELS:
        raise ValueError("Crop source dimensions are invalid")
    if not await _source_is_exact_lineage_evidence(
        session,
        workspace_id=workspace_id,
        lineage_event_id=event.id,
        source_media_id=source.id,
    ):
        raise ValueError("Crop source is not exact lineage evidence")
    return (
        event,
        node,
        intent,
        source,
        expected_version,
        expected_representative_media_id,
    )


async def _newer_crop_requested(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node_id: uuid.UUID,
    lineage_event: NodeLineageEvent,
) -> bool:
    """Whether a later split or crop asked for a different crop of this node."""

    newer = await session.scalar(
        select(NodeLineageEvent.id)
        .join(
            NodeLineageMember,
            (NodeLineageMember.event_id == NodeLineageEvent.id)
            & (NodeLineageMember.workspace_id == NodeLineageEvent.workspace_id),
        )
        .where(
            NodeLineageEvent.workspace_id == workspace_id,
            NodeLineageEvent.event_type.in_(("split", "crop")),
            NodeLineageMember.workspace_id == workspace_id,
            NodeLineageMember.node_id == node_id,
            NodeLineageMember.role == "result",
            NodeLineageEvent.detail["crop_intents"].has_key(str(node_id)),
            or_(
                NodeLineageEvent.occurred_at > lineage_event.occurred_at,
                and_(
                    NodeLineageEvent.occurred_at == lineage_event.occurred_at,
                    NodeLineageEvent.id > lineage_event.id,
                ),
            ),
        )
        .limit(1)
    )
    return newer is not None


async def _apply_derivative_representative(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    node: Node,
    media: MediaAsset,
    lineage_event: NodeLineageEvent,
    expected_result_version: int | None,
    expected_representative_media_id: uuid.UUID | None,
) -> None:
    # User state wins over delayed automated work.  The node is locked by
    # _load_crop_work, so this check and any following representative update are
    # one concurrency boundary.  A crop of an existing record is guarded by the
    # representative only: other edits made after asking for the crop, such as a
    # title change, must not block it.
    if node.representative_media_id != expected_representative_media_id:
        return
    if lineage_event.event_type == "split" and node.version != expected_result_version:
        return
    # Two crops asked for before the worker reaches either must not end with
    # the older one as the cover.  The derivative still exists and stays
    # selectable; only the newest request applies itself.
    if lineage_event.event_type == "crop" and await _newer_crop_requested(
        session,
        workspace_id=workspace_id,
        node_id=node.id,
        lineage_event=lineage_event,
    ):
        return
    if node.representative_media_id == media.id:
        return
    representative_source = "manual" if lineage_event.event_type == "crop" else "automatic"
    node.representative_media_id = media.id
    node.representative_media_source = representative_source
    node.version += 1
    operation_id = uuid.uuid5(lineage_event.operation_id, f"crop-representative:{node.id}")
    session.add_all(
        [
            ChangeEvent(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                entity_type="node",
                entity_id=node.id,
                operation="crop_derivative_ready",
                entity_version=node.version,
                changed_fields={
                    "representative_media_id": str(media.id),
                    "representative_media_source": representative_source,
                    "original_media_id": str(media.original_asset_id),
                },
                operation_id=operation_id,
            ),
            AuditEvent(
                id=uuid.uuid7(),
                workspace_id=workspace_id,
                actor_account_id=None,
                device_id=None,
                action="media.crop_derivative_applied",
                subject_type="media_asset",
                subject_id=media.id,
                operation_id=operation_id,
                detail={
                    "node_id": str(node.id),
                    "lineage_event_id": str(lineage_event.id),
                    "derivation_key": media.derivation_key,
                },
                occurred_at=datetime.now(UTC),
            ),
        ]
    )
    enqueue_outbox(
        session,
        workspace_id=workspace_id,
        event_key=f"node:{node.id}:project:{node.version}",
        topic="catalogue.project",
        aggregate_type="node",
        aggregate_id=node.id,
        payload={"node_id": str(node.id), "source_version": node.version},
        priority=20,
    )


async def derive_crop(
    session: AsyncSession,
    *,
    workspace_id: uuid.UUID,
    lineage_event_id: uuid.UUID,
    result_node_id: uuid.UUID,
    expected_result_version: int | None,
    expected_representative_media_id: uuid.UUID | None,
    media_root: Path,
) -> None:
    """Materialize a lineage crop or safely raise for the outbox retry lifecycle."""

    await session.execute(
        text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 23))"),
        {"key": f"derive-crop:{workspace_id}:{lineage_event_id}:{result_node_id}"},
    )
    work = await _load_crop_work(
        session,
        workspace_id=workspace_id,
        lineage_event_id=lineage_event_id,
        result_node_id=result_node_id,
    )
    if work is None:
        return
    (
        event,
        node,
        intent,
        source,
        lineage_expected_version,
        lineage_expected_representative_media_id,
    ) = work
    if (
        expected_result_version != lineage_expected_version
        or expected_representative_media_id != lineage_expected_representative_media_id
    ):
        raise ValueError("Crop event apply conditions do not match immutable lineage")
    existing = await session.scalar(
        select(MediaAsset)
        .where(
            MediaAsset.workspace_id == workspace_id,
            MediaAsset.derivation_key == intent.derivation_key,
        )
        .with_for_update()
    )
    if existing is not None:
        if not crop_intent_matches_media(existing, intent) or existing.status != "available":
            raise ValueError("An incompatible crop derivative key already exists")
        if not safe_media_path(media_root, existing.storage_key).is_file():
            raise ValueError("The existing crop derivative content is unavailable")
        await _apply_derivative_representative(
            session,
            workspace_id=workspace_id,
            node=node,
            media=existing,
            lineage_event=event,
            expected_result_version=lineage_expected_version,
            expected_representative_media_id=lineage_expected_representative_media_id,
        )
        return

    source_path = safe_media_path(media_root, source.storage_key)
    if not source_path.is_file():
        raise ValueError("The crop source content is unavailable")
    verified_dimensions = await asyncio.to_thread(
        verified_image_dimensions,
        source_path,
        source.mime_type,
        source.sha256,
    )
    if verified_dimensions != (source.width, source.height):
        raise ValueError("The crop source content does not match trusted metadata")
    # _load_crop_work has already checked these persisted dimensions.  Preserve
    # the explicit assertion across the async boundary for static analysis too.
    assert source.width is not None
    assert source.height is not None
    final_path: Path | None = None
    final_path_created = False
    temporary_path: Path | None = None
    try:
        # The sibling placement makes an atomic hard-link promotion possible on
        # ordinary media roots while ensuring the temp is never browser-addressable.
        derivative_directory = safe_media_path(
            media_root,
            content_addressed_storage_key(
                workspace_id=workspace_id,
                namespace="derivatives",
                sha256="0" * 64,
            ),
        ).parent
        await asyncio.to_thread(derivative_directory.mkdir, parents=True, exist_ok=True)
        descriptor, temporary_name = await asyncio.to_thread(
            tempfile.mkstemp,
            suffix=".tmp",
            prefix=".crop-",
            dir=derivative_directory,
        )
        os.close(descriptor)
        temporary_path = Path(temporary_name)
        digest, byte_size, width, height = await asyncio.to_thread(
            _render_derivative,
            source_path=source_path,
            source_mime_type=source.mime_type,
            expected_dimensions=(source.width, source.height),
            intent=intent,
            output_path=temporary_path,
        )
        storage_key = content_addressed_storage_key(
            workspace_id=workspace_id,
            namespace="derivatives",
            sha256=digest,
        )
        final_path = safe_media_path(media_root, storage_key)
        # Different approved transforms may produce the same bytes.  Keep this
        # lock through the caller's transaction outcome so a failed creator can
        # clean up only its own final path before another derivative starts using
        # that content-addressed location.
        await session.execute(
            text("SELECT pg_advisory_xact_lock(hashtextextended(:key, 24))"),
            {"key": f"derive-output:{workspace_id}:{digest}"},
        )
        final_path_created = await promote_temporary_file(
            temporary_path=temporary_path,
            final_path=final_path,
        )
        derivative = MediaAsset(
            id=uuid.uuid7(),
            workspace_id=workspace_id,
            sha256=digest,
            storage_key=storage_key,
            mime_type=source.mime_type,
            byte_size=byte_size,
            width=width,
            height=height,
            status="available",
            original_asset_id=source.id,
            derivation_key=intent.derivation_key,
            derivation=intent.derivation,
            available_at=datetime.now(UTC),
        )
        session.add(derivative)
        try:
            await session.flush()
        except IntegrityError as error:
            raise ValueError("Could not persist the crop derivative identity") from error
        await _apply_derivative_representative(
            session,
            workspace_id=workspace_id,
            node=node,
            media=derivative,
            lineage_event=event,
            expected_result_version=lineage_expected_version,
            expected_representative_media_id=lineage_expected_representative_media_id,
        )
    except BaseException:
        if final_path_created and final_path is not None:
            await remove_if_present(final_path)
        raise
    finally:
        if temporary_path is not None:
            await remove_if_present(temporary_path)
