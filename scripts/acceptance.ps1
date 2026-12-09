# =============================================================
# 验收执行器：按 docs/acceptance/matrix.json 跑某个阶段
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage P4.5
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage all -AllowManual
#   ... -Stage GLOBAL
#
# 退出码：0 = 全 PASS（允许 PENDING-HUMAN / TODO，配合 -AllowManual/-AllowTodo）
#         1 = 有 FAIL，或出现不允许的 TODO/新增红
#
# 证据：docs/evidence/acceptance/<stage>-<timestamp>.json
# =============================================================
[CmdletBinding()]
param(
    [string]$Stage = "P4.5",
    [switch]$AllowManual,
    [switch]$AllowTodo,
    [switch]$Quiet
)

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent $PSScriptRoot
$matrixPath = Join-Path $root "docs\acceptance\matrix.json"
$evidenceDir = Join-Path $root "docs\evidence\acceptance"
New-Item -ItemType Directory -Force -Path $evidenceDir | Out-Null

if (-not (Test-Path $matrixPath)) { Write-Host "[FAIL] 缺少 $matrixPath"; exit 1 }
$matrix = Get-Content $matrixPath -Raw -Encoding UTF8 | ConvertFrom-Json
$stamp = Get-Date -Format "yyyyMMdd_HHmmss"
$results = @()

function Run-Command([string]$command, [string]$cwd) {
    $out = ""
    $code = 0
    Push-Location $root
    try {
        if ($cwd -and $cwd -ne ".") { Push-Location (Join-Path $root $cwd) }
        $out = & powershell -NoProfile -ExecutionPolicy Bypass -Command $command 2>&1 | Out-String
        $code = $LASTEXITCODE
        if ($null -eq $code) { $code = 0 }
    } catch {
        $out = "$out`n[exception] $($_.Exception.Message)"
        $code = 1
    } finally {
        if ($cwd -and $cwd -ne ".") { Pop-Location }
        Pop-Location
    }
    return @{ output = $out; exit = [int]$code }
}

function Test-KnownRed([string]$command, [string]$cwd, [string]$allowlist) {
    $run = Run-Command $command $cwd
    $allowPath = Join-Path $root $allowlist
    if (-not (Test-Path $allowPath)) {
        return @{ ok = $false; detail = "缺少 known-red 清单: $allowlist"; output = $run.output; exit = $run.exit }
    }
    $allow = Get-Content $allowPath -Raw -Encoding UTF8 | ConvertFrom-Json
    $failedLines = ($run.output -split "`n") | Where-Object { $_ -match "^FAILED " }
    $unexpected = @()
    foreach ($line in $failedLines) {
        $module = ($line -replace "^FAILED\s+", "") -replace "::.*$", ""
        if ($allow.allowed_modules -notcontains $module) { $unexpected += $line.Trim() }
    }
    # P10 加严：收集阶段 ERROR / Interrupted 也算失败。
    # 之前只数 "^FAILED "，一个 ModuleNotFoundError 会让整轮只输出 "1 error"，
    # 于是 failed=0 → 门禁"绿"，其实是根本没跑（2026-12-09 真实踩到）。
    $errorLines = ($run.output -split "`n") |
        Where-Object { $_ -match "^ERROR " -or $_ -match "^!!!!+" -or $_ -match "Interrupted: .* during collection" }
    foreach ($line in $errorLines) { $unexpected += $line.Trim() }
    $countOk = ($failedLines.Count -le [int]$allow.expected_failed_count)
    $ok = ($unexpected.Count -eq 0) -and $countOk
    $detail = "failed=$($failedLines.Count) allowed_max=$($allow.expected_failed_count) unexpected=$($unexpected.Count) collect_errors=$($errorLines.Count)"
    if ($unexpected.Count -gt 0) { $detail += " | " + ($unexpected -join "; ") }
    return @{ ok = $ok; detail = $detail; output = $run.output; exit = $run.exit }
}

$stagesToRun = if ($Stage -eq "all") { @($matrix.stages) } else { @($matrix.stages | Where-Object { $_.name -eq $Stage }) }
if ($stagesToRun.Count -eq 0) { Write-Host "[FAIL] matrix.json 里没有阶段 $Stage"; exit 1 }

