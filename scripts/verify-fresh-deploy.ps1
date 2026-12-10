# =============================================================
# P0-1 验收：空 volume 部署（临时 MySQL + 真 backend 启动）
#
# 背景：旧链路里 mysql/init.sql 先建 21 张旧表并插 admin，Flyway 只能 baseline 到 V21，
# 随后 V22 报 "Table 'task_event' doesn't exist"，全新部署起不来。
#
# 这个脚本用“真的空库 + 真的 backend 镜像”复现部署路径：
#   1) 起一个空 volume 的 MySQL（同样的 charset/collation 参数，不挂任何 init 脚本）+ 临时 Redis
#   2) 用 aias/backend 镜像连它们启动：Flyway 必须全量建表，AdminAccountInitializer 必须自举 admin
#   3) 断言：task_* 9 张表、flyway_schema_history 完整、V22 索引、admin 可登录、已删 API 返回 404
#   4) 全部通过才 exit 0；结束时清理临时容器与数据卷（-Keep 可保留排查）
#
# 用法：
#   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\verify-fresh-deploy.ps1
#   ... -Image aias/backend:7.0 -Keep
# =============================================================
[CmdletBinding()]
param(
    [string]$Image = "aias/backend:7.0",
    [string]$MysqlImage = "mysql:8.0",
    [string]$RedisImage = "redis:7-alpine",
    [string]$RabbitImage = "rabbitmq:3-management-alpine",
    [string]$Network = "sentinel-net",
    [int]$BackendPort = 18099,
    [string]$AdminPassword = "FreshDeploy!2026",
    [switch]$Keep
)

# docker / mysql 客户端把连接失败写到 stderr，Stop 模式会当致命错误；这里由脚本自己判断成败。
$ErrorActionPreference = "Continue"

$mysqlName = "aias-fresh-mysql"
$redisName = "aias-fresh-redis"
$backendName = "aias-fresh-backend"
$volumeName = "aias_fresh_verify_data"
$rootPassword = "fresh_root_pw_2026"
$dbName = "aias"
$appUser = "sentinel"
$appPassword = "fresh_app_pw_2026"
# 与 compose 等效的最小运行环境（缺 JWT_SECRET 时 backend 直接起不来）
$jwtSecret = "fresh_verify_jwt_secret_min_32bytes_2026"
$internalToken = "fresh_verify_internal_token_2026"
# 32 字节 base64（等价于 openssl rand -base64 32）
$aiConfigKey = "MDEyMzQ1Njc4OWFiY2RlZjAxMjM0NTY3ODlhYmNkZWY="
$rabbitName = "aias-fresh-rabbitmq"
$RabbitImage = "rabbitmq:3-management-alpine"

$script:passed = 0
$script:failed = 0
$script:aborted = $false

function Check([string]$Name, [bool]$Ok, $Detail = $null) {
    $mark = if ($Ok) { "PASS" } else { "FAIL" }
    if ($Ok) { $script:passed++ } else { $script:failed++ }
    $suffix = if ($null -eq $Detail) { "" } else { " -> $Detail" }
    Write-Host "[$mark] $Name$suffix"
}

function Cleanup {
    if ($Keep) { Write-Host "[info] -Keep：保留 $mysqlName / $redisName / $backendName / $volumeName 供排查"; return }
    docker rm -f $backendName 2>$null | Out-Null
    docker rm -f $rabbitName 2>$null | Out-Null
    docker rm -f $redisName 2>$null | Out-Null
    docker rm -f $mysqlName 2>$null | Out-Null
    docker volume rm -f $volumeName 2>$null | Out-Null
}

function Sql([string]$Query) {
    $out = docker exec -e "MYSQL_PWD=$rootPassword" $mysqlName mysql -uroot -N -B -e $Query $dbName 2>&1
    return ($out -join "`n").Trim()
}

Write-Host "=== P0-1 空 volume 部署验收（image=$Image） ==="

# ---------- 0. 前置 ----------
docker image inspect $Image *> $null
if ($LASTEXITCODE -ne 0) { Write-Host "[FAIL] 缺少镜像 $Image，请先 docker compose build backend"; exit 1 }
docker network inspect $Network *> $null
if ($LASTEXITCODE -ne 0) { Write-Host "[FAIL] 缺少网络 $Network（先跑 AIAS-docker/scripts/bootstrap.ps1 建网）"; exit 1 }

