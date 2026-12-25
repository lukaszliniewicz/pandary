import uuid

import pytest
from pydantic import ValidationError

from pandary.api.category_fields import CategoryPropertiesReplaceRequest
from pandary.domain.bootstrap import DEFAULT_ATTRIBUTES
from pandary.domain.category_fields import (
    DEFAULT_CATEGORY_FIELD_DEFINITIONS,
    DEFAULT_CATEGORY_FIELD_SETS,
    default_category_field_definition_id,
)


def test_category_field_definition_registry_is_exact() -> None:
    definitions = {
        item.stable_key: (
            item.display_name,
            item.value_type,
            item.value_schema,
            item.facetable,
        )
        for item in DEFAULT_CATEGORY_FIELD_DEFINITIONS
    }

    assert DEFAULT_ATTRIBUTES == (
        ("object_type", "Object type", "text", 100),
        ("quantity", "Quantity", "number", 95),
        ("domain", "Domain or use", "text", 90),
        ("colour", "Colour", "text", 80),
        ("material", "Material", "text", 80),
        ("condition", "Condition", "enum", 70),
        ("estimated_era", "Estimated era", "interval", 60),
        ("brand", "Brand", "text", 60),
        ("identifiers", "Identifiers", "identifier", 50),
        ("dimensions", "Dimensions", "measurement", 40),
        ("distinguishing_features", "Distinguishing features", "text", 30),
    )

    assert definitions == {
        "document_date": ("Document date", "text", {}, True),
        "issuer": ("Issuer or sender", "text", {}, True),
        "reference": ("Document reference", "identifier", {}, False),
        "invoice_number": ("Invoice number", "identifier", {}, False),
        "due_date": ("Due date", "text", {}, True),
        "total": ("Total as printed", "text", {}, False),
        "currency": ("Currency as printed", "text", {}, True),
        "model": ("Model", "text", {}, True),
        "part_number": ("Part number", "identifier", {}, False),
        "serial_number": ("Serial number", "identifier", {}, False),
        "storage_capacity": (
            "Storage capacity",
            "number",
            {"minimum": 0, "units": ["GB", "TB"], "default_unit": "GB"},
            True,
        ),
        "battery_capacity": (
            "Battery capacity",
            "number",
            {"minimum": 0, "units": ["mAh"], "default_unit": "mAh"},
            True,
        ),
        "voltage": ("Voltage", "number", {"minimum": 0, "units": ["V"], "default_unit": "V"}, True),
        "power": ("Power", "number", {"minimum": 0, "units": ["W"], "default_unit": "W"}, True),
        "volume_capacity": (
            "Volume capacity",
            "number",
            {"minimum": 0, "units": ["mL", "L"], "default_unit": "L"},
            True,
        ),
        "size": ("Size", "text", {}, True),
        "care_instructions": ("Care instructions", "text", {}, False),
        "connectors": ("Connectors", "text", {}, True),
    }


def test_default_category_field_sets_preserve_requested_order() -> None:
    assert DEFAULT_CATEGORY_FIELD_SETS == {
        "pack-documents-documents": ("document_date", "issuer", "reference"),
        "pack-documents-invoices": ("invoice_number", "due_date", "total", "currency"),
        "pack-documents-bills": ("invoice_number", "due_date", "total", "currency"),
        "household": (
            "quantity",
            "colour",
            "material",
            "condition",
            "brand",
            "model",
            "dimensions",
            "volume_capacity",
        ),
        "tools": (
            "quantity",
            "colour",
            "material",
            "condition",
            "brand",
            "model",
            "part_number",
            "serial_number",
            "size",
            "power",
            "voltage",
        ),
        "electronics": (
            "quantity",
            "colour",
            "condition",
            "brand",
            "model",
            "part_number",
            "serial_number",
            "storage_capacity",
            "battery_capacity",
            "voltage",
            "power",
            "connectors",
        ),
        "books-media": ("quantity", "condition", "material", "dimensions"),
        "clothing-accessories": (
            "quantity",
            "colour",
            "material",
            "condition",
            "brand",
            "size",
            "care_instructions",
        ),
    }


def test_new_category_field_definition_ids_are_workspace_and_revision_scoped() -> None:
    workspace_id = uuid.UUID("4d521dea-2010-47c0-8728-17977f7e1ca0")

    first = default_category_field_definition_id(workspace_id, "brand")

    assert first == default_category_field_definition_id(workspace_id, "brand", 1)
    assert first != default_category_field_definition_id(workspace_id, "brand", 2)
    assert first != default_category_field_definition_id(uuid.uuid7(), "brand", 1)


def test_category_properties_request_validates_bounds_and_duplicate_ids() -> None:
    operation_id = uuid.uuid7()
    definition_id = uuid.uuid7()
    request = CategoryPropertiesReplaceRequest(
        expected_revision=1,
        operation_id=operation_id,
        properties=[{"definition_id": str(definition_id), "importance": -1000}],
    )

    assert request.expected_revision == 1
    assert request.properties[0].inherited is True

    with pytest.raises(ValidationError):
        CategoryPropertiesReplaceRequest(
            expected_revision=0,
            operation_id=operation_id,
            properties=[],
        )
    with pytest.raises(ValidationError):
        CategoryPropertiesReplaceRequest(
            expected_revision=1,
            operation_id=operation_id,
            properties=[{"definition_id": str(uuid.uuid7()), "importance": 1001}],
        )
    with pytest.raises(ValidationError):
        CategoryPropertiesReplaceRequest(
            expected_revision=1,
            operation_id=operation_id,
            properties=[
                {"definition_id": str(definition_id)},
                {"definition_id": str(definition_id)},
            ],
        )
