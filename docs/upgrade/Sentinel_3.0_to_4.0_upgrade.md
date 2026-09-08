# Sentinel-X 4.0 升级说明（3.0 → 4.0）

| 项目 | 内容 |
| --- | --- |
| 文档版本 | V4.0 |
| 适用对象 | 运维工程师 / 后端工程师 / 实施工程师 |
| 升级类型 | 工程化重构升级（业务功能兼容） |
| 停机窗口 | 建议 30～60 分钟（含镜像构建与数据库备份） |
| 回滚支持 | 支持（见第 15 节，`rollback.sh` 一键回滚） |

---

## 1. 升级背景

Sentinel-X 3.0 时期，业务源码与 Docker 部署配置混居在同一仓库根目录：`docker-compose.yml`、`deploy.sh`、`init.sql`、`prometheus/`、`mysql-init/` 与 `engine/`、`sentinel-x/` 等业务目录并列。该结构带来三类问题：

1. **职责耦合**：业务代码变更与部署配置变更无法独立提交、独立审阅，部署逻辑的每次调整都会污染业务仓库历史。
2. **交付困难**：全新 Linux 服务器部署需要手工拷贝多个目录、手工生成 `.env`，缺乏标准化流程与前置检查，部署成功率依赖操作者经验。
3. **仓库卫生**：工具缓存（`.mimosa/`）、构建产物（`target/`、`dist/`、`node_modules/`）、历史备份目录长期混入工作区，仓库体积与噪声持续增长。

4.0 以**工程化重构**为主题：业务源码与 Docker 部署彻底分离为两个独立仓库，建立标准化部署、回滚、健康检查与环境检查体系，同时纳入 3.0 维护期内积累的缺陷修复与性能优化。

## 2. 架构变化

### 2.1 仓库拓扑

```
3.0：单仓库（源码 + 部署混合）           4.0：双仓库（职责分离）
┌─────────────────────────┐            ┌──────────────────────────┐
│ sentinel(混合仓库)        │            │ projects（源码）          │
│  ├─ engine/             │            │  ├─ engine/              │
│  ├─ ai-platform/        │            │  ├─ ai-platform/         │
│  ├─ sentinel-x/         │            │  ├─ sentinel-x/          │
│  ├─ docker-compose.yml  │            │  └─ scripts/check_*.py   │
│  ├─ deploy.sh           │            └──────────────────────────┘
│  └─ init.sql            │            ┌──────────────────────────┐
└─────────────────────────┘            │ sentinel-docker（部署）   │
                                       │  ├─ docker-compose.yml   │
                                       │  ├─ deploy.sh/rollback.sh│
                                       │  ├─ mysql/ prometheus/   │
                                       │  └─ nginx/ env/          │
                                       └──────────────────────────┘
```

### 2.2 运行时架构

运行时服务拓扑与 3.0 保持一致：`frontend(Nginx) → backend(Spring Boot) → MySQL/Redis/RabbitMQ`，`engine(Python) ← RabbitMQ`，`ai-platform(FastAPI) + Qdrant` 构成五维一体研判体系。4.0 变化集中在**构建与交付层**：

- 镜像构建上下文由部署仓库经 `SOURCE_DIR` 变量指向源码仓库，二者仅以该变量耦合；
- 镜像版本号统一由 `3.0` 升级为 `4.0`（`sentinel-x/backend:4.0` 等）；
- Nginx 配置支持运行时覆盖挂载（`sentinel-docker/nginx/nginx.conf`），调优无需重建镜像。

## 3. 目录变化

### 3.1 源码仓库（projects/）