foreach ($stageObj in $stagesToRun) {
    # 注意：PowerShell 变量名大小写不敏感，$stage 与参数 $Stage 是同一个变量，必须用 $stageObj
    $stageName = $stageObj.name
    if (-not $Quiet) { Write-Host ("`n===== {0}: {1}（最低 {2}）=====" -f $stageName, $stageObj.title, $stageObj.min_level) -ForegroundColor Cyan }

    # 验收期暂停容器内 runtime worker，避免它与验收脚本抢同一任务（S5-02 会自己解除暂停再恢复）
    & docker exec aias-ai sh -c "touch /tmp/runtime.pause" 2>$null | Out-Null

    foreach ($item in $stageObj.items) {
        $status = "PASS"; $detail = ""; $output = ""; $exit = 0
        switch ($item.kind) {
            "todo" {
                $status = "TODO"; $detail = $item.reason
            }
            "manual" {
                $status = "PENDING-HUMAN"; $detail = $item.reason
            }
            "cmd" {
                $run = Run-Command $item.command $item.cwd
                $output = $run.output; $exit = $run.exit
                $ok = ($run.exit -eq 0)
                if ($item.expect -and $null -ne $item.expect.exit) { $ok = ($run.exit -eq [int]$item.expect.exit) }
                if ($ok -and $item.expect -and $item.expect.contains) {
                    foreach ($needle in $item.expect.contains) {
                        if ($output -notmatch [regex]::Escape($needle)) { $ok = $false; $detail = "缺少期望输出: $needle"; break }
                    }
                }
                if (-not $ok -and -not $detail) { $detail = "exit=$($run.exit)" }
                $status = if ($ok) { "PASS" } else { "FAIL" }
            }
            "knownred" {
                $kr = Test-KnownRed $item.command $item.cwd $item.allowlist
                $output = $kr.output; $exit = $kr.exit; $detail = $kr.detail
                $status = if ($kr.ok) { "PASS" } else { "FAIL" }
            }
            default {
                $status = "FAIL"; $detail = "未知 kind: $($item.kind)"
            }
        }

        $color = switch ($status) { "PASS" { "Green" } "FAIL" { "Red" } default { "Yellow" } }
        if (-not $Quiet) { Write-Host ("[{0}] {1} {2} {3}" -f $status, $item.id, $item.level, $item.title) -ForegroundColor $color }
        if ($detail -and -not $Quiet) { Write-Host ("      -> {0}" -f $detail) -ForegroundColor DarkGray }

        $results += [pscustomobject]@{
            stage = $stageName; id = $item.id; title = $item.title; level = $item.level
            kind = $item.kind; status = $status; detail = $detail; exit = $exit
            command = $item.command
            output_tail = if ($output) { ($output -split "`n" | Select-Object -Last 40) -join "`n" } else { "" }
        }
    }
}

$outPath = Join-Path $evidenceDir ("{0}-{1}.json" -f ($Stage -replace "[^\w\.]", "_"), $stamp)
$payload = [pscustomobject]@{
    stage = $Stage; generated_at = (Get-Date).ToString("o"); root = $root
    results = $results
    summary = [pscustomobject]@{
        pass = @($results | Where-Object { $_.status -eq "PASS" }).Count
        fail = @($results | Where-Object { $_.status -eq "FAIL" }).Count
        todo = @($results | Where-Object { $_.status -eq "TODO" }).Count
        manual = @($results | Where-Object { $_.status -eq "PENDING-HUMAN" }).Count
    }
}
# 证据必须是无 BOM 的 UTF-8：PowerShell 5.1 的 Set-Content -Encoding UTF8 会写 BOM，
# 导致 python json.load / jq 等严格解析器直接报 "Unexpected UTF-8 BOM"。
# 用 WriteAllBytes（不用 WriteAllText）：空内容会显式抛错，而不是静默产出 0 字节证据。
$jsonText = [string]($payload | ConvertTo-Json -Depth 6)
if ([string]::IsNullOrEmpty($jsonText)) {
    throw "evidence serialization produced empty JSON for $Stage (refusing to write an empty evidence file)"
}
[System.IO.File]::WriteAllBytes($outPath, [System.Text.Encoding]::UTF8.GetBytes($jsonText))

$s = $payload.summary
Write-Host "`n结果: PASS=$($s.pass) FAIL=$($s.fail) TODO=$($s.todo) PENDING-HUMAN=$($s.manual) -> $outPath"

# 恢复运行态：验收结束后解除 worker 暂停（产品默认 RUNTIME_WORKER_ENABLED=1 要真消费任务）
& docker exec aias-ai sh -c "rm -f /tmp/runtime.pause" 2>$null | Out-Null

$fail = $s.fail -gt 0
$todoBlocked = ($s.todo -gt 0) -and (-not $AllowTodo)
$manualBlocked = ($s.manual -gt 0) -and (-not $AllowManual)
if ($fail -or $todoBlocked -or $manualBlocked) { exit 1 }
exit 0
