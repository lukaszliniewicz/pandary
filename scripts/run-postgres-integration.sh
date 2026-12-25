#!/usr/bin/env sh
# Start and remove a uniquely named, disposable PostgreSQL/pgvector integration database.
# With no arguments it runs the complete gate (scripts/verify-postgres.sh); with
# arguments it migrates and runs only those pytest arguments.
set -eu

repository_root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
compose_file="$repository_root/compose.integration.yaml"
cd "$repository_root"

fail() {
    printf '%s\n' "error: $*" >&2
    exit 1
}

command -v docker >/dev/null 2>&1 || fail "Docker with Compose v2 is required"
docker compose version >/dev/null 2>&1 || fail "Docker Compose v2 is required"
command -v python3 >/dev/null 2>&1 || fail "python3 is required to reserve an integration port"

run_suffix=$(date +%s)_$$
project_name="pandaryintegration${run_suffix}"
database_name="pandary_integration_${run_suffix}"
database_user="pandary_integration"
database_password="pandary_integration"
temporary_directory=$(mktemp -d "${TMPDIR:-/tmp}/pandary-postgres-integration.XXXXXX")
before_snapshot="$temporary_directory/containers-before.tsv"
after_snapshot="$temporary_directory/containers-after.tsv"
compose_started=false

compose() {
    docker compose --project-name "$project_name" --file "$compose_file" "$@"
}

snapshot_containers() {
    snapshot_file=$1
    docker ps --all --format '{{.ID}}\t{{.Names}}\t{{.Label "com.docker.compose.project"}}\t{{.State}}\t{{.Ports}}' \
        >"$snapshot_file"
    LC_ALL=C sort "$snapshot_file" -o "$snapshot_file"
}

pick_port() {
    python3 - <<'PY'
from __future__ import annotations

import socket

for _ in range(20):
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as socket_handle:
        socket_handle.bind(("127.0.0.1", 0))
        port = socket_handle.getsockname()[1]
    if port != 5432:
        print(port)
        break
else:
    raise SystemExit("could not reserve a non-default PostgreSQL port")
PY
}

project_resources_are_absent() {
    remaining_containers=$(docker ps --all --filter "label=com.docker.compose.project=$project_name" --quiet) || return 1
    if [ -n "$remaining_containers" ]; then
        printf '%s\n' "error: integration containers exist for generated project $project_name" >&2
        return 1
    fi
    remaining_volumes=$(docker volume ls --filter "label=com.docker.compose.project=$project_name" --quiet) || return 1
    if [ -n "$remaining_volumes" ]; then
        printf '%s\n' "error: integration volumes exist for generated project $project_name" >&2
        return 1
    fi
    remaining_networks=$(docker network ls --filter "label=com.docker.compose.project=$project_name" --quiet) || return 1
    if [ -n "$remaining_networks" ]; then
        printf '%s\n' "error: integration network exists for generated project $project_name" >&2
        return 1
    fi
    return 0
}

cleanup() {
    original_status=$?
    cleanup_status=0
    trap - EXIT HUP INT TERM
    set +e

    if [ "$compose_started" = true ]; then
        if ! compose down --volumes --remove-orphans --rmi local; then
            cleanup_status=1
        fi
    fi
    if ! project_resources_are_absent; then
        cleanup_status=1
    fi
    if ! snapshot_containers "$after_snapshot"; then
        cleanup_status=1
    fi
    if ! cmp -s "$before_snapshot" "$after_snapshot"; then
        printf '%s\n' "error: pre-existing Docker container inventory changed during integration run" >&2
        diff -u "$before_snapshot" "$after_snapshot" >&2 || true
        cleanup_status=1
    fi
    rm -f "$before_snapshot" "$after_snapshot"
    if ! rmdir "$temporary_directory"; then
        cleanup_status=1
    fi

    if [ "$cleanup_status" -ne 0 ]; then
        exit "$cleanup_status"
    fi
    if [ "$original_status" -eq 0 ]; then
        printf '%s\n' "Integration Compose project $project_name cleaned up without changing existing containers."
    fi
    exit "$original_status"
}

if ! snapshot_containers "$before_snapshot"; then
    rm -f "$before_snapshot" "$after_snapshot"
    rmdir "$temporary_directory" || true
    fail "could not record the pre-existing Docker container inventory"
fi
trap cleanup EXIT
trap 'exit 130' HUP INT TERM

if ! project_resources_are_absent; then
    fail "generated integration Compose project unexpectedly already exists"
fi

integration_port=$(pick_port)
[ "$integration_port" != 5432 ] || fail "integration port must not be PostgreSQL's default port"

export PANDARY_INTEGRATION_DB_NAME="$database_name"
export PANDARY_INTEGRATION_DB_USER="$database_user"
export PANDARY_INTEGRATION_DB_PASSWORD="$database_password"
export PANDARY_INTEGRATION_POSTGRES_PORT="$integration_port"
export PANDARY_DISPOSABLE_DATABASE=yes
export PANDARY_ENVIRONMENT=test
export PANDARY_SECRET_KEY=pandary-integration-not-production-secret
export PANDARY_DATABASE_URL="postgresql+psycopg://${database_user}:${database_password}@127.0.0.1:${integration_port}/${database_name}"
export PANDARY_TEST_DATABASE_URL="$PANDARY_DATABASE_URL"

compose_started=true
compose up --detach --build --wait postgres
if [ "$#" -gt 0 ]; then
    # Selected tests: migrate the fresh database, then run only what was asked for.
    # This is a development aid, not the gate; with no arguments the full gate runs.
    uv run --all-packages alembic -c services/api/alembic.ini upgrade head
    uv run --all-packages pytest "$@"
else
    scripts/verify-postgres.sh
fi
