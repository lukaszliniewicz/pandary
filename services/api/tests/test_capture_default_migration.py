import importlib.util
from pathlib import Path
from types import ModuleType

import pytest
import sqlalchemy as sa


def _migration_module() -> ModuleType:
    path = (
        Path(__file__).parents[1]
        / "migrations"
        / "versions"
        / "e9f4a2c7b613_add_capture_default_processing_profile.py"
    )
    spec = importlib.util.spec_from_file_location("capture_default_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _MigrationOp:
    def __init__(self, connection: sa.Connection) -> None:
        self.connection = connection

    def add_column(self, _table_name: str, _column: sa.Column[object]) -> None:
        self.connection.execute(
            sa.text(
                "ALTER TABLE processing_profiles "
                "ADD COLUMN is_capture_default BOOLEAN NOT NULL DEFAULT false"
            )
        )

    def execute(self, statement: str) -> None:
        self.connection.execute(sa.text(statement))

    def create_index(
        self,
        name: str,
        table_name: str,
        columns: list[str],
        *,
        unique: bool,
        postgresql_where: sa.TextClause,
    ) -> None:
        assert unique is True
        assert columns == ["workspace_id"]
        self.connection.execute(
            sa.text(
                f"CREATE UNIQUE INDEX {name} ON {table_name} ({columns[0]}) "
                f"WHERE {postgresql_where.text}"
            )
        )


def test_capture_default_backfill_prefers_fast_capture_then_earliest_active_profile() -> None:
    engine = sa.create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(
            sa.text(
                "CREATE TABLE processing_profiles ("
                "id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, stable_key TEXT NOT NULL, "
                "created_at TEXT NOT NULL)"
            )
        )
        connection.execute(
            sa.text(
                "CREATE TABLE processing_profile_revisions ("
                "id TEXT PRIMARY KEY, workspace_id TEXT NOT NULL, profile_id TEXT NOT NULL, "
                "lifecycle_state TEXT NOT NULL)"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO processing_profiles (id, workspace_id, stable_key, created_at) VALUES "
                "('first', 'workspace-one', 'forensic_capture', '2026-08-01T00:00:00Z'), "
                "('fast', 'workspace-one', 'fast_capture', '2026-08-03T00:00:00Z'), "
                "('early', 'workspace-two', 'other', '2026-08-01T00:00:00Z'), "
                "('late', 'workspace-two', 'other_late', '2026-08-02T00:00:00Z'), "
                "('inactive', 'workspace-three', 'fast_capture', '2026-08-01T00:00:00Z')"
            )
        )
        connection.execute(
            sa.text(
                "INSERT INTO processing_profile_revisions "
                "(id, workspace_id, profile_id, lifecycle_state) VALUES "
                "('r-first', 'workspace-one', 'first', 'active'), "
                "('r-fast', 'workspace-one', 'fast', 'active'), "
                "('r-early', 'workspace-two', 'early', 'active'), "
                "('r-late', 'workspace-two', 'late', 'active'), "
                "('r-inactive', 'workspace-three', 'inactive', 'retired')"
            )
        )
        migration = _migration_module()
        migration.op = _MigrationOp(connection)

        migration.upgrade()

        selected = dict(
            connection.execute(
                sa.text(
                    "SELECT workspace_id, id FROM processing_profiles "
                    "WHERE is_capture_default = true ORDER BY workspace_id"
                )
            ).all()
        )
        assert selected == {"workspace-one": "fast", "workspace-two": "early"}
        with pytest.raises(sa.exc.IntegrityError):
            connection.execute(
                sa.text(
                    "UPDATE processing_profiles SET is_capture_default = true WHERE id = 'late'"
                )
            )
