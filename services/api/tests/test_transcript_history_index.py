from __future__ import annotations

import importlib.util
from pathlib import Path
from types import ModuleType

from sqlalchemy.dialects import postgresql
from sqlalchemy.schema import CreateIndex

from pandary.db import Base
from pandary.db import models as models

_INDEX_NAME = "ix_node_field_transcript_history"
_PREDICATE = "field_key = 'transcription' AND jsonb_typeof(value) = 'string'"


def _migration_module() -> ModuleType:
    path = (
        Path(__file__).parents[1]
        / "migrations"
        / "versions"
        / "c6e2a9f1b704_add_transcript_history_index.py"
    )
    spec = importlib.util.spec_from_file_location("transcript_history_index_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


class _MigrationOp:
    def __init__(self) -> None:
        self.statements: list[str] = []

    def execute(self, statement: str) -> None:
        self.statements.append(" ".join(statement.split()))


def test_transcript_history_metadata_index_matches_the_bounded_history_query() -> None:
    assert models is not None
    table = Base.metadata.tables["node_field_values"]
    index = next(candidate for candidate in table.indexes if candidate.name == _INDEX_NAME)

    compiled = " ".join(str(CreateIndex(index).compile(dialect=postgresql.dialect())).split())
    assert compiled == (
        "CREATE INDEX ix_node_field_transcript_history ON node_field_values "
        "(workspace_id, node_id, field_key, created_at DESC, id DESC) "
        "WHERE field_key = 'transcription' AND jsonb_typeof(value) = 'string'"
    )


def test_transcript_history_migration_creates_and_reverses_the_metadata_index() -> None:
    migration = _migration_module()
    operation = _MigrationOp()
    migration.__dict__["op"] = operation

    migration.upgrade()
    migration.downgrade()

    assert operation.statements == [
        (
            "CREATE INDEX ix_node_field_transcript_history ON node_field_values "
            "(workspace_id, node_id, field_key, created_at DESC, id DESC) "
            "WHERE field_key = 'transcription' AND jsonb_typeof(value) = 'string'"
        ),
        "DROP INDEX ix_node_field_transcript_history",
    ]
