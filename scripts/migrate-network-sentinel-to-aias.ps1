<#
.SYNOPSIS
  P10 品牌统一：Docker 网络 sentinel-net 迁到 aias-net（一次性、可回滚、默认只演算）。

.DESCRIPTION
  为什么做成脚本而不是直接改文件：
  网络改名必须 recreate 整张网（所有容器重建），而 lab L2 的「来源网段」判定、
  G-03「空 volume 部署 16/16」都依赖网络本体；改文件不改网络会让运行中的栈与
  仓库不一致，所以改动集中到这里，由主代理在验收窗口外一次性执行。

  一键执行（等价于：备份 → compose down → 逐文件替换 → 兼容别名 → compose up -d → 冒烟）：

      powershell -NoProfile -ExecutionPolicy Bypass -File scripts\migrate-network-sentinel-to-aias.ps1 -Apply

  只演算（打印将要修改的 file:line，不动任何文件）：

      powershell -NoProfile -ExecutionPolicy Bypass -File scripts\migrate-network-sentinel-to-aias.ps1 -DryRun

  回滚（一条命令：还原备份文件 → 删 aias-net → compose up -d）：

      powershell -NoProfile -ExecutionPolicy Bypass -File scripts\migrate-network-sentinel-to-aias.ps1 -Rollback

  参数：
    -Apply              真改（不带 -Apply 时等价于 -DryRun）
    -Rollback           从最近一次备份回滚
    -BackupRoot <dir>   备份根目录（默认 docs\evidence\P10\net-rename-backup-<stamp>）
    -Force              跳过 .global_running 等待与确认提示（CI 用）
    -WaitGlobalMinutes  .global_running 最长等待分钟数（默认 90）
    -WithG03            冒烟里额外跑 scripts\verify-fresh-deploy.ps1 -Network aias-net（G-03，慢）

  兼容策略（保留一个版本）：
    * 物理网络改名为 aias-net；compose / labs / scripts 全部引用 aias-net；
    * 额外 `docker network create sentinel-net` 建一张**空网络**，让仓库外老脚本的
      `docker run --network sentinel-net` 仍然能起容器（它连不到 aias-net 上的服务，
      只是不报 "network not found"）；下一个大版本删掉这条别名。
    * 包名 com.sentinel.sentinel_x、数据库名 sentinel_x、MYSQL_USER=sentinel 一律不动。

  验收后必须人工确认的两件事：
    1. labs/L2 的「非内网来源 403」——重建后 lab-l2-internal 的网段可能变，
       `LAB_INTERNAL_CIDR` 是按 compose 里钉死的 subnet 写的（172.30.77.0/24），
       recreate 后要重跑 scripts\labs\verify_p6_03_ssrf_oob.py 确认还是 403。
    2. G-03 scripts\verify-fresh-deploy.ps1 的 -Network 默认值已随替换变成 aias-net，
       空 volume 部署 16/16 要在新网络上重跑一次。
#>
[CmdletBinding()]
param(
    [switch]$Apply,
    [switch]$DryRun,
    [switch]$Rollback,
    [string]$BackupRoot = "",
    [switch]$Force,
    [int]$WaitGlobalMinutes = 90,
    [switch]$WithG03
)

# -DryRun 是默认行为（不带 -Apply 就是演算）；显式传 -DryRun 与 -Apply 互斥
if ($DryRun -and $Apply) { throw '-DryRun 与 -Apply 互斥：演算就只带 -DryRun，真跑就只带 -Apply' }

$ErrorActionPreference = 'Stop'
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { }

$root = Split-Path -Parent $PSScriptRoot
$dockerDir = Join-Path (Split-Path -Parent $root) 'AIAS-docker'
$composeFile = Join-Path $dockerDir 'docker-compose.yml'
$globalRunning = Join-Path $root 'docs\evidence\acceptance\_phaseA\.global_running'
$oldName = 'sentinel-net'
$newName = 'aias-net'
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
if (-not $BackupRoot) { $BackupRoot = Join-Path $root "docs\evidence\P10\net-rename-backup-$stamp" }
$manifestPath = Join-Path $BackupRoot 'manifest.json'

# 只扫这些范围（docs/ 里的历史记录保持原样；二进制按扩展名跳过）
$scanRoots = @(
    (Join-Path $dockerDir ''),      # docker-compose.yml / .env / *.override.yml
    (Join-Path $root 'labs'),
    (Join-Path $root 'scripts')
)
$binaryExt = @('.png', '.jpg', '.jpeg', '.gif', '.ico', '.zip', '.jar', '.pyc',
               '.so', '.dll', '.exe', '.pdf', '.woff', '.woff2', '.ttf', '.class')

