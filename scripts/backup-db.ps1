# =============================================================
# Sentinel-X 数据库备份脚本（Windows PowerShell）
#
# 自动探测部署形态：
#   1. docker compose 的 sentinel-mysql 容器 -> docker exec mysqldump；
#   2. 宿主机原生 MySQL（本机有 mysql 客户端时）-> 直连导出。
#
# 用法：
#   powershell -ExecutionPolicy Bypass -File scripts\backup-db.ps1 [-RetentionDays 14]
#
# 计划任务（每天 03:00，管理员 PowerShell 执行一次创建）：
#   $action  = New-ScheduledTaskAction -Execute "powershell" `
#                -Argument "-ExecutionPolicy Bypass -File D:\sentinel\projects\scripts\backup-db.ps1"
#   $trigger = New-ScheduledTaskTrigger -Daily -At 03:00
#   Register-ScheduledTask -TaskName "SentinelX-DBBackup" -Action $action -Trigger $trigger
#
# 备份文件：backups\sentinel_x_YYYYmmdd_HHMMSS.sql.gz
# =============================================================
param(
    [int]$RetentionDays = 14
)
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)

$dbName = if ($env:MYSQL_DATABASE) { $env:MYSQL_DATABASE } else { "sentinel_x" }
# 变量将进入容器内的 sh -c 命令字符串，先做严格白名单校验，杜绝命令注入
if ($dbName -notmatch '^[A-Za-z0-9_]+$') {
    Write-Error "非法数据库名：$dbName（仅允许字母/数字/下划线）"
    exit 1
}
$port = if ($env:MYSQL_PORT) { $env:MYSQL_PORT } else { "3306" }
if ($port -notmatch '^[0-9]+$') {
    Write-Error "非法端口：$port"
    exit 1
}
if ($RetentionDays -lt 0) {
    Write-Error "非法保留天数：$RetentionDays"
    exit 1
}
$backupDir = Join-Path (Get-Location) "backups"
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$out = Join-Path $backupDir "${dbName}_${stamp}.sql.gz"
New-Item -ItemType Directory -Force -Path $backupDir | Out-Null

# 读取口令（优先环境变量；未提供则从 .env 读取）
if (-not $env:MYSQL_ROOT_PASSWORD -and (Test-Path ".env")) {
    $line = Select-String -Path ".env" -Pattern "^MYSQL_ROOT_PASSWORD=(.+)$" | Select-Object -First 1
    if ($line) { $env:MYSQL_ROOT_PASSWORD = $line.Matches[0].Groups[1].Value }
}

Write-Host "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] 开始备份 $dbName -> $out"

$hasDockerMysql = $false
if (Get-Command docker -ErrorAction SilentlyContinue) {
    $hasDockerMysql = [bool](docker ps --format "{{.Names}}" | Select-String -Quiet "^sentinel-mysql$")
}

if ($hasDockerMysql) {
    $dump = (docker exec sentinel-mysql sh -c "exec mysqldump -uroot -p`$MYSQL_ROOT_PASSWORD --single-transaction --routines --triggers $dbName" | Out-String)
    # 经 gzip 压缩（借用 .NET GZipStream）
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($dump)
    $fs = [System.IO.File]::Create($out)
    $gz = New-Object System.IO.Compression.GZipStream($fs, [System.IO.Compression.CompressionLevel]::Optimal)
    try { $gz.Write($bytes, 0, $bytes.Length) } finally { $gz.Dispose(); $fs.Dispose() }
} elseif (Get-Command mysqldump -ErrorAction SilentlyContinue) {
    $env:MYSQL_PWD = $env:MYSQL_ROOT_PASSWORD
    $dump = (& mysqldump -h 127.0.0.1 -P 3306 -u root --single-transaction --routines --triggers $dbName | Out-String)
    $bytes = [System.Text.Encoding]::UTF8.GetBytes($dump)
    $fs = [System.IO.File]::Create($out)
    $gz = New-Object System.IO.Compression.GZipStream($fs, [System.IO.Compression.CompressionLevel]::Optimal)
    try { $gz.Write($bytes, 0, $bytes.Length) } finally { $gz.Dispose(); $fs.Dispose() }
} else {
    Write-Error "未找到 sentinel-mysql 容器，宿主机也没有 mysqldump 客户端，无法备份"
    exit 1
}

$size = (Get-Item $out).Length
if ($size -lt 200) {
    Write-Error "备份文件异常偏小（$size 字节），请检查数据库口令与连接"
    exit 1
}
Write-Host "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] 备份完成：$out（$size 字节）"

Get-ChildItem $backupDir -Filter "${dbName}_*.sql.gz" |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$RetentionDays) } |
    Remove-Item -Force
Write-Host "[$(Get-Date -Format 'yyyy-MM-dd HH:mm:ss')] 已清理 $RetentionDays 天前的过期备份"
