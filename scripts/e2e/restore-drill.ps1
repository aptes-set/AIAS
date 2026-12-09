# =============================================================
# P13 备份 / 回滚演练（一条命令）
#
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\e2e\restore-drill.ps1
#
# 做什么：
#   1) 调 scripts\backup-db.ps1 生成一份真备份（gzip mysqldump）
#   2) 把备份导入影子库 aias_restore_check（不碰主库）
#   3) 逐表比对行数（task / task_event / task_tree / vulnerability / scan_task / engagement）
#   4) 删除影子库与临时文件，打印 DRILL_OK
#
# 退出码：0 = 演练通过（行数全部一致）；1 = 任一步失败
# =============================================================
[CmdletBinding()]
param(
    [string]$Container = 'aias-mysql',
    [string]$Database = '',
    [string]$ShadowDb = 'aias_restore_check',
    [int]$TimeoutSec = 900
)

$ErrorActionPreference = 'Continue'
# 让输出按 UTF-8 落盘/回传（否则中英混排在 GBK 控制台下会变成非法字节）
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { }
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$envFile = Join-Path (Split-Path -Parent $root) 'AIAS-docker\.env'

function Fail([string]$Message) {
    Write-Host "[DRILL_FAIL] $Message" -ForegroundColor Red
    exit 1
}

function Get-EnvValue([string]$Key, [string]$Default) {
    $fromEnv = [Environment]::GetEnvironmentVariable($Key)
    if ($fromEnv) { return [string]$fromEnv }
    if (Test-Path $envFile) {
        foreach ($line in Get-Content $envFile -Encoding UTF8) {
            if ($line -match "^\s*$([regex]::Escape($Key))=(.*)$") { return $matches[1].Trim() }
        }
    }
    return $Default
}

if (-not $Database) { $Database = Get-EnvValue 'MYSQL_DATABASE' 'aias' }
$rootPwd = Get-EnvValue 'MYSQL_ROOT_PASSWORD' 'local_root_123'
$backupScript = Join-Path $root 'scripts\backup-db.ps1'
if (-not (Test-Path $backupScript)) { Fail "缺少备份脚本 $backupScript" }

# 1) 备份
Write-Host "==> 1/5 生成备份（$Database）" -ForegroundColor Cyan
& powershell -NoProfile -ExecutionPolicy Bypass -File $backupScript -Container $Container -Database $Database
if ($LASTEXITCODE -ne 0) { Fail "backup-db.ps1 exit=$LASTEXITCODE" }
$backupDir = Join-Path $root 'backups'
$dump = Get-ChildItem $backupDir -Filter "$($Database)_*.sql.gz" | Sort-Object LastWriteTime -Descending |
    Select-Object -First 1
if (-not $dump) { Fail "没有找到备份文件（$backupDir）" }
Write-Host "    备份: $($dump.FullName)（$([math]::Round($dump.Length / 1KB, 1)) KB）"

# 2) 影子库 + 导入
Write-Host "==> 2/5 建影子库 $ShadowDb 并导入" -ForegroundColor Cyan
$mysqlBase = "mysql -uroot -p$rootPwd"
& docker exec $Container sh -c "$mysqlBase -e 'DROP DATABASE IF EXISTS $ShadowDb; CREATE DATABASE $ShadowDb CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;'"
if ($LASTEXITCODE -ne 0) { Fail "建影子库失败" }

& docker cp $dump.FullName "${Container}:/tmp/p13-drill.sql.gz"
if ($LASTEXITCODE -ne 0) { Fail "拷贝备份到容器失败" }
& docker exec $Container sh -c "gunzip -c /tmp/p13-drill.sql.gz | $mysqlBase $ShadowDb"
if ($LASTEXITCODE -ne 0) { Fail "导入影子库失败（备份可能损坏）" }

# 3) 逐表比对
Write-Host "==> 3/5 逐表比对行数" -ForegroundColor Cyan
$tables = @('task', 'task_event', 'task_tree', 'vulnerability', 'scan_task', 'engagement')
$mismatch = @()
foreach ($table in $tables) {
    $main = (& docker exec $Container sh -c "$mysqlBase -N -B -e 'SELECT COUNT(*) FROM $Database.$table;'" 2>$null) -join ''
    $shadow = (& docker exec $Container sh -c "$mysqlBase -N -B -e 'SELECT COUNT(*) FROM $ShadowDb.$table;'" 2>$null) -join ''
    $main = $main.Trim(); $shadow = $shadow.Trim()
    if ($main -eq '' -or $shadow -eq '') {
        $mismatch += "$table(查询失败 main='$main' shadow='$shadow')"
        continue
    }
    if ($main -ne $shadow) { $mismatch += "$table($main!=$shadow)" }
    Write-Host ("    {0,-16} main={1,-8} shadow={2}" -f $table, $main, $shadow)
}

# 4) 清理
Write-Host "==> 4/5 清理影子库与临时文件" -ForegroundColor Cyan
& docker exec $Container sh -c "$mysqlBase -e 'DROP DATABASE IF EXISTS $ShadowDb;'" | Out-Null
& docker exec $Container sh -c 'rm -f /tmp/p13-drill.sql.gz' | Out-Null

# 5) 结论
Write-Host "==> 5/5 结论" -ForegroundColor Cyan
if ($mismatch.Count -gt 0) { Fail ("行数不一致: " + ($mismatch -join '; ')) }
if (Get-ChildItem $backupDir -Filter "$($Database)_*.sql.gz" | Where-Object { $_.LastWriteTime -lt (Get-Date).AddMinutes(-1) } | Measure-Object |
    Select-Object -ExpandProperty Count) { Write-Host "    （历史备份保留，按 retention 清理）" }
Write-Host "DRILL_OK backup=$($dump.Name) shadow=$ShadowDb dropped=true tables=$($tables.Count)" -ForegroundColor Green
exit 0
