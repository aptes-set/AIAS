# ensure_app_user.ps1 -- B0-2 / N-45②: make sure the MySQL app user exists.
#
# Background: the mysql image only creates MYSQL_USER on an EMPTY datadir. Starting
# a new database on an existing volume therefore leaves no `aias` user, and the
# backend dies with 1045. This script is the idempotent "make sure it is there"
# step that deploy.ps1 / quickstart.ps1 run after `up -d` + health.
#
# Behaviour:
#   * SHOW GRANTS FOR '<app>'@'%' non-empty  -> print "ensure_app_user: already ok", exit 0
#   * empty / user missing                   -> apply the shared grant set, re-check, exit 0
#   * any failure (connect/auth/SQL)          -> non-zero exit, detailed line on stdout
#
# No DDL. No compose change. The grant set itself lives in AppUserGrants.ps1
# (same statements phase5_grants.ps1 prints/applies -- one implementation only).
#
# ASCII only (Windows PowerShell 5.1 reads BOM-less non-ASCII as ANSI).
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\migrate\ensure_app_user.ps1
#   powershell ... -File scripts\migrate\ensure_app_user.ps1 -Host 127.0.0.1 -Port 3307 -User root -Password ***
[CmdletBinding()]
param(
    # NOTE: -Host cannot be a plain [string]$Host here -- $Host is a read-only
    # automatic variable in PowerShell ("Cannot overwrite variable Host"). The
    # alias keeps the documented -Host/-Port/-User/-Password surface working.
    [Alias("Host")][string]$DbHost = "127.0.0.1",
    [Alias("Port")][int]$DbPort = 3307,
    [Alias("User")][string]$DbUser = "root",
    [Alias("Password")][string]$DbPassword = "local_root_123",
    [string]$Database = "aias",
    [string]$AppUser = "aias",
    [string]$AppPassword = "local_pass_123",
    [string]$LegacyTable = "http_exchange",
    [string]$MysqlContainer = "aias-mysql"
)

$ErrorActionPreference = "Stop"

$grantsPath = Join-Path $PSScriptRoot "AppUserGrants.ps1"
if (-not (Test-Path -LiteralPath $grantsPath)) {
    Write-Host "ensure_app_user: [FAIL] missing shared grant logic: $grantsPath"
    exit 2
}
. $grantsPath

# --------------------------------------------------------------------------- #
# How to reach MySQL: prefer a real client on PATH (respects -Host/-Port),
# otherwise fall back to the compose container's own loopback client.
# --------------------------------------------------------------------------- #
function Resolve-SqlRunner {
    $ErrorActionPreference = "Continue"
    $client = Get-Command mysql -CommandType Application -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if ($client) {
        $script:MysqlExe = $client.Source
        return "tcp"
    }
    $names = @()
    try {
        $names = @(docker ps --format "{{.Names}}" 2>$null)
    } catch {
        $names = @()
    }
    if ($names -contains $MysqlContainer) {
        $isLocalCompose = @("127.0.0.1", "localhost", "::1") -contains $DbHost
        if ($isLocalCompose -and @(3306, 3307) -contains $DbPort) {
            return "container"
        }
        throw ("no mysql client on PATH and -Host/-Port ($DbHost`:$DbPort) is not the local " +
               "compose MySQL; install the MySQL client or use the defaults")
    }
    throw ("no mysql client on PATH and container '$MysqlContainer' is not running; " +
           "cannot reach MySQL at $DbHost`:$DbPort")
}

