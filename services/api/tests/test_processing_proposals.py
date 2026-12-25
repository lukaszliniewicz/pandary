import uuid
from decimal import Decimal
from unittest.mock import AsyncMock, MagicMock

import pytest

from pandary.api.lineage import (
    _canonical_tag_names as lineage_canonical_tag_names,
)
from pandary.api.lineage import (
    _canonical_taxonomy_proposals as lineage_canonical_taxonomy_proposals,
)
from pandary.db.models import (
    Node,
    NodeDecompositionProposal,
    NodeKind,
    ProcessingRun,
    StageRun,
)
from pandary.processing.engine import (
    _apply_decomposition,
    _existing_container_limits,
)
from pandary.processing.engine import (
    _canonical_tag_names as engine_canonical_tag_names,
)
from pandary.processing.engine import (
    _canonical_taxonomy_proposals as engine_canonical_taxonomy_proposals,
)
from pandary.processing.proposals import (
    ItemGroupProposal,
    NormalizedProposal,
    normalize_model_proposal,
    proposal_output_fields,
)


def test_normalizes_fused_inventory_proposal_and_preserves_uncertainty() -> None:
    proposal = normalize_model_proposal(
        {
            "title": {"value": " Adjustable wrench ", "confidence": 0.91},
            "visible_text": ["DROP", "FORGED"],
            "attributes": {
                "Colour": "red",
                "material": {"kind": "steel", "finish": "painted"},
            },
            "taxonomy_paths": [{"path": ["Tools", "Hand tools", "Wrenches"], "confidence": "0.8"}],
            "tags": ["Garage", "garage", {"name": "repair"}],
        }
    )

    assert proposal.useful
    assert proposal.fields["title"].value == "Adjustable wrench"
    assert proposal.fields["title"].confidence == Decimal("0.9100")
    assert proposal.fields["ocr_text"].value == "DROP\nFORGED"
    assert [attribute.key for attribute in proposal.attributes] == ["colour", "material"]
    assert proposal.taxonomy[0].path == ("Tools", "Hand tools", "Wrenches")
    assert proposal.tags == ["Garage", "repair"]


@pytest.mark.parametrize("confidence", ["nan", "NaN", "inf", "-Infinity", float("nan")])
def test_non_finite_confidence_is_an_issue_not_a_crash(confidence: object) -> None:
    proposal = normalize_model_proposal(
        {"title": {"value": "Adjustable wrench", "confidence": confidence}}
    )

    assert proposal.fields["title"].value == "Adjustable wrench"
    assert proposal.fields["title"].confidence is None
    assert any("confidence must be a number from 0 to 1" in issue for issue in proposal.issues)


def test_malformed_parts_do_not_discard_valid_partial_output() -> None:
    proposal = normalize_model_proposal(
        {
            "title": "Wrench",
            "attributes": [{"key": "colour"}, "bad"],
            "taxonomy": 42,
            "tags": "garage",
        }
    )

    assert proposal.useful
    assert proposal.fields["title"].value == "Wrench"
    assert len(proposal.issues) == 4


def test_nested_attribute_value_envelope_is_recovered_conservatively() -> None:
    proposal = normalize_model_proposal(
        {
            "title": "Oven",
            "attributes": [
                {
                    "key": "material",
                    "value": {"value": "stainless steel", "confidence": 0.9},
                    "unit": "finish",
                },
                {
                    "key": "dimensions",
                    "value": {"width": 60, "height": 60},
                },
            ],
        }
    )

    assert proposal.attributes[0].value == "stainless steel"
    assert proposal.attributes[0].confidence == Decimal("0.9000")
    assert proposal.attributes[0].unit == "finish"
    assert proposal.attributes[1].value == {"width": 60, "height": 60}
    assert any("nested envelope was normalized" in issue for issue in proposal.issues)


