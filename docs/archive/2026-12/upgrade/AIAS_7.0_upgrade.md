# AIAS 7.0 升级文档（历史）

> 适用范围：Sentinel-X 5.0 / 6.0 → **AIAS 7.0**。
> 本文是历史升级记录；当前升级方案见 [../00-UPGRADE-PLAN.md](../00-UPGRADE-PLAN.md)。
> 本文件覆盖：品牌、Docker 命名空间、数据库、配置兼容、P1–P7 变更、回滚。
> **Java package / Maven artifact / 表名本版不动**，降低升级风险。
> 历史命令中的 `sentinel-*` / `sentinel_x` 是旧栈；当前部署以 `AIAS-docker/README.md` 与 `docker-compose.yml` 为准。

## 1. 版本定位

| 项 | 旧 | 新 |
|---|---|---|
| 产品名 | Sentinel-X | **AIAS** |
| 版本 | 5.0 / 6.0 | **7.0** |
| Docker project | `sentinel-x` | `aias` |
| 容器 | `sentinel-*` | `aias-*` |
| 镜像 | `sentinel-x/*:4.0` | `aias/*:7.0` |
| MySQL DB | `sentinel_x` | `aias` |
| UI 品牌 | Sentinel-X v6.0 | AIAS v7.0 |
| Java package | `com.sentinel.sentinel_x` | **不变** |

## 2. 升级前备份

```powershell
cd D:\projects\AIAS-docker

# 1) 备份数据库
docker exec sentinel-mysql sh -c 'mysqldump -uroot -p"$MYSQL_ROOT_PASSWORD" \
  --single-transaction --routines --triggers --no-tablespaces sentinel_x' \
  > ..\AIAS\artifacts\backups\aias-pre-migration.sql

# 2) 备份 compose / env
Copy-Item docker-compose.yml docker-compose.yml.aias-backup
Copy-Item .env .env.aias-backup

# 3) 备份镜像标签（旧镜像仍在）
docker tag sentinel-x/backend:4.0 sentinel-x/backend:rollback
docker tag sentinel-x/ai-platform:4.0 sentinel-x/ai-platform:rollback
docker tag sentinel-x/frontend:4.0 sentinel-x/frontend:rollback
```

## 3. 数据迁移

本版**不直接 RENAME DATABASE**，采用新库 + dump/restore。

```powershell
# 1) 复制旧卷到 AIAS 卷（先停旧栈）
docker compose -p sentinel-x -f docker-compose.yml -f docker-compose.engine-tools.yml down

docker volume create aias_mysql_data
docker run --rm -v sentinel-x_mysql_data:/from:ro -v aias_mysql_data:/to \
  debian:bookworm-slim sh -c "cp -a /from/. /to/"

# redis/rabbitmq/qdrant/pylibs/task_workspaces 同理复制

# 2) 起新 MySQL
docker compose -p aias -f docker-compose.yml up -d mysql

# 3) 建库并授权
docker exec aias-mysql mysql -uroot -p'<root密码>' -e "
CREATE DATABASE IF NOT EXISTS aias DEFAULT CHARACTER SET utf8mb4 COLLATE utf8mb4_unicode_ci;
GRANT ALL PRIVILEGES ON aias.* TO 'sentinel'@'%';
FLUSH PRIVILEGES;"

# 4) 导入
docker cp ..\AIAS\artifacts\backups\aias-pre-migration.sql aias-mysql:/tmp/
docker exec aias-mysql sh -c "mysql --binary-mode -uroot -p'<root密码>' aias < /tmp/aias-pre-migration.sql"
```

验证：`SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='aias';` 应为 38。

## 4. 启动 AIAS

```powershell
docker compose -p aias -f docker-compose.yml -f docker-compose.engine-tools.yml up -d
docker ps --format "{{.Names}} {{.Status}}"
```

预期容器：`aias-mysql/redis/rabbitmq/qdrant/backend/engine/engine-tools/ai/sandbox/frontend`。

## 5. 配置兼容

- `.env` 只需改 `MYSQL_DATABASE=aias`；用户/密码可保持不变。
- 旧环境变量仍可用；后续新增 `AIAS_*` 别名。
- 网络仍为 `sentinel-net` / `sx-sandbox-net` / `sx-egress-net`，避免破坏 P5 lab。
- ~~`init.sql` 已改为创建 `aias`；仅对全新 volume 生效。~~ **2026-12-08 起 `init.sql` 已删除**：
  库结构与 admin 账号由 backend 接管（Flyway V1..V23 + AdminAccountInitializer），
  见 [../P0-DEPLOY-CONTRACT-2026-12-08.md](../P0-DEPLOY-CONTRACT-2026-12-08.md)。
- `engine-tools` 已并入基础 `docker-compose.yml`，`-f docker-compose.engine-tools.yml` 仍可用（空壳 overlay）。
- 旧卷 `sentinel-x_*` 保留，可用于回滚。

## 6. P1–P7 变更

| 项 | 7.0 变更 |
|---|---|
| P1 | 审批真正落库、once/task、自动续跑、只读 method 拦截、预算按 task 计数、kaptcha 移除 |
| P2/P3 | B09b 修复；无题解护栏不再误伤 NVD JSON |
| P4 | 沙箱/egress/只读策略保持 |
| P5 | 16/16 域 ≥5 条 lab；工具 81 |
| P6 | B10 12/12、B09 20/20 |
| P7 | CTFWorkflow + CLI + `POST /api/v1/ctf/run`；solve 超时/附件上限/结果契约 |
| 安全 | Spring Boot 4.1.2 / Spring Framework 7.0.9、Tomcat 11、Jackson 3 Web + Jackson 2 业务兼容、Log4j 2.26.1；libbrotli1 补丁 |

## 7. 升级后验收

```powershell
# 页面
curl.exe -k -sS https://127.0.0.1/ | Select-String "AIAS 7.0"

# 后端
curl.exe -sS http://127.0.0.1:8080/actuator/health

# 数据库
docker exec aias-mysql mysql -uroot -p'<root密码>' -N -e \
  "SELECT COUNT(*) FROM information_schema.tables WHERE table_schema='aias';"

# 前端
cd ..\AIAS\frontend; npm test; npm run build

# 预检
cd ..; powershell -File scripts\preflight.ps1
```

## 8. 回滚

```powershell
docker compose -p aias -f docker-compose.yml -f docker-compose.engine-tools.yml down
docker compose -p sentinel-x -f docker-compose.yml.aias-backup \
  -f docker-compose.engine-tools.yml up -d
```

旧卷 `sentinel-x_*` 未删除，旧镜像保留 `sentinel-x/*:rollback`。

## 9. 已知边界

- Spring Boot 4.1.2 / Spring Framework 7.0.9 已完成；trivy jar 复扫仅剩 OGNL 3.4.4 误报（jar 内实际为 3.4.13）。
- trivy Java DB 已下载；Spring 7 迁移后复扫。
- P7 自主 solver 复用云端 LLM，不下载本地模型。
- `frontend` 源码镜像将改用离线 Linux `node_modules`。
