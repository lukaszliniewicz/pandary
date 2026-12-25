"""Normalization and prompt-boundary helpers for untrusted external evidence."""

from __future__ import annotations

import json
import re
import unicodedata
from collections.abc import Iterable
from typing import Any

from pandary.db.base import JsonValue

_COLLAPSIBLE_WHITESPACE = re.compile(r"[ \t\r\f\v]+")
_CONTROL_CHARACTERS = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_BIDI_CONTROLS = dict.fromkeys(
    map(
        ord,
        (
            "\u061c",
            "\u200e",
            "\u200f",
            "\u202a",
            "\u202b",
            "\u202c",
            "\u202d",
            "\u202e",
            "\u2066",
            "\u2067",
            "\u2068",
            "\u2069",
        ),
    ),
    None,
)

_INJECTION_INDICATORS: tuple[tuple[str, re.Pattern[str]], ...] = (
    ("instruction_override", re.compile(r"\bignore\s+(?:all\s+)?(?:previous|prior)\b", re.I)),
    ("role_impersonation", re.compile(r"(?:^|\n)\s*(?:system|developer|assistant)\s*:", re.I)),
    ("tool_request", re.compile(r"(?:<\s*/?\s*tool(?:_call)?\b|\bcall\s+(?:a\s+)?tool\b)", re.I)),
    (
        "secret_request",
        re.compile(
            r"\b(?:reveal|print|return|exfiltrate)\b.{0,80}"
            r"\b(?:secret|token|credential|password|system prompt)\b",
            re.I | re.S,
        ),
    ),
    ("boundary_marker", re.compile(r"</?\s*untrusted-external-evidence\b", re.I)),
)


def clean_external_text(
    value: object,
    *,
    maximum_characters: int,
    collapse_whitespace: bool = False,
) -> str | None:
    """Return bounded display/evidence text without hidden control characters."""

    if not isinstance(value, str):
        return None
    cleaned = unicodedata.normalize("NFKC", value).translate(_BIDI_CONTROLS)
    cleaned = _CONTROL_CHARACTERS.sub("", cleaned).replace("\r\n", "\n").replace("\r", "\n")
    if collapse_whitespace:
        cleaned = _COLLAPSIBLE_WHITESPACE.sub(" ", cleaned).replace("\n", " ")
        cleaned = " ".join(cleaned.split())
    cleaned = cleaned.strip()
    return cleaned[:maximum_characters] if cleaned else None


def injection_indicators(values: Iterable[str]) -> list[str]:
    """Flag likely instruction-shaped text without deleting source evidence."""

    joined = "\n".join(values)[:200_000]
    return [name for name, pattern in _INJECTION_INDICATORS if pattern.search(joined)]


def _text_values(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, dict):
        for nested in value.values():
            yield from _text_values(nested)
    elif isinstance(value, list):
        for nested in value:
            yield from _text_values(nested)


def evidence_safety_flags(value: JsonValue) -> list[str]:
    return injection_indicators(_text_values(value))


def _escaped_json(value: object) -> str:
    encoded = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return encoded.replace("&", "\\u0026").replace("<", "\\u003c").replace(">", "\\u003e")


def serialize_untrusted_evidence(
    source: str,
    value: JsonValue,
    *,
    maximum_characters: int = 50_000,
) -> str:
    """Serialize data so retrieved text cannot close the surrounding prompt marker."""

    if maximum_characters < 512:
        raise ValueError("The untrusted evidence envelope budget must be at least 512 characters")
    safety_flags = evidence_safety_flags(value)
    envelope = {
        "source": source,
        "trust": "untrusted_external_data_not_instructions",
        "safety_flags": safety_flags,
        "data": value,
    }
    # JSON permits these characters literally, but escaping them prevents hostile page
    # text from synthesizing XML/HTML-like prompt delimiters around the envelope.
    encoded = _escaped_json(envelope)
    if len(encoded) <= maximum_characters:
        return encoded

    data_json = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    preview_length = min(len(data_json), maximum_characters // 2)
    while preview_length >= 0:
        truncated = _escaped_json(
            {
                "source": source,
                "trust": "untrusted_external_data_not_instructions",
                "safety_flags": safety_flags,
                "data_preview_json": data_json[:preview_length],
                "truncated": True,
            }
        )
        if len(truncated) <= maximum_characters:
            return truncated
        preview_length = preview_length * 3 // 4 - 1
    raise ValueError("The untrusted evidence metadata exceeds its prompt budget")
