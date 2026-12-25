from __future__ import annotations

from pathlib import Path

from alembic.config import Config
from alembic.script import ScriptDirectory

from pandary.db.revision import EXPECTED_DATABASE_REVISION, database_revision_is_current


def test_database_revision_helper_accepts_only_the_expected_revision() -> None:
    assert database_revision_is_current(EXPECTED_DATABASE_REVISION)
    assert not database_revision_is_current(None)
    assert not database_revision_is_current("not-the-schema-head")


def test_expected_database_revision_is_the_only_alembic_head() -> None:
    repository_root = Path(__file__).resolve().parents[3]
    config = Config(str(repository_root / "services/api/alembic.ini"))

    assert ScriptDirectory.from_config(config).get_heads() == [EXPECTED_DATABASE_REVISION]