function Invoke-Sql {
    param([Parameter(Mandatory = $true)][string]$Sql)
    # Native stderr (mysql/docker error text) must not terminate the script under
    # $ErrorActionPreference = "Stop": PS 5.1 turns those lines into ErrorRecords.
    $ErrorActionPreference = "Continue"
    $lines = @()
    if ($script:Runner -eq "tcp") {
        $previous = $env:MYSQL_PWD
        $env:MYSQL_PWD = $DbPassword
        try {
            $lines = @(& $script:MysqlExe "-h$DbHost" "-P$DbPort" "-u$DbUser" "-N" "-B" "-e" $Sql 2>&1)
            $code = $LASTEXITCODE
        } finally {
            if ($null -eq $previous) {
                Remove-Item Env:MYSQL_PWD -ErrorAction SilentlyContinue
            } else {
                $env:MYSQL_PWD = $previous
            }
        }
    } else {
        # Container loopback: published host port 3307 -> container 3306.
        $lines = @(docker exec -e "MYSQL_PWD=$DbPassword" $MysqlContainer `
                mysql "-u$DbUser" -N -B -h 127.0.0.1 -P 3306 -e $Sql 2>&1)
        $code = $LASTEXITCODE
    }
    $text = @()
    foreach ($line in $lines) { $text += ([string]$line) }
    return [pscustomobject]@{ Lines = $text; ExitCode = $code }
}

try {
    $script:Runner = Resolve-SqlRunner
} catch {
    Write-Host "ensure_app_user: [FAIL] $($_.Exception.Message)"
    exit 2
}

Write-Host ("ensure_app_user: endpoint {0}:{1} user={2} via {3}" -f $DbHost, $DbPort, $DbUser, $script:Runner)

# 1) connectivity + auth probe. A failure here means "cannot talk to MySQL",
#    which must never be mistaken for "the app user does not exist".
$probe = Invoke-Sql "SELECT 1;"
if ($probe.ExitCode -ne 0) {
    Write-Host ("ensure_app_user: [FAIL] cannot connect/auth to {0}:{1} as {2}" -f $DbHost, $DbPort, $DbUser)
    $probe.Lines | ForEach-Object { Write-Host "  $_" }
    exit 2
}

# 2) does the app user already have grants?
$shown = Invoke-Sql "SHOW GRANTS FOR '$AppUser'@'%';"
$grantLines = @($shown.Lines | Where-Object { $_ -match '^GRANT ' })
$joined = ($shown.Lines -join " | ")
$userMissing = ($shown.ExitCode -ne 0) -and ($joined -match '1141|no such grant|There is no such grant')
if (($shown.ExitCode -ne 0) -and (-not $userMissing)) {
    Write-Host "ensure_app_user: [FAIL] SHOW GRANTS failed unexpectedly"
    $shown.Lines | ForEach-Object { Write-Host "  $_" }
    exit 2
}

if ($grantLines.Count -gt 0) {
    Write-Host "ensure_app_user: already ok"
    Write-Host ("ensure_app_user: grants={0} for '{1}'@'%'" -f $grantLines.Count, $AppUser)
    exit 0
}

# 3) missing user (or user without grants) -> apply the shared grant set.
Write-Host ("ensure_app_user: '{0}'@'%' has no grants (missing={1}) -> applying shared grant set" -f $AppUser, $userMissing)
$strictRunner = {
    param([string]$sql)
    $result = Invoke-Sql $sql
    if ($result.ExitCode -ne 0) {
        throw ("mysql failed (exit {0}): {1}" -f $result.ExitCode, ($result.Lines -join " | "))
    }
    return $result.Lines
}

try {
    $applied = Ensure-AppUser -Database $Database -AppUser $AppUser -AppPassword $AppPassword `
        -LegacyTable $LegacyTable -InvokeSql $strictRunner
} catch {
    Write-Host "ensure_app_user: [FAIL] grant apply failed: $($_.Exception.Message)"
    exit 3
}

$after = @($applied.GrantRows)
if ($after.Count -eq 0) {
    Write-Host ("ensure_app_user: [FAIL] grants for '{0}'@'%' are still empty after apply" -f $AppUser)
    exit 4
}

Write-Host ("ensure_app_user: created user '{0}'@'%'" -f $AppUser)
Write-Host ("ensure_app_user: grants={0} writable_tables={1} database={2}" -f $after.Count, $applied.Writable.Count, $Database)
exit 0
