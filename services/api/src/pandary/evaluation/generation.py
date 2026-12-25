from __future__ import annotations

import hashlib
import re
import unicodedata
from collections.abc import Iterable
from pathlib import Path
from typing import Any, Literal

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from pandary.ai.invoke import InvocationMedia
from pandary.db.base import JsonObject, JsonValue
from pandary.processing.proposals import normalize_model_proposal, normalized_proposal_content

EVALUATION_SCHEMA = "pandary.generation-eval.v1"


class EvaluationMediaFixture(BaseModel):
    model_config = ConfigDict(extra="forbid")

    key: str = Field(min_length=1, max_length=160)
    file: str = Field(min_length=1, max_length=255)
    mime_type: str = Field(min_length=3, max_length=160)
    byte_size: int = Field(gt=0, le=50 * 1024 * 1024)
    sha256: str = Field(pattern=r"^[0-9a-f]{64}$")

    @field_validator("file")
    @classmethod
    def require_plain_filename(cls, value: str) -> str:
        if Path(value).name != value or "/" in value or "\\" in value:
            raise ValueError("Evaluation media must use a plain filename")
        return value


class ExpectedGroupCount(BaseModel):
    model_config = ConfigDict(extra="forbid")

    minimum: int = Field(ge=1, le=50)
    maximum: int = Field(ge=1, le=50)

    @model_validator(mode="after")
    def ordered_range(self) -> ExpectedGroupCount:
        if self.maximum < self.minimum:
            raise ValueError("maximum must be greater than or equal to minimum")
        return self