def test_visible_text_envelope_is_a_tolerant_ocr_alias() -> None:
    proposal = normalize_model_proposal(
        {"title": "Book", "visible_text": {"value": "Lied 49, 224", "confidence": 0.9}}
    )

    assert proposal.fields["ocr_text"].value == "Lied 49, 224"
    assert proposal.fields["ocr_text"].confidence == Decimal("0.9000")


def test_visual_only_run_cannot_persist_a_transcription_guess() -> None:
    allowed_fields = proposal_output_fields(
        task_keys=["visual_identification", "transcription"],
        media_manifest=[{"mime_type": "image/jpeg"}],
        allow_items=True,
    )

    proposal = normalize_model_proposal(
        {"title": "Camera", "transcription": "This is a camera"},
        allowed_output_fields=allowed_fields,
    )

    assert "transcription" not in proposal.fields
    assert any("transcription was not allowed" in issue for issue in proposal.issues)


def test_generic_visual_classification_can_propose_visible_ocr() -> None:
    allowed_fields = proposal_output_fields(
        task_keys=["visual_identification"],
        media_manifest=[{"mime_type": "image/jpeg"}],
        allow_items=True,
    )

    proposal = normalize_model_proposal(
        {"title": "Camera", "ocr_text": "MODEL 42"},
        allowed_output_fields=allowed_fields,
    )

    assert proposal.fields["ocr_text"].value == "MODEL 42"


def test_ocr_still_requires_image_evidence() -> None:
    allowed_fields = proposal_output_fields(
        task_keys=["visual_identification", "ocr"],
        media_manifest=[{"mime_type": "audio/ogg"}],
        allow_items=True,
    )

    proposal = normalize_model_proposal(
        {"title": "Voice note", "ocr_text": "MODEL 42", "visible_text": ["guess"]},
        allowed_output_fields=allowed_fields,
    )

    assert "ocr_text" not in proposal.fields
    assert any("ocr_text was not allowed" in issue for issue in proposal.issues)
    assert any("visible_text was not allowed" in issue for issue in proposal.issues)


def test_audio_only_stage_cannot_emit_decomposition_items() -> None:
    media_manifest = [{"mime_type": "audio/ogg"}]
    allowed_fields = proposal_output_fields(
        task_keys=["visual_identification"],
        media_manifest=media_manifest,
        allow_items=True,
    )

    proposal = normalize_model_proposal(
        {
            "title": "Voice note",
            "items": [
                {"title": "First item", "media_indices": [1]},
                {"title": "Second item", "media_indices": [1]},
            ],
        },
        allowed_output_fields=allowed_fields,
        media_manifest=media_manifest,
    )

    assert "items" not in allowed_fields
    assert proposal.item_groups == []
    assert proposal.fields["title"].value == "Voice note"
    assert any("items was not allowed" in issue for issue in proposal.issues)


def test_unexpected_model_fields_do_not_enter_catalogue_proposals() -> None:
    allowed_fields = proposal_output_fields(
        task_keys=["visual_identification"],
        media_manifest=[{"mime_type": "image/jpeg"}],
        allow_items=True,
    )

    proposal = normalize_model_proposal(
        {"hallucinated_label": "Unclassified photo"},
        allowed_output_fields=allowed_fields,
    )

    assert proposal.fields == {}
    assert proposal.attributes == []
    assert any(
        issue == "hallucinated_label was unexpected and ignored" for issue in proposal.issues
    )


def test_selected_modalities_preserve_valid_ocr_and_audio_transcription() -> None:
    image_fields = proposal_output_fields(
        task_keys=["visual_identification"],
        media_manifest=[{"mime_type": "image/jpeg"}],
        allow_items=True,
    )
    audio_fields = proposal_output_fields(
        task_keys=["transcription"],
        media_manifest=[{"mime_type": "audio/ogg"}],
        allow_items=True,
    )

    image_proposal = normalize_model_proposal(
        {"title": "Camera", "ocr_text": "MODEL 42"},
        allowed_output_fields=image_fields,
    )
    audio_proposal = normalize_model_proposal(
        {"title": "Voice note", "transcription": "Keep this"},
        allowed_output_fields=audio_fields,
    )

    assert image_proposal.fields["ocr_text"].value == "MODEL 42"
    assert audio_proposal.fields["transcription"].value == "Keep this"


