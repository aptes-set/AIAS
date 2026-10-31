# AIAS 7.0 任务计划

> 产品正式名：**AIAS 7.0**。本计划只做“产品/交付层”改名，Java package 暂不动（已确认方案 A）。
> 时区：Asia/Shanghai。以下日期为计划时间，按实际验收顺延；每项必须包含：审计记录 + 测试 + 提交 + 部署验证。

## 执行结果（2026-10-31）

| 阶段 | 状态 | 证据 |
|---|---|---|
| 0 基线 | 完成 | main 推送、`feat/aias-7.0`、前端 AIAS 首版 |
| 1 品牌/部署/DB | 完成 | `aias` project/容器/镜像/DB、38 表/51 任务迁移、preflight ALL GREEN |
| 2 前端 UI/构建 | 完成（源码 Dockerfile 留 CI） | 设计 token、AIAS 落地页、1431 项/16 域、host build + runtime 镜像、HTTPS 200 |
| 3 一键部署/DB/踩坑 | 完成 | `bootstrap.ps1`、全新 volume 38 表+admin、`PITFALLS.md` |
| 4 Spring 7 | 完成 | Boot 4.1.2/Spring 7.0.9、backend 152、health 200、admin 登录 200、trivy jar 0 CRITICAL |
| 5 P7 AgentSolver | 完成（代码+mock） | `AgentSolver` + CLI `--auto` + API `auto`；云端 DeepSeek chat 实测；线上 DASCTF 需会话 |
| 6 最终验收/Git | 完成 | AI 1431、backend 152、frontend 18、preflight ALL GREEN、main 合并、tag v7.0.0、两仓库推送 |

**未闭环边界**：线上 DASCTF/CTF 题需要登录会话或测试账号；frontend 源码 Dockerfile 在 CI 验证；httpx2 无上游修复；P5 为本地自建靶场。

## 执行策略

- `main` 基线已推送 Gitee（`485a342..d2645e2`）。
- 全部 AIAS 改造在 `feat/aias-7.0` 分支；每个阶段独立提交，阶段验收通过后再合并 main。
- 改名采用“产品层先改、Java package 后置”：UI/文档/compose/镜像/DB 改 AIAS；Java package、表名、历史迁移保持不动。
- 数据库采用“新库 aias + dump/restore + 双跑验证”，不直接 `RENAME DATABASE`，保留旧卷回滚。
- 容器采用新项目名 `aias`、新容器名 `aias-*`、新镜像 `aias/*:7.0`；旧容器保留到验收通过。
- Spring 7 迁移单独分支 `feat/spring7`，不阻塞 AIAS 主线。
- 前端源码镜像优先使用已下载的 Linux `node_modules`，保留 `Dockerfile.runtime` 兜底。
- P7 复用现有云端 LLM 配置，新增 `AgentSolver` 工具循环；不下载本地模型。

## 0. 当前下载阶段

- 时间：2026-10-31 20:30–21:10（**已完成**）
- 已下载：
  - Spring Boot 4.1.2 BOM / Spring Framework 7.0.9（Maven 本地缓存 `D:\maven-cache`）
  - MyBatis-Plus 3.5.18 Boot4 starter
  - OGNL 3.4.13（trivy 报告 CVE-2026-113730 修复版）
  - trivy Java DB 1.56 GB（`artifacts/trivy-cache/java-db/`）
  - frontend Linux `node_modules` 71.6 MB（`artifacts/npm/node_modules-linux-x64.tar.gz`）
  - npm/yarn 缓存 885 MB（`artifacts/npm-cache/`）
- 验证：
  - 前端用该 `node_modules` 在 `--network none` 下 `npm run build` **成功**（dist 生成）
  - `node_modules-linux-x64.tar.gz` 解压后同样在 `--network none` 下构建成功
  - trivy Java DB 扫 backend jar：**2 CRITICAL（spring-webmvc 6.2.19）+ 1 MEDIUM（OGNL 3.4.4）**
  - Spring 7.0.9 / Boot 4.1.2 / MyBatis Boot4 3.5.18 已落盘
- 下载完成后停止，等待用户关闭 VPN。

## 0.1 已执行（2026-10-31 21:00–21:15）

- `main` 基线已推送 Gitee：`485a342..d2645e2`
- 创建并推送分支 `feat/aias-7.0`
- 前端品牌完成第一版：
  - Landing / Login / Register / Layout / 页面标题 / 面包屑 → **AIAS**
  - 版本 → **v7.0**
  - `npm test` **18 passed**、`npm run build` 成功
  - dist 已同步运行容器，`https://127.0.0.1/` **200**
- 提交：`bd68039`

## 1. 2026-11-01（周六）09:00–12:00

### 1.1 AIAS 7.0 品牌/部署改名（方案 A）
- UI：`Sentinel-X` → `AIAS`，版本 `7.0`
- 文档：标题、README、审计文档
- Docker：project `aias`，容器 `aias-*`，镜像 `aias/*:7.0`
- 数据库：`sentinel_x` → `aias`，`init.sql` 建库名同步
- 环境变量：保留旧变量兼容，新增 `AIAS_*` 别名
- 不动：Java package `com.sentinel.sentinel_x`、表名、历史迁移文件
- 验收：旧数据可迁移；登录、审批、扫描、报告正常；前端品牌一致

