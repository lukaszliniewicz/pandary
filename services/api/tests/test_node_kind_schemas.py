import pytest
from pydantic import ValidationError

from pandary.api.nodes import NodeKindCreate, NodeKindPatch


def test_node_kind_create_accepts_only_a_canonical_key_and_bounded_semantic_surface() -> None:
    created = NodeKindCreate(
        stable_key="field-kit_2",
        display_name="  Field kit  ",
        icon="package",
        is_structural=True,
        suggests_children=True,
    )

    assert created.stable_key == "field-kit_2"
    assert created.display_name == "Field kit"
    assert created.model_dump() == {
        "stable_key": "field-kit_2",
        "display_name": "Field kit",
        "icon": "package",
        "suggests_children": True,
        "label_by_default": False,
        "usually_portable": False,
        "is_structural": True,
    }

    with pytest.raises(ValidationError, match="String should match pattern"):
        NodeKindCreate(stable_key="Field kit", display_name="Field kit")
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        NodeKindCreate(
            stable_key="field-kit",
            display_name="Field kit",
            settings={"unsafe": "extension"},
        )


def test_node_kind_patch_forbids_key_mutation_and_requires_an_editable_field() -> None:
    with pytest.raises(ValidationError, match="At least one editable"):
        NodeKindPatch(expected_version=1)
    with pytest.raises(ValidationError, match="Extra inputs are not permitted"):
        NodeKindPatch(expected_version=1, stable_key="renamed")

    patched = NodeKindPatch(expected_version=3, icon=None, usually_portable=True)
    assert patched.model_fields_set == {"expected_version", "icon", "usually_portable"}
