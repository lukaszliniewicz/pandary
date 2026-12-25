import hashlib
import json
import uuid
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from decimal import Decimal
from typing import Any, TypedDict, cast

from fastapi import HTTPException, status

from pandary.api.reclassification_models import (
    NodeReclassificationDecisionRequest,
    NodeReclassificationRequest,
    ReclassificationOverrides,
)
from pandary.db.base import JsonObject, JsonValue
from pandary.db.models import NodeReclassificationSet
from pandary.domain.operations import request_digest
from pandary.processing.proposals import (
    AttributeProposal,
    NormalizedProposal,
    TaxonomyProposal,
    ValueProposal,
    normalize_model_proposal,
)

__all__ = [
    "_RECLASSIFICATION_FIELD_KEYS",
    "_CandidateTarget",
    "_CategorySelection",
    "_candidate_stage_run_id",
    "_candidate_target",
    "_decision_request_digest",
    "_request_digest",
    "_semantic_baseline_digest",
    "_semantic_entries",
    "_with_reviewer_overrides",
]


class _CategorySelectionSnapshot(TypedDict):
    category_id: str
    stable_key: str


_RECLASSIFICATION_FIELD_KEYS = frozenset(
    {"title", "description", "search_description", "transcription", "ocr_text"}
)


@dataclass(frozen=True, slots=True)
class _CandidateTarget:
    fields: dict[str, ValueProposal]
    attributes: dict[str, AttributeProposal]
    taxonomy: list[TaxonomyProposal] | None
    category_selections: list[_CategorySelection] | None = None
    tags: list[str] | None = None


@dataclass(frozen=True, slots=True)
class _CategorySelection:
    category_id: uuid.UUID
    stable_key: str
    confidence: Decimal | None


