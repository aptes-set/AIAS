# =============================================================
# 离线构建 backend / frontend 镜像（产物覆盖法）
#
# 适用：Docker Hub 直连不可用、`docker compose build` 在依赖下载阶段失败时。
# 做法：宿主机先离线产出 jar / dist，再覆盖进既有镜像（基础镜像不变）。
#
# 注意：仓库 .dockerignore 会排除 target/ 与 dist/，所以这里先把产物复制到
# 暂存目录，用暂存目录作为构建上下文。
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File .\scripts\build-images-offline.ps1
#   ... -SkipBackend / -SkipFrontend
# =============================================================
[CmdletBinding()]
param(
    [string]$SourceDir = "",
    [string]$DockerDir = "D:\projects\sentinel-docker",
    [switch]$SkipBackend,
    [switch]$SkipFrontend
)

$ErrorActionPreference = "Continue"

function Write-Info { param([string]$Msg) Write-Host "[image] $Msg" -ForegroundColor Green }
function Write-Bad { param([string]$Msg) Write-Host "[image] $Msg" -ForegroundColor Red }

if (-not $SourceDir) { $SourceDir = Split-Path -Parent $PSScriptRoot }
if (-not (Test-Path (Join-Path $DockerDir "docker-compose.yml"))) {
    Write-Bad "找不到 docker-compose.yml：$DockerDir"; exit 1
}

$backendDir = Join-Path $SourceDir "backend"
$frontendDir = Join-Path $SourceDir "frontend"

# ---------- backend ----------
if (-not $SkipBackend) {
    Write-Info "1/4 后台：离线打包（mvn -o -DskipTests package）"
    Push-Location $backendDir
    mvn -o -q -DskipTests package
    $code = $LASTEXITCODE
    Pop-Location
    if ($code -ne 0) { Write-Bad "maven 打包失败"; exit 1 }

    $jar = Get-ChildItem (Join-Path $backendDir "target\sentinel-x-*.jar") |
        Where-Object { $_.Name -notlike "*sources*" } | Select-Object -First 1
    if (-not $jar) { Write-Bad "找不到 jar"; exit 1 }
    Write-Info "    jar: $($jar.Name) ($([math]::Round($jar.Length/1MB,1)) MB)"

    Write-Info "2/4 后台：覆盖进镜像 sentinel-x/backend:4.0"
    $ctx = Join-Path $env:TEMP "sx-image-backend"
    Remove-Item -Recurse -Force $ctx -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force -Path $ctx | Out-Null
    Copy-Item $jar.FullName (Join-Path $ctx "app.jar") -Force

    docker build -f (Join-Path $DockerDir "docker\backend.artifact.Dockerfile") -t sentinel-x/backend:4.0 $ctx
    if ($LASTEXITCODE -ne 0) { Write-Bad "backend 镜像构建失败"; exit 1 }
    Remove-Item -Recurse -Force $ctx -ErrorAction SilentlyContinue
}

# ---------- frontend ----------
if (-not $SkipFrontend) {
    Write-Info "3/4 前端：离线构建 dist（vite build）"
    Push-Location $frontendDir
    npx vite build
    $code = $LASTEXITCODE
    Pop-Location
    if ($code -ne 0) { Write-Bad "vite build 失败"; exit 1 }

    Write-Info "4/4 前端：覆盖进镜像 sentinel-x/frontend:4.0"
    $ctx = Join-Path $env:TEMP "sx-image-frontend"
    Remove-Item -Recurse -Force $ctx -ErrorAction SilentlyContinue
    New-Item -ItemType Directory -Force -Path $ctx | Out-Null
    Copy-Item (Join-Path $frontendDir "dist") (Join-Path $ctx "dist") -Recurse -Force

    docker build -f (Join-Path $DockerDir "docker\frontend.artifact.Dockerfile") -t sentinel-x/frontend:4.0 $ctx
    if ($LASTEXITCODE -ne 0) { Write-Bad "frontend 镜像构建失败"; exit 1 }
    Remove-Item -Recurse -Force $ctx -ErrorAction SilentlyContinue
}

Write-Info "完成。重启服务使镜像生效："
Write-Host "    cd $DockerDir; docker compose up -d --no-deps --force-recreate backend frontend" -ForegroundColor Yellow
Write-Info "注意：这是等价构建（基础层沿用当前镜像）；对外发布请用标准 Dockerfile。"
