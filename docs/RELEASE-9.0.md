# AIAS 9.0 发布说明（历史资料，不代表当前能力）

> **已归档口径（2026-12-22）**：本文中的 100%/26-26/97 工具/旧 40-40 门禁均是历史资料，当前运行形态见仓库根 `README.md` 与 `FULL-REPAIR-REPORT-2026-12-17.md`。当前机器门禁为 `scripts/full_repair_acceptance.py`。

> **口径修正（2026-12-15）**：本文中的「100%」「64 970 / 64 970」「26/26 满分」及门禁全过，均指**静态实现 + 单元测试覆盖**口径，**不是 AI 主循环运行时覆盖率**。独立 CALL-SITE 审计已确认多项能力仅测试/API 可达：见 [CALL-SITE 审计](AUDIT-CALLSITE-2026-12-15.md) 与 [修复路线](REPAIR-PLAN-CALLSITE-2026-12-15.md)。新增 `CALLSITE` 门禁按 [契约登记表](acceptance/callsite-contracts.json) 核验静态可达性与行为测试，`PENDING_IMPLEMENTATION` 契约未接线前门禁为 FAIL（运行方法见 [CALLSITE 门禁说明](acceptance/CALLSITE-GATE.md)）。

- 版本：**9.0.0**（2026-12-15）
- 上一版本：8.0.0 / v8.0.1（2026-12-11）
- 形态：单机内网部署、单租户、不对公网开放（与 8.0 一致）
- 组成：Java 后端 + Python AI 中台 + Vue 3 控制台 + Python 扫描引擎
- 部署仓：[AIAS-docker](https://github.com/aptes-set/AIAS-docker)（镜像 tag `9.0`）
- 变更明细：[../CHANGELOG.md](../CHANGELOG.md)（9.0.0 段）｜ 验收收尾：[FINAL-REPORT.md](FINAL-REPORT.md)

---

## 一、这一版做了什么

**以 ARTEX 的 26 行能力矩阵为分母，把对等覆盖从 61% 推到 100%。**

| 指标 | 8.0 | 9.0 |
|---|---:|---:|
| 26 行加权覆盖 | — | **64 970 / 64 970 = 100%** |
| 满分行 | — | **26 / 26** |
| 门禁键 | — | **127 键**（`--final --with-slow` exit 0） |
| G-MANUAL 人工签核 | — | **4 / 4**（aptes，2026-12-15） |
| ai-platform 测试 | 3177 | **4062 passed / 39 skipped / 0 failed** |
| backend 测试 | 279 | **331 tests / 0 failures** |

## 二、主要新增

### server 层补齐（A1–A9）

| 组 | 落地 |
|---|---|
| 引擎核心 A1 | 引擎控制面（暂停/删除屏障/心跳/错误分类）、manager 级任务编排、prompt 版本、运行设置、agent 注册表、LLM 池控制、任务视图/覆盖图、图 registry + rerun、LLM 链 validate/update、runtime LLM 配置、MCP 工具发现/缓存 |
| 任务执行 A2 | 会话线程、批量控制、任务 LLM 链故障转移、模板/分类/元数据 |
| 归档恢复 A3 | 归档包导出/导入，tar.zst 确定性写 + 依赖字段排序 |
| 人工干预 A4 | 资产级/意图级挂起、每任务 intercept 规则 CRUD、审批 HTTP、默认策略链 |
| 资产发现 A5 | traffic → evidence snapshot → finding 绑定、复测写回 |
| 通知 A6 | 三队列后端、优先级/防饿死、模板预览 |
| LLM 工具 A7 | 重试策略（状态白名单/退避/Retry-After）、platform tools、custom tool、tool usage |
| 旁路会话 A8 | 独立上下文会话、chat 提及/@、多附件上传、历史记忆 |
| 平台其他 A9 | ScopeSentry 同步、任务级 broadcaster + SSE、日志 ring、操作约束、用量/记录视图、webui manifest |

### 独立模块补齐（B1–B17）

| 模块 | 落地 |
|---|---|
| B1 db | sqlite 九表 + MySQL **V38 / V39** 迁移 + 状态机 CAS + append-only 触发器；公司归并；finding 复测；auth session vault（AES-256-GCM） |
| B2 agent | 意图级并行 fan-out + `topology.py` 拓扑扩展 + 步数成本墙（并行按意图数计步） |
| B3 traffic | 回放 API + **HTTP/2 ALPN 桥** |
| B4 notify | 外部队列后端 / 优先级 / 静默 |
| B5 intercept | 审计查询 / 记忆与遗忘 |
| B6 selfupdate | **Ed25519 发布签名链** |
| B7 sidequestion | 旁路问答历史记忆 |
| B8 mcphttp | MCP 分层 + 发现缓存 |
| B9 llmrec | 旧记录迁移（别名/JSON prompt/重算 hash） |
| B10 llmpool | **跨进程共享配额账本**（SQLite WAL） |
| B13 enrich | DNS/HTTP/MMH3/合并全链路 |
| B17 skills | 三包：api-recon / playwright-cli / scopesentry + CI |

## 三、怎么验

```powershell
cd D:\projects\AIAS
$env:PYTHONIOENCODING='utf-8'

# 1) 覆盖：期望 100.0%，26/26 满分
python scripts\coverage_report.py --brief

# 2) 门禁：无 FAIL；3 个慢检查（S2-06 / G-FINAL 等）要 --with-slow
python scripts\acceptance_gate.py --all

# 3) 收尾总验收：exit 0
$env:NO_PROXY='127.0.0.1,localhost'
python scripts\acceptance_gate.py --final --with-slow
```

> 本机若开着系统代理，跑 pytest 前要设 `NO_PROXY=127.0.0.1,localhost`，否则本地测试请求会被送去代理导致 6 条 HTTP 执行器测试报 502。

## 四、升级须知（必读）

### 1. 数据库迁移（**唯一破坏性变更**）

- V1 baseline 的 14 处写死 schema 名已改为 `DATABASE()` → **V1 checksum 变了**。
- **已有部署**：启动 9.0 后端前先执行 `flyway repair`（重写 checksum，不动数据），否则 validate 拒启。
- **空库部署**：无影响，V1–V39 一次迁完。
- 详细步骤与已实跑证据：[DB-MIGRATION.md](DB-MIGRATION.md)。

### 2. MySQL 触发器权限（V39）

V39 会创建 4 个 append-only 触发器。应用账号 `aias` 不是 SUPER，在开启 binlog 的 MySQL 8 上会报 1419，迁移失败、backend 起不来。

- AIAS-docker 的 mysql 已加 `--log-bin-trust-function-creators=1`（重启 mysql 容器生效）。
- 自建 MySQL 需要同样开启，或升级时用 root 执行 Flyway 迁移。

### 3. 镜像与编排

- AIAS-docker 同步升到 9.0：镜像 tag `aias/backend:9.0`、`aias/ai-platform:9.0`、`aias/engine:9.0`、`aias/sandbox-runner:9.0`、`aias/frontend:9.0`。
- 一键部署：`cd AIAS-docker && .\deploy.ps1`（Linux/macOS：`./deploy.sh`）。

## 五、已知边界

完整清单见 [HANDOFF.md](HANDOFF.md) §4（未删除、未缩写）。要点：

- HTTP/2 桥只处理常见请求/响应；上游仍 HTTP/1.1
- 共享配额需配置 `AIAS_PROVIDER_QUOTA_DB` 才启用
- A9 SSE 为 200ms 短轮询；日志 ring 进程内、重启清空
- 部分控制状态默认进程内（`AIAS_TASK_ORCHESTRATOR_DB` 等才持久化）

## 六、参考源清理

- `D:\projects\_artex`（ARTEX 参考 checkout，1.9 GB）与若干遗留目录（`_tmp`、`AIAS-runtime`、`_external-skills`、`.tmp-*.log`）已清理。
- 门禁 `ARTEX` 同步适配：checkout 存在时按行数逐文件核对；已删除时校验冻结锚点清单 [ARTEX-ANCHORS.json](ARTEX-ANCHORS.json)（11 条锚点行数与 `ARTEX_TRUTH` 一致）。可用 `AIAS_ARTEX_ROOT` 环境变量指定参考源路径。

## 七、声明

- 本版完成 26 行对等矩阵 100%；**是否"强于 ARTEX"需 benchmark 对比**（B01–B08 基线已落盘）。
- 门禁 127 键全过、`G-MANUAL` 4 项已由本人签核。
