param(
    [switch]$Containers,
    [switch]$Android
)

$ErrorActionPreference = "Stop"
$PSNativeCommandUseErrorActionPreference = $true

if ($Android) {
    throw "Android checks and builds belong on Linux. Use a Linux checkout for them."
}
if ($Containers) {
    throw "Container checks and Compose work belong on Linux. Use a Linux checkout for them."
}

function Require-Command {
    param([Parameter(Mandatory = $true)][string]$Name)

    if (-not (Get-Command $Name -ErrorAction SilentlyContinue)) {
        throw "Required command '$Name' was not found on PATH."
    }
}

# Keep checks that do not need uv ahead of the Python lookup. In particular, do not
# use `uv run` here: it may create .venv or resolve the workspace on a new machine.
Require-Command git
Require-Command node
Require-Command pnpm
Require-Command uv

$nodeVersion = (& node --version).Trim()
if ($nodeVersion -notmatch "^v?(?<major>\d+)\.") {
    throw "Could not parse Node.js version '$nodeVersion'."
}
if ([int]$Matches.major -lt 24) {
    throw "Pandary requires Node.js 24 or newer; found $nodeVersion."
}

$pnpmVersion = (& pnpm --version).Trim()
if ($pnpmVersion -notmatch "^(?<major>\d+)\.") {
    throw "Could not parse pnpm version '$pnpmVersion'."
}
if ([int]$Matches.major -ne 11) {
    throw "Pandary requires pnpm 11; found $pnpmVersion."
}

# --no-project and --no-python-downloads make this a discovery-only lookup.
$pythonVersion = (& uv python find --no-project --no-python-downloads --show-version ">=3.14,<3.15").Trim()
if ($pythonVersion -notmatch "^3\.14\.") {
    throw "Pandary requires Python >=3.14,<3.15; found $pythonVersion."
}

Write-Host "git:    $((& git --version).Trim())"
Write-Host "node:   $nodeVersion"
Write-Host "pnpm:   $pnpmVersion"
Write-Host "uv:     $((& uv --version).Trim())"
Write-Host "python: $pythonVersion (discovery-only; no project environment created)"

Write-Host "Pandary environment check passed."
