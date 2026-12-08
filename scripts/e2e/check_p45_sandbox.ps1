# P4.5 sandbox acceptance (P45-05 language binaries / P45-09 runner capabilities).
# ASCII only: a UTF-8 BOM/encoding round-trip on Windows PowerShell 5.1 can swallow
# a newline and comment out the next line, which silently breaks the check.
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\e2e\check_p45_sandbox.ps1 -Part langs
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\e2e\check_p45_sandbox.ps1 -Part caps
param(
    [ValidateSet("langs", "caps")]
    [string]$Part = "langs"
)

$ErrorActionPreference = "Continue"

if ($Part -eq "langs") {
    docker exec aias-sandbox sh -c "java -version 2>&1 | head -1"
    docker exec aias-sandbox javac -version
    docker exec aias-sandbox sh -c "php -v | head -1"
    docker exec aias-sandbox node -v
    exit 0
}

$py = "import os,urllib.request;t=os.environ.get('INTERNAL_API_TOKEN','');r=urllib.request.Request('http://127.0.0.1:8101/v1/capabilities',headers={'X-Internal-Token':t});print(urllib.request.urlopen(r,timeout=5).read().decode())"
& docker exec aias-sandbox python -c $py
exit $LASTEXITCODE
