# Pandary API

FastAPI service and domain package for Pandary. The package targets CPython 3.14 and
keeps model providers, catalogue sources, search readers, storage, queues, and media
behind explicit application interfaces.

Prerequisites: Python 3.14 with the locked workspace dependencies
(`uv sync --locked --all-packages` from the repository root), a reachable
PostgreSQL database with the `pgvector` extension, and its connection URL in
`PANDARY_DATABASE_URL` (environment or the repository-root `.env`).

From the repository root, apply the schema with:

    uv run --locked --all-packages alembic -c services/api/alembic.ini upgrade head

Run the complete PostgreSQL/pgvector migration and integration gate on Linux with
Docker. The wrapper starts a PostgreSQL-only Compose project with a
unique project name, non-default loopback port, and disposable database, then removes
only the resources it created:

    ./scripts/run-postgres-integration.sh

Pass pytest arguments to run only those tests against a fresh disposable database
while you work, for example
`./scripts/run-postgres-integration.sh -m integration services/api/tests/integration/test_media.py`.
That run is not the gate. Tests marked `migration_slot` also need
`PANDARY_MIGRATION_SLOT=yes` and a database of their own.

The shared verifier intentionally does not manage containers. It rejects remote,
default, or non-disposable database targets and requires both application and test
URLs to be the same loopback database. It first runs the `migration_slot` tests, which
rewind the schema and so need the database empty and to themselves, then the remaining
integration tests; any skipped test fails the gate. Invoke it directly only for an
already-running, freshly created disposable database:

    export PANDARY_DISPOSABLE_DATABASE=yes
    export PANDARY_DATABASE_URL=postgresql+psycopg://pandary_integration:...@127.0.0.1:55432/pandary_integration_local
    export PANDARY_TEST_DATABASE_URL="$PANDARY_DATABASE_URL"
    ./scripts/verify-postgres.sh

Run migrations and PostgreSQL/pgvector integration tests only against a database made
for them. Verify upgrade-to-head and `alembic check`; do
not point tests at a live or shared database.
