import runpy
import uuid
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any, cast


class _Rows:
    def __init__(self, rows: list[dict[str, object]]) -> None:
        self.rows = rows

    def mappings(self) -> list[dict[str, object]]:
        return self.rows


class _Connection:
    def __init__(self, legacy_rows: list[dict[str, object]]) -> None:
        self.legacy_rows = legacy_rows
        self.calls: list[tuple[str, dict[str, object] | None]] = []

    def execute(
        self,
        statement: object,
        parameters: dict[str, object] | None = None,
    ) -> _Rows:
        sql = str(statement)
        self.calls.append((sql, parameters))
        return _Rows(self.legacy_rows if "SELECT revision.id" in sql else [])


def test_retired_legacy_projection_backfill_schedules_gc_from_retirement() -> None:
    migration_path = (
        Path(__file__).parents[1]
        / "migrations"
        / "versions"
        / "f2c8a1d4e705_add_atomic_embedding_projection_builds.py"
    )
    namespace = runpy.run_path(str(migration_path))
    backfill = cast(Any, namespace["_backfill_legacy_projection_builds"])
    workspace_id = uuid.uuid4()
    retired_at = datetime.now(UTC) - timedelta(days=4)
    activated_at = retired_at - timedelta(days=30)
    serving_activated_at = datetime.now(UTC) - timedelta(days=2)
    connection = _Connection(
        [
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "active_generation": 3,
                "activated_at": activated_at,
                "retired_at": retired_at,
                "expected_nodes": 7,
            },
            {
                "id": uuid.uuid4(),
                "workspace_id": workspace_id,
                "active_generation": 8,
                "activated_at": serving_activated_at,
                "retired_at": None,
                "expected_nodes": 9,
            },
        ]
    )

    backfill(connection)

    build_calls = [
        (sql, parameters)
        for sql, parameters in connection.calls
        if "INSERT INTO embedding_projection_builds" in sql
    ]
    assert len(build_calls) == 2
    retired_build = build_calls[0][1]
    serving_build = build_calls[1][1]
    assert retired_build is not None and serving_build is not None
    assert retired_build["status"] == "retired"
    assert retired_build["completed_at"] == retired_at
    assert serving_build["status"] == "serving"
    assert serving_build["completed_at"] == serving_activated_at

    gc_calls = [
        (sql, parameters)
        for sql, parameters in connection.calls
        if "INSERT INTO outbox_events" in sql
    ]
    assert len(gc_calls) == 1
    gc_sql, gc_parameters = gc_calls[0]
    assert gc_parameters is not None
    assert gc_parameters["build_id"] == retired_build["id"]
    assert gc_parameters["completed_at"] == retired_at
    assert gc_parameters["event_key"] == f"embedding-gc:{retired_build['id']}"
    assert "INTERVAL '24 hours'" in gc_sql
