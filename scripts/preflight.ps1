# CP-10 实战前 Preflight：部署、密钥、DB、健康、镜像、磁盘
# 用法: powershell -File D:\projects\AIAS\scripts\preflight.ps1
# 退出码 0=全部通过；1=有失败项（输出 [FAIL]）

$ErrorActionPreference = 'Continue'
$root = Split-Path $PSScriptRoot -Parent
$docker = Join-Path (Split-Path $root -Parent) 'AIAS-docker'
$fails = 0

function Check([string]$name, [bool]$ok, [string]$detail = '') {
    if ($ok) { Write-Host "[PASS] $name $detail" }
    else { Write-Host "[FAIL] $name $detail"; $script:fails++ }
}

# 1. Docker
docker info 2>$null | Out-Null
Check 'docker_engine' ($LASTEXITCODE -eq 0)
Check 'compose_files' ((Test-Path "$docker\docker-compose.yml") -and (Test-Path "$docker\.env"))

# 2. 密钥（非空且非占位）
$envLines = Get-Content "$docker\.env" -Encoding UTF8
function GetEnv([string]$k) {
    $line = $envLines | Where-Object { $_ -match "^$([regex]::Escape($k))=" } | Select-Object -First 1
    if (-not $line) { return '' }
    return ($line -replace "^$([regex]::Escape($k))=", '').Trim().Trim("'")
}
foreach ($k in @('MYSQL_ROOT_PASSWORD', 'MYSQL_PASSWORD', 'REDIS_PASSWORD', 'RABBITMQ_DEFAULT_PASS', 'JWT_SECRET', 'INTERNAL_API_TOKEN', 'AI_CONFIG_ENCRYPT_KEY')) {
    $v = GetEnv $k
    $ok = $v.Length -ge 8 -and $v -notmatch '^ChangeMe_'
    Check "secret_$k" $ok "len=$($v.Length)"
}

# 3. 容器
$expect = @('aias-mysql', 'aias-redis', 'aias-rabbitmq', 'aias-backend', 'aias-ai', 'aias-sandbox', 'aias-engine', 'aias-engine-tools', 'aias-frontend')
foreach ($c in $expect) {
    $st = docker inspect -f '{{if .State.Health}}{{.State.Health.Status}}{{else}}{{.State.Status}}{{end}}' $c 2>$null
    Check "container_$c" ($st -in @('healthy', 'running')) "$st"
}

# 4. HTTP
$backend = curl.exe -s -o NUL -w '%{http_code}' --max-time 10 http://127.0.0.1:18082/actuator/health
Check 'backend_health' ($backend -eq '200') "http=$backend"
$frontend = curl.exe -sk -o NUL -w '%{http_code}' --max-time 10 https://localhost/
Check 'frontend_https' ($frontend -eq '200') "http=$frontend"
$ai = docker exec aias-ai python -c "import urllib.request;print(urllib.request.urlopen('http://127.0.0.1:8100/health',timeout=5).status)" 2>$null
Check 'ai_health' (($ai -join '') -eq '200') "status=$ai"
# P4-1（ADR-007）：任务级沙箱执行者必须能从 ai 内网调通，且 bubblewrap 在镜像里
$sbHealth = docker exec aias-ai python -c "import os,urllib.request;t=os.environ.get('INTERNAL_API_TOKEN','');r=urllib.request.Request('http://sandbox-runner:8101/v1/health',headers={'X-Internal-Token':t});print(urllib.request.urlopen(r,timeout=10).status)" 2>$null
Check 'sandbox_runner_health' (($sbHealth -join '') -eq '200') "status=$sbHealth"
$bwrap = docker exec aias-sandbox bwrap --version 2>$null
Check 'sandbox_bwrap' (($bwrap -join '') -match 'bubblewrap') "$bwrap"
# P4-3：唯一出口必须已生效（iptables 链 + 代理 uid），否则 network=true 会 fail-closed
$sbEgress = docker exec aias-ai python -c "import os,json,urllib.request;t=os.environ.get('INTERNAL_API_TOKEN','');r=urllib.request.Request('http://sandbox-runner:8101/v1/health',headers={'X-Internal-Token':t});d=json.load(urllib.request.urlopen(r,timeout=10));print('ready' if d.get('egress_ready') else 'not-ready')" 2>$null
Check 'sandbox_egress_ready' (($sbEgress -join '') -eq 'ready') "$sbEgress"

