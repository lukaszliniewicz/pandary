#requires -Version 7.4
$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true
$repositoryRoot = Split-Path -Parent $PSScriptRoot
Set-Location $repositoryRoot

uv run --locked --all-packages python scripts/static_checks.py
uv run --locked --all-packages python -m pytest -m "not integration"
uv run --locked --all-packages python -m pytest scripts
uv run --locked --all-packages python scripts/export_openapi.py --check
pnpm --filter @pandary/web test
pnpm --filter @pandary/web build

Write-Host "Pandary source verification passed; runtime/device gates are separate."
