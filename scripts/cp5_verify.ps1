# CP-5 verification (upload / LFI / deserialization / AttackChainAgent)
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File D:\projects\sentinel\scripts\cp5_verify.ps1
# 无靶机口径：只验证逻辑、单测、离线闭环；不伪造真实资产结论。

$ErrorActionPreference = 'Continue'
$root = 'D:\projects\sentinel'
$fails = @()

function Check([string]$name, [bool]$ok, [string]$detail = '') {
    if ($ok) { Write-Host "[PASS] $name $detail" }
    else { Write-Host "[FAIL] $name $detail"; $script:fails += $name }
}

# ---------- G0 ----------
$ai = docker ps --filter 'name=sentinel-ai' --format '{{.Names}}'
Check 'G0_ai_container' ($ai -eq 'sentinel-ai') "container=$ai"

# ---------- G1: CP-5 tests (offline) ----------
$testOut = docker exec -w /app -e PYTHONPATH=/app sentinel-ai python -m pytest `
    tests/test_web_upload.py tests/test_web_lfi.py tests/test_web_deserialization.py `
    tests/test_web_planner.py tests/test_upload_binary_http.py tests/test_steps_html.py `
    tests/test_attack_chain.py tests/test_cp5_api.py -q 2>&1
$testText = ($testOut -join "`n")
Check 'G1_cp5_tests' ($testText -match '(\d+) passed' -and $testText -notmatch '(\d+) failed') `
    ($testText -split "`n" | Where-Object { $_ -match 'passed|failed' } | Select-Object -Last 1)

# ---------- G1: offline smoke ----------
docker cp "$root\scripts\cp5_smoke.py" sentinel-ai:/tmp/cp5_smoke.py | Out-Null
$smokeOut = docker exec -e PYTHONPATH=/app -w /app sentinel-ai python /tmp/cp5_smoke.py 2>&1
$smokeText = ($smokeOut -join "`n")
$smokePass = ([regex]::Matches($smokeText, '\[PASS\]')).Count
$smokeFail = ([regex]::Matches($smokeText, '\[FAIL\]')).Count
Check 'G1_cp5_smoke' ($smokeFail -eq 0 -and $smokePass -ge 12) "pass=$smokePass fail=$smokeFail"

# ---------- G1: routes (CP-4 + CP-5) ----------
docker cp "$root\scripts\cp4_routes_check.py" sentinel-ai:/tmp/cp4_routes_check.py | Out-Null
$routes = docker exec -e PYTHONPATH=/app -w /app sentinel-ai python /tmp/cp4_routes_check.py 2>&1
Check 'G1_routes' ($LASTEXITCODE -eq 0) (($routes -join '') -replace '\s+', ' ')

# ---------- G2: full ai-platform regression ----------
$fullOut = docker exec -w /app -e PYTHONPATH=/app sentinel-ai python -m pytest tests -q 2>&1
$fullText = ($fullOut -join "`n")
$summary = $fullText -split "`n" | Where-Object { $_ -match 'passed|failed' } | Select-Object -Last 1
Check 'G2_full_suite' ($fullText -notmatch '(\d+) failed') $summary

# ---------- G3: engine regression untouched ----------
Push-Location "$root\engine"
$engineOut = py -3.10 -m pytest tests\tests -q 2>&1
Pop-Location
$engineText = ($engineOut -join "`n")
Check 'G3_engine_suite' ($engineText -notmatch 'failed') (($engineText -split "`n" | Where-Object { $_ -match 'passed' } | Select-Object -Last 1))

# ---------- wiring markers ----------
$src = Get-Content "$root\backend\src\main\java\com\sentinel\sentinel_x\controller\PentestAgentController.java" -Raw
Check 'CP5_backend_attack_chain' ($src -match '/orchestrator/attack-chain') 'PentestAgentController'

$fe = Get-Content "$root\frontend\src\components\BranchDag.vue" -Raw -Encoding UTF8
Check 'CP5_frontend_chain' ($fe -match 'attack_chain' -and $fe -match 'chain-text') 'BranchDag.vue'

$runner = Get-Content "$root\ai-platform\app\agents\orchestrator.py" -Raw -Encoding UTF8
Check 'CP5_orchestrator_chain' ($runner -match 'AttackChainAgent' -and $runner -match 'attack_chain') 'orchestrator.py'

# ---------- summary ----------
Write-Host ''
if ($fails.Count -eq 0) {
    Write-Host 'CP-5 ALL GREEN'
    exit 0
} else {
    Write-Host ("CP-5 FAILED: " + ($fails -join ', '))
    exit 1
}
