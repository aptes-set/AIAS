# DEL-03：旧 finding 链路彻底下线的结构性证据。
# ASCII only（PS 5.1 的非 ASCII 脚本需要 BOM，见 docs/acceptance/README.md）。
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$failed = @()

# 1) 源码里不再有 /api/finding 映射
Push-Location $root
$grep = Select-String -Path "backend\src\main\java\**\*.java" -Pattern "api/finding|api/internal/finding" -ErrorAction SilentlyContinue
Pop-Location
if ($grep) { $failed += "源码仍有 /api/finding 引用: $($grep.Count) 处" } else { Write-Output "[PASS] DEL-03 源码无 /api/finding 映射" }

# 2) 旧表已改名
$tables = & docker exec aias-mysql mysql -uroot -plocal_root_123 -N -B -e "SHOW TABLES LIKE 'legacy_finding%';" aias 2>$null
if (($tables | Out-String).Trim() -eq "legacy_finding_20261209") {
    Write-Output "[PASS] DEL-03 旧表已改名 legacy_finding_20261209"
} else {
    $failed += "旧表未改名: $tables"
}

# 3) 占位表 finding 必须为空（V1 幂等守卫需要它存在，但不是活数据）
$rows = (& docker exec aias-mysql mysql -uroot -plocal_root_123 -N -B -e "SELECT COUNT(*) FROM finding;" aias 2>$null | Out-String).Trim()
if ($rows -eq "0") {
    Write-Output "[PASS] DEL-03 占位表 finding 为空（0 行，仅保 V1 幂等守卫）"
} else {
    $failed += "finding 表仍有数据: $rows"
}

$legacy = (& docker exec aias-mysql mysql -uroot -plocal_root_123 -N -B -e "SELECT COUNT(*) FROM legacy_finding_20261209;" aias 2>$null | Out-String).Trim()
Write-Output "[INFO] legacy_finding_20261209 rows=$legacy"

if ($failed.Count -gt 0) {
    foreach ($item in $failed) { Write-Output "[FAIL] $item" }
    exit 1
}
Write-Output "summary: FAIL=0"
exit 0
