from __future__ import annotations

import json
import re
from collections.abc import Iterable, Mapping, Sequence
from dataclasses import dataclass, field
from decimal import Decimal, InvalidOperation
from typing import Any

from pandary.db.base import JsonObject, JsonValue
from pandary.media.derivatives import CROP_COORDINATE_SPACE, CropIntentError, canonical_crop_rect
from pandary.processing.book_contract import BookProposal, normalize_book_proposal

MAX_FIELD_LENGTH = 20_000
MAX_ATTRIBUTES = 30
MAX_TAGS = 20
MAX_TAXONOMY_PATHS = 5
MAX_TAXONOMY_DEPTH = 8
MAX_ITEM_GROUPS = 50

# These are the stable task keys seeded by Pandary.  The aliases keep the
# normalization boundary explicit for workspace-local task revisions that use
# the same reviewed meaning under a more descriptive key.
_TRANSCRIPTION_TASK_KEYS = frozenset(
    {
        "transcription",
        "audio_transcription",
        "spoken_note_transcription",
    }
)
_BASE_OUTPUT_FIELDS = frozenset(
    {
        "title",
        "description",
        "search_description",
        "attributes",
        "categories",
        "tags",
        "quantity",
        "items",
    }
)
# Old frozen packets and provider artifacts retain their original path-based contract.
# New invocations advertise only governed category keys.
_KNOWN_OUTPUT_FIELDS = _BASE_OUTPUT_FIELDS | frozenset(
    {
        "taxonomy_paths",
        "taxonomy",
        "transcription",
        "ocr_text",
        "visible_text",
        "book",
        "document_candidate",
    }
)
_ITEM_METADATA_FIELDS = frozenset({"kind_key", "confidence", "media_indices", "crop"})


def _image_media_indices(
    media_manifest: Sequence[Mapping[str, object]] | None,
) -> frozenset[int] | None:
    """Return the exact one-based image attachment indices for an invocation.

    ``None`` is retained as the compatibility mode for callers that normalize a
    provider payload without an invocation manifest.  The processing engine always
    supplies the manifest, including an empty one, so live output validation is
    fail-closed and cannot fall back to the historical 1..20 range.
    """

    if media_manifest is None:
        return None
    return frozenset(
        index
        for index, media in enumerate(media_manifest, start=1)
        if isinstance(mime_type := media.get("mime_type"), str) and mime_type.startswith("image/")
    )


