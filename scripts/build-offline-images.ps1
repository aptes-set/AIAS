# =============================================================
# 断网/内网环境：构建离线增量镜像并重启服务
#
# 前提：已有可用运行时镜像（sentinel-x/backend:4.0 等），只是代码更新。
# 不执行 apt/pip/npm/maven 联网步骤，只替换 jar/dist/app。
#
# 用法：
#   powershell -File scripts\build-offline-images.ps1
#   powershell -File scripts\build-offline-images.ps1 -SkipBackend
# =============================================================
[CmdletBinding()]
param(
    [switch]$SkipBackend,
    [switch]$SkipFrontend,
    [switch]$SkipAi,
    [switch]$Restart
)

$ErrorActionPreference = "Stop"
$repo = Split-Path -Parent $PSScriptRoot
$stage = Join-Path $repo "_stage\offline-images"
if (Test-Path $stage) { Remove-Item $stage -Recurse -Force }
New-Item -ItemType Directory -Force -Path $stage | Out-Null

function Info($m) { Write-Host "[offline-image] $m" -ForegroundColor Green }
function Die($m) { Write-Host "[offline-image][ERROR] $m" -ForegroundColor Red; exit 1 }

if (-not $SkipBackend) {
    Info "暂存 backend jar..."
    $jar = Get-ChildItem (Join-Path $repo "backend\target\sentinel-x-*.jar") -ErrorAction SilentlyContinue |
        Sort-Object LastWriteTime -Descending | Select-Object -First 1
    if (-not $jar) { Die "未找到 backend jar，请先执行 mvn -DskipTests package" }
    $dir = Join-Path $stage "backend"
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    Copy-Item $jar.FullName (Join-Path $dir "app.jar")
    Copy-Item (Join-Path $repo "backend\Dockerfile.offline") (Join-Path $dir "Dockerfile")
    Info "构建 sentinel-x/backend:4.0 ..."
    docker build -t sentinel-x/backend:4.0 $dir
    if ($LASTEXITCODE -ne 0) { Die "backend 镜像构建失败" }
}

if (-not $SkipFrontend) {
    Info "暂存 frontend dist..."
    $dist = Join-Path $repo "frontend\dist"
    if (-not (Test-Path $dist)) { Die "未找到 frontend/dist，请先执行 npx vite build" }
    $dir = Join-Path $stage "frontend"
    New-Item -ItemType Directory -Force -Path $dir | Out-Null
    Copy-Item $dist (Join-Path $dir "dist") -Recurse
    Copy-Item (Join-Path $repo "frontend\Dockerfile.offline") (Join-Path $dir "Dockerfile")
    Info "构建 sentinel-x/frontend:4.0 ..."
    docker build -t sentinel-x/frontend:4.0 $dir
    if ($LASTEXITCODE -ne 0) { Die "frontend 镜像构建失败" }
}

if (-not $SkipAi) {
    Info "构建 sentinel-x/ai-platform:4.0（仅替换 app 代码）..."
    docker build -f (Join-Path $repo "ai-platform\Dockerfile.offline") -t sentinel-x/ai-platform:4.0 (Join-Path $repo "ai-platform")
    if ($LASTEXITCODE -ne 0) { Die "ai 镜像构建失败" }
}

if ($Restart) {
    $deploy = Join-Path (Split-Path -Parent $repo) "sentinel-docker"
    if (-not (Test-Path $deploy)) { Die "未找到部署仓 sentinel-docker，跳过重启" }
    $services = @()
    if (-not $SkipBackend) { $services += "backend" }
    if (-not $SkipFrontend) { $services += "frontend" }
    if (-not $SkipAi) { $services += "ai-platform" }
    if ($services.Count -gt 0) {
        Info ("重启 " + ($services -join " / ") + " ...")
        Push-Location $deploy
        try {
            docker compose up -d --no-deps --force-recreate $services
        } finally {
            Pop-Location
        }
    }
}

Info "完成。"
