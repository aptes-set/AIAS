#requires -Version 5.1
# 阶段 A 复审：顺序复跑 P 系列全部阶段 + GLOBAL，逐阶段落原始日志。
# 用法: powershell -NoProfile -ExecutionPolicy Bypass -File scripts\e2e\rerun_phaseA.ps1 [-Only P12B,P12C]
param([string[]]$Only = @())
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$logDir = Join-Path $root "docs\evidence\acceptance\_phaseA"
New-Item -ItemType Directory -Force -Path $logDir | Out-Null
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"

$plan = @(
    @{ Stage = "P12B"; Extra = @() },
    @{ Stage = "P12C"; Extra = @() },
    @{ Stage = "P12D"; Extra = @() },
    @{ Stage = "P7";   Extra = @() },
    @{ Stage = "P8";   Extra = @() },
    @{ Stage = "P13";  Extra = @() },
    @{ Stage = "P9";   Extra = @("-AllowManual") },
    @{ Stage = "P11";  Extra = @("-AllowManual") },
    @{ Stage = "GLOBAL"; Extra = @() }
)
if ($Only.Count -gt 0) { $plan = $plan | Where-Object { $Only -contains $_.Stage } }

foreach ($p in $plan) {
    $log = Join-Path $logDir ("{0}-{1}.log" -f $p.Stage, $stamp)
    Write-Host ("===== RERUN {0} -> {1}" -f $p.Stage, $log) -ForegroundColor Cyan
    $args2 = @("-NoProfile","-ExecutionPolicy","Bypass","-File", (Join-Path $root "scripts\acceptance.ps1"), "-Stage", $p.Stage) + $p.Extra
    $sw = [Diagnostics.Stopwatch]::StartNew()
    & powershell @args2 *>&1 | Tee-Object -FilePath $log | Out-Null
    $code = $LASTEXITCODE
    $sw.Stop()
    $tail = Get-Content $log -Encoding UTF8 | Select-Object -Last 3
    Write-Host ("     exit={0} elapsed={1:n1}s tail={2}" -f $code, $sw.Elapsed.TotalSeconds, ($tail -join " / ")) -ForegroundColor $(if ($code -eq 0) { "Green" } else { "Red" })
}
Write-Host "PHASEA_DONE $stamp"
