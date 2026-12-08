# =============================================================
# AIAS database backup (Windows PowerShell 5.1+)
#
# Why this file is ASCII-only: PowerShell 5.1 decodes a UTF-8 file
# without BOM as ANSI (CP936), which ate newlines in the old Chinese
# comments and made the script fail to parse at all. Keeping the
# source ASCII avoids that while leaving the repo encoding convention
# (UTF-8 without BOM) untouched.
#
# P1-10 fix: the old version hardcoded database sentinel_x / container
# sentinel-mysql. Now everything is resolved from .env, then from the
# live docker state, then from an override parameter.
#
# Resolution order:
#   database : -Database > MYSQL_DATABASE in .env > process env > aias
#   container: -Container > running aias-mysql > running *mysql*
#              > compose service mysql > host mysqldump (no container)
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File backup-db.ps1 -DryRun
#   powershell -NoProfile -ExecutionPolicy Bypass -File backup-db.ps1
#   powershell ... -File backup-db.ps1 -RetentionDays 30
#   powershell ... -File backup-db.ps1 -Container aias-mysql -Database aias
#
# Output: backups\<database>_YYYYmmdd_HHMMSS.sql.gz
# Restore example:
#   gunzip -c backups\aias_20261209_030000.sql.gz | \
#     docker exec -i aias-mysql sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" aias'
#
# A dump is only reported as success when mysqldump exits 0 AND the
# gzip payload carries the mysqldump header; empty files are removed
# and the script exits non-zero.
# =============================================================
param(
    [int]$RetentionDays = 14,
    [string]$Database = '',
    [string]$Container = '',
    [string]$EnvFile = '',
    [switch]$DryRun
)

$ErrorActionPreference = 'Stop'

function Write-Log([string]$Message) {
    Write-Host ('[{0}] {1}' -f (Get-Date -Format 'yyyy-MM-dd HH:mm:ss'), $Message)
}

function Fail([string]$Message) {
    Write-Host ('[backup][ERROR] ' + $Message) -ForegroundColor Red
    exit 1
}

function Read-EnvValue([string]$Path, [string]$Key) {
    if (-not $Path -or -not (Test-Path -LiteralPath $Path)) { return '' }
    $hit = Select-String -LiteralPath $Path -Pattern ('^' + [regex]::Escape($Key) + '=(.*)$') -ErrorAction SilentlyContinue |
        Select-Object -First 1
    if (-not $hit) { return '' }
    return $hit.Matches[0].Groups[1].Value.Trim().Trim('"').Trim("'")
}

# ---------------- 1. locate deploy root and .env ----------------
$scriptDir = $PSScriptRoot
if (-not $scriptDir) { $scriptDir = Split-Path -Parent $MyInvocation.MyCommand.Path }
# script in repo root (AIAS-docker): deploy root = script dir
# script in <repo>\scripts: deploy root = parent of scripts
$deployRoot = $scriptDir
if ((Split-Path -Leaf $scriptDir) -eq 'scripts') { $deployRoot = Split-Path -Parent $scriptDir }

$envCandidates = @()
if ($EnvFile) { $envCandidates += $EnvFile }
$envCandidates += (Join-Path $deployRoot '.env')
# when run from the AIAS repo, fall back to the sibling deployment repo
$envCandidates += (Join-Path $deployRoot '..\AIAS-docker\.env')

$envPath = ''
foreach ($candidate in $envCandidates) {
    if ($candidate -and (Test-Path -LiteralPath $candidate)) {
        $envPath = (Resolve-Path -LiteralPath $candidate).ProviderPath
        break
    }
}

# ---------------- 2. resolve database name ----------------
$dbName = ''
$dbSource = ''
if ($Database) { $dbName = $Database.Trim(); $dbSource = 'param -Database' }
if (-not $dbName -and $envPath) {
    $dbName = Read-EnvValue $envPath 'MYSQL_DATABASE'
    if ($dbName) { $dbSource = '.env ' + $envPath }
}
if (-not $dbName -and $env:MYSQL_DATABASE) {
    $dbName = ('{0}' -f $env:MYSQL_DATABASE).Trim()
    $dbSource = 'process env MYSQL_DATABASE'
}
if (-not $dbName) { $dbName = 'aias'; $dbSource = 'default (MYSQL_DATABASE not set)' }

# the name is embedded in a container command line, keep a strict whitelist
if ($dbName -notmatch '^[A-Za-z0-9_]+$') {
    Fail ('invalid database name: {0} (only letters / digits / underscore)' -f $dbName)
}
if ($RetentionDays -lt 0) { Fail ('invalid retention days: {0}' -f $RetentionDays) }

# ---------------- 3. detect container ----------------
$dockerExe = ''
$dockerCmd = Get-Command docker -ErrorAction SilentlyContinue
if ($dockerCmd) { $dockerExe = $dockerCmd.Source }

