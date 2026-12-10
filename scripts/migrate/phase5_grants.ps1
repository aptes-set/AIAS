# Phase 5.2 + 5.4 (B5): create the `aias` app user with per-table grants so that
# the legacy http_exchange table is read-only for the application, and verify it.
#
# Why per-table instead of database-level: MySQL privileges are additive; you cannot
# narrow a database-level ALL with a table-level REVOKE. So the app user gets
# explicit per-table grants: everything writable EXCEPT http_exchange (SELECT only).
#
# ASCII only.
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\migrate\phase5_grants.ps1 -DryRun
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\migrate\phase5_grants.ps1 -Execute
[CmdletBinding()]
param(
    [string]$MysqlContainer = "aias-mysql",
    [string]$RootPassword = "local_root_123",
    [string]$Database = "aias",
    [string]$AppUser = "aias",
    [string]$AppPassword = "local_pass_123",
    [string]$LegacyTable = "http_exchange",
    [switch]$Execute
)

$ErrorActionPreference = "Continue"
$fail = 0

function MySql([string]$sql) {
    docker exec $MysqlContainer mysql -uroot "-p$RootPassword" -N -B -e $sql 2>$null
}

$tables = (MySql "SELECT table_name FROM information_schema.tables WHERE table_schema='$Database' AND table_type='BASE TABLE' ORDER BY table_name;") |
    Where-Object { $_ -and $_.Trim() -ne "" } | ForEach-Object { $_.Trim() }
Write-Output "== tables in ${Database}: $($tables.Count)"

$writable = $tables | Where-Object { $_ -ne $LegacyTable }
$grants = @("CREATE USER IF NOT EXISTS '$AppUser'@'%' IDENTIFIED BY '$AppPassword';")
$grants += "REVOKE ALL PRIVILEGES, GRANT OPTION FROM '$AppUser'@'%';"
# Schema-level DDL but NOT schema-level DML: Flyway must be able to create/alter
# tables on a fresh database, while INSERT/UPDATE/DELETE stay per-table so the
# legacy http_exchange table can be SELECT-only. (MySQL privileges are additive -
# a database-level INSERT would make the table-level restriction pointless.)
$grants += "GRANT CREATE, ALTER, DROP, INDEX, REFERENCES, SELECT ON ``$Database``.* TO '$AppUser'@'%';"
foreach ($t in $writable) {
    $grants += "GRANT SELECT, INSERT, UPDATE, DELETE ON ``$Database``.``$t`` TO '$AppUser'@'%';"
}
$grants += "GRANT SELECT ON ``$Database``.``$LegacyTable`` TO '$AppUser'@'%';"
$grants += "GRANT ALL PRIVILEGES ON ``${Database}_test``.* TO '$AppUser'@'%';"
$grants += "FLUSH PRIVILEGES;"

Write-Output "== grants to apply: writable=$($writable.Count) readonly=$LegacyTable"
if ($Execute) {
    $sql = $grants -join " "
    MySql $sql | Out-Null
    Write-Output "== SHOW GRANTS FOR '$AppUser'@'%' -> (count only, full list in evidence)"
    $applied = MySql "SHOW GRANTS FOR '$AppUser'@'%';"
    Write-Output "   grant rows: $($applied.Count)"
} else {
    $grants | ForEach-Object { Write-Output "   [dry-run] $_" }
}

# ---- functional verification (as the app user) -------------------------------
# NOTE: keep the quotes around "-u$AppUser". A bare token -u$AppUser is NOT
# interpolated by PowerShell; mysql then receives the literal string $AppUser
# and fails with "Access denied" (that is exactly what happened in v1).
# Password goes through MYSQL_PWD so the client does not print its
# "Using a password on the command line can be insecure" warning on stderr --
# that warning was polluting the probe output and faking a denial.
function AsApp([string]$sql) {
    docker exec -e "MYSQL_PWD=$AppPassword" $MysqlContainer mysql "-u$AppUser" -N -B -e $sql 2>&1
}

$readOk = (AsApp "SELECT COUNT(*) FROM $Database.$LegacyTable;" | Out-String).Trim()
Write-Output "== app user SELECT on $LegacyTable -> $readOk (expect a number)"

# task_id is NOT NULL, so the probe has to carry it; otherwise MySQL fails with
# 1364 ("Field 'task_id' doesn't have a default value") and the probe tests nothing
# about privileges.
$writeLegacy = AsApp "INSERT INTO $Database.$LegacyTable (task_id, method, url) VALUES (1,'GET','http://phase5-grant-probe');"
$writeLegacyText = ($writeLegacy | Out-String).Trim()
# 1142 = INSERT command denied -> exactly what read-only should look like.
$legacyBlocked = $writeLegacyText -match "1142|command denied|INSERT command denied"
Write-Output "== app user INSERT on $LegacyTable -> blocked=$legacyBlocked"

$writeV2 = AsApp "INSERT INTO $Database.${LegacyTable}_v2 (task_id, user_id, method, url) VALUES (1,1,'GET','http://phase5-grant-probe'); SELECT LAST_INSERT_ID();"
$writeV2Text = ($writeV2 | Out-String).Trim()
$v2Allowed = $writeV2Text -notmatch "denied" -and $writeV2Text -match "^\d+"
Write-Output "== app user INSERT on ${LegacyTable}_v2 -> allowed=$v2Allowed (id=$writeV2Text)"
if ($v2Allowed) {
    MySql "DELETE FROM $Database.${LegacyTable}_v2 WHERE url='http://phase5-grant-probe';" | Out-Null
}

if ($Execute) {
    if (-not $legacyBlocked) { Write-Output "[FAIL] legacy table still writable by $AppUser"; $fail = 1 }
    if (-not $v2Allowed) { Write-Output "[FAIL] v2 not writable by $AppUser"; $fail = 1 }
}
Write-Output "[$(if ($fail -eq 0) { 'PASS' } else { 'FAIL' })] phase5 grants execute=$($Execute.IsPresent)"
exit $fail