def _request_digest(node_id: uuid.UUID, request: NodeReclassificationRequest) -> bytes:
    return request_digest(
        json.dumps(
            {
                "node_id": str(node_id),
                "observation_id": str(request.observation_id),
                "correction_note": request.correction_note,
                "profile_revision_id": (
                    str(request.profile_revision_id)
                    if request.profile_revision_id is not None
                    else None
                ),
            },
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
    )


def _decision_request_digest(
    reclassification_id: uuid.UUID,
    request: NodeReclassificationDecisionRequest,
) -> bytes:
    return request_digest(
        json.dumps(
            {
                "reclassification_id": str(reclassification_id),
                "request": request.model_dump(
                    mode="json", exclude={"operation_id"}, exclude_unset=True
                ),
            },
            ensure_ascii=False,
            separators=(",", ":"),
            sort_keys=True,
        ).encode()
    )


def _semantic_baseline_digest(snapshot: JsonObject) -> str:
    """Hash effective catalogue facts, deliberately excluding review/provenance churn."""

    raw_node = snapshot.get("node")
    node: Mapping[object, object] = (
        cast(Mapping[object, object], raw_node) if isinstance(raw_node, dict) else {}
    )
    semantic: JsonObject = {
        "node": {
            "provisional_name": node.get("provisional_name"),
            "description": node.get("description"),
            "properties": node.get("properties", {}),
        },
        "fields": _semantic_entries(snapshot.get("fields"), ("key", "value")),
        "attributes": _semantic_entries(snapshot.get("attributes"), ("key", "value", "unit")),
        "taxonomy": _semantic_entries(snapshot.get("taxonomy"), ("stable_key",)),
        "tags": _semantic_entries(snapshot.get("tags"), ("normalized_name",)),
    }
    encoded = json.dumps(
        semantic, ensure_ascii=False, separators=(",", ":"), sort_keys=True
    ).encode()
    return hashlib.sha256(encoded).hexdigest()


def _semantic_entries(raw: object, keys: tuple[str, ...]) -> list[dict[str, object]]:
    """Return a stable semantic projection while retaining duplicate effective facts."""

    values: list[dict[str, object]] = []
    if isinstance(raw, list):
        for entry in cast(Sequence[object], raw):
            if isinstance(entry, dict):
                values.append({key: cast(Mapping[object, object], entry).get(key) for key in keys})
    return sorted(
        values,
        key=lambda value: json.dumps(
            value, ensure_ascii=False, separators=(",", ":"), sort_keys=True
        ),
    )


def _candidate_target(record: NodeReclassificationSet) -> _CandidateTarget:
    if record.validation_report.get("valid") is not True:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This reclassification has no valid candidate to accept",
        )
    snapshot = record.candidate_snapshot
    if (
        snapshot.get("schema_version") != 1
        or snapshot.get("removal_semantics") != "not_expressed"
        or not isinstance(snapshot.get("proposed_values"), dict)
        or not isinstance(snapshot.get("present"), dict)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This reclassification candidate is invalid",
        )
    proposed_values = cast(dict[str, Any], snapshot["proposed_values"])
    present = cast(dict[str, Any], snapshot["present"])
    allowed_values = _RECLASSIFICATION_FIELD_KEYS | {
        "attributes",
        "taxonomy_paths",
        "categories",
        "tags",
    }
    if not set(proposed_values).issubset(allowed_values):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This reclassification candidate is invalid",
        )
    # A correction set can intentionally carry no model-proposed values.  It is
    # still safe to accept when the worker marked its canonical snapshot valid:
    # the reviewer may record a no-op decision or make an explicit, bounded
    # override (for example clearing a stale taxonomy).  Do not pass that exact
    # empty shape through the ordinary ingestion normalizer, whose useful-output
    # rule correctly rejects an empty model response.  The `present` checks below
    # make any non-empty claim in an otherwise empty snapshot fail closed.
    proposal = (
        normalize_model_proposal(proposed_values, allow_items=False)
        if proposed_values
        else NormalizedProposal()
    )
    if proposal.issues or proposal.item_groups:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This reclassification candidate is invalid",
        )
    field_keys = present.get("field_keys")
    attribute_keys = present.get("attribute_keys")
    taxonomy_paths = present.get("taxonomy_paths")
    category_selections = present.get("category_selections", [])
    tag_names = present.get("tag_names")
    if not (
        isinstance(field_keys, list)
        and isinstance(attribute_keys, list)
        and isinstance(taxonomy_paths, list)
        and isinstance(category_selections, list)
        and isinstance(tag_names, list)
        and all(isinstance(key, str) for key in cast(Sequence[object], field_keys))
        and all(isinstance(key, str) for key in cast(Sequence[object], attribute_keys))
        and all(isinstance(name, str) for name in cast(Sequence[object], tag_names))
        and all(
            isinstance(path, list)
            and all(isinstance(part, str) for part in cast(Sequence[object], path))
            for path in cast(Sequence[object], taxonomy_paths)
        )
        and all(
            isinstance(selection, dict)
            and isinstance(cast(Mapping[object, object], selection).get("stable_key"), str)
            and isinstance(cast(Mapping[object, object], selection).get("category_id"), str)
            for selection in cast(Sequence[object], category_selections)
        )
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This reclassification candidate is invalid",
        )
    field_keys = cast(list[str], field_keys)
    attribute_keys = cast(list[str], attribute_keys)
    taxonomy_paths = cast(list[list[str]], taxonomy_paths)
    category_selections = cast(list[_CategorySelectionSnapshot], category_selections)
    tag_names = cast(list[str], tag_names)
    attributes_by_key: dict[str, AttributeProposal] = {}
    for attribute in proposal.attributes:
        if attribute.key in attributes_by_key:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This reclassification candidate is invalid",
            )
        attributes_by_key[attribute.key] = attribute
    normalized_paths = [list(value.path) for value in proposal.taxonomy]
    normalized_category_keys = [value.stable_key for value in proposal.categories]
    resolved_category_keys = [selection["stable_key"] for selection in category_selections]
    if len(resolved_category_keys) != len(set(resolved_category_keys)):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This reclassification candidate is invalid",
        )
    resolved_categories: list[_CategorySelection] = []
    for selection in category_selections:
        try:
            category_id = uuid.UUID(selection["category_id"])
        except ValueError as error:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This reclassification candidate is invalid",
            ) from error
        proposal_category = next(
            (value for value in proposal.categories if value.stable_key == selection["stable_key"]),
            None,
        )
        if proposal_category is None:
            raise HTTPException(
                status_code=status.HTTP_409_CONFLICT,
                detail="This reclassification candidate is invalid",
            )
        resolved_categories.append(
            _CategorySelection(
                category_id=category_id,
                stable_key=selection["stable_key"],
                confidence=proposal_category.confidence,
            )
        )
    if (
        set(field_keys) != set(proposal.fields)
        or not set(field_keys).issubset(_RECLASSIFICATION_FIELD_KEYS)
        or len(field_keys) != len(set(field_keys))
        or set(attribute_keys) != set(attributes_by_key)
        or len(attribute_keys) != len(set(attribute_keys))
        or taxonomy_paths != normalized_paths
        or len({tuple(path) for path in normalized_paths}) != len(normalized_paths)
        or any(key not in normalized_category_keys for key in resolved_category_keys)
        or sorted(tag_names) != sorted(tag.casefold() for tag in proposal.tags)
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="This reclassification candidate is invalid",
        )
    return _CandidateTarget(
        fields=dict(proposal.fields),
        attributes=attributes_by_key,
        taxonomy=list(proposal.taxonomy) or None,
        category_selections=resolved_categories or None,
        tags=list(proposal.tags) or None,
    )


