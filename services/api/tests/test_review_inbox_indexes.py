from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

import sqlalchemy as sa

from pandary.db import Base
from pandary.db import models as models

_CURRENT_PROPOSED_INDEXES = {
    "node_field_values": "ix_node_field_pending_review_nodes",
    "node_attribute_values": "ix_node_attribute_pending_review_nodes",
    "node_taxon_values": "ix_node_taxon_pending_review_nodes",
    "node_book_bindings": "ix_node_book_binding_pending_review_nodes",
    "node_decomposition_proposals": "ix_node_decomposition_pending_review_nodes",
}
_TAG_INDEX = {"node_tags": "ix_node_tag_pending_review_nodes"}


def _migration_module() -> ModuleType:
    path = (
        Path(__file__).parents[1]
        / "migrations"
        / "versions"
        / "d1e6c8a7b495_add_pending_review_count_indexes.py"
    )
    spec = importlib.util.spec_from_file_location("review_inbox_indexes_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _MigrationOp:
    def __init__(self) -> None:
        self.created: list[tuple[str, str, tuple[str, ...], str]] = []
        self.dropped: list[tuple[str, str]] = []

    def create_index(
        self,
        name: str,
        table_name: str,
        columns: list[str],
        *,
        unique: bool,
        postgresql_where: sa.TextClause,
    ) -> None:
        assert unique is False
        self.created.append((name, table_name, tuple(columns), postgresql_where.text))

    def drop_index(self, name: str, *, table_name: str) -> None:
        self.dropped.append((name, table_name))


def _index_predicate(index: sa.Index) -> str:
    predicate = index.dialect_options["postgresql"].get("where")
    assert isinstance(predicate, sa.TextClause)
    return predicate.text


def test_pending_review_count_indexes_match_the_review_count_predicates() -> None:
    assert models is not None
    for table_name, index_name in _CURRENT_PROPOSED_INDEXES.items():
        table = Base.metadata.tables[table_name]
        index = next(candidate for candidate in table.indexes if candidate.name == index_name)
        assert tuple(column.name for column in index.columns) == ("workspace_id", "node_id")
        assert _index_predicate(index) == "is_current AND review_state = 'proposed'"

    for table_name, index_name in _TAG_INDEX.items():
        table = Base.metadata.tables[table_name]
        index = next(candidate for candidate in table.indexes if candidate.name == index_name)
        assert tuple(column.name for column in index.columns) == ("workspace_id", "node_id")
        assert _index_predicate(index) == "review_state = 'proposed'"


def test_pending_review_count_migration_creates_and_reverses_every_index() -> None:
    migration = _migration_module()
    operation = _MigrationOp()
    migration.op = operation

    migration.upgrade()

    expected = {
        (
            index_name,
            table_name,
            ("workspace_id", "node_id"),
            "is_current AND review_state = 'proposed'",
        )
        for table_name, index_name in _CURRENT_PROPOSED_INDEXES.items()
    }
    expected.add(
        (
            "ix_node_tag_pending_review_nodes",
            "node_tags",
            ("workspace_id", "node_id"),
            "review_state = 'proposed'",
        )
    )
    assert set(operation.created) == expected

    migration.downgrade()

    assert set(operation.dropped) == {
        (name, table_name) for name, table_name, _columns, _predicate in operation.created
    }
