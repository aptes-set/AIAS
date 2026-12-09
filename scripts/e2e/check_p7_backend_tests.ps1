# =============================================================
# P7 后端单测（V29 迁移幂等 + auth_session 加密落库 + 跨 task 404）
#
# 为什么单独一个脚本：`-Dtest=A,B` 里的逗号会被 PowerShell 当成数组分隔符，
# 直接写进 matrix 的 command 会解析失败（"参数列表中缺少参数"）。
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\e2e\check_p7_backend_tests.ps1
# 退出码：0 = BUILD SUCCESS
# =============================================================
[CmdletBinding()]
param()

$ErrorActionPreference = 'Continue'
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding($false) } catch { }

$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$backend = Join-Path $root 'backend'
$lock = Join-Path $root 'scripts\with-mvn-lock.ps1'
if (-not (Test-Path $lock)) { Write-Host "[FAIL] 缺少 $lock"; exit 1 }

Push-Location $backend
try {
    $filter = '-Dtest=AuthSessionServiceIntegrationTest,AuthSessionMigrationIdempotencyTest'
    & powershell -NoProfile -ExecutionPolicy Bypass -File $lock -B $filter test
    $code = $LASTEXITCODE
} finally {
    Pop-Location
}

if ($code -ne 0) { Write-Host "[FAIL] P7-06 BUILD FAILED (exit=$code)"; exit 1 }
Write-Host "BUILD SUCCESS (P7-06)"
exit 0