def _with_reviewer_overrides(
    candidate: _CandidateTarget,
    overrides: ReclassificationOverrides | None,
) -> tuple[
    dict[str, ValueProposal | None],
    dict[str, AttributeProposal],
    list[TaxonomyProposal] | None,
    list[str] | None,
    set[str],
    set[str],
    bool,
    bool,
    bool,
]:
    fields: dict[str, ValueProposal | None] = dict(candidate.fields)
    attributes = dict(candidate.attributes)
    taxonomy = candidate.taxonomy
    tags = candidate.tags
    override_fields: set[str] = set()
    override_attributes: set[str] = set()
    attributes_overridden = False
    taxonomy_overridden = False
    tags_overridden = False
    if overrides is None:
        return (
            fields,
            attributes,
            taxonomy,
            tags,
            override_fields,
            override_attributes,
            attributes_overridden,
            taxonomy_overridden,
            tags_overridden,
        )
    if overrides.fields is not None:
        for field_key in overrides.fields.model_fields_set:
            value = getattr(overrides.fields, field_key)
            override_fields.add(field_key)
            fields[field_key] = ValueProposal(value.strip()) if value is not None else None
    if "attributes" in overrides.model_fields_set:
        # ReclassificationOverrides rejects an explicit null, preserving the
        # distinction between an omitted candidate-only attribute set and an
        # explicit reviewer replacement.
        assert overrides.attributes is not None
        # Attributes are a reviewer-owned collection when supplied. In contrast
        # to a model candidate (whose omissions mean "leave alone"), an explicit
        # override is final intent: [] clears, and a non-empty list replaces.
        attributes = {}
        for attribute in overrides.attributes:
            attributes[attribute.key] = AttributeProposal(
                key=attribute.key,
                value=cast(JsonValue, attribute.value),
                unit=attribute.unit,
            )
            override_attributes.add(attribute.key)
        attributes_overridden = True
    if "taxonomy_paths" in overrides.model_fields_set and overrides.taxonomy_paths is not None:
        taxonomy = [TaxonomyProposal(tuple(path)) for path in overrides.taxonomy_paths]
        taxonomy_overridden = True
    if "tags" in overrides.model_fields_set and overrides.tags is not None:
        tags = list(overrides.tags)
        tags_overridden = True
    return (
        fields,
        attributes,
        taxonomy,
        tags,
        override_fields,
        override_attributes,
        attributes_overridden,
        taxonomy_overridden,
        tags_overridden,
    )


def _candidate_stage_run_id(record: NodeReclassificationSet) -> uuid.UUID | None:
    raw_stage_run_id = record.validation_report.get("stage_run_id")
    try:
        return uuid.UUID(str(raw_stage_run_id))
    except TypeError, ValueError:
        return None
