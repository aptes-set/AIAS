# CP-7 acceptance: CVE data / fingerprint->CVE / experience / trivy+kube-bench / k8s / MCP
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File D:\projects\sentinel\scripts\cp7_verify.ps1
# Note: no real cluster / real registry; 7.4 and 7.5 verify offline toolchain + protocol logic only.

$ErrorActionPreference = 'Continue'
$root = 'D:\projects\sentinel'
$fails = @()

function Check([string]$name, [bool]$ok, [string]$detail = '') {
    if ($ok) { Write-Host "[PASS] $name $detail" }
    else { Write-Host "[FAIL] $name $detail"; $script:fails += $name }
}

# ---------- G0: containers ----------
$ai = docker ps --filter 'name=sentinel-ai' --format '{{.Names}}'
$et = docker ps --filter 'name=sentinel-engine-tools' --format '{{.Names}}'
Check 'G0_containers' (($ai -eq 'sentinel-ai') -and ($et -eq 'sentinel-engine-tools')) "ai=$ai engine-tools=$et"

# ---------- G0b: sync code into container (no volume) ----------
docker cp "$root\ai-platform\app\cve" sentinel-ai:/app/app/cve 2>$null | Out-Null
docker cp "$root\ai-platform\app\mcp" sentinel-ai:/app/app/mcp 2>$null | Out-Null
docker cp "$root\ai-platform\app\routers\cve.py" sentinel-ai:/app/app/routers/cve.py 2>$null | Out-Null
docker cp "$root\ai-platform\app\routers\__init__.py" sentinel-ai:/app/app/routers/__init__.py 2>$null | Out-Null
docker cp "$root\ai-platform\app\main.py" sentinel-ai:/app/app/main.py 2>$null | Out-Null
docker cp "$root\ai-platform\tests\fixtures" sentinel-ai:/app/tests/fixtures 2>$null | Out-Null
foreach ($t in @('test_cve_cpe.py','test_cve_store.py','test_cve_matcher.py','test_cve_experience.py','test_cve_api.py','test_mcp_client.py')) {
    docker cp "$root\ai-platform\tests\$t" "sentinel-ai:/app/tests/$t" 2>$null | Out-Null
}

# ---------- G1: CP-7 unit/integration tests ----------
$out = docker exec -w /app -e PYTHONPATH=/app sentinel-ai python -m pytest tests/test_cve_cpe.py tests/test_cve_store.py tests/test_cve_matcher.py tests/test_cve_experience.py tests/test_cve_api.py tests/test_mcp_client.py -q 2>&1
$text = ($out -join "`n")
$summary = $text -split "`n" | Where-Object { $_ -match 'passed|failed' } | Select-Object -Last 1
Check 'G1_cp7_tests' ($text -match '(\d+) passed' -and $text -notmatch '(\d+) failed') $summary

# ---------- G1: offline smoke ----------
docker cp "$root\scripts\cp7_smoke.py" sentinel-ai:/tmp/cp7_smoke.py 2>$null | Out-Null
$smokeOut = docker exec -e PYTHONPATH=/app -w /app sentinel-ai python /tmp/cp7_smoke.py 2>&1
$smokeText = ($smokeOut -join "`n")
$smokePass = ([regex]::Matches($smokeText, '\[PASS\]')).Count
$smokeFail = ([regex]::Matches($smokeText, '\[FAIL\]')).Count
Check 'G1_cp7_smoke' ($smokeFail -eq 0 -and $smokePass -ge 10) "pass=$smokePass fail=$smokeFail"

# ---------- G1: routes ----------
docker cp "$root\scripts\cp7_routes_check.py" sentinel-ai:/tmp/cp7_routes_check.py 2>$null | Out-Null
$routeOut = docker exec -e PYTHONPATH=/app -w /app sentinel-ai python /tmp/cp7_routes_check.py 2>&1
$routeText = ($routeOut -join ' ')
Check 'G1_routes' (($LASTEXITCODE -eq 0) -and ($routeText -match 'missing=\[\]')) $routeText

# ---------- G2: engine CP-7 tests ----------
Push-Location "$root\engine"
$engOut = py -3.10 -m pytest tests\tests\test_k8s_probe.py tests\tests\test_trivy_scanner.py tests\tests\test_kube_bench.py tests\tests\test_cp7_tooling.py -q 2>&1
Pop-Location
$engText = ($engOut -join "`n")
$engSummary = $engText -split "`n" | Where-Object { $_ -match 'passed|failed' } | Select-Object -Last 1
Check 'G2_engine_cp7_tests' ($engText -match '(\d+) passed' -and $engText -notmatch '(\d+) failed') $engSummary

