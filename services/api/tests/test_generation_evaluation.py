import hashlib
from pathlib import Path

import pytest

from pandary.evaluation.generation import (
    EvaluationMediaFixture,
    ExpectedCatalogueGroup,
    ExpectedGroupCount,
    GenerationEvaluationCase,
    GenerationExpectation,
    automatic_quality_gate_passes,
    load_case_media,
    load_generation_manifest,
    score_generation_content,
)


def _expectation(
    *,
    minimum: int = 1,
    maximum: int = 1,
    groups: list[ExpectedCatalogueGroup] | None = None,
    field_terms: dict[str, list[str]] | None = None,
) -> GenerationExpectation:
    return GenerationExpectation(
        group_count=ExpectedGroupCount(minimum=minimum, maximum=maximum),
        groups=groups or [],
        field_terms=field_terms or {},
    )


def test_committed_generation_manifest_is_valid_and_media_private() -> None:
    repository_root = Path(__file__).parents[3]
    manifest, digest = load_generation_manifest(
        repository_root / "evals" / "catalogue-multimodal-v1.json"
    )

    assert len(manifest.cases) == 11
    assert len(manifest.media) == 18
    assert len(digest) == 64
    assert all(Path(fixture.file).name == fixture.file for fixture in manifest.media)
    assert all(not hasattr(fixture, "source_path") for fixture in manifest.media)


def test_scores_distinct_groups_and_exact_quantities() -> None:
    score = score_generation_content(
        {
            "items": [
                {"title": "Three amber wine glasses", "quantity": 3},
                {"title": "Red adjustable wrench", "quantity": 1},
            ]
        },
        _expectation(
            minimum=2,
            maximum=2,
            groups=[
                ExpectedCatalogueGroup(
                    label="glasses", match_any=["wine glass", "goblet"], quantity=3
                ),
                ExpectedCatalogueGroup(label="wrench", match_any=["adjustable wrench"], quantity=1),
            ],
        ),
    )

    assert score.passed
    assert score.expected_group_recall == 1
    assert score.quantity_accuracy == 1


def test_implicit_single_quantity_and_visible_text_alias_are_scored() -> None:
    score = score_generation_content(
        {"title": "Historic postcard", "visible_text": ["Breslau-Gräbschen", "Hochwaldstraße"]},
        _expectation(
            groups=[ExpectedCatalogueGroup(label="postcard", match_any=["postcard"], quantity=1)],
            field_terms={"ocr_text": ["Breslau Grabschen", "Hochwaldstrasse"]},
        ),
    )

    assert score.passed
    assert score.expected_groups[0].observed_quantity == 1
    assert score.field_term_recall == 1


def test_media_loader_verifies_size_and_hash(tmp_path: Path) -> None:
    content = b"private fixture bytes"
    path = tmp_path / "fixture.jpg"
    path.write_bytes(content)
    fixture = EvaluationMediaFixture(
        key="fixture",
        file=path.name,
        mime_type="image/jpeg",
        byte_size=len(content),
        sha256=hashlib.sha256(content).hexdigest(),
    )
    case = GenerationEvaluationCase(
        id="fixture_case",
        description="Fixture",
        tasks=["visual_identification"],
        media=["fixture"],
        expected=_expectation(),
    )

    media, manifest = load_case_media(media_root=tmp_path, fixtures=[fixture], case=case)
    assert media[0].content == content
    assert manifest[0]["sha256"] == fixture.sha256

    path.write_bytes(b"changed")
    with pytest.raises(ValueError, match="byte size"):
        load_case_media(media_root=tmp_path, fixtures=[fixture], case=case)


def test_automatic_quality_gate_requires_results_and_declared_pass_rate() -> None:
    assert automatic_quality_gate_passes(succeeded=10, automatic_passes=9, minimum_pass_rate=0.9)
    assert not automatic_quality_gate_passes(
        succeeded=10, automatic_passes=9, minimum_pass_rate=0.91
    )
    assert not automatic_quality_gate_passes(succeeded=0, automatic_passes=0, minimum_pass_rate=0)
    with pytest.raises(ValueError, match="between 0 and 1"):
        automatic_quality_gate_passes(succeeded=1, automatic_passes=1, minimum_pass_rate=1.1)