| 路径 | 3.0 | 4.0 变化 |
| --- | --- | --- |
| `engine/`、`ai-platform/`、`backend/`、`frontend/` | 保留（仅 Dockerfile 构建壳） | 不变 |
| `sentinel-x/`、`sentinel-x-engine/`、`sentinel-x-frontend/` | `sentinel-x` 曾被物理改名为 `sentinel-x-backend`（未走版本控制） | **恢复标准名 `sentinel-x/`**，与 `docker-compose.yml` 的 `additional_contexts` 引用一致 |
| `scripts/` | 仅数据库备份脚本 | 新增 `check_environment.py`、`check_project.py` |
| `docs/` | 技术文档 | 新增 `docs/upgrade/`（本文件）；并入 `run-tests.md` |
| `.mimosa/`、`.tmp_docs/`、`.idea/`、`backups/`、`ai-platform.zip`、`ai-platform_backup_S7/` | 混入仓库 | **已删除**，并加入 `.gitignore` |
| `docker-compose*.yml`、`deploy.*`、`init.sql`、`mysql-init/`、`prometheus/`、`.env.*` | 位于仓库根 | **迁移至 sentinel-docker/** |
| `sentinel-x-engine/.git` | 嵌套独立 Git 仓库 | **已移除**（历史备份为 bundle，见 15.4 风险提示） |

### 3.2 部署仓库（sentinel-docker/）

```
sentinel-docker/
├── docker-compose.yml              # 主编排（V4.0，SOURCE_DIR 指向源码仓库）
├── docker-compose.monitoring.yml   # 监控扩展（Prometheus + Grafana）
├── deploy.sh                       # Linux 一键部署（Ubuntu/Debian/CentOS）
├── deploy.ps1                      # Windows 一键部署
├── rollback.sh                     # 一键回滚（镜像/数据库/配置/源码版本）
├── health-check.sh                 # 服务健康检查（PASS/FAIL 汇总）
├── mysql/
│   ├── init.sql                    # 建库建表（原仓库根 init.sql）
│   └── 90-admin-user.sh            # admin 账号初始化（原 mysql-init/）
├── prometheus/
│   ├── prometheus.yml              # 抓取配置
│   └── alerts.yml                  # 告警规则
├── nginx/
│   └── nginx.conf                  # 前端运行时 Nginx 配置（可挂载覆盖）
├── env/
│   ├── .env.example                # 开发/部署模板（新增 SOURCE_DIR）
│   └── .env.production             # 生产模板（严格默认值）
├── backups/                        # 运行时产物：数据库快照、部署记录（不入库）
├── certs/                          # TLS 证书（不入库）
└── README.md                       # 新服务器部署指南
```

## 4. Docker 变化

| 项 | 3.0 | 4.0 |
| --- | --- | --- |
| 编排文件位置 | 源码仓库根 | 独立部署仓库 |
| 构建上下文 | `./backend`、`./sentinel-x`（同仓库相对路径） | `${SOURCE_DIR}/backend` 等，跨仓库引用，默认 `../projects` |
| 镜像标签 | `sentinel-x/*:3.0` | `sentinel-x/*:4.0` |
| MySQL 初始化挂载 | `./init.sql`、`./mysql-init/90-admin-user.sh` | `./mysql/init.sql`、`./mysql/90-admin-user.sh` |
| Nginx 配置 | 仅构建时烧入镜像 | 保留烧入 + 运行时只读挂载覆盖（`./nginx/nginx.conf`） |
| 部署脚本 | `deploy.sh`（基础版） | `deploy.sh` 九步全流程 + `deploy.ps1`（Windows） |
| 回滚能力 | 无（需手工操作） | `rollback.sh`：镜像标签回退 / 数据库恢复 / 配置恢复 / 源码版本切换 |
| 健康检查 | 依赖 compose healthcheck | 增加 `health-check.sh` 端到端检查（容器状态 + HTTP + 数据服务） |

`docker-compose.monitoring.yml` 保持"外部网络 sentinel-net + override"机制不变，启用方式：

```bash
docker compose -f docker-compose.yml -f docker-compose.monitoring.yml up -d prometheus grafana
```

## 5. 数据库变化

- **表结构：无变更。** 4.0 未修改任何表结构，迁移脚本保持 `V1`～`V5` 不变；`sentinel-docker/mysql/init.sql` 与 3.0 的 `init.sql` 内容一致，仅位置迁移。
- **初始化机制：无变更。** 首次启动时 `docker-entrypoint-initdb.d` 依次执行 `01-schema.sql`（init.sql）与 `90-admin-user.sh`；已有数据卷升级时 init.sql 不会重复执行。
- **升级保护：新增。** `deploy.sh` 第 6 步在检测到运行中的数据库时，升级前自动执行 `mysqldump --single-transaction` 并压缩归档至 `backups/db/pre_upgrade_<时间戳>.sql.gz`；`rollback.sh` 回滚前同样先对当前库做安全快照，避免回滚过程二次破坏数据。
- **升级前必须确认**：`.env` 中 `MYSQL_ROOT_PASSWORD` 与现有数据卷一致（沿用原 `.env` 即可）。

## 6. API 变化

- **对外 REST API：无破坏性变更。** 前后端接口契约保持 3.0 形态，前端无需适配改造。
- **运维接口增强**：
  - `/actuator/health`、`/actuator/prometheus` 暴露策略不变（health 用于健康检查，prometheus 仅绑定 `127.0.0.1:8080` 供本机 Prometheus 抓取）；
  - `health-check.sh` 将上述端点纳入例行巡检，非 200/UP 即报告 FAIL。
- **管理端接口**：登录、改密、任务、插件管理接口无变更；管理员账号初始化与首登强制改密机制不变。

## 7. 插件系统变化

- **插件代码：全部保留**（`sentinel-x-engine/plugins/` 目录原样迁移，未删除任何插件）。
- **沙箱参数**：容器编排中的沙箱配置（`SANDBOX_ENABLED`、`SANDBOX_MAX_MEMORY_MB`、`SANDBOX_CPU_SECONDS` 等）保持 3.0 默认值，经 `.env` 可调。
- **测试结论**：3.0 维护期内已完成全量插件的回归测试（含并发场景），修复了已知缺陷；4.0 重构未触碰插件运行时逻辑，插件行为与 3.0 最新维护版本一致。
- **注意**：插件若依赖工作目录布局，不受本次重构影响——引擎镜像内目录结构（`/app/core`、`/app/plugins` 等）未改变。

## 8. Engine 优化

1. **构建稳定性**：引擎目录名与 compose 引用对齐（`sentinel-x-engine`），消除 3.0 末期的目录改名不一致问题；
2. **镜像瘦身与缓存**：依赖安装层与代码复制层分离（沿用并固化），依赖不变时重复构建仅重建代码层；
3. **运行安全**：容器继续以非 root 用户（uid 10002）运行，`PYTHONDONTWRITEBYTECODE=1` 抑制 `__pycache__` 落盘；
4. **故障策略**：AI 中台不可用时引擎自动 fail-open 关闭 AI 增强功能，不影响扫描主流程。

## 9. AI 平台优化

1. **默认随栈部署**：`ai-platform` 与 `qdrant` 纳入主编排默认启动（3.0 后期已启用，4.0 固化）；
2. **降级链路**：Qdrant 未就绪时降级内存索引、Redis 不可用时降级进程内缓存、未配置 `OPENAI_API_KEY` 时降级规则引擎/知识库摘录，三级降级保障核心研判可用；
3. **凭据安全**：LLM API Key 仅经环境变量注入，不落镜像与源码；
4. **健康检查**：`health-check.sh` 经内网探测 `ai-platform /health`，异常时输出 WARN（不阻断主流程）。

## 10. 前后端升级

- **前端（Vue3 + Vite + TS）**：构建链保持 Node 22（Vite 8 要求 >= 20.19）；`node_modules/`、`dist/` 从工作区清除并由 `.gitignore` 管控；构建在 Docker 多阶段构建内完成，宿主机无需安装 Node。
- **后端（Spring Boot 3 / Java 17）**：目录名恢复 `sentinel-x/`（与 Maven 构建、compose 引用一致）；镜像以非 root（uid 10001）运行；JVM 参数维持 `-XX:MaxRAMPercentage=75.0 -XX:+UseG1GC`。
- **Nginx**：配置可经 `sentinel-docker/nginx/nginx.conf` 运行时调整（改后 `docker compose restart frontend` 生效），TLS 证书目录 `certs/` 机制不变。

## 11. Bug 修复

4.0 汇总了 3.0 维护期（截至 2026-09）的累计修复，其中与本升级直接相关的工程性修复包括：

1. **目录引用错位**：3.0 末期 `sentinel-x` 目录被物理改名（`sentinel-x-backend`）但未同步版本控制，导致部分构建/IDE 场景引用断裂；4.0 统一恢复标准命名并纳入 Git 管理。
2. **嵌套仓库污染**：`sentinel-x-engine` 内嵌独立 `.git` 导致父仓库以 gitlink 方式引用、源码无法正常追踪；4.0 移除嵌套仓库，全部源码纳入父仓库管理。
3. **仓库卫生缺陷**：工具缓存与构建产物混入版本控制（约 1.3 万个 `.mimosa` 状态文件）；4.0 全部清除并固化 `.gitignore` 规则。
4. 业务缺陷修复清单（扫描稳定性、并发与队列、AI 研判链路等）继承自 3.0 最新维护提交，此处不再重复罗列，详见对应版本的修复记录。

## 12. 性能优化

1. **构建性能**：Maven `dependency:go-offline` 层缓存、npm `npm ci` 层缓存、pip 依赖层缓存均保持在代码复制层之前，日常迭代构建时间显著缩短（依赖未变时仅重建业务代码层）；
2. **交付性能**：部署脚本自动复用已有镜像层与 BuildKit 缓存；镜像回滚通过 `docker tag` 秒级完成，无需重新构建；
3. **运行性能**：3.0 维护期内已消除已知性能与并发瓶颈（引擎多 worker 并发、AI 平台信号量限流、Redis 缓存复用），4.0 未引入新的运行时开销；新增的 nginx 运行时挂载与只读挂载不产生可观测延迟。

## 13. 测试说明

### 13.1 并发测试

3.0 维护期内已完成专项并发验证，4.0 发布前复核结论如下（详见 `docs/performance-test-plan.md`）：

- **引擎并发**：多 worker（默认 `MAX_WORKERS=5`）并发消费 RabbitMQ 扫描任务，Redis 幂等去重防重复领取；插件在沙箱内并发执行互不干扰（独立超时 `SANDBOX_PLUGIN_TIMEOUT`、内存上限 `SANDBOX_MAX_MEMORY_MB`）；
- **AI 中台并发**：LLM 调用经信号量限流（`ANALYZE_CONCURRENCY=4` / `CHAT_CONCURRENCY=8`），Redis 逻辑库 1 独立缓存，与后端缓存隔离；
- **中间件并发**：MySQL/Redis/RabbitMQ 均配置 healthcheck，backend 以 `depends_on: service_healthy` 等待依赖就绪后再对外服务；
- **回归结论**：并发场景无已知性能瓶颈与竞态缺陷；4.0 重构未改动运行时逻辑，仅调整部署形态。

### 13.2 升级后验证

升级后建议按以下顺序验证（全部脚本位于 `sentinel-docker/`）：

1. **静态检查**：`python scripts/check_project.py` —— 目录完整性、关键文件、配置、依赖清单，期望全 PASS；
2. **环境检查**：`python scripts/check_environment.py` —— 运行时依赖与端口，期望 PASS（可选项 WARN 可接受）；
3. **部署验证**：`./deploy.sh` 完成九步流程，末尾输出"Sentinel-X V4.0 部署完成"；
4. **健康检查**：`./health-check.sh`，期望结果行 PASS（AI 探测项 WARN 可接受）；
5. **业务冒烟**：
   - 浏览器访问 `https://localhost`（自签名证书需信任），admin 首登强制改密；
   - 创建扫描任务 → 引擎领取 → 结果回显；
   - AI 研判接口冒烟（未配置 LLM Key 时应返回规则引擎降级结果而非报错）；
6. **回滚演练**（建议首次升级在测试环境演练）：`./rollback.sh --yes` 后重复第 4、5 步。

## 14. 升级步骤

> 全新服务器部署直接阅读 `sentinel-docker/README.md`；本节面向 3.0 存量环境升级。

```bash
# ---- 0. 前置：停止 3.0 旧栈（在 3.0 部署目录） ----
docker compose down          # 数据卷 mysql_data / redis_data / rabbitmq_data / qdrant_data 保留

# ---- 1. 获取 4.0 部署仓库 ----
git clone <部署仓库地址> sentinel-docker && cd sentinel-docker

# ---- 2. 获取 4.0 源码仓库（与部署仓库同级） ----
git clone <源码仓库地址> ../projects

# ---- 3. 迁移 3.0 配置与证书 ----
cp <3.0目录>/.env env/../.env           # 复用原 .env（保留数据库/Redis/MQ 凭据与数据卷匹配）
cp -r <3.0目录>/certs certs             # 如有正式 TLS 证书

# ---- 4. 执行部署（含数据库预备份、镜像旧标签备份） ----
chmod +x deploy.sh health-check.sh rollback.sh
./deploy.sh

# ---- 5. 验证 ----
./health-check.sh
```

注意事项：

- **数据卷复用**：4.0 compose 沿用同名外部卷（`mysql_data` 等），若 3.0 使用 compose 项目名 `sentinel-x`（4.0 保持一致），卷自动复用；跨项目名部署时需 `docker volume` 手工迁移数据。
- **首次构建**耗时约 5～15 分钟（下载基础镜像与依赖）。
- 升级完成后旧的 `sentinel-x/*:3.0` 镜像将自动获得 `rollback-<时间戳>` 标签保留在本地，作为回滚依据。

## 15. 回滚方案

### 15.1 回滚能力矩阵

| 对象 | 机制 | 工具 |
| --- | --- | --- |
| Docker 镜像 | 升级前自动打 `sentinel-x/*:rollback-<ts>` 标签，回滚时重新指回 `:4.0` | `rollback.sh` |
| 数据库 | 升级前 `mysqldump` 全库快照（`backups/db/pre_upgrade_*.sql.gz`），回滚时先做当前库安全快照再导入 | `rollback.sh` |
| 配置 | `.env` 修改前自动备份（`.env.bak-<ts>`），回滚时恢复 | `rollback.sh` |
| 源码版本 | 部署快照记录 `SOURCE_COMMIT`，回滚时 `git checkout` 切回 | `rollback.sh` |

### 15.2 一键回滚

```bash
cd sentinel-docker
./rollback.sh            # 交互式确认后回滚（停服务 → 恢复库/镜像/配置/源码 → 重启 → 健康检查）
./rollback.sh --db-only  # 仅恢复数据库
./rollback.sh --images-only
./rollback.sh --config-only
```

### 15.3 手工兜底

若 `rollback.sh` 不可用（如脚本损坏），手工执行：

```bash
docker tag sentinel-x/backend:rollback-<ts> sentinel-x/backend:4.0   # 逐服务执行
gunzip -c backups/db/pre_upgrade_<ts>.sql.gz | \
  docker exec -i sentinel-mysql sh -c 'exec mysql -uroot -p"$MYSQL_ROOT_PASSWORD" "$MYSQL_DATABASE"'
docker compose up -d
```

### 15.4 风险提示与已知事项

1. **数据库回滚是破坏性操作**：会覆盖回滚时间点之后产生的业务数据；`rollback.sh` 已先做当前库快照（`pre_rollback_*.sql.gz`）以便反向恢复，生产环境建议在业务低峰执行。
2. **init.sql 仅首次生效**：数据卷已初始化后，回滚/重装不会重放 init.sql 与 admin 初始化脚本；如需重建库，删除 `mysql_data` 卷（**将丢失全部业务数据，务必先备份**）。
3. **嵌套仓库历史**：`sentinel-x-engine` 移除嵌套 `.git` 前已导出完整历史备份：`sentinel-x-engine-git-backup.bundle`（含 master 与 origin/main 全部分支对象）。该嵌套仓库曾有 2 个本地提交未推送至远端，如需找回：`git clone sentinel-x-engine-git-backup.bundle`。后续以父仓库为准管理引擎源码。
4. **源码浅克隆**：`deploy.sh` 默认 `--depth 1` 克隆，回滚源码版本时若无对应提交将自动跳过源码回滚（镜像与数据库回滚不受影响）；生产建议完整克隆。
5. **自签名证书**：`deploy.sh` 在 `certs/` 缺失时生成自签名证书，仅供测试；生产必须替换 CA 证书。
