#!/usr/bin/env sh
# Verify a disposable PostgreSQL/pgvector database without managing its lifecycle.
set -eu

repository_root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
cd "$repository_root"

fail() {
    printf '%s\n' "error: $*" >&2
    exit 1
}

require_environment() {
    variable_name=$1
    variable_value=$2
    [ -n "$variable_value" ] || fail "$variable_name must be set"
}

require_environment PANDARY_DATABASE_URL "${PANDARY_DATABASE_URL:-}"
require_environment PANDARY_TEST_DATABASE_URL "${PANDARY_TEST_DATABASE_URL:-}"

[ "${PANDARY_DISPOSABLE_DATABASE:-}" = "yes" ] || fail \
    "set PANDARY_DISPOSABLE_DATABASE=yes to confirm this database is disposable"
[ "$PANDARY_DATABASE_URL" = "$PANDARY_TEST_DATABASE_URL" ] || fail \
    "PANDARY_DATABASE_URL and PANDARY_TEST_DATABASE_URL must be identical"

command -v python3 >/dev/null 2>&1 || fail "python3 is required for database safety checks"
python3 - <<'PY'
from __future__ import annotations

import os
import re
import sys
from ipaddress import ip_address
from urllib.parse import unquote, urlsplit


def fail(message: str) -> None:
    print(f"error: refusing database target: {message}", file=sys.stderr)
    raise SystemExit(1)


value = os.environ["PANDARY_DATABASE_URL"]
parsed = urlsplit(value)
if parsed.scheme not in {"postgresql", "postgresql+psycopg"}:
    fail("URL must use a PostgreSQL scheme")
if parsed.query or parsed.fragment:
    fail("query parameters and fragments are not allowed")
try:
    host = ip_address(parsed.hostname or "")
except ValueError:
    fail("host must be a literal loopback address")
if not host.is_loopback:
    fail("host must be a literal loopback address")
try:
    port = parsed.port
except ValueError:
    fail("port is invalid")
if port is None:
    fail("an explicit port is required")
if port == 5432:
    fail("the default PostgreSQL port is not allowed")
if parsed.username != "pandary_integration" or not parsed.password:
    fail("user must be pandary_integration with a non-empty password")

database_name = unquote(parsed.path.removeprefix("/"))
if parsed.path != f"/{database_name}" or re.fullmatch(
    r"pandary_integration_[a-z0-9_]{2,63}", database_name
) is None:
    fail("database name must match pandary_integration_<disposable-suffix>")
PY

command -v uv >/dev/null 2>&1 || fail "uv is required; run scripts/bootstrap-linux.sh first"

expected_revision=$(uv run --all-packages python - <<'PY'
from pandary.db.revision import EXPECTED_DATABASE_REVISION

print(EXPECTED_DATABASE_REVISION)
PY
)

head_revision=$(uv run --all-packages python - <<'PY'
from __future__ import annotations

import sys

from alembic.config import Config
from alembic.script import ScriptDirectory

heads = ScriptDirectory.from_config(Config("services/api/alembic.ini")).get_heads()
if len(heads) != 1:
    print(f"error: expected exactly one Alembic head, found {heads!r}", file=sys.stderr)
    raise SystemExit(1)
print(heads[0])
PY
)

[ "$head_revision" = "$expected_revision" ] || fail \
    "Alembic head $head_revision does not match expected revision $expected_revision"

uv run --all-packages alembic -c services/api/alembic.ini upgrade head
uv run --all-packages alembic -c services/api/alembic.ini check
uv run --all-packages alembic -c services/api/alembic.ini current --check-heads

database_revision=$(uv run --all-packages python - <<'PY'
from __future__ import annotations

import os
import sys

from sqlalchemy import create_engine, text

from pandary.db.revision import EXPECTED_DATABASE_REVISION, database_revision_is_current

engine = create_engine(os.environ["PANDARY_DATABASE_URL"])
try:
    with engine.connect() as connection:
        revisions = list(connection.scalars(text("SELECT version_num FROM alembic_version")))
finally:
    engine.dispose()

if len(revisions) != 1:
    print(
        f"error: expected exactly one database revision row, found {len(revisions)}",
        file=sys.stderr,
    )
    raise SystemExit(1)
revision = revisions[0]
if not database_revision_is_current(revision):
    print(
        f"error: database revision {revision!r} does not match {EXPECTED_DATABASE_REVISION!r}",
        file=sys.stderr,
    )
    raise SystemExit(1)
print(revision)
PY
)
[ "$database_revision" = "$expected_revision" ] || fail "database revision verification failed"

for extension in vector pg_trgm unaccent; do
    extension_name=$extension uv run --all-packages python - <<'PY'
from __future__ import annotations

import os
import sys

from sqlalchemy import create_engine, text

engine = create_engine(os.environ["PANDARY_DATABASE_URL"])
try:
    with engine.connect() as connection:
        installed = connection.scalar(
            text("SELECT EXISTS (SELECT 1 FROM pg_extension WHERE extname = :name)"),
            {"name": os.environ["extension_name"]},
        )
finally:
    engine.dispose()

if not installed:
    print(f"error: required extension {os.environ['extension_name']!r} is unavailable", file=sys.stderr)
    raise SystemExit(1)
PY
done

slot_report=$(mktemp "${TMPDIR:-/tmp}/pandary-postgres-integration.XXXXXX.xml")
integration_report=$(mktemp "${TMPDIR:-/tmp}/pandary-postgres-integration.XXXXXX.xml")
cleanup_junit_reports() {
    rm -f "$slot_report" "$integration_report"
}
trap cleanup_junit_reports EXIT HUP INT TERM

# PANDARY_TEST_PART=2/3 runs the second third of the test files, to share them between
# machines. The first part also runs the migration-slot tests.
part=${PANDARY_TEST_PART:-1/1}
case $part in
    [1-9]/[1-9]) ;;
    *) fail "PANDARY_TEST_PART must look like 2/3" ;;
esac

# Migration-slot tests rewind the schema, so they get the freshly migrated, empty
# database to themselves and must leave it empty at head for the main pass.
if [ "${part%/*}" = 1 ]; then
    PANDARY_MIGRATION_SLOT=yes uv run --all-packages pytest -m migration_slot \
        --junitxml="$slot_report"
    uv run --all-packages alembic -c services/api/alembic.ini current --check-heads
else
    echo '<testsuites/>' > "$slot_report"
fi

# shellcheck disable=SC2046 # One file name a word is what pytest needs.
set -- $(git ls-files 'services/api/tests/integration/test_*.py' |
    awk -v part="${part%/*}" -v parts="${part#*/}" 'NR % parts == part % parts')
[ $# -gt 0 ] || fail "PANDARY_TEST_PART=$part holds no test files"
uv run --all-packages pytest -m "integration and not migration_slot" \
    --junitxml="$integration_report" "$@"

uv run --all-packages python - "$slot_report" "$integration_report" <<'PY'
from __future__ import annotations

import sys
from xml.etree import ElementTree

skipped = [
    case
    for path in sys.argv[1:]
    for case in ElementTree.parse(path).findall(".//skipped")
]
if skipped:
    print(
        f"error: {len(skipped)} integration test(s) were skipped; a passing database gate may not skip tests",
        file=sys.stderr,
    )
    raise SystemExit(1)
PY

printf '%s\n' "PostgreSQL/pgvector integration verification passed."
