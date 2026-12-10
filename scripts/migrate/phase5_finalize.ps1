# Phase 5.4 finalize (B5): stop dual-write, make the legacy table read-only, verify.
#
# Order matters: dual-write must be turned OFF *before* revoking write grants,
# otherwise the v1 insert (which happens first in save()) would start failing.
#
# ASCII only.
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\migrate\phase5_finalize.ps1 -DryRun
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\migrate\phase5_finalize.ps1 -Execute
[CmdletBinding()]
param(
    [string]$DockerDir = "D:\projects\AIAS-docker",
    [string]$MysqlContainer = "aias-mysql",
    [string]$RootPassword = "local_root_123",
    [string]$AppUser = "sentinel",
    [switch]$Execute
)

$ErrorActionPreference = "Continue"
$fail = 0

function Note([string]$text) { Write-Output "== $text" }

$envFile = Join-Path $DockerDir ".env"
if (-not (Test-Path $envFile)) { Write-Output "[FAIL] missing $envFile"; exit 1 }

Note "1/4 dual-write OFF (read path stays on v2)"
$lines = Get-Content $envFile -Encoding utf8
$out = foreach ($line in $lines) {
    if ($line -match "^\s*HTTP_EXCHANGE_DUAL_WRITE\s*=") { "HTTP_EXCHANGE_DUAL_WRITE=0" } else { $line }
}
if ($Execute) { $out | Set-Content -Path $envFile -Encoding utf8 }
Write-Output "   HTTP_EXCHANGE_DUAL_WRITE=0"

Note "2/4 recreate backend"
if ($Execute) {
    Push-Location $DockerDir
    docker compose up -d --force-recreate backend 2>&1 | Select-Object -Last 2
    Pop-Location
    $deadline = (Get-Date).AddMinutes(5)
    do {
        Start-Sleep -Seconds 5
        $status = docker inspect --format "{{.State.Health.Status}}" aias-backend 2>$null
    } while ($status -ne "healthy" -and (Get-Date) -lt $deadline)
    Write-Output "   aias-backend health=$status"
    if ($status -ne "healthy") { $fail = 1 }
} else {
    Write-Output "   [dry-run] docker compose up -d --force-recreate backend"
}

Note "3/4 legacy table -> read-only for the application user"
$revoke = "REVOKE INSERT, UPDATE, DELETE ON aias.http_exchange FROM '$AppUser'@'%'; FLUSH PRIVILEGES;"
if ($Execute) {
    docker exec $MysqlContainer mysql -uroot "-p$RootPassword" -e $revoke 2>&1 | Out-Null
    $grants = docker exec $MysqlContainer mysql -uroot "-p$RootPassword" -N -B -e "SHOW GRANTS FOR '$AppUser'@'%';" 2>$null
    Write-Output "   grants now:"
    $grants | ForEach-Object { "     $_" }
    if ($grants -match "INSERT.*aias\.http_exchange") {
        Write-Output "[FAIL] aias.http_exchange still writable"
        $fail = 1
    }
} else {
    Write-Output "   [dry-run] $revoke"
}

Note "4/4 write one row through the product path (v2 must grow, v1 must not)"
if ($Execute) {
    $before = docker exec $MysqlContainer mysql -uroot "-p$RootPassword" -N -B -e "SELECT (SELECT COUNT(*) FROM aias.http_exchange), (SELECT COUNT(*) FROM aias.http_exchange_v2);" 2>$null
    Write-Output "   before: $before"
    python (Join-Path $PSScriptRoot "phase5_single_write.py") 2>&1 | Select-Object -Last 3
    $after = docker exec $MysqlContainer mysql -uroot "-p$RootPassword" -N -B -e "SELECT (SELECT COUNT(*) FROM aias.http_exchange), (SELECT COUNT(*) FROM aias.http_exchange_v2);" 2>$null
    Write-Output "   after : $after"
    $b = ($before -split "\s+") | Where-Object { $_ -ne "" }
    $a = ($after -split "\s+") | Where-Object { $_ -ne "" }
    if ($b[0] -ne $a[0]) { Write-Output "[FAIL] legacy table changed ($($b[0]) -> $($a[0]))"; $fail = 1 }
    if ([int]$a[1] -ne [int]$b[1] + 1) { Write-Output "[FAIL] v2 did not grow by exactly 1"; $fail = 1 }
}

Write-Output "[$(if ($fail -eq 0) { 'PASS' } else { 'FAIL' })] phase5 finalize execute=$($Execute.IsPresent)"
exit $fail
