# =============================================================
# Sentinel-X V3.0 one-click deployment script (Windows PowerShell)
#
# What it does: check environment -> generate .env with strong random
# secrets -> prepare TLS cert -> docker compose up -d --build ->
# wait until all services are healthy -> print access info.
#
# Usage: powershell -ExecutionPolicy Bypass -File deploy.ps1
# =============================================================
$ErrorActionPreference = "Stop"
Set-Location -LiteralPath $PSScriptRoot

function Write-Info($msg)  { Write-Host "[deploy] $msg" -ForegroundColor Green }
function Write-Warn2($msg) { Write-Host "[deploy] $msg" -ForegroundColor Yellow }
function Die($msg)         { Write-Host "[deploy][ERROR] $msg" -ForegroundColor Red; exit 1 }

# ---------------- 1. environment checks ----------------
if (-not (Get-Command docker -ErrorAction SilentlyContinue)) {
    Die "Docker not found. Install it first: https://docs.docker.com/engine/install/"
}
# PS 5.1 note: with $ErrorActionPreference=Stop, native stderr redirection throws;
# probe with Continue and check $LASTEXITCODE instead.
$prevEap = $ErrorActionPreference
$ErrorActionPreference = "Continue"
docker compose version *> $null
$hasComposeV2 = ($LASTEXITCODE -eq 0)
$ErrorActionPreference = $prevEap
if ($hasComposeV2) {
    $script:COMPOSE = "docker compose"
} elseif (Get-Command docker-compose -ErrorAction SilentlyContinue) {
    Write-Warn2 "Legacy docker-compose detected; upgrading to Compose v2 is recommended."
    $script:COMPOSE = "docker-compose"
} else {
    Die "Docker Compose not found. Install Compose v2: https://docs.docker.com/compose/install/"
}
Write-Info "Docker environment OK"

# ---------------- 2. generate / repair .env ----------------
function New-RandomBase64([int]$ByteCount) {
    $buf = New-Object byte[] $ByteCount
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($buf) } finally { $rng.Dispose() }
    [Convert]::ToBase64String($buf)
}

function Set-EnvVar([string]$Key, [string]$Value) {
    $lines = [System.Collections.Generic.List[string]](Get-Content -LiteralPath ".env")
    $found = $false
    for ($i = 0; $i -lt $lines.Count; $i++) {
        if ($lines[$i] -match "^$([regex]::Escape($Key))=") {
            $lines[$i] = "$Key=$Value"; $found = $true
        }
    }
    if (-not $found) { $lines.Add("$Key=$Value") }
    Set-Content -LiteralPath ".env" -Value $lines -Encoding ascii
}

if (-not (Test-Path ".env")) {
    Copy-Item ".env.example" ".env"
    Write-Info ".env created from .env.example"
} else {
    Write-Info "Existing .env detected"
}

# Only replace values that are still ChangeMe_ placeholders; manual values are kept.
$filled = $false
foreach ($key in @("MYSQL_ROOT_PASSWORD", "MYSQL_PASSWORD", "REDIS_PASSWORD", "RABBITMQ_DEFAULT_PASS")) {
    if (Select-String -Path ".env" -Pattern "^$key=ChangeMe_" -Quiet) {
        Set-EnvVar $key (New-RandomBase64 32); $filled = $true
    }
}
if (Select-String -Path ".env" -Pattern "^JWT_SECRET=ChangeMe_" -Quiet) {
    Set-EnvVar "JWT_SECRET" (New-RandomBase64 64); $filled = $true   # JWT requires >= 32 bytes
}
if ($filled) {
    Write-Info "Strong random passwords / JWT secret written into .env (keep it out of Git!)"
} else {
    Write-Info "No ChangeMe_ placeholders left; keeping current .env"
}

# Initial admin password: ADMIN_PASSWORD (random) is ALWAYS written to .env;
# ADMIN_PASSWORD_HASH is best-effort (local python+bcrypt, then the official
# python image). mysql-init/90-admin-user.sh prefers the hash; when only the
# plain password exists it writes a placeholder that the backend re-hashes
# on startup (AdminPasswordInitializer) - no fixed weak password exists.
if (-not (Select-String -Path ".env" -Pattern "^ADMIN_PASSWORD=.+$" -Quiet)) {
    Write-Info "Generating random initial admin password..."
    Set-EnvVar "ADMIN_PASSWORD" (New-RandomBase64 18)
}
if (-not (Select-String -Path ".env" -Pattern "^ADMIN_PASSWORD_HASH=" -Quiet)) {
    $adminPass = (Select-String -Path ".env" -Pattern "^ADMIN_PASSWORD=(.+)$" | Select-Object -First 1).Matches[0].Groups[1].Value
    $adminHash = $null
    $havePy = $false
    if (Get-Command python -ErrorAction SilentlyContinue) {
        python -c "import bcrypt" 2>$null
        $havePy = ($LASTEXITCODE -eq 0)
    }
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    if ($havePy) {
        $adminHash = python -c "import bcrypt,sys; print(bcrypt.hashpw(sys.argv[1].encode(), bcrypt.gensalt(10)).decode())" $adminPass
        if ($LASTEXITCODE -ne 0) { $adminHash = $null }
    } else {
        # Fall back to the official python image (requires network); deploy needs Docker anyway.
        $adminHash = docker run --rm python:3.11-slim sh -c "pip install --quiet bcrypt && python -c 'import bcrypt,sys; print(bcrypt.hashpw(sys.argv[1].encode(), bcrypt.gensalt(10)).decode())'" $adminPass | Select-Object -Last 1
        if ($LASTEXITCODE -ne 0) { $adminHash = $null }
    }
    $ErrorActionPreference = $prevEap
    if ($adminHash) {
        Set-EnvVar "ADMIN_PASSWORD_HASH" $adminHash.Trim()
        Write-Info "Admin initial password written into .env (ADMIN_PASSWORD); a change is forced at first login."
    } else {
        Write-Warn2 "BCrypt hash generation failed; placeholder-password mode will be used (MySQL writes a placeholder, backend re-hashes it on startup). No fixed weak password exists."
    }
    Remove-Variable adminPass, adminHash -ErrorAction SilentlyContinue
}

