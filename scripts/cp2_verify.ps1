# CP-2 acceptance verification (code + tests + live e2e)
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File D:\projects\sentinel\scripts\cp2_verify.ps1 [-WithTools]
# Note: e2e writes a new scan_task + finding row (test data).

param([switch]$WithTools)

$ErrorActionPreference = 'Continue'
$root = 'D:\projects\sentinel'
$fails = @()

function Check([string]$name, [bool]$ok, [string]$detail = '') {
    if ($ok) { Write-Host "[PASS] $name $detail" }
    else { Write-Host "[FAIL] $name $detail"; $script:fails += $name }
}

# ---------- 1. modules ----------
$mods = docker exec -e PYTHONPATH=/app -w /app sentinel-ai python -c "import app.agents.branches, app.agents.branch_integrator, app.agents.attack_tree, app.agents.verification, app.agents.mechanism_library, app.agents.runner; print('ok')" 2>$null
Check 'modules_import' ($mods.Trim() -eq 'ok')

# ---------- 2. unit/integration tests ----------
$tests = @(
    'tests/test_dendrite_core.py', 'tests/test_verification.py',
    'tests/test_attack_tree_wiring.py', 'tests/test_mechanism_library.py',
    'tests/test_pentest_runner.py', 'tests/test_pentest_api.py',
    'tests/test_nikto_tool.py', 'tests/test_engine_tools.py',
    'tests/test_tool_framework.py', 'tests/test_business_semantics.py'
)
$out = docker exec -w /app -e PYTHONPATH=/app sentinel-ai python -m pytest @tests -q 2>&1
$outText = ($out -join "`n")
Check 'cp2_tests' ($LASTEXITCODE -eq 0) (($outText | Select-String -Pattern '(\d+) passed' -AllMatches).Matches.Value -join ',')

# ---------- 3. production routes ----------
$routes = docker exec -e PYTHONPATH=/app -w /app sentinel-ai python -c "from app.main import app; print(len([p for p in app.openapi()['paths'] if 'pentest' in p]))" 2>$null
Check 'pentest_routes' ([int]$routes.Trim() -ge 5) "routes=$($routes.Trim())"

# ---------- 4. frontend static markers ----------
$ai = Get-Content "$root\frontend\src\views\AiPentest.vue" -Raw
Check 'frontend_3col' (($ai -match '任务队列') -and ($ai -match 'Finding（实时）') -and ($ai -match 'startOrchestrator'))
$finding = Get-Content "$root\frontend\src\views\Finding.vue" -Raw
Check 'frontend_finding_dual' (($finding -match 'isExpert') -and ($finding -match '五维分析'))
Check 'frontend_api_client' (Test-Path "$root\frontend\src\api\orchestrator.js")

# ---------- 5. backend proxy ----------
$dotenv = 'D:\projects\sentinel-docker\.env'
$code = docker exec sentinel-backend curl -s -o /dev/null -w "%{http_code}" "http://127.0.0.1:8080/api/ai/orchestrator/tasks"
Check 'backend_proxy_guard' ($code.Trim() -eq '401') "status=$($code.Trim())"

# ---------- 6. live SQLi e2e ----------
$target = docker exec sentinel-ai python -c "import urllib.request; print(urllib.request.urlopen('http://cp2-sqli-target:8000/health', timeout=3).status)" 2>$null
$targetOk = ($target.Trim() -eq '200')
Check 'e2e_target_up' $targetOk

if ($targetOk) {
    $ds = docker exec sentinel-ai python -c "import urllib.request, urllib.error
try:
    urllib.request.urlopen('https://api.deepseek.com/v1/models', timeout=8); print('llm_ok')
except urllib.error.HTTPError:
    print('llm_ok')  # 401/403 也说明网络可达
except Exception:
    print('llm_down')" 2>$null
    if (($ds -join '') -match 'llm_ok') {
        $mp = (Select-String -Path $dotenv -Pattern '^MYSQL_ROOT_PASSWORD=').Line.Split('=', 2)[1]
        $enc = docker exec sentinel-mysql mysql -uroot -p"$mp" -N -e "SELECT api_key_enc FROM sentinel_x.user_ai_config WHERE provider='deepseek' AND enabled=1 ORDER BY is_default DESC, id DESC LIMIT 1;" 2>$null
        $enc = $enc.Trim()
        $e2e = docker exec -e PYTHONPATH=/app -e USER_KEY_ENC=$enc -e TARGET_URL='http://cp2-sqli-target:8000/product?id=1' -w /app sentinel-ai python /tmp/cp2_e2e_sqli.py 2>&1
        $e2eText = ($e2e -join "`n")
        Check 'e2e_sqli_live' (($LASTEXITCODE -eq 0) -and ($e2eText -match '\[PASS\] cp2_e2e_sqli'))
    } else {
        Write-Host '[SKIP] e2e_sqli_live: DeepSeek unreachable from container (network), not a CP-2 failure'
    }
}

# ---------- optional: real tool-chain smoke (nuclei / sqlmap / nikto) ----------
if ($WithTools) {
    powershell.exe -NoProfile -ExecutionPolicy Bypass -File "$root\scripts\tools_smoke.ps1" | Out-Host
    Check 'tools_smoke' ($LASTEXITCODE -eq 0)
}

# ---------- summary ----------
Write-Host ''
if ($fails.Count -eq 0) { Write-Host '[PASS] CP-2 verify: ALL GREEN'; exit 0 }
Write-Host "[FAIL] CP-2 verify: $($fails.Count) failed -> $($fails -join ', ')"
exit 1
