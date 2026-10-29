# CP-3 three-gate verification (G1 implementation / G2 correctness / G3 reproducibility)
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File D:\projects\sentinel\scripts\cp3_verify.ps1
# Note: engine image cannot be rebuilt offline; G3 = idempotent patch replay + full checks.

$ErrorActionPreference = 'Continue'
$root = 'D:\projects\sentinel'
$fails = @()

function Check([string]$name, [bool]$ok, [string]$detail = '') {
    if ($ok) { Write-Host "[PASS] $name $detail" }
    else { Write-Host "[FAIL] $name $detail"; $script:fails += $name }
}

# ---------- G3: replay engine patches (idempotent) ----------
foreach ($c in @('sentinel-engine-tools', 'sentinel-engine')) {
    docker exec -u root $c sh -c "rm -rf /app/core/protocols/protocols; find /app/core -name __pycache__ -type d -prune -exec rm -rf {} +" | Out-Null
    docker cp "$root\engine\core\protocols\." "${c}:/app/core/protocols/" | Out-Null
    docker cp "$root\engine\core\tool_server.py" "${c}:/app/core/tool_server.py" | Out-Null
    docker cp "$root\engine\core\vuln_engine\weak_password_engine.py" "${c}:/app/core/vuln_engine/weak_password_engine.py" | Out-Null
    docker exec -u root $c sh -c "chown -R sentinel:sentinel /app/core" | Out-Null
}
docker cp "$root\scripts\cp3_probe_selftest.py" sentinel-engine-tools:/tmp/cp3_probe_selftest.py | Out-Null
docker cp "$root\scripts\cp3_weak_integration.py" sentinel-engine-tools:/tmp/cp3_weak_integration.py | Out-Null

# ---------- G3: image itself ships the patches (offline rebuild proof) ----------
$imgCheck = docker run --rm --entrypoint python sentinel-x/engine:4.0 -c "from core.protocols.dispatcher import SUPPORTED; from core.vuln_engine.weak_password_engine import WeakPasswordEngine; e=WeakPasswordEngine(); print(len(SUPPORTED), all(hasattr(e,m) for m in ('_check_redis','_check_mysql','_check_postgresql')))" 2>$null
$imgOk = $false
try {
    $parts = ($imgCheck.Trim() -split '\s+')
    $imgOk = ([int]$parts[0] -ge 8) -and ($parts[1] -eq 'True')
} catch { $imgOk = $false }
Check 'G3_image_ships_patches' $imgOk "image=sentinel-x/engine:4.0"

$imgTools = docker run --rm --entrypoint sh sentinel-x/engine:4.0 -c 'command -v nmap >/dev/null && command -v nikto >/dev/null && echo tools_ok' 2>$null
Check 'G3_image_tools' ($imgTools.Trim() -eq 'tools_ok')

$imgTpl = docker run --rm --entrypoint sh sentinel-x/engine:4.0 -c 'test -f /app/nuclei-templates/http/misconfiguration/http-missing-security-headers.yaml && echo tpl_ok' 2>$null
Check 'G3_image_templates' ($imgTpl.Trim() -eq 'tpl_ok')

# ---------- G1: capability matrix ----------
$health = docker exec sentinel-engine-tools python -c "import json,urllib.request; d=json.load(urllib.request.urlopen('http://127.0.0.1:8081/internal/tool/health',timeout=5)); print(json.dumps(d))" 2>$null
$h = $health | ConvertFrom-Json
$expected = @('memcached', 'snmp', 'rdp', 'mssql', 'ldap', 'smb', 'portscan', 'winrm')
$missing = @($expected | Where-Object { $h.protocols -notcontains $_ })
Check 'G1_protocol_matrix' ($missing.Count -eq 0) "protocols=$($h.protocols -join ',')"

# ---------- G2: positive + negative (real sockets in container) ----------
docker exec sentinel-engine-tools sh -c "cd /app && python -m py_compile core/protocols/*.py core/tool_server.py core/vuln_engine/weak_password_engine.py" 2>$null
Check 'G1_py_compile' ($LASTEXITCODE -eq 0)

