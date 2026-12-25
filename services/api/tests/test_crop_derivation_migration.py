from __future__ import annotations

import importlib.util
from pathlib import Path
from typing import Protocol, cast

import sqlalchemy as sa

from pandary.db.models.catalogue import MediaAsset


class _MigrationModule(Protocol):
    op: object

    def upgrade(self) -> None: ...

    def downgrade(self) -> None: ...


def _migration_module() -> _MigrationModule:
    path = (
        Path(__file__).parents[1]
        / "migrations"
        / "versions"
        / "c3e2a4b5d608_add_media_crop_derivation_identity.py"
    )
    spec = importlib.util.spec_from_file_location("crop_derivation_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return cast(_MigrationModule, module)


class _MigrationOp:
    def __init__(self) -> None:
        self.added_column: sa.Column[object] | None = None
        self.dropped_constraints: list[tuple[str, str, str]] = []
        self.created_index: tuple[str, str, list[str], bool, str] | None = None
        self.created_indexes: list[tuple[str, str, list[str], bool, str]] = []
        self.dropped_index: tuple[str, str] | None = None
        self.dropped_indexes: list[tuple[str, str]] = []
        self.created_constraints: list[tuple[str, str, list[str]]] = []
        self.dropped_column: tuple[str, str] | None = None
        self.executed: list[str] = []

    def add_column(self, table_name: str, column: sa.Column[object]) -> None:
        assert table_name == "media_assets"
        self.added_column = column

    def create_index(
        self,
        name: str,
        table_name: str,
        columns: list[str],
        *,
        unique: bool,
        postgresql_where: sa.TextClause,
    ) -> None:
        result = (name, table_name, columns, unique, str(postgresql_where))
        self.created_index = result
        self.created_indexes.append(result)

    def drop_constraint(self, name: str, table_name: str, *, type_: str) -> None:
        self.dropped_constraints.append((name, table_name, type_))

    def drop_index(self, name: str, *, table_name: str) -> None:
        self.dropped_index = (name, table_name)
        self.dropped_indexes.append((name, table_name))

    def create_unique_constraint(self, name: str, table_name: str, columns: list[str]) -> None:
        self.created_constraints.append((name, table_name, columns))

    def drop_column(self, table_name: str, column_name: str) -> None:
        self.dropped_column = (table_name, column_name)

    def execute(self, statement: str) -> None:
        self.executed.append(statement)


def test_derivation_key_model_and_migration_contract() -> None:
    table = cast(sa.Table, MediaAsset.__table__)
    column = table.c.derivation_key
    index = next(
        index for index in table.indexes if index.name == "uq_media_assets_workspace_derivation_key"
    )
    assert column.nullable is True
    assert index.unique is True
    assert str(index.dialect_options["postgresql"]["where"]) == "derivation_key IS NOT NULL"
    original_index = next(
        index
        for index in table.indexes
        if index.name == "uq_media_assets_workspace_original_sha256"
    )
    assert original_index.unique is True
    assert str(original_index.dialect_options["postgresql"]["where"]) == (
        "original_asset_id IS NULL"
    )

    migration = _migration_module()
    operations = _MigrationOp()
    migration.op = operations
    migration.upgrade()
    assert operations.added_column is not None
    assert operations.added_column.name == "derivation_key"
    assert operations.added_column.nullable is True
    assert operations.dropped_constraints == [
        ("uq_media_assets_workspace_id_sha256", "media_assets", "unique"),
        ("uq_media_assets_storage_key", "media_assets", "unique"),
    ]
    assert operations.created_indexes == [
        (
            "uq_media_assets_workspace_original_sha256",
            "media_assets",
            ["workspace_id", "sha256"],
            True,
            "original_asset_id IS NULL",
        ),
        (
            "uq_media_assets_workspace_derivation_key",
            "media_assets",
            ["workspace_id", "derivation_key"],
            True,
            "derivation_key IS NOT NULL",
        ),
    ]

    migration.downgrade()
    assert (
        "cannot downgrade media crop derivation migration while crop derivatives exist"
        in (operations.executed[1])
    )
    assert "WHERE derivation_key IS NOT NULL" in operations.executed[1]
    assert operations.dropped_indexes == [
        ("uq_media_assets_workspace_derivation_key", "media_assets"),
        ("uq_media_assets_workspace_original_sha256", "media_assets"),
    ]
    assert operations.created_constraints == [
        ("uq_media_assets_workspace_id_sha256", "media_assets", ["workspace_id", "sha256"]),
        ("uq_media_assets_storage_key", "media_assets", ["storage_key"]),
    ]
    assert operations.dropped_column == ("media_assets", "derivation_key")