$running = @()
if ($dockerExe) {
    try {
        $running = @(& $dockerExe ps --format '{{.Names}}' 2>$null)
    } catch {
        $running = @()
    }
    $running = @($running | Where-Object { $_ -and ('{0}' -f $_).Trim() -ne '' } | ForEach-Object { ('{0}' -f $_).Trim() })
}

$containerName = ''
$containerSource = ''
if ($Container) {
    $containerName = $Container.Trim()
    $containerSource = 'param -Container'
} elseif ($running -contains 'aias-mysql') {
    $containerName = 'aias-mysql'
    $containerSource = 'default aias-mysql (running)'
} else {
    $auto = $running | Where-Object { $_ -match 'mysql' } | Select-Object -First 1
    if ($auto) {
        $containerName = $auto
        $containerSource = 'auto-detect (running container name contains mysql)'
    }
}
if (-not $containerName -and $dockerExe) {
    Push-Location -LiteralPath $deployRoot
    try {
        $cid = (& $dockerExe compose ps -q mysql 2>$null | Select-Object -First 1)
        if ($cid) {
            $cname = (& $dockerExe inspect -f '{{.Name}}' $cid 2>$null | Select-Object -First 1)
            if ($cname) {
                $containerName = ('{0}' -f $cname).Trim().TrimStart('/')
                $containerSource = 'compose service mysql'
            }
        }
    } catch {
        # compose not usable, fall through to host mysqldump
    } finally {
        Pop-Location
    }
}
if ($containerName -and ($running.Count -gt 0) -and ($running -notcontains $containerName)) {
    Write-Host ('[backup][WARN] container not in running list: {0}' -f $containerName) -ForegroundColor Yellow
}

# ---------------- 4. resolve password / port ----------------
$rootPw = ''
if ($envPath) { $rootPw = Read-EnvValue $envPath 'MYSQL_ROOT_PASSWORD' }
if (-not $rootPw -and $env:MYSQL_ROOT_PASSWORD) { $rootPw = '{0}' -f $env:MYSQL_ROOT_PASSWORD }
if (-not $rootPw -and $containerName -and $dockerExe) {
    try {
        $rootPw = ('{0}' -f ((& $dockerExe exec $containerName printenv MYSQL_ROOT_PASSWORD 2>$null | Select-Object -First 1))).Trim()
    } catch {
        $rootPw = ''
    }
}

$hostPort = ''
if ($envPath) { $hostPort = Read-EnvValue $envPath 'MYSQL_PORT' }
if (-not $hostPort -and $env:MYSQL_PORT) { $hostPort = '{0}' -f $env:MYSQL_PORT }
if (-not $hostPort -and $containerName -and $dockerExe) {
    try {
        $mapping = (& $dockerExe port $containerName '3306/tcp' 2>$null | Select-Object -First 1)
        if ($mapping -match ':(\d+)\s*$') { $hostPort = $Matches[1] }
    } catch {
        $hostPort = ''
    }
}
if (-not $hostPort) { $hostPort = '3306' }
if ($hostPort -notmatch '^[0-9]+$') { Fail ('invalid mysql port: {0}' -f $hostPort) }

# ---------------- 5. choose engine / target file ----------------
$engine = ''
if ($containerName -and $dockerExe) {
    $engine = 'docker-exec'
} elseif (Get-Command mysqldump -ErrorAction SilentlyContinue) {
    $engine = 'host-mysqldump'
}

$backupDir = Join-Path $deployRoot 'backups'
$stamp = Get-Date -Format 'yyyyMMdd_HHmmss'
$outFile = Join-Path $backupDir ('{0}_{1}.sql.gz' -f $dbName, $stamp)

$containerText = '<none>'
if ($containerName) { $containerText = $containerName + '  <- ' + $containerSource }
$engineText = '<none>'
if ($engine) { $engineText = $engine }
if ($engine -eq 'host-mysqldump') { $engineText = $engine + '  (127.0.0.1:' + $hostPort + ')' }
$envText = '<not found>'
if ($envPath) { $envText = $envPath }

Write-Log ('deploy root : ' + $deployRoot)
Write-Log ('env file    : ' + $envText)
Write-Log ('database    : ' + $dbName + '  <- ' + $dbSource)
Write-Log ('container   : ' + $containerText)
Write-Log ('engine      : ' + $engineText)
Write-Log ('backup file : ' + $outFile)

if ($DryRun) {
    Write-Log 'dry-run     : nothing executed (no dump, no file written, no retention cleanup)'
    if (-not $engine) {
        Write-Host '[backup][WARN] no running MySQL container and no mysqldump on host; a real run would fail here.' -ForegroundColor Yellow
    }
    if (-not $rootPw) {
        Write-Host '[backup][WARN] MYSQL_ROOT_PASSWORD not found in .env / process env / container env.' -ForegroundColor Yellow
    }
    exit 0
}

if (-not $engine) {
    Fail ('cannot dump: no MySQL container found (tried aias-mysql, *mysql*, compose service mysql) and no mysqldump on host. ' +
          'Check: docker ps ; docker compose ps mysql')
}
if (-not $rootPw) {
    Fail ('MYSQL_ROOT_PASSWORD not found in ' + $envText + ' / process env / container env')
}

