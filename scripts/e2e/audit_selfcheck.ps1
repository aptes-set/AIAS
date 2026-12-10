# G-07 wrapper: run the in-container code self-check against a configurable AI container.
# ASCII only on purpose (see the BOM/quoting notes in the other gate scripts).
#
# 2026-12-10 (L6 ⑨): the matrix used to hardcode `docker exec ... aias-ai`, which made
# G-07 unusable on the B1 stack (container aias-ai-2). The container name is read from
# AIAS_AI_CONTAINER now; the default keeps the primary stack behaviour unchanged.
$ErrorActionPreference = "Continue"

$container = if ($env:AIAS_AI_CONTAINER) { $env:AIAS_AI_CONTAINER } else { "aias-ai" }

Write-Output "audit container=$container"
& docker exec -w /app -e PYTHONPATH=/app $container python scripts/e2e/audit_code_selfcheck.py
exit $LASTEXITCODE
