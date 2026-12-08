# G-06 gate: main database must not keep acceptance leftovers.
# ASCII only (PowerShell 5.1 + UTF-8/BOM + nested quotes have burned us twice).
# Prints "<count>" for task rows; exit 0 only when it is 0.
$ErrorActionPreference = "Continue"

$out = & docker exec aias-mysql mysql -uroot -plocal_root_123 -N -B -e "SELECT COUNT(*) FROM task;" aias 2>$null
$count = ($out | Out-String).Trim()
Write-Output "task_rows=$count"
if ($count -eq "0") { exit 0 }
exit 1
