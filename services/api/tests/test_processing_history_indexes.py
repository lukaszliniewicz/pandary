from __future__ import annotations

import importlib.util
import re
from pathlib import Path
from types import ModuleType

import sqlalchemy as sa

import pandary.db.models as models
from pandary.db import Base

_MIGRATION_FILE = "e4b8c2a9d713_add_jobs_and_history_indexes.py"


def _migration_module() -> ModuleType:
    path = Path(__file__).parents[1] / "migrations" / "versions" / _MIGRATION_FILE
    spec = importlib.util.spec_from_file_location("jobs_history_indexes_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _MigrationOp:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def execute(self, statement: str) -> None:
        self.statements.append(" ".join(statement.split()))


def _index(table_name: str, index_name: str) -> sa.Index:
    table = Base.metadata.tables[table_name]
    return next(candidate for candidate in table.indexes if candidate.name == index_name)


def test_model_has_workspace_job_indexes_and_rerun_history_predicate() -> None:
    assert models is not None
    for table_name, index_name in (
        ("processing_runs", "ix_processing_runs_workspace_created_at"),
        ("outbox_events", "ix_outbox_events_workspace_created_at"),
    ):
        index = _index(table_name, index_name)
        assert [str(expression) for expression in index.expressions] == [
            f"{table_name}.workspace_id",
            "created_at DESC",
            "id DESC",
        ]
        assert index.dialect_options["postgresql"].get("where") is None

    history = _index("processing_runs", "ix_processing_runs_focus_review_latest")
    predicate = history.dialect_options["postgresql"].get("where")
    assert isinstance(predicate, sa.TextClause)
    assert predicate.text == (
        "observation_id IS NOT NULL "
        "AND input_manifest ->> 'source' IN ('ingestion', 'node_process', 'rerun')"
    )


def test_migration_creates_job_indexes_and_reverses_the_rerun_predicate() -> None:
    migration = _migration_module()
    operation = _MigrationOp()
    migration.op = operation

    migration.upgrade()
    upgrade_sql = "\n".join(operation.statements)
    assert re.search(
        r"CREATE INDEX ix_outbox_events_workspace_created_at\s+"
        r"ON outbox_events \(workspace_id, created_at DESC, id DESC\)",
        upgrade_sql,
    )
    assert re.search(
        r"CREATE INDEX ix_processing_runs_workspace_created_at\s+"
        r"ON processing_runs \(workspace_id, created_at DESC, id DESC\)",
        upgrade_sql,
    )
    assert "DROP INDEX ix_processing_runs_focus_review_latest" in upgrade_sql
    assert (
        "CREATE INDEX ix_processing_runs_focus_review_latest" in upgrade_sql
        and "IN ('ingestion', 'node_process', 'rerun')" in upgrade_sql
    )

    operation.statements.clear()
    migration.downgrade()
    downgrade_sql = "\n".join(operation.statements)
    assert "DROP INDEX ix_outbox_events_workspace_created_at" in downgrade_sql
    assert "DROP INDEX ix_processing_runs_workspace_created_at" in downgrade_sql
    assert "IN ('ingestion', 'node_process')" in downgrade_sql
    assert "IN ('ingestion', 'node_process', 'rerun')" not in downgrade_sql
