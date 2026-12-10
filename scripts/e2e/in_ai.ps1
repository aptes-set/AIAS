# Run a command inside the AI container, honouring AIAS_AI_CONTAINER.
# ASCII only (BOM/quoting pitfalls, see check_main_db_clean.ps1).
#
# 2026-12-10 (L6 ⑨): matrix items used to hardcode `docker exec ... aias-ai`.
# With this wrapper the same item can run against another stack (aias-ai-2) by
# exporting AIAS_AI_CONTAINER, without editing the matrix.
#
# Usage:
#   powershell -File scripts/e2e/in_ai.ps1 -Command "python scripts/e2e/verify_mcp.py"
#   powershell -File scripts/e2e/in_ai.ps1 -Command "python scripts/e2e/verify_pivot.py" -Env "ALLOW_INTERNAL_TARGETS=1"
[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)][string]$Command,
    [string]$Env = ""
)
$ErrorActionPreference = "Continue"

$container = if ($env:AIAS_AI_CONTAINER) { $env:AIAS_AI_CONTAINER } else { "aias-ai" }
$envArgs = @("-e", "PYTHONPATH=/app", "-e", "PYTHONIOENCODING=utf-8")
if ($Env) {
    foreach ($pair in ($Env -split ",")) {
        $trimmed = $pair.Trim()
        if ($trimmed) { $envArgs += @("-e", $trimmed) }
    }
}

Write-Output "ai container=$container command=$Command"
& docker exec -w /app @envArgs $container sh -c $Command
exit $LASTEXITCODE
