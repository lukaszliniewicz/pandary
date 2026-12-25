import pytest

from pandary.ai.capabilities import (
    InvalidCapability,
    merge_requirements,
    requirement_failures,
    validate_capability,
)


def test_capability_requirements_support_fused_task_contracts() -> None:
    requirements = merge_requirements(
        [
            {"all_of": {"input.image": True, "output.structured": True}},
            {"all_of": {"input.text": True, "output.structured": True}},
        ]
    )

    assert (
        requirement_failures(
            {"input.image": True, "input.text": True, "output.structured": True}, requirements
        )
        == []
    )
    assert requirement_failures(
        {"input.image": False, "input.text": True, "output.structured": True}, requirements
    ) == ["Requires input.image=True"]


def test_capability_values_are_typed() -> None:
    validate_capability("reasoning.levels", ["low", "high"])
    with pytest.raises(InvalidCapability):
        validate_capability("input.audio", "yes")
