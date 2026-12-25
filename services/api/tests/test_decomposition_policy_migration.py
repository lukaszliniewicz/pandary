from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Protocol, cast

import sqlalchemy as sa

from pandary.db.models.processing import ProcessingProfileRevision


class _MigrationModule(Protocol):
    op: object

    def upgrade(self) -> None: ...

    def downgrade(self) -> None: ...


def _migration_module() -> _MigrationModule:
    path = (
        Path(__file__).parents[1]
        / "migrations"
        / "versions"
        / "a8d4f1c6e207_add_processing_profile_decomposition_policy.py"
    )
    spec = importlib.util.spec_from_file_location("decomposition_policy_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast(_MigrationModule, module)


class _MigrationOp:
    def __init__(self) -> None:
        self.added_column: sa.Column[object] | None = None
        self.created_constraint: tuple[str, str, str] | None = None
        self.dropped_constraint: tuple[str, str, str] | None = None
        self.dropped_column: tuple[str, str] | None = None

    def f(self, name: str) -> str:
        return name

    def add_column(self, table_name: str, column: sa.Column[object]) -> None:
        assert table_name == "processing_profile_revisions"
        self.added_column = column

    def create_check_constraint(self, name: str, table_name: str, condition: str) -> None:
        self.created_constraint = (name, table_name, condition)

    def drop_constraint(self, name: str, table_name: str, *, type_: str) -> None:
        self.dropped_constraint = (name, table_name, type_)

    def drop_column(self, table_name: str, column_name: str) -> None:
        self.dropped_column = (table_name, column_name)


def test_processing_profile_decomposition_policy_has_default_and_check_contract() -> None:
    table = cast(sa.Table, ProcessingProfileRevision.__table__)
    column = table.c.decomposition_policy
    checks = {
        constraint.name: str(constraint.sqltext)
        for constraint in table.constraints
        if isinstance(constraint, sa.CheckConstraint)
    }

    assert column.nullable is False
    assert column.server_default is not None
    model_server_default = cast(sa.DefaultClause, column.server_default)
    assert model_server_default.arg == "suggest"
    assert checks["ck_processing_profile_revisions_processing_profile_decomposition_policy"] == (
        "decomposition_policy IN ('off', 'suggest')"
    )


def test_processing_profile_decomposition_policy_migration_adds_and_removes_contract() -> None:
    migration = _migration_module()
    operations = _MigrationOp()
    migration.op = operations

    migration.upgrade()

    assert operations.added_column is not None
    assert operations.added_column.name == "decomposition_policy"
    assert operations.added_column.nullable is False
    assert operations.added_column.server_default is not None
    server_default = cast(sa.DefaultClause, operations.added_column.server_default)
    assert server_default.arg == "suggest"
    assert operations.created_constraint == (
        "ck_processing_profile_revisions_processing_profile_decomposition_policy",
        "processing_profile_revisions",
        "decomposition_policy IN ('off', 'suggest')",
    )

    migration.downgrade()

    assert operations.dropped_constraint == (
        "ck_processing_profile_revisions_processing_profile_decomposition_policy",
        "processing_profile_revisions",
        "check",
    )
    assert operations.dropped_column == ("processing_profile_revisions", "decomposition_policy")
