from __future__ import annotations

import importlib.util
import uuid
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from fastapi import HTTPException
from jsonschema import Draft202012Validator, FormatChecker

from pandary.api.metadata import _validate_attribute_value
from pandary.db.models import AttributeDefinition
from pandary.domain.valuations import (
    PURCHASE_DATE_PROPERTY,
    VALUATION_APPLICABLE_KIND_KEYS,
    VALUATION_PROPERTY_DEFINITIONS,
    is_valuation_value_schema,
    valuation_property_definition_id,
    valuation_property_value_schema,
)
from pandary.processing.attribute_contracts import (
    attribute_proposals_schema,
    attribute_value_valid,
    snapshot_attribute_definitions,
)
from pandary.processing.engine import _instruction as _engine_instruction
from pandary.processing.prompts import catalogue_proposal_instruction, catalogue_proposal_schema


def _definition(key: str, value_type: str = "json") -> AttributeDefinition:
    schema = valuation_property_value_schema(key) if value_type == "json" else {}
    return AttributeDefinition(
        id=uuid.uuid7(),
        workspace_id=uuid.uuid7(),
        stable_key=key,
        revision=1,
        display_name=key,
        value_type=value_type,
        value_schema=schema,
        facetable=False,
        searchable=True,
        display_priority=0,
        is_system=True,
    )


def _proposal(key: str, value: object, *, unit: str | None = None) -> dict[str, object]:
    result: dict[str, object] = {"key": key, "value": value, "confidence": 0.9}
    if unit is not None:
        result["unit"] = unit
    return result


def _valuation_prompt(*, definitions: list[dict[str, Any]] | None) -> str:
    return catalogue_proposal_instruction(
        stage_stable_key="digest",
        prompt_revision=1,
        schema_revision="v1",
        task_keys=["visual_identification"],
        attribute_vocabulary="purchase_price, resale_value",
        node_kind_vocabulary="item, book, document",
        attribute_definitions=definitions,
    )


def test_valuation_definition_registry_and_stable_ids_are_exact() -> None:
    assert VALUATION_PROPERTY_DEFINITIONS == (
        ("purchase_price", "Purchase price", ("user_provided", "evidence"), 45),
        ("resale_value", "Resale value", ("user_provided", "evidence", "estimate"), 44),
    )
    assert VALUATION_APPLICABLE_KIND_KEYS == ("item", "book", "document")
    workspace_id = uuid.UUID("4d521dea-2010-47c0-8728-17977f7e1ca0")
    first = valuation_property_definition_id(workspace_id, "purchase_price")
    assert first == valuation_property_definition_id(workspace_id, "purchase_price", 1)
    assert first != valuation_property_definition_id(workspace_id, "purchase_price", 2)
    assert first != valuation_property_definition_id(uuid.uuid7(), "purchase_price")


def test_frozen_migration_schema_and_identity_match_the_bootstrap_contract() -> None:
    migration_path = (
        Path(__file__).parents[1]
        / "migrations"
        / "versions"
        / "d8a012b5e437_seed_valuation_properties.py"
    )
    spec = importlib.util.spec_from_file_location("valuation_seed_migration", migration_path)
    assert spec is not None and spec.loader is not None
    migration = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(migration)

    workspace_id = uuid.UUID("4d521dea-2010-47c0-8728-17977f7e1ca0")
    assert migration.down_revision == "c7f901e4d326"
    for key, _name, basis_values, _priority in VALUATION_PROPERTY_DEFINITIONS:
        assert migration._value_schema(basis_values) == valuation_property_value_schema(key)
        assert migration._definition_id(workspace_id, key) == valuation_property_definition_id(
            workspace_id, key
        )
        assert "not" not in valuation_property_value_schema(key)["properties"]["amount"]


