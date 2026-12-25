from __future__ import annotations

import json
from functools import cache
from importlib.resources import files
from typing import Any


@cache
def load_catalog() -> dict[str, Any]:
    """Load the bundled catalogue once; callers must treat the cached value as read-only."""

    resource = files(__package__).joinpath("data/catalog-v1.json")
    with resource.open("r", encoding="utf-8") as stream:
        value = json.load(stream)
    if not isinstance(value, dict):
        raise RuntimeError("The bundled printer catalogue is not a JSON object")
    return value


__all__ = ["load_catalog"]
