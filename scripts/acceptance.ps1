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

# B9（2026-12-09 复审）：子进程输出编码。
# 实测：Windows PowerShell 5.1 控制台默认代码页 936/65001 混用，python 子进程按
# sys.stdout.encoding=gbk 写字节，父进程按 UTF-8 解码 → 中文全变 mojibake，
# 于是 `expect.contains` 里的中文永远匹配不上（看起来像"功能没做"，其实是编码）。
# 这里把父进程输出编码与 python 的 stdio 都钉成 UTF-8；另外对非 ASCII 的
# expect.contains 片段直接判 FAIL（README §6：片段必须 ASCII），避免"以为验了中文"。
try { [Console]::OutputEncoding = New-Object System.Text.UTF8Encoding $false } catch { }
$env:PYTHONIOENCODING = "utf-8"
$env:PYTHONUTF8 = "1"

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
    # 2026-12-10 审计 NEW-05：`a; b` 的 $LASTEXITCODE 只反映 b。
    # 矩阵规则 R7 已经禁止串联，这里是二道闸（防止有人绕过 check-matrix-rules 直接改矩阵）。
    if ($command -match ';|&&|\|\|') {
        return @{ output = "[refused] 命令含串联（; && ||），退出码只反映最后一条，拒绝判定"; exit = 127 }
    }
    Push-Location $root
    try {
        if ($cwd -and $cwd -ne ".") { Push-Location (Join-Path $root $cwd) }
        $out = & powershell -NoProfile -ExecutionPolicy Bypass -Command $command 2>&1 | Out-String
        if ($null -eq $LASTEXITCODE) {
            # 没有可信退出码：按失败处理，不允许"静默 0"。
            $out = "$out`n[no-exit-code] 命令没有产生退出码，验收无法判定成败"
            $code = 127
        } else {
            $code = $LASTEXITCODE
        }
    } catch {
        $out = "$out`n[exception] $($_.Exception.Message)"
        $code = 1
    } finally {
        if ($cwd -and $cwd -ne ".") { Pop-Location }
        Pop-Location
    }
    return @{ output = $out; exit = [int]$code }
}

function Get-PytestCounts([string]$text) {
    # pytest 汇总行形如 "1777 passed, 0 failed, 36 skipped, 2 xfailed in 300.12s"
    # 取“最后一次出现”的值：--collect-only 与分片输出都会打计数行，最后一行才是总结。
    $counts = @{ passed = -1; failed = -1; skipped = -1; xfailed = -1; errors = -1 }
    foreach ($line in ($text -split "`n")) {
        if ($line -match '(\d+)\s+passed') { $counts.passed = [int]$Matches[1] }
        if ($line -match '(\d+)\s+failed') { $counts.failed = [int]$Matches[1] }
        if ($line -match '(\d+)\s+skipped') { $counts.skipped = [int]$Matches[1] }
        if ($line -match '(\d+)\s+xfailed') { $counts.xfailed = [int]$Matches[1] }
        if ($line -match '(\d+)\s+errors?') { $counts.errors = [int]$Matches[1] }
    }
    return $counts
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

    # B8（2026-12-09 复审）：known-red 只卡"失败数不超上限"是不够的 ——
    # 有人把测试标 skip/xfail 就能把红变绿，或者 collection 半途挂掉导致 passed 暴跌。
    # 因此对 baseline.passed / baseline.skipped / baseline.xfailed 三个数字做上下界硬约束；
    # 计数行缺失（等于没跑）直接判失败，不允许"空输出 = 绿"。
    $counts = Get-PytestCounts $run.output
    $base = $allow.baseline
    if ($null -eq $base) {
        $ok = $false
        $detail += " | 缺少 baseline（passed/skipped/xfailed 基线）"
    } else {
        $passedFloor = if ($null -ne $base.passed) { [int]$base.passed } else { 0 }
        $skipCeil = if ($null -ne $base.skipped) { [int]$base.skipped } else { 0 }
        $xfailCeil = if ($null -ne $base.xfailed) { [int]$base.xfailed } else { 0 }
        $drift = @()
        if ($counts.passed -lt 0) { $drift += "未解析到 passed 计数（测试可能没跑）" }
        elseif ($counts.passed -lt $passedFloor) { $drift += "passed=$($counts.passed) < 基线 $passedFloor" }
        if ($counts.skipped -gt $skipCeil) { $drift += "skipped=$($counts.skipped) > 基线 $skipCeil（有人新增 skip）" }
        if ($counts.xfailed -gt $xfailCeil) { $drift += "xfailed=$($counts.xfailed) > 基线 $xfailCeil（有人新增 xfail）" }
        if ($counts.errors -gt 0) { $drift += "errors=$($counts.errors)" }
        if ($drift.Count -gt 0) { $ok = $false }
        $detail += " | counts passed=$($counts.passed) skipped=$($counts.skipped) xfailed=$($counts.xfailed) errors=$($counts.errors) baseline(passed=$passedFloor skipped=$skipCeil xfailed=$xfailCeil)"
        if ($drift.Count -gt 0) { $detail += " | 基线漂移: " + ($drift -join "; ") }
    }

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
                        # B9：非 ASCII 片段不受支持（历史上会被控制台编码毁掉，导致
                        # "永远匹配不上"或"看起来匹配上了其实匹配的是乱码"）。宁可显式失败。
                        if ([string]$needle -match '[^\x00-\x7F]') {
                            $ok = $false
                            $detail = "expect.contains 含非 ASCII 片段（矩阵规则要求 ASCII 子串）: $needle"
                            break
                        }
                        if ($output -notmatch [regex]::Escape($needle)) { $ok = $false; $detail = "缺少期望输出: $needle"; break }
                    }
                }
                if (-not $ok -and -not $detail) { $detail = "exit=$($run.exit)" }
                $status = if ($ok) { "PASS" } else { "FAIL" }
            }
            "knownred" {
                $kr = Test-KnownRed $item.command $item.cwd $item.allowlist
                $output = $kr.output; $exit = $kr.exit; $detail = $kr.detail
                # 2026-12-10 Q2：G-04 的传输层重试必须可观测。
                # 测试侧会把每次重试写进 g04-retries.jsonl（并 warn 到 warnings summary），
                # 这里把累计条数记进 detail —— 下次 GLOBAL 的 evidence JSON 直接能看到。
                $retryLog = Join-Path $evidenceDir "g04-retries.jsonl"
                $retryCount = 0
                if (Test-Path $retryLog) {
                    $retryCount = @(Get-Content $retryLog -ErrorAction SilentlyContinue |
                                    Where-Object { $_.Trim() }).Count
                }
                $detail = "$detail | g04_retries_total=$retryCount"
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
