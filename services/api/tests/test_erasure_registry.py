"""Every model table must have exactly one erasure decision."""

from __future__ import annotations

import pandary.db.models  # noqa: F401  (registers every model)
from pandary.db.base import Base
from pandary.domain.erasure_registry import (
    ERASURE_REGISTRY,
    Blank,
    Delete,
    Keep,
)


def test_every_model_table_has_one_erasure_decision() -> None:
    model_tables = set(Base.metadata.tables)
    registry_tables = set(ERASURE_REGISTRY)

    assert model_tables - registry_tables == set(), "tables without an erasure decision"
    assert registry_tables - model_tables == set(), "decisions for tables that do not exist"


def test_blank_columns_exist_on_their_table() -> None:
    for table_name, action in ERASURE_REGISTRY.items():
        if not isinstance(action, Blank):
            continue
        columns = {column.name for column in Base.metadata.tables[table_name].columns}
        missing = set(action.columns) - columns
        assert missing == set(), f"{table_name} blanks unknown columns {sorted(missing)}"
        assert len(set(action.columns)) == len(action.columns), (
            f"{table_name} lists a blank column twice"
        )


def test_keep_entries_explain_themselves() -> None:
    for table_name, action in ERASURE_REGISTRY.items():
        if isinstance(action, Keep):
            assert action.reason.strip(), f"{table_name} keeps rows without a reason"
        if isinstance(action, Delete):
            assert isinstance(action.note, str)
