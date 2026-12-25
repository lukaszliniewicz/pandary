"""Schema revision contract shared by runtime readiness and database verification."""

from __future__ import annotations

EXPECTED_DATABASE_REVISION = "d8e1a6f3c072"


def database_revision_is_current(revision: str | None) -> bool:
    """Return whether an Alembic revision is the single supported schema head."""
    return revision == EXPECTED_DATABASE_REVISION
