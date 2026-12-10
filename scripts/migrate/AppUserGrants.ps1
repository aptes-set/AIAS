# Shared app-user grant logic for MySQL (B0-2 / N-45②).
#
# Why a shared file: the exact same grant set is needed by three entry points --
#   * scripts/migrate/phase5_grants.ps1   (manual runner + read-only probe)
#   * scripts/migrate/ensure_app_user.ps1 (idempotent "make sure aias exists")
#   * AIAS-docker/deploy.ps1 + quickstart.ps1 (call ensure_app_user.ps1 after up -d)
# Three copies of a privilege list is how N-45 happened in the first place, so the
# statements live here once and the callers only supply a way to run SQL.
#
# Contract: dot-source this file, then call Ensure-AppUser with an -InvokeSql
# scriptblock. The scriptblock receives one SQL string and must return the raw
# client output lines; it decides what a failure means (phase5 keeps its old
# "swallow stderr" behaviour, ensure_app_user.ps1 throws and exits non-zero).
#
# ASCII only (Windows PowerShell 5.1 reads BOM-less non-ASCII as ANSI).

function Get-AppUserTables {
    <#
      Base tables of $Database as a string array (empty array when the database has
      no tables yet -- a fresh volume is a normal case, not an error).
    #>
    param(
        [Parameter(Mandatory = $true)][scriptblock]$InvokeSql,
        [Parameter(Mandatory = $true)][string]$Database
    )
    $sql = "SELECT table_name FROM information_schema.tables WHERE table_schema='$Database' AND table_type='BASE TABLE' ORDER BY table_name;"
    $rows = & $InvokeSql $sql
    $out = @()
    foreach ($row in @($rows)) {
        $text = ([string]$row).Trim()
        if ($text -ne "") { $out += $text }
    }
    return ,$out
}

function New-AppUserGrantStatements {
    <#
      Pure statement builder: same order/format the phase5 script always printed.
        CREATE USER IF NOT EXISTS -> REVOKE ALL -> schema-level DDL+SELECT ->
        per-table DML -> legacy table SELECT-only -> <db>_test ALL -> FLUSH
      Returns an object: Statements (string[]), Writable (string[]), TableCount (int).
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Database,
        [Parameter(Mandatory = $true)][string]$AppUser,
        [Parameter(Mandatory = $true)][string]$AppPassword,
        [Parameter(Mandatory = $true)][string]$LegacyTable,
        [string[]]$Tables = @()
    )
    $tables = @($Tables | Where-Object { $_ -and ([string]$_).Trim() -ne "" } |
        ForEach-Object { ([string]$_).Trim() })
    $writable = @($tables | Where-Object { $_ -ne $LegacyTable })

    $grants = @("CREATE USER IF NOT EXISTS '$AppUser'@'%' IDENTIFIED BY '$AppPassword';")
    $grants += "REVOKE ALL PRIVILEGES, GRANT OPTION FROM '$AppUser'@'%';"
    # Schema-level DDL but NOT schema-level DML: Flyway must be able to create/alter
    # tables on a fresh database, while INSERT/UPDATE/DELETE stay per-table so the
    # legacy http_exchange table can be SELECT-only (MySQL privileges are additive).
    $grants += "GRANT CREATE, ALTER, DROP, INDEX, REFERENCES, SELECT ON ``$Database``.* TO '$AppUser'@'%';"
    foreach ($t in $writable) {
        $grants += "GRANT SELECT, INSERT, UPDATE, DELETE ON ``$Database``.``$t`` TO '$AppUser'@'%';"
    }
    $grants += "GRANT SELECT ON ``$Database``.``$LegacyTable`` TO '$AppUser'@'%';"
    $grants += "GRANT ALL PRIVILEGES ON ``${Database}_test``.* TO '$AppUser'@'%';"
    $grants += "FLUSH PRIVILEGES;"

    return [pscustomobject]@{
        Statements = $grants
        Writable   = $writable
        TableCount = $tables.Count
    }
}

function Get-AppUserGrantRows {
    <#
      SHOW GRANTS FOR '<app>'@'%' as a string array. An empty array means either
      "user does not exist" or "no grants"; callers that need to distinguish the
      two check the exit code / error text themselves.
    #>
    param(
        [Parameter(Mandatory = $true)][scriptblock]$InvokeSql,
        [Parameter(Mandatory = $true)][string]$AppUser
    )
    $sql = "SHOW GRANTS FOR '$AppUser'@'%';"
    $rows = & $InvokeSql $sql
    $out = @()
    foreach ($row in @($rows)) {
        $text = ([string]$row).Trim()
        if ($text -ne "") { $out += $text }
    }
    return ,$out
}

function Ensure-AppUser {
    <#
      Create/refresh the app user with the shared grant set.
      -DryRun returns the plan without touching MySQL.
      On a real run the caller's -InvokeSql must throw when the client fails, so a
      half-applied grant set can never look like success.
    #>
    param(
        [Parameter(Mandatory = $true)][string]$Database,
        [Parameter(Mandatory = $true)][string]$AppUser,
        [Parameter(Mandatory = $true)][string]$AppPassword,
        [Parameter(Mandatory = $true)][string]$LegacyTable,
        [Parameter(Mandatory = $true)][scriptblock]$InvokeSql,
        [string[]]$Tables = $null,
        [switch]$DryRun
    )
    if ($null -eq $Tables) {
        $Tables = Get-AppUserTables -InvokeSql $InvokeSql -Database $Database
    }
    $plan = New-AppUserGrantStatements -Database $Database -AppUser $AppUser `
        -AppPassword $AppPassword -LegacyTable $LegacyTable -Tables @($Tables)

    $grantRows = @()
    if (-not $DryRun) {
        $sql = ($plan.Statements -join " ")
        & $InvokeSql $sql | Out-Null
        $grantRows = Get-AppUserGrantRows -InvokeSql $InvokeSql -AppUser $AppUser
    }

    return [pscustomobject]@{
        Tables     = @($Tables)
        Writable   = $plan.Writable
        TableCount = $plan.TableCount
        Statements = $plan.Statements
        Applied    = (-not $DryRun.IsPresent)
        GrantRows  = @($grantRows)
    }
}
