from __future__ import annotations

import copy
import json

from pandary.api.focus_review import (
    _NODE_DESCRIPTION_MAX_BYTES,
    _NODE_PROPERTIES_MAX_BYTES,
    _PROPERTIES_MAX_ITEMS,
    _RAW_USER_TEXT_MAX_BYTES,
    _bounded_properties,
    _bounded_text,
)


def test_focus_review_text_previews_are_utf8_bounded_without_mutating_input() -> None:
    hostile_text = "🚀" * 10_000

    raw_preview, raw_truncated = _bounded_text(
        hostile_text,
        max_bytes=_RAW_USER_TEXT_MAX_BYTES,
    )
    description_preview, description_truncated = _bounded_text(
        hostile_text,
        max_bytes=_NODE_DESCRIPTION_MAX_BYTES,
    )

    assert raw_truncated and description_truncated
    assert raw_preview is not None and len(raw_preview.encode("utf-8")) <= _RAW_USER_TEXT_MAX_BYTES
    assert (
        description_preview is not None
        and len(description_preview.encode("utf-8")) <= _NODE_DESCRIPTION_MAX_BYTES
    )
    assert hostile_text == "🚀" * 10_000


def test_focus_review_properties_preview_is_fixed_bounded_and_non_mutating() -> None:
    hostile_properties: dict[str, object] = {
        f"property-{index:04d}": {
            "text": "x" * 10_000,
            "nested": [{"deeper": ["y" * 10_000] * 100}] * 100,
        }
        for index in range(100)
    }
    original = copy.deepcopy(hostile_properties)

    preview, truncated = _bounded_properties(hostile_properties)
    encoded = json.dumps(
        preview,
        ensure_ascii=False,
        allow_nan=False,
        separators=(",", ":"),
        sort_keys=True,
    ).encode("utf-8")

    assert truncated
    assert len(encoded) <= _NODE_PROPERTIES_MAX_BYTES
    assert len(preview) <= _PROPERTIES_MAX_ITEMS
    assert hostile_properties == original


def test_fifty_focus_slide_previews_have_a_fixed_response_budget() -> None:
    hostile_text = "ż" * 10_000
    hostile_properties = {str(index): hostile_text for index in range(100)}
    raw_preview, _ = _bounded_text(hostile_text, max_bytes=_RAW_USER_TEXT_MAX_BYTES)
    description_preview, _ = _bounded_text(hostile_text, max_bytes=_NODE_DESCRIPTION_MAX_BYTES)
    properties_preview, _ = _bounded_properties(hostile_properties)
    payload = [
        {
            "raw_user_text": raw_preview,
            "node_description": description_preview,
            "node_properties": properties_preview,
        }
        for _ in range(50)
    ]

    assert len(json.dumps(payload, ensure_ascii=False).encode("utf-8")) <= 50 * 12_000
