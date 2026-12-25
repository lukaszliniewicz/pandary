from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType
from typing import Any, cast

import sqlalchemy as sa

from pandary.db import Base
from pandary.db import models as models


def _migration_module() -> ModuleType:
    path = (
        Path(__file__).parents[1]
        / "migrations"
        / "versions"
        / "b2f7c1d8e409_add_focus_review_inbox_indexes.py"
    )
    spec = importlib.util.spec_from_file_location("focus_review_snapshot_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _MigrationOp:
    def __init__(self) -> None:
        self.added: list[tuple[str, sa.Column[object]]] = []
        self.altered: list[tuple[str, str, dict[str, object]]] = []
        self.dropped_columns: list[tuple[str, str]] = []
        self.executed: list[str] = []
        self.created: list[str] = []
        self.dropped_indexes: list[str] = []

    def add_column(self, table_name: str, column: sa.Column[object]) -> None:
        self.added.append((table_name, column))

    def alter_column(
        self,
        table_name: str,
        column_name: str,
        **kwargs: object,
    ) -> None:
        self.altered.append((table_name, column_name, kwargs))

    def drop_column(self, table_name: str, column_name: str) -> None:
        self.dropped_columns.append((table_name, column_name))

    def execute(self, statement: str) -> None:
        self.executed.append(statement)

    def create_index(self, name: str, *_args: object, **_kwargs: object) -> None:
        self.created.append(name)

    def drop_index(self, name: str, **_kwargs: object) -> None:
        self.dropped_indexes.append(name)


def _server_default_text(column: sa.Column[object]) -> str:
    assert column.server_default is not None
    return str(cast(Any, column.server_default).arg)


def test_focus_review_snapshot_columns_match_model_defaults() -> None:
    assert models is not None
    for table_name in ("observations", "observation_node_links"):
        column = Base.metadata.tables[table_name].c.insert_xid
        assert isinstance(column.type, sa.String)
        assert column.type.length == 20
        assert column.nullable
        assert column.server_default is not None
        assert _server_default_text(column) == "pg_current_xact_id()::text"


def test_focus_review_snapshot_migration_adds_and_reverses_insert_xids() -> None:
    migration = _migration_module()
    operation = _MigrationOp()
    migration.__dict__["op"] = operation

    migration.upgrade()

    assert [(table, column.name) for table, column in operation.added] == [
        ("observations", "insert_xid"),
        ("observation_node_links", "insert_xid"),
    ]
    assert all(column.nullable for _table, column in operation.added)
    assert all(column.server_default is None for _table, column in operation.added)
    assert [
        (table, column, str(cast(Any, kwargs["server_default"])))
        for table, column, kwargs in operation.altered
    ] == [
        ("observations", "insert_xid", "pg_current_xact_id()::text"),
        ("observation_node_links", "insert_xid", "pg_current_xact_id()::text"),
    ]

    migration.downgrade()

    assert operation.dropped_columns == [
        ("observation_node_links", "insert_xid"),
        ("observations", "insert_xid"),
    ]