# ---------------- 3. prepare TLS certificate ----------------
New-Item -ItemType Directory -Force -Path "certs" | Out-Null
if (-not ((Test-Path "certs\fullchain.pem") -and (Test-Path "certs\privkey.pem"))) {
    if (Get-Command openssl -ErrorAction SilentlyContinue) {
        Write-Info "No TLS certificate found; generating a self-signed cert (testing only, replace with a CA cert in production)..."
        $prevEap = $ErrorActionPreference
        $ErrorActionPreference = "Continue"
        openssl req -x509 -nodes -newkey rsa:2048 -days 365 `
            -keyout "certs\privkey.pem" -out "certs\fullchain.pem" `
            -subj "/CN=sentinel-x.local" `
            -addext "subjectAltName=DNS:localhost,DNS:sentinel-x.local,IP:127.0.0.1" 2>$null
        $opensslExit = $LASTEXITCODE
        $ErrorActionPreference = $prevEap
        if ($opensslExit -eq 0) { Write-Info "Self-signed certificate written to certs/" }
        else { Write-Warn2 "Self-signed cert generation failed; the frontend container will generate one on startup." }
    } else {
        Write-Warn2 "openssl not available; skipping. The frontend container will auto-generate a self-signed cert on startup."
    }
} else {
    Write-Info "Existing TLS certificate found in certs/"
}

# ---------------- 4. build & start ----------------
Write-Info "Building and starting all services (first build may take 5-15 minutes)..."
if ($script:COMPOSE -eq "docker compose") { docker compose up -d --build }
else { docker-compose up -d --build }

# ---------------- 5. wait for services ----------------
function Wait-Service([string]$Name, [string]$Mode = "health") {
    Write-Info "Waiting for $Name ..."
    $prevEap = $ErrorActionPreference
    $ErrorActionPreference = "Continue"
    try {
        for ($i = 1; $i -le 120; $i++) {
            $status = $null
            if ($Mode -eq "health") {
                $status = docker inspect --format '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' $Name 2>$null
            } else {
                $status = docker inspect --format '{{.State.Status}}' $Name 2>$null
            }
            if (-not $status -or $LASTEXITCODE -ne 0) { $status = "missing" }
            if ($status -eq "healthy" -or $status -eq "running") {
                Write-Info "$Name is ready ($status)"; return
            }
            Start-Sleep -Seconds 5
        }
        Die "$Name did not become ready in time. Check logs: $script:COMPOSE logs $Name"
    } finally {
        $ErrorActionPreference = $prevEap
    }
}

Wait-Service "sentinel-mysql"    "health"
Wait-Service "sentinel-redis"    "health"
Wait-Service "sentinel-rabbitmq" "health"
Wait-Service "sentinel-backend"  "health"
Wait-Service "sentinel-engine"   "running"
Wait-Service "sentinel-frontend" "running"

# ---------------- 6. deployment summary ----------------
$adminMatch = Select-String -Path ".env" -Pattern "^ADMIN_PASSWORD=(.+)$" | Select-Object -First 1
$adminInitPass = if ($adminMatch) { $adminMatch.Matches[0].Groups[1].Value } else { "" }
Write-Host ""
Write-Host "============================================================" -ForegroundColor Cyan
Write-Host "  Sentinel-X V3.0 deployment finished"                       -ForegroundColor Cyan
Write-Host "  URL          : https://localhost  (self-signed cert; accept the browser warning)"
Write-Host "  Admin account: admin"
Write-Host "  Initial pwd  : $adminInitPass"
Write-Host "                 (first login only; changing it is forced by the system)"Write-Host "  Metrics      : http://127.0.0.1:8080/actuator/prometheus  (for Prometheus)"
Write-Host ""
Write-Host "  Notes:"
Write-Host "  - .env contains auto-generated DB/Redis/MQ passwords and JWT secret; never commit it to Git"
Write-Host "  - For production, replace the self-signed cert in certs/ with a CA-issued one, then:"
Write-Host "      $script:COMPOSE restart frontend"
Write-Host "============================================================" -ForegroundColor Cyan
