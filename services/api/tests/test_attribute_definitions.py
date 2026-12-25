from __future__ import annotations

import uuid
from decimal import Decimal

import pytest
from fastapi import HTTPException
from jsonschema import Draft202012Validator
from pydantic import ValidationError

from pandary.api.metadata import (
    AttributeClear,
    AttributeDefinitionCreate,
    AttributeDefinitionRevisionCreate,
    AttributeSet,
    VersionedNodeAction,
    _metadata_operation_id,
)
from pandary.main import create_app


def test_custom_definition_schema_is_bounded_and_normalized() -> None:
    definition = AttributeDefinitionCreate(
        stable_key="battery_chemistry",
        display_name="  Battery chemistry  ",
        value_type="enum",
        value_schema={"enum": ["Li-ion", "NiMH"]},
        applicable_kind_keys=[" Item ", "book"],
    )

    assert definition.display_name == "Battery chemistry"
    assert definition.applicable_kind_keys == ["item", "book"]
    assert definition.value_schema == {"enum": ["Li-ion", "NiMH"]}

    with pytest.raises(ValidationError):
        AttributeDefinitionCreate(
            stable_key="bad_enum",
            display_name="Bad enum",
            value_type="enum",
            value_schema={"enum": []},
            applicable_kind_keys=["item"],
        )
    with pytest.raises(ValidationError):
        AttributeDefinitionCreate(
            stable_key="bad_number",
            display_name="Bad number",
            value_type="number",
            value_schema={"minimum": 10, "maximum": 1},
            applicable_kind_keys=["item"],
        )
    with pytest.raises(ValidationError):
        AttributeDefinitionCreate(
            stable_key="raw_json",
            display_name="Raw JSON",
            value_type="text",
            value_schema={"arbitrary": True},
            applicable_kind_keys=["item"],
        )


def test_successor_requires_an_explicit_revision_change() -> None:
    with pytest.raises(ValidationError):
        AttributeDefinitionRevisionCreate(expected_revision=1)

    revision = AttributeDefinitionRevisionCreate(
        expected_revision=1,
        display_name="Battery chemistry and composition",
    )
    assert revision.expected_revision == 1


@pytest.mark.parametrize(
    "field",
    [
        "display_name",
        "value_schema",
        "facetable",
        "searchable",
        "display_priority",
        "search_weight",
        "applicable_kind_keys",
    ],
)
def test_successor_rejects_each_null_only_change(field: str) -> None:
    with pytest.raises(ValidationError):
        AttributeDefinitionRevisionCreate(expected_revision=1, **{field: None})


def test_successor_accepts_mixed_nulls_and_false_or_zero_values() -> None:
    revision = AttributeDefinitionRevisionCreate(
        expected_revision=2,
        display_name=None,
        applicable_kind_keys=None,
        facetable=False,
        display_priority=0,
    )

    assert revision.display_name is None
    assert revision.applicable_kind_keys is None
    assert revision.facetable is False
    assert revision.display_priority == 0


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("facetable", False),
        ("searchable", False),
        ("display_priority", 0),
        ("search_weight", Decimal("0")),
        ("value_schema", {}),
    ],
)
def test_successor_counts_valid_false_zero_and_empty_values(field: str, value: object) -> None:
    revision = AttributeDefinitionRevisionCreate(expected_revision=1, **{field: value})

    assert getattr(revision, field) == value


def test_successor_normalizes_non_null_identity_fields() -> None:
    revision = AttributeDefinitionRevisionCreate(
        expected_revision=1,
        display_name="  Battery chemistry  ",
        applicable_kind_keys=[" Item ", "BOOK"],
    )

    assert revision.display_name == "Battery chemistry"
    assert revision.applicable_kind_keys == ["item", "book"]


