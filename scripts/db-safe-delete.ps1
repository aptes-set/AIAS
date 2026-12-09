# =============================================================
# 数据删除三步法执行器（docs/00-RULES.md R6）
#
# 背景：2026-12-10 清理孤儿证据时写成
#   DELETE ... WHERE payload->>'$.data.url' IS NOT NULL
# MySQL 对 JSON null 用 ->> 取值得到的是**字符串 'null'**，不是 SQL NULL，
# 于是 IS NOT NULL 恒真 → 一次删掉 124 条本该保留的行（详见 00-DEFECTS.md）。
#
# 本脚本强制三步：
#   ① 预检 SELECT COUNT(*)（同样的 WHERE）
#   ② 把命令 + 输出落盘到 docs/evidence/db-delete/
#   ③ 只有显式 -Execute 且 -ExpectCount 与预检一致，才执行 DELETE；执行后再数一次
#
# 用法：
#   # 只预检（默认行为，安全）
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\db-safe-delete.ps1 `
#       -Table task_evidence `
#       -Where "task_id NOT IN (SELECT id FROM task) AND json_type(payload->'`$.data.url') = 'STRING'"
#
#   # 预检 + 执行（必须把预检看到的数字填进 -ExpectCount）
#   ... -Execute -ExpectCount 0
#
# 退出码：0 = 成功（预检或执行）；2 = 预检与 ExpectCount 不一致（拒绝执行）；1 = 其它失败
# =============================================================
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Table,
    [Parameter(Mandatory = $true)][string]$Where,
    [string]$Database = "aias",
    [string]$Container = "aias-mysql",
    [switch]$Execute,
    [string]$ExpectCount = "",
    [string]$EvidenceDir = "docs\evidence\db-delete"
)

# ???docker/mysql ???????? stderr?Stop ?????????? ? ? Continue + $LASTEXITCODE
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
$dir = if ([System.IO.Path]::IsPathRooted($EvidenceDir)) { $EvidenceDir } else { Join-Path $root $EvidenceDir }
New-Item -ItemType Directory -Force -Path $dir | Out-Null

function Fail([string]$message) {
    Write-Host "[FAIL] $message" -ForegroundColor Red
    exit 1
}

if (-not (Test-Path $dir)) { Fail "无法创建证据目录 $dir" }
if ($Where.Trim().Length -lt 3) { Fail "Where 太短，拒绝执行（避免误删全表）" }
if ($Where -match '^\s*1\s*=\s*1\s*$') { Fail "Where 为恒真表达式，拒绝执行" }

$pwd = docker exec $Container sh -lc 'echo $MYSQL_ROOT_PASSWORD' 2>$null
if (-not $pwd) { Fail "读不到 $Container 的 MYSQL_ROOT_PASSWORD（容器没起来？）" }

function Invoke-Sql([string]$sql) {
    $tmp = Join-Path $env:TEMP ("db-safe-" + [guid]::NewGuid().ToString("N") + ".sql")
    [System.IO.File]::WriteAllText($tmp, "use $Database;`n$sql`n", (New-Object System.Text.ASCIIEncoding))
    try {
        docker cp $tmp "${Container}:/tmp/_safe.sql" | Out-Null
        $out = docker exec $Container sh -lc 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N -B < /tmp/_safe.sql' 2>&1 |
            Where-Object { "$_" -notmatch 'Using a password on the command line' }
        return (($out | Out-String).Trim())
    } finally {
        Remove-Item $tmp -Force -ErrorAction SilentlyContinue
    }
}

$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$log = Join-Path $dir ("{0}_{1}_{2}.txt" -f $stamp, $Database, $Table)

$countSql = "SELECT COUNT(*) FROM $Table WHERE $Where;"
Write-Host "[1/3] 预检：$countSql"
$before = Invoke-Sql $countSql
if ($LASTEXITCODE -ne 0 -and -not $before) { Fail "预检失败：$before" }
Write-Host "      命中行数 = $before"

$lines = @(
    "# db-safe-delete",
    "time       : $(Get-Date -Format o)",
    "database   : $Database",
    "table      : $Table",
    "where      : $Where",
    "precheck   : $before",
    "expect     : $ExpectCount",
    "execute    : $($Execute.IsPresent)"
)
[System.IO.File]::WriteAllLines($log, [string[]]$lines, (New-Object System.Text.UTF8Encoding($false)))
Write-Host "[2/3] 预检结果已落盘：$log"

if (-not $Execute) {
    Write-Host "[3/3] 未加 -Execute，只做预检（安全默认）。" -ForegroundColor Yellow
    exit 0
}
if ($ExpectCount -eq "") { Fail "执行前必须提供 -ExpectCount（预检看到的数字）" }
if ("$before" -ne "$ExpectCount") { Fail "预检=$before 与 -ExpectCount=$ExpectCount 不一致，拒绝执行（退出码 2）" ; exit 2 }

$deleteSql = "DELETE FROM $Table WHERE $Where;"
Write-Host "[3/3] 执行：$deleteSql"
$deleted = Invoke-Sql "$deleteSql`nSELECT ROW_COUNT();"
Write-Host "      受影响行数 = $deleted"
$after = Invoke-Sql "SELECT COUNT(*) FROM $Table WHERE $Where;"
Write-Host "      删后同谓词剩余 = $after"

Add-Content -Path $log -Value @(
    "deleted    : $deleted",
    "remaining  : $after"
)
if ("$after" -ne "0") {
    Write-Host "[WARN] 删后同谓词仍剩 $after 行，请复核" -ForegroundColor Yellow
}
Write-Host "[OK] 完成，记录在 $log" -ForegroundColor Green
exit 0
