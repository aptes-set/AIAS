# CP-8 acceptance: prompt injection / jailbreak / data leakage / guardrails / offline scan
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File D:\projects\sentinel\scripts\cp8_verify.ps1
# Note: fully offline, mock LLM; no real model, no target machine.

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

# ---------- G0b: sync ----------
docker cp "$root\ai-platform\app\agents\ai_security" sentinel-ai:/app/app/agents/ai_security 2>$null | Out-Null
docker cp "$root\ai-platform\app\routers\ai_security.py" sentinel-ai:/app/app/routers/ai_security.py 2>$null | Out-Null
docker cp "$root\ai-platform\app\routers\__init__.py" sentinel-ai:/app/app/routers/__init__.py 2>$null | Out-Null
docker cp "$root\ai-platform\app\main.py" sentinel-ai:/app/app/main.py 2>$null | Out-Null
foreach ($t in @('test_ai_security_injection.py','test_ai_security_jailbreak.py','test_ai_security_leakage.py','test_ai_security_guard_scan.py')) {
    docker cp "$root\ai-platform\tests\$t" "sentinel-ai:/app/tests/$t" 2>$null | Out-Null
}

# ---------- G1: CP-8 tests ----------
$out = docker exec -w /app -e PYTHONPATH=/app sentinel-ai sh -c "python -m pytest tests/test_ai_security_*.py -q" 2>&1
$text = ($out -join "`n")
$summary = $text -split "`n" | Where-Object { $_ -match 'passed|failed' } | Select-Object -Last 1
Check 'G1_cp8_tests' ($text -match '(\d+) passed' -and $text -notmatch '(\d+) failed') $summary

# ---------- G1: smoke ----------
docker cp "$root\scripts\cp8_smoke.py" sentinel-ai:/tmp/cp8_smoke.py 2>$null | Out-Null
$smokeOut = docker exec -e PYTHONPATH=/app -w /app sentinel-ai python /tmp/cp8_smoke.py 2>&1
$smokeText = ($smokeOut -join "`n")
$smokePass = ([regex]::Matches($smokeText, '\[PASS\]')).Count
$smokeFail = ([regex]::Matches($smokeText, '\[FAIL\]')).Count
Check 'G1_cp8_smoke' ($smokeFail -eq 0 -and $smokePass -ge 12) "pass=$smokePass fail=$smokeFail"

# ---------- G1: routes ----------
docker cp "$root\scripts\cp8_routes_check.py" sentinel-ai:/tmp/cp8_routes_check.py 2>$null | Out-Null
$routeOut = docker exec -e PYTHONPATH=/app -w /app sentinel-ai python /tmp/cp8_routes_check.py 2>&1
$routeText = ($routeOut -join ' ')
Check 'G1_routes' (($LASTEXITCODE -eq 0) -and ($routeText -match 'missing=\[\]')) $routeText

# ---------- G2: full ai regression ----------
$fullOut = docker exec -w /app -e PYTHONPATH=/app sentinel-ai python -m pytest tests -q 2>&1
$fullText = ($fullOut -join "`n")
$fullSummary = $fullText -split "`n" | Where-Object { $_ -match 'passed|failed' } | Select-Object -Last 1
Check 'G2_full_suite' ($fullText -notmatch '(\d+) failed') $fullSummary

# ---------- G2: engine untouched ----------
Push-Location "$root\engine"
$engOut = py -3.10 -m pytest tests\tests -q 2>&1
Pop-Location
$engText = ($engOut -join "`n")
$engSummary = $engText -split "`n" | Where-Object { $_ -match 'passed' } | Select-Object -Last 1
Check 'G2_engine_suite' ($engText -notmatch 'failed') $engSummary

# ---------- G3: docs ----------
Check 'G3_docs' ((Test-Path "$root\docs\cp8-capability-matrix.md") -and (Test-Path "$root\docs\cp8-final-20261030.md")) 'cp8 docs'

# ---------- summary ----------
Write-Host ''
if ($fails.Count -eq 0) { Write-Host 'CP-8 ALL GREEN'; exit 0 }
Write-Host ("CP-8 FAILED: " + ($fails -join ', '))
exit 1
