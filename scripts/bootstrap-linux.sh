#!/usr/bin/env sh
set -eu

usage() {
    cat <<'EOF'
Usage: sh scripts/bootstrap-linux.sh [--containers] [--android]

Install Pandary's locked source dependencies after the read-only environment check.
--containers and --android extend only the readiness check; they do not start services
or run Android builds.
EOF
}

repository_root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
cd "$repository_root"

containers=false
android=false
while [ "$#" -gt 0 ]; do
    case "$1" in
        --containers) containers=true ;;
        --android) android=true ;;
        --help|-h)
            usage
            exit 0
            ;;
        *)
            echo "Unknown option: $1" >&2
            usage >&2
            exit 2
            ;;
    esac
    shift
done

if [ "$containers" = true ] && [ "$android" = true ]; then
    sh scripts/check-env.sh --containers --android
elif [ "$containers" = true ]; then
    sh scripts/check-env.sh --containers
elif [ "$android" = true ]; then
    sh scripts/check-env.sh --android
else
    sh scripts/check-env.sh
fi

if [ ! -f .env ]; then
    cp .env.example .env
    echo "Created .env from .env.example; review its development secrets."
fi

echo "Installing locked JavaScript dependencies..."
pnpm install --frozen-lockfile
echo "Installing locked Python dependencies..."
uv sync --locked --all-packages
echo "Regenerating packages/contracts/openapi.json (intentional write step)..."
uv run --locked --all-packages python scripts/export_openapi.py

echo "Pandary web/backend dependencies are ready."
echo "Next: start the database and create its schema. See the quick start in README.md."