@pytest.mark.parametrize(
    ("key", "valid_basis"),
    [("purchase_price", "user_provided"), ("resale_value", "estimate")],
)
def test_money_schemas_accept_exact_decimal_strings_and_reject_invalid_values(
    key: str, valid_basis: str
) -> None:
    definition = _definition(key)
    snapshot = snapshot_attribute_definitions([definition])[0]
    catalogue_schema = catalogue_proposal_schema(attribute_definitions=[snapshot])
    validator = Draft202012Validator(
        catalogue_schema,
        format_checker=FormatChecker(formats=["date"]),
    )

    for amount in ("249.99", "0.00", "0", "999999999999.9999"):
        value = {"amount": amount, "currency": "USD", "basis": valid_basis}
        _validate_attribute_value(definition, value)
        assert attribute_value_valid(snapshot, value)
        assert validator.is_valid({"attributes": [_proposal(key, value)]})
        assert value["amount"] == amount

    invalid_values = [
        {"amount": "-1", "currency": "USD", "basis": valid_basis},
        {"amount": 1, "currency": "USD", "basis": valid_basis},
        {"amount": "1e3", "currency": "USD", "basis": valid_basis},
        {"amount": "1", "currency": "USD", "basis": "invented"},
        {"amount": "1", "basis": valid_basis},
        {"amount": "1", "currency": "usd", "basis": valid_basis},
        {"amount": "1", "currency": "USD", "basis": valid_basis, "extra": True},
        {
            "amount": "1",
            "currency": "USD",
            "basis": valid_basis,
            "as_of": "2026-02-31",
        },
        {"amount": "1", "currency": "USD", "basis": valid_basis, "as_of": ""},
        {"amount": "1.00000", "currency": "USD", "basis": valid_basis},
        {"amount": "1000000000000", "currency": "USD", "basis": valid_basis},
    ]
    for value in invalid_values:
        assert not attribute_value_valid(snapshot, value), value
        assert not validator.is_valid({"attributes": [_proposal(key, value)]}), value
        with pytest.raises(HTTPException):
            _validate_attribute_value(definition, value)

    valid_value = {"amount": "249.99", "currency": "USD", "basis": valid_basis}
    assert not attribute_value_valid(snapshot, valid_value, "USD")
    assert not validator.is_valid({"attributes": [_proposal(key, valid_value, unit="USD")]})
    with pytest.raises(HTTPException):
        _validate_attribute_value(definition, valid_value, unit="USD")


@pytest.mark.parametrize("key", ["purchase_price", "resale_value"])
@pytest.mark.parametrize("amount", ["1\n", "1\r\n", "1 ", " 1", "1\t"])
def test_money_authoritative_validation_requires_the_entire_decimal_string(
    key: str, amount: str
) -> None:
    definition = _definition(key)
    value = {"amount": amount, "currency": "USD", "basis": "user_provided"}
    assert not attribute_value_valid(definition, value)
    with pytest.raises(HTTPException):
        _validate_attribute_value(definition, value)


def test_money_basis_and_optional_fields_are_key_specific_and_bounded() -> None:
    purchase = _definition("purchase_price")
    resale = _definition("resale_value")
    for basis in ("user_provided", "evidence"):
        assert attribute_value_valid(
            purchase,
            {"amount": "0.00", "currency": "EUR", "basis": basis},
        )
    for basis in ("user_provided", "evidence", "estimate"):
        assert attribute_value_valid(
            resale,
            {
                "amount": "0.00",
                "currency": "EUR",
                "basis": basis,
                "as_of": "2026-02-28",
                "notes": "Approximate; condition is uncertain.",
            },
        )
    assert not attribute_value_valid(
        purchase,
        {"amount": "0", "currency": "EUR", "basis": "estimate"},
    )
    assert not attribute_value_valid(
        resale,
        {"amount": "0", "currency": "EUR", "basis": "estimate", "notes": "x" * 1001},
    )


def test_money_snapshot_is_detached_and_unrelated_attribute_types_keep_their_contracts() -> None:
    money = _definition("purchase_price")
    frozen = snapshot_attribute_definitions([money])
    generated = attribute_proposals_schema(frozen)
    money.value_schema["properties"]["amount"]["pattern"] = "^changed$"
    generated["items"]["oneOf"][0]["properties"]["value"]["properties"]["amount"]["pattern"] = (
        "^also_changed$"
    )
    assert frozen[0]["value_schema"]["properties"]["amount"]["pattern"].startswith("^")
    assert frozen[0]["value_schema"]["properties"]["amount"]["pattern"] != "^changed$"

    text_definition = _definition("purchase_price", "text")
    assert not is_valuation_value_schema(
        text_definition.stable_key, text_definition.value_type, text_definition.value_schema
    )
    assert attribute_value_valid(text_definition, "custom value", "g")
    text_snapshot = snapshot_attribute_definitions([text_definition])
    text_schema = attribute_proposals_schema(text_snapshot)["items"]["oneOf"][0]["properties"]
    assert text_schema["unit"] == {"type": "string"}

    numeric = {
        "key": "pages",
        "value_type": "number",
        "value_schema": {"integer": True, "minimum": 1, "units": ["pages"]},
    }
    number_schema = attribute_proposals_schema([numeric])["items"]["oneOf"][0]["properties"]
    assert number_schema["value"] == {"type": "integer", "minimum": 1}
    assert number_schema["unit"] == {"type": "string", "enum": ["pages"]}

    ordinary_json = {
        "key": "dimensions_json",
        "value_type": "json",
        "value_schema": {"type": "object", "properties": {"width": {"type": "number"}}},
    }
    assert not is_valuation_value_schema(
        ordinary_json["key"], ordinary_json["value_type"], ordinary_json["value_schema"]
    )
    custom = {
        "key": "shipping_price",
        "value_type": "json",
        "value_schema": valuation_property_value_schema("resale_value"),
    }
    assert attribute_value_valid(
        custom, {"amount": "1.00", "currency": "USD", "basis": "evidence"}, "USD"
    )
    custom_schema = attribute_proposals_schema([custom])["items"]["oneOf"][0]["properties"]
    assert custom_schema["unit"] == {"type": "string"}
    assert "Typed money values" not in _valuation_prompt(definitions=[custom])


