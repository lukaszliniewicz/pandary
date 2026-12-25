from __future__ import annotations

import uuid

import pytest
from pydantic import ValidationError

from pandary.api.saved_views import SavedViewQuery


def test_saved_view_query_accepts_empty_and_all_filters() -> None:
    assert SavedViewQuery().stored_query() == {"search_mode": "lexical", "scope": "everything"}

    category_id = uuid.uuid7()
    collection_id = uuid.uuid7()
    location_id = uuid.uuid7()
    query = SavedViewQuery.model_validate(
        {
            "q": "brass lamp",
            "search_mode": "hybrid",
            "semantic_sources": ["description", "image"],
            "scope": "items",
            "kind": "item",
            "state": "ready",
            "location_id": str(location_id),
            "collection_id": str(collection_id),
            "category_id": str(category_id),
            "category_state": "suggested",
            "material": "brass",
            "colour": "gold",
            "condition": "good",
            "tag": "lighting",
            "loose_only": True,
            "include_archived": True,
            "property_filters": [
                {"key": "brand", "operator": "eq", "value": "Acme"},
                {"key": "purchase_price", "operator": "gte", "value": 100, "unit": "PLN"},
            ],
        }
    )
    assert query.stored_query() == {
        "q": "brass lamp",
        "search_mode": "hybrid",
        "semantic_sources": ["description", "image"],
        "scope": "items",
        "kind": "item",
        "state": "ready",
        "location_id": str(location_id),
        "collection_id": str(collection_id),
        "category_id": str(category_id),
        "category_state": "suggested",
        "material": "brass",
        "colour": "gold",
        "condition": "good",
        "tag": "lighting",
        "loose_only": True,
        "include_archived": True,
        "property_filters": [
            {"key": "brand", "operator": "eq", "value": "Acme"},
            {"key": "purchase_price", "operator": "gte", "value": 100, "unit": "PLN"},
        ],
    }


def test_saved_view_query_omits_unset_none_blank_and_false_values() -> None:
    query = SavedViewQuery.model_validate(
        {
            "q": "   ",
            "kind": "",
            "material": None,
            "loose_only": False,
            "include_archived": False,
            "property_filters": [],
            "tag": "  ",
        }
    )
    defaults = {"search_mode": "lexical", "scope": "everything"}
    assert query.stored_query() == defaults

    empty_query = SavedViewQuery.model_validate({})
    assert empty_query.stored_query() == defaults


@pytest.mark.parametrize(
    "payload",
    [
        {"unexpected": "value"},
        {"q": "x" * 501},
        {"kind": "x" * 81},
        {"state": "x" * 25},
        {"material": "x" * 161},
        {"colour": "x" * 161},
        {"condition": "x" * 161},
        {"tag": "x" * 201},
        {"search_mode": "fuzzy"},
        {"semantic_sources": ["title"]},
        {"scope": "books"},
        {"category_state": "accepted"},
        {"category_id": "not-a-uuid"},
        {
            "property_filters": [
                {"key": f"property_{index}", "operator": "eq", "value": "x"} for index in range(13)
            ]
        },
        {
            "property_filters": [
                {"key": "brand", "operator": "eq", "value": "Acme"},
                {"key": "brand", "operator": "eq", "value": "Other"},
            ]
        },
        {"property_filters": "[]"},
        {"property_filters": [{"key": "Bad Key", "operator": "eq", "value": "x"}]},
    ],
)
def test_saved_view_query_rejects_invalid_filters(payload: dict[str, object]) -> None:
    with pytest.raises(ValidationError):
        SavedViewQuery.model_validate(payload)
