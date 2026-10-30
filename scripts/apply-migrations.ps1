# =============================================================
# 数据库迁移执行器（幂等，可反复运行）
#
# 用途：把 migration/V*.sql 里**尚未执行**的脚本按版本顺序应用到 sentinel_x。
#   - 全新部署：init.sql 已是最新结构，本脚本只做"登记"，不产生改动；
#   - 存量升级：补齐 V2..Vn，实现"一键升级"而不用手工敲 mysql 命令。
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\apply-migrations.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\apply-migrations.ps1 -DryRun
#
# 安全：口令通过 MYSQL_PWD 传入容器，不出现在命令行参数里；执行前打印将要应用的版本。
# =============================================================
[CmdletBinding()]
param(
    [switch]$DryRun,
    [string]$Container = "sentinel-mysql",
    [string]$MigrationDir = ""
)

$ErrorActionPreference = "Stop"

function Write-Info { param([string]$Msg) Write-Host "[migrate] $Msg" -ForegroundColor Green }
function Write-Warn2 { param([string]$Msg) Write-Host "[migrate] $Msg" -ForegroundColor Yellow }
function Die { param([string]$Msg) Write-Host "[migrate][错误] $Msg" -ForegroundColor Red; exit 1 }

# 仓库根目录：本脚本在 <repo>/scripts/ 下
$root = Split-Path -Parent $PSScriptRoot
if (-not $MigrationDir) { $MigrationDir = Join-Path $root "migration" }
if (-not (Test-Path -LiteralPath $MigrationDir)) { Die "迁移目录不存在：$MigrationDir" }

# ---------- 1. 容器就绪检查 ----------
$names = @(docker ps --filter "name=$Container" --format "{{.Names}}")
if ($names -notcontains $Container) { Die "容器 $Container 未运行，请先 docker compose up -d mysql" }

$db = (docker exec $Container printenv MYSQL_DATABASE) 2>$null
if (-not $db) { $db = "sentinel_x" }
$db = $db.Trim()
$dbPass = (docker exec $Container printenv MYSQL_ROOT_PASSWORD) 2>$null
if (-not $dbPass) { Die "读取 MYSQL_ROOT_PASSWORD 失败" }
$dbPass = $dbPass.Trim()

function Invoke-Db {
    param([string]$Sql)
    $out = docker exec -e "MYSQL_PWD=$dbPass" $Container mysql -uroot --default-character-set=utf8mb4 -N -B -e $Sql $db 2>&1
    return @{ Code = $LASTEXITCODE; Out = ($out -join "`n") }
}

# ---------- 2. 登记表 ----------
$r = Invoke-Db "CREATE TABLE IF NOT EXISTS schema_migrations (version varchar(32) NOT NULL, applied_at datetime NOT NULL DEFAULT CURRENT_TIMESTAMP, note varchar(255) DEFAULT NULL, PRIMARY KEY (version)) ENGINE=InnoDB DEFAULT CHARSET=utf8mb4 COLLATE=utf8mb4_unicode_ci;"
if ($r.Code -ne 0) { Die "创建 schema_migrations 失败：$($r.Out)" }

$r = Invoke-Db "SELECT version FROM schema_migrations;"
if ($r.Code -ne 0) { Die "读取 schema_migrations 失败：$($r.Out)" }
$applied = @()
if ($r.Out.Trim()) { $applied = $r.Out.Trim() -split "`r?`n" | ForEach-Object { $_.Trim() } }

# ---------- 3. 待应用脚本 ----------
$files = Get-ChildItem -LiteralPath $MigrationDir -Filter "V*__*.sql" -File |
    Where-Object { $_.Name -match '^V(\d+)__' } |
    ForEach-Object {
        $null = $_.Name -match '^V(\d+)__'
        [pscustomobject]@{ Version = "V$($Matches[1])"; Number = [int]$Matches[1]; Path = $_.FullName; Name = $_.Name }
    } |
    Where-Object { $_.Number -ge 2 } |          # V1 是基线，由 init.sql 承担
    Sort-Object Number

# 已登记但脚本缺失的版本（提示，不阻断）
$fileVersions = @($files | ForEach-Object { $_.Version })
$orphan = @($applied | Where-Object { $_ -match '^V' -and $fileVersions -notcontains $_ })
if ($orphan.Count -gt 0) {
    Write-Warn2 "以下版本已登记但找不到脚本（历史脚本可能被清理）：$($orphan -join ', ')"
}

$pending = @($files | Where-Object { $applied -notcontains $_.Version })

Write-Info "容器=$Container 数据库=$db 已登记=$($applied.Count) 待应用=$($pending.Count)"
if ($pending.Count -eq 0) {
    Write-Info "无待应用迁移（已是最新）"
    exit 0
}

foreach ($m in $pending) { Write-Info "  -> $($m.Name)" }

if ($DryRun) {
    Write-Warn2 "DryRun：未执行任何 SQL"
    exit 0
}

# ---------- 4. 逐个应用 ----------
foreach ($m in $pending) {
    Write-Info "应用 $($m.Version) ..."
    $tmp = "/tmp/sx_migrate_$($m.Version).sql"
    docker cp $m.Path "$($Container):$tmp" | Out-Null
    if ($LASTEXITCODE -ne 0) { Die "复制 $($m.Name) 到容器失败" }

    $apply = docker exec -e "MYSQL_PWD=$dbPass" $Container bash -c "mysql -uroot --default-character-set=utf8mb4 '$db' < '$tmp' 2>&1"
    $code = $LASTEXITCODE
    docker exec $Container rm -f $tmp 2>$null | Out-Null

    if ($code -ne 0) {
        # 迁移脚本自带"重复执行安全"设计；真失败说明 SQL 有语法或数据冲突
        Die "应用 $($m.Version) 失败：`n$($apply -join "`n")"
    }

    $note = ($m.Name -replace "'", "''")
    $r = Invoke-Db "INSERT INTO schema_migrations(version, note) VALUES ('$($m.Version)', '$note') ON DUPLICATE KEY UPDATE note=VALUES(note);"
    if ($r.Code -ne 0) { Die "登记 $($m.Version) 失败：$($r.Out)" }
    Write-Info "完成 $($m.Version)"
}

# ---------- 5. 结果 ----------
$r = Invoke-Db "SELECT COUNT(*) FROM schema_migrations;"
Write-Info "迁移完成，已登记版本数=$($r.Out.Trim())"
