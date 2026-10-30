# 一条命令部署 Sentinel-X 6.0

> 目标：让不会 Docker 的人也能在 Windows / Linux / macOS 上把 8 容器跑起来；
> 让内网/断网环境也能在不拉镜像、不装依赖的情况下更新版本。

---

## 1. 三种方式，按场景选

| 场景 | 命令 | 说明 |
|---|---|---|
| **推荐：首次部署（有网）** | `.\quickstart.ps1`（Windows）<br>`./quickstart.sh`（Linux/macOS/WSL） | 自动生成 `.env`、构建、启动、健康检查、打印账号密码 |
| 已生成 `.env`，只想起服务 | `docker compose up -d` | compose 已补零配置默认值，空 env 也能解析 |
| 断网/内网，仅更新代码 | `powershell -File scripts\build-offline-images.ps1 -Restart` | 复用现有运行时镜像，只替换 jar/dist/app，不联网 |

> “一条 docker 语句”的极限是 `docker compose up -d`；但首次部署仍建议用 quickstart，
> 因为它会生成随机密钥并告诉你管理员密码。裸 compose 会使用开发默认值（见 §5）。

---

## 2. 前置条件

| 项 | 要求 |
|---|---|
| Docker | Docker Desktop（Windows/macOS）或 Docker Engine + Compose v2（Linux） |
| 磁盘 | ≥ 20 GB（engine 镜像 + trivy cache 约 6 GB） |
| 内存 | 建议 ≥ 8 GB（8 容器 + Chromium + MySQL） |
| 端口 | 80、443 未被占用 |
| 网络 | 首次构建需要拉基础镜像/npm/maven/pip；纯离线见 §4 |
| 源码 | 默认同级 `../sentinel`；也支持 `../projects/sentinel` |

目录约定：

```
D:\projects\
  sentinel\            # 源码仓（backend/frontend/ai-platform/engine）
  sentinel-docker\     # 部署仓（compose/nginx/mysql/quickstart）
```

`SOURCE_DIR` 必须指向**源码仓根目录**（含 backend/frontend/...），不是它的父目录。
quickstart 会自动探测；也可在 `.env` 里显式写。

---

## 3. 首次部署（推荐）

### Windows

```powershell
cd D:\projects\sentinel-docker
.\quickstart.ps1
```

### Linux / macOS / WSL

```bash
cd sentinel-docker
chmod +x quickstart.sh
./quickstart.sh
```

脚本会：

1. 检查 docker / compose；
2. 没有 `.env` 时生成随机密钥：
   - MySQL root/app、Redis、RabbitMQ、JWT(≥32B)、AES key、内部 token；
   - 随机管理员密码 `Sentinel@xxxxxxxx`；
   - `SOURCE_DIR` 自动探测；
3. `docker compose build`（首次 10–30 分钟）；
4. `docker compose up -d`；
5. 轮询 `sentinel-backend` healthy（最多 4 分钟）；
6. 打印：

```
https://localhost
admin / Sentinel@xxxxxxxx
```

首次登录会强制改密（`must_change_password=1`）。

### 常用参数

```powershell
.\quickstart.ps1 -NoBuild     # 不构建，直接用现有镜像
.\quickstart.ps1 -Down        # 停止，保留数据卷
.\quickstart.ps1 -Reset       # 停止并删除数据卷（会二次确认）
```

---

## 4. 断网/内网更新（离线增量）

前提：机器上已有 `sentinel-x/backend:4.0`、`sentinel-x/frontend:4.0`、
`sentinel-x/ai-platform:4.0` 运行时镜像（首次部署时构建过即可）。

```powershell
# 1) 后端打 jar（需要本地 Maven 仓库；-o 可离线）
cd D:\projects\sentinel\backend
mvn -o -DskipTests package

# 2) 前端构建（node_modules 已存在，无需联网）
cd D:\projects\sentinel\frontend
npx vite build

# 3) 构建增量镜像并重启
cd D:\projects\sentinel
powershell -ExecutionPolicy Bypass -File scripts\build-offline-images.ps1 -Restart
```

脚本做的事：

- backend：`FROM sentinel-x/backend:4.0` + `COPY app.jar`（不跑 apt/maven）；
- frontend：`FROM sentinel-x/frontend:4.0` + `COPY dist`（不跑 npm）；
- ai：`FROM sentinel-x/ai-platform:4.0` + `COPY app`（不跑 pip/Playwright）；
- 只重启 backend/frontend/ai，不动 MySQL/Redis/MQ/Qdrant。

> 为什么需要它：原 Dockerfile 是多阶段构建，容器内 `mvn/npm/pip` 必须联网。
> 2026-10-30 实测断网时 `docker compose build backend` 在
> `mvn -B -DskipTests package` 处失败（依赖无法解析）。离线增量镜像绕开这一步。

---

## 5. 零配置默认值与安全边界