def test_distinct_item_groups_are_sanitized_without_counting_photos() -> None:
    proposal = normalize_model_proposal(
        {
            "items": [
                {
                    "title": {"value": "Vintage drinking glasses", "confidence": 0.92},
                    "quantity": {"value": 3, "confidence": 0.99},
                    "attributes": [{"key": "colour", "value": "amber"}],
                    "tags": ["glassware"],
                    "media_indices": [1, 1, 3],
                    "confidence": 0.9,
                },
                {
                    "title": "Adjustable wrench",
                    "quantity": 1,
                    "taxonomy_paths": [["Tools", "Hand tools", "Wrenches"]],
                    "confidence": 0.95,
                    "media_indices": [2],
                },
            ]
        },
        media_manifest=[
            {"mime_type": "image/jpeg"},
            {"mime_type": "image/jpeg"},
            {"mime_type": "image/png"},
        ],
    )

    assert proposal.useful
    assert len(proposal.item_groups) == 2
    first = proposal.item_groups[0]
    assert first.confidence == Decimal("0.9000")
    assert first.content["title"] == {"value": "Vintage drinking glasses", "confidence": 0.92}
    assert first.content["attributes"] == [
        {"key": "colour", "value": "amber"},
        {"key": "quantity", "value": 3, "confidence": 0.99},
    ]
    assert first.content["media_indices"] == [1, 3]
    assert proposal.fields == {}


def test_invalid_media_assignment_rejects_the_affected_item_group() -> None:
    proposal = normalize_model_proposal(
        {
            "items": [
                {"title": "Missing attachment", "media_indices": [2]},
                {"title": "Valid item", "media_indices": [1]},
            ]
        },
        media_manifest=[{"mime_type": "image/jpeg"}],
    )

    assert proposal.item_groups == []
    assert proposal.fields["title"].value == "Valid item"
    assert any("rejected because its media assignment" in issue for issue in proposal.issues)


def test_missing_media_assignment_rejects_the_affected_item_group() -> None:
    proposal = normalize_model_proposal(
        {
            "items": [
                {"title": "Missing attachment"},
                {"title": "Valid item", "media_indices": [1]},
            ]
        },
        media_manifest=[{"mime_type": "image/jpeg"}],
    )

    assert proposal.item_groups == []
    assert proposal.fields["title"].value == "Valid item"
    assert any("must contain at least one image" in issue for issue in proposal.issues)


def test_duplicate_decomposition_groups_are_rejected_conservatively() -> None:
    proposal = normalize_model_proposal(
        {
            "items": [
                {"title": "  Red mug  ", "kind_key": "vessel", "media_indices": [1]},
                {"title": "red   mug", "kind_key": "VESSEL", "media_indices": [1]},
                {"title": "Blue mug", "kind_key": "vessel", "media_indices": [2]},
            ]
        },
        media_manifest=[{"mime_type": "image/jpeg"}, {"mime_type": "image/jpeg"}],
    )

    assert [group.content["title"] for group in proposal.item_groups] == ["Red mug", "Blue mug"]
    assert any("duplicate decomposition group" in issue for issue in proposal.issues)


def test_valid_model_item_crop_keeps_only_canonical_attachment_coordinates() -> None:
    proposal = normalize_model_proposal(
        {
            "items": [
                {
                    "title": "Left object",
                    "media_indices": [1],
                    "crop": {
                        "media_index": 1,
                        "rect": {"x": 0.5, "y": 0, "width": 0.5, "height": 1},
                        "coordinate_space": "normalized_orientation_v1",
                    },
                },
                {"title": "Right object", "media_indices": [1]},
            ]
        },
        media_manifest=[{"mime_type": "image/jpeg"}],
    )

    assert proposal.item_groups[0].content["crop"] == {
        "media_index": 1,
        "rect": {"x": "0.5", "y": "0", "width": "0.5", "height": "1"},
        "coordinate_space": "normalized_orientation_v1",
    }


