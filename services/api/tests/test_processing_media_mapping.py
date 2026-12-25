import uuid

import pytest

from pandary.processing.engine import _decomposition_items_with_media
from pandary.processing.proposals import (
    ItemGroupProposal,
    NormalizedProposal,
    normalize_model_proposal,
)


def test_decomposition_media_indices_resolve_only_available_images() -> None:
    proposal = normalize_model_proposal(
        {
            "items": [
                {"title": "Notebook", "media_indices": [1, 2, 9]},
                {"title": "Mug", "media_indices": [3]},
            ]
        }
    )
    manifest: list[dict[str, object]] = [
        {"media_asset_id": "image-one", "mime_type": "image/jpeg"},
        {"media_asset_id": "spoken-note", "mime_type": "audio/mp4"},
        {"media_asset_id": "image-three", "mime_type": "image/png"},
    ]

    items, issues = _decomposition_items_with_media(proposal, manifest)

    assert len(items) == 1
    assert items[0]["title"] == "Mug"
    assert items[0]["media_asset_ids"] == ["image-three"]
    assert any("attachment 2 was not an image" in issue for issue in issues)
    assert any("missing attachment 9" in issue for issue in issues)


def test_valid_multi_image_decomposition_preserves_each_image_assignment() -> None:
    proposal = normalize_model_proposal(
        {
            "items": [
                {"title": "Notebook", "media_indices": [1, 2]},
                {"title": "Mug", "media_indices": [3]},
            ]
        },
        media_manifest=[
            {"media_asset_id": "image-one", "mime_type": "image/jpeg"},
            {"media_asset_id": "image-two", "mime_type": "image/jpeg"},
            {"media_asset_id": "image-three", "mime_type": "image/png"},
        ],
    )

    items, issues = _decomposition_items_with_media(
        proposal,
        [
            {"media_asset_id": "image-one", "mime_type": "image/jpeg"},
            {"media_asset_id": "image-two", "mime_type": "image/jpeg"},
            {"media_asset_id": "image-three", "mime_type": "image/png"},
        ],
    )

    assert issues == []
    assert items[0]["media_asset_ids"] == ["image-one", "image-two"]
    assert items[1]["media_asset_ids"] == ["image-three"]


def test_decomposition_crop_resolves_to_canonical_exact_image_evidence() -> None:
    source_media_id = uuid.uuid7()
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
        }
    )

    items, issues = _decomposition_items_with_media(
        proposal,
        [{"media_asset_id": str(source_media_id), "mime_type": "image/jpeg"}],
    )

    assert issues == []
    assert items[0]["media_asset_ids"] == [str(source_media_id)]
    assert items[0]["crop"] == {
        "source_media_id": str(source_media_id),
        "rect": {"x": "0.5", "y": "0", "width": "0.5", "height": "1"},
        "coordinate_space": "normalized_orientation_v1",
    }
    assert "media_index" not in items[0]["crop"]


@pytest.mark.parametrize(
    ("proposal", "manifest", "expected_issue"),
    [
        (
            normalize_model_proposal(
                {
                    "items": [
                        {
                            "title": "Audio crop",
                            "media_indices": [1],
                            "crop": {
                                "media_index": 1,
                                "rect": {"x": 0, "y": 0, "width": 1, "height": 1},
                                "coordinate_space": "normalized_orientation_v1",
                            },
                        },
                        {"title": "Second item", "media_indices": [2]},
                    ]
                }
            ),
            [
                {"media_asset_id": str(uuid.uuid7()), "mime_type": "audio/ogg"},
                {"media_asset_id": str(uuid.uuid7()), "mime_type": "image/jpeg"},
            ],
            "referenced a non-image attachment",
        ),
        (
            normalize_model_proposal(
                {
                    "items": [
                        {
                            "title": "Missing crop",
                            "media_indices": [2],
                            "crop": {
                                "media_index": 2,
                                "rect": {"x": 0, "y": 0, "width": 1, "height": 1},
                                "coordinate_space": "normalized_orientation_v1",
                            },
                        },
                        {"title": "Second item", "media_indices": [1]},
                    ]
                }
            ),
            [{"media_asset_id": str(uuid.uuid7()), "mime_type": "image/jpeg"}],
            "referenced a missing attachment",
        ),
        (
            NormalizedProposal(
                item_groups=[
                    ItemGroupProposal(
                        content={
                            "title": "Forged mismatch",
                            "media_indices": [1],
                            "crop": {
                                "media_index": 2,
                                "rect": {"x": "0", "y": "0", "width": "1", "height": "1"},
                                "coordinate_space": "normalized_orientation_v1",
                            },
                        }
                    ),
                    ItemGroupProposal(content={"title": "Second item", "media_indices": [2]}),
                ]
            ),
            [
                {"media_asset_id": str(uuid.uuid7()), "mime_type": "image/jpeg"},
                {"media_asset_id": str(uuid.uuid7()), "mime_type": "image/jpeg"},
            ],
            "media was not assigned to that item",
        ),
        (
            normalize_model_proposal(
                {
                    "items": [
                        {
                            "title": "Untrusted identifier",
                            "media_indices": [1],
                            "crop": {
                                "media_index": 1,
                                "rect": {"x": 0, "y": 0, "width": 1, "height": 1},
                                "coordinate_space": "normalized_orientation_v1",
                            },
                        },
                        {"title": "Second item", "media_indices": [1]},
                    ]
                }
            ),
            [{"media_asset_id": "not-a-uuid", "mime_type": "image/jpeg"}],
            "crop was invalid and omitted",
        ),
    ],
)
def test_decomposition_crop_omits_unsafe_media_references(
    proposal: NormalizedProposal,
    manifest: list[dict[str, object]],
    expected_issue: str,
) -> None:
    items, issues = _decomposition_items_with_media(proposal, manifest)

    assert "crop" not in items[0]
    assert items[0]["title"]
    assert any(expected_issue in issue for issue in issues)
