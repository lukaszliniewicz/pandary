#!/usr/bin/env sh
set -eu

repository_root=$(CDPATH='' cd -- "$(dirname -- "$0")/.." && pwd)
cd "$repository_root"

uv run --locked --all-packages python scripts/static_checks.py
uv run --locked --all-packages python -m pytest -m "not integration"
uv run --locked --all-packages python -m pytest scripts
uv run --locked --all-packages python scripts/export_openapi.py --check
pnpm --filter @pandary/web test
pnpm --filter @pandary/web build

echo "Pandary source verification passed; runtime/device gates are separate."