def item_group_equivalence_key(
    content: Mapping[str, object],
) -> tuple[str, str, tuple[str, ...], str]:
    """Build a conservative identity for duplicate decomposition groups.

    The key intentionally ignores descriptive fields and confidence.  Groups are
    equivalent only when their normalized title, kind, evidence assignment, and
    crop all match.  Keeping the assignment in the key avoids merging two
    distinct-looking records that merely share a title.
    """

    raw_title = content.get("title")
    if isinstance(raw_title, dict):
        raw_title = raw_title.get("value")
    title = " ".join(raw_title.split()).casefold() if isinstance(raw_title, str) else ""
    raw_kind = content.get("kind_key")
    kind = " ".join(raw_kind.split()).casefold() if isinstance(raw_kind, str) else ""
    raw_assignment = content.get("media_asset_ids", content.get("media_indices", ()))
    if isinstance(raw_assignment, list | tuple | set | frozenset):
        assignment = tuple(sorted(str(value) for value in raw_assignment))
    else:
        assignment = ()
    crop = content.get("crop")
    crop_key = json.dumps(crop, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return title, kind, assignment, crop_key


def proposal_output_fields(
    *, task_keys: Iterable[str], media_manifest: Iterable[Mapping[str, object]], allow_items: bool
) -> frozenset[str]:
    """Return the model-output fields this invocation may create proposals for.

    Task selection is necessary but not sufficient: the invocation must also
    carry the corresponding media modality. Any image-understanding stage may
    conservatively report text it can actually see, while transcription additionally
    requires an explicit audio task. This keeps a JPEG-only run from turning an
    accidental transcription field into a catalogue value.
    """

    normalized_task_keys = {key.strip().casefold() for key in task_keys}
    modalities: set[str] = set()
    for item in media_manifest:
        mime_type = item.get("mime_type")
        modality = (
            "image"
            if isinstance(mime_type, str) and mime_type.startswith("image/")
            else "audio"
            if isinstance(mime_type, str) and mime_type.startswith("audio/")
            else "pdf"
            if mime_type == "application/pdf"
            else "other"
        )
        modalities.add(modality)
    fields = set(_BASE_OUTPUT_FIELDS)
    if allow_items is False or "image" not in modalities:
        fields.discard("items")
    if "image" in modalities:
        fields.update({"ocr_text", "visible_text", "book"})
    if "audio" in modalities and normalized_task_keys & _TRANSCRIPTION_TASK_KEYS:
        fields.add("transcription")
    return frozenset(fields)


@dataclass(frozen=True, slots=True)
class ValueProposal:
    value: JsonValue
    confidence: Decimal | None = None


@dataclass(frozen=True, slots=True)
class AttributeProposal:
    key: str
    value: JsonValue
    confidence: Decimal | None = None
    unit: str | None = None


@dataclass(frozen=True, slots=True)
class TaxonomyProposal:
    path: tuple[str, ...]
    confidence: Decimal | None = None


@dataclass(frozen=True, slots=True)
class CategoryProposal:
    """A model selection from the server-advertised governed vocabulary."""

    stable_key: str
    confidence: Decimal | None = None


@dataclass(frozen=True, slots=True)
class ItemGroupProposal:
    content: JsonObject
    confidence: Decimal | None = None


@dataclass(frozen=True, slots=True)
class DocumentCandidate:
    classification: str
    confidence: Decimal
    media_indices: tuple[int, ...]


@dataclass(slots=True)
class NormalizedProposal:
    fields: dict[str, ValueProposal] = field(default_factory=dict)
    attributes: list[AttributeProposal] = field(default_factory=list)
    taxonomy: list[TaxonomyProposal] = field(default_factory=list)
    categories: list[CategoryProposal] = field(default_factory=list)
    tags: list[str] = field(default_factory=list)
    item_groups: list[ItemGroupProposal] = field(default_factory=list)
    book: BookProposal | None = None
    document_candidate: DocumentCandidate | None = None
    issues: list[str] = field(default_factory=list)

    @property
    def useful(self) -> bool:
        return bool(
            self.fields
            or self.attributes
            or self.taxonomy
            or self.categories
            or self.tags
            or self.item_groups
            or self.book
            or self.document_candidate
        )


def _document_candidate(
    raw: object, allowed_media_indices: frozenset[int] | None, issues: list[str]
) -> DocumentCandidate | None:
    if not isinstance(raw, dict):
        issues.append("document_candidate must be an object")
        return None
    classification = raw.get("classification")
    confidence = raw.get("confidence")
    indices = raw.get("media_indices")
    if classification not in {"document", "book", "object", "uncertain"}:
        issues.append("document_candidate has an invalid classification")
        return None
    if isinstance(confidence, bool) or not isinstance(confidence, int | float | Decimal):
        issues.append("document_candidate confidence must be a number")
        return None
    try:
        normalized_confidence = Decimal(str(confidence))
    except InvalidOperation:
        issues.append("document_candidate confidence is invalid")
        return None
    if not normalized_confidence.is_finite() or not 0 <= normalized_confidence <= 1:
        issues.append("document_candidate confidence is outside 0..1")
        return None
    if (
        not isinstance(indices, list)
        or len(indices) > 32
        or any(isinstance(index, bool) or not isinstance(index, int) for index in indices)
        or len(set(indices)) != len(indices)
    ):
        issues.append("document_candidate media_indices must be unique image indices (max 32)")
        return None
    if allowed_media_indices is None or not set(indices) <= allowed_media_indices:
        issues.append("document_candidate references media outside the frozen image manifest")
        return None
    if set(raw) != {"classification", "confidence", "media_indices"}:
        issues.append("document_candidate has missing or unexpected fields")
        return None
    return DocumentCandidate(classification, normalized_confidence, tuple(indices))


def _confidence(value: object, issues: list[str], path: str) -> Decimal | None:
    if value is None:
        return None
    if isinstance(value, bool) or not isinstance(value, int | float | str | Decimal):
        issues.append(f"{path}.confidence must be a number from 0 to 1")
        return None
    try:
        parsed = Decimal(str(value))
    except InvalidOperation:
        issues.append(f"{path}.confidence must be a number from 0 to 1")
        return None
    # NaN and infinities parse, but comparing a NaN Decimal raises outside the try.
    if not parsed.is_finite() or parsed < 0 or parsed > 1:
        issues.append(f"{path}.confidence must be a number from 0 to 1")
        return None
    return parsed.quantize(Decimal("0.0001"))


def _string_value(
    raw: object,
    *,
    issues: list[str],
    path: str,
    maximum: int = MAX_FIELD_LENGTH,
) -> ValueProposal | None:
    confidence: Decimal | None = None
    value = raw
    if isinstance(raw, dict):
        value = raw.get("value")
        confidence = _confidence(raw.get("confidence"), issues, path)
    if not isinstance(value, str) or not value.strip():
        if value is not None:
            issues.append(f"{path} must contain non-empty text")
        return None
    normalized = value.strip()
    if len(normalized) > maximum:
        issues.append(f"{path} exceeded {maximum} characters and was truncated")
        normalized = normalized[:maximum]
    return ValueProposal(normalized, confidence)


def _json_value(value: Any) -> JsonValue:
    if value is None or isinstance(value, str | int | float | bool | list | dict):
        return value
    return str(value)


def _attributes(raw: object, proposal: NormalizedProposal) -> None:
    entries: list[object]
    if isinstance(raw, dict):
        entries = [{"key": key, "value": value} for key, value in raw.items()]
    elif isinstance(raw, list):
        entries = raw
    elif raw is None:
        return
    else:
        proposal.issues.append("attributes must be an object or list")
        return
    for index, item in enumerate(entries[:MAX_ATTRIBUTES]):
        path = f"attributes[{index}]"
        if not isinstance(item, dict):
            proposal.issues.append(f"{path} must be an object")
            continue
        key = item.get("key") or item.get("name")
        value = item.get("value")
        confidence_value = item.get("confidence")
        unit = item.get("unit")
        if (
            isinstance(value, dict)
            and "value" in value
            and set(value).issubset({"value", "confidence", "unit"})
        ):
            confidence_value = (
                confidence_value if confidence_value is not None else value.get("confidence")
            )
            unit = unit if unit is not None else value.get("unit")
            value = value.get("value")
            proposal.issues.append(f"{path}.value nested envelope was normalized")
        if not isinstance(key, str) or not key.strip() or value is None:
            proposal.issues.append(f"{path} requires a key and value")
            continue
        normalized_key = key.strip().casefold().replace(" ", "_")[:160]
        proposal.attributes.append(
            AttributeProposal(
                key=normalized_key,
                value=_json_value(value),
                confidence=_confidence(confidence_value, proposal.issues, path),
                unit=unit.strip()[:40] if isinstance(unit, str) and unit.strip() else None,
            )
        )
    if len(entries) > MAX_ATTRIBUTES:
        proposal.issues.append(f"attributes was limited to {MAX_ATTRIBUTES} entries")


def _taxonomy(raw: object, proposal: NormalizedProposal) -> None:
    if raw is None:
        return
    entries = raw if isinstance(raw, list) else [raw]
    for index, item in enumerate(entries[:MAX_TAXONOMY_PATHS]):
        path_key = f"taxonomy[{index}]"
        confidence: Decimal | None = None
        path_value: object = item
        if isinstance(item, dict):
            path_value = item.get("path") or item.get("value")
            confidence = _confidence(item.get("confidence"), proposal.issues, path_key)
        if isinstance(path_value, str):
            parts = [part.strip() for part in path_value.split(">") if part.strip()]
        elif isinstance(path_value, list):
            parts = [part.strip() for part in path_value if isinstance(part, str) and part.strip()]
        else:
            parts = []
        if not parts:
            proposal.issues.append(f"{path_key} requires a non-empty path")
            continue
        if len(parts) > MAX_TAXONOMY_DEPTH:
            proposal.issues.append(
                f"{path_key} exceeded {MAX_TAXONOMY_DEPTH} levels and was truncated"
            )
            parts = parts[:MAX_TAXONOMY_DEPTH]
        proposal.taxonomy.append(TaxonomyProposal(tuple(part[:240] for part in parts), confidence))
    if len(entries) > MAX_TAXONOMY_PATHS:
        proposal.issues.append(f"taxonomy was limited to {MAX_TAXONOMY_PATHS} paths")


def _categories(raw: object, proposal: NormalizedProposal) -> None:
    if raw is None:
        return
    entries = raw if isinstance(raw, list) else [raw]
    seen: set[str] = set()
    for index, item in enumerate(entries[:MAX_TAXONOMY_PATHS]):
        value = item
        confidence: Decimal | None = None
        if isinstance(item, dict):
            value = item.get("stable_key") or item.get("key")
            confidence = _confidence(
                item.get("confidence"), proposal.issues, f"categories[{index}]"
            )
        if not isinstance(value, str):
            proposal.issues.append(f"categories[{index}] requires a category stable_key")
            continue
        normalized = value.strip().casefold()
        if not re.fullmatch(r"[a-z0-9][a-z0-9_-]{0,159}", normalized):
            proposal.issues.append(f"categories[{index}] has an invalid category stable_key")
            continue
        if normalized not in seen:
            seen.add(normalized)
            proposal.categories.append(CategoryProposal(normalized, confidence))
    if len(entries) > MAX_TAXONOMY_PATHS:
        proposal.issues.append(f"categories was limited to {MAX_TAXONOMY_PATHS} entries")


def _tags(raw: object, proposal: NormalizedProposal) -> None:
    if raw is None:
        return
    if not isinstance(raw, list):
        proposal.issues.append("tags must be a list")
        return
    seen: set[str] = set()
    for index, item in enumerate(raw[:MAX_TAGS]):
        value = item.get("name") if isinstance(item, dict) else item
        if not isinstance(value, str) or not value.strip():
            proposal.issues.append(f"tags[{index}] must be non-empty text")
            continue
        name = value.strip()[:160]
        normalized = name.casefold()
        if normalized not in seen:
            proposal.tags.append(name)
            seen.add(normalized)
    if len(raw) > MAX_TAGS:
        proposal.issues.append(f"tags was limited to {MAX_TAGS} entries")


def _quantity(raw: object, proposal: NormalizedProposal) -> None:
    if raw is None or any(attribute.key == "quantity" for attribute in proposal.attributes):
        return
    confidence: Decimal | None = None
    value = raw
    if isinstance(raw, dict):
        value = raw.get("value")
        confidence = _confidence(raw.get("confidence"), proposal.issues, "quantity")
    if isinstance(value, bool) or not isinstance(value, int) or not 1 <= value <= 1_000_000:
        proposal.issues.append("quantity must be a whole number from 1 to 1000000")
        return
    proposal.attributes.append(
        AttributeProposal(
            key="quantity",
            value=value,
            confidence=confidence,
        )
    )


def normalized_proposal_content(proposal: NormalizedProposal) -> JsonObject:
    content: JsonObject = {}
    for key, value in proposal.fields.items():
        content[key] = (
            {"value": value.value, "confidence": float(value.confidence)}
            if value.confidence is not None
            else value.value
        )
    if proposal.attributes:
        content["attributes"] = [
            {
                "key": value.key,
                "value": value.value,
                **({"confidence": float(value.confidence)} if value.confidence is not None else {}),
                **({"unit": value.unit} if value.unit is not None else {}),
            }
            for value in proposal.attributes
        ]
    if proposal.taxonomy:
        content["taxonomy_paths"] = [
            {
                "path": list(value.path),
                **({"confidence": float(value.confidence)} if value.confidence is not None else {}),
            }
            for value in proposal.taxonomy
        ]
    if proposal.categories:
        content["categories"] = [
            {
                "stable_key": value.stable_key,
                **({"confidence": float(value.confidence)} if value.confidence is not None else {}),
            }
            for value in proposal.categories
        ]
    if proposal.tags:
        content["tags"] = list(proposal.tags)
    if proposal.book is not None:
        content["book"] = proposal.book.model_dump(mode="json", exclude_none=True)
    return content


def reclassification_candidate_snapshot(proposal: NormalizedProposal) -> JsonObject:
    """Persist a bounded proposed replacement without implying removal semantics.

    The ordinary proposal schema has no explicit delete operation.  A correction set
    therefore records the model's complete *present* candidate separately from its
    baseline.  The later acceptance flow can make deletion/replacement choices visible
    to a reviewer instead of treating omitted values as silently removed.
    """

    proposed_values = normalized_proposal_content(proposal)
    present: JsonObject = {
        "field_keys": sorted(proposal.fields),
        "attribute_keys": sorted({value.key for value in proposal.attributes}),
        "taxonomy_paths": [list(value.path) for value in proposal.taxonomy],
        "tag_names": sorted({value.casefold() for value in proposal.tags}),
    }
    if proposal.categories:
        present["category_keys"] = [value.stable_key for value in proposal.categories]
    return {
        "schema_version": 1,
        "proposed_values": proposed_values,
        "present": present,
        "removal_semantics": "not_expressed",
    }


def _merge_single_item(target: NormalizedProposal, source: NormalizedProposal) -> None:
    for key, value in source.fields.items():
        target.fields.setdefault(key, value)
    existing_attributes = {value.key for value in target.attributes}
    target.attributes.extend(
        value for value in source.attributes if value.key not in existing_attributes
    )
    target.taxonomy.extend(source.taxonomy)
    seen_tags = {value.casefold() for value in target.tags}
    target.tags.extend(value for value in source.tags if value.casefold() not in seen_tags)


def _item_crop(
    raw: object,
    proposal: NormalizedProposal,
    *,
    path: str,
    allowed_media_indices: frozenset[int] | None,
) -> JsonObject | None:
    """Normalize one model crop before it is bound to trusted evidence.

    The model may name only a one-based attachment index here.  The processing
    engine resolves that index against its exact invocation manifest before a
    persisted proposal receives a media UUID.
    """

    if not isinstance(raw, dict) or set(raw) != {"media_index", "rect", "coordinate_space"}:
        proposal.issues.append(
            f"{path}.crop must contain only media_index, rect, and coordinate_space"
        )
        return None
    media_index = raw.get("media_index")
    if (
        not isinstance(media_index, int)
        or isinstance(media_index, bool)
        or (allowed_media_indices is not None and media_index not in allowed_media_indices)
    ):
        proposal.issues.append(
            f"{path}.crop.media_index must reference an allowed image attachment"
        )
        return None
    if raw.get("coordinate_space") != CROP_COORDINATE_SPACE:
        proposal.issues.append(f"{path}.crop.coordinate_space is unsupported")
        return None
    rect = raw.get("rect")
    if not isinstance(rect, dict):
        proposal.issues.append(f"{path}.crop.rect must be a normalized rectangle")
        return None
    if any(
        isinstance(rect.get(key), bool) or not isinstance(rect.get(key), int | float | Decimal)
        for key in ("x", "y", "width", "height")
    ):
        proposal.issues.append(f"{path}.crop.rect must use numeric coordinates")
        return None
    try:
        canonical_rect = canonical_crop_rect(rect)
    except CropIntentError:
        proposal.issues.append(f"{path}.crop.rect is not a valid normalized rectangle")
        return None
    return {
        "media_index": media_index,
        "rect": canonical_rect,
        "coordinate_space": CROP_COORDINATE_SPACE,
    }


def _items(
    raw: object,
    proposal: NormalizedProposal,
    *,
    allowed_output_fields: frozenset[str] | None,
    allowed_media_indices: frozenset[int] | None,
) -> None:
    if raw is None:
        return
    if not isinstance(raw, list):
        proposal.issues.append("items must be a list of distinct physical item groups")
        return
    groups: list[ItemGroupProposal] = []
    seen_groups: set[tuple[str, str, tuple[str, ...], str]] = set()
    for index, item in enumerate(raw[:MAX_ITEM_GROUPS]):
        path = f"items[{index}]"
        if not isinstance(item, dict):
            proposal.issues.append(f"{path} must be an object")
            continue
        unexpected_item_fields = set(item) - (
            (_KNOWN_OUTPUT_FIELDS - {"book"}) | _ITEM_METADATA_FIELDS
        )
        for key in sorted(unexpected_item_fields):
            proposal.issues.append(f"{path}.{key} was unexpected and ignored")
        child = normalize_model_proposal(
            {
                key: value
                for key, value in item.items()
                if key not in _ITEM_METADATA_FIELDS and key in _KNOWN_OUTPUT_FIELDS - {"book"}
            },
            allow_items=False,
            allowed_output_fields=allowed_output_fields,
        )
        for issue in child.issues:
            proposal.issues.append(f"{path}.{issue}")
        if not child.useful:
            continue
        confidence = _confidence(item.get("confidence"), proposal.issues, path)
        content = normalized_proposal_content(child)
        kind_key = item.get("kind_key")
        if isinstance(kind_key, str) and kind_key.strip():
            content["kind_key"] = kind_key.strip()[:80]
        item_media_invalid = False
        media_indices = item.get("media_indices")
        normalized_indices: list[int] = []
        if media_indices is None and allowed_media_indices is not None:
            proposal.issues.append(
                f"{path}.media_indices must contain at least one image attachment"
            )
            item_media_invalid = True
        elif isinstance(media_indices, list):
            if not media_indices:
                proposal.issues.append(f"{path}.media_indices must contain at least one image")
                item_media_invalid = True
            for raw_index in media_indices[:20]:
                if (
                    isinstance(raw_index, int)
                    and not isinstance(raw_index, bool)
                    and (allowed_media_indices is None or raw_index in allowed_media_indices)
                ):
                    if raw_index not in normalized_indices:
                        normalized_indices.append(raw_index)
                else:
                    proposal.issues.append(
                        f"{path}.media_indices contained an invalid or non-image attachment"
                    )
                    item_media_invalid = True
            if normalized_indices:
                content["media_indices"] = normalized_indices
        elif media_indices is not None:
            proposal.issues.append(f"{path}.media_indices must be a list of attachment indices")
            item_media_invalid = True
        crop = (
            _item_crop(
                item.get("crop"),
                proposal,
                path=path,
                allowed_media_indices=allowed_media_indices,
            )
            if "crop" in item
            else None
        )
        if "crop" in item and crop is None:
            item_media_invalid = True
        if crop is not None:
            crop_media_index = crop["media_index"]
            if crop_media_index not in normalized_indices:
                proposal.issues.append(f"{path}.crop.media_index must also appear in media_indices")
                item_media_invalid = True
            else:
                content["crop"] = crop
        if item_media_invalid:
            proposal.issues.append(
                f"{path} was rejected because its media assignment or crop reference was invalid"
            )
            continue
        equivalence_key = item_group_equivalence_key(content)
        if equivalence_key in seen_groups:
            proposal.issues.append(f"{path} was rejected as a duplicate decomposition group")
            continue
        seen_groups.add(equivalence_key)
        groups.append(ItemGroupProposal(content=content, confidence=confidence))
    if len(raw) > MAX_ITEM_GROUPS:
        proposal.issues.append(f"items was limited to {MAX_ITEM_GROUPS} groups")
    if len(groups) == 1:
        _merge_single_item(
            proposal,
            normalize_model_proposal(
                {
                    key: value
                    for key, value in groups[0].content.items()
                    if key in _KNOWN_OUTPUT_FIELDS
                },
                allow_items=False,
                allowed_output_fields=allowed_output_fields,
            ),
        )
        proposal.issues.append(
            "One item group was folded into the current record; use quantity for identical units"
        )
    elif len(groups) >= 2:
        proposal.item_groups = groups


def normalize_model_proposal(
    content: dict[str, Any],
    *,
    allow_items: bool = True,
    allowed_output_fields: frozenset[str] | None = None,
    media_manifest: Sequence[Mapping[str, object]] | None = None,
    schema_revision: str | int = "v1",
) -> NormalizedProposal:
    proposal = NormalizedProposal()
    allowed_media_indices = _image_media_indices(media_manifest)
    if "document_candidate" in content:
        if schema_revision == "v2-documents":
            proposal.document_candidate = _document_candidate(
                content["document_candidate"], allowed_media_indices, proposal.issues
            )
        else:
            proposal.issues.append("document_candidate was not advertised by this schema; ignored")
    if allowed_output_fields is not None:
        for source_key in sorted(set(content) - _KNOWN_OUTPUT_FIELDS):
            proposal.issues.append(f"{source_key} was unexpected and ignored")
    for source_key, field_key in (
        ("title", "title"),
        ("description", "description"),
        ("search_description", "search_description"),
        ("transcription", "transcription"),
        ("ocr_text", "ocr_text"),
    ):
        if source_key in content and (
            allowed_output_fields is not None and field_key not in allowed_output_fields
        ):
            proposal.issues.append(
                f"{source_key} was not allowed by the selected tasks and evidence; ignored"
            )
            continue
        value = _string_value(
            content.get(source_key),
            issues=proposal.issues,
            path=source_key,
            maximum=1_000 if source_key == "title" else MAX_FIELD_LENGTH,
        )
        if value is not None:
            proposal.fields[field_key] = value
    visible_text = content.get("visible_text")
    if (
        visible_text is not None
        and allowed_output_fields is not None
        and "ocr_text" not in allowed_output_fields
    ):
        proposal.issues.append(
            "visible_text was not allowed by the selected tasks and evidence; ignored"
        )
    elif "ocr_text" not in proposal.fields and (
        allowed_output_fields is None or "ocr_text" in allowed_output_fields
    ):
        if isinstance(visible_text, list):
            joined = "\n".join(
                value.strip() for value in visible_text if isinstance(value, str) and value.strip()
            )
            if joined:
                proposal.fields["ocr_text"] = ValueProposal(joined[:MAX_FIELD_LENGTH])
        else:
            normalized_visible_text = _string_value(
                visible_text,
                issues=proposal.issues,
                path="visible_text",
            )
            if normalized_visible_text is not None:
                proposal.fields["ocr_text"] = normalized_visible_text
    _attributes(content.get("attributes"), proposal)
    _quantity(content.get("quantity"), proposal)
    _taxonomy(content.get("taxonomy_paths", content.get("taxonomy")), proposal)
    _categories(content.get("categories", content.get("category_keys")), proposal)
    _tags(content.get("tags"), proposal)
    if "book" in content:
        if allowed_output_fields is not None and "book" not in allowed_output_fields:
            proposal.issues.append(
                "book was not allowed by the selected tasks and evidence; ignored"
            )
        else:
            proposal.book = normalize_book_proposal(content["book"], proposal.issues)
    items_allowed_by_media = media_manifest is None or bool(allowed_media_indices)
    if (
        allow_items
        and items_allowed_by_media
        and (allowed_output_fields is None or "items" in allowed_output_fields)
    ):
        _items(
            content.get("items"),
            proposal,
            allowed_output_fields=allowed_output_fields,
            allowed_media_indices=allowed_media_indices,
        )
    elif allow_items and "items" in content:
        proposal.issues.append("items was not allowed by the selected tasks and evidence; ignored")
    elif "items" in content:
        proposal.issues.append(
            "Multi-item decomposition was ignored because the pinned profile disables it"
        )
    if not proposal.useful:
        proposal.issues.append("The model returned no recognized catalogue proposal fields")
    return proposal