function Write-Step([string]$msg) { Write-Host "[migrate] $msg" -ForegroundColor Cyan }
function Write-Ok([string]$msg) { Write-Host "[ OK ] $msg" -ForegroundColor Green }
function Write-Warn2([string]$msg) { Write-Host "[WARN] $msg" -ForegroundColor Yellow }

function Get-TargetFiles {
    $files = @()
    foreach ($r in $scanRoots) {
        if (-not (Test-Path $r)) { continue }
        $item = Get-Item $r
        if (-not $item.PSIsContainer) { $files += $item; continue }
        foreach ($f in Get-ChildItem $r -Recurse -File -ErrorAction SilentlyContinue) {
            if ($f.FullName -match '\\node_modules\\|\\__pycache__\\|\\\.git\\|\\target\\|\\artifacts\\') { continue }
            if ($binaryExt -contains $f.Extension.ToLower()) { continue }
            $files += $f
        }
    }
    return $files
}

function Get-Hits {
    $hits = @()
    foreach ($f in Get-TargetFiles) {
        try { $text = [IO.File]::ReadAllText($f.FullName, [Text.Encoding]::UTF8) } catch { continue }
        $lines = $text -split "`r?`n"
        for ($i = 0; $i -lt $lines.Count; $i++) {
            if ($lines[$i] -match [regex]::Escape($oldName)) {
                $hits += [pscustomobject]@{ File = $f.FullName; Line = ($i + 1); Text = $lines[$i].Trim() }
            }
        }
    }
    return $hits
}

function Test-Functional([string]$text) {
    # 判定是否“功能性引用”（要跟着改语义）还是纯注释/文档
    $t = $text.Trim()
    if ($t.StartsWith('#')) { return 'comment' }
    return 'functional'
}

# ------------------------------------------------------------------ 预检
function Assert-NoAcceptanceRunning {
    if ($Force) { Write-Warn2 '-Force：跳过 .global_running 等待'; return }
    if (-not (Test-Path $globalRunning)) { return }
    Write-Warn2 "检测到验收在跑：$globalRunning"
    Write-Step "最多等 $WaitGlobalMinutes 分钟（每 20 秒查一次）..."
    $deadline = (Get-Date).AddMinutes($WaitGlobalMinutes)
    while (Test-Path $globalRunning) {
        if ((Get-Date) -gt $deadline) { throw "等待超时：$globalRunning 仍在。等验收结束或加 -Force。" }
        Start-Sleep -Seconds 20
    }
    Write-Ok '验收已结束，继续'
}

function Assert-Docker {
    if (-not (Get-Command docker -ErrorAction SilentlyContinue)) { throw '找不到 docker 命令' }
    docker ps --format '{{.Names}}' | Out-Null
    if ($LASTEXITCODE -ne 0) { throw 'docker daemon 不可用' }
}

function Invoke-Compose([string[]]$composeArgs) {
    Push-Location $dockerDir
    try {
        & docker compose -f $composeFile @composeArgs
        $code = $LASTEXITCODE
    } finally { Pop-Location }
    return $code
}

function Wait-Healthy([int]$TimeoutSec = 300) {
    $deadline = (Get-Date).AddSeconds($TimeoutSec)
    while ((Get-Date) -lt $deadline) {
        $statuses = docker ps -a --filter 'name=aias-' --format '{{.Names}}|{{.Status}}'
        $bad = @($statuses | Where-Object { $_ -match 'starting|unhealthy|Restarting|Exited' })
        $running = @($statuses | Where-Object { $_ -match '\|Up ' })
        if ($bad.Count -eq 0 -and $running.Count -ge 8) { return @{ ok = $true; detail = ($statuses -join '; ') } }
        Start-Sleep -Seconds 5
    }
    return @{ ok = $false; detail = (docker ps -a --filter 'name=aias-' --format '{{.Names}}|{{.Status}}' | Out-String) }
}