$selftest = docker exec -e PYTHONPATH=/app -w /app sentinel-engine-tools python /tmp/cp3_probe_selftest.py 2>&1
$stOk = ($LASTEXITCODE -eq 0)
Check 'G2_protocol_selftest' $stOk

# weak-password real protocols (passwords from .env, never printed)
$dotenv = 'D:\projects\sentinel-docker\.env'
$rp = (Select-String -Path $dotenv -Pattern '^REDIS_PASSWORD=').Line.Split('=', 2)[1]
$mp = (Select-String -Path $dotenv -Pattern '^MYSQL_ROOT_PASSWORD=').Line.Split('=', 2)[1]
$weakOut = docker exec -e PYTHONPATH=/app -e REDIS_PASSWORD=$rp -e MYSQL_ROOT_PASSWORD=$mp -w /app sentinel-engine-tools python /tmp/cp3_weak_integration.py 2>&1
$weakOk = ($LASTEXITCODE -eq 0) -and (($weakOut -join "`n") -match '\[PASS\]')
Check 'G2_weak_password_real' $weakOk

# SMB real server (impacket smbserver) — independent implementation, not a fake
$smbName = docker ps --filter "name=cp2-smb" --format "{{.Names}}"
if (-not $smbName) {
    docker run -d --name cp2-smb --network sentinel-net --user root --entrypoint smbserver.py sentinel-x/engine:4.0 share /tmp -smb2support -username testuser -password 'Passw0rd!' | Out-Null
    Start-Sleep -Seconds 3
}
docker cp "$root\scripts\smb_real_check.py" sentinel-engine-tools:/tmp/smb_real_check.py | Out-Null
$smbOut = docker exec -e PYTHONPATH=/app -w /app sentinel-engine-tools python /tmp/smb_real_check.py 2>&1
$smbOk = ($LASTEXITCODE -eq 0) -and (($smbOut -join "`n") -match '\[PASS\] smb_real_ntlm')
Check 'G2_smb_real_server' $smbOk

# ---------- G1/G3: ai-platform tool + routes ----------
$tools = docker exec -e PYTHONPATH=/app -w /app sentinel-ai python -c "from app.agent.tools import TOOL_NAMES; print('protocol_probe' in TOOL_NAMES)" 2>$null
Check 'G1_ai_tool_registered' ($tools.Trim() -eq 'True')

$routes = docker exec -e PYTHONPATH=/app -w /app sentinel-ai python -c "from app.main import app; print(len([p for p in app.openapi()['paths'] if 'pentest' in p]))" 2>$null
Check 'G1_pentest_routes' ([int]$routes.Trim() -ge 5) "routes=$($routes.Trim())"

$live = docker exec sentinel-ai python -c "import json,urllib.request; d=json.load(urllib.request.urlopen('http://127.0.0.1:8100/api/v1/agent/users/1/pentest',timeout=5)); print(d['code'])" 2>$null
Check 'G3_ai_live_api' ($live.Trim() -eq '200')

# ---------- G1: attack_experience internal API ----------
$tok = (Select-String -Path $dotenv -Pattern '^INTERNAL_API_TOKEN=').Line.Split('=', 2)[1]
$exp = docker exec -e TOK=$tok sentinel-backend curl -s -H "X-Internal-Token: $tok" "http://127.0.0.1:8080/api/internal/attack-experience/recall?patternId=cp3-verify&limit=1"
$expOk = $false
try { $expOk = (($exp | ConvertFrom-Json).code -eq 200) } catch { $expOk = $false }
Check 'G1_attack_experience_api' $expOk

# ---------- summary ----------
Write-Host ''
if ($fails.Count -eq 0) { Write-Host '[PASS] CP-3 verify: ALL GREEN'; exit 0 }
Write-Host "[FAIL] CP-3 verify: $($fails.Count) failed -> $($fails -join ', ')"
exit 1
