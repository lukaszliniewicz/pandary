"""Loans without a database: frozen seed, reminder wording and the commands' shape."""

from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path

import pytest
from pydantic import TypeAdapter, ValidationError

from pandary.api.catalogue_commands import Command
from pandary.domain.loans import (
    LOAN_PROPERTY_DEFINITIONS,
    LOAN_PROPERTY_KEYS,
    loan_property_definition_id,
)
from pandary.notifications.webhook import _item_line


def test_the_migration_seeds_what_new_workspaces_get() -> None:
    path = (
        Path(__file__).parents[1]
        / "migrations"
        / "versions"
        / "d2a6f8c1b3e7_seed_loan_properties.py"
    )
    spec = importlib.util.spec_from_file_location("loan_seed_migration", path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    assert list(migration.PROPERTIES) == [
        (item.stable_key, item.display_name, item.value_type, item.display_priority)
        for item in LOAN_PROPERTY_DEFINITIONS
    ]
    assert {item.applicable_kind_keys for item in LOAN_PROPERTY_DEFINITIONS} == {
        migration.KIND_KEYS
    }
    workspace_id = uuid.UUID("4d521dea-2010-47c0-8728-17977f7e1ca0")
    for key in LOAN_PROPERTY_KEYS:
        assert migration._definition_id(workspace_id, key) == loan_property_definition_id(
            workspace_id, key
        )


@pytest.mark.parametrize(
    ("day", "expected"),
    [
        ("2999-01-10", "Drill: due back on 10 January 2999"),
        ("2020-01-10", "Drill: was due back on 10 January 2020"),
    ],
)
def test_a_reminder_says_when_without_saying_who(day: str, expected: str) -> None:
    line = _item_line({"name": "Drill", "reason": "loan", "date": day, "lent_to": "Anna"})
    assert line == expected


def test_lending_needs_a_name_and_real_dates() -> None:
    adapter: TypeAdapter[Command] = TypeAdapter(Command)
    lend = adapter.validate_python(
        {"op": "lend", "node": "code:3", "lent_to": "  Anna ", "due_back": "2027-01-10"}
    )
    assert lend.model_dump(mode="json", exclude_none=True) == {
        "op": "lend",
        "node": "code:3",
        "lent_to": "Anna",
        "due_back": "2027-01-10",
    }
    for wrong in ({}, {"lent_to": "   "}, {"lent_to": "Anna", "lent_on": "soon"}):
        with pytest.raises(ValidationError):
            adapter.validate_python({"op": "lend", "node": "code:3", **wrong})