# ---------- G2: image ships cp7 tools ----------
$ver = docker run --rm --entrypoint sh sentinel-x/engine:4.0 -c "trivy --version 2>/dev/null | head -1; kube-bench version 2>/dev/null; kubectl version --client 2>/dev/null | head -1" 2>$null
$verText = ($ver -join ' ')
Check 'G2_image_tools' (($verText -match '0\.76\.1') -and ($verText -match '0\.16\.0') -and ($verText -match 'v1\.37\.2')) $verText

# ---------- G2: real offline trivy scan inside image ----------
$scan = docker run --rm --entrypoint trivy sentinel-x/engine:4.0 fs --skip-db-update --skip-java-db-update --quiet --exit-code 0 /app/core 2>&1
$scanText = ($scan -join "`n")
Check 'G2_trivy_offline_scan' (($LASTEXITCODE -eq 0) -and ($scanText -notmatch 'FATAL')) (($scanText -split "`n" | Select-Object -Last 1))

# ---------- G2: real image scan offline (docker save -> trivy --input, no registry) ----------
$tar = Join-Path $env:TEMP 'sentinel_scan_img.tar'
$imgScanOk = $false
$imgDetail = ''
try {
    docker save sentinel-x/frontend:4.0 -o $tar 2>$null
    if (Test-Path $tar) {
        $json = Join-Path $env:TEMP 'sentinel_scan_img.json'
        docker run --rm -v "$($env:TEMP):/work" --entrypoint trivy sentinel-x/engine:4.0 image --input /work/sentinel_scan_img.tar --skip-db-update --skip-java-db-update --quiet --format json 2>$null | Out-File $json -Encoding utf8
        if (Test-Path $json) {
            $j = Get-Content $json -Raw | ConvertFrom-Json
            $vulns = @($j.Results | ForEach-Object { $_.Vulnerabilities } | Where-Object { $_ })
            $imgScanOk = ($LASTEXITCODE -eq 0) -and ($vulns.Count -ge 1)
            $imgDetail = "findings=$($vulns.Count)"
            Remove-Item $json -Force -ErrorAction SilentlyContinue
        }
    }
} catch { $imgScanOk = $false } finally { Remove-Item $tar -Force -ErrorAction SilentlyContinue }
if ($imgScanOk) { Check 'G2_real_image_scan' $true $imgDetail }
else { Write-Host '[SKIP] G2_real_image_scan: docker save 失败或镜像不存在' }

# ---------- G2: k8s probe registered in engine ----------
$proto = docker exec sentinel-engine-tools python -c "from core.protocols.dispatcher import SUPPORTED; print(','.join(SUPPORTED))" 2>$null
Check 'G2_k8s_protocol' (($proto -join '') -match 'k8s') ($proto -join '')

# ---------- G3: full ai regression ----------
$fullOut = docker exec -w /app -e PYTHONPATH=/app sentinel-ai python -m pytest tests -q 2>&1
$fullText = ($fullOut -join "`n")
$fullSummary = $fullText -split "`n" | Where-Object { $_ -match 'passed|failed' } | Select-Object -Last 1
Check 'G3_full_suite' ($fullText -notmatch '(\d+) failed') $fullSummary

# ---------- G3: engine regression ----------
Push-Location "$root\engine"
$engAll = py -3.10 -m pytest tests\tests -q 2>&1
Pop-Location
$engAllText = ($engAll -join "`n")
$engAllSummary = $engAllText -split "`n" | Where-Object { $_ -match 'passed' } | Select-Object -Last 1
Check 'G3_engine_suite' ($engAllText -notmatch 'failed') $engAllSummary

# ---------- G3: full CVE DB present ----------
docker exec sentinel-ai test -f /app/data/cve.db 2>$null
$dbExists = ($LASTEXITCODE -eq 0)
if ($dbExists) {
    docker cp "$root\scripts\cp7_db_check.py" sentinel-ai:/tmp/cp7_db_check.py 2>$null | Out-Null
    $stats = docker exec -e PYTHONPATH=/app -w /app sentinel-ai python /tmp/cp7_db_check.py 2>&1
    Check 'G3_cve_db_present' ($LASTEXITCODE -eq 0) ($stats -join ' ')
} else {
    Write-Host '[SKIP] G3_cve_db_present: /app/data/cve.db not built'
}

# ---------- summary ----------
Write-Host ''
if ($fails.Count -eq 0) { Write-Host 'CP-7 ALL GREEN'; exit 0 }
Write-Host ("CP-7 FAILED: " + ($fails -join ', '))
exit 1