# ------------------------------------------------------------------ 冒烟
function Invoke-Smoke {
    $fail = 0
    $names = @('aias-mysql', 'aias-redis', 'aias-rabbitmq', 'aias-backend', 'aias-engine',
               'aias-qdrant', 'aias-ai', 'aias-sandbox', 'aias-engine-tools', 'aias-frontend')
    $running = @(docker ps --format '{{.Names}}')
    foreach ($n in $names) {
        if ($running -notcontains $n) { Write-Warn2 "容器未运行：$n"; $fail++ }
    }
    if ($fail -eq 0) { Write-Ok "10 个 aias-* 容器都在运行" }

    Write-Step 'aias-ai 内解析 backend / sk-aias-net 归属性'
    $probe = docker exec aias-ai python -c "import socket;print('backend=' + socket.gethostbyname('backend'))" 2>&1
    if ($LASTEXITCODE -ne 0 -or "$probe" -notmatch 'backend=') { Write-Warn2 "aias-ai 解析 backend 失败：$probe"; $fail++ }
    else { Write-Ok "$probe" }

    $netInfo = docker network inspect $newName --format '{{range .Containers}}{{.Name}} {{end}}' 2>&1
    if ($LASTEXITCODE -ne 0) { Write-Warn2 "网络 $newName 不存在"; $fail++ }
    else { Write-Ok "网络 $newName 上的容器：$netInfo" }

    $compat = docker network inspect $oldName --format '{{.Name}}' 2>&1
    if ($LASTEXITCODE -eq 0) { Write-Ok "兼容别名网络仍在：$compat（空网络，供老脚本 docker run --network $oldName）" }

    if ($WithG03) {
        Write-Step 'G-03：空 volume 部署 16/16（scripts\verify-fresh-deploy.ps1 -Network aias-net）'
        Push-Location $root
        try { & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $root 'scripts\verify-fresh-deploy.ps1') -Network $newName }
        finally { Pop-Location }
        if ($LASTEXITCODE -ne 0) { Write-Warn2 'G-03 失败，回滚：加 -Rollback 重跑本脚本'; $fail++ }
    }
    return $fail
}

