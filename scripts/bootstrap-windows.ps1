param(
    [switch]$Containers,
    [switch]$Android
)

$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true
$repositoryRoot = Split-Path -Parent $PSScriptRoot
Set-Location $repositoryRoot

if ($Android) {
    throw "Android builds belong on Linux. Use a Linux checkout for them."
}
if ($Containers) {
    throw "Container checks and Compose work belong on Linux. Use a Linux checkout for them."
}

& "$PSScriptRoot\check-env.ps1"

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Host "Created .env from .env.example; review its development secrets."
}

Write-Host "Installing locked JavaScript dependencies..."
pnpm install --frozen-lockfile
Write-Host "Installing locked Python dependencies..."
uv sync --locked --all-packages
Write-Host "Regenerating packages/contracts/openapi.json (intentional write step)..."
uv run --locked --all-packages python scripts/export_openapi.py

Write-Host "Pandary web/backend dependencies are ready."
Write-Host "Use Linux for Docker, PostgreSQL integration, Android, and hardware work."
