# =============================================================
# AIAS legacy-finding reference scan (C3 / DB legacy-table fusion)
#
# Answers one question: does any code still read or write the two
# tables this batch wants to drop?
#
#   legacy_finding_20261209   (old finding table, renamed by V28)
#   finding                   (empty placeholder created by V28)
#
# Three passes, each dumped verbatim so the verdict can be re-checked
# by hand later:
#   java    backend\src\**\*.java
#   python  ai-platform\app, ai-platform\tests, scripts\**\*.py
#   sql     backend\src\main\resources\db\migration\*.sql + any other *.sql
#
# A raw hit is NOT a reference. `\bfinding\b` also matches:
#   * other tables      task_finding, crawl_finding, vuln_evidence ...
#   * column names      finding_id, finding_ids, finding_type
#   * local variables   TaskFindingRecord finding = ...
#   * HTTP routes       /api/internal/v1/tasks/{id}/tree/finding
#   * prose             "confirmed finding 必须有 evidence"
# so the script prints a second, strict section: only lines that look
# like SQL against the literal table (`FROM finding`, `TABLE_NAME='finding'`,
# `ALTER TABLE finding`, ...). Those are the ones that decide the drop.
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\scan-legacy-finding-refs.ps1
#   powershell ... -File scripts\scan-legacy-finding-refs.ps1 -OutFile <path>
# Exit code: 0 = scan completed (verdict is written, not enforced).
# =============================================================
param(
    [string]$OutFile = '',
    [switch]$Quiet
)

$ErrorActionPreference = 'Continue'
$root = Split-Path -Parent $PSScriptRoot
if (-not $OutFile) { $OutFile = Join-Path $root 'docs\evidence\db-archive\refs-scan.txt' }

$legacyPattern = 'legacy_finding_20261209'
$barePattern = '\bfinding\b'
# strict: the literal table name used as a SQL object
$strictPattern = '(?i)(from|into|update|table|join|rename\s+table)\s+`?finding`?(?![A-Za-z0-9_])|TABLE_NAME\s*=\s*''finding'''

$lines = New-Object System.Collections.Generic.List[string]
function Emit([string]$text) {
    $script:lines.Add($text)
    if (-not $Quiet) { Write-Host $text }
}

