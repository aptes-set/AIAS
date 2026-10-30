# =============================================================
# 结构一致性检查：运行库 vs init.sql（新装形态）
#
# 为什么需要它：本项目踩过——后端实体映射了 3 个列，但 init.sql 从没建过。
# 老环境正常，全新部署直接 "Unknown column"。这类漂移只能靠比对发现。
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\check-schema-parity.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\check-schema-parity.ps1 -KeepContainer
#
# 退出码：0 = 完全一致；1 = 有差异（会打印前 20 条）
# =============================================================
[CmdletBinding()]
param(
    [string]$InitSql = "D:\projects\sentinel-docker\mysql\init.sql",
    [string]$LiveContainer = "sentinel-mysql",
    [string]$LiveDb = "sentinel_x",
    [string]$LivePassword = "",
    [string]$Image = "mysql:8.0",
    [switch]$KeepContainer
)

# docker 会把 mysql 客户端告警/连接失败写到 stderr；Stop 模式会把它当致命错误。
# 这里统一 Continue，由脚本自己判断成败（每步都显式检查结果）。
$ErrorActionPreference = "Continue"
$testContainer = "sx-parity-test"

function Write-Info { param([string]$Msg) Write-Host "[parity] $Msg" -ForegroundColor Green }
function Write-Bad { param([string]$Msg) Write-Host "[parity] $Msg" -ForegroundColor Red }

if (-not (Test-Path -LiteralPath $InitSql)) { Write-Bad "init.sql 不存在：$InitSql"; exit 1 }
$InitSql = (Resolve-Path -LiteralPath $InitSql).Path

$livePass = $LivePassword
if (-not $livePass) {
    $livePass = (docker exec $LiveContainer printenv MYSQL_ROOT_PASSWORD) 2>$null
    if (-not $livePass) { Write-Bad "读取 $LiveContainer 的 MYSQL_ROOT_PASSWORD 失败"; exit 1 }
    $livePass = $livePass.Trim()
}

$colQuery = "SELECT CONCAT_WS('|',TABLE_NAME,COLUMN_NAME,COLUMN_TYPE,IS_NULLABLE,IFNULL(COLUMN_DEFAULT,'~'),IFNULL(EXTRA,'')) " +
            "FROM information_schema.columns WHERE TABLE_SCHEMA='$LiveDb' AND TABLE_NAME<>'schema_migrations' " +
            "ORDER BY TABLE_NAME,COLUMN_NAME"
$idxQuery = "SELECT CONCAT_WS('|',TABLE_NAME,INDEX_NAME,NON_UNIQUE,COLS) FROM (" +
            "SELECT TABLE_NAME,INDEX_NAME,NON_UNIQUE,GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) AS COLS " +
            "FROM information_schema.statistics WHERE TABLE_SCHEMA='$LiveDb' " +
            "GROUP BY TABLE_NAME,INDEX_NAME,NON_UNIQUE) t ORDER BY TABLE_NAME,INDEX_NAME"

# ---------- 1. 启动临时库（用 init.sql 模拟"全新部署"） ----------
Write-Info "启动临时 MySQL（$Image）执行 init.sql 作为新装形态 ..."
docker rm -f $testContainer 2>$null | Out-Null
docker run -d --name $testContainer `
    -e MYSQL_ROOT_PASSWORD=parity_root -e MYSQL_DATABASE=$LiveDb `
    -v "${InitSql}:/docker-entrypoint-initdb.d/01-schema.sql:ro" $Image | Out-Null

# 就绪判定不能只看「能连上」：entrypoint 期间 MySQL 已经可连，但 init.sql 还在跑。
# 这里等「表数连续两次不变且 >= 30」，才算初始化完成。
$prev = -1
$stable = 0
$ready = $false
for ($i = 1; $i -le 90; $i++) {
    $n = docker exec -e "MYSQL_PWD=parity_root" $testContainer mysql -uroot -N -e `
        "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='$LiveDb'" 2>$null
    if ($n -match '^\d+$') {
        $cur = [int]$n
        if ($cur -eq $prev -and $cur -ge 30) { $stable++; if ($stable -ge 2) { $ready = $true; break } }
        else { $stable = 0 }
        $prev = $cur
    }
    Start-Sleep -Seconds 3
}
if (-not $ready) { Write-Bad "临时库初始化超时（最后表数=$prev）"; docker logs $testContainer --tail 20; exit 1 }
Write-Info "临时库初始化完成（$prev 张表）"

# ---------- 2. 比对 ----------
$liveCols = @(docker exec -e "MYSQL_PWD=$livePass" $LiveContainer mysql -uroot -N -e $colQuery $LiveDb 2>$null)
$freshCols = @(docker exec -e "MYSQL_PWD=parity_root" $testContainer mysql -uroot -N -e $colQuery $LiveDb 2>$null)
$liveIdx = @(docker exec -e "MYSQL_PWD=$livePass" $LiveContainer mysql -uroot -N -e $idxQuery $LiveDb 2>$null)
$freshIdx = @(docker exec -e "MYSQL_PWD=parity_root" $testContainer mysql -uroot -N -e $idxQuery $LiveDb 2>$null)

if (-not $KeepContainer) { docker rm -f $testContainer 2>$null | Out-Null }

$colDiff = @(Compare-Object $liveCols $freshCols)
$idxDiff = @(Compare-Object $liveIdx $freshIdx)

Write-Info "运行库：$($liveCols.Count) 列 / $($liveIdx.Count) 索引"
Write-Info "新装库：$($freshCols.Count) 列 / $($freshIdx.Count) 索引"

$total = $colDiff.Count + $idxDiff.Count
if ($total -eq 0) {
    Write-Info "SCHEMA PARITY: OK"
    exit 0
}

Write-Bad "SCHEMA PARITY: 有 $total 处差异（<= 仅运行库 / => 仅新装库）"
$colDiff | Select-Object -First 20 | ForEach-Object { Write-Host ("  {0} {1}" -f $_.SideIndicator, $_.InputObject) }
$idxDiff | Select-Object -First 20 | ForEach-Object { Write-Host ("  {0} {1}" -f $_.SideIndicator, $_.InputObject) }
exit 1