docker rm -f $backendName 2>$null | Out-Null
docker rm -f $rabbitName 2>$null | Out-Null
docker rm -f $redisName 2>$null | Out-Null
docker rm -f $mysqlName 2>$null | Out-Null
docker volume rm -f $volumeName 2>$null | Out-Null

try {
    # ---------- 1. 空 volume MySQL（不挂 init 脚本）+ 临时 Redis ----------
    docker volume create $volumeName | Out-Null
    docker run -d --name $mysqlName --network $Network --network-alias $mysqlName `
        -e "MYSQL_ROOT_PASSWORD=$rootPassword" `
        -e "MYSQL_DATABASE=$dbName" `
        -e "MYSQL_USER=$appUser" `
        -e "MYSQL_PASSWORD=$appPassword" `
        -v "${volumeName}:/var/lib/mysql" `
        $MysqlImage `
        --character-set-server=utf8mb4 `
        --collation-server=utf8mb4_unicode_ci | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Host "[FAIL] 临时 MySQL 启动失败"; exit 1 }
    docker run -d --name $redisName --network $Network --network-alias $redisName $RedisImage | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Host "[FAIL] 临时 Redis 启动失败"; exit 1 }
    docker run -d --name $rabbitName --network $Network --network-alias $rabbitName $RabbitImage | Out-Null
    if ($LASTEXITCODE -ne 0) { Write-Host "[FAIL] 临时 RabbitMQ 启动失败"; exit 1 }

    $ready = $false
    for ($i = 1; $i -le 60; $i++) {
        docker exec -e "MYSQL_PWD=$rootPassword" $mysqlName mysql -uroot -N -e "SELECT 1" *> $null
        if ($LASTEXITCODE -eq 0) { $ready = $true; break }
        Start-Sleep -Seconds 2
    }
    Check "临时 MySQL（空 volume）就绪" $ready
    if (-not $ready) { $script:aborted = $true }

    $rabbitReady = $false
    for ($i = 1; $i -le 60; $i++) {
        docker exec $rabbitName rabbitmq-diagnostics -q ping *> $null
        if ($LASTEXITCODE -eq 0) { $rabbitReady = $true; break }
        Start-Sleep -Seconds 2
    }
    # 2026-12-11（B1 批次实测）：`rabbitmq-diagnostics ping` 通了不代表 rabbitmqadmin 可用
    # （management 插件还要几秒），原来这里 declare 的 stdout/stderr 全被丢进 $null，
    # 于是队列没建成也看不出来，backend 的 passive declare 直接 404 把上下文打挂：
    #   NOT_FOUND - no queue 'scan_result_queue' in vhost '/'
    # 机器有空闲时只是"运气好赢了竞态"；跑 GLOBAL 时并发高就复现。
    # 修法：把"声明队列 + 回读确认"并进同一个就绪判定（仍是一条 Check，不改变 16 项计数）。
    $queues = @("scan_task_queue", "scan_result_queue")
    $queuesReady = $rabbitReady
    if ($rabbitReady) {
        foreach ($q in $queues) {
            $declared = $false
            for ($i = 1; $i -le 30; $i++) {
                docker exec $rabbitName rabbitmqadmin -u guest -p guest declare queue name=$q durable=true *> $null
                $listed = (docker exec $rabbitName rabbitmqadmin -u guest -p guest list queues name 2>$null | Out-String)
                if ($listed -match [regex]::Escape($q)) { $declared = $true; break }
                Start-Sleep -Seconds 2
            }
            if (-not $declared) {
                Write-Host "[FAIL] 临时 RabbitMQ 队列声明失败：$q（backend 的 passive declare 会 404）"
                $queuesReady = $false
            }
        }
    }
    Check "临时 RabbitMQ 就绪（含 scan_task_queue / scan_result_queue 声明）" $queuesReady
    if (-not $queuesReady) { $script:aborted = $true }

    if (-not $script:aborted) {
        $before = Sql "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='$dbName';"
        Check "初始库是空的（Flyway 之前 0 张表）" ($before -eq "0") "tables=$before"
    }

    # 队列声明已在上面「临时 RabbitMQ 就绪」那一步做完（带回读确认），
    # 这里不再重复声明 —— 重复声明会把"声明失败"藏进 $null，正是 B1 批次踩过的坑。

    # ---------- 2. backend 启动（Flyway + admin 自举） ----------
    if (-not $script:aborted) {
        docker run -d --name $backendName --network $Network `
            -p "127.0.0.1:${BackendPort}:8080" `
            -e "TZ=Asia/Shanghai" `
            -e "SPRING_DATASOURCE_URL=jdbc:mysql://${mysqlName}:3306/${dbName}?useUnicode=true&characterEncoding=UTF-8&serverTimezone=Asia/Shanghai&useSSL=false&allowPublicKeyRetrieval=true" `
            -e "SPRING_DATASOURCE_USERNAME=$appUser" `
            -e "SPRING_DATASOURCE_PASSWORD=$appPassword" `
            -e "SPRING_DATA_REDIS_HOST=$redisName" `
            -e "SPRING_DATA_REDIS_PORT=6379" `
            -e "RABBITMQ_HOST=$rabbitName" `
            -e "RABBITMQ_PORT=5672" `
            -e "RABBITMQ_USER=guest" `
            -e "RABBITMQ_PASSWORD=guest" `
            -e "JWT_SECRET=$jwtSecret" `
            -e "INTERNAL_API_TOKEN=$internalToken" `
            -e "AI_CONFIG_ENCRYPT_KEY=$aiConfigKey" `
            -e "ADMIN_PASSWORD=$AdminPassword" `
            -e "JAVA_OPTS=-Xms128m -Xmx512m -XX:MaxMetaspaceSize=192m" `
            $Image | Out-Null
        if ($LASTEXITCODE -ne 0) { Write-Host "[FAIL] 临时 backend 启动失败"; $script:aborted = $true }
    }

    if (-not $script:aborted) {
        $healthy = $false
        for ($i = 1; $i -le 120; $i++) {
            $code = curl.exe -s -o NUL -w "%{http_code}" --max-time 3 "http://127.0.0.1:$BackendPort/actuator/health" 2>$null
            if ($code -eq "200") { $healthy = $true; break }
            Start-Sleep -Seconds 3
        }
        Check "backend 空库启动并 healthy（Flyway migrate 成功）" $healthy "port=$BackendPort"
        if (-not $healthy) {
            docker logs $backendName --tail 40
            $script:aborted = $true
        }
    }

    # ---------- 3. schema 断言 ----------
    if (-not $script:aborted) {
        $required = @("task", "task_event", "task_transition", "task_scope", "task_report",
            "task_tree", "task_attempt", "task_evidence", "task_finding")
        $missing = @()
        foreach ($t in $required) {
            $n = Sql "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='$dbName' AND table_name='$t';"
            if ($n -ne "1") { $missing += $t }
        }
        Check "task_* 9 张表齐全（V18~V23 全部执行）" ($missing.Count -eq 0) ($missing -join ",")

        $flyway = Sql "SELECT COUNT(*) FROM flyway_schema_history WHERE success=1;"
        Check "flyway_schema_history 有成功记录" ([int]$flyway -ge 7) "applied=$flyway"

        $taskStateIdx = Sql "SELECT COUNT(DISTINCT index_name) FROM information_schema.statistics WHERE table_schema='$dbName' AND table_name='task' AND index_name='idx_task_state_updated';"
        Check "V22 复合索引 idx_task_state_updated 存在（旧缺陷的报错点）" ($taskStateIdx -eq "1")

        # ---------- 4. admin 自举 ----------
        $admin = Sql "SELECT COUNT(*) FROM user_account WHERE username='admin' AND status=1 AND deleted=0 AND must_change_password=1;"
        Check "admin 由 AdminAccountInitializer 自举（must_change_password=1）" ($admin -eq "1") "rows=$admin"
        $role = Sql "SELECT COUNT(*) FROM user_role ur JOIN user_account u ON u.id=ur.user_id WHERE u.username='admin' AND ur.role_id=1;"
        Check "admin 绑定 ADMIN 角色（user_role.role_id=1）" ($role -eq "1")

        # ---------- 5. 真登录 -> 首登强制改密 -> 404 契约 ----------
        $base = "http://127.0.0.1:$BackendPort"
        $newPassword = "FreshDeploy!2026b"

        function Get-CaptchaCode([string]$BaseUrl) {
            $cap = curl.exe -s --max-time 10 "$BaseUrl/api/captcha" | ConvertFrom-Json
            $code = ((docker exec $redisName redis-cli --no-auth-warning GET "captcha:$($cap.captchaId)" 2>$null) -join "").Trim()
            return @{ id = $cap.captchaId; code = $code }
        }

        function Invoke-Login([string]$BaseUrl, [string]$Password) {
            $cap = Get-CaptchaCode $BaseUrl
            $bodyPath = Join-Path $env:TEMP "aias_fresh_login.json"
            $payload = @{ username = "admin"; password = $Password; captchaId = $cap.id; captchaCode = $cap.code } | ConvertTo-Json -Compress
            [System.IO.File]::WriteAllText($bodyPath, $payload, (New-Object System.Text.UTF8Encoding($false)))
            return (curl.exe -s --max-time 20 -H "Content-Type: application/json" -d "@$bodyPath" "$BaseUrl/api/auth/login" | ConvertFrom-Json)
        }

        $login = Invoke-Login $base $AdminPassword
        Check "新装 admin 可登录（ADMIN_PASSWORD 生效）" ($login.code -eq 200) "code=$($login.code) msg=$($login.message)"
        $token = $login.data.accessToken

        if ($token) {
            # 首登强制改密：must_change_password=1 时业务接口一律 403（服务端硬拦截）
            $blocked = curl.exe -s -o NUL -w "%{http_code}" --max-time 10 -H "Authorization: Bearer $token" "$base/api/v1/tasks?page=1&size=1"
            Check "首登未改密时业务接口被拦（403，符合契约）" ($blocked -eq "403") "http=$blocked"

            $pwdPath = Join-Path $env:TEMP "aias_fresh_pwd.json"
            [System.IO.File]::WriteAllText($pwdPath, (@{ oldPassword = $AdminPassword; newPassword = $newPassword } | ConvertTo-Json -Compress), (New-Object System.Text.UTF8Encoding($false)))
            $changed = curl.exe -s --max-time 20 -X PUT -H "Content-Type: application/json" -H "Authorization: Bearer $token" -d "@$pwdPath" "$base/api/user/password" | ConvertFrom-Json
            Check "PUT /api/user/password 改密成功" ($changed.code -eq 200) "code=$($changed.code)"

            $relogin = Invoke-Login $base $newPassword
            Check "改密后可用新密码登录" ($relogin.code -eq 200) "code=$($relogin.code)"
            $token2 = $relogin.data.accessToken

            if ($token2) {
                $probe = curl.exe -s -o NUL -w "%{http_code}" --max-time 10 -H "Authorization: Bearer $token2" "$base/api/ai/orchestrator/start"
                Check "已删 API 返回 HTTP 404（P0-2）" ($probe -eq "404") "http=$probe"
                $probe2 = curl.exe -s -o NUL -w "%{http_code}" --max-time 10 -H "Authorization: Bearer $token2" "$base/api/v1/agent/users/1/pentest/start"
                Check "已删 agent API 返回 HTTP 404（P0-2）" ($probe2 -eq "404") "http=$probe2"
                $live = curl.exe -s -o NUL -w "%{http_code}" --max-time 10 -H "Authorization: Bearer $token2" "$base/api/v1/tasks?page=1&size=1"
                Check "任务 API 在新装库可用（200）" ($live -eq "200") "http=$live"
            } else {
                Check "已删 API 返回 HTTP 404（P0-2）" $false "改密后未拿到 token"
            }
        } else {
            Check "已删 API 返回 HTTP 404（P0-2）" $false "无 token，跳过"
        }

    }
} finally {
    if ($script:failed -eq 0) { Cleanup }
    else { Write-Host "[info] 有失败项，保留现场（$mysqlName / $redisName / $backendName）" }
}

Write-Host ""
Write-Host "=== P0-1 结果：$script:passed passed / $script:failed failed ==="
if ($script:failed -ne 0) { exit 1 }
exit 0
