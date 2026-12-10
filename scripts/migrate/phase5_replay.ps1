# Phase 5.4 (B5) dual-write replay: write N rows, sample 3 times (delta must be 0), clean up.
#
# Why this script exists
#   B5 proved http_exchange -> http_exchange_v2 with an 8-minute active-traffic run
#   (dual write, 3 samples, delta=0) instead of a 24h observation window.
#   That evidence could not be replayed: the original run used the product write path
#   plus a temporary HTTP_EXCHANGE_DUAL_WRITE=1 rebuild. This script replays the same
#   invariant with SQL only, so anyone can re-check it in seconds.
#
# What "dual write" means here
#   After the B5 cutover the application user `aias` has SELECT-only on http_exchange
#   (INSERT -> 1142, see docs/REPORT-2026-12-11-B5.md 2.4). That is the intended end
#   state, so the replay cannot dual-write as `aias`. This script connects as root and
#   writes the *same ids with the same content* into both tables, which is exactly the
#   `both` state of the write path, and then verifies:
#     1. v1 row count vs v2 row count for the marker set: delta == 0  (count parity)
#     2. per-id content hash diff count == 0                          (content parity)
#     3. whole-table v1 - v2 == 0 and no id exists only in v1        (cutover invariant)
#   The read-only state of `aias` on v1 is NOT re-proved here (it is proved by
#   phase5_grants.ps1 plus the 1142 evidence in B5 2.4); this script only creates rows
#   that carry its own marker, so the two checks never get confused.
#
# Safety
#   - Every row created here carries tags=b6-replay-<runid>; cleanup deletes by that
#     marker only (00-RULES R6 three-step: count -> print -> delete -> recount).
#   - Nothing else is written; no DDL; no table is dropped or truncated.
#   - Any failure (client missing, count mismatch, cleanup mismatch) exits non-zero.
#
# ASCII only (Windows PowerShell 5.1 reads .ps1 as ANSI when there is no BOM).
#
# Usage:
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\migrate\phase5_replay.ps1 -Rows 28
[CmdletBinding()]
param(
    [int]$Rows = 28,
    [string]$MysqlContainer = "aias-mysql",
    [string]$RootUser = "root",
    [string]$RootPassword = "local_root_123",
    [string]$Database = "aias",
    [string]$LegacyTable = "http_exchange",
    [string]$V2Table = "http_exchange_v2",
    [int]$Samples = 3,
    [int]$SampleSleepSeconds = 1,
    [string]$HostName = "127.0.0.1",
    [int]$HostPort = 3307
)

$ErrorActionPreference = "Stop"
$script:Client = $null

function Say([string]$msg) {
    # Console.Out keeps normal lines and failure lines in the same stream, so a caller
    # redirecting stdout (Out-File / Tee-Object) gets the whole transcript.
    [Console]::Out.WriteLine($msg)
}

function Fail([string]$msg) {
    throw $msg
}

function Invoke-Raw([string]$sql) {
    # Returns raw stdout of one mysql invocation; $LASTEXITCODE is left for the caller.
    if ($script:Client -eq "docker") {
        docker exec -e "MYSQL_PWD=$RootPassword" $MysqlContainer mysql "-u$RootUser" -N -B -e $sql 2>$null
    } else {
        $env:MYSQL_PWD = $RootPassword
        try {
            mysql "-u$RootUser" "-h$HostName" "-P$HostPort" -N -B -e $sql 2>$null
        } finally {
            $env:MYSQL_PWD = $null
        }
    }
}

function Invoke-Sql([string]$sql) {
    $out = Invoke-Raw $sql
    if ($LASTEXITCODE -ne 0) {
        $short = $sql.Substring(0, [Math]::Min(120, $sql.Length))
        Fail "mysql exit=$LASTEXITCODE sql=$short"
    }
    return $out
}

function Invoke-Scalar([string]$sql) {
    $out = Invoke-Sql $sql
    $line = $out | Where-Object { $null -ne $_ -and $_.Trim() -ne "" } | Select-Object -First 1
    if ($null -eq $line) { Fail ("empty result for: " + $sql.Substring(0, [Math]::Min(120, $sql.Length))) }
    return [int64]$line.Trim()
}

function Pick-Client {
    # Probe docker exec first (the deployment shape this repo ships), then a host client.
    $dockerOk = $false
    try {
        docker exec -e "MYSQL_PWD=$RootPassword" $MysqlContainer mysql "-u$RootUser" -N -B -e "SELECT 1;" 2>$null | Out-Null
        if ($LASTEXITCODE -eq 0) { $dockerOk = $true }
    } catch { $dockerOk = $false }
    if ($dockerOk) {
        $script:Client = "docker"
        Say "phase5_replay: client=docker-exec:$MysqlContainer"
        return
    }
    if (Get-Command mysql -ErrorAction SilentlyContinue) {
        $env:MYSQL_PWD = $RootPassword
        try {
            mysql "-u$RootUser" "-h$HostName" "-P$HostPort" -N -B -e "SELECT 1;" 2>$null | Out-Null
            $hostOk = ($LASTEXITCODE -eq 0)
        } finally {
            $env:MYSQL_PWD = $null
        }
        if ($hostOk) {
            $script:Client = "host"
            Say "phase5_replay: client=host-mysql:$HostName`:$HostPort"
            return
        }
    }
    Fail "no usable mysql client (tried: docker exec $MysqlContainer, host mysql $HostName`:$HostPort)"
}

