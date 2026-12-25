[CmdletBinding()]
param(
    [string]$Distro = "Ubuntu",
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]]$PandaryctlArgs
)

$ErrorActionPreference = "Stop"

if (-not (Get-Command wsl.exe -ErrorAction SilentlyContinue)) {
    throw "WSL2 is required. Install Docker Desktop with its WSL2 backend before continuing."
}

$productionBundle = $PSScriptRoot
$repositoryRoot = Split-Path (Split-Path $productionBundle -Parent) -Parent
$versionPath = Join-Path $repositoryRoot "VERSION"
if (-not (Test-Path $versionPath)) {
    throw "The Pandary distribution bundle must include the root VERSION file."
}
$version = (Get-Content -Raw $versionPath).Trim()
if ($version -notmatch '^[0-9][0-9A-Za-z.-]*$') {
    throw "Invalid distribution version."
}

# The source may briefly be read through /mnt/c, but the bundle is copied into
# the WSL Linux filesystem before installation. Persistent Docker data is later
# created only under /var/lib/pandary by pandaryctl.
$wslBundle = (& wsl.exe -d $Distro -- wslpath -a $repositoryRoot).Trim()
if (-not $wslBundle) {
    throw "Could not map the bundle path into WSL distribution '$Distro'."
}
$bundleBase64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($wslBundle))
$stage = "`$HOME/.local/share/pandary/distribution/$version"
$bash = @"
set -euo pipefail
docker compose version >/dev/null
stage=$stage
source=`$(printf '%s' '$bundleBase64' | base64 -d)
rm -rf -- "`$stage"
install -d -m 0755 "`$(dirname "`$stage")"
install -d -m 0755 "`$stage"
cp -a -- "`$source/." "`$stage/"
chmod 0755 "`$stage/deploy/production/pandaryctl"
cd "`$stage"
case "`${1:-}" in
  users) exec sudo "`$stage/deploy/production/pandaryctl" "`$@" ;;
  "") exec sudo "`$stage/deploy/production/pandaryctl" ;;
  *) exec sudo "`$stage/deploy/production/pandaryctl" "`$@" --disable-discovery ;;
esac
"@
$bash = $bash -replace "`r", ""

& wsl.exe -d $Distro -- bash -lc $bash "pandary-wsl" @PandaryctlArgs
if ($LASTEXITCODE -ne 0) {
    exit $LASTEXITCODE
}