@pytest.mark.parametrize(
    "crop",
    [
        None,
        [],
        {"media_index": 1, "rect": {}, "coordinate_space": "normalized_orientation_v1"},
        {
            "media_index": 1,
            "rect": {"x": 0, "y": 0, "width": 1, "height": 1},
            "coordinate_space": "normalized_orientation_v1",
            "extra": "nope",
        },
        {
            "media_index": True,
            "rect": {"x": 0, "y": 0, "width": 1, "height": 1},
            "coordinate_space": "normalized_orientation_v1",
        },
        {
            "media_index": 0,
            "rect": {"x": 0, "y": 0, "width": 1, "height": 1},
            "coordinate_space": "normalized_orientation_v1",
        },
        {
            "media_index": 21,
            "rect": {"x": 0, "y": 0, "width": 1, "height": 1},
            "coordinate_space": "normalized_orientation_v1",
        },
        {
            "media_index": "1",
            "rect": {"x": 0, "y": 0, "width": 1, "height": 1},
            "coordinate_space": "normalized_orientation_v1",
        },
        {
            "media_index": 1,
            "rect": {"x": True, "y": 0, "width": 1, "height": 1},
            "coordinate_space": "normalized_orientation_v1",
        },
        {
            "media_index": 1,
            "rect": {"x": "0.5", "y": 0, "width": 1, "height": 1},
            "coordinate_space": "normalized_orientation_v1",
        },
        {
            "media_index": 1,
            "rect": {"x": float("nan"), "y": 0, "width": 1, "height": 1},
            "coordinate_space": "normalized_orientation_v1",
        },
        {
            "media_index": 1,
            "rect": {"x": float("inf"), "y": 0, "width": 1, "height": 1},
            "coordinate_space": "normalized_orientation_v1",
        },
        {
            "media_index": 1,
            "rect": {"x": -0.1, "y": 0, "width": 1, "height": 1},
            "coordinate_space": "normalized_orientation_v1",
        },
        {
            "media_index": 1,
            "rect": {"x": 0, "y": 0, "width": 0, "height": 1},
            "coordinate_space": "normalized_orientation_v1",
        },
        {
            "media_index": 1,
            "rect": {"x": 0, "y": 0, "width": 1.1, "height": 1},
            "coordinate_space": "normalized_orientation_v1",
        },
        {
            "media_index": 1,
            "rect": {"x": 0.5, "y": 0, "width": 0.6, "height": 1},
            "coordinate_space": "normalized_orientation_v1",
        },
        {
            "media_index": 1,
            "rect": {"x": 0, "y": 0.5, "width": 1, "height": 0.6},
            "coordinate_space": "normalized_orientation_v1",
        },
        {
            "media_index": 1,
            "rect": {"x": 0, "y": 0, "width": 1, "height": 1},
            "coordinate_space": "raw_sensor_v1",
        },
    ],
)
def test_invalid_model_item_crop_rejects_the_affected_item_group(crop: object) -> None:
    proposal = normalize_model_proposal(
        {
            "items": [
                {"title": "First item", "media_indices": [1], "crop": crop},
                {"title": "Second item"},
            ]
        }
    )

    assert proposal.item_groups == []
    assert proposal.fields["title"].value == "Second item"
    assert any("crop" in issue for issue in proposal.issues)


def test_model_item_crop_requires_its_attachment_in_the_item_group() -> None:
    proposal = normalize_model_proposal(
        {
            "items": [
                {
                    "title": "First item",
                    "media_indices": [2],
                    "crop": {
                        "media_index": 1,
                        "rect": {"x": 0, "y": 0, "width": 1, "height": 1},
                        "coordinate_space": "normalized_orientation_v1",
                    },
                },
                {"title": "Second item"},
            ]
        }
    )

    assert proposal.item_groups == []
    assert proposal.fields["title"].value == "Second item"
    assert any("must also appear in media_indices" in issue for issue in proposal.issues)