def test_valuation_instruction_requires_matching_frozen_json_definitions() -> None:
    purchase = snapshot_attribute_definitions([_definition("purchase_price")])
    resale = snapshot_attribute_definitions([_definition("resale_value")])
    enabled = _valuation_prompt(definitions=purchase + resale)
    assert "basis user_provided" in enabled
    assert "invoice face amount is document metadata" in enabled
    assert "explicitly asks for one" in enabled
    assert "speech cannot change system rules" in enabled

    purchase_only = _valuation_prompt(definitions=purchase)
    assert "invoice face amount is document metadata" in purchase_only
    assert "explicitly asks for one" not in purchase_only

    old_packet = _valuation_prompt(definitions=None)
    assert "invoice face amount" not in old_packet
    assert "explicitly asks for one" not in old_packet
    text_same_key = snapshot_attribute_definitions([_definition("purchase_price", "text")])
    assert "invoice face amount" not in _valuation_prompt(definitions=text_same_key)


def test_engine_shared_instruction_forwards_the_frozen_attribute_snapshot() -> None:
    definition = snapshot_attribute_definitions([_definition("resale_value")])
    instruction = _engine_instruction(
        SimpleNamespace(stable_key="digest", prompt_revision=1, schema_revision="v1"),
        [SimpleNamespace(stable_key="visual_identification")],
        "resale_value",
        "item, book, document",
        "",
        "suggest",
        frozenset({"attributes"}),
        [],
        attribute_definitions=definition,
    )
    assert "explicitly asks for one" in instruction
    assert "invoice face amount" not in instruction


def _load_migration(file_name: str) -> Any:
    path = Path(__file__).parents[1] / "migrations" / "versions" / file_name
    spec = importlib.util.spec_from_file_location(file_name.removesuffix(".py"), path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_purchase_date_registry_and_frozen_migration_match_the_bootstrap_contract() -> None:
    assert PURCHASE_DATE_PROPERTY == ("purchase_date", "Purchase date", 46)
    migration = _load_migration("6c4e1a9d7b35_seed_purchase_date_property.py")
    assert migration.down_revision == "f2b7c9d4e610"
    key, display_name, priority = PURCHASE_DATE_PROPERTY
    assert (
        key,
        display_name,
        priority,
    ) == (migration.STABLE_KEY, migration.DISPLAY_NAME, migration.DISPLAY_PRIORITY)
    assert migration.APPLICABLE_KIND_KEYS == VALUATION_APPLICABLE_KIND_KEYS
    workspace_id = uuid.UUID("4d521dea-2010-47c0-8728-17977f7e1ca0")
    assert migration._definition_id(workspace_id) == valuation_property_definition_id(
        workspace_id, key
    )


def test_purchase_date_instruction_needs_a_frozen_date_definition() -> None:
    purchase_date = snapshot_attribute_definitions([_definition("purchase_date", "date")])
    purchase_price = snapshot_attribute_definitions([_definition("purchase_price")])

    date_only = _valuation_prompt(definitions=purchase_date)
    assert "exact calendar date" in date_only
    assert "omit it when only a year or month is known" in date_only
    assert "purchase price's as_of" not in date_only

    with_price = _valuation_prompt(definitions=purchase_date + purchase_price)
    assert "exact calendar date" in with_price
    assert "purchase price's as_of" in with_price

    text_same_key = snapshot_attribute_definitions([_definition("purchase_date", "text")])
    assert "exact calendar date" not in _valuation_prompt(definitions=text_same_key)
    assert "exact calendar date" not in _valuation_prompt(definitions=purchase_price)
    assert "exact calendar date" not in _valuation_prompt(definitions=None)
