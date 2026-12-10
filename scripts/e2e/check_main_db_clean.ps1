# G-06 gate: main database must not keep acceptance leftovers.
# ASCII only (PowerShell 5.1 + UTF-8/BOM + nested quotes have burned us twice).
# Prints "task_rows=<n>"; exit 0 only when it is 0.
#
# 2026-12-10 (L6 ⑨): the MySQL container name used to be hardcoded, so the gate
# could only ever look at the primary stack. Read it from the environment now, so
# the same gate can run against the B1 stack (aias-db-2) without editing this file.
$ErrorActionPreference = "Continue"

$container = if ($env:AIAS_MYSQL_CONTAINER) { $env:AIAS_MYSQL_CONTAINER } else { "aias-mysql" }
$database = if ($env:AIAS_MYSQL_DATABASE) { $env:AIAS_MYSQL_DATABASE } else { "aias" }
$rootPassword = if ($env:MYSQL_ROOT_PASSWORD) { $env:MYSQL_ROOT_PASSWORD } else { "local_root_123" }

$out = & docker exec $container mysql -uroot "-p$rootPassword" -N -B -e "SELECT COUNT(*) FROM task;" $database 2>$null
$count = ($out | Out-String).Trim()
Write-Output "task_rows=$count"
Write-Output "container=$container database=$database"
if ($count -eq "0") { exit 0 }
exit 1
