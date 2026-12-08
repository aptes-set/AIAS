# Serialize Maven builds for the AIAS backend module.
#
# Two agents work in the same checkout, so concurrent `mvnw` runs would write the
# same target/ directory. This wrapper takes an exclusive lock file first, then
# runs the real wrapper with all arguments unchanged.
#
# Usage (from anywhere):
#   powershell -File scripts\with-mvn-lock.ps1 -B test
#   powershell -File scripts\with-mvn-lock.ps1 -B "-Dtest=TaskRuntime*" test
param(
    [Parameter(ValueFromRemainingArguments = $true)]
    [string[]] $MvnArgs
)

$ErrorActionPreference = 'Stop'
$root = Split-Path -Parent $PSScriptRoot
$lockPath = Join-Path $root '.mvn-build.lock'
$mvnw = Join-Path $root 'backend\mvnw.cmd'

$handle = $null
for ($i = 0; $i -lt 720; $i++) {
    try {
        $handle = [System.IO.File]::Open($lockPath, 'OpenOrCreate', 'ReadWrite', 'None')
        break
    } catch {
        Start-Sleep -Seconds 5
    }
}
if (-not $handle) {
    throw "could not acquire Maven build lock within 60 minutes: $lockPath"
}

Push-Location (Join-Path $root 'backend')
try {
    & $mvnw @MvnArgs
    exit $LASTEXITCODE
} finally {
    Pop-Location
    $handle.Dispose()
}
