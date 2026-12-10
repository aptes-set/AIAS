# Phase 5 (B5) rollback: http_exchange_v2 dual-write / read-switch + MYSQL_USER.
#
# ASCII only on purpose (PowerShell 5.1 + BOM/quoting pitfalls).
# Rollback means: product goes back to "write v1 only, read v1 only" and the app
# connects as the old MySQL user again. Nothing is dropped, nothing is re-copied.
#
# Usage (from the repo root or with -RepoRoot):
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\migrate\phase5_rollback.ps1 -DryRun
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\migrate\phase5_rollback.ps1 -Execute
#
# Exit code: 0 = rollback state verified, 1 = failure.
[CmdletBinding()]
param(
    [string]$DockerDir = "D:\projects\AIAS-docker",
    [string]$MysqlContainer = "aias-mysql",
    [string]$RootPassword = "local_root_123",
    [string]$OldUser = "sentinel",
    [switch]$Execute
)

$ErrorActionPreference = "Continue"
$started = Get-Date
$fail = 0

function Step([string]$text) { Write-Output "== $text" }

function Set-EnvKey([string]$path, [string]$key, [string]$value) {
    $lines = Get-Content $path -Encoding utf8
    $found = $false
    $out = foreach ($line in $lines) {
        if ($line -match "^\s*$([regex]::Escape($key))\s*=") {
            $found = $true
            "$key=$value"
        } else { $line }
    }
    if (-not $found) { $out = @($out) + "$key=$value" }
    if ($Execute) { $out | Set-Content -Path $path -Encoding utf8 }
    Write-Output "   $key=$value"
}

$envFile = Join-Path $DockerDir ".env"
if (-not (Test-Path $envFile)) { Write-Output "[FAIL] missing $envFile"; exit 1 }

Step "1/5 env flags back to product defaults"
Set-EnvKey $envFile "HTTP_EXCHANGE_WRITE_TARGET" "v1"
Set-EnvKey $envFile "HTTP_EXCHANGE_DUAL_WRITE" "0"
Set-EnvKey $envFile "HTTP_EXCHANGE_READ_V2" "0"
Set-EnvKey $envFile "MYSQL_USER" $OldUser

Step "2/5 restore write privileges on the legacy table"
$grantSql = @(
    "GRANT INSERT, UPDATE, DELETE ON aias.http_exchange TO '$OldUser'@'%';",
    "FLUSH PRIVILEGES;"
) -join " "
if ($Execute) {
    docker exec $MysqlContainer mysql -uroot "-p$RootPassword" -e $grantSql 2>&1 | Out-Null
    Write-Output "   granted INSERT/UPDATE/DELETE on aias.http_exchange to $OldUser"
} else {
    Write-Output "   [dry-run] $grantSql"
}

Step "3/5 recreate backend + ai containers with the rolled-back env"
if ($Execute) {
    Push-Location $DockerDir
    docker compose up -d --force-recreate backend ai-platform 2>&1 | Select-Object -Last 3
    Pop-Location
} else {
    Write-Output "   [dry-run] docker compose up -d --force-recreate backend ai-platform"
}

Step "4/5 wait for health"
if ($Execute) {
    $deadline = (Get-Date).AddMinutes(5)
    do {
        Start-Sleep -Seconds 5
        $status = docker inspect --format "{{.State.Health.Status}}" aias-backend 2>$null
    } while ($status -ne "healthy" -and (Get-Date) -lt $deadline)
    Write-Output "   aias-backend health=$status"
    if ($status -ne "healthy") { $fail = 1 }
}

Step "5/5 verify the rolled-back state"
$dual = docker exec aias-backend printenv HTTP_EXCHANGE_DUAL_WRITE 2>$null
$read = docker exec aias-backend printenv HTTP_EXCHANGE_READ_V2 2>$null
$target = docker exec aias-backend printenv HTTP_EXCHANGE_WRITE_TARGET 2>$null
$user = docker exec aias-backend printenv SPRING_DATASOURCE_USERNAME 2>$null
Write-Output "   WRITE_TARGET=$target DUAL_WRITE=$dual READ_V2=$read DB_USER=$user"
if ($Execute) {
    if ("$target".Trim() -ne "v1") { Write-Output "[FAIL] write target not rolled back"; $fail = 1 }
    if ("$dual".Trim() -ne "0" -or "$read".Trim() -ne "0") { Write-Output "[FAIL] flags not rolled back"; $fail = 1 }
    if ("$user".Trim() -ne $OldUser) { Write-Output "[FAIL] datasource user not rolled back"; $fail = 1 }
}

$elapsed = [int]((Get-Date) - $started).TotalSeconds
Write-Output "[$(if ($fail -eq 0) { 'PASS' } else { 'FAIL' })] phase5 rollback elapsed=${elapsed}s execute=$($Execute.IsPresent)"
exit $fail