# ---------------- 6. run dump, raw bytes straight into gzip ----------------
if (-not (Test-Path -LiteralPath $backupDir)) {
    New-Item -ItemType Directory -Force -Path $backupDir | Out-Null
}

$exe = ''
$argList = @()
$oldPwd = $env:MYSQL_PWD
if ($engine -eq 'docker-exec') {
    $exe = $dockerExe
    $argList = @(
        'exec', '-e', ('MYSQL_PWD=' + $rootPw), $containerName, 'mysqldump', '-uroot',
        '--single-transaction', '--routines', '--triggers', '--default-character-set=utf8mb4',
        $dbName
    )
} else {
    $exe = (Get-Command mysqldump).Source
    $argList = @(
        '-h', '127.0.0.1', '-P', $hostPort, '-uroot',
        '--single-transaction', '--routines', '--triggers', '--default-character-set=utf8mb4',
        $dbName
    )
    $env:MYSQL_PWD = $rootPw
}

$argStr = ($argList | ForEach-Object {
    if ($_ -match '[\s"]') { '"' + ($_ -replace '"', '\"') + '"' } else { $_ }
}) -join ' '
$displayArgs = $argStr
if ($rootPw) { $displayArgs = $displayArgs.Replace($rootPw, '***') }
Write-Log ('running     : ' + (Split-Path -Leaf $exe) + ' ' + $displayArgs)

$exitCode = -1
$stderrText = ''
$proc = $null
$fileStream = $null
$gzipStream = $null
try {
    $psi = New-Object System.Diagnostics.ProcessStartInfo
    $psi.FileName = $exe
    $psi.Arguments = $argStr
    $psi.UseShellExecute = $false
    $psi.RedirectStandardOutput = $true
    $psi.RedirectStandardError = $true
    $psi.CreateNoWindow = $true

    $proc = New-Object System.Diagnostics.Process
    $proc.StartInfo = $psi
    [void]$proc.Start()

    $errTask = $proc.StandardError.ReadToEndAsync()
    $fileStream = [System.IO.File]::Create($outFile)
    $gzipStream = New-Object System.IO.Compression.GZipStream($fileStream, [System.IO.Compression.CompressionLevel]::Optimal)
    $proc.StandardOutput.BaseStream.CopyTo($gzipStream)
    $proc.WaitForExit()
    $stderrText = $errTask.Result
    $exitCode = $proc.ExitCode
} catch {
    $stderrText = $_.Exception.Message
    $exitCode = -1
} finally {
    if ($gzipStream) { $gzipStream.Dispose() }
    if ($fileStream) { $fileStream.Dispose() }
    if ($null -eq $oldPwd) {
        Remove-Item Env:MYSQL_PWD -ErrorAction SilentlyContinue
    } else {
        $env:MYSQL_PWD = $oldPwd
    }
}

if ($exitCode -ne 0) {
    Remove-Item -LiteralPath $outFile -Force -ErrorAction SilentlyContinue
    Fail ('dump failed (exit ' + $exitCode + '): ' + $stderrText.Trim())
}

# ---------------- 7. verify result, never accept an empty dump ----------------
$size = (Get-Item -LiteralPath $outFile).Length
$head = ''
if ($size -gt 0) {
    try {
        $in = [System.IO.File]::OpenRead($outFile)
        try {
            $z = New-Object System.IO.Compression.GZipStream($in, [System.IO.Compression.CompressionMode]::Decompress)
            $buf = New-Object byte[] 4096
            $n = $z.Read($buf, 0, $buf.Length)
            if ($n -gt 0) { $head = [System.Text.Encoding]::UTF8.GetString($buf, 0, $n) }
            $z.Dispose()
        } finally {
            $in.Dispose()
        }
    } catch {
        $head = ''
    }
}
if ($size -lt 200 -or $head -notmatch 'MySQL dump') {
    Remove-Item -LiteralPath $outFile -Force -ErrorAction SilentlyContinue
    $detail = ''
    if ($stderrText) { $detail = ' stderr: ' + $stderrText.Trim() }
    Fail ('dump looks empty/invalid (size=' + $size + ' bytes, no mysqldump header). ' +
          'Check MYSQL_ROOT_PASSWORD, database name and container state.' + $detail)
}

Write-Log ('done        : ' + $outFile + ' (' + $size + ' bytes)')

# ---------------- 8. retention cleanup ----------------
$expired = Get-ChildItem -LiteralPath $backupDir -Filter ('{0}_*.sql.gz' -f $dbName) |
    Where-Object { $_.LastWriteTime -lt (Get-Date).AddDays(-$RetentionDays) }
foreach ($f in $expired) { Remove-Item -LiteralPath $f.FullName -Force -ErrorAction SilentlyContinue }
Write-Log ('retention   : removed ' + @($expired).Count + ' backup(s) older than ' + $RetentionDays + ' day(s)')
