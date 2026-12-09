# DEL-03: the legacy finding chain is gone for good.
# ASCII only (PS 5.1 needs a BOM for non-ASCII scripts, see docs/acceptance/README.md).
#
# 2026-12-09 rewrite (C3): V31 now DROPs legacy_finding_20261209 + finding.
# The old assertions ("legacy table must still exist and be called X", "placeholder
# table finding must exist with 0 rows") are inverted on purpose: after the DROP,
# the honest proof of retirement is "neither table exists", not "the renamed one
# is still sitting there". Archive files are re-checked so the DROP stays reversible.
$ErrorActionPreference = "Continue"
$root = Split-Path -Parent (Split-Path -Parent $PSScriptRoot)
$failed = @()

# 1) no /api/finding mapping left in source
Push-Location $root
$grep = Select-String -Path "backend\src\main\java\**\*.java" -Pattern "api/finding|api/internal/finding" -ErrorAction SilentlyContinue
Pop-Location
if ($grep) { $failed += "source still maps /api/finding: $($grep.Count)" } else { Write-Output "[PASS] DEL-03 source has no /api/finding mapping" }

# 2) both legacy tables are gone (V31)
$tables = & docker exec aias-mysql mysql -uroot -plocal_root_123 -N -B -e "SHOW TABLES LIKE 'legacy_finding%';" aias 2>$null
$tables = ($tables | Out-String).Trim()
if ($tables -eq "") {
    Write-Output "[PASS] DEL-03 legacy_finding_20261209 dropped (V31)"
} else {
    $failed += "legacy finding table still present: $tables"
}

# V34: the placeholder table must be BACK and empty (V1 baseline guards depend on it;
# dropping it made re-applying migrations fail with "Duplicate check constraint name").
$placeholder = (& docker exec aias-mysql mysql -uroot -plocal_root_123 -N -B -e "SELECT COUNT(*) FROM finding;" aias 2>$null | Out-String).Trim()
if ($placeholder -eq "0") {
    Write-Output "[PASS] DEL-03 placeholder table finding exists and is empty (V34, 0 rows)"
} else {
    $failed += "finding placeholder missing or not empty: rows=$placeholder"
}

# 3) archive must exist and be parseable-ish (row markers), so the DROP is reversible
$archive = Join-Path $root "docs\evidence\db-archive\20261209_173859"
$legacyJson = Join-Path $archive "legacy_finding_20261209.json"
$findingJson = Join-Path $archive "finding.json"
if (-not (Test-Path $legacyJson) -or -not (Test-Path $findingJson)) {
    $failed += "archive json missing under docs\evidence\db-archive\20261209_173859"
} else {
    $legacySize = (Get-Item $legacyJson).Length
    $findingSize = (Get-Item $findingJson).Length
    if ($legacySize -gt 1000 -and $findingSize -ge 2) {
        Write-Output "[PASS] DEL-03 archive present (legacy_json=$legacySize bytes, finding_json=$findingSize bytes)"
    } else {
        $failed += "archive json too small: legacy=$legacySize finding=$findingSize"
    }
}

# 4) flyway must remember the drop (V31 success=1)
$v31 = (& docker exec aias-mysql mysql -uroot -plocal_root_123 -N -B -e "SELECT GROUP_CONCAT(CONCAT(version,':',success) ORDER BY version) FROM flyway_schema_history WHERE version IN ('31','33','34');" aias 2>$null | Out-String).Trim()
if ($v31 -eq "31:1,33:1,34:1") {
    Write-Output "[PASS] DEL-03 V31/V33/V34 applied (success=1)"
} else {
    $failed += "legacy migrations not applied: $v31"
}

if ($failed.Count -gt 0) {
    foreach ($item in $failed) { Write-Output "[FAIL] $item" }
    exit 1
}
Write-Output "summary: FAIL=0"
exit 0
