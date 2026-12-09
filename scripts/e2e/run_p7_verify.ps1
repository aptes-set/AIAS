# P7 验收入口（宿主侧）：把容器内脚本需要的口令/DB 凭据从本地 .env 取出再传给 docker exec，
# 这样脚本里不落任何口令，matrix 里也不用写口令。
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\e2e\run_p7_verify.ps1
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\e2e\run_p7_verify.ps1 -Only P7-03
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\e2e\run_p7_verify.ps1 -Only P7-01 -SkipLab
param(
    [string]$Only = "",
    [string]$EnvFile = "",
    [switch]$SkipLab
)

$ErrorActionPreference = "Continue"
$repoRoot = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)

if (-not $EnvFile) {
    $candidates = @(
        (Join-Path (Split-Path -Parent $repoRoot) "AIAS-docker\.env"),
        (Join-Path $repoRoot "..\AIAS-docker\.env")
    )
    foreach ($candidate in $candidates) {
        if (Test-Path $candidate) { $EnvFile = (Resolve-Path $candidate).Path; break }
    }
}

function Get-EnvValue([string]$key, [string]$default = "") {
    if ($EnvFile -and (Test-Path $EnvFile)) {
        $line = Select-String -Path $EnvFile -Pattern ("^" + [regex]::Escape($key) + "=") |
            Select-Object -First 1
        if ($line) {
            $value = ($line.Line -split "=", 2)[1].Trim()
            if ($value) { return $value }
        }
    }
    $fromEnv = [Environment]::GetEnvironmentVariable($key)
    if ($fromEnv) { return $fromEnv }
    return $default
}

$adminPassword = Get-EnvValue "ADMIN_PASSWORD" ""
$mysqlPassword = Get-EnvValue "MYSQL_ROOT_PASSWORD" "local_root_123"
$mysqlDb = Get-EnvValue "MYSQL_DATABASE" "aias"

if (-not $adminPassword) {
    Write-Output "[FAIL] ADMIN_PASSWORD not found (pass -EnvFile or set env var)"
    exit 1
}

# 靶场：P7-03/04/05 依赖 labs/L2；没起就按一条命令把它拉起来
$labRunning = (& docker ps --filter "name=aias-lab-l2-edge" --format "{{.Names}}") -join ""
if (-not $SkipLab -and -not $labRunning) {
    Write-Output "[lab] aias-lab-l2-edge not running -> start lab"
    & powershell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repoRoot "scripts\labs\start_lab_l2.ps1")
    if ($LASTEXITCODE -ne 0) {
        Write-Output "[FAIL] lab start failed (exit=$LASTEXITCODE)"
        exit 1
    }
}

$pauseFile = "/tmp/runtime.pause"
# 只删自己创建的 pause 文件：acceptance.ps1 自己会 touch 它，删掉会把 worker 提前放出来
$pauseMarker = (& docker exec aias-ai sh -c "test -f $pauseFile; echo $?") -join ""
$pauseExisted = ($pauseMarker.Trim() -eq "0")
& docker exec aias-ai touch $pauseFile | Out-Null

$dockerArgs = @(
    "exec", "-w", "/app",
    "-e", "PYTHONPATH=/app",
    "-e", "ALLOW_INTERNAL_TARGETS=1",
    "-e", "PYTHONIOENCODING=utf-8",
    "-e", "P7_ADMIN_USERNAME=admin",
    "-e", "P7_ADMIN_PASSWORD=$adminPassword",
    "-e", "P7_MYSQL_PASSWORD=$mysqlPassword",
    "-e", "P7_MYSQL_DB=$mysqlDb",
    "aias-ai", "python", "scripts/e2e/verify_p7_internal.py"
)
if ($Only) { $dockerArgs += @("--only", $Only) }

& docker @dockerArgs
$code = $LASTEXITCODE

if (-not $pauseExisted) {
    & docker exec aias-ai rm -f $pauseFile | Out-Null
}
exit $code