# 5. 数据库
$mp = (docker exec aias-mysql printenv MYSQL_ROOT_PASSWORD 2>$null | Select-Object -First 1).Trim()
$dbq = @"
SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='aias';
SELECT DEFAULT_COLLATION_NAME FROM information_schema.SCHEMATA WHERE SCHEMA_NAME='aias';
SELECT COUNT(*) FROM aias.user_account WHERE username='admin' AND status=1 AND deleted=0;
SELECT IFNULL(MAX(CHARACTER_MAXIMUM_LENGTH),0) FROM information_schema.COLUMNS
  WHERE TABLE_SCHEMA='aias' AND TABLE_NAME='user_account' AND COLUMN_NAME='device_code';
SELECT IFNULL(MAX(VERSION),'') FROM aias.flyway_schema_history WHERE SUCCESS=1;
"@
$tmp = Join-Path $env:TEMP 'preflight_db.sql'
[IO.File]::WriteAllText($tmp, $dbq, (New-Object Text.UTF8Encoding($false)))
docker cp $tmp aias-mysql:/tmp/preflight_db.sql 2>$null | Out-Null
$rows = docker exec aias-mysql sh -c 'mysql -uroot -p"$MYSQL_ROOT_PASSWORD" -N < /tmp/preflight_db.sql' 2>$null
$rows = @($rows | Where-Object { $_ -ne '' })
Check 'db_tables_32' (($rows[0] -as [int]) -ge 32) "tables=$($rows[0])"
Check 'db_collation' (($rows[1] -join '') -eq 'utf8mb4_unicode_ci') "collation=$($rows[1])"
Check 'db_admin_active' (($rows[2] -as [int]) -eq 1) "admin=$($rows[2])"

# B7（2026-12-09 复审）：列宽漂移检查。
# 根因：主库曾用“早于 V23 的备份”整库回灌，V23/V30 的历史迁移被 flyway 记为已执行，
# 于是 user_account.device_code 停在上古 VARCHAR(128)：真实长 UA 登录时 500。
# 只在迁移里修一次不够，回灌一次就又漂了，所以 preflight 每次硬验列宽 + 迁移版本。
$devLen = $rows[3] -as [int]
Check 'db_device_code_512' ($devLen -ge 512) "device_code=VARCHAR($devLen) 期望 >=512（漂移=回灌了早于 V23 的备份）"
$flywayMax = ($rows[4] -join '').Trim()
Check 'db_flyway_v30' ($flywayMax -match '^V?3[0-9]$' -or $flywayMax -match '^V?[4-9][0-9]$') "flyway_max=$flywayMax 期望 >=V30"

# 6. 镜像
foreach ($img in @('aias/backend:7.0', 'aias/frontend:7.0', 'aias/ai-platform:7.0', 'aias/sandbox-runner:7.0', 'aias/engine:7.0')) {
    docker image inspect $img 2>$null | Out-Null
    Check "image_$img" ($LASTEXITCODE -eq 0)
}

# 7. 磁盘
$free = [math]::Round((Get-PSDrive D).Free / 1GB, 1)
Check 'disk_free_10g' ($free -ge 10) "free=${free}GB"

Write-Host ''
if ($fails -eq 0) { Write-Host 'PREFLIGHT: ALL GREEN'; exit 0 }
Write-Host "PREFLIGHT: $fails failed"
exit 1
