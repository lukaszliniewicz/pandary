"""Stock without a database: frozen seed, reminder wording and the command's shape."""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from pandary.api.catalogue_commands import Command
from pandary.db.models import AttributeDefinition
from pandary.domain.stock import STOCK_PROPERTY_DEFINITIONS, stock_property_definition_id
from pandary.notifications.webhook import build_message
from pandary.processing.attribute_contracts import model_attribute_definitions


def test_the_migration_seeds_what_new_workspaces_get() -> None:
    path = (
        Path(__file__).parents[1]
        / "migrations"
        / "versions"
        / "f4c9a1d7e2b6_seed_stock_properties.py"
    )
    spec = importlib.util.spec_from_file_location("stock_seed_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    assert list(migration.PROPERTIES) == [
        (item.stable_key, item.display_name, item.display_priority)
        for item in STOCK_PROPERTY_DEFINITIONS
    ]
    for item in STOCK_PROPERTY_DEFINITIONS:
        assert item.value_type == "number"
        assert item.value_schema == migration.VALUE_SCHEMA
        assert item.applicable_kind_keys == migration.KIND_KEYS
    workspace_id = uuid.UUID("4d521dea-2010-47c0-8728-17977f7e1ca0")
    for key, *_rest in migration.PROPERTIES:
        assert migration._definition_id(workspace_id, key) == stock_property_definition_id(
            workspace_id, key
        )


def test_a_reminder_says_how_many_are_left() -> None:
    message = build_message(
        event="low_stock",
        count=2,
        items=[
            {"name": "Batteries", "reason": "low_stock", "quantity": 2, "minimum": 4},
            {"name": "Tape", "reason": "low_stock", "quantity": 0, "minimum": 1},
        ],
        web_origin="https://pandary.example.com",
    )
    assert message.title == "2 things are running low"
    assert message.text == ("Batteries: 2 left, keep at least 4\nTape: none left, keep at least 1")
    assert message.link == "https://pandary.example.com/shopping"


def test_a_change_is_a_whole_number_other_than_zero() -> None:
    adapter: TypeAdapter[Command] = TypeAdapter(Command)
    used = adapter.validate_python({"op": "change_quantity", "node": "code:3", "by": -1})
    assert used.model_dump(mode="json", exclude_none=True) == {
        "op": "change_quantity",
        "node": "code:3",
        "by": -1,
    }
    for wrong in ({}, {"by": 0}, {"by": 1.5}, {"by": 1_000_001}):
        with pytest.raises(ValidationError):
            adapter.validate_python({"op": "change_quantity", "node": "code:3", **wrong})


@pytest.mark.parametrize(("minimum", "offered"), [(0, 1), (2, 2), (None, None)])
def test_models_never_count_none(minimum: int | None, offered: int | None) -> None:
    schema = {} if minimum is None else {"minimum": minimum, "integer": True}
    definition = AttributeDefinition(
        id=uuid.uuid7(), stable_key="quantity", revision=1, value_type="number", value_schema=schema
    )
    [snapshot] = model_attribute_definitions([definition])
    assert snapshot["value_schema"].get("minimum") == offered
    assert definition.value_schema == schema
