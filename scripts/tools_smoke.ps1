# CP-2 tool-chain smoke test: nuclei / sqlmap / nikto against DVWA (real binaries in engine image)
# Usage: powershell -NoProfile -ExecutionPolicy Bypass -File D:\projects\sentinel\scripts\tools_smoke.ps1
$ErrorActionPreference = 'Continue'
$fails = @()

function Check([string]$name, [bool]$ok, [string]$detail = '') {
    if ($ok) { Write-Host "[PASS] $name $detail" }
    else { Write-Host "[FAIL] $name $detail"; $script:fails += $name }
}

# ensure DVWA
$dvwa = docker ps --filter "name=cp2-dvwa" --format "{{.Names}}"
if (-not $dvwa) {
    docker run -d --name cp2-dvwa --network sentinel-net vulnerables/web-dvwa | Out-Null
    Start-Sleep -Seconds 15
}
docker exec cp2-dvwa mysql -uroot -e "CREATE DATABASE IF NOT EXISTS dvwa; CREATE USER IF NOT EXISTS 'app'@'%' IDENTIFIED BY 'vulnerables'; GRANT ALL PRIVILEGES ON dvwa.* TO 'app'@'%'; FLUSH PRIVILEGES;" 2>$null

# login and get cookie
docker cp "D:\projects\sentinel\scripts\dvwa_setup.py" sentinel-ai:/tmp/dvwa_setup.py | Out-Null
$cookieLine = docker exec -e PYTHONPATH=/app -w /app sentinel-ai python /tmp/dvwa_setup.py 2>&1 | Select-String '\[COOKIE\]'
$cookie = ($cookieLine -replace '.*\[COOKIE\]\s*', '').Trim()
Check 'dvwa_login' ($cookie -match 'PHPSESSID=') 

$dotenv = 'D:\projects\sentinel-docker\.env'
$tok = (Select-String -Path $dotenv -Pattern '^INTERNAL_API_TOKEN=').Line.Split('=', 2)[1]

function Call-Tool([string]$path, [hashtable]$body) {
    $json = ($body | ConvertTo-Json -Compress -Depth 6)
    $b64 = [Convert]::ToBase64String([Text.Encoding]::UTF8.GetBytes($json))
    $py = "import json,urllib.request,os,base64; body=base64.b64decode(os.environ['B64']); req=urllib.request.Request('http://127.0.0.1:8081$path',data=body,headers={'Content-Type':'application/json','X-Internal-Token':os.environ['TOK']}); d=json.load(urllib.request.urlopen(req,timeout=300)); print('COUNT='+str(d.get('count')))"
    $out = docker exec -e TOK=$tok -e B64=$b64 sentinel-engine-tools python -c $py 2>&1
    return $out
}

$nuclei = Call-Tool '/internal/tool/nuclei' @{
    url = 'http://cp2-dvwa/'; severity = @('info'); timeout = 120
    templates = @('/app/nuclei-templates/http/misconfiguration')
}
$tplCheck = docker exec sentinel-engine-tools sh -c "ls /app/nuclei-templates/http 2>/dev/null | head -1"
if ($tplCheck) {
    Check 'nuclei_real_findings' (($nuclei -join "`n") -match 'COUNT=[1-9]')
} else {
    Write-Host '[SKIP] nuclei_real_findings: templates missing (need VPN to run nuclei -update-templates)'
}

$nikto = Call-Tool '/internal/tool/nikto' @{ url = 'http://cp2-dvwa/'; timeout = 120 }
Check 'nikto_real_findings' (($nikto -join "`n") -match 'COUNT=[1-9]')

$sqlmap = Call-Tool '/internal/tool/sqlmap' @{
    url = 'http://cp2-dvwa/vulnerabilities/sqli/?id=1&Submit=Submit'
    cookie = $cookie; params = @('id'); timeout = 240
}
Check 'sqlmap_real_injectable' (($sqlmap -join "`n") -match 'COUNT=[1-9]')

Write-Host ''
if ($fails.Count -eq 0) { Write-Host '[PASS] tools smoke: ALL GREEN'; exit 0 }
Write-Host "[FAIL] tools smoke: $($fails -join ', ')"
exit 1
