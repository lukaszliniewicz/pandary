from __future__ import annotations

import uuid
from dataclasses import dataclass

import pytest
from fastapi import HTTPException
from pydantic import ValidationError

from pandary.api.catalogue import ImageSearchRequest
from pandary.search.embeddings import CatalogueCandidateFilters
from pandary.search.property_filters import (
    PropertyFilter,
    ResolvedPropertyFilter,
    parse_property_filters,
    resolve_property_filters,
)


@dataclass
class _Definition:
    id: uuid.UUID
    stable_key: str
    value_type: str
    facetable: bool = True


class _ScalarRows:
    def __init__(self, values: list[_Definition]) -> None:
        self.values = values

    def all(self) -> list[_Definition]:
        return self.values


class _TupleRows:
    def __init__(self, values: list[tuple[uuid.UUID, str]]) -> None:
        self.values = values

    def tuples(self) -> list[tuple[uuid.UUID, str]]:
        return self.values


class _DefinitionSession:
    def __init__(self, definitions: list[_Definition], kinds: list[tuple[uuid.UUID, str]]) -> None:
        self.definitions = definitions
        self.kinds = kinds

    async def scalars(self, _statement: object) -> _ScalarRows:
        return _ScalarRows(self.definitions)

    async def execute(self, _statement: object) -> _TupleRows:
        return _TupleRows(self.kinds)


def test_property_filter_json_is_bounded_strict_and_empty_by_default() -> None:
    assert parse_property_filters(None) == ()
    assert parse_property_filters("[]") == ()
    parsed = parse_property_filters(
        '[{"key":"colour","operator":"contains","value":"%_"},'
        '{"key":"quantity","operator":"gte","value":0},'
        '{"key":"fragile","operator":"eq","value":true}]'
    )

    assert [(item.key, item.operator, item.value) for item in parsed] == [
        ("colour", "contains", "%_"),
        ("quantity", "gte", 0),
        ("fragile", "eq", True),
    ]


@pytest.mark.parametrize(
    "raw",
    [
        "",
        "{}",
        '[{"key":"Colour","operator":"eq","value":"red"}]',
        '[{"key":"colour","operator":"eq","value":null}]',
        '[{"key":"colour","operator":"eq","value":"   "}]',
        '[{"key":"colour","operator":"eq","value":"red","extra":1}]',
        '[{"key":"colour","operator":"eq","value":NaN}]',
        '[{"key":"colour","operator":"eq","value":1e999}]',
        (
            '[{"key":"colour","operator":"eq","value":"red"},'
            '{"key":"colour","operator":"eq","value":"blue"}]'
        ),
    ],
)
def test_property_filter_json_rejects_malformed_or_noncanonical_inputs(raw: str) -> None:
    with pytest.raises(HTTPException) as error:
        parse_property_filters(raw)

    assert error.value.status_code == 422


def test_property_filter_json_enforces_character_and_item_bounds() -> None:
    with pytest.raises(HTTPException, match="8192"):
        parse_property_filters(" " * 8_193)

    too_many = (
        "[" + ",".join('{"key":"colour","operator":"eq","value":"red"}' for _ in range(13)) + "]"
    )
    with pytest.raises(HTTPException, match="12"):
        parse_property_filters(too_many)


@pytest.mark.asyncio
async def test_property_filter_resolution_is_typed_and_kind_scoped() -> None:
    text_id = uuid.uuid7()
    number_id = uuid.uuid7()
    date_id = uuid.uuid7()
    boolean_id = uuid.uuid7()
    session = _DefinitionSession(
        [
            _Definition(text_id, "label", "text"),
            _Definition(number_id, "quantity", "number"),
            _Definition(date_id, "acquired_on", "date"),
            _Definition(boolean_id, "fragile", "boolean"),
        ],
        [
            (text_id, "item"),
            (number_id, "item"),
            (date_id, "book"),
            (boolean_id, "item"),
        ],
    )
    items = (
        PropertyFilter(key="label", operator="contains", value="case"),
        PropertyFilter(key="quantity", operator="gte", value=0),
        PropertyFilter(key="acquired_on", operator="lte", value="2026-10-07"),
        PropertyFilter(key="fragile", operator="eq", value=True),
    )

    resolved = await resolve_property_filters(session, workspace_id=uuid.uuid7(), items=items)  # type: ignore[arg-type]

    assert isinstance(resolved, tuple)
    assert [(item.key, item.value_type, item.applicable_kind_keys) for item in resolved] == [
        ("label", "text", ("item",)),
        ("quantity", "number", ("item",)),
        ("acquired_on", "date", ("book",)),
        ("fragile", "boolean", ("item",)),
    ]


@pytest.mark.asyncio
async def test_property_filter_resolution_rejects_wrong_types_and_disabled_keys() -> None:
    number_id = uuid.uuid7()
    date_id = uuid.uuid7()
    disabled_id = uuid.uuid7()
    session = _DefinitionSession(
        [
            _Definition(number_id, "quantity", "number"),
            _Definition(date_id, "acquired_on", "date"),
            _Definition(disabled_id, "internal_note", "text", facetable=False),
        ],
        [(number_id, "item"), (date_id, "item"), (disabled_id, "item")],
    )

    with pytest.raises(HTTPException, match="finite number"):
        await resolve_property_filters(
            session,
            workspace_id=uuid.uuid7(),
            items=(PropertyFilter(key="quantity", operator="eq", value=True),),
        )  # type: ignore[arg-type]

    with pytest.raises(HTTPException, match="not available"):
        await resolve_property_filters(
            session,
            workspace_id=uuid.uuid7(),
            items=(PropertyFilter(key="internal_note", operator="eq", value="private"),),
        )  # type: ignore[arg-type]

    with pytest.raises(HTTPException, match="ISO date"):
        await resolve_property_filters(
            session,
            workspace_id=uuid.uuid7(),
            items=(PropertyFilter(key="acquired_on", operator="gte", value="2026-02-30"),),
        )  # type: ignore[arg-type]

    numeric_range = await resolve_property_filters(
        session,
        workspace_id=uuid.uuid7(),
        items=(PropertyFilter(key="quantity", operator="gte", value=0),),
    )  # type: ignore[arg-type]
    assert numeric_range[0].value == 0


def test_image_search_keeps_old_bodies_valid_and_bounds_new_filters() -> None:
    old_body = ImageSearchRequest(media_type="image/jpeg", base64_data="aGVsbG8=")
    assert old_body.property_filters is None
    assert old_body.loose_only is False
    assert old_body.material is None

    with pytest.raises(ValidationError):
        ImageSearchRequest(
            media_type="image/jpeg",
            base64_data="aGVsbG8=",
            property_filters=[
                {"key": "label", "operator": "eq", "value": "a"},
                {"key": "label", "operator": "eq", "value": "b"},
            ],
        )


def test_candidate_filter_parameters_bind_property_json_and_tag() -> None:
    filters = CatalogueCandidateFilters(
        property_filters=(
            ResolvedPropertyFilter(
                key="label",
                operator="contains",
                value="%_",
                value_type="text",
                applicable_kind_keys=("item",),
            ),
        ),
        tag="Fragile",
    )

    parameters = filters.parameters()
    assert '"key":"label"' in parameters["property_filters"]
    assert '"applicable_kind_keys":["item"]' in parameters["property_filters"]
    assert parameters["tag"] == "Fragile"
