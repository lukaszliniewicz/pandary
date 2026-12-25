"""Column targets and heading-based suggestions for the import mapping."""

from __future__ import annotations

import re
import unicodedata
from collections.abc import Sequence
from dataclasses import dataclass
from typing import Literal, Protocol

from pandary.imports.values import accepts_unit, is_supported_property, quote_cell

_TARGET_KINDS = (
    "id",
    "code",
    "name",
    "kind",
    "description",
    "place",
    "category",
    "tags",
    "collections",
)
_PROPERTY_KEY = re.compile(r"^[a-z0-9][a-z0-9_-]{0,159}$")
_PARENTHETICAL = re.compile(r"^(.*?)\s*\(([^()]*)\)\s*$")

CORE_SUGGESTIONS = {
    "id": "id",
    "code": "code",
    "name": "name",
    "title": "name",
    "kind": "kind",
    "type": "kind",
    "description": "description",
    "notes": "description",
    "place": "place",
    "location": "place",
    "category": "category",
    "tags": "tags",
    "collections": "collections",
}
RESERVED_HEADINGS = {"created", "updated", "archived", "unreviewed"}


@dataclass(frozen=True, slots=True)
class ColumnTarget:
    kind: Literal[
        "id",
        "code",
        "name",
        "kind",
        "description",
        "place",
        "category",
        "tags",
        "collections",
        "property",
        "unit",
    ]
    key: str | None = None

    @property
    def canonical(self) -> str:
        return f"{self.kind}:{self.key}" if self.key is not None else self.kind


def parse_target(raw: str) -> ColumnTarget:
    value = raw.strip()
    if value in _TARGET_KINDS:
        return ColumnTarget(kind=value)  # type: ignore[arg-type]
    for prefix, kind in (("property:", "property"), ("unit:", "unit")):
        if value.startswith(prefix):
            key = value[len(prefix) :]
            if _PROPERTY_KEY.fullmatch(key):
                return ColumnTarget(kind=kind, key=key)  # type: ignore[arg-type]
            raise ValueError(
                f"Invalid column target {quote_cell(raw)}: a property key must be lowercase "
                "letters, digits, underscores or hyphens."
            )
    raise ValueError(
        f"Unknown column target {quote_cell(raw)}. Use a record target or "
        "property:<key> / unit:<key>."
    )


def normalize_heading(value: str) -> str:
    normalized = unicodedata.normalize("NFKC", value).casefold()
    return "".join(character for character in normalized if character.isalnum())


class _Naming(Protocol):
    @property
    def display_name(self) -> str: ...

    @property
    def stable_key(self) -> str: ...

    @property
    def value_type(self) -> str: ...

    @property
    def value_schema(self) -> dict[str, object]: ...


def _property_candidates(
    raw: str,
    normalized: str,
    properties: Sequence[_Naming],
) -> list[str]:
    exact: list[str] = []
    by_key: list[str] = []
    suffixed: list[str] = []

    parenthetical = _PARENTHETICAL.match(raw.strip())
    if parenthetical is not None:
        prefix, inner = parenthetical.groups()
        inner_key = normalize_heading(inner)
        prefix_key = normalize_heading(prefix)
        for prop in properties:
            key_norm = normalize_heading(prop.stable_key)
            display_norm = normalize_heading(prop.display_name)
            if inner_key != key_norm:
                continue
            if is_supported_property(prop) and prefix_key in {display_norm, key_norm}:
                by_key.append(f"property:{prop.stable_key}")
            elif accepts_unit(prop) and (
                prefix_key in {f"{display_norm}unit", f"{key_norm}unit"}
                or prefix_key in {f"{display_norm}currency", f"{key_norm}currency"}
            ):
                suffixed.append(f"unit:{prop.stable_key}")

    for prop in properties:
        display_norm = normalize_heading(prop.display_name)
        key_norm = normalize_heading(prop.stable_key)
        if not display_norm and not key_norm:
            continue
        if is_supported_property(prop) and normalized in {display_norm, key_norm}:
            exact.append(f"property:{prop.stable_key}")
        elif accepts_unit(prop) and (
            normalized in {f"{display_norm}unit", f"{key_norm}unit"}
            or normalized in {f"{display_norm}currency", f"{key_norm}currency"}
        ):
            suffixed.append(f"unit:{prop.stable_key}")

    candidates = exact or by_key or suffixed
    # Preserve order while removing duplicates from display/key collisions.
    return list(dict.fromkeys(candidates))


def _suggest_one(raw: str, properties: Sequence[_Naming]) -> str | None:
    normalized = normalize_heading(raw)
    if not normalized or normalized in RESERVED_HEADINGS:
        return None
    core = CORE_SUGGESTIONS.get(normalized)
    if core is not None:
        return core
    candidates = _property_candidates(raw, normalized, properties)
    if len(candidates) == 1:
        return candidates[0]
    if len(candidates) > 1:
        # An explicit stable key in brackets or plain form beats a shared display name.
        parenthetical = _PARENTHETICAL.match(raw.strip())
        if parenthetical is not None:
            inner = normalize_heading(parenthetical.group(2))
            for prop in properties:
                if (
                    normalize_heading(prop.stable_key) == inner
                    and f"property:{prop.stable_key}" in candidates
                ):
                    return f"property:{prop.stable_key}"
        for prop in properties:
            if normalize_heading(prop.stable_key) == normalized:
                target = f"property:{prop.stable_key}"
                if target in candidates:
                    return target
    return None


def suggest_targets(
    headings: Sequence[str],
    properties: Sequence[_Naming],
) -> list[str | None]:
    """Suggest one target per heading, never offering the same target twice."""

    used: set[str] = set()
    suggestions: list[str | None] = []
    for heading in headings:
        suggestion = _suggest_one(heading, properties)
        if suggestion is None or suggestion in used:
            suggestions.append(None)
        else:
            used.add(suggestion)
            suggestions.append(suggestion)
    return suggestions


__all__ = [
    "CORE_SUGGESTIONS",
    "RESERVED_HEADINGS",
    "ColumnTarget",
    "normalize_heading",
    "parse_target",
    "suggest_targets",
]