# ------------------------------------------------------------------ 备份 / 还原
function Backup-Files($hits) {
    New-Item -ItemType Directory -Force -Path $BackupRoot | Out-Null
    $files = $hits | Select-Object -ExpandProperty File -Unique
    $map = @()
    foreach ($f in $files) {
        $rel = $f.Substring($root.Length).TrimStart('\')
        if ($f.StartsWith($dockerDir)) { $rel = 'AIAS-docker\' + $f.Substring($dockerDir.Length).TrimStart('\') }
        $safe = ($rel -replace '[\\/:]', '__')
        $dst = Join-Path $BackupRoot $safe
        Copy-Item -LiteralPath $f -Destination $dst -Force
        $map += [pscustomobject]@{ original = $f; backup = $dst; rel = $rel }
    }
    $map | ConvertTo-Json -Depth 3 | Set-Content -Path $manifestPath -Encoding UTF8
    Write-Ok "备份 $($map.Count) 个文件 → $BackupRoot"
}

function Restore-Files {
    if (-not (Test-Path $manifestPath)) { throw "找不到备份清单：$manifestPath（用 -BackupRoot 指定那次的目录）" }
    $map = Get-Content $manifestPath -Raw -Encoding UTF8 | ConvertFrom-Json
    foreach ($m in $map) {
        if (Test-Path $m.backup) {
            Copy-Item -LiteralPath $m.backup -Destination $m.original -Force
            Write-Host "  还原 $($m.rel)"
        } else { Write-Warn2 "备份缺失：$($m.backup)" }
    }
    Write-Ok "已还原 $(@($map).Count) 个文件"
}

# ------------------------------------------------------------------ 替换（字节级，保 BOM / 保原编码）
function Replace-All($hits) {
    $files = $hits | Select-Object -ExpandProperty File -Unique
    $latin1 = [Text.Encoding]::GetEncoding(28591)   # 1:1 byte<->char，只替换 ASCII 子串，不会破坏 UTF-8/BOM/历史 mojibake
    $changed = 0
    foreach ($f in $files) {
        $bytes = [IO.File]::ReadAllBytes($f)
        $text = $latin1.GetString($bytes)
        if ($text.IndexOf($oldName, [StringComparison]::Ordinal) -lt 0) { continue }
        $new = $text.Replace($oldName, $newName)
        [IO.File]::WriteAllBytes($f, $latin1.GetBytes($new))
        $changed++
    }
    Write-Ok "替换完成：$changed 个文件（$oldName → $newName）"
    return $changed
}

# ------------------------------------------------------------------ 主流程
$hits = Get-Hits
if ($hits.Count -eq 0) {
    Write-Ok "仓库内已没有 $oldName 引用（可能已迁移完成）"
} else {
    Write-Step "扫描到 $($hits.Count) 处 $oldName 引用"
    foreach ($h in $hits) {
        $rel = $h.File.Substring($root.Length).TrimStart('\')
        if ($h.File.StartsWith($dockerDir)) { $rel = 'AIAS-docker\' + $h.File.Substring($dockerDir.Length).TrimStart('\') }
        Write-Host ("  {0}:{1}: {2}" -f $rel, $h.Line, $h.Text)
    }
}

if ($Rollback) {
    Write-Step '回滚开始'
    if (Test-Path $manifestPath) {
        Push-Location $dockerDir
        try { & docker compose -f $composeFile down | Out-Null } finally { Pop-Location }
        Restore-Files
        docker network rm $newName 2>$null | Out-Null
        $code = Invoke-Compose @('up', '-d')
        if ($code -ne 0) { throw "compose up 失败（exit=$code）" }
        $h = Wait-Healthy
        if (-not $h.ok) { Write-Warn2 "健康检查未过：$($h.detail)" } else { Write-Ok '回滚后容器健康' }
    } else {
        Write-Warn2 "没有备份清单（$manifestPath），只重建：
        1) 手工把 aias-net 改回 $oldName
        2) docker network rm aias-net
        3) docker compose -f $composeFile up -d"
    }
    exit 0
}

if (-not $Apply) {
    Write-Host ''
    Write-Step 'DRY RUN：以上为将被修改的位置，未改动任何文件。'
    Write-Host '  真跑： -Apply'
    Write-Host '  回滚： -Rollback'
    exit 0
}

if (-not $Force) {
    Write-Host ''
    Write-Warn2 '这一步会 recreate 整张网络（所有容器重建）。输入 YES 继续：'
    $answer = Read-Host
    if ($answer -ne 'YES') { Write-Warn2 '已取消'; exit 1 }
}

Assert-Docker
Assert-NoAcceptanceRunning

if (-not (Test-Path $composeFile)) { throw "找不到 compose 文件：$composeFile" }

Write-Step '1/6 备份将要修改的文件'
Backup-Files $hits

Write-Step '2/6 compose down（先停栈，避免半改状态）'
$code = Invoke-Compose @('down')
if ($code -ne 0) { Write-Warn2 "compose down 返回 $code（继续，可能是本来就停着）" }

Write-Step '3/6 逐文件替换 sentinel-net → aias-net'
Replace-All $hits | Out-Null

Write-Step "4/6 建兼容别名网络 $oldName（空网络，仅供老脚本 docker run --network $oldName）"
docker network create $oldName 2>$null | Out-Null
if ($LASTEXITCODE -eq 0) { Write-Ok "已创建兼容网络 $oldName" }
else { Write-Ok "兼容网络 $oldName 已存在（或创建失败但已存在），跳过" }

Write-Step '5/6 compose up -d'
$code = Invoke-Compose @('up', '-d')
if ($code -ne 0) { throw "compose up 失败（exit=$code）。回滚：-Rollback" }
$h = Wait-Healthy
if (-not $h.ok) {
    Write-Warn2 "容器未全部 healthy：$($h.detail)"
    Write-Warn2 '回滚： powershell -NoProfile -ExecutionPolicy Bypass -File scripts\migrate-network-sentinel-to-aias.ps1 -Rollback'
    exit 1
}
Write-Ok '容器全部 healthy'

Write-Step '6/6 冒烟'
$fail = Invoke-Smoke
if ($fail -gt 0) {
    Write-Warn2 "冒烟失败项：$fail"
    Write-Warn2 '回滚： powershell -NoProfile -ExecutionPolicy Bypass -File scripts\migrate-network-sentinel-to-aias.ps1 -Rollback'
    exit 1
}
Write-Ok "迁移完成。备份在 $BackupRoot"
Write-Host ''
Write-Host '回滚一条命令：' -ForegroundColor Yellow
Write-Host ("  powershell -NoProfile -ExecutionPolicy Bypass -File scripts\migrate-network-sentinel-to-aias.ps1 -Rollback -BackupRoot `"$BackupRoot`"")
Write-Host ''
Write-Host '迁移后必须补的两件事：'
Write-Host '  1) re-run scripts\labs\verify_p6_03_ssrf_oob.py（L2 的 172.30.77.0/24 判定）'
Write-Host '  2) re-run scripts\verify-fresh-deploy.ps1 -Network aias-net（G-03 16/16）'
exit 0