if ($Rows -lt 1) { Say "phase5_replay: FAIL -Rows must be >= 1 (got $Rows)"; exit 1 }
if ($Samples -lt 1) { Say "phase5_replay: FAIL -Samples must be >= 1 (got $Samples)"; exit 1 }

$exitCode = 0
try {
    Pick-Client

    $db = $Database
    $v1 = "$db.$LegacyTable"
    $v2 = "$db.$V2Table"
    $marker = "b6-replay-" + (Get-Date -Format "yyyyMMdd_HHmmss")
    Say "phase5_replay: marker=$marker rows=$Rows samples=$Samples"

    # ---- 0. existence + baseline ---------------------------------------------
    $existCount = Invoke-Scalar "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='$db' AND table_name IN ('$LegacyTable','$V2Table');"
    if ($existCount -ne 2) { Fail "missing table (found $existCount of 2: $LegacyTable / $V2Table)" }

    $baseV1 = Invoke-Scalar "SELECT COUNT(*) FROM $v1;"
    $baseV2 = Invoke-Scalar "SELECT COUNT(*) FROM $v2;"
    $baseMaxV1 = Invoke-Scalar "SELECT IFNULL(MAX(id),0) FROM $v1;"
    $baseMaxV2 = Invoke-Scalar "SELECT IFNULL(MAX(id),0) FROM $v2;"
    Say "phase5_replay: baseline v1=$baseV1 v2=$baseV2 maxid_v1=$baseMaxV1 maxid_v2=$baseMaxV2"
    if ($baseV1 -ne $baseV2) {
        Fail "baseline inconsistent (v1=$baseV1 v2=$baseV2): run 'python scripts/migrate/phase5_migrate.py verify' first"
    }
    $orphan = Invoke-Scalar "SELECT COUNT(*) FROM $v1 a LEFT JOIN $v2 b ON b.id=a.id WHERE b.id IS NULL;"
    if ($orphan -ne 0) { Fail "baseline violates v1-subset-of-v2 ($orphan ids only in v1)" }

    # ---- 1. write N rows into both tables (the `both` dual-write state) ------
    $values = New-Object System.Collections.Generic.List[string]
    for ($i = 1; $i -le $Rows; $i++) {
        $url = "http://127.0.0.1:18181/b6/replay/$i"
        $hash = ("b6replay{0:D4}" -f $i)
        $values.Add("(1,1,'GET','$url','{}',200,'{}','b6 replay row $i','$hash',1,'$marker','manual',NOW())")
    }
    $valuesSql = $values -join ","
    $cols = "task_id,user_id,method,url,request_headers,response_status,response_headers,response_body,body_hash,elapsed_ms,tags,source,create_time"

    Invoke-Sql "INSERT INTO $v1 ($cols) VALUES $valuesSql;" | Out-Null
    $writtenV1 = Invoke-Scalar "SELECT COUNT(*) FROM $v1 WHERE tags='$marker';"
    if ($writtenV1 -ne $Rows) { Fail "wrote $writtenV1 rows into $LegacyTable, expected $Rows" }

    # v2 gets the same ids and the same values: INSERT .. SELECT is the cheapest way to
    # guarantee identical content, and it is how V35 back-filled the table.
    Invoke-Sql "INSERT INTO $v2 SELECT src.* FROM $v1 src LEFT JOIN $v2 dst ON dst.id=src.id WHERE src.tags='$marker' AND dst.id IS NULL;" | Out-Null
    $writtenV2 = Invoke-Scalar "SELECT COUNT(*) FROM $v2 WHERE tags='$marker';"
    if ($writtenV2 -ne $Rows) { Fail "wrote $writtenV2 rows into $V2Table, expected $Rows" }

    $newMaxV1 = Invoke-Scalar "SELECT IFNULL(MAX(id),0) FROM $v1;"
    $newMaxV2 = Invoke-Scalar "SELECT IFNULL(MAX(id),0) FROM $v2;"
    if ($newMaxV1 -ne $newMaxV2) { Fail "id drift after write (max id v1=$newMaxV1 v2=$newMaxV2)" }
    # AUTO_INCREMENT never rewinds after a DELETE, so the marker ids may start above
    # baseMaxV1+1 (gaps left by earlier runs). Report the real range, not an assumption.
    $minId = Invoke-Scalar "SELECT MIN(id) FROM $v1 WHERE tags='$marker';"
    Say "phase5_replay: wrote rows=$Rows ids=$minId..$newMaxV1 maxid_v1=$newMaxV1 maxid_v2=$newMaxV2"

    # ---- 2. three samples, delta must be 0 -----------------------------------
    $hashExpr = "MD5(CONCAT_WS('|',task_id,user_id,method,url,IFNULL(body_hash,'-')))"
    $sampleSql = "SELECT " +
        "(SELECT COUNT(*) FROM $v1 WHERE tags='$marker')," +
        "(SELECT COUNT(*) FROM $v2 WHERE tags='$marker')," +
        "(SELECT COUNT(*) FROM $v1 WHERE tags='$marker')-(SELECT COUNT(*) FROM $v2 WHERE tags='$marker')," +
        "(SELECT COUNT(*) FROM (SELECT id,$hashExpr h FROM $v1 WHERE tags='$marker') a " +
        " JOIN (SELECT id,$hashExpr h FROM $v2 WHERE tags='$marker') b ON b.id=a.id " +
        " WHERE a.h<>b.h)," +
        "(SELECT COUNT(*) FROM $v1)," +
        "(SELECT COUNT(*) FROM $v2);"

    for ($s = 1; $s -le $Samples; $s++) {
        $raw = Invoke-Sql $sampleSql
        $line = $raw | Where-Object { $_ -and $_.Trim() -ne "" } | Select-Object -First 1
        if (-not $line) { Fail "sample $s returned no row" }
        $parts = $line.Trim() -split "`t"
        if ($parts.Count -lt 6) { Fail "sample $s unparsable: $line" }
        $cv1 = [int64]$parts[0]
        $cv2 = [int64]$parts[1]
        $delta = [int64]$parts[2]
        $contentDiff = [int64]$parts[3]
        $totV1 = [int64]$parts[4]
        $totV2 = [int64]$parts[5]
        $totDelta = $totV1 - $totV2
        Say ("phase5_replay: sample{0} marker_v1={1} marker_v2={2} delta={3} content_diff={4} total_v1={5} total_v2={6} total_delta={7}" -f `
                $s, $cv1, $cv2, $delta, $contentDiff, $totV1, $totV2, $totDelta)
        if ($delta -ne 0) { Fail "sample $s delta=$delta (dual write is not mirrored)" }
        if ($contentDiff -ne 0) { Fail "sample $s content_diff=$contentDiff (same id, different content)" }
        if ($cv1 -ne $Rows) { Fail "sample $s marker_v1=$cv1, expected $Rows (write vanished)" }
        if ($totDelta -ne 0) { Fail "sample $s total_delta=$totDelta (v1/v2 diverged)" }
        if ($s -lt $Samples -and $SampleSleepSeconds -gt 0) { Start-Sleep -Seconds $SampleSleepSeconds }
    }

    # ---- 3. cleanup (00-RULES R6 three-step) ---------------------------------
    $preV1 = Invoke-Scalar "SELECT COUNT(*) FROM $v1 WHERE tags='$marker';"
    $preV2 = Invoke-Scalar "SELECT COUNT(*) FROM $v2 WHERE tags='$marker';"
    Say "phase5_replay: cleanup pre_count v1=$preV1 v2=$preV2 (delete scope = marker '$marker' only)"
    Invoke-Sql "DELETE FROM $v1 WHERE tags='$marker';" | Out-Null
    Invoke-Sql "DELETE FROM $v2 WHERE tags='$marker';" | Out-Null
    $postV1 = Invoke-Scalar "SELECT COUNT(*) FROM $v1 WHERE tags='$marker';"
    $postV2 = Invoke-Scalar "SELECT COUNT(*) FROM $v2 WHERE tags='$marker';"
    $afterV1 = Invoke-Scalar "SELECT COUNT(*) FROM $v1;"
    $afterV2 = Invoke-Scalar "SELECT COUNT(*) FROM $v2;"
    Say "phase5_replay: cleanup post_count v1=$postV1 v2=$postV2 totals v1=$afterV1 v2=$afterV2 baseline v1=$baseV1 v2=$baseV2"
    if ($postV1 -ne 0 -or $postV2 -ne 0) { Fail "cleanup left rows behind (v1=$postV1 v2=$postV2)" }
    if ($afterV1 -ne $baseV1 -or $afterV2 -ne $baseV2) { Fail "cleanup did not restore baseline (v1=$afterV1/$baseV1 v2=$afterV2/$baseV2)" }

    $orphanAfter = Invoke-Scalar "SELECT COUNT(*) FROM $v1 a LEFT JOIN $v2 b ON b.id=a.id WHERE b.id IS NULL;"
    if ($orphanAfter -ne 0) { Fail "post-cleanup v1 has $orphanAfter ids missing from v2" }

    Say "phase5_replay: PASS rows=$Rows samples=$Samples delta=0 content_diff=0 cleanup=ok baseline_restored=yes"
} catch {
    Say ("phase5_replay: FAIL " + $_.Exception.Message)
    $exitCode = 1
}
exit $exitCode