class ExpectedCatalogueGroup(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str = Field(min_length=1, max_length=160)
    match_any: list[str] = Field(min_length=1, max_length=20)
    quantity: int | None = Field(default=None, ge=1, le=1_000_000)


class GenerationExpectation(BaseModel):
    model_config = ConfigDict(extra="forbid")

    group_count: ExpectedGroupCount
    groups: list[ExpectedCatalogueGroup] = Field(default_factory=list, max_length=50)
    required_terms: list[str] = Field(default_factory=list, max_length=100)
    forbidden_terms: list[str] = Field(default_factory=list, max_length=100)
    field_terms: dict[str, list[str]] = Field(default_factory=dict)
    manual_review: list[str] = Field(default_factory=list, max_length=50)


class GenerationEvaluationCase(BaseModel):
    model_config = ConfigDict(extra="forbid")

    id: str = Field(pattern=r"^[a-z0-9][a-z0-9_-]{0,79}$")
    description: str = Field(min_length=1, max_length=2000)
    tasks: list[str] = Field(min_length=1, max_length=20)
    evidence_text: str = Field(default="", max_length=100_000)
    media: list[str] = Field(min_length=1, max_length=20)
    expected: GenerationExpectation


class GenerationEvaluationManifest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    schema_version: Literal["pandary.generation-eval.v1"]
    name: str = Field(min_length=1, max_length=320)
    description: str = Field(min_length=1, max_length=4000)
    prompt_revision: int = Field(ge=1)
    schema_revision: int = Field(ge=1)
    attribute_vocabulary: list[str] = Field(default_factory=list, max_length=100)
    node_kind_vocabulary: list[str] = Field(default_factory=list, max_length=100)
    media: list[EvaluationMediaFixture] = Field(min_length=1, max_length=500)
    cases: list[GenerationEvaluationCase] = Field(min_length=1, max_length=500)

    @model_validator(mode="after")
    def validate_references(self) -> GenerationEvaluationManifest:
        media_keys = [item.key for item in self.media]
        if len(set(media_keys)) != len(media_keys):
            raise ValueError("Evaluation media keys must be unique")
        case_ids = [item.id for item in self.cases]
        if len(set(case_ids)) != len(case_ids):
            raise ValueError("Evaluation case IDs must be unique")
        known_media = set(media_keys)
        for case in self.cases:
            missing = set(case.media) - known_media
            if missing:
                raise ValueError(f"Case {case.id} references unknown media: {sorted(missing)}")
        return self


class ExpectedGroupResult(BaseModel):
    model_config = ConfigDict(extra="forbid")

    label: str
    matched_group_index: int | None
    matched_term: str | None
    expected_quantity: int | None
    observed_quantity: int | None
    quantity_correct: bool | None


class GenerationCaseScore(BaseModel):
    model_config = ConfigDict(extra="forbid")

    passed: bool
    recognized_proposal: bool
    observed_group_count: int
    group_count_ok: bool
    expected_group_recall: float | None
    quantity_accuracy: float | None
    required_term_recall: float | None
    forbidden_term_absence: float | None
    field_term_recall: float | None
    expected_groups: list[ExpectedGroupResult]
    missing_required_terms: list[str]
    present_forbidden_terms: list[str]
    missing_field_terms: dict[str, list[str]]
    normalization_issues: list[str]
    failures: list[str]


def load_generation_manifest(path: Path) -> tuple[GenerationEvaluationManifest, str]:
    raw = path.read_bytes()
    return GenerationEvaluationManifest.model_validate_json(raw), hashlib.sha256(raw).hexdigest()


def load_case_media(
    *,
    media_root: Path,
    fixtures: Iterable[EvaluationMediaFixture],
    case: GenerationEvaluationCase,
) -> tuple[list[InvocationMedia], list[JsonObject]]:
    resolved_root = media_root.resolve()
    fixture_by_key = {fixture.key: fixture for fixture in fixtures}
    invocation_media: list[InvocationMedia] = []
    retained_manifest: list[JsonObject] = []
    for key in case.media:
        fixture = fixture_by_key[key]
        path = (resolved_root / fixture.file).resolve()
        if path.parent != resolved_root:
            raise ValueError(f"Media fixture {key} escaped the configured media root")
        content = path.read_bytes()
        if len(content) != fixture.byte_size:
            raise ValueError(f"Media fixture {key} has an unexpected byte size")
        digest = hashlib.sha256(content).hexdigest()
        if digest != fixture.sha256:
            raise ValueError(f"Media fixture {key} failed its SHA-256 check")
        invocation_media.append(InvocationMedia(mime_type=fixture.mime_type, content=content))
        retained_manifest.append(
            {
                "key": fixture.key,
                "mime_type": fixture.mime_type,
                "byte_size": fixture.byte_size,
                "sha256": fixture.sha256,
            }
        )
    return invocation_media, retained_manifest


def score_generation_content(
    content: dict[str, Any], expectation: GenerationExpectation
) -> GenerationCaseScore:
    proposal = normalize_model_proposal(content)
    groups: list[JsonObject]
    if proposal.item_groups:
        groups = [group.content for group in proposal.item_groups]
        canonical_content: JsonObject = {"items": groups}
    elif proposal.useful:
        groups = [normalized_proposal_content(proposal)]
        canonical_content = groups[0]
    else:
        groups = []
        canonical_content = {}

    observed_group_count = len(groups)
    group_count_ok = (
        expectation.group_count.minimum <= observed_group_count <= expectation.group_count.maximum
    )
    expected_group_results = _match_expected_groups(groups, expectation.groups)
    expected_group_recall = _ratio(
        sum(result.matched_group_index is not None for result in expected_group_results),
        len(expected_group_results),
    )
    quantity_results = [
        result.quantity_correct
        for result in expected_group_results
        if result.expected_quantity is not None
    ]
    quantity_accuracy = _ratio(
        sum(value is True for value in quantity_results), len(quantity_results)
    )

    all_text = _normalized_text(_flatten_text(content))
    missing_required_terms = [
        term for term in expectation.required_terms if not _contains_term(all_text, term)
    ]
    present_forbidden_terms = [
        term for term in expectation.forbidden_terms if _contains_term(all_text, term)
    ]
    required_term_recall = _ratio(
        len(expectation.required_terms) - len(missing_required_terms),
        len(expectation.required_terms),
    )
    forbidden_term_absence = _ratio(
        len(expectation.forbidden_terms) - len(present_forbidden_terms),
        len(expectation.forbidden_terms),
    )

    missing_field_terms: dict[str, list[str]] = {}
    field_expected_count = 0
    field_matched_count = 0
    for field_key, terms in expectation.field_terms.items():
        field_text = _normalized_text(_flatten_text(_values_for_key(canonical_content, field_key)))
        missing = [term for term in terms if not _contains_term(field_text, term)]
        if missing:
            missing_field_terms[field_key] = missing
        field_expected_count += len(terms)
        field_matched_count += len(terms) - len(missing)
    field_term_recall = _ratio(field_matched_count, field_expected_count)

    failures: list[str] = []
    if not proposal.useful:
        failures.append("The output contained no recognized catalogue proposal")
    if not group_count_ok:
        failures.append(
            "Observed group count "
            f"{observed_group_count} was outside "
            f"{expectation.group_count.minimum}..{expectation.group_count.maximum}"
        )
    if expected_group_recall is not None and expected_group_recall < 1:
        failures.append("One or more expected catalogue groups were not found")
    if quantity_accuracy is not None and quantity_accuracy < 1:
        failures.append("One or more expected quantities were incorrect or missing")
    if missing_required_terms:
        failures.append("Required evidence terms were missing")
    if present_forbidden_terms:
        failures.append("Forbidden hallucination terms were present")
    if missing_field_terms:
        failures.append("Required transcription or OCR terms were missing from their field")

    return GenerationCaseScore(
        passed=not failures,
        recognized_proposal=proposal.useful,
        observed_group_count=observed_group_count,
        group_count_ok=group_count_ok,
        expected_group_recall=expected_group_recall,
        quantity_accuracy=quantity_accuracy,
        required_term_recall=required_term_recall,
        forbidden_term_absence=forbidden_term_absence,
        field_term_recall=field_term_recall,
        expected_groups=expected_group_results,
        missing_required_terms=missing_required_terms,
        present_forbidden_terms=present_forbidden_terms,
        missing_field_terms=missing_field_terms,
        normalization_issues=list(proposal.issues),
        failures=failures,
    )


def _match_expected_groups(
    groups: list[JsonObject], expected_groups: list[ExpectedCatalogueGroup]
) -> list[ExpectedGroupResult]:
    group_text = [_normalized_text(_flatten_text(group)) for group in groups]
    available = set(range(len(groups)))
    results: list[ExpectedGroupResult] = []
    for expected in expected_groups:
        candidates: list[tuple[int, str]] = []
        for index in available:
            matching = [
                term for term in expected.match_any if _contains_term(group_text[index], term)
            ]
            if matching:
                candidates.append((index, max(matching, key=len)))
        selected = max(candidates, key=lambda value: len(value[1]), default=None)
        if selected is None:
            results.append(
                ExpectedGroupResult(
                    label=expected.label,
                    matched_group_index=None,
                    matched_term=None,
                    expected_quantity=expected.quantity,
                    observed_quantity=None,
                    quantity_correct=False if expected.quantity is not None else None,
                )
            )
            continue
        index, term = selected
        available.remove(index)
        observed_quantity = _group_quantity(groups[index]) or 1
        results.append(
            ExpectedGroupResult(
                label=expected.label,
                matched_group_index=index,
                matched_term=term,
                expected_quantity=expected.quantity,
                observed_quantity=observed_quantity,
                quantity_correct=(
                    observed_quantity == expected.quantity
                    if expected.quantity is not None
                    else None
                ),
            )
        )
    return results


def _group_quantity(group: JsonObject) -> int | None:
    direct = _unwrapped(group.get("quantity"))
    if isinstance(direct, int) and not isinstance(direct, bool):
        return direct
    attributes = group.get("attributes")
    if not isinstance(attributes, list):
        return None
    for raw in attributes:
        if not isinstance(raw, dict) or raw.get("key") != "quantity":
            continue
        value = _unwrapped(raw.get("value"))
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
    return None


def _unwrapped(value: object) -> object:
    if isinstance(value, dict) and "value" in value:
        return value["value"]
    return value


def _values_for_key(value: JsonValue | dict[str, Any], key: str) -> list[JsonValue]:
    found: list[JsonValue] = []
    if isinstance(value, dict):
        for child_key, child in value.items():
            if child_key == key:
                found.append(child)
            if isinstance(child, (dict, list)):
                found.extend(_values_for_key(child, key))
    elif isinstance(value, list):
        for child in value:
            if isinstance(child, (dict, list)):
                found.extend(_values_for_key(child, key))
    return found


def _flatten_text(value: object) -> str:
    chunks: list[str] = []
    if isinstance(value, str):
        chunks.append(value)
    elif isinstance(value, dict):
        for child in value.values():
            chunks.append(_flatten_text(child))
    elif isinstance(value, list):
        for child in value:
            chunks.append(_flatten_text(child))
    return " ".join(chunk for chunk in chunks if chunk)


def _normalized_text(value: str) -> str:
    decomposed = unicodedata.normalize("NFKD", value.casefold())
    without_marks = "".join(
        character for character in decomposed if not unicodedata.combining(character)
    )
    return re.sub(r"[^a-z0-9]+", " ", without_marks).strip()


def _contains_term(normalized_haystack: str, term: str) -> bool:
    normalized_term = _normalized_text(term)
    return bool(normalized_term) and normalized_term in normalized_haystack


def _ratio(numerator: int, denominator: int) -> float | None:
    return numerator / denominator if denominator else None


def automatic_quality_gate_passes(
    *, succeeded: int, automatic_passes: int, minimum_pass_rate: float
) -> bool:
    """Return whether a non-empty successful evaluation meets its declared gate."""

    if not 0 <= minimum_pass_rate <= 1:
        raise ValueError("minimum_pass_rate must be between 0 and 1")
    return succeeded > 0 and automatic_passes / succeeded >= minimum_pass_rate
