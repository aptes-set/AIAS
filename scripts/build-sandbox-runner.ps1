# =============================================================
# 构建 P4-1 任务级沙箱执行者镜像（ADR-007）
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build-sandbox-runner.ps1
#
# 前置：sentinel-x/ai-platform:4.0 必须在本地（Docker Hub 直连不可用）。
# 做法：在本地基础镜像上 dpkg 安装固定版本 bubblewrap（deb 走 deb.debian.org +
#       sha256 校验），不依赖 Docker Hub，可复现。
# =============================================================
[CmdletBinding()]
param(
    [string]$SourceDir = "",
    [string]$Tag = "sentinel-x/sandbox-runner:4.0",
    [switch]$NoCache
)

$ErrorActionPreference = "Continue"

function Write-Info { param([string]$Msg) Write-Host "[runner] $Msg" -ForegroundColor Green }
function Write-Bad { param([string]$Msg) Write-Host "[runner] $Msg" -ForegroundColor Red }

if (-not $SourceDir) { $SourceDir = Split-Path -Parent $PSScriptRoot }
$aiDir = Join-Path $SourceDir "ai-platform"
$dockerfile = Join-Path $aiDir "docker\Dockerfile.runner"

if (-not (Test-Path $aiDir)) { Write-Bad "找不到 ai-platform：$aiDir"; exit 1 }
if (-not (Test-Path $dockerfile)) { Write-Bad "找不到 Dockerfile：$dockerfile"; exit 1 }

docker image inspect sentinel-x/ai-platform:4.0 2>$null | Out-Null
if ($LASTEXITCODE -ne 0) {
    Write-Bad "基础镜像 sentinel-x/ai-platform:4.0 不存在。先构建它："
    Write-Host "    cd $aiDir; docker build -t sentinel-x/ai-platform:4.0 ." -ForegroundColor Yellow
    exit 1
}

Write-Info "1/2 构建 $Tag（基础镜像本地；bubblewrap 固定 deb + sha256）"
if ($NoCache) {
    docker build --no-cache -f $dockerfile -t $Tag $aiDir
} else {
    docker build -f $dockerfile -t $Tag $aiDir
}
if ($LASTEXITCODE -ne 0) { Write-Bad "镜像构建失败"; exit 1 }

Write-Info "2/2 自检：镜像内 bwrap 可用"
$v = docker run --rm $Tag bwrap --version 2>&1
if (($v -join '') -notmatch 'bubblewrap') { Write-Bad "bwrap 自检失败：$v"; exit 1 }
Write-Info "OK：$Tag（$v）"
Write-Info "启动：cd $SourceDir\..\sentinel-docker; docker compose up -d --no-deps --force-recreate sentinel-sandbox 或 docker compose up -d sandbox-runner ai-platform"