### 1.2 数据库 init.sql 收口
- 保留 `mysql/init.sql` 作为唯一 bootstrap
- 清理 5 个 `.bak`，归档到 `docs/archive/db/`
- 校验 38 张表 + admin seed + V16/V17 标记
- 新增 `scripts/verify-db-init.ps1`：全新卷启动 → 表数/种子/登录检查
- 验收：空 volume 一键建库成功

## 2. 2026-11-01（周六）14:00–18:00

### 2.1 前端品牌与 UI 优化
- Landing/Login/Register/Layout/Dashboard 品牌与版本
- 统一色板、字号、间距、按钮/表格/空状态
- 审批中心：once/task、风险等级、计划摘要
- 响应式：1440/1024/768 三档
- 可访问性：aria-label、焦点态、对比度
- 验收：`npm test` + Playwright 截图基线 + 构建

### 2.2 前端源码镜像离线构建
- 更新 `frontend/Dockerfile`：使用 `artifacts/npm/node_modules-linux-x64.tar.gz` 或 yarn 离线缓存
- 保留 `Dockerfile.runtime` 作为兜底
- 验收：`docker compose build frontend` 在无 npm 网络时成功

## 3. 2026-11-02（周日）09:00–12:00

### 3.1 AIAS 一键部署
- `docker-compose.aias.yml` 或 rename 后的 compose
- `scripts/bootstrap.ps1`：
  1. 检查 Docker/env
  2. 生成 `.env`（强随机密钥）
  3. 启动 mysql/redis/rabbitmq/qdrant
  4. 等健康
  5. 初始化 DB
  6. 启动 backend/ai/engine/frontend
  7. smoke test
- `scripts/smoke.ps1`：health、登录、审批、工具、B09 小样
- 验收：全新机器 `powershell -File scripts/bootstrap.ps1` 一次成功

### 3.2 Git / 仓库
- 当前 remote：Gitee `aptes-906/sentinel`
- 当前 main ahead 117 commits，未 push
- 决定：新建 Gitee `aias` 仓库，或先推当前仓库再迁
- 打 tag：`v7.0.0`
- 验收：远端可见、CI 可 clone、无 secret（gitleaks 已 0）

## 4. 2026-11-02（周日）14:00–18:00

### 4.1 踩坑文档
- 新增 `docs/audit/PITFALLS.md`
- 每条：现象 / 根因 / 修复 / 回归测试 / commit
- 至少覆盖：
  - 审批合成 id、续跑上下文
  - 只读 POST 绕过
  - kaptcha CVE
  - B09b `solution` 误判
  - npm `vue-tsc` / Docker 构建
  - trivy DB/Java DB
  - Boot 4/Jackson 3 迁移
  - cosign 下载、libbrotli 补丁
  - frontend runtime/dist 临时部署

### 4.2 文档总收口
- `P1-P7-FINAL-STATUS.md` 更新为 AIAS 7.0
- 资产清单更新（cosign/trivy Java DB/npm 缓存）
- 一键部署/回滚/备份文档

## 5. 2026-11-03（周一）09:00–18:00

### 5.1 Spring Boot 4 / Spring 7 迁移（分支）
- 分支：`feat/aias-7-spring7`
- parent 4.1.2；`spring-framework.version=7.0.9`
- MyBatis-Plus `spring-boot4-starter` 3.5.18
- `spring-boot-starter-aop` → `spring-boot-starter-aspectj`
- Jackson 3 兼容层；OGNL 3.4.13
- 验收：backend 152+ tests、全 API smoke、OSV spring-webmvc 0 条
- 失败则回滚，不影响 main

### 5.2 trivy jar 扫描
- 用已下载 Java DB 扫 backend jar
- 目标：0 CRITICAL；记录 MEDIUM
- 修 OGNL 3.4.13

## 6. 2026-11-04（周二）09:00–18:00

### 6.1 P7 自主 solver
- 选定路线（三选一）：
  - A 云端 LLM + function calling（最快）
  - B 本地 Ollama/vLLM + 工具调用（离线）
  - C 分类脚本 solver（无 AI）
- 实现 `AgentSolver`：读题/附件 → 工具循环 → flag → submit
- 约束：budget、timeout、egress、审批、沙箱
- 验收：本地 CTF 平台 5/5、真实挑战小样、失败可回退人工

## 7. 2026-11-05（周三）09:00–18:00

### 7.1 最终验收
- AI/backend/frontend 全量测试
- preflight、gitleaks、bandit、OSV、trivy
- 全新 volume 一键部署
- 品牌/版本检查
- Git push + tag + release notes

## 8. 依赖与阻塞

- 需要网络：frontend npm（已有离线 node_modules）、Maven（已缓存）、trivy Java DB（已缓存）、Git push
- 需要用户：确认 Gitee 新仓库/旧仓库、P7 solver 路线、是否允许模型 API
- 不做：P8；不改 Java package（方案 A）；不删能力、不放宽断言
