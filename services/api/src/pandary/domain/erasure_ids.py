"""Id lists as one array parameter.

PostgreSQL has a hard limit on bound parameters (65,535).  A plan for a large
Trash would exceed it if every id were a separate parameter, so collections are
passed as one array and compared with ``= ANY`` or ``<> ALL``.
"""

from __future__ import annotations

import uuid
from collections.abc import Iterable
from typing import Any

from sqlalchemy import Text, all_, any_, bindparam
from sqlalchemy.dialects.postgresql import ARRAY, UUID


def any_id(column: Any, values: Iterable[uuid.UUID]) -> Any:
    return column == any_(
        bindparam(None, list(values), type_=ARRAY(UUID(as_uuid=True)), unique=True)
    )


def all_id(column: Any, values: Iterable[uuid.UUID]) -> Any:
    return column != all_(
        bindparam(None, list(values), type_=ARRAY(UUID(as_uuid=True)), unique=True)
    )


def any_text(column: Any, values: Iterable[str]) -> Any:
    return column == any_(bindparam(None, list(values), type_=ARRAY(Text()), unique=True))


__all__ = ["all_id", "any_id", "any_text"]