function RelPath([string]$full) {
    return $full.Replace($root + '\', '')
}

Emit ('# AIAS legacy finding reference scan')
Emit ('# generated : ' + (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'))
Emit ('# repo root : ' + $root)
Emit ('# branch    : ' + (& git -C $root rev-parse --abbrev-ref HEAD 2>$null))
Emit ('# head      : ' + (& git -C $root rev-parse --short HEAD 2>$null))
Emit ''

$summary = New-Object System.Collections.Generic.List[string]

# ---------------------------------------------------------------- 1) java
Emit '=================================================================='
Emit '## 1) JAVA  backend\src\**\*.java'
Emit '=================================================================='
$javaFiles = Get-ChildItem (Join-Path $root 'backend\src') -Recurse -Include *.java -File
Emit ('# files scanned : ' + @($javaFiles).Count)
Emit ''
Emit ('--- raw hits: ' + $legacyPattern + ' ---')
$javaLegacy = $javaFiles | Select-String -Pattern $legacyPattern
if ($javaLegacy) { $javaLegacy | ForEach-Object { Emit ((RelPath $_.Path) + ':' + $_.LineNumber + ': ' + $_.Line.Trim()) } }
else { Emit '(none)' }
Emit ''
Emit ('--- raw hits: ' + $barePattern + ' ---')
$javaBare = $javaFiles | Select-String -Pattern $barePattern
if ($javaBare) { $javaBare | ForEach-Object { Emit ((RelPath $_.Path) + ':' + $_.LineNumber + ': ' + $_.Line.Trim()) } }
else { Emit '(none)' }
Emit ''
Emit '--- strict hits (literal table in SQL) ---'
$javaStrict = $javaFiles | Select-String -Pattern $strictPattern
if ($javaStrict) { $javaStrict | ForEach-Object { Emit ((RelPath $_.Path) + ':' + $_.LineNumber + ': ' + $_.Line.Trim()) } }
else { Emit '(none)' }
Emit ''
$summary.Add(('java    : files={0} raw_legacy={1} raw_bare={2} strict={3}' -f @($javaFiles).Count, @($javaLegacy).Count, @($javaBare).Count, @($javaStrict).Count))

# ---------------------------------------------------------------- 2) python
Emit '=================================================================='
Emit '## 2) PYTHON  ai-platform\app, ai-platform\tests, scripts\**\*.py'
Emit '=================================================================='
$pyRoots = @(
    (Join-Path $root 'ai-platform\app'),
    (Join-Path $root 'ai-platform\tests'),
    (Join-Path $root 'scripts')
) | Where-Object { Test-Path $_ }
$pyFiles = @()
foreach ($r in $pyRoots) { $pyFiles += Get-ChildItem $r -Recurse -Include *.py -File }
Emit ('# files scanned : ' + @($pyFiles).Count)
Emit ''
Emit ('--- raw hits: ' + $legacyPattern + ' ---')
$pyLegacy = $pyFiles | Select-String -Pattern $legacyPattern
if ($pyLegacy) { $pyLegacy | ForEach-Object { Emit ((RelPath $_.Path) + ':' + $_.LineNumber + ': ' + $_.Line.Trim()) } }
else { Emit '(none)' }
Emit ''
Emit ('--- raw hits: ' + $barePattern + ' ---')
$pyBare = $pyFiles | Select-String -Pattern $barePattern
if ($pyBare) { $pyBare | ForEach-Object { Emit ((RelPath $_.Path) + ':' + $_.LineNumber + ': ' + $_.Line.Trim()) } }
else { Emit '(none)' }
Emit ''
Emit '--- strict hits (literal table in SQL) ---'
$pyStrict = $pyFiles | Select-String -Pattern $strictPattern
if ($pyStrict) { $pyStrict | ForEach-Object { Emit ((RelPath $_.Path) + ':' + $_.LineNumber + ': ' + $_.Line.Trim()) } }
else { Emit '(none)' }
Emit ''
$summary.Add(('python  : files={0} raw_legacy={1} raw_bare={2} strict={3}' -f @($pyFiles).Count, @($pyLegacy).Count, @($pyBare).Count, @($pyStrict).Count))

# ---------------------------------------------------------------- 3) sql
Emit '=================================================================='
Emit '## 3) SQL  *.sql (migration dir first, then the rest of the repo)'
Emit '=================================================================='
$migrationDir = Join-Path $root 'backend\src\main\resources\db\migration'
$sqlFiles = Get-ChildItem $root -Recurse -Include *.sql -File |
    Where-Object { $_.FullName -notmatch '\\target\\' -and $_.FullName -notmatch '\\node_modules\\' }
Emit ('# files scanned : ' + @($sqlFiles).Count + ' (migration dir: ' + @(Get-ChildItem $migrationDir -Filter *.sql -File).Count + ')')
Emit ''
Emit ('--- raw hits: ' + $legacyPattern + ' ---')
$sqlLegacy = $sqlFiles | Select-String -Pattern $legacyPattern
if ($sqlLegacy) { $sqlLegacy | ForEach-Object { Emit ((RelPath $_.Path) + ':' + $_.LineNumber + ': ' + $_.Line.Trim()) } }
else { Emit '(none)' }
Emit ''
Emit ('--- raw hits: ' + $barePattern + ' (migration dir only) ---')
$sqlBare = Get-ChildItem $migrationDir -Filter *.sql -File | Select-String -Pattern $barePattern
if ($sqlBare) { $sqlBare | ForEach-Object { Emit ((RelPath $_.Path) + ':' + $_.LineNumber + ': ' + $_.Line.Trim()) } }
else { Emit '(none)' }
Emit ''
Emit '--- strict hits (literal table in SQL) ---'
$sqlStrict = $sqlFiles | Select-String -Pattern $strictPattern
if ($sqlStrict) { $sqlStrict | ForEach-Object { Emit ((RelPath $_.Path) + ':' + $_.LineNumber + ': ' + $_.Line.Trim()) } }
else { Emit '(none)' }
Emit ''
$summary.Add(('sql     : files={0} raw_legacy={1} raw_bare_migration={2} strict={3}' -f @($sqlFiles).Count, @($sqlLegacy).Count, @($sqlBare).Count, @($sqlStrict).Count))

# ---------------------------------------------------------------- 4) runtime deps
Emit '=================================================================='
Emit '## 4) DATABASE side dependencies (views / triggers / FK)'
Emit '=================================================================='
$q = "SELECT 'VIEW',TABLE_NAME FROM information_schema.VIEWS WHERE TABLE_SCHEMA='aias' AND VIEW_DEFINITION LIKE '%finding%' " +
     "UNION ALL SELECT 'TRIGGER',TRIGGER_NAME FROM information_schema.TRIGGERS WHERE TRIGGER_SCHEMA='aias' AND ACTION_STATEMENT LIKE '%finding%' " +
     "UNION ALL SELECT 'FK',CONCAT(TABLE_NAME,'->',REFERENCED_TABLE_NAME) FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA='aias' AND REFERENCED_TABLE_NAME IN ('finding','legacy_finding_20261209');"
$mysqlPwd = $env:MYSQL_ROOT_PASSWORD
if (-not $mysqlPwd) { $mysqlPwd = 'local_root_123' }
$deps = & docker exec -e MYSQL_PWD=$mysqlPwd aias-mysql mysql -uroot -N -B -e $q 2>$null
if ($deps) { $deps | ForEach-Object { Emit $_ } } else { Emit '(none: no view / trigger / FK depends on either table)' }
Emit ''
$summary.Add(('db      : dependent views/triggers/FK = ' + @($deps).Count))

Emit '=================================================================='
Emit '## SUMMARY'
Emit '=================================================================='
foreach ($s in $summary) { Emit $s }

$outDir = Split-Path -Parent $OutFile
if ($outDir -and -not (Test-Path $outDir)) { New-Item -ItemType Directory -Force -Path $outDir | Out-Null }
[System.IO.File]::WriteAllLines($OutFile, $lines, (New-Object System.Text.UTF8Encoding($false)))
if (-not $Quiet) { Write-Host ('[scan] written -> ' + $OutFile) }
exit 0
