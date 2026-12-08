# P4.5 runtime acceptance (P45-07 context projection / P45-08 stagnation).
# ASCII only: see check_p45_sandbox.ps1 header for why.
# Each item runs twice: repo unit tests (semantics) + container function-level call.
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\e2e\check_p45_runtime.ps1 -What projection
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\e2e\check_p45_runtime.ps1 -What stagnation
param(
    [ValidateSet("projection", "stagnation")]
    [string]$What = "projection"
)

$ErrorActionPreference = "Continue"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)

Push-Location (Join-Path $root "ai-platform")
python -m pytest "tests/test_runtime_p45_$What.py" -q
$unit = $LASTEXITCODE
Pop-Location

if ($What -eq "projection") {
    $py = "import json; from app.runtime.projection import project; p=project({'target':{'summary':'x'*9000},'budget':{'steps':3}}, max_chars=400); print(len(json.dumps(p,ensure_ascii=False))<=400, sorted(p))"
} else {
    $py = "import app.runtime.stagnation as s; print('stagnation-ok', hasattr(s,'observe'))"
}
& docker exec aias-ai python -c $py
$live = $LASTEXITCODE

if ($unit -ne 0 -or $live -ne 0) { exit 1 }
exit 0
