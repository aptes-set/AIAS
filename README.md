# Sentinel-X V4.0 源码仓库

Sentinel-X 是一体化网络安全扫描与 AI 辅助研判平台：分布式扫描引擎负责漏洞探测，
Spring Boot 后端承载业务与任务调度，Vue3 前端提供控制台，AI 中台（FastAPI + Qdrant）
提供五维一体智能研判（开发者思维库 / 人工研判信号化 / 黑盒数据流追踪 / 心理学研判 /
自进化知识库）。

> **部署仓库独立存放**：Docker 编排、一键部署/回滚/健康检查脚本位于
> `../sentinel-docker/`（独立 Git 仓库），部署方法见其 `README.md`。
> 3.0 → 4.0 升级指引见 [docs/upgrade/Sentinel_3.0_to_4.0_upgrade.md](docs/upgrade/Sentinel_3.0_to_4.0_upgrade.md)。

## 架构图

```
                       ┌──────────────────────────────┐
  用户浏览器 ──HTTPS──▶ │ frontend (Nginx 1.25)        │
                       │  80→443 跳转  /api ──proxy──┐ │
                       └─────────────────────────────┼─┘
                                                     ▼
  Prometheus ──▶ 127.0.0.1:8080 ──▶ backend (Spring Boot 3.5, Java 17, 非 root)
                                         │   │   │
                   sentinel-net 内部网络 │   │   │
                                         ▼   ▼   ▼
                                  mysql / redis / rabbitmq
                                         (均不暴露宿主机端口)
                                          │
                            ┌─────────────┴─────────────┐
                            ▼                           ▼
                  engine (Python 3.11, 非 root)   ai-platform (FastAPI) + qdrant
                  从 RabbitMQ 消费扫描任务，        LLM 研判 / 向量检索，
                  Redis 做幂等，结果回写            未配置 Key 时自动降级规则引擎
```

全部服务运行在 `sentinel-net` 网络内；MySQL / Redis / RabbitMQ 无宿主机端口映射；
backend 与 engine 通过 `depends_on: service_healthy` 等待依赖就绪；
RabbitMQ 队列：`scan_task_queue`（任务）/ `scan_result_queue`（结果）。

## 目录说明

| 目录 | 说明 | 技术栈 |
| --- | --- | --- |
| `sentinel-x/` | 后端业务服务（任务调度、用户、报告） | Spring Boot 3.5 / Java 17 / Maven |
| `sentinel-x-engine/` | 扫描引擎（`core/` 运行时、`plugins/` 插件、`fingerprints.json` 指纹库） | Python 3.11 / aio-pika / Redis |
| `ai-platform/` | AI 中台（五维研判、知识库、向量检索） | Python / FastAPI / Qdrant |
| `sentinel-x-frontend/` | 前端控制台 | Vue3 + Vite + TS + Element Plus |
| `backend/` `engine/` `frontend/` | 各服务 Dockerfile 构建壳（构建上下文经 compose `additional_contexts` 指向对应源码目录） | — |
| `docs/` | 技术文档（`upgrade/` 升级说明、`architecture/`、`api/`、`developer/`） | Markdown |
| `migration/` | 数据库迁移脚本（V1–V5，版本化 SQL） | SQL |
| `scripts/` | 工程化脚本：`check_environment.py` 环境预检、`check_structure.py` 结构自检、`backup-db.sh` 数据库备份 | Python / Bash |

## 开发环境

| 模块 | 要求 | 本地运行 |
| --- | --- | --- |
| 后端 | JDK 17、Maven 3.8+ | `cd sentinel-x && ./mvnw spring-boot:run`（依赖本地 MySQL/Redis/RabbitMQ，或仅跑 `./mvnw test`） |
| 引擎 | Python 3.11 | `python -m venv venv` 后安装 `requirements.txt`（Windows: `venv/Scripts/pip`，Linux: `venv/bin/pip`）；入口 `main.py`，插件协议见 `core/plugin_worker.py` |
| AI 中台 | Python 3.10+ | `pip install -r requirements.txt`（可选 `-dev`）；`uvicorn app.main:app --port 8100`；测试 `pytest` |
| 前端 | Node ≥ 20.19（建议 22） | `npm ci`；`npm run dev` 开发、`npm run build` 构建、`npm test` 单测 |

环境预检（任意平台，在仓库根执行）：

```bash
python scripts/check_environment.py            # 依赖/端口/磁盘逐项检查
python scripts/check_structure.py              # 仓库结构与垃圾残留自检
python scripts/check_environment.py --json 2> release/reports/environment-report.json
```

## 启动方式

**生产/完整栈（推荐）**：使用独立部署仓库一键部署（自动生成强随机凭据、构建镜像、
初始化数据库、健康检查）：

```bash
cd ../sentinel-docker
./deploy.sh            # Windows: .\deploy.ps1
```

部署细节（环境变量、启停、日志、备份、恢复、监控）见 `../sentinel-docker/README.md`。

**数据库迁移**：`migration/V*.sql` 由 MySQL 容器首次启动自动执行；
后续版本升级沿用同一机制，手工执行前先备份（`scripts/backup-db.sh`）。

## 贡献方式

1. **分支**：从 `main` 拉取功能分支（`feat/xxx`、`fix/xxx`），禁止直接提交 `main`；
2. **提交信息**：`type: 摘要`（feat / fix / refactor / docs / chore），一次提交一个主题；
3. **提交前自检**：`python scripts/check_structure.py` 通过；不引入
   `__pycache__/`、`node_modules/`、`target/`、`dist/`、`venv/`、`.mimosa/` 等
   垃圾目录（`.gitignore` 已固化规则）；
4. **敏感信息**：禁止提交真实密码 / Token / 证书（`.env`、`certs/` 已被忽略），
   配置模板一律使用 `ChangeMe_` 占位符；
5. **文档**：行为变更同步更新 `docs/`，发版变更追加 `CHANGELOG.md`；
6. **测试**：后端 `./mvnw test`，前端 `npm test`，AI 中台 `pytest`，引擎插件回归
   按插件测试清单执行。