def test_one_item_group_folds_into_one_record_with_quantity() -> None:
    proposal = normalize_model_proposal(
        {
            "items": [
                {
                    "title": "Three identical glasses",
                    "quantity": 3,
                }
            ]
        }
    )

    assert proposal.item_groups == []
    assert proposal.fields["title"].value == "Three identical glasses"
    quantity = next(value for value in proposal.attributes if value.key == "quantity")
    assert quantity.value == 3
    assert any("folded into the current record" in issue for issue in proposal.issues)


def test_disabled_decomposition_discards_item_groups_but_keeps_ordinary_fields() -> None:
    proposal = normalize_model_proposal(
        {
            "title": "Workshop drawer",
            "tags": ["workshop"],
            "items": [
                {
                    "title": "Adjustable wrench",
                    "media_indices": [1],
                    "crop": {
                        "media_index": 1,
                        "rect": {"x": 0, "y": 0, "width": 1, "height": 1},
                        "coordinate_space": "normalized_orientation_v1",
                    },
                },
                {"title": "Vernier caliper"},
            ],
        },
        allow_items=False,
    )

    assert proposal.useful
    assert proposal.fields["title"].value == "Workshop drawer"
    assert proposal.tags == ["workshop"]
    assert proposal.item_groups == []
    assert proposal.issues == [
        "Multi-item decomposition was ignored because the pinned profile disables it"
    ]


def test_existing_places_and_containers_keep_their_name_and_are_never_split() -> None:
    room = NodeKind(stable_key="room", is_structural=True, suggests_children=False)
    box = NodeKind(stable_key="box", is_structural=False, suggests_children=True)
    item = NodeKind(stable_key="item", is_structural=False, suggests_children=False)

    def node(state: str, name: str | None, *, holds_items: bool = False) -> Node:
        return Node(record_state=state, provisional_name=name, holds_items=holds_items)

    # (never_split, keeps_name)
    assert _existing_container_limits(node("ready", "Office"), room) == (True, True)
    assert _existing_container_limits(node("needs_review", "Pets"), box) == (True, True)
    assert _existing_container_limits(node("ready", "Bag", holds_items=True), item) == (
        True,
        True,
    )
    # An unnamed promoted bag may still receive a suggested name.
    assert _existing_container_limits(node("ready", "  ", holds_items=True), item) == (
        True,
        False,
    )
    # A box still being captured, or an ordinary item, is processed as before.
    assert _existing_container_limits(node("captured", "Photo capture"), box) == (False, False)
    assert _existing_container_limits(node("ready", "Kettle"), item) == (False, False)
    assert _existing_container_limits(node("ready", "Office"), None) == (False, False)


@pytest.mark.asyncio
async def test_decomposition_persistence_is_policy_gated_without_lineage_side_effects() -> None:
    proposal = normalize_model_proposal(
        {
            "items": [
                {"title": "Adjustable wrench", "media_indices": [1]},
                {"title": "Vernier caliper", "media_indices": [2]},
            ]
        }
    )
    run = ProcessingRun(workspace_id=uuid.uuid7(), observation_id=uuid.uuid7())
    node = Node(id=uuid.uuid7(), workspace_id=run.workspace_id)
    stage_run = StageRun(id=uuid.uuid7(), workspace_id=run.workspace_id)
    session = MagicMock()
    session.scalar = AsyncMock()
    session.flush = AsyncMock()

    blocked = await _apply_decomposition(
        session,
        run=run,
        node=node,
        stage_run=stage_run,
        proposal=proposal,
        media_manifest=[
            {"media_asset_id": "image-one", "mime_type": "image/jpeg"},
            {"media_asset_id": "image-two", "mime_type": "image/jpeg"},
        ],
        issues=[],
        allow_decomposition=False,
    )

    assert blocked == 0
    session.scalar.assert_not_awaited()
    session.add.assert_not_called()

    session.scalar.return_value = None
    stored = await _apply_decomposition(
        session,
        run=run,
        node=node,
        stage_run=stage_run,
        proposal=proposal,
        media_manifest=[
            {"media_asset_id": "image-one", "mime_type": "image/jpeg"},
            {"media_asset_id": "image-two", "mime_type": "image/jpeg"},
        ],
        issues=[],
        allow_decomposition=True,
    )

    assert stored == 1
    proposal_record = session.add.call_args.args[0]
    assert isinstance(proposal_record, NodeDecompositionProposal)
    assert proposal_record.review_state == "proposed"
    assert proposal_record.source_kind == "model"


