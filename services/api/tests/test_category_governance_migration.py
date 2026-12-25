import importlib.util
from pathlib import Path
from types import ModuleType


class _RecordingOperations:
    def __init__(self) -> None:
        self.sql: list[str] = []

    def execute(self, statement: object) -> None:
        self.sql.append(str(statement))

    def __getattr__(self, _name: str):
        return lambda *args, **kwargs: None


def _migration_module() -> ModuleType:
    path = (
        Path(__file__).parents[1]
        / "migrations"
        / "versions"
        / "c8a4e2d1b609_add_category_governance.py"
    )
    spec = importlib.util.spec_from_file_location("category_governance_migration", path)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_category_fts_migration_rebuilds_vectors_on_upgrade_and_downgrade() -> None:
    migration = _migration_module()
    operations = _RecordingOperations()
    migration.op = operations

    migration.upgrade()

    assert any(
        "UPDATE catalogue_documents SET taxonomy_paths = taxonomy_paths" in statement
        for statement in operations.sql
    )
    assert any(
        "UPDATE OF title, description, evidence_text, taxonomy_paths" in statement
        for statement in operations.sql
    )

    operations.sql.clear()
    migration.downgrade()

    assert any(
        "UPDATE catalogue_documents SET title = title" in statement for statement in operations.sql
    )
    assert all(
        "UPDATE catalogue_documents SET taxonomy_paths = taxonomy_paths" not in statement
        for statement in operations.sql
    )
    assert any(
        "UPDATE OF title, description, evidence_text, attributes" in statement
        for statement in operations.sql
    )