@pytest.mark.parametrize(
    "changes",
    [
        {"display_name": " \t"},
        {"display_name": "x" * 241},
        {"applicable_kind_keys": []},
        {"applicable_kind_keys": [" "]},
        {"applicable_kind_keys": ["Item", " item "]},
        {"applicable_kind_keys": [f"kind-{index}" for index in range(51)]},
        {"display_priority": 1_001},
        {"search_weight": Decimal("10.1")},
    ],
)
def test_successor_preserves_existing_bounds_and_normalization_errors(
    changes: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        AttributeDefinitionRevisionCreate(expected_revision=1, **changes)


def test_successor_schema_enforces_non_null_change_and_accepts_mixed_updates() -> None:
    schema = AttributeDefinitionRevisionCreate.model_json_schema()
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema)
    changes = {
        "display_name": "Battery chemistry",
        "value_schema": {},
        "facetable": False,
        "searchable": False,
        "display_priority": 0,
        "search_weight": 0,
        "applicable_kind_keys": ["item"],
    }

    assert not validator.is_valid({"expected_revision": 1})
    for field, value in changes.items():
        assert validator.is_valid({"expected_revision": 1, field: value}), field
        assert not validator.is_valid({"expected_revision": 1, field: None}), field
    assert not validator.is_valid({"expected_revision": 1, **dict.fromkeys(changes, None)})
    assert validator.is_valid(
        {
            "expected_revision": 1,
            "display_name": None,
            "applicable_kind_keys": None,
            "facetable": False,
        }
    )


def test_attribute_mutations_require_a_pinned_definition_revision() -> None:
    definition_id = uuid.uuid7()
    operation_id = uuid.uuid7()
    attribute_set = AttributeSet(
        expected_version=4,
        expected_definition_id=definition_id,
        expected_definition_revision=2,
        value="LiFePO4",
        operation_id=operation_id,
    )
    attribute_clear = AttributeClear(
        expected_version=5,
        expected_definition_id=definition_id,
        expected_definition_revision=2,
    )

    assert attribute_set.expected_definition_id == definition_id
    assert attribute_set.operation_id == operation_id
    assert attribute_clear.expected_definition_revision == 2
    assert (
        VersionedNodeAction(expected_version=1, operation_id=operation_id).operation_id
        == operation_id
    )

    with pytest.raises(ValidationError):
        AttributeSet(  # type: ignore[call-arg]
            expected_version=1,
            value="blue",
        )
    with pytest.raises(ValidationError):
        AttributeClear(expected_version=1)  # type: ignore[call-arg]


def test_metadata_operation_header_is_canonical_and_matches_the_optional_body_uuid() -> None:
    operation_id = uuid.uuid7()

    assert (
        _metadata_operation_id(
            operation_id=operation_id,
            idempotency_key=str(operation_id),
        )
        == operation_id
    )
    assert _metadata_operation_id(operation_id=operation_id, idempotency_key=None) == operation_id
    assert (
        _metadata_operation_id(operation_id=None, idempotency_key=str(operation_id)) == operation_id
    )

    with pytest.raises(HTTPException, match="same UUID"):
        _metadata_operation_id(
            operation_id=operation_id,
            idempotency_key=str(uuid.uuid7()),
        )
    with pytest.raises(HTTPException, match="canonical UUID"):
        _metadata_operation_id(
            operation_id=None,
            idempotency_key=str(operation_id).upper(),
        )


def test_attribute_definition_contract_advertises_mutation_pin_support() -> None:
    openapi = create_app().openapi()
    schema = openapi["components"]["schemas"]["AttributeDefinitionView"]

    assert schema["properties"]["mutation_pin_supported"] == {
        "const": True,
        "title": "Mutation Pin Supported",
        "type": "boolean",
    }
    assert "mutation_pin_supported" in schema["required"]

    for request_name in ("AttributeSet", "AttributeClear", "VersionedNodeAction"):
        operation_id = openapi["components"]["schemas"][request_name]["properties"]["operation_id"]
        assert operation_id == {
            "anyOf": [{"format": "uuid", "type": "string"}, {"type": "null"}],
            "title": "Operation Id",
        }

    for path, method in (
        ("/api/v1/nodes/{node_id}/attributes/{attribute_key}", "put"),
        ("/api/v1/nodes/{node_id}/attributes/{attribute_key}/clear", "post"),
        ("/api/v1/nodes/{node_id}/tags/{tag_name}", "put"),
        ("/api/v1/nodes/{node_id}/tags/{tag_id}", "delete"),
    ):
        parameters = openapi["paths"][path][method]["parameters"]
        assert ("Idempotency-Key", "header") in {
            (parameter["name"], parameter["in"]) for parameter in parameters
        }
