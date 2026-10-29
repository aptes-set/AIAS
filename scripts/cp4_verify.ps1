# CP-4 verification (IDOR / JWT / OAuth / GraphQL + ReflectionAgent) + CP-9 DAG/e2e
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File D:\projects\sentinel\scripts\cp4_verify.ps1
#   $env:E2E_PASSWORD='***'; powershell -File ...\cp4_verify.ps1 -WithBrowserE2E
# 无靶机口径：只验证逻辑、单测、离线闭环；不伪造真实资产结论。

param(
    [switch]$WithBrowserE2E
)

$ErrorActionPreference = 'Continue'
$root = 'D:\projects\sentinel'
$fails = @()

function Check([string]$name, [bool]$ok, [string]$detail = '') {
    if ($ok) { Write-Host "[PASS] $name $detail" }
    else { Write-Host "[FAIL] $name $detail"; $script:fails += $name }
}

# ---------- G0: container ----------
$ai = docker ps --filter 'name=sentinel-ai' --format '{{.Names}}'
Check 'G0_ai_container' ($ai -eq 'sentinel-ai') "container=$ai"

# ---------- G1: CP-4 unit/integration tests (offline) ----------
$testOut = docker exec -w /app -e PYTHONPATH=/app sentinel-ai python -m pytest `
    tests/test_authz_jwt.py tests/test_authz_jwt_advanced.py tests/test_authz_idor.py `
    tests/test_authz_oauth_graphql.py tests/test_authz_oauth_flow.py `
    tests/test_authz_graphql_enum.py tests/test_idor_sessions.py `
    tests/test_authz_planner_reflection.py tests/test_cp4_verification.py `
    tests/test_cp4_api.py tests/test_llm_env_key.py -q 2>&1
$testText = ($testOut -join "`n")
Check 'G1_cp4_tests' ($testText -match '(\d+) passed' -and $testText -notmatch '(\d+) failed') `
    ($testText -split "`n" | Where-Object { $_ -match 'passed|failed' } | Select-Object -Last 1)

# ---------- G1: offline smoke (planner/judges/reflection/dag + verify loop) ----------
docker cp "$root\scripts\cp4_smoke.py" sentinel-ai:/tmp/cp4_smoke.py | Out-Null
$smokeOut = docker exec -e PYTHONPATH=/app -w /app sentinel-ai python /tmp/cp4_smoke.py 2>&1
$smokeText = ($smokeOut -join "`n")
$smokePass = ([regex]::Matches($smokeText, '\[PASS\]')).Count
$smokeFail = ([regex]::Matches($smokeText, '\[FAIL\]')).Count
Check 'G1_cp4_smoke' ($smokeFail -eq 0 -and $smokePass -ge 10) "pass=$smokePass fail=$smokeFail"

# ---------- G1: routes registered (ai-platform) ----------
docker cp "$root\scripts\cp4_routes_check.py" sentinel-ai:/tmp/cp4_routes_check.py | Out-Null
$routes = docker exec -e PYTHONPATH=/app -w /app sentinel-ai python /tmp/cp4_routes_check.py 2>&1
$routeOk = ($LASTEXITCODE -eq 0)
Check 'G1_routes' $routeOk (($routes -join '') -replace '\s+', ' ')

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

# ---------- CP-9: DAG endpoint wired through backend proxy ----------
$src = Get-Content "$root\backend\src\main\java\com\sentinel\sentinel_x\controller\PentestAgentController.java" -Raw
Check 'CP9_backend_dag_route' ($src -match '/orchestrator/\{taskId\}/dag' -and $src -match '/orchestrator/plan') 'PentestAgentController'
$fe = Get-Content "$root\frontend\src\views\AiPentest.vue" -Raw -Encoding UTF8
Check 'CP9_frontend_dag_tab' ($fe -match 'BranchDag' -and $fe -match 'getOrchestratorDag' -and $fe -match 'centerTab') 'AiPentest.vue'

# ---------- CP-9 9.5: optional browser e2e ----------
if ($WithBrowserE2E) {
    if (-not $env:E2E_PASSWORD) {
        Write-Host '[SKIP] browser_e2e 需要 $env:E2E_PASSWORD（不把密码写进仓库）'
    } else {
        docker cp "$root\scripts\e2e_frontend.py" sentinel-ai:/app/scripts/e2e_frontend.py | Out-Null
        $e2eUser = if ($env:E2E_USER) { $env:E2E_USER } else { 'admin' }
        $e2eBase = if ($env:E2E_BASE_URL) { $env:E2E_BASE_URL } else { 'https://frontend' }
        $e2eRegister = if ($env:E2E_REGISTER) { $env:E2E_REGISTER } else { '0' }
        $e2eOut = docker exec -w /app -e E2E_PASSWORD=$env:E2E_PASSWORD `
            -e E2E_USER=$e2eUser `
            -e E2E_BASE_URL=$e2eBase `
            -e E2E_REGISTER=$e2eRegister `
            sentinel-ai python scripts/e2e_frontend.py 2>&1
        $e2eText = ($e2eOut -join "`n")
        $e2eFails = ([regex]::Matches($e2eText, '"ok": false')).Count
        $e2ePass = ([regex]::Matches($e2eText, '"ok": true')).Count
        Check 'CP9_browser_e2e' ($e2eFails -eq 0 -and $e2ePass -gt 0) "ok=$e2ePass fail=$e2eFails"
        if ($e2eFails -gt 0) { Write-Host $e2eText }
    }
} else {
    Write-Host '[SKIP] browser_e2e 未请求（加 -WithBrowserE2E 且设置 E2E_PASSWORD）'
}

# ---------- summary ----------
Write-Host ''
if ($fails.Count -eq 0) {
    Write-Host 'CP-4 ALL GREEN'
    exit 0
} else {
    Write-Host ("CP-4 FAILED: " + ($fails -join ', '))
    exit 1
}