`docker-compose.yml` 给所有必填变量补了 `:-default`，因此**空 `.env` 也能 `config` 通过**。
默认值是**开发/演示用**，不是生产密钥：

| 变量 | 默认值 |
|---|---|
| `MYSQL_ROOT_PASSWORD` | `SentinelDev_Root_ChangeMe_2026` |
| `MYSQL_PASSWORD` | `SentinelDev_App_ChangeMe_2026` |
| `REDIS_PASSWORD` | `SentinelDev_Redis_ChangeMe_2026` |
| `RABBITMQ_DEFAULT_PASS` | `SentinelDev_MQ_ChangeMe_2026` |
| `JWT_SECRET` | `SentinelDev_Jwt_ChangeMe_32bytes_minimum_2026` |
| `INTERNAL_API_TOKEN` | `SentinelDev_Internal_ChangeMe_2026` |

**生产必须用 quickstart/deploy 生成随机 `.env`**，或手动替换上述值。
`InsecureConfigWarner` 会在启动时对弱 DB 口令/过短 JWT 告警；设置
`security.enforce-strict-config=true` 可直接拒绝启动。

安全默认（6.0 第二轮）：

| 变量 | 默认 | 说明 |
|---|---|---|
| `SANDBOX_STRICT` | `1` | 无 netns 时拒绝执行 `execute_code` |
| `SANDBOX_ALLOW_UNISOLATED` | `0` | 仅单租户授权靶场显式设 1 |
| `CRAWLER_ALLOW_INTERNAL` | `false` | 后端爬虫是否允许内网目标 |

> 当前 Docker Desktop 容器拿不到 `unshare -n`，因此默认 `execute_code` 会拒绝执行。
> 这是有意的 fail-closed；需要该能力时，在**完全可信的单租户靶场**里显式
> `SANDBOX_ALLOW_UNISOLATED=1` 并承担风险，多租户环境不要打开。

---

## 6. 端口与服务

| 服务 | 端口 | 暴露 |
|---|---|---|
| frontend (nginx) | 80 / 443 | 宿主，自签证书 |
| backend | 127.0.0.1:8080 | 仅本机（actuator/调试） |
| MySQL / Redis / RabbitMQ / Qdrant | 内部 | 不映射 |
| engine / engine-tools / ai | 内部 | 不映射 |

访问：`https://localhost`（自签证书需在浏览器点“继续访问”）。
API 经 nginx：`https://localhost/api/...`。
健康：`https://localhost/api/actuator/health`。

---

## 7. 验证部署

```powershell
docker compose ps
docker inspect -f '{{.State.Health.Status}}' sentinel-backend
curl.exe -k https://localhost/api/actuator/health
```

期望：8 个容器 Up/healthy；health 返回 `{"status":"UP"}`。

首次登录后建议：

1. 修改 admin 密码；
2. 到「AI 设置」填自己的 DeepSeek/OpenAI Key（BYOK，服务端加密存储）；
3. 到「资产」登记要测的目标（真实资产必须登记，否则 AI 渗透入口会拒绝）；
4. 需要专家视图时右上角切换。

---

## 8. 常见问题

| 现象 | 原因/处理 |
|---|---|
| `docker compose build` 卡在 mvn/npm | 网络问题；用 §4 离线增量，或给 Docker 配代理 |
| `failed to compute cache key ... /backend` | `SOURCE_DIR` 错；应为 `../sentinel` |
| 80/443 被占用 | 改 compose 端口映射，或停掉占用进程 |
| 浏览器证书警告 | 自签证书正常；正式环境把证书放 `certs/fullchain.pem`/`privkey.pem` |
| admin 密码忘了 | `.\reset-admin-password.ps1`（离线：占位+重建 backend 重哈希） |
| backend 一直 unhealthy | `docker compose logs backend --tail=200`；多为 DB 密码/初始化 |
| AI 接口 503/401 | 检查 `.env` 的 `INTERNAL_API_TOKEN` 前后端是否一致；`AI_REQUIRE_INTERNAL_TOKEN=1` |
| 断网后 ai 代码回退 | ai 容器无 volume；用离线镜像固化，或重新 `docker cp` + chown + restart |
| 构建镜像体积过大 | 正常：engine 含 trivy cache ~5.8GB；可挂只读 cache 卷替代 |

---

## 9. 本次验证状态

| 项 | 结果 |
|---|---|
| `docker compose --env-file <empty> config` | 通过；4 个 build context 均指向 `D:\projects\sentinel\*` |
| `quickstart.ps1` 语法 | PowerShell Parser OK（UTF-8 BOM） |
| `quickstart.sh` 语法 | `wsl bash -n` OK |
| 离线增量镜像 | backend/frontend/ai 构建并重启（见交付记录） |
| 8 容器 | 运行中；backend healthy |

**未做**：没有在“全新机器 + 空 Docker”上从零跑完整 quickstart（会中断当前环境且耗时较长）；
首次构建的时长/网络依赖需在目标机器实测。这一点不粉饰。
