# B2 跨环境跑批（Windows）：起 aias-b2 栈 -> 跑 GLOBAL + 容器类阶段 -> 拆栈
# ASCII only on purpose (PowerShell 5.1 + BOM/quoting pitfalls).
#
# 前置：docker network create aias-b2-net（幂等，已存在会报错忽略）
#       docker build -t aias/ai-platform:3.13-b2 --build-arg PYTHON_VERSION=3.13 ..\AIAS\ai-platform
#
# 用法：powershell -NoProfile -ExecutionPolicy Bypass -File scripts\e2e\run_b2.ps1 -Stages "GLOBAL,MCP,PIVOT,PROTO"
[CmdletBinding()]
param(
    [string]$Stages = "GLOBAL",
    [switch]$SkipUp,
    [switch]$KeepUp
)
$ErrorActionPreference = "Continue"

$dockerDir = Join-Path (Split-Path -Parent (Split-Path -Parent $PSScriptRoot)) "AIAS-docker"
if (-not (Test-Path $dockerDir)) { $dockerDir = "D:\projects\AIAS-docker" }
$compose = @("-p", "aias-b2", "-f", "docker-compose.yml", "-f", "docker-compose.env-b2.local.yml")

Write-Output "=== B2 stack: $dockerDir ==="
& docker network create aias-b2-net 2>$null | Out-Null

if (-not $SkipUp) {
    Push-Location $dockerDir
    & docker compose @compose up -d mysql redis rabbitmq qdrant backend ai-platform engine-tools 2>&1 |
        Select-Object -Last 3
    Pop-Location
    Write-Output "waiting 150s for health..."
    Start-Sleep -Seconds 150
}

& docker ps --format "{{.Names}} {{.Status}}" | Select-String "b2" | Select-Object -First 8

$env:AIAS_MYSQL_CONTAINER = "aias-mysql-b2"
$env:AIAS_AI_CONTAINER = "aias-ai-b2"
$env:AIAS_ENGINE_TOOLS_CONTAINER = "aias-engine-tools-b2"
$env:AIAS_REDIS_CONTAINER = "aias-redis-b2"
Write-Output "env: $env:AIAS_MYSQL_CONTAINER / $env:AIAS_AI_CONTAINER"

$repo = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
foreach ($stage in ($Stages -split ",")) {
    $name = $stage.Trim()
    if (-not $name) { continue }
    Write-Output "=== stage $name on B2 ==="
    $out = & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repo "scripts\acceptance.ps1") -Stage $name 2>&1
    ($out | Select-String -Pattern "^结果:") | ForEach-Object { $_.Line }
    ($out | Select-String -Pattern "^\[FAIL\]") | Select-Object -First 3 | ForEach-Object { $_.Line }
}

if (-not $KeepUp) {
    Push-Location $dockerDir
    & docker compose @compose down 2>&1 | Select-Object -Last 1
    Pop-Location
    $left = (& docker ps --format "{{.Names}}" | Select-String "b2" | Measure-Object -Line).Lines
    Write-Output "B2 containers left: $left"
}