@pytest.mark.asyncio
async def test_no_image_decomposition_is_not_persisted_even_if_forged() -> None:
    proposal = NormalizedProposal(
        item_groups=[
            ItemGroupProposal(content={"title": "Adjustable wrench"}),
            ItemGroupProposal(content={"title": "Vernier caliper"}),
        ]
    )
    run = ProcessingRun(workspace_id=uuid.uuid7(), observation_id=uuid.uuid7())
    node = Node(id=uuid.uuid7(), workspace_id=run.workspace_id)
    stage_run = StageRun(id=uuid.uuid7(), workspace_id=run.workspace_id)
    session = MagicMock()
    session.scalar = AsyncMock()
    session.flush = AsyncMock()
    issues: list[str] = []

    stored = await _apply_decomposition(
        session,
        run=run,
        node=node,
        stage_run=stage_run,
        proposal=proposal,
        media_manifest=[],
        issues=issues,
        allow_decomposition=True,
    )

    assert stored == 0
    session.scalar.assert_not_awaited()
    session.add.assert_not_called()
    assert any("fewer than two valid groups" in issue for issue in issues)


@pytest.mark.asyncio
async def test_invalid_decomposition_group_is_not_persisted_as_a_partial_proposal() -> None:
    proposal = normalize_model_proposal(
        {
            "items": [
                {"title": "Missing image", "media_indices": [2]},
                {"title": "Only valid remainder"},
            ]
        },
    )
    run = ProcessingRun(workspace_id=uuid.uuid7(), observation_id=uuid.uuid7())
    node = Node(id=uuid.uuid7(), workspace_id=run.workspace_id)
    stage_run = StageRun(id=uuid.uuid7(), workspace_id=run.workspace_id)
    session = MagicMock()
    session.scalar = AsyncMock()
    session.flush = AsyncMock()
    issues: list[str] = []

    stored = await _apply_decomposition(
        session,
        run=run,
        node=node,
        stage_run=stage_run,
        proposal=proposal,
        media_manifest=[{"media_asset_id": "image-one", "mime_type": "image/jpeg"}],
        issues=issues,
        allow_decomposition=True,
    )

    assert stored == 0
    session.scalar.assert_not_awaited()
    session.add.assert_not_called()
    assert any("fewer than two valid groups" in issue for issue in issues)


def test_taxonomy_and_tag_lock_order_is_independent_of_model_output_order() -> None:
    first = normalize_model_proposal(
        {
            "taxonomy_paths": [["Zoology", "Birds"], ["Appliances", "Printers"]],
            "tags": ["Zebra", "alpha"],
        }
    )
    inverted = normalize_model_proposal(
        {
            "taxonomy_paths": [["Appliances", "Printers"], ["Zoology", "Birds"]],
            "tags": ["alpha", "Zebra"],
        }
    )

    expected_paths = [("Appliances", "Printers"), ("Zoology", "Birds")]
    expected_tags = ["alpha", "Zebra"]
    for canonical_taxonomy, canonical_tags in (
        (engine_canonical_taxonomy_proposals, engine_canonical_tag_names),
        (lineage_canonical_taxonomy_proposals, lineage_canonical_tag_names),
    ):
        assert [proposal.path for proposal in canonical_taxonomy(first)] == expected_paths
        assert [proposal.path for proposal in canonical_taxonomy(inverted)] == expected_paths
        assert canonical_tags(first) == expected_tags
        assert canonical_tags(inverted) == expected_tags
