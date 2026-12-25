"""Catalogue command batch request models."""

from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from pandary.api.catalogue_commands import (
    CatalogueCommandBatch,
    CatalogueCommandReceipt,
    CreateCommand,
    MoveCommand,
    RenameCommand,
    SetCodeCommand,
)


def _batch(*commands: dict[str, object]) -> CatalogueCommandBatch:
    return CatalogueCommandBatch.model_validate(
        {"operation_id": str(uuid.uuid7()), "commands": list(commands)}
    )


def test_commands_are_a_discriminated_union() -> None:
    batch = _batch(
        {"op": "create", "name": "Pets", "ref": "pets", "kind": "box"},
        {"op": "rename", "node": "ref:pets", "name": "Pets and carriers"},
        {"op": "set_code", "node": "code:3", "code": "spare_cables"},
    )

    assert isinstance(batch.commands[0], CreateCommand)
    assert isinstance(batch.commands[1], RenameCommand)
    assert isinstance(batch.commands[2], SetCodeCommand)
    assert batch.commands[0].ref == "pets"
    assert batch.commands[1].expected_version is None


def test_unknown_operation_is_rejected() -> None:
    with pytest.raises(ValidationError):
        _batch({"op": "explode", "node": "ref:pets"})


def test_extra_fields_are_rejected_everywhere() -> None:
    with pytest.raises(ValidationError):
        _batch({"op": "rename", "node": "ref:pets", "name": "Pets", "colour": "red"})
    with pytest.raises(ValidationError):
        CatalogueCommandBatch.model_validate(
            {
                "operation_id": str(uuid.uuid7()),
                "commands": [{"op": "rename", "node": "a", "name": "b"}],
                "unexpected": True,
            }
        )


def test_create_does_not_accept_an_expected_version() -> None:
    with pytest.raises(ValidationError):
        _batch({"op": "create", "name": "Pets", "expected_version": 1})


def test_batch_size_limits() -> None:
    with pytest.raises(ValidationError):
        _batch()
    with pytest.raises(ValidationError):
        _batch(*({"op": "rename", "node": "a", "name": "b"} for _ in range(201)))


def test_reference_grammar_and_limits() -> None:
    with pytest.raises(ValidationError):
        _batch({"op": "create", "name": "Pets", "ref": "has space"})
    with pytest.raises(ValidationError):
        _batch({"op": "create", "name": "Pets", "ref": "a" * 41})
    accepted = _batch({"op": "create", "name": "Pets", "ref": "Pets_2-carrier"})
    assert isinstance(accepted.commands[0], CreateCommand)
    assert accepted.commands[0].ref == "Pets_2-carrier"


def test_name_and_code_lengths_are_bounded() -> None:
    with pytest.raises(ValidationError):
        _batch({"op": "rename", "node": "a", "name": ""})
    with pytest.raises(ValidationError):
        _batch({"op": "rename", "node": "a", "name": "a" * 321})
    with pytest.raises(ValidationError):
        _batch({"op": "set_code", "node": "a", "code": "a" * 41})


def test_move_requires_an_explicit_destination_or_null() -> None:
    with pytest.raises(ValidationError):
        _batch({"op": "move", "node": "a"})
    loose = _batch({"op": "move", "node": "a", "to": None})
    assert isinstance(loose.commands[0], MoveCommand)
    assert loose.commands[0].to is None
    into = _batch({"op": "move", "node": "a", "to": "code:3", "reason": "Reorganised"})
    assert isinstance(into.commands[0], MoveCommand)
    assert into.commands[0].to == "code:3"


def test_list_items_are_trimmed_and_unique() -> None:
    batch = _batch(
        {"op": "add_tags", "node": "a", "tags": ["  cat  ", "Soft"]},
        {"op": "set_categories", "node": "a", "categories": [" tools "]},
        {"op": "set_collections", "node": "a", "collections": [" Crates "]},
    )

    assert batch.commands[0].tags == ["cat", "Soft"]  # type: ignore[union-attr]
    assert batch.commands[1].categories == ["tools"]  # type: ignore[union-attr]
    assert batch.commands[2].collections == ["Crates"]  # type: ignore[union-attr]


def test_receipt_stored_before_confirmation_flags_and_previous_version_still_validates() -> None:
    node_id = uuid.uuid7()
    receipt = CatalogueCommandReceipt.model_validate(
        {
            "operation_id": str(uuid.uuid7()),
            "dry_run": False,
            "applied": True,
            "results": [
                {
                    "index": 0,
                    "op": "rename",
                    "node_id": str(node_id),
                    "ref": None,
                    "changed": True,
                    "summary": "Renamed 'Thing'",
                    "code": None,
                    "previous_code": None,
                }
            ],
            "nodes": [
                {
                    "id": str(node_id),
                    "title": "Thing",
                    "kind_key": "item",
                    "parent_id": None,
                    "version": 2,
                    "code": None,
                    "is_container": False,
                    "record_state": "ready",
                    "archived": False,
                    "deleted": False,
                }
            ],
        }
    )

    assert receipt.results[0].kept_confirmed is False
    assert receipt.results[0].replaced_confirmed is False
    assert receipt.results[0].replaced_suggestion is False
    assert receipt.nodes[0].previous_version is None


def test_set_property_only_if_empty_defaults_false_and_accepts_true() -> None:
    batch = _batch(
        {"op": "set_property", "node": "a", "key": "quantity", "value": 1},
        {
            "op": "set_property",
            "node": "b",
            "key": "quantity",
            "value": 1,
            "only_if_empty": True,
        },
    )

    assert batch.commands[0].model_dump()["only_if_empty"] is False
    assert batch.commands[1].model_dump()["only_if_empty"] is True


@pytest.mark.parametrize(
    "command",
    [
        {"op": "add_tags", "node": "a", "tags": ["cat", " CAT "]},
        {"op": "remove_tags", "node": "a", "tags": ["cat", "cat"]},
        {"op": "set_categories", "node": "a", "categories": ["tools", "Tools"]},
        {
            "op": "set_collections",
            "node": "a",
            "collections": ["Crates", "crates"],
        },
        {"op": "add_tags", "node": "a", "tags": ["   "]},
        {"op": "add_tags", "node": "a", "tags": ["a" * 201]},
        {"op": "set_collections", "node": "a", "collections": ["a" * 241]},
    ],
)
def test_duplicate_or_unusable_list_items_are_rejected(
    command: dict[str, object],
) -> None:
    with pytest.raises(ValidationError):
        _batch(command)


def test_single_category_and_collection_references_are_trimmed() -> None:
    batch = _batch(
        {"op": "add_category", "node": "code:1", "category": " books "},
        {"op": "remove_from_collection", "node": "code:1", "collection": " Camping "},
    )

    assert batch.commands[0].model_dump()["category"] == "books"
    assert batch.commands[1].model_dump()["collection"] == "Camping"


@pytest.mark.parametrize(
    "command",
    [
        {"op": "add_category", "node": "code:1", "category": "   "},
        {"op": "add_to_collection", "node": "code:1", "collection": ""},
        {"op": "add_tags", "node": "code:1", "tags": ["x" * 161]},
    ],
)
def test_blank_or_overlong_single_references_are_rejected(command: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        _batch(command)
