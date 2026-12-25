from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from types import ModuleType
from typing import Any

import pytest

from pandary.db.models import AttributeDefinition
from pandary.domain.due_dates import (
    DUE_DATE_PROPERTY_DEFINITIONS,
    due_date_property_definition_id,
)
from pandary.domain.valuations import valuation_property_definition_id
from pandary.processing.attribute_contracts import snapshot_attribute_definitions
from pandary.processing.prompts import catalogue_proposal_instruction


def _definition(key: str, value_type: str) -> AttributeDefinition:
    return AttributeDefinition(
        id=uuid.uuid7(),
        workspace_id=uuid.uuid7(),
        stable_key=key,
        revision=1,
        display_name=key,
        value_type=value_type,
        value_schema={},
        facetable=False,
        searchable=True,
        display_priority=0,
        is_system=True,
    )


def _prompt(definitions: list[dict[str, Any]] | None) -> str:
    return catalogue_proposal_instruction(
        stage_stable_key="digest",
        prompt_revision=1,
        schema_revision="v1",
        task_keys=["visual_identification"],
        attribute_vocabulary="warranty_until, best_before, service_interval, last_serviced",
        node_kind_vocabulary="item, document",
        attribute_definitions=definitions,
    )


def _load_migration() -> ModuleType:
    path = (
        Path(__file__).parents[1]
        / "migrations"
        / "versions"
        / "b3d4e6f8a1c2_seed_due_date_properties.py"
    )
    spec = importlib.util.spec_from_file_location("due_date_seed_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_due_date_registry_and_frozen_migration_match_the_bootstrap_contract() -> None:
    definitions = {
        definition.stable_key: definition for definition in DUE_DATE_PROPERTY_DEFINITIONS
    }
    assert list(definitions) == [
        "warranty_until",
        "best_before",
        "service_interval",
        "last_serviced",
    ]
    assert (
        definitions["warranty_until"].display_name,
        definitions["warranty_until"].value_type,
        definitions["warranty_until"].value_schema,
        definitions["warranty_until"].applicable_kind_keys,
        definitions["warranty_until"].display_priority,
    ) == ("Warranty until", "date", {}, ("item",), 45)
    assert (
        definitions["best_before"].display_name,
        definitions["best_before"].value_type,
        definitions["best_before"].value_schema,
        definitions["best_before"].applicable_kind_keys,
        definitions["best_before"].display_priority,
    ) == ("Expires or best before", "date", {}, ("item", "document"), 44)
    assert (
        definitions["service_interval"].display_name,
        definitions["service_interval"].value_type,
        definitions["service_interval"].value_schema,
        definitions["service_interval"].applicable_kind_keys,
        definitions["service_interval"].display_priority,
    ) == (
        "Service every",
        "number",
        {
            "minimum": 1,
            "maximum": 1000,
            "integer": True,
            "units": ["days", "weeks", "months", "years"],
            "default_unit": "months",
        },
        ("item",),
        43,
    )
    assert (
        definitions["last_serviced"].display_name,
        definitions["last_serviced"].value_type,
        definitions["last_serviced"].value_schema,
        definitions["last_serviced"].applicable_kind_keys,
        definitions["last_serviced"].display_priority,
    ) == ("Last serviced", "date", {}, ("item",), 42)

    migration = _load_migration()
    assert migration.down_revision == "a7c3e1f9b204"
    assert len(migration.PROPERTIES) == len(DUE_DATE_PROPERTY_DEFINITIONS)
    for frozen, definition in zip(migration.PROPERTIES, DUE_DATE_PROPERTY_DEFINITIONS, strict=True):
        assert (
            frozen["stable_key"],
            frozen["display_name"],
            frozen["value_type"],
            frozen["value_schema"],
            tuple(frozen["applicable_kind_keys"]),
            frozen["display_priority"],
        ) == (
            definition.stable_key,
            definition.display_name,
            definition.value_type,
            definition.value_schema,
            definition.applicable_kind_keys,
            definition.display_priority,
        )
    workspace_id = uuid.UUID("4d521dea-2010-47c0-8728-17977f7e1ca0")
    assert migration._definition_id(
        workspace_id, "warranty_until"
    ) == due_date_property_definition_id(workspace_id, "warranty_until")
    assert due_date_property_definition_id(
        workspace_id, "warranty_until"
    ) != valuation_property_definition_id(workspace_id, "warranty_until")
    assert due_date_property_definition_id(
        workspace_id, "warranty_until"
    ) != due_date_property_definition_id(workspace_id, "warranty_until", 2)


@pytest.mark.parametrize(
    ("key", "value_type", "expected_phrase"),
    [
        ("best_before", "date", "never estimate shelf life"),
        ("warranty_until", "date", "never calculate it from a purchase date"),
        (
            "service_interval",
            "number",
            "Set service_interval only as the user or a document for this object states it.",
        ),
        (
            "last_serviced",
            "date",
            "Set last_serviced only as the user or a document for this object states it.",
        ),
    ],
)
def test_due_date_prompt_guidance_appears_only_for_expected_definition_types(
    key: str,
    value_type: str,
    expected_phrase: str,
) -> None:
    present = snapshot_attribute_definitions([_definition(key, value_type)])
    assert expected_phrase in _prompt(present)

    wrong_type = "number" if value_type == "date" else "date"
    wrong = snapshot_attribute_definitions([_definition(key, wrong_type)])
    assert expected_phrase not in _prompt(wrong)
    assert expected_phrase not in _prompt(None)


def test_due_date_prompt_guidance_includes_all_present_keys_and_month_end_rule() -> None:
    definitions = snapshot_attribute_definitions(
        [
            _definition("best_before", "date"),
            _definition("warranty_until", "date"),
            _definition("service_interval", "number"),
            _definition("last_serviced", "date"),
        ]
    )
    prompt = _prompt(definitions)
    assert "use the last day of that month" in prompt
    assert "never estimate shelf life" in prompt
    assert "never calculate it from a purchase date" in prompt
    assert (
        "Set service_interval only as the user or a document for this object states it." in prompt
    )
    assert "Set last_serviced only as the user or a document for this object states it." in prompt
