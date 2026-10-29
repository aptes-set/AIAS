# CP-6 verification (business state space / TDG / rule violation reasoning)
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File D:\projects\sentinel\scripts\cp6_verify.ps1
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

# ---------- G1: CP-6 tests ----------
$testOut = docker exec -w /app -e PYTHONPATH=/app sentinel-ai python -m pytest `
    tests/test_business_models.py tests/test_business_state_space.py `
    tests/test_business_tdg.py tests/test_business_rules.py `
    tests/test_business_judges.py tests/test_business_steps.py `
    tests/test_business_planner.py tests/test_business_concurrency.py `
    tests/test_attack_chain_feedback.py tests/test_cp6_api.py -q 2>&1
$testText = ($testOut -join "`n")
Check 'G1_cp6_tests' ($testText -match '(\d+) passed' -and $testText -notmatch '(\d+) failed') `
    ($testText -split "`n" | Where-Object { $_ -match 'passed|failed' } | Select-Object -Last 1)

# ---------- G1: offline smoke ----------
docker cp "$root\scripts\cp6_smoke.py" sentinel-ai:/tmp/cp6_smoke.py | Out-Null
$smokeOut = docker exec -e PYTHONPATH=/app -w /app sentinel-ai python /tmp/cp6_smoke.py 2>&1
$smokeText = ($smokeOut -join "`n")
$smokePass = ([regex]::Matches($smokeText, '\[PASS\]')).Count
$smokeFail = ([regex]::Matches($smokeText, '\[FAIL\]')).Count
Check 'G1_cp6_smoke' ($smokeFail -eq 0 -and $smokePass -ge 15) "pass=$smokePass fail=$smokeFail"

# ---------- G1: routes ----------
docker cp "$root\scripts\cp4_routes_check.py" sentinel-ai:/tmp/cp4_routes_check.py | Out-Null
$routes = docker exec -e PYTHONPATH=/app -w /app sentinel-ai python /tmp/cp4_routes_check.py 2>&1
Check 'G1_routes' ($LASTEXITCODE -eq 0) (($routes -join '') -replace '\s+', ' ')

# ---------- G2: full regression ----------
$fullOut = docker exec -w /app -e PYTHONPATH=/app sentinel-ai python -m pytest tests -q 2>&1
$fullText = ($fullOut -join "`n")
$summary = $fullText -split "`n" | Where-Object { $_ -match 'passed|failed' } | Select-Object -Last 1
Check 'G2_full_suite' ($fullText -notmatch '(\d+) failed') $summary

# ---------- G3: engine ----------
Push-Location "$root\engine"
$engineOut = py -3.10 -m pytest tests\tests -q 2>&1
Pop-Location
$engineText = ($engineOut -join "`n")
Check 'G3_engine_suite' ($engineText -notmatch 'failed') (($engineText -split "`n" | Where-Object { $_ -match 'passed' } | Select-Object -Last 1))

# ---------- wiring markers ----------
$src = Get-Content "$root\backend\src\main\java\com\sentinel\sentinel_x\controller\PentestAgentController.java" -Raw
Check 'CP6_backend_business' ($src -match '/orchestrator/business/analyze') 'PentestAgentController'

$fe = Get-Content "$root\frontend\src\views\AiPentest.vue" -Raw -Encoding UTF8
Check 'CP6_frontend_family' ($fe -match 'value="business"' -and $fe -match 'plan.entity') 'AiPentest.vue'

$ver = Get-Content "$root\ai-platform\app\agents\verification.py" -Raw -Encoding UTF8
Check 'CP6_step_resolution' ($ver -match 'resolve_args') 'verification.py'

# ---------- summary ----------
Write-Host ''
if ($fails.Count -eq 0) {
    Write-Host 'CP-6 ALL GREEN'
    exit 0
} else {
    Write-Host ("CP-6 FAILED: " + ($fails -join ', '))
    exit 1
}
