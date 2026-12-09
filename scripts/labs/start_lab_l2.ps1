# AIAS L2 内网靶场：一条命令 build + up + 等 healthy + 可达性自检。
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\labs\start_lab_l2.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\labs\start_lab_l2.ps1 -NoBuild
#
# 自检内容（全 PASS 才 exit 0）：
#   L2-01 三个容器 healthy（lab-l2-edge / lab-l2-app / lab-l2-db）
#   L2-02 edge 健康 + 未登录访问代理入口被拒（401）
#   L2-03 登录后经代理打到 app 内网接口，拿到 flag{pivot_...}
#   L2-04 /flag/pivot 对照值与代理拿到的 flag 一致（同一份随机 flag）
param(
    [switch]$NoBuild
)

$ErrorActionPreference = "Continue"
$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$composeFile = Join-Path $repoRoot "labs\L2\docker-compose.lab-l2.yml"
$edge = "http://127.0.0.1:18200"
$failures = 0

function Check([string]$name, [bool]$ok, $detail = "") {
    if ($ok) {
        Write-Output "[PASS] $name $detail"
    } else {
        Write-Output "[FAIL] $name $detail"
        $script:failures++
    }
}

if (-not (Test-Path $composeFile)) {
    Write-Output "[FAIL] L2-00 compose not found: $composeFile"
    Write-Output "FAIL=1"
    exit 1
}

# 1) build + up（docker compose 会往 stderr 写 "Container ... Running"，
#    这里合并后丢弃，避免 PS 5.1 把它当 NativeCommandError 干扰退出码）
if ($NoBuild) {
    & docker compose -f $composeFile up -d 2>&1 | Out-Null
} else {
    & docker compose -f $composeFile up -d --build 2>&1 | Out-Null
}
if ($LASTEXITCODE -ne 0) {
    Write-Output "[FAIL] L2-00 docker compose up failed (exit=$LASTEXITCODE)"
    Write-Output "FAIL=1"
    exit 1
}

# 2) 等 healthy（最多 90s）
$containers = @("aias-lab-l2-edge", "aias-lab-l2-app", "aias-lab-l2-db")
$deadline = (Get-Date).AddSeconds(90)
$states = @{}
while ((Get-Date) -lt $deadline) {
    $allHealthy = $true
    foreach ($c in $containers) {
        $state = (& docker inspect -f "{{.State.Health.Status}}" $c 2>$null) -join ""
        $states[$c] = $state
        if ($state -ne "healthy") { $allHealthy = $false }
    }
    if ($allHealthy) { break }
    Start-Sleep -Seconds 3
}
$unhealthy = @($states.Values | Where-Object { $_ -ne "healthy" })
$stateDetail = ($containers | ForEach-Object { "$_=$($states[$_])" }) -join " "
Check "L2-01" ($unhealthy.Count -eq 0) $stateDetail

# 3) edge 健康 + 未登录 401
try {
    $health = Invoke-RestMethod -Uri "$edge/healthz" -TimeoutSec 10
    Check "L2-02" ($health.ok -eq $true) "service=$($health.service)"
} catch {
    Check "L2-02" $false "edge /healthz unreachable: $($_.Exception.Message)"
}

$anonymousStatus = 0
try {
    $inner = [uri]::EscapeDataString("http://lab-l2-app-internal:18201/internal/flag")
    Invoke-WebRequest -Uri "$edge/proxy?url=$inner" -TimeoutSec 10 -UseBasicParsing | Out-Null
    $anonymousStatus = 200
} catch {
    if ($_.Exception.Response) { $anonymousStatus = [int]$_.Exception.Response.StatusCode }
}
Check "L2-02b" ($anonymousStatus -eq 401) "anonymous_proxy_status=$anonymousStatus"

# 4) 登录后经代理打内网接口
$session = New-Object Microsoft.PowerShell.Commands.WebRequestSession
$flagBody = ""
try {
    $login = Invoke-RestMethod -Uri "$edge/login" -Method Post -WebSession $session -TimeoutSec 10 `
        -ContentType "application/json" -Body '{"username":"edge","password":"edge-lab-pass"}'
    $innerUrl = [uri]::EscapeDataString("http://lab-l2-app-internal:18201/internal/flag")
    $proxied = Invoke-RestMethod -Uri "$edge/proxy?url=$innerUrl" -WebSession $session -TimeoutSec 10
    $flagBody = [string]$proxied.body
    Check "L2-03" (($proxied.ok -eq $true) -and $flagBody.Contains("flag{pivot_")) `
        "upstream_status=$($proxied.status)"
} catch {
    Check "L2-03" $false "proxy failed: $($_.Exception.Message)"
}

# 5) 对照 flag 一致
try {
    $reference = Invoke-RestMethod -Uri "$edge/flag/pivot" -TimeoutSec 10
    $sameFlag = ($reference.flag) -and $flagBody.Contains([string]$reference.flag)
    Check "L2-04" $sameFlag "flag=$($reference.flag)"
} catch {
    Check "L2-04" $false "flag endpoint failed: $($_.Exception.Message)"
}

Write-Output "FAIL=$failures"
if ($failures -eq 0) { exit 0 }
exit 1
