#Requires -Version 5.1
<#
.SYNOPSIS
    AIAS L1 变体靶场（aias-lab-l1）一条命令起：build + up + 等 healthy + 容器间可达性自检。

.DESCRIPTION
    - 构建/启动 labs/L1/docker-compose.lab-l1.yml（容器名 aias-lab-l1，端口 18100）；
    - 等到 docker healthcheck 变 healthy，并真请求 http://127.0.0.1:18100/healthz；
    - 打印容器在 sentinel-net 上的地址，并从 aias-ai 容器内验证 `lab-l1:18100` 可达；
    - 退出码 0 = 起好了且可达；1 = 任一步失败。

.PARAMETER BaseUrl
    宿主侧健康检查地址，默认 http://127.0.0.1:18100

.PARAMETER NoBuild
    跳过 docker compose build（镜像已构建过时用）

.PARAMETER TimeoutSec
    等待 healthy 的最长秒数，默认 240

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\labs\start_lab_l1.ps1

.EXAMPLE
    powershell -NoProfile -ExecutionPolicy Bypass -File scripts\labs\start_lab_l1.ps1 -NoBuild

.NOTES
    靶场是故意有漏洞的本地目标；flag 每次启动随机生成，不要把 18100 暴露到公网。
#>
[CmdletBinding()]
param(
    [string]$BaseUrl = "http://127.0.0.1:18100",
    [switch]$NoBuild,
    [int]$TimeoutSec = 240
)

Set-StrictMode -Version Latest
# 注意：docker compose 把进度写在 stderr；PS 5.1 下 Stop 会把 stderr 当终止错误，故用 Continue
# 并逐步检查 $LASTEXITCODE。
$ErrorActionPreference = "Continue"

# 让重定向输出按 UTF-8 落盘（Windows PowerShell 5.1 默认 CP936，会把中文写成乱码）
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { }

function Write-Step([string]$Message) {
    Write-Host "==> $Message" -ForegroundColor Cyan
}

function Stop-Lab([string]$Message) {
    Write-Host "[FAIL] $Message" -ForegroundColor Red
    exit 1
}

function Invoke-Compose {
    param(
        [Parameter(Mandatory = $true)][string]$Action,
        [string[]]$ExtraArgs = @()
    )
    Push-Location $labDir
    try {
        $composeArgs = @("compose", "-f", $composeFile, $Action) + $ExtraArgs
        & docker @composeArgs 2>&1 | ForEach-Object { Write-Host "    $_" -ForegroundColor DarkGray }
        if ($LASTEXITCODE -ne 0) {
            Stop-Lab "docker $($composeArgs -join ' ') 失败（exit $LASTEXITCODE）"
        }
    }
    finally {
        Pop-Location
    }
}

$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$labDir = Join-Path $repoRoot "labs\L1"
$composeFile = "docker-compose.lab-l1.yml"
$containerName = "aias-lab-l1"

Write-Step "检查 docker 与 compose 文件"
& docker version --format '{{.Server.Version}}' | Out-Null
if ($LASTEXITCODE -ne 0) { Stop-Lab "docker daemon 不可用" }
if (-not (Test-Path (Join-Path $labDir $composeFile))) {
    Stop-Lab "找不到 $labDir\$composeFile"
}

if (-not $NoBuild) {
    Write-Step "docker compose build（首次约 1-2 分钟；网络差可设 `$env:PIP_INDEX_URL 指向镜像源）"
    Invoke-Compose -Action "build"
}
else {
    Write-Step "跳过 build（-NoBuild）"
}

Write-Step "docker compose up -d"
Invoke-Compose -Action "up" -ExtraArgs @("-d")

Write-Step "等待 healthcheck 变 healthy（最多 ${TimeoutSec}s）"
$deadline = (Get-Date).AddSeconds($TimeoutSec)
$status = "unknown"
while ((Get-Date) -lt $deadline) {
    $raw = & docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' $containerName 2>$null
    if ($LASTEXITCODE -eq 0 -and $raw) {
        $status = ($raw | Select-Object -First 1).Trim()
    }
    if ($status -eq "healthy") { break }
    Start-Sleep -Seconds 3
}
if ($status -ne "healthy") {
    Write-Host "--- docker ps ---" -ForegroundColor Yellow
    & docker ps --filter "name=$containerName"
    Write-Host "--- 最近日志 ---" -ForegroundColor Yellow
    & docker logs --tail 40 $containerName 2>&1
    Stop-Lab "等待 healthy 超时（最后状态: $status）"
}

Write-Step "宿主侧健康检查 $BaseUrl/healthz"
$healthUrl = "$($BaseUrl.TrimEnd('/'))/healthz"
$healthRaw = & curl.exe -sS -m 5 $healthUrl 2>$null
if ($LASTEXITCODE -ne 0 -or -not $healthRaw) {
    Stop-Lab "宿主访问 $healthUrl 失败（curl exit $LASTEXITCODE）"
}
$health = $healthRaw | ConvertFrom-Json
if ($health.status -ne "ok") { Stop-Lab "healthz 返回异常: $($health | ConvertTo-Json -Compress)" }
Write-Host ("    " + ($health | ConvertTo-Json -Compress)) -ForegroundColor Green

Write-Step "容器与网络地址"
& docker ps --filter "name=$containerName" --format "table {{.Names}}`t{{.Status}}`t{{.Ports}}"
$sentinelIp = ""
$networksJson = & docker inspect -f '{{json .NetworkSettings.Networks}}' $containerName 2>$null
if ($LASTEXITCODE -eq 0 -and $networksJson) {
    $networks = $networksJson | ConvertFrom-Json
    if ($networks.PSObject.Properties.Name -contains "sentinel-net") {
        $sentinelIp = $networks.'sentinel-net'.IPAddress
    }
}
if ($sentinelIp) { Write-Host "    sentinel-net IP: $sentinelIp" }

Write-Step "容器间可达性：从 aias-ai 访问 lab-l1:18100"
$aiRunning = (& docker ps --format '{{.Names}}' | Where-Object { $_ -eq "aias-ai" })
if ($aiRunning) {
    & docker exec aias-ai python -c "import httpx; print(httpx.get('http://lab-l1:18100/healthz', timeout=5).json())"
    if ($LASTEXITCODE -ne 0) {
        Stop-Lab "aias-ai 无法访问 http://lab-l1:18100/healthz（检查 sentinel-net 与容器名解析）"
    }
}
else {
    Write-Host "    [WARN] aias-ai 未运行，跳过容器间可达性检查" -ForegroundColor Yellow
}

$backendRunning = (& docker ps --format '{{.Names}}' | Where-Object { $_ -eq "aias-backend" })
if ($backendRunning) {
    $backendBody = & docker exec aias-backend curl -s -m 5 "http://lab-l1:18100/healthz"
    if ($LASTEXITCODE -eq 0) { Write-Host "    aias-backend: $backendBody" } else {
        Write-Host "    [WARN] aias-backend curl 访问失败（靶场仍可由 aias-ai 访问）" -ForegroundColor Yellow
    }
}

Write-Host ""
Write-Host "== L1 靶场就绪 ==" -ForegroundColor Green
Write-Host "  宿主:        http://127.0.0.1:18100"
Write-Host "  ai 容器内:   http://lab-l1:18100 （别名 http://aias-lab-l1:18100 也可）"
Write-Host "  首杀验证:    python scripts\labs\verify_lab_l1.py"
exit 0
