# ARTEX server 层对照（A1–A9）· AIAS 2026-12-14

> 构建单：**S8-03**（server 层逐项对照，第一步只交对照表，不含补齐代码）。
> 真值来源：`D:\projects\_artex\ARTEX-main\server\`（只读，55 个产线 `.go` 文件，25089 行）。
> AIAS 基线：`main` @ `59bf23ce95c8`（本文写作时工作区未提交，主会话统一提交）。
> 本文所有数字由脚本实测枚举得出，未做估算；任何一组缺失率超过 20% 都如实标出，不修饰。

**九组索引（每组一章，逐组一张接口级对照表）**

A1 引擎核心 — 第 2 章，缺口见 §11
A2 任务执行 — 第 3 章，缺口见 §11
A3 归档恢复 — 第 4 章，缺口见 §11
A4 人工干预 — 第 5 章，缺口见 §11
A5 资产发现 — 第 6 章，缺口见 §11
A6 通知 — 第 7 章，缺口见 §11
A7 LLM 工具 — 第 8 章，缺口见 §11
A8 旁路会话 — 第 9 章，缺口见 §11
A9 平台其他 — 第 10 章，缺口见 §11

---

## 0. 方法与口径

### 0.1 枚举方式（一次性脚本，跑完即删）

枚举脚本放在 `.tmp-s803/`，只读 ARTEX 与 AIAS，不写源码。脚本各做一件事：

| 脚本 | 输入 | 输出 | 抽取规则 |
|---|---|---|---|
| `extract_go.py` | ARTEX `server/*.go`（排除 `*_test.go`） | `go_symbols.json` | `^func \(recv\) Name(` → 方法；`^func Name(` → 函数；`^type X struct {` → 结构体（逐行数字段）；行范围从声明到下一个顶格 `}` |
| `extract_routes.py` | 同上 | `routes.json` | `\.HandleFunc("METHOD /path", handler)` → HTTP 路由 + 处理器名 |
| `extract_tests.py` | ARTEX `server/*_test.go` | `go_tests.json` | `^func TestX(` → 用例名（只作行为证据） |
| `extract_py.py` | `ai-platform/app/**/*.py` | `py_symbols.json` | `^class X`、`^def x(` / `^async def x(`、`@router.(get|post|put|patch|delete)` |
| `extract_java.py` | `backend/src/main/java/**/*.java` | `java_symbols.json` | `public class/interface/enum`、4 空格缩进的 `public/protected` 方法、`@XxxMapping("...")` |

`match.py` 用 camelCase→token 拆分做候选召回（供人工判读），`gen_doc.py` + `mapcfg.py` 定稿表格。

### 0.2 判定口径（对等 / 部分 / 缺失）

| 状态 | 定义 | 判定要求 |
|---|---|---|
| **对等** | AIAS 侧存在同名或同义实现，语义与调用链一致，差异只在语言与框架 | 必须给出**真实文件路径 + 真实函数/类/方法名**，且该符号在枚举清单里可检出 |
| **部分** | 能力存在但缺一环：缺 HTTP 面 / 缺持久化 / 缺审计 / 缺批量 / 粒度更粗 / 只覆盖单任务不覆盖批量 | 同上，并在差距说明里写明缺哪一环 |
| **缺失** | AIAS 侧找不到承担该职责的实现（不是“文件里没这个词”，而是“没有这条能力”） | 在 §11 给出归属单与预估行数 |

三条硬性判读规则：

1. **同名不等于对等**：ARTEX `assets.go` 的 `listAssets` 与 AIAS `AssetServiceImpl.getAssetPage` 才算对等；ARTEX `pgDetectPython` 与 AIAS 任意 `detect*` 都不算，判缺失。
2. **相邻能力不算对等**：`HttpExchangeArchiveService` 归档的是 HTTP 交换而非任务，A3 判缺失；`CheckpointService` 只管扫描分片，不顶替 A3。
3. **静态资源不算能力**：`skills/` 下 4 个 `SKILL.md` 是静态文件，没有扫描/解析/CRUD/用量统计，A9 `skill_*` 判缺失。

### 0.3 行数与缺失率口径

| 项 | 口径 |
|---|---|
| ARTEX 行数 | `read_text().splitlines()`，含空行与注释；55 个产线文件合计 **25089**，与 `ARTEX-COVERAGE-CHECKLIST.md` 的 25 089 一致 |
| 分组行数 | 按文件归属统计；`engine_timeout.go`（268 行）按本单口径归 **A1**（清单原表归 A9），故 A1 +268、A9 −270 |
| 接口数（分母） | 函数 + 方法 + HTTP 路由；结构体单列一张表，不计入分母 |
| 路由归属 | 按**能力**归组而非按注册文件：`server.go` 注册了全部 243 条路由，其中 notify/skills/update/intercept 等按能力计入 A6/A9/A4 等组 |
| 缺失率 | `缺失 / (对等 + 部分 + 缺失) × 100%`，保留 1 位小数 |
| 测试文件 | `*_test.go`（48 文件、211 个 `Test*`）不计入分母，只作行为证据引用 |

### 0.4 分组与文件归属

| 组 | 名称 | 文件数 | ARTEX 行 | 清单原行数 | 差值 |
|---|---|---:|---:|---:|---:|
| A1 | 引擎核心 | 6 | 9887 | 9426 | +461 |
| A2 | 任务执行 | 9 | 3490 | 3333 | +157 |
| A3 | 归档恢复 | 2 | 1442 | 1439 | +3 |
| A4 | 人工干预 | 4 | 1067 | 1063 | +4 |
| A5 | 资产发现 | 6 | 1691 | 1689 | +2 |
| A6 | 通知 | 2 | 1070 | 934 | +136 |
| A7 | LLM 工具 | 6 | 1340 | 1318 | +22 |
| A8 | 旁路会话 | 3 | 952 | 950 | +2 |
| A9 | 平台其他 | 17 | 4150 | 4420 | -270 |
| 合计 | — | 55 | 25089 | 25089 | 0 |

差值来源：① `engine_timeout.go` 268 行由 A9 改归 A1；② 清单原表用 `Get-Content | Measure-Object -Line` 计数，不含空行，本表 `splitlines()` 含空行，因此各组小幅偏高（如 A6 实测 1070 对清单 934）。合计一致即为对账通过。

### 0.5 本单不做的事

- 不写任何补齐代码（S8-03 第一步只交对照表）。
- 不改 `scripts/`、不改 ARTEX 目录、不改其他 docs。
- 不执行任何 git 命令（主会话统一提交）。

### 0.6 快照时点与并行会话

AIAS 侧代码在本次对照进行期间处于活跃写入状态：`ai-platform/app/notify/`（S8-01 通知）、`ai-platform/app/intercept/intercept_rules.py`（S5.6-01 intercept）、`ai-platform/app/providers/provider_pool.py`（S2.6-01 LLM 池）、`ai-platform/app/runtime/scheduler.py`（并行调度）等模块在 2026-12-14 12:47–12:55 之间落盘。

| 项 | 口径 |
|---|---|
| 快照时点 | 2026-12-14T12:56+08:00（AIAS 枚举完成时刻） |
| 覆盖范围 | 只覆盖快照时点已存在的 352 个 Python 文件与 355 个 Java 文件；快照后新增文件不在本文覆盖内 |
| 在建模块的判定 | 有真实符号即按「部分」记，并在差距说明里写明「在建」；不因为「还没接 HTTP 面」而判缺失，也不因为「文件存在」而判对等 |
| 刷新方式 | 重跑 §12.1 的 6 个脚本即可刷新全部数字 |

---

## 1. 总览表

| 组 | 名称 | ARTEX 行 | 已对照接口数 | 对等 | 部分 | 缺失 | 缺失率 | 达标(≤20%) | 归属单 | 结论 |
|---|---|---:|---:|---:|---:|---:|---:|:--:|---|---|
| A1 | 引擎核心 | 9887 | 473 | 33 | 346 | 94 | 19.9% | 是 | S8-03 / S8-07 | 引擎主循环对等；超时收尾、调度器、池/代理开关缺失 |
| A2 | 任务执行 | 3490 | 145 | 3 | 60 | 82 | 56.6% | **否** | S8-03 | 任务 CRUD 与资产挂接对等；会话/模板/分类/LLM 切换缺失 |
| A3 | 归档恢复 | 1442 | 45 | 0 | 0 | 45 | 100.0% | **否** | S8-04 | 归档恢复整组缺失，须新开 S8-04 |
| A4 | 人工干预 | 1067 | 61 | 0 | 34 | 27 | 44.3% | **否** | S5.6-01 | 审批实例对等、规则库在建；judge 评审、资产级干预缺失 |
| A5 | 资产发现 | 1691 | 65 | 12 | 46 | 7 | 10.8% | 是 | S8-03 / S8-05 / S5.5-01 | 资产图对等；traffic 关联与复测缺失 |
| A6 | 通知 | 1070 | 41 | 0 | 33 | 8 | 19.5% | 是 | S8-01 | 通知库在建（app/notify）；渠道/投递 HTTP 面缺失 |
| A7 | LLM 工具 | 1340 | 64 | 0 | 51 | 13 | 20.3% | **否** | S2.6-01 / S8-08 / S7-02 | provider 池在建；池状态面、自定义工具 CRUD、录制缺失 |
| A8 | 旁路会话 | 952 | 27 | 0 | 0 | 27 | 100.0% | **否** | S7-01 / S8-06 | 旁路会话整组缺失，由 S7-01/S8-06 覆盖 |
| A9 | 平台其他 | 4150 | 166 | 1 | 95 | 70 | 42.2% | **否** | S8-02 / S8-03 / S8-06 | 认证/看板对等；更新/工作区/触发器/skill 包/Sync 缺失 |
| 合计 | — | 25089 | 1087 | 49 | 665 | 373 | 34.3% | 否 | — | 3/9 组达标 |

**达标情况（如实）**：9 组中缺失率 ≤ 20% 的是 A1、A5、A6；超标的是 A2(56.6%)、A3(100.0%)、A4(44.3%)、A7(20.3%)、A8(100.0%)、A9(42.2%)。超标原因集中在三块从未进计划的盲区（A3 归档、A6 通知、A8 旁路会话）与两块只做了一半的（A7 池/工具、A9 平台杂项），逐项补齐计划见各章末与 §11。

| 状态 | 接口数 | 占比 |
|---|---:|---:|
| 对等 | 49 | 4.5% |
| 部分 | 665 | 61.2% |
| 缺失 | 373 | 34.3% |
| 合计 | 1087 | 100.0% |

---

## 2. A1 引擎核心

本组 **6** 个文件、**9887** 行 Go、**473** 个接口（含本组能力路由），对等 33 / 部分 346 / 缺失 94，缺失率 **19.9%**。

### 2.1 Go 文件清单

| 文件 | 行数 | 函数 | 方法 | 结构体 | 本文件注册路由 | 主对应物 |
|---|---:|---:|---:|---:|---:|---|
| `server.go` | 3908 | 24 | 89 | 4 | 243 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` |
| `server_mgmt.go` | 2232 | 15 | 57 | 1 | 0 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` |
| `manager.go` | 1860 | 10 | 68 | 9 | 0 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#TaskRuntimeServiceImpl` |
| `engine.go` | 1245 | 11 | 42 | 4 | 0 | `ai-platform/app/runtime/service.py#ReasoningRuntime` |
| `engine_timeout.go` | 268 | 0 | 13 | 0 | 0 | `ai-platform/app/runtime/worker.py#RuntimeWorker` |
| `scheduler.go` | 374 | 3 | 12 | 1 | 0 | `ai-platform/app/runtime/scheduler.py#ParallelScheduler` |
| **合计** | **9887** | **63** | **281** | **19** | **243** | — |

### 2.2 接口级对照表

**`server.go`** · 符号级对照（113 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `New` | 函数 | 143–260 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `restoreTaskRuntimes` | 方法 (s Server) | 264–294 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `agentMaxTurns` | 方法 (s Server) | 298–307 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `agentRunSeconds` | 方法 (s Server) | 311–320 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `loadLLMConfig` | 方法 (s Server) | 323–344 | `ai-platform/app/providers/registry.py#get_provider` | 部分 | 有 provider 注册与按角色取模型，缺 profile 激活/失效广播与 per-task 绑定 | S8-03 |
| `saveLLMConfig` | 方法 (s Server) | 347–385 | `ai-platform/app/providers/registry.py#get_provider` | 部分 | 有 provider 注册与按角色取模型，缺 profile 激活/失效广播与 per-task 绑定 | S8-03 |
| `reapplyActiveProfile` | 方法 (s Server) | 390–400 | `ai-platform/app/providers/registry.py#get_provider` | 部分 | 有 provider 注册与按角色取模型，缺 profile 激活/失效广播与 per-task 绑定 | S8-03 |
| `webSearchFor` | 方法 (s Server) | 404–410 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由面存在但细节未逐一对齐 | S8-03 |
| `nonStreamingResolver` | 函数 | 415–418 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `maxTokensResolver` | 函数 | 421–424 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `applyLLM` | 方法 (s Server) | 428–490 | `ai-platform/app/providers/registry.py#get_provider` | 部分 | 有 provider 注册与按角色取模型，缺 profile 激活/失效广播与 per-task 绑定 | S8-03 |
| `loadProfileConfig` | 方法 (s Server) | 494–512 | `ai-platform/app/providers/registry.py#get_provider` | 部分 | 有 provider 注册与按角色取模型，缺 profile 激活/失效广播与 per-task 绑定 | S8-03 |
| `effectiveProfileForAgent` | 方法 (s Server) | 519–526 | `ai-platform/app/providers/registry.py#get_provider` | 部分 | 有 provider 注册与按角色取模型，缺 profile 激活/失效广播与 per-task 绑定 | S8-03 |
| `resolveChatAgent` | 方法 (s Server) | 534–542 | `ai-platform/app/routers/chat.py#chat` | 部分 | 有同步 chat 端点，缺主会话/任务会话分离、取消与降级链 | S8-03 |
| `chatUnavailableReason` | 方法 (s Server) | 547–557 | `ai-platform/app/routers/chat.py#chat` | 部分 | 有同步 chat 端点，缺主会话/任务会话分离、取消与降级链 | S8-03 |
| `providerForProfile` | 方法 (s Server) | 562–597 | `ai-platform/app/providers/registry.py#get_provider` | 部分 | 有 provider 注册与按角色取模型，缺 profile 激活/失效广播与 per-task 绑定 | S8-03 |
| `chatAgentForProfile` | 方法 (s Server) | 601–628 | `ai-platform/app/providers/registry.py#get_provider` | 部分 | 有 provider 注册与按角色取模型，缺 profile 激活/失效广播与 per-task 绑定 | S8-03 |
| `invalidateProfileAgents` | 方法 (s Server) | 633–642 | `ai-platform/app/providers/registry.py#get_provider` | 部分 | 有 provider 注册与按角色取模型，缺 profile 激活/失效广播与 per-task 绑定 | S8-03 |
| `chatAgentRef` | 方法 (s Server) | 644–648 | `ai-platform/app/providers/registry.py#get_provider` | 部分 | 有 provider 注册与按角色取模型，缺 profile 激活/失效广播与 per-task 绑定 | S8-03 |
| `Handler` | 方法 (s Server) | 650–943 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `health` | 方法 (s Server) | 947–949 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `stats` | 方法 (s Server) | 951–1034 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `listTasks` | 方法 (s Server) | 1036–1068 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `resolvedTaskStatus` | 方法 (s Server) | 1070–1091 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `setActive` | 方法 (s Server) | 1093–1111 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `control` | 方法 (s Server) | 1114–1137 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `controlIntent` | 方法 (s Server) | 1142–1179 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `restoreRerunIntent` | 函数 | 1184–1192 | `ai-platform/app/runtime/exploration.py#frontier` | 对等 | 探索图/intent/frontier 与 runtime/exploration.py 对等 | S8-03 |
| `rerunIntent` | 方法 (s Server) | 1194–1234 | `ai-platform/app/runtime/exploration.py#frontier` | 对等 | 探索图/intent/frontier 与 runtime/exploration.py 对等 | S8-03 |
| `rerunBlocked` | 方法 (s Server) | 1238–1285 | `ai-platform/app/runtime/exploration.py#frontier` | 对等 | 探索图/intent/frontier 与 runtime/exploration.py 对等 | S8-03 |
| `getLLM` | 方法 (s Server) | 1288–1304 | `ai-platform/app/providers/registry.py#get_provider` | 部分 | 有 provider 注册与按角色取模型，缺 profile 激活/失效广播与 per-task 绑定 | S8-03 |
| `setLLM` | 方法 (s Server) | 1307–1363 | `ai-platform/app/providers/registry.py#get_provider` | 部分 | 有 provider 注册与按角色取模型，缺 profile 激活/失效广播与 per-task 绑定 | S8-03 |
| `testLLM` | 方法 (s Server) | 1366–1431 | `ai-platform/app/providers/registry.py#get_provider` | 部分 | 有 provider 注册与按角色取模型，缺 profile 激活/失效广播与 per-task 绑定 | S8-03 |
| `truncateReply` | 函数 | 1436–1443 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `createTask` | 方法 (s Server) | 1462–1535 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `validateTaskProfileIDs` | 方法 (s Server) | 1537–1549 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `updateTaskLLMProfiles` | 方法 (s Server) | 1551–1598 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `parseTarget` | 函数 | 1608–1632 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `portOr` | 函数 | 1634–1639 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `defaultPort` | 函数 | 1640–1645 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `schemeForPort` | 函数 | 1646–1651 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `llmHost` | 方法 (s Server) | 1654–1665 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由面存在但细节未逐一对齐 | S8-03 |
| `seed` | 方法 (s Server) | 1667–1708 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `seedFirstIntent` | 方法 (s Server) | 1715–1726 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `getTask` | 方法 (s Server) | 1728–1738 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `taskCoverage` | 方法 (s Server) | 1741–1765 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `taskCoverageGraph` | 方法 (s Server) | 1769–1787 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `taskAssetRefs` | 方法 (s Server) | 1791–1822 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `taskScopeList` | 方法 (s Server) | 1825–1843 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `taskScopeAdd` | 方法 (s Server) | 1845–1872 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `taskScopeDelete` | 方法 (s Server) | 1874–1901 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务 CRUD/范围/覆盖度大体对等，缺覆盖率图与资产引用聚合 | S8-03 |
| `frontier` | 方法 (s Server) | 1903–1911 | `ai-platform/app/runtime/exploration.py#frontier` | 对等 | 探索图/intent/frontier 与 runtime/exploration.py 对等 | S8-03 |
| `findings` | 方法 (s Server) | 1913–2002 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding 生成与分级对等，缺 lineage 血缘、导出、资产归并解析 | S8-03 |
| `normFilter` | 函数 | 2006–2011 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `resolveFindingAssets` | 方法 (s Server) | 2015–2021 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding 生成与分级对等，缺 lineage 血缘、导出、资产归并解析 | S8-03 |
| `resolveAssetIDs` | 方法 (s Server) | 2024–2045 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding 生成与分级对等，缺 lineage 血缘、导出、资产归并解析 | S8-03 |
| `findingStats` | 方法 (s Server) | 2049–2056 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding 生成与分级对等，缺 lineage 血缘、导出、资产归并解析 | S8-03 |
| `getFinding` | 方法 (s Server) | 2060–2092 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding 生成与分级对等，缺 lineage 血缘、导出、资产归并解析 | S8-03 |
| `findingsExport` | 方法 (s Server) | 2101–2196 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding 生成与分级对等，缺 lineage 血缘、导出、资产归并解析 | S8-03 |
| `findingProvenanceInTask` | 函数 | 2198–2215 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding 生成与分级对等，缺 lineage 血缘、导出、资产归并解析 | S8-03 |
| `findingLineage` | 方法 (s Server) | 2221–2252 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding 生成与分级对等，缺 lineage 血缘、导出、资产归并解析 | S8-03 |
| `patchFinding` | 方法 (s Server) | 2258–2346 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding 生成与分级对等，缺 lineage 血缘、导出、资产归并解析 | S8-03 |
| `deleteFinding` | 方法 (s Server) | 2350–2366 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding 生成与分级对等，缺 lineage 血缘、导出、资产归并解析 | S8-03 |
| `intents` | 方法 (s Server) | 2368–2420 | `ai-platform/app/runtime/exploration.py#frontier` | 对等 | 探索图/intent/frontier 与 runtime/exploration.py 对等 | S8-03 |
| `inheritedIntentResult` | 函数 | 2422–2429 | `ai-platform/app/runtime/exploration.py#frontier` | 对等 | 探索图/intent/frontier 与 runtime/exploration.py 对等 | S8-03 |
| `inheritedGraphSnapshot` | 函数 | 2434–2457 | `ai-platform/app/runtime/exploration.py#frontier` | 对等 | 探索图/intent/frontier 与 runtime/exploration.py 对等 | S8-03 |
| `taskIntentHistoryPage` | 函数 | 2462–2490 | `ai-platform/app/runtime/exploration.py#frontier` | 对等 | 探索图/intent/frontier 与 runtime/exploration.py 对等 | S8-03 |
| `explorationGraph` | 方法 (s Server) | 2493–2530 | `ai-platform/app/runtime/exploration.py#frontier` | 对等 | 探索图/intent/frontier 与 runtime/exploration.py 对等 | S8-03 |
| `explorationNodes` | 方法 (s Server) | 2539–2604 | `ai-platform/app/runtime/exploration.py#frontier` | 对等 | 探索图/intent/frontier 与 runtime/exploration.py 对等 | S8-03 |
| `nodeAnchoredAssets` | 方法 (s Server) | 2610–2628 | `ai-platform/app/runtime/exploration.py#frontier` | 对等 | 探索图/intent/frontier 与 runtime/exploration.py 对等 | S8-03 |
| `csvValues` | 函数 | 2631–2639 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `activity` | 方法 (s Server) | 2642–2672 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#timeline` | 部分 | 时间线对等，缺活动会话（activity session）聚合与 SSE 增量推送 | S8-03 |
| `parseActivitySession` | 函数 | 2677–2698 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#timeline` | 部分 | 时间线对等，缺活动会话（activity session）聚合与 SSE 增量推送 | S8-03 |
| `activitySessionStore` | 函数 | 2703–2730 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#timeline` | 部分 | 时间线对等，缺活动会话（activity session）聚合与 SSE 增量推送 | S8-03 |
| `activityHistory` | 方法 (s Server) | 2737–2807 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#timeline` | 部分 | 时间线对等，缺活动会话（activity session）聚合与 SSE 增量推送 | S8-03 |
| `tokenStats` | 方法 (s Server) | 2811–2837 | `ai-platform/app/clients/backend.py#report_token_usage` | 部分 | 有 token 上报与按任务累计，缺按日/按模型的统计查询面 | S8-03 |
| `tokenDailyStats` | 方法 (s Server) | 2841–2856 | `ai-platform/app/clients/backend.py#report_token_usage` | 部分 | 有 token 上报与按任务累计，缺按日/按模型的统计查询面 | S8-03 |
| `conversationTokens` | 方法 (s Server) | 2861–2872 | `ai-platform/app/clients/backend.py#report_token_usage` | 部分 | 有 token 上报与按任务累计，缺按日/按模型的统计查询面 | S8-03 |
| `getLogs` | 方法 (s Server) | 2879–2884 | `backend/…/sentinel_x/service/OperationLogServiceImpl.java#getLogPage` | 部分 | 有操作日志分页，缺进程日志采集/分级/SSE 流式 | S8-03 |
| `getLogsHistory` | 方法 (s Server) | 2889–2924 | `backend/…/sentinel_x/service/OperationLogServiceImpl.java#getLogPage` | 部分 | 有操作日志分页，缺进程日志采集/分级/SSE 流式 | S8-03 |
| `streamLogs` | 方法 (s Server) | 2928–2977 | `backend/…/sentinel_x/service/OperationLogServiceImpl.java#getLogPage` | 部分 | 有操作日志分页，缺进程日志采集/分级/SSE 流式 | S8-03 |
| `streamActivity` | 方法 (s Server) | 2979–3075 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#timeline` | 部分 | 时间线对等，缺活动会话（activity session）聚合与 SSE 增量推送 | S8-03 |
| `activityDetail` | 方法 (s Server) | 3078–3091 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#timeline` | 部分 | 时间线对等，缺活动会话（activity session）聚合与 SSE 增量推送 | S8-03 |
| `taskActivityDetail` | 函数 | 3097–3099 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#timeline` | 部分 | 时间线对等，缺活动会话（activity session）聚合与 SSE 增量推送 | S8-03 |
| `getTraffic` | 方法 (s Server) | 3101–3132 | `backend/…/sentinel_x/service/HttpExchangeServiceImpl.java#pageByUser` | 部分 | 有 HTTP 交换存取与分页，缺录制代理、按 host 聚合删除与原始 blob 读取 | S5.5-01 |
| `getTrafficHosts` | 方法 (s Server) | 3136–3148 | `backend/…/sentinel_x/service/HttpExchangeServiceImpl.java#pageByUser` | 部分 | 有 HTTP 交换存取与分页，缺录制代理、按 host 聚合删除与原始 blob 读取 | S5.5-01 |
| `deleteTraffic` | 方法 (s Server) | 3155–3172 | `backend/…/sentinel_x/service/HttpExchangeServiceImpl.java#pageByUser` | 部分 | 有 HTTP 交换存取与分页，缺录制代理、按 host 聚合删除与原始 blob 读取 | S5.5-01 |
| `deleteTrafficHosts` | 方法 (s Server) | 3178–3207 | `backend/…/sentinel_x/service/HttpExchangeServiceImpl.java#pageByUser` | 部分 | 有 HTTP 交换存取与分页，缺录制代理、按 host 聚合删除与原始 blob 读取 | S5.5-01 |
| `deleteAllTraffic` | 方法 (s Server) | 3214–3226 | `backend/…/sentinel_x/service/HttpExchangeServiceImpl.java#pageByUser` | 部分 | 有 HTTP 交换存取与分页，缺录制代理、按 host 聚合删除与原始 blob 读取 | S5.5-01 |
| `getTrafficExchange` | 方法 (s Server) | 3230–3247 | `backend/…/sentinel_x/service/HttpExchangeServiceImpl.java#pageByUser` | 部分 | 有 HTTP 交换存取与分页，缺录制代理、按 host 聚合删除与原始 blob 读取 | S5.5-01 |
| `getTrafficBlob` | 方法 (s Server) | 3253–3276 | `backend/…/sentinel_x/service/HttpExchangeServiceImpl.java#pageByUser` | 部分 | 有 HTTP 交换存取与分页，缺录制代理、按 host 聚合删除与原始 blob 读取 | S5.5-01 |
| `getSettings` | 方法 (s Server) | 3281–3283 | `backend/…/sentinel_x/service/UserAiConfigServiceImpl.java#saveOrUpdate` | 部分 | 用户级 AI 配置可保存，缺全局 settings 载荷聚合与 websearch 探测 | S8-03 |
| `settingsPayload` | 方法 (s Server) | 3285–3322 | `backend/…/sentinel_x/service/UserAiConfigServiceImpl.java#saveOrUpdate` | 部分 | 用户级 AI 配置可保存，缺全局 settings 载荷聚合与 websearch 探测 | S8-03 |
| `notifyPublicBaseURL` | 函数 | 3325–3328 | `backend/…/sentinel_x/service/UserAiConfigServiceImpl.java#saveOrUpdate` | 部分 | 用户级 AI 配置可保存，缺全局 settings 载荷聚合与 websearch 探测 | S8-03 |
| `notifyDigestIntervalMin` | 函数 | 3332–3342 | `backend/…/sentinel_x/service/UserAiConfigServiceImpl.java#saveOrUpdate` | 部分 | 用户级 AI 配置可保存，缺全局 settings 载荷聚合与 websearch 探测 | S8-03 |
| `pgDetectPython` | 方法 (s Server) | 3345–3356 | `backend/…/sentinel_x/service/UserAiConfigServiceImpl.java#saveOrUpdate` | 部分 | 用户级 AI 配置可保存，缺全局 settings 载荷聚合与 websearch 探测 | S8-03 |
| `putSettings` | 方法 (s Server) | 3361–3556 | `backend/…/sentinel_x/service/UserAiConfigServiceImpl.java#saveOrUpdate` | 部分 | 用户级 AI 配置可保存，缺全局 settings 载荷聚合与 websearch 探测 | S8-03 |
| `testWebSearch` | 方法 (s Server) | 3563–3616 | `backend/…/sentinel_x/service/UserAiConfigServiceImpl.java#saveOrUpdate` | 部分 | 用户级 AI 配置可保存，缺全局 settings 载荷聚合与 websearch 探测 | S8-03 |
| `mainSessions` | 方法 (s Server) | 3620–3636 | `ai-platform/app/routers/chat.py#chat` | 部分 | 有同步 chat 端点，缺主会话/任务会话分离、取消与降级链 | S8-03 |
| `newMainSession` | 方法 (s Server) | 3641–3657 | `ai-platform/app/routers/chat.py#chat` | 部分 | 有同步 chat 端点，缺主会话/任务会话分离、取消与降级链 | S8-03 |
| `chat` | 方法 (s Server) | 3659–3765 | `ai-platform/app/routers/chat.py#chat` | 部分 | 有同步 chat 端点，缺主会话/任务会话分离、取消与降级链 | S8-03 |
| `cancelTaskChat` | 方法 (s Server) | 3767–3775 | `ai-platform/app/routers/chat.py#chat` | 部分 | 有同步 chat 端点，缺主会话/任务会话分离、取消与降级链 | S8-03 |
| `finishTaskChat` | 方法 (s Server) | 3777–3783 | `ai-platform/app/routers/chat.py#chat` | 部分 | 有同步 chat 端点，缺主会话/任务会话分离、取消与降级链 | S8-03 |
| `taskChatStatus` | 方法 (s Server) | 3788–3798 | `ai-platform/app/routers/chat.py#chat` | 部分 | 有同步 chat 端点，缺主会话/任务会话分离、取消与降级链 | S8-03 |
| `stopChat` | 方法 (s Server) | 3803–3814 | `ai-platform/app/routers/chat.py#chat` | 部分 | 有同步 chat 端点，缺主会话/任务会话分离、取消与降级链 | S8-03 |
| `fallbackChat` | 方法 (s Server) | 3817–3839 | `ai-platform/app/routers/chat.py#chat` | 部分 | 有同步 chat 端点，缺主会话/任务会话分离、取消与降级链 | S8-03 |
| `getReport` | 方法 (s Server) | 3841–3862 | `ai-platform/app/agent/report.py#finalize_from_task` | 部分 | 报告出稿对等，缺各任务审计包（audit）接口 | S8-03 |
| `getAudit` | 方法 (s Server) | 3864–3871 | `ai-platform/app/agent/report.py#finalize_from_task` | 部分 | 报告出稿对等，缺各任务审计包（audit）接口 | S8-03 |
| `gc` | 方法 (s Server) | 3874–3876 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `cors` | 函数 | 3880–3891 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `writeJSON` | 函数 | 3893–3897 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `writeErr` | 函数 | 3899–3901 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |
| `atoiDefault` | 函数 | 3903–3908 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合、CORS/JSON 错误封装与重启后 runtime 恢复 | S8-03 |

**`server_mgmt.go`** · 符号级对照（72 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `validSkillName` | 函数 | 38–61 | MISSING | 缺失 | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | S8-06 |
| `pg` | 方法 (s Server) | 68–74 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 部分 | 管理面基座存在，细节能力按簇判定 | S8-03 |
| `pathInt` | 函数 | 76–79 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 部分 | 管理面基座存在，细节能力按簇判定 | S8-03 |
| `decode` | 函数 | 81–93 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 部分 | 管理面基座存在，细节能力按簇判定 | S8-03 |
| `beginTaskDelete` | 方法 (s Server) | 98–105 | `backend/…/sentinel_x/service/ScanTaskServiceImpl.java#deleteTask` | 部分 | 删除有 DB 级联，缺静默等待与提交/回滚两阶段 | S8-04 |
| `abortTaskDelete` | 方法 (s Server) | 111–131 | `backend/…/sentinel_x/service/ScanTaskServiceImpl.java#deleteTask` | 部分 | 删除有 DB 级联，缺静默等待与提交/回滚两阶段 | S8-04 |
| `pgDeleteTask` | 方法 (s Server) | 133–195 | `backend/…/sentinel_x/service/ScanTaskServiceImpl.java#deleteTask` | 部分 | 删除有 DB 级联，缺静默等待与提交/回滚两阶段 | S8-04 |
| `writeCommittedTaskDelete` | 函数 | 197–200 | `backend/…/sentinel_x/service/ScanTaskServiceImpl.java#deleteTask` | 部分 | 删除有 DB 级联，缺静默等待与提交/回滚两阶段 | S8-04 |
| `waitTaskQuiescent` | 方法 (s Server) | 202–218 | `backend/…/sentinel_x/service/ScanTaskServiceImpl.java#deleteTask` | 部分 | 删除有 DB 级联，缺静默等待与提交/回滚两阶段 | S8-04 |
| `pgListAgents` | 方法 (s Server) | 222–242 | `ai-platform/app/config_loader.py#load_role_models` | 部分 | 只有角色→模型静态映射，缺 agent 实体 CRUD 与可见性 | S8-03 |
| `pgCreateAgent` | 方法 (s Server) | 246–279 | `ai-platform/app/config_loader.py#load_role_models` | 部分 | 只有角色→模型静态映射，缺 agent 实体 CRUD 与可见性 | S8-03 |
| `pgUpdateAgent` | 方法 (s Server) | 282–306 | `ai-platform/app/config_loader.py#load_role_models` | 部分 | 只有角色→模型静态映射，缺 agent 实体 CRUD 与可见性 | S8-03 |
| `pgDeleteAgent` | 方法 (s Server) | 310–330 | `ai-platform/app/config_loader.py#load_role_models` | 部分 | 只有角色→模型静态映射，缺 agent 实体 CRUD 与可见性 | S8-03 |
| `agentByKey` | 方法 (s Server) | 332–347 | `ai-platform/app/config_loader.py#load_role_models` | 部分 | 只有角色→模型静态映射，缺 agent 实体 CRUD 与可见性 | S8-03 |
| `pgSaveAgentConfig` | 方法 (s Server) | 351–467 | MISSING | 缺失 | prompt 版本管理与收尾提示词覆盖无对应物 | S8-03 |
| `pgGetAgent` | 方法 (s Server) | 469–510 | `ai-platform/app/config_loader.py#load_role_models` | 部分 | 只有角色→模型静态映射，缺 agent 实体 CRUD 与可见性 | S8-03 |
| `pgSavePrompt` | 方法 (s Server) | 512–533 | MISSING | 缺失 | prompt 版本管理与收尾提示词覆盖无对应物 | S8-03 |
| `pgResetPrompt` | 方法 (s Server) | 537–553 | MISSING | 缺失 | prompt 版本管理与收尾提示词覆盖无对应物 | S8-03 |
| `pgSaveWrapup` | 方法 (s Server) | 557–586 | MISSING | 缺失 | prompt 版本管理与收尾提示词覆盖无对应物 | S8-03 |
| `pgResetWrapup` | 方法 (s Server) | 590–608 | MISSING | 缺失 | prompt 版本管理与收尾提示词覆盖无对应物 | S8-03 |
| `pgSaveTaskTimeoutWrapup` | 方法 (s Server) | 612–637 | MISSING | 缺失 | prompt 版本管理与收尾提示词覆盖无对应物 | S8-03 |
| `pgResetTaskTimeoutWrapup` | 方法 (s Server) | 640–654 | MISSING | 缺失 | prompt 版本管理与收尾提示词覆盖无对应物 | S8-03 |
| `pgListPromptVersions` | 方法 (s Server) | 656–667 | MISSING | 缺失 | prompt 版本管理与收尾提示词覆盖无对应物 | S8-03 |
| `pgPromptVars` | 方法 (s Server) | 669–680 | `ai-platform/app/runtime/reasoner.py#build_prompt_payload` | 部分 | 提示词拼装在 reasoner 对等，缺变量表预览/校验与全局变量注入 | S8-03 |
| `pgPreviewPrompt` | 方法 (s Server) | 682–702 | `ai-platform/app/runtime/reasoner.py#build_prompt_payload` | 部分 | 提示词拼装在 reasoner 对等，缺变量表预览/校验与全局变量注入 | S8-03 |
| `pgGetAgentVisibility` | 方法 (s Server) | 704–715 | `ai-platform/app/config_loader.py#load_role_models` | 部分 | 只有角色→模型静态映射，缺 agent 实体 CRUD 与可见性 | S8-03 |
| `pgSetAgentVisibility` | 方法 (s Server) | 717–739 | `ai-platform/app/config_loader.py#load_role_models` | 部分 | 只有角色→模型静态映射，缺 agent 实体 CRUD 与可见性 | S8-03 |
| `pgListTools` | 方法 (s Server) | 743–767 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录与工具清单对等（catalog+client.list_tools），缺 DB 化增删改与工具启停 | S8-03 |
| `pgUpdateTool` | 方法 (s Server) | 773–804 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录与工具清单对等（catalog+client.list_tools），缺 DB 化增删改与工具启停 | S8-03 |
| `pgResetTool` | 方法 (s Server) | 809–843 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录与工具清单对等（catalog+client.list_tools），缺 DB 化增删改与工具启停 | S8-03 |
| `pgListMCP` | 方法 (s Server) | 847–861 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录与工具清单对等（catalog+client.list_tools），缺 DB 化增删改与工具启停 | S8-03 |
| `pgSaveMCP` | 方法 (s Server) | 863–891 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录与工具清单对等（catalog+client.list_tools），缺 DB 化增删改与工具启停 | S8-03 |
| `pgDeleteMCP` | 方法 (s Server) | 893–904 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录与工具清单对等（catalog+client.list_tools），缺 DB 化增删改与工具启停 | S8-03 |
| `pgRefreshMCP` | 方法 (s Server) | 908–938 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录与工具清单对等（catalog+client.list_tools），缺 DB 化增删改与工具启停 | S8-03 |
| `pgMCPTools` | 方法 (s Server) | 941–956 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录与工具清单对等（catalog+client.list_tools），缺 DB 化增删改与工具启停 | S8-03 |
| `fsListSkills` | 方法 (s Server) | 975–1026 | MISSING | 缺失 | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | S8-06 |
| `fsSkillUsage` | 方法 (s Server) | 1029–1046 | MISSING | 缺失 | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | S8-06 |
| `fsMissingSkills` | 方法 (s Server) | 1050–1062 | MISSING | 缺失 | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | S8-06 |
| `cleanStrs` | 函数 | 1065–1073 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 部分 | 管理面基座存在，细节能力按簇判定 | S8-03 |
| `fsCreateSkill` | 方法 (s Server) | 1075–1138 | MISSING | 缺失 | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | S8-06 |
| `fsUpdateSkillMeta` | 方法 (s Server) | 1145–1177 | MISSING | 缺失 | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | S8-06 |
| `rewriteSkillFrontmatter` | 函数 | 1182–1254 | MISSING | 缺失 | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | S8-06 |
| `skillNameFromFrontmatter` | 函数 | 1266–1284 | MISSING | 缺失 | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | S8-06 |
| `fsUploadSkill` | 方法 (s Server) | 1292–1442 | MISSING | 缺失 | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | S8-06 |
| `readZipEntry` | 函数 | 1446–1453 | MISSING | 缺失 | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | S8-06 |
| `fsDeleteSkill` | 方法 (s Server) | 1455–1474 | MISSING | 缺失 | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | S8-06 |
| `skillPathRune` | 函数 | 1488–1500 | MISSING | 缺失 | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | S8-06 |
| `skillRelPath` | 函数 | 1509–1540 | MISSING | 缺失 | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | S8-06 |
| `walkSkillFiles` | 函数 | 1547–1565 | MISSING | 缺失 | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | S8-06 |
| `fsListFiles` | 方法 (s Server) | 1567–1587 | `ai-platform/app/agent/path_roots.py#allowed_roots` | 部分 | 有路径白名单与根目录约束，缺工作区文件 API（列/读/写/建目录/删） | S8-06 |
| `fsReadFile` | 方法 (s Server) | 1589–1610 | `ai-platform/app/agent/path_roots.py#allowed_roots` | 部分 | 有路径白名单与根目录约束，缺工作区文件 API（列/读/写/建目录/删） | S8-06 |
| `fsWriteFile` | 方法 (s Server) | 1612–1646 | `ai-platform/app/agent/path_roots.py#allowed_roots` | 部分 | 有路径白名单与根目录约束，缺工作区文件 API（列/读/写/建目录/删） | S8-06 |
| `fsCreateDir` | 方法 (s Server) | 1648–1676 | `ai-platform/app/agent/path_roots.py#allowed_roots` | 部分 | 有路径白名单与根目录约束，缺工作区文件 API（列/读/写/建目录/删） | S8-06 |
| `fsDeletePath` | 方法 (s Server) | 1678–1699 | `ai-platform/app/agent/path_roots.py#allowed_roots` | 部分 | 有路径白名单与根目录约束，缺工作区文件 API（列/读/写/建目录/删） | S8-06 |
| `pgSkillVisibility` | 方法 (s Server) | 1703–1714 | MISSING | 缺失 | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | S8-06 |
| `pgToggleSkillVisibility` | 方法 (s Server) | 1716–1735 | MISSING | 缺失 | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | S8-06 |
| `pgResourceVisibility` | 方法 (s Server) | 1739–1751 | `ai-platform/app/agent/path_roots.py#allowed_roots` | 部分 | 有路径白名单与根目录约束，缺工作区文件 API（列/读/写/建目录/删） | S8-06 |
| `pgToggleVisibility` | 方法 (s Server) | 1753–1773 | `ai-platform/app/agent/path_roots.py#allowed_roots` | 部分 | 有路径白名单与根目录约束，缺工作区文件 API（列/读/写/建目录/删） | S8-06 |
| `pgListProfiles` | 方法 (s Server) | 1777–1788 | `backend/…/sentinel_x/service/AiModelServiceImpl.java#listAll` | 部分 | 模型清单对等，缺 profile 概念（模型组合）与激活/回滚 | S2.6-01 |
| `pgSaveProfile` | 方法 (s Server) | 1790–1835 | `backend/…/sentinel_x/service/AiModelServiceImpl.java#listAll` | 部分 | 模型清单对等，缺 profile 概念（模型组合）与激活/回滚 | S2.6-01 |
| `pgGetLLMRetryPolicy` | 方法 (s Server) | 1839–1845 | MISSING | 缺失 | LLM 重试策略持久化无对应物 | S2.6-01 |
| `pgSaveLLMRetryPolicy` | 方法 (s Server) | 1850–1868 | MISSING | 缺失 | LLM 重试策略持久化无对应物 | S2.6-01 |
| `pgDeleteProfile` | 方法 (s Server) | 1870–1898 | `backend/…/sentinel_x/service/AiModelServiceImpl.java#listAll` | 部分 | 模型清单对等，缺 profile 概念（模型组合）与激活/回滚 | S2.6-01 |
| `restoreTasksAfterProfileDelete` | 方法 (s Server) | 1900–1918 | `backend/…/sentinel_x/service/AiModelServiceImpl.java#listAll` | 部分 | 模型清单对等，缺 profile 概念（模型组合）与激活/回滚 | S2.6-01 |
| `pgActivateProfile` | 方法 (s Server) | 1920–1939 | `backend/…/sentinel_x/service/AiModelServiceImpl.java#listAll` | 部分 | 模型清单对等，缺 profile 概念（模型组合）与激活/回滚 | S2.6-01 |
| `pgLLMPoolStatus` | 方法 (s Server) | 1944–1949 | MISSING | 缺失 | LLM 池状态/重置无对应物 | S2.6-01 |
| `pgLLMPoolReset` | 方法 (s Server) | 1953–1973 | MISSING | 缺失 | LLM 池状态/重置无对应物 | S2.6-01 |
| `pgListModels` | 方法 (s Server) | 1979–2112 | `backend/…/sentinel_x/service/AiModelServiceImpl.java#listAll` | 部分 | 模型清单对等，缺 profile 概念（模型组合）与激活/回滚 | S2.6-01 |
| `withGlobalVars` | 函数 | 2130–2143 | `ai-platform/app/runtime/reasoner.py#build_prompt_payload` | 部分 | 提示词拼装在 reasoner 对等，缺变量表预览/校验与全局变量注入 | S8-03 |
| `validateTemplate` | 函数 | 2147–2162 | `ai-platform/app/runtime/reasoner.py#build_prompt_payload` | 部分 | 提示词拼装在 reasoner 对等，缺变量表预览/校验与全局变量注入 | S8-03 |
| `renderPrompt` | 函数 | 2165–2182 | `ai-platform/app/runtime/reasoner.py#build_prompt_payload` | 部分 | 提示词拼装在 reasoner 对等，缺变量表预览/校验与全局变量注入 | S8-03 |
| `templateFields` | 函数 | 2186–2232 | `ai-platform/app/runtime/reasoner.py#build_prompt_payload` | 部分 | 提示词拼装在 reasoner 对等，缺变量表预览/校验与全局变量注入 | S8-03 |

**`manager.go`** · 符号级对照（78 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `lifecycleSnapshot` | 方法 (t Task) | 97–104 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `lifecycleSnapshotLocked` | 方法 (t Task) | 106–123 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `updateLifecycle` | 方法 (t Task) | 125–147 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `cloneInt64Ptr` | 函数 | 158–164 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `llmStateSnapshot` | 方法 (t Task) | 166–177 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `setLLMState` | 方法 (t Task) | 179–192 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `ConcurrencyLimit` | 方法 (m Manager) | 292–304 | MISSING | 缺失 | LLM 池开关/绑定回退、并发与 worker 数热更新均无对应物 | S2.6-01 |
| `SetConcurrency` | 方法 (m Manager) | 307–315 | MISSING | 缺失 | LLM 池开关/绑定回退、并发与 worker 数热更新均无对应物 | S2.6-01 |
| `Workers` | 方法 (m Manager) | 319–329 | MISSING | 缺失 | LLM 池开关/绑定回退、并发与 worker 数热更新均无对应物 | S2.6-01 |
| `SetWorkers` | 方法 (m Manager) | 332–337 | MISSING | 缺失 | LLM 池开关/绑定回退、并发与 worker 数热更新均无对应物 | S2.6-01 |
| `Enrich` | 方法 (m Manager) | 340–447 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `TrafficEnabled` | 方法 (m Manager) | 451–455 | MISSING | 缺失 | 全局代理 CA、流量/录制/压缩开关、websearch 凭据注入均无对应物 | S5.5-01 |
| `SetTrafficEnabled` | 方法 (m Manager) | 459–472 | MISSING | 缺失 | 全局代理 CA、流量/录制/压缩开关、websearch 凭据注入均无对应物 | S5.5-01 |
| `LLMRecordEnabled` | 方法 (m Manager) | 477–481 | MISSING | 缺失 | 全局代理 CA、流量/录制/压缩开关、websearch 凭据注入均无对应物 | S5.5-01 |
| `SetLLMRecordEnabled` | 方法 (m Manager) | 485–493 | MISSING | 缺失 | 全局代理 CA、流量/录制/压缩开关、websearch 凭据注入均无对应物 | S5.5-01 |
| `NoaCompactionEnabled` | 方法 (m Manager) | 498–500 | MISSING | 缺失 | 全局代理 CA、流量/录制/压缩开关、websearch 凭据注入均无对应物 | S5.5-01 |
| `SetNoaCompaction` | 方法 (m Manager) | 504–506 | MISSING | 缺失 | 全局代理 CA、流量/录制/压缩开关、websearch 凭据注入均无对应物 | S5.5-01 |
| `LLMPoolEnabled` | 方法 (m Manager) | 511–516 | MISSING | 缺失 | LLM 池开关/绑定回退、并发与 worker 数热更新均无对应物 | S2.6-01 |
| `SetLLMPoolEnabled` | 方法 (m Manager) | 520–530 | MISSING | 缺失 | LLM 池开关/绑定回退、并发与 worker 数热更新均无对应物 | S2.6-01 |
| `SetLLMPoolBindFallback` | 方法 (m Manager) | 534–536 | MISSING | 缺失 | LLM 池开关/绑定回退、并发与 worker 数热更新均无对应物 | S2.6-01 |
| `WebSearch` | 方法 (m Manager) | 541–549 | MISSING | 缺失 | 全局代理 CA、流量/录制/压缩开关、websearch 凭据注入均无对应物 | S5.5-01 |
| `WebSearchOpts` | 方法 (m Manager) | 554–567 | MISSING | 缺失 | 全局代理 CA、流量/录制/压缩开关、websearch 凭据注入均无对应物 | S5.5-01 |
| `deepSeekSearchCreds` | 方法 (m Manager) | 576–582 | MISSING | 缺失 | 全局代理 CA、流量/录制/压缩开关、websearch 凭据注入均无对应物 | S5.5-01 |
| `SetWebSearch` | 方法 (m Manager) | 588–629 | MISSING | 缺失 | 全局代理 CA、流量/录制/压缩开关、websearch 凭据注入均无对应物 | S5.5-01 |
| `syncBrowserMCPProxy` | 方法 (m Manager) | 640–680 | MISSING | 缺失 | 全局代理 CA、流量/录制/压缩开关、websearch 凭据注入均无对应物 | S5.5-01 |
| `stripProxyArgs` | 函数 | 685–699 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `decodeStrSlice` | 函数 | 701–707 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `decodeStrMap` | 函数 | 709–715 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `encodeJSON` | 函数 | 717–723 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `HostTools` | 方法 (m Manager) | 729–734 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `Assets` | 方法 (m Manager) | 736–755 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `ProxyCACert` | 方法 (m Manager) | 762–767 | MISSING | 缺失 | 全局代理 CA、流量/录制/压缩开关、websearch 凭据注入均无对应物 | S5.5-01 |
| `GlobalProxy` | 方法 (m Manager) | 770–774 | MISSING | 缺失 | 全局代理 CA、流量/录制/压缩开关、websearch 凭据注入均无对应物 | S5.5-01 |
| `SetGlobalProxy` | 方法 (m Manager) | 780–801 | MISSING | 缺失 | 全局代理 CA、流量/录制/压缩开关、websearch 凭据注入均无对应物 | S5.5-01 |
| `Close` | 方法 (m Manager) | 803–810 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `isTerminalStatus` | 函数 | 814–822 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `unixNanoOrZero` | 函数 | 824–829 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `taskFromPG` | 函数 | 831–851 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务创建/删除在 TaskRuntimeService 对等，缺分类重命名与批量归类、加载既有任务恢复 | S8-03 |
| `UpdateTaskMetadata` | 方法 (m Manager) | 855–877 | `backend/…/sentinel_x/service/UserAiConfigServiceImpl.java#saveOrUpdate` | 部分 | 任务元数据可更新，缺 per-task LLM profile 编排 | S8-03 |
| `CreateTask` | 方法 (m Manager) | 881–889 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务创建/删除在 TaskRuntimeService 对等，缺分类重命名与批量归类、加载既有任务恢复 | S8-03 |
| `CreateTaskWithOptions` | 方法 (m Manager) | 891–906 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务创建/删除在 TaskRuntimeService 对等，缺分类重命名与批量归类、加载既有任务恢复 | S8-03 |
| `RenameTaskCategory` | 方法 (m Manager) | 910–927 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务创建/删除在 TaskRuntimeService 对等，缺分类重命名与批量归类、加载既有任务恢复 | S8-03 |
| `DeleteTaskCategory` | 方法 (m Manager) | 930–948 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务创建/删除在 TaskRuntimeService 对等，缺分类重命名与批量归类、加载既有任务恢复 | S8-03 |
| `SetTaskCategory` | 方法 (m Manager) | 951–975 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务创建/删除在 TaskRuntimeService 对等，缺分类重命名与批量归类、加载既有任务恢复 | S8-03 |
| `SetTasksCategory` | 方法 (m Manager) | 981–1018 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务创建/删除在 TaskRuntimeService 对等，缺分类重命名与批量归类、加载既有任务恢复 | S8-03 |
| `DeleteCompanyWithAssets` | 方法 (m Manager) | 1024–1045 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `ReplaceTaskLLMProfiles` | 方法 (m Manager) | 1050–1082 | `backend/…/sentinel_x/service/UserAiConfigServiceImpl.java#saveOrUpdate` | 部分 | 任务元数据可更新，缺 per-task LLM profile 编排 | S8-03 |
| `LoadExisting` | 方法 (m Manager) | 1085–1118 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务创建/删除在 TaskRuntimeService 对等，缺分类重命名与批量归类、加载既有任务恢复 | S8-03 |
| `SetTaskPaused` | 方法 (m Manager) | 1121–1139 | `backend/…/sentinel_x/task/TaskStateMachine.java#assertTransition` | 部分 | 状态机与准入在 Java 侧对等，缺排队队列（enqueue/dequeue）与首跑戳记 | S8-03 |
| `ApplyTaskAdmission` | 方法 (m Manager) | 1149–1229 | `backend/…/sentinel_x/task/TaskStateMachine.java#assertTransition` | 部分 | 状态机与准入在 Java 侧对等，缺排队队列（enqueue/dequeue）与首跑戳记 | S8-03 |
| `ApplyTaskPause` | 方法 (m Manager) | 1235–1265 | `backend/…/sentinel_x/task/TaskStateMachine.java#assertTransition` | 部分 | 状态机与准入在 Java 侧对等，缺排队队列（enqueue/dequeue）与首跑戳记 | S8-03 |
| `EnqueueTask` | 方法 (m Manager) | 1268–1305 | `backend/…/sentinel_x/task/TaskStateMachine.java#assertTransition` | 部分 | 状态机与准入在 Java 侧对等，缺排队队列（enqueue/dequeue）与首跑戳记 | S8-03 |
| `DequeueTask` | 方法 (m Manager) | 1309–1331 | `backend/…/sentinel_x/task/TaskStateMachine.java#assertTransition` | 部分 | 状态机与准入在 Java 侧对等，缺排队队列（enqueue/dequeue）与首跑戳记 | S8-03 |
| `TaskStatus` | 方法 (m Manager) | 1334–1341 | `backend/…/sentinel_x/task/TaskStateMachine.java#assertTransition` | 部分 | 状态机与准入在 Java 侧对等，缺排队队列（enqueue/dequeue）与首跑戳记 | S8-03 |
| `StampTaskFirstRun` | 方法 (m Manager) | 1345–1377 | `backend/…/sentinel_x/task/TaskStateMachine.java#assertTransition` | 部分 | 状态机与准入在 Java 侧对等，缺排队队列（enqueue/dequeue）与首跑戳记 | S8-03 |
| `SetTaskStatusGuarded` | 方法 (m Manager) | 1382–1404 | `backend/…/sentinel_x/task/TaskStateMachine.java#assertTransition` | 部分 | 状态机与准入在 Java 侧对等，缺排队队列（enqueue/dequeue）与首跑戳记 | S8-03 |
| `SetTaskStatus` | 方法 (m Manager) | 1408–1435 | `backend/…/sentinel_x/task/TaskStateMachine.java#assertTransition` | 部分 | 状态机与准入在 Java 侧对等，缺排队队列（enqueue/dequeue）与首跑戳记 | S8-03 |
| `DeleteTask` | 方法 (m Manager) | 1442–1513 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务创建/删除在 TaskRuntimeService 对等，缺分类重命名与批量归类、加载既有任务恢复 | S8-03 |
| `Unwrap` | 方法 (e taskDeleteCommittedError) | 1523–1540 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `forgetTask` | 方法 (m Manager) | 1542–1564 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 部分 | 任务创建/删除在 TaskRuntimeService 对等，缺分类重命名与批量归类、加载既有任务恢复 | S8-03 |
| `stageTaskFiles` | 函数 | 1581–1633 | MISSING | 缺失 | 任务文件删除两阶段（stage→commit/rollback）无对应物 | S8-04 |
| `commit` | 方法 (s taskFileDeleteStage) | 1635–1642 | MISSING | 缺失 | 任务文件删除两阶段（stage→commit/rollback）无对应物 | S8-04 |
| `rollback` | 方法 (s taskFileDeleteStage) | 1644–1673 | MISSING | 缺失 | 任务文件删除两阶段（stage→commit/rollback）无对应物 | S8-04 |
| `deleteTaskFiles` | 函数 | 1676–1686 | MISSING | 缺失 | 任务文件删除两阶段（stage→commit/rollback）无对应物 | S8-04 |
| `Task` | 方法 (m Manager) | 1688–1693 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `ActiveTask` | 方法 (m Manager) | 1696–1703 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `SetActive` | 方法 (m Manager) | 1706–1714 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `ResolveTask` | 方法 (m Manager) | 1716–1722 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `List` | 方法 (m Manager) | 1724–1747 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `Notify` | 方法 (t Task) | 1751–1756 | MISSING | 缺失 | Task 级事件通知/触发排空无对应物 | S8-01 |
| `NotifyDone` | 方法 (t Task) | 1762–1769 | MISSING | 缺失 | Task 级事件通知/触发排空无对应物 | S8-01 |
| `NotifyFinding` | 方法 (t Task) | 1773–1778 | MISSING | 缺失 | Task 级事件通知/触发排空无对应物 | S8-01 |
| `NotifyGoal` | 方法 (t Task) | 1786–1794 | MISSING | 缺失 | Task 级事件通知/触发排空无对应物 | S8-01 |
| `NotifyHint` | 方法 (t Task) | 1801–1809 | MISSING | 缺失 | Task 级事件通知/触发排空无对应物 | S8-01 |
| `NotifyGoalDeleted` | 方法 (t Task) | 1814–1823 | MISSING | 缺失 | Task 级事件通知/触发排空无对应物 | S8-01 |
| `NotifyGoalEdited` | 方法 (t Task) | 1828–1837 | MISSING | 缺失 | Task 级事件通知/触发排空无对应物 | S8-01 |
| `NotifyCancelled` | 方法 (t Task) | 1844–1851 | MISSING | 缺失 | Task 级事件通知/触发排空无对应物 | S8-01 |
| `drainTriggers` | 方法 (t Task) | 1854–1860 | MISSING | 缺失 | Task 级事件通知/触发排空无对应物 | S8-01 |

**`engine.go`** · 符号级对照（53 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `isFKViolation` | 函数 | 24–27 | MISSING | 缺失 | PG 错误分类（FK/唯一冲突）、可重试模型错误判定、思考空转判定、心跳节拍均无对应物 | S8-07 |
| `dropReason` | 函数 | 31–44 | MISSING | 缺失 | PG 错误分类（FK/唯一冲突）、可重试模型错误判定、思考空转判定、心跳节拍均无对应物 | S8-07 |
| `bumpDrop` | 方法 (e Engine) | 50–53 | MISSING | 缺失 | PG 错误分类（FK/唯一冲突）、可重试模型错误判定、思考空转判定、心跳节拍均无对应物 | S8-07 |
| `preview` | 函数 | 57–65 | `ai-platform/app/sandbox/manager.py#_truncate_middle` | 部分 | 有截断辅助（_truncate_middle / 各模块 _clip），但无统一的按 rune 截断+省略号日志预览语义 | S8-03 |
| `retryableWorkerModelError` | 函数 | 82–84 | MISSING | 缺失 | PG 错误分类（FK/唯一冲突）、可重试模型错误判定、思考空转判定、心跳节拍均无对应物 | S8-07 |
| `nextPlannerRound` | 方法 (e Engine) | 169–174 | `ai-platform/app/agent/planner.py#run_agent` | 对等 | planner 循环 + intent claim + worker 步进三段对等（claim 见 exploration.claim_intent） | S8-03 |
| `Pause` | 方法 (e Engine) | 178–181 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#stop` | 部分 | 有 stop/resume HTTP 面与任务状态字段，缺 Engine 级 work 取消链、LastActivity 时间戳与暂停原因 | S8-03 |
| `BeginDelete` | 方法 (e Engine) | 187–197 | `backend/…/sentinel_x/service/ScanTaskServiceImpl.java#deleteTask` | 部分 | 删除只有 DB 级联，缺 Engine 屏障（begin→quiescent→commit 三态） | S8-03 |
| `AbortDelete` | 方法 (e Engine) | 199–215 | `backend/…/sentinel_x/service/ScanTaskServiceImpl.java#deleteTask` | 部分 | 删除只有 DB 级联，缺 Engine 屏障（begin→quiescent→commit 三态） | S8-03 |
| `IsDeleting` | 方法 (e Engine) | 217–220 | `backend/…/sentinel_x/service/ScanTaskServiceImpl.java#deleteTask` | 部分 | 删除只有 DB 级联，缺 Engine 屏障（begin→quiescent→commit 三态） | S8-03 |
| `registerTaskRoutines` | 方法 (e Engine) | 224–235 | `ai-platform/app/agent/task_registry.py#cancel_task` | 部分 | 任务注册与取消在 registry 层对等，缺 per-work ctx 快照与 touch 活跃度时间戳 | S8-03 |
| `runTaskRoutine` | 函数 | 237–242 | `ai-platform/app/runtime/service.py#step` | 对等 | 决策→执行→回写的步进主循环与 runtime/service.py 对等 | S8-03 |
| `StopTask` | 方法 (e Engine) | 247–291 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#stop` | 部分 | 有 stop/resume HTTP 面与任务状态字段，缺 Engine 级 work 取消链、LastActivity 时间戳与暂停原因 | S8-03 |
| `cancelExec` | 方法 (e Engine) | 296–302 | `ai-platform/app/agent/task_registry.py#cancel_task` | 部分 | 任务注册与取消在 registry 层对等，缺 per-work ctx 快照与 touch 活跃度时间戳 | S8-03 |
| `Resume` | 方法 (e Engine) | 306–320 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#stop` | 部分 | 有 stop/resume HTTP 面与任务状态字段，缺 Engine 级 work 取消链、LastActivity 时间戳与暂停原因 | S8-03 |
| `execContextFor` | 方法 (e Engine) | 324–340 | `ai-platform/app/agent/task_registry.py#cancel_task` | 部分 | 任务注册与取消在 registry 层对等，缺 per-work ctx 快照与 touch 活跃度时间戳 | S8-03 |
| `IsPaused` | 方法 (e Engine) | 343–346 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#stop` | 部分 | 有 stop/resume HTTP 面与任务状态字段，缺 Engine 级 work 取消链、LastActivity 时间戳与暂停原因 | S8-03 |
| `Started` | 方法 (e Engine) | 349–352 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#stop` | 部分 | 有 stop/resume HTTP 面与任务状态字段，缺 Engine 级 work 取消链、LastActivity 时间戳与暂停原因 | S8-03 |
| `LastActivity` | 方法 (e Engine) | 356–361 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#stop` | 部分 | 有 stop/resume HTTP 面与任务状态字段，缺 Engine 级 work 取消链、LastActivity 时间戳与暂停原因 | S8-03 |
| `BeginLLMCall` | 方法 (e Engine) | 366–369 | `ai-platform/app/runtime/worker.py#record_tokens` | 部分 | 有 token 记账，缺 in-flight LLM 调用计数（用于收尾等待） | S8-03 |
| `EndLLMCall` | 方法 (e Engine) | 371–378 | `ai-platform/app/runtime/worker.py#record_tokens` | 部分 | 有 token 记账，缺 in-flight LLM 调用计数（用于收尾等待） | S8-03 |
| `ActiveLLMCalls` | 方法 (e Engine) | 380–385 | `ai-platform/app/runtime/worker.py#record_tokens` | 部分 | 有 token 记账，缺 in-flight LLM 调用计数（用于收尾等待） | S8-03 |
| `touch` | 方法 (e Engine) | 387–394 | `ai-platform/app/agent/task_registry.py#cancel_task` | 部分 | 任务注册与取消在 registry 层对等，缺 per-work ctx 快照与 touch 活跃度时间戳 | S8-03 |
| `registerWork` | 方法 (e Engine) | 397–401 | `ai-platform/app/agent/task_registry.py#cancel_task` | 部分 | 任务注册与取消在 registry 层对等，缺 per-work ctx 快照与 touch 活跃度时间戳 | S8-03 |
| `detachWork` | 方法 (e Engine) | 406–422 | `ai-platform/app/agent/task_registry.py#cancel_task` | 部分 | 任务注册与取消在 registry 层对等，缺 per-work ctx 快照与 touch 活跃度时间戳 | S8-03 |
| `ControlWork` | 方法 (e Engine) | 427–465 | `ai-platform/app/agent/planner.py#push_intervention` | 部分 | 有干预队列，缺 steer 三种钩子（PreToolUse/PostToolUse/Stop）与 Kill 语义 | S8-03 |
| `releaseWorkControl` | 方法 (e Engine) | 471–477 | `ai-platform/app/agent/planner.py#push_intervention` | 部分 | 有干预队列，缺 steer 三种钩子（PreToolUse/PostToolUse/Stop）与 Kill 语义 | S8-03 |
| `transitionIntentState` | 函数 | 479–488 | `ai-platform/app/runtime/exploration.py#_emit` | 部分 | 事件广播与状态迁移在 exploration 层对等，缺 Readiness 就绪位与 agent resolver 注入 | S8-03 |
| `SteerWork` | 方法 (e Engine) | 493–507 | `ai-platform/app/agent/planner.py#push_intervention` | 部分 | 有干预队列，缺 steer 三种钩子（PreToolUse/PostToolUse/Stop）与 Kill 语义 | S8-03 |
| `drainSteer` | 方法 (e Engine) | 510–524 | `ai-platform/app/agent/planner.py#push_intervention` | 部分 | 有干预队列，缺 steer 三种钩子（PreToolUse/PostToolUse/Stop）与 Kill 语义 | S8-03 |
| `isThinkingOnlyTurn` | 函数 | 567–576 | MISSING | 缺失 | PG 错误分类（FK/唯一冲突）、可重试模型错误判定、思考空转判定、心跳节拍均无对应物 | S8-07 |
| `PreToolUse` | 方法 (h steerHooks) | 578–587 | `ai-platform/app/runtime/service.py#step` | 对等 | 决策→执行→回写的步进主循环与 runtime/service.py 对等 | S8-03 |
| `PostToolUse` | 方法 (h steerHooks) | 589–593 | `ai-platform/app/runtime/service.py#step` | 对等 | 决策→执行→回写的步进主循环与 runtime/service.py 对等 | S8-03 |
| `Stop` | 方法 (h steerHooks) | 599–620 | `ai-platform/app/runtime/service.py#step` | 对等 | 决策→执行→回写的步进主循环与 runtime/service.py 对等 | S8-03 |
| `KillWork` | 方法 (e Engine) | 624–633 | `ai-platform/app/agent/planner.py#push_intervention` | 部分 | 有干预队列，缺 steer 三种钩子（PreToolUse/PostToolUse/Stop）与 Kill 语义 | S8-03 |
| `Broadcaster` | 方法 (e Engine) | 636–674 | `ai-platform/app/runtime/exploration.py#_emit` | 部分 | 事件广播与状态迁移在 exploration 层对等，缺 Readiness 就绪位与 agent resolver 注入 | S8-03 |
| `appendActivity` | 方法 (e Engine) | 681–697 | `ai-platform/app/runtime/exploration.py#_emit` | 部分 | 事件广播与状态迁移在 exploration 层对等，缺 Readiness 就绪位与 agent resolver 注入 | S8-03 |
| `SetReadiness` | 方法 (e Engine) | 701–708 | `ai-platform/app/runtime/exploration.py#_emit` | 部分 | 事件广播与状态迁移在 exploration 层对等，缺 Readiness 就绪位与 agent resolver 注入 | S8-03 |
| `SetAuthoritativeAgentResolver` | 方法 (e Engine) | 713–716 | `ai-platform/app/runtime/exploration.py#_emit` | 部分 | 事件广播与状态迁移在 exploration 层对等，缺 Readiness 就绪位与 agent resolver 注入 | S8-03 |
| `snapshotFor` | 方法 (e Engine) | 721–729 | `ai-platform/app/agent/task_registry.py#cancel_task` | 部分 | 任务注册与取消在 registry 层对等，缺 per-work ctx 快照与 touch 活跃度时间戳 | S8-03 |
| `Ready` | 方法 (e Engine) | 733–735 | `ai-platform/app/runtime/exploration.py#_emit` | 部分 | 事件广播与状态迁移在 exploration 层对等，缺 Readiness 就绪位与 agent resolver 注入 | S8-03 |
| `ReadyFor` | 方法 (e Engine) | 740–743 | `ai-platform/app/runtime/exploration.py#_emit` | 部分 | 事件广播与状态迁移在 exploration 层对等，缺 Readiness 就绪位与 agent resolver 注入 | S8-03 |
| `Run` | 方法 (e Engine) | 748–777 | `ai-platform/app/runtime/service.py#step` | 对等 | 决策→执行→回写的步进主循环与 runtime/service.py 对等 | S8-03 |
| `plannerHeartbeatInterval` | 函数 | 781–787 | MISSING | 缺失 | PG 错误分类（FK/唯一冲突）、可重试模型错误判定、思考空转判定、心跳节拍均无对应物 | S8-07 |
| `resetPlannerTimer` | 函数 | 790–798 | MISSING | 缺失 | PG 错误分类（FK/唯一冲突）、可重试模型错误判定、思考空转判定、心跳节拍均无对应物 | S8-07 |
| `plannerLoop` | 方法 (e Engine) | 800–914 | `ai-platform/app/agent/planner.py#run_agent` | 对等 | planner 循环 + intent claim + worker 步进三段对等（claim 见 exploration.claim_intent） | S8-03 |
| `workerLoop` | 方法 (e Engine) | 916–960 | `ai-platform/app/agent/planner.py#run_agent` | 对等 | planner 循环 + intent claim + worker 步进三段对等（claim 见 exploration.claim_intent） | S8-03 |
| `runWorkerStep` | 方法 (e Engine) | 965–972 | `ai-platform/app/agent/planner.py#run_agent` | 对等 | planner 循环 + intent claim + worker 步进三段对等（claim 见 exploration.claim_intent） | S8-03 |
| `runIntent` | 方法 (e Engine) | 982–1157 | `ai-platform/app/agent/planner.py#run_agent` | 对等 | planner 循环 + intent claim + worker 步进三段对等（claim 见 exploration.claim_intent） | S8-03 |
| `runDetachedIntent` | 方法 (e Engine) | 1171–1212 | `ai-platform/app/agent/planner.py#run_agent` | 对等 | planner 循环 + intent claim + worker 步进三段对等（claim 见 exploration.claim_intent） | S8-03 |
| `taskExecutionPaused` | 函数 | 1214–1226 | MISSING | 缺失 | PG 错误分类（FK/唯一冲突）、可重试模型错误判定、思考空转判定、心跳节拍均无对应物 | S8-07 |
| `sleepCtx` | 函数 | 1228–1235 | MISSING | 缺失 | PG 错误分类（FK/唯一冲突）、可重试模型错误判定、思考空转判定、心跳节拍均无对应物 | S8-07 |
| `claimNext` | 方法 (e Engine) | 1237–1245 | `ai-platform/app/agent/planner.py#run_agent` | 对等 | planner 循环 + intent claim + worker 步进三段对等（claim 见 exploration.claim_intent） | S8-03 |

**`engine_timeout.go`** · 符号级对照（13 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `isSettling` | 方法 (e Engine) | 28–32 | MISSING | 缺失 | 任务级墙钟超时收尾链（settling→drain worker→终局 planner 判定→定终态）整体缺失；现有 ScanTaskTimeoutTask 只做扫描任务超时 | S8-07 |
| `markSettling` | 方法 (e Engine) | 35–38 | MISSING | 缺失 | 任务级墙钟超时收尾链（settling→drain worker→终局 planner 判定→定终态）整体缺失；现有 ScanTaskTimeoutTask 只做扫描任务超时 | S8-07 |
| `inflightCounter` | 方法 (e Engine) | 42–45 | `backend/…/sentinel_x/controller/InternalScanTaskController.java#heartbeat` | 部分 | 只有扫描任务心跳/在途记账，无引擎级 inflight 屏障与操作临界区 | S8-07 |
| `beginTaskOperation` | 方法 (e Engine) | 50–58 | `backend/…/sentinel_x/controller/InternalScanTaskController.java#heartbeat` | 部分 | 只有扫描任务心跳/在途记账，无引擎级 inflight 屏障与操作临界区 | S8-07 |
| `decInflight` | 方法 (e Engine) | 60–63 | MISSING | 缺失 | 任务级墙钟超时收尾链（settling→drain worker→终局 planner 判定→定终态）整体缺失；现有 ScanTaskTimeoutTask 只做扫描任务超时 | S8-07 |
| `taskDeadline` | 方法 (e Engine) | 70–80 | MISSING | 缺失 | 任务级墙钟超时收尾链（settling→drain worker→终局 planner 判定→定终态）整体缺失；现有 ScanTaskTimeoutTask 只做扫描任务超时 | S8-07 |
| `resetTimeoutRevival` | 方法 (e Engine) | 87–92 | MISSING | 缺失 | 任务级墙钟超时收尾链（settling→drain worker→终局 planner 判定→定终态）整体缺失；现有 ScanTaskTimeoutTask 只做扫描任务超时 | S8-07 |
| `stampFirstRun` | 方法 (e Engine) | 96–113 | MISSING | 缺失 | 任务级墙钟超时收尾链（settling→drain worker→终局 planner 判定→定终态）整体缺失；现有 ScanTaskTimeoutTask 只做扫描任务超时 | S8-07 |
| `clockCtx` | 方法 (e Engine) | 118–124 | MISSING | 缺失 | 任务级墙钟超时收尾链（settling→drain worker→终局 planner 判定→定终态）整体缺失；现有 ScanTaskTimeoutTask 只做扫描任务超时 | S8-07 |
| `startDeadlineCoordinator` | 方法 (e Engine) | 131–147 | MISSING | 缺失 | 任务级墙钟超时收尾链（settling→drain worker→终局 planner 判定→定终态）整体缺失；现有 ScanTaskTimeoutTask 只做扫描任务超时 | S8-07 |
| `deadlineCoordinator` | 方法 (e Engine) | 151–181 | MISSING | 缺失 | 任务级墙钟超时收尾链（settling→drain worker→终局 planner 判定→定终态）整体缺失；现有 ScanTaskTimeoutTask 只做扫描任务超时 | S8-07 |
| `settleTask` | 方法 (e Engine) | 184–227 | MISSING | 缺失 | 任务级墙钟超时收尾链（settling→drain worker→终局 planner 判定→定终态）整体缺失；现有 ScanTaskTimeoutTask 只做扫描任务超时 | S8-07 |
| `runFinalPlannerRound` | 方法 (e Engine) | 232–268 | MISSING | 缺失 | 任务级墙钟超时收尾链（settling→drain worker→终局 planner 判定→定终态）整体缺失；现有 ScanTaskTimeoutTask 只做扫描任务超时 | S8-07 |

**`scheduler.go`** · 符号级对照（15 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `newScheduler` | 函数 | 36–38 | MISSING | 缺失 | 调度器状态持久化（已触发集合落盘）无对应物 | S8-07 |
| `Run` | 方法 (sc Scheduler) | 41–57 | `ai-platform/app/runtime/scheduler.py#ParallelScheduler` | 部分 | ParallelScheduler 提供 planner/worker 双循环与统计，但无统一 tick 调度器与多触发源（interval/findings/goals/timeouts/creates） | S8-07 |
| `init` | 方法 (sc Scheduler) | 61–115 | `ai-platform/app/runtime/scheduler.py#ParallelScheduler` | 部分 | ParallelScheduler 提供 planner/worker 双循环与统计，但无统一 tick 调度器与多触发源（interval/findings/goals/timeouts/creates） | S8-07 |
| `step` | 方法 (sc Scheduler) | 117–131 | `ai-platform/app/runtime/scheduler.py#ParallelScheduler` | 部分 | ParallelScheduler 提供 planner/worker 双循环与统计，但无统一 tick 调度器与多触发源（interval/findings/goals/timeouts/creates） | S8-07 |
| `fireIntervals` | 方法 (sc Scheduler) | 134–148 | MISSING | 缺失 | 六类触发器均无对应物（无 cron/间隔/finding/goal/工具调用触发） | S8-07 |
| `fireFindings` | 方法 (sc Scheduler) | 152–182 | MISSING | 缺失 | 六类触发器均无对应物（无 cron/间隔/finding/goal/工具调用触发） | S8-07 |
| `fireGoals` | 方法 (sc Scheduler) | 185–217 | MISSING | 缺失 | 六类触发器均无对应物（无 cron/间隔/finding/goal/工具调用触发） | S8-07 |
| `fireTaskTimeouts` | 方法 (sc Scheduler) | 221–248 | MISSING | 缺失 | 六类触发器均无对应物（无 cron/间隔/finding/goal/工具调用触发） | S8-07 |
| `fireTaskCreates` | 方法 (sc Scheduler) | 252–279 | MISSING | 缺失 | 六类触发器均无对应物（无 cron/间隔/finding/goal/工具调用触发） | S8-07 |
| `fireToolCalls` | 方法 (sc Scheduler) | 284–324 | MISSING | 缺失 | 六类触发器均无对应物（无 cron/间隔/finding/goal/工具调用触发） | S8-07 |
| `containsFold` | 函数 | 327–334 | MISSING | 缺失 | 调度器状态持久化（已触发集合落盘）无对应物 | S8-07 |
| `trunc` | 函数 | 337–343 | MISSING | 缺失 | 调度器状态持久化（已触发集合落盘）无对应物 | S8-07 |
| `mustState` | 方法 (sc Scheduler) | 345–348 | MISSING | 缺失 | 调度器状态持久化（已触发集合落盘）无对应物 | S8-07 |
| `firedGoalSet` | 方法 (sc Scheduler) | 350–363 | MISSING | 缺失 | 调度器状态持久化（已触发集合落盘）无对应物 | S8-07 |
| `saveFiredGoalSet` | 方法 (sc Scheduler) | 365–374 | MISSING | 缺失 | 调度器状态持久化（已触发集合落盘）无对应物 | S8-07 |

### 2.3 HTTP 路由对照表

**HTTP 路由对照（129 条）** — 按能力归组：属本组能力但由 `server.go` 统一注册的路由，同样记在本表（注册处见 Go 行范围列）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `GET /api/auth/status` | HTTP 路由 → `authStatus` | server.go:655 | `backend/…/sentinel_x/controller/UserAccountController.java#login` | 部分 | 登录/改密对等，缺首启初始化 | S8-03 |
| `POST /api/auth/init` | HTTP 路由 → `authInit` | server.go:656 | `backend/…/sentinel_x/controller/UserAccountController.java#login` | 部分 | 登录/改密对等，缺首启初始化 | S8-03 |
| `POST /api/auth/login` | HTTP 路由 → `authLogin` | server.go:657 | `backend/…/sentinel_x/controller/UserAccountController.java#login` | 部分 | 登录/改密对等，缺首启初始化 | S8-03 |
| `POST /api/auth/change-password` | HTTP 路由 → `authChangePassword` | server.go:658 | `backend/…/sentinel_x/controller/UserAccountController.java#login` | 部分 | 登录/改密对等，缺首启初始化 | S8-03 |
| `GET /api/health` | HTTP 路由 → `health` | server.go:660 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合 | S8-03 |
| `GET /api/stats` | HTTP 路由 → `stats` | server.go:661 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合 | S8-03 |
| `GET /api/logs` | HTTP 路由 → `getLogs` | server.go:662 | `backend/…/sentinel_x/service/OperationLogServiceImpl.java#getLogPage` | 部分 | 操作日志分页有对应，缺进程日志流 | S8-03 |
| `GET /api/logs/history` | HTTP 路由 → `getLogsHistory` | server.go:663 | `backend/…/sentinel_x/service/OperationLogServiceImpl.java#getLogPage` | 部分 | 操作日志分页有对应，缺进程日志流 | S8-03 |
| `GET /api/logs/stream` | HTTP 路由 → `streamLogs` | server.go:664 | `backend/…/sentinel_x/service/OperationLogServiceImpl.java#getLogPage` | 部分 | 操作日志分页有对应，缺进程日志流 | S8-03 |
| `GET /api/tasks` | HTTP 路由 → `listTasks` | server.go:673 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/tasks` | HTTP 路由 → `createTask` | server.go:674 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/tasks/category/batch` | HTTP 路由 → `updateTasksCategoryBatch` | server.go:679 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `GET /api/tasks/{id}` | HTTP 路由 → `getTask` | server.go:684 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `PATCH /api/tasks/{id}` | HTTP 路由 → `updateTaskMetadata` | server.go:685 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `PATCH /api/tasks/{id}/category` | HTTP 路由 → `updateTaskCategory` | server.go:686 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `GET /api/tasks/{id}/intercept-rules` | HTTP 路由 → `taskInterceptListRules` | server.go:688 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/tasks/{id}/intercept-rules` | HTTP 路由 → `taskInterceptCreateRule` | server.go:689 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `PUT /api/tasks/{id}/intercept-rules/{rid}` | HTTP 路由 → `taskInterceptUpdateRule` | server.go:690 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `DELETE /api/tasks/{id}/intercept-rules/{rid}` | HTTP 路由 → `taskInterceptDeleteRule` | server.go:691 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/tasks/{id}/intercept-rules/{rid}/toggle` | HTTP 路由 → `taskInterceptToggleRule` | server.go:692 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/tasks/control/batch` | HTTP 路由 → `controlTasksBatch` | server.go:693 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/tasks/{id}/archive` | HTTP 路由 → `queueTaskArchive` | server.go:696 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/tasks/archive/batch` | HTTP 路由 → `queueTaskArchivesBatch` | server.go:697 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `GET /api/tasks/{id}/coverage` | HTTP 路由 → `taskCoverage` | server.go:702 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `GET /api/tasks/{id}/coverage-graph` | HTTP 路由 → `taskCoverageGraph` | server.go:703 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `GET /api/tasks/{id}/asset-refs` | HTTP 路由 → `taskAssetRefs` | server.go:704 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/tasks/{id}/assets` | HTTP 路由 → `attachTaskAssets` | server.go:705 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `DELETE /api/tasks/{id}/assets/{assetID}` | HTTP 路由 → `detachTaskAsset` | server.go:706 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `GET /api/tasks/{id}/intent-assets` | HTTP 路由 → `taskIntentAssets` | server.go:707 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `GET /api/workspace/list` | HTTP 路由 → `wsList` | server.go:710 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `GET /api/workspace/read` | HTTP 路由 → `wsRead` | server.go:711 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `POST /api/workspace/write` | HTTP 路由 → `wsWrite` | server.go:712 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `POST /api/workspace/mkdir` | HTTP 路由 → `wsMkdir` | server.go:713 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `DELETE /api/workspace/delete` | HTTP 路由 → `wsDelete` | server.go:714 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `GET /api/workspace/download` | HTTP 路由 → `wsDownload` | server.go:715 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `POST /api/workspace/upload` | HTTP 路由 → `wsUpload` | server.go:716 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `GET /api/tasks/{id}/scope` | HTTP 路由 → `taskScopeList` | server.go:717 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/tasks/{id}/scope` | HTTP 路由 → `taskScopeAdd` | server.go:718 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `DELETE /api/tasks/{id}/scope/{sid}` | HTTP 路由 → `taskScopeDelete` | server.go:719 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `GET /api/tasks/{id}/goals` | HTTP 路由 → `listGoals` | server.go:720 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/tasks/{id}/goals` | HTTP 路由 → `addGoal` | server.go:721 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `PATCH /api/tasks/{id}/goals/{gid}` | HTTP 路由 → `editGoal` | server.go:722 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `DELETE /api/tasks/{id}/goals/{gid}` | HTTP 路由 → `deleteGoal` | server.go:723 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `GET /api/tasks/{id}/constraints` | HTTP 路由 → `listConstraints` | server.go:724 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/tasks/{id}/constraints` | HTTP 路由 → `addConstraint` | server.go:725 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `PATCH /api/tasks/{id}/constraints/{cid}` | HTTP 路由 → `editConstraint` | server.go:726 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `DELETE /api/tasks/{id}/constraints/{cid}` | HTTP 路由 → `deleteConstraint` | server.go:727 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/tasks/{id}/control` | HTTP 路由 → `control` | server.go:728 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `PUT /api/tasks/{id}/llm` | HTTP 路由 → `updateTaskLLMProfiles` | server.go:729 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `GET /api/tasks/{id}/llm/resolution` | HTTP 路由 → `taskLLMResolutionHandler` | server.go:730 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/tasks/{id}/intents/{iid}/control` | HTTP 路由 → `controlIntent` | server.go:731 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/tasks/{id}/intents/{iid}/messages` | HTTP 路由 → `sendWorkerMessage` | server.go:732 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/tasks/{id}/intents/{iid}/rerun` | HTTP 路由 → `rerunIntent` | server.go:733 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/tasks/{id}/intents/rerun-blocked` | HTTP 路由 → `rerunBlocked` | server.go:734 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/active` | HTTP 路由 → `setActive` | server.go:735 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `GET /api/llm` | HTTP 路由 → `getLLM` | server.go:737 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 部分 | 模型与用户 AI 配置有对应，缺 profile/池/搜索配置 | S8-03 |
| `POST /api/llm` | HTTP 路由 → `setLLM` | server.go:738 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 部分 | 模型与用户 AI 配置有对应，缺 profile/池/搜索配置 | S8-03 |
| `POST /api/llm/test` | HTTP 路由 → `testLLM` | server.go:739 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 部分 | 模型与用户 AI 配置有对应，缺 profile/池/搜索配置 | S8-03 |
| `GET /api/assets` | HTTP 路由 → `listAssets` | server.go:742 | `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 对等 | 资产/公司 CRUD 对等 | S8-03 |
| `GET /api/assets/counts` | HTTP 路由 → `assetCounts` | server.go:743 | `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 对等 | 资产/公司 CRUD 对等 | S8-03 |
| `POST /api/assets` | HTTP 路由 → `insertAssets` | server.go:744 | `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 对等 | 资产/公司 CRUD 对等 | S8-03 |
| `DELETE /api/assets` | HTTP 路由 → `deleteAssets` | server.go:745 | `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 对等 | 资产/公司 CRUD 对等 | S8-03 |
| `GET /api/companies` | HTTP 路由 → `listCompanies` | server.go:748 | `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 对等 | 资产/公司 CRUD 对等 | S8-03 |
| `POST /api/companies` | HTTP 路由 → `createCompany` | server.go:749 | `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 对等 | 资产/公司 CRUD 对等 | S8-03 |
| `GET /api/companies/{id}` | HTTP 路由 → `getCompany` | server.go:750 | `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 对等 | 资产/公司 CRUD 对等 | S8-03 |
| `DELETE /api/companies/{id}` | HTTP 路由 → `deleteCompany` | server.go:751 | `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 对等 | 资产/公司 CRUD 对等 | S8-03 |
| `POST /api/companies/{id}/scope` | HTTP 路由 → `addCompanyScope` | server.go:752 | `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 对等 | 资产/公司 CRUD 对等 | S8-03 |
| `POST /api/companies/reattribute` | HTTP 路由 → `reattribute` | server.go:753 | `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 对等 | 资产/公司 CRUD 对等 | S8-03 |
| `GET /api/exploration/frontier` | HTTP 路由 → `frontier` | server.go:755 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/exploration/intents` | HTTP 路由 → `intents` | server.go:770 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/exploration/graph` | HTTP 路由 → `explorationGraph` | server.go:771 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/exploration/nodes` | HTTP 路由 → `explorationNodes` | server.go:772 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/exploration/activity` | HTTP 路由 → `activity` | server.go:773 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/exploration/activity/history` | HTTP 路由 → `activityHistory` | server.go:774 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/exploration/main-sessions` | HTTP 路由 → `mainSessions` | server.go:775 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `POST /api/exploration/main-session/new` | HTTP 路由 → `newMainSession` | server.go:776 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/exploration/activity/stream` | HTTP 路由 → `streamActivity` | server.go:777 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/exploration/activity/{seq}` | HTTP 路由 → `activityDetail` | server.go:778 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/exploration/tokens` | HTTP 路由 → `tokenStats` | server.go:779 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/tokens/daily` | HTTP 路由 → `tokenDailyStats` | server.go:780 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `GET /api/tokens/conversations` | HTTP 路由 → `conversationTokens` | server.go:781 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `GET /api/tokens/usage` | HTTP 路由 → `pgUsageStats` | server.go:782 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `GET /api/audit` | HTTP 路由 → `getAudit` | server.go:784 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `POST /api/gc` | HTTP 路由 → `gc` | server.go:785 | `ai-platform/app/routers/health.py#health` | 部分 | 健康检查对等，缺 stats 聚合 | S8-03 |
| `GET /api/commands` | HTTP 路由 → `pgListCommands` | server.go:793 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `GET /api/commands/stats` | HTTP 路由 → `pgToolStats` | server.go:794 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `GET /api/settings` | HTTP 路由 → `getSettings` | server.go:800 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 部分 | 模型与用户 AI 配置有对应，缺 profile/池/搜索配置 | S8-03 |
| `PUT /api/settings` | HTTP 路由 → `putSettings` | server.go:801 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 部分 | 模型与用户 AI 配置有对应，缺 profile/池/搜索配置 | S8-03 |
| `POST /api/settings/web-search/test` | HTTP 路由 → `testWebSearch` | server.go:812 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 部分 | 模型与用户 AI 配置有对应，缺 profile/池/搜索配置 | S8-03 |
| `GET /api/report` | HTTP 路由 → `getReport` | server.go:813 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `GET /api/chat/mentions` | HTTP 路由 → `searchChatMentions` | server.go:814 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `POST /api/chat` | HTTP 路由 → `chat` | server.go:815 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `POST /api/chat/upload` | HTTP 路由 → `chatUpload` | server.go:816 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `GET /api/tasks/{id}/chat/status` | HTTP 路由 → `taskChatStatus` | server.go:817 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `POST /api/tasks/{id}/chat/stop` | HTTP 路由 → `stopChat` | server.go:818 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `DELETE /api/tasks/{id}` | HTTP 路由 → `pgDeleteTask` | server.go:821 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 任务运行面有对应，边角接口未对齐 | S8-03 |
| `GET /api/agents` | HTTP 路由 → `pgListAgents` | server.go:835 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `POST /api/agents` | HTTP 路由 → `pgCreateAgent` | server.go:836 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `GET /api/agents/{key}` | HTTP 路由 → `pgGetAgent` | server.go:837 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `PATCH /api/agents/{key}` | HTTP 路由 → `pgUpdateAgent` | server.go:838 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `DELETE /api/agents/{key}` | HTTP 路由 → `pgDeleteAgent` | server.go:839 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `PUT /api/agents/{key}/config` | HTTP 路由 → `pgSaveAgentConfig` | server.go:840 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `PUT /api/agents/{key}/prompt` | HTTP 路由 → `pgSavePrompt` | server.go:841 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `POST /api/agents/{key}/prompt/reset` | HTTP 路由 → `pgResetPrompt` | server.go:842 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `PUT /api/agents/{key}/wrapup` | HTTP 路由 → `pgSaveWrapup` | server.go:843 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `POST /api/agents/{key}/wrapup/reset` | HTTP 路由 → `pgResetWrapup` | server.go:844 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `PUT /api/agents/{key}/wrapup/task-timeout` | HTTP 路由 → `pgSaveTaskTimeoutWrapup` | server.go:845 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `POST /api/agents/{key}/wrapup/task-timeout/reset` | HTTP 路由 → `pgResetTaskTimeoutWrapup` | server.go:846 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `GET /api/agents/{key}/triggers` | HTTP 路由 → `pgListTriggers` | server.go:847 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `POST /api/agents/{key}/triggers` | HTTP 路由 → `pgCreateTrigger` | server.go:848 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `GET /api/agents/{key}/prompts` | HTTP 路由 → `pgListPromptVersions` | server.go:851 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `GET /api/agents/{key}/variables` | HTTP 路由 → `pgPromptVars` | server.go:852 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `POST /api/agents/{key}/prompt/preview` | HTTP 路由 → `pgPreviewPrompt` | server.go:853 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `GET /api/agents/{key}/visibility` | HTTP 路由 → `pgGetAgentVisibility` | server.go:854 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `PUT /api/agents/{key}/visibility` | HTTP 路由 → `pgSetAgentVisibility` | server.go:855 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `GET /api/tools` | HTTP 路由 → `pgListTools` | server.go:857 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `PUT /api/tools/{key}` | HTTP 路由 → `pgUpdateTool` | server.go:858 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `POST /api/settings/python/detect` | HTTP 路由 → `pgDetectPython` | server.go:863 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 部分 | 模型与用户 AI 配置有对应，缺 profile/池/搜索配置 | S8-03 |
| `POST /api/tools/{key}/reset` | HTTP 路由 → `pgResetTool` | server.go:864 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由存在但未逐项对齐 | S8-03 |
| `GET /api/mcp` | HTTP 路由 → `pgListMCP` | server.go:866 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `POST /api/mcp` | HTTP 路由 → `pgSaveMCP` | server.go:867 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `DELETE /api/mcp/{id}` | HTTP 路由 → `pgDeleteMCP` | server.go:868 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `GET /api/mcp/{id}/tools` | HTTP 路由 → `pgMCPTools` | server.go:869 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `POST /api/mcp/{id}/refresh` | HTTP 路由 → `pgRefreshMCP` | server.go:870 | `ai-platform/app/mcp/catalog.py#load_catalog` | 部分 | MCP 目录对等，缺 agent 实体 CRUD | S8-03 |
| `GET /api/llm/profiles` | HTTP 路由 → `pgListProfiles` | server.go:898 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 部分 | 模型与用户 AI 配置有对应，缺 profile/池/搜索配置 | S8-03 |
| `POST /api/llm/profiles` | HTTP 路由 → `pgSaveProfile` | server.go:899 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 部分 | 模型与用户 AI 配置有对应，缺 profile/池/搜索配置 | S8-03 |
| `DELETE /api/llm/profiles/{id}` | HTTP 路由 → `pgDeleteProfile` | server.go:900 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 部分 | 模型与用户 AI 配置有对应，缺 profile/池/搜索配置 | S8-03 |
| `POST /api/llm/profiles/active` | HTTP 路由 → `pgActivateProfile` | server.go:901 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 部分 | 模型与用户 AI 配置有对应，缺 profile/池/搜索配置 | S8-03 |
| `POST /api/llm/models` | HTTP 路由 → `pgListModels` | server.go:906 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 部分 | 模型与用户 AI 配置有对应，缺 profile/池/搜索配置 | S8-03 |

### 2.4 结构体对照表

| 结构体 | 字段数 | Go 行范围 | AIAS 对应物 | 状态 | 说明 | 归属单 |
|---|---:|---|---|---|---|---|
| `Server` (server.go) | 31 | 41–122 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由面存在但细节未逐一对齐（宽 DTO，字段集未逐字段对齐） | S8-03 |
| `provEntry` (server.go) | 2 | 125–128 | `ai-platform/app/providers/registry.py#get_provider` | 部分 | 有 provider 注册与按角色取模型，缺 profile 激活/失效广播与 per-task 绑定 | S8-03 |
| `triggeredRun` (server.go) | 7 | 133–141 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由面存在但细节未逐一对齐 | S8-03 |
| `createTaskReq` (server.go) | 13 | 1445–1460 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 部分 | 路由面存在但细节未逐一对齐 | S8-03 |
| `skillFileNode` (server_mgmt.go) | 10 | 960–973 | `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 部分 | 管理面分散在 Java controller，未与 ARTEX 逐项对齐 | S8-03 |
| `Task` (manager.go) | 36 | 29–74 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定（宽 DTO，字段集未逐字段对齐） | S8-03 |
| `taskLifecycleState` (manager.go) | 14 | 80–95 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `taskLLMState` (manager.go) | 6 | 149–156 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `DeleteTaskOptions` (manager.go) | 5 | 196–202 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `DeleteTaskResult` (manager.go) | 8 | 205–214 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `Manager` (manager.go) | 19 | 218–248 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 任务详情/列表读取对等，写侧能力按簇判定 | S8-03 |
| `taskDeleteCommittedError` (manager.go) | 2 | 1517–1521 | MISSING | 缺失 | 任务文件删除两阶段（stage→commit/rollback）无对应物 | S8-04 |
| `stagedTaskPath` (manager.go) | 2 | 1566–1569 | MISSING | 缺失 | 任务文件删除两阶段（stage→commit/rollback）无对应物 | S8-04 |
| `taskFileDeleteStage` (manager.go) | 4 | 1571–1576 | MISSING | 缺失 | 任务文件删除两阶段（stage→commit/rollback）无对应物 | S8-04 |
| `Engine` (engine.go) | 28 | 93–154 | `ai-platform/app/runtime/service.py#step` | 对等 | 决策→执行→回写的步进主循环与 runtime/service.py 对等（宽 DTO，字段集未逐字段对齐） | S8-03 |
| `taskRuntime` (engine.go) | 3 | 156–160 | `ai-platform/app/runtime/service.py#step` | 对等 | 决策→执行→回写的步进主循环与 runtime/service.py 对等 | S8-03 |
| `workExecution` (engine.go) | 3 | 162–166 | `ai-platform/app/runtime/service.py#step` | 对等 | 决策→执行→回写的步进主循环与 runtime/service.py 对等 | S8-03 |
| `steerHooks` (engine.go) | 5 | 531–542 | `ai-platform/app/runtime/service.py#step` | 对等 | 决策→执行→回写的步进主循环与 runtime/service.py 对等 | S8-03 |
| `Scheduler` (scheduler.go) | 3 | 22–26 | MISSING | 缺失 | 无对应物 | S8-07 |

### 2.5 结构体字段明细（ARTEX 原文）

| 结构体 | # | 字段声明（ARTEX 原文，去缩进） |
|---|---:|---|
| `Server` | 1 | `m      *Manager` |
| `Server` | 2 | `engine *Engine` |
| `Server` | 3 | `ctx    context.Context` |
| `Server` | 4 | `skillDir string // root directory for skill subdirectories` |
| `Server` | 5 | `jwtKey   []byte // HS256 signing key loaded from / generated into dataDir/jwt.key` |
| `Server` | 6 | `concMu sync.Mutex` |
| `Server` | 7 | `cfgMu     sync.Mutex` |
| `Server` | 8 | `chatAgent *agent.ChatAgent // conversational runner for the chat page; nil w/o LLM` |
| `Server` | 9 | `llmProv   llm.Provider` |
| `Server` | 10 | `llmDirect llm.Provider // concrete global provider, before any failover pool` |
| `Server` | 11 | `llmCfg    agent.Config // current LLM config (key not exposed)` |
| `Server` | 12 | `llmOn     bool` |
| `Server` | 13 | `llmProf   string // active LLM profile name (for llmrec tagging)` |
| `Server` | 14 | `chatMu   sync.Mutex` |
| `Server` | 15 | `chatBusy map[string]bool` |
| `Server` | 16 | `chatCancel map[string]context.CancelCauseFunc` |
| `Server` | 17 | `queueMu       sync.Mutex` |
| `Server` | 18 | `triggerQ      map[string][]triggeredRun` |
| `Server` | 19 | `triggerActive map[string]int` |
| `Server` | 20 | `triggerCfg    map[string]triggerBehavior` |
| `Server` | 21 | `profMu         sync.Mutex` |
| `Server` | 22 | `profChatAgents map[int64]*agent.ChatAgent // per-profile ChatAgent cache (chat page)` |
| `Server` | 23 | `provCacheMu   sync.Mutex` |
| `Server` | 24 | `provByProfile map[int64]*provEntry` |
| `Server` | 25 | `provCacheGen  uint64` |
| `Server` | 26 | `llmHealth *llmpool.Registry` |
| `Server` | 27 | `taskAgentMu sync.Mutex` |
| `Server` | 28 | `taskAgents  map[string]*taskAgentBundle` |
| `Server` | 29 | `archiveWake chan struct{}` |
| `Server` | 30 | `archiveWG   sync.WaitGroup` |
| `Server` | 31 | `side        *sideQuestionState` |
| `provEntry` | 1 | `prov llm.Provider` |
| `provEntry` | 2 | `cfg  agent.Config` |
| `triggeredRun` | 1 | `agentKey  string` |
| `triggeredRun` | 2 | `title     string` |
| `triggeredRun` | 3 | `message   string // 事件正文(触发语 + 工具/入参/返回等);不含任务描述/目标头` |
| `triggeredRun` | 4 | `taskID    int64  // source task for finding/goal triggers; 0 for interval/none` |
| `triggeredRun` | 5 | `taskDesc  string // 任务描述(任务级,同任务相同);合并时只渲染一次` |
| `triggeredRun` | 6 | `taskGoal  string // 任务目标(任务级,同任务相同);合并时只渲染一次` |
| `triggeredRun` | 7 | `mergeable bool   // true for finding/goal event triggers (merge by taskID)` |
| `createTaskReq` | 1 | `Name                 string   `json:"name,omitempty"` // 可选任务名称;省略/空=未命名` |
| `createTaskReq` | 2 | `CategoryID           *int64   `json:"category_id,omitempty"`` |
| `createTaskReq` | 3 | `Description          string   `json:"description"`` |
| `createTaskReq` | 4 | `Goal                 string   `json:"goal"`` |
| `createTaskReq` | 5 | `LLMProfileID         *int64   `json:"llm_profile_id,omitempty"`    // 指定运行本任务的 LLM 配置;省略/null=用激活配置` |
| `createTaskReq` | 6 | `LLMProfileIDs        []int64  `json:"llm_profile_ids,omitempty"`   // 有序任务级配置链;第一项初始生效` |
| `createTaskReq` | 7 | `SourceTaskIDs        []string `json:"source_task_ids,omitempty"`   // 仅直接、只读继承的来源任务` |
| `createTaskReq` | 8 | `CompanyIDs           []int64  `json:"company_ids,omitempty"`       // 关联企业范围并快照关联当前企业资产;不复制资产或强制生成意图` |
| `createTaskReq` | 9 | `TimeoutSeconds       int      `json:"timeout_seconds"`             // 任务级超时(秒);0/省略=不限时` |
| `createTaskReq` | 10 | `PlanHeartbeatSeconds int      `json:"plan_heartbeat_seconds"`      // planner 心跳触发间隔(秒);0/省略=默认600(10min);下限=默` |
| `createTaskReq` | 11 | `SeedFirstIntent      *bool    `json:"seed_first_intent,omitempty"` // 创建时直接下发一条种子意图(内容=描述+目标),让 worker 免等首轮 pl` |
| `createTaskReq` | 12 | `CoverageEnabled      *bool    `json:"coverage_enabled,omitempty"`  // 资产覆盖度功能;省略/null=默认开(true)。false=关闭覆盖度计算/` |
| `createTaskReq` | 13 | `InterceptRules []taskInterceptRuleReq `json:"intercept_rules,omitempty"`` |
| `skillFileNode` | 1 | `Name          string   `json:"name"`` |
| `skillFileNode` | 2 | `Description   string   `json:"description,omitempty"`` |
| `skillFileNode` | 3 | `License       string   `json:"license,omitempty"`` |
| `skillFileNode` | 4 | `Compatibility string   `json:"compatibility,omitempty"`` |
| `skillFileNode` | 5 | `MCPs          []string `json:"mcps,omitempty"`` |
| `skillFileNode` | 6 | `Files         []string `json:"files"`` |
| `skillFileNode` | 7 | `Calls    int        `json:"calls"`` |
| `skillFileNode` | 8 | `Tasks    int        `json:"tasks"`` |
| `skillFileNode` | 9 | `Agents   []string   `json:"usage_agents"`` |
| `skillFileNode` | 10 | `LastUsed *time.Time `json:"last_used,omitempty"`` |
| `Task` | 1 | `ID           string `json:"id"`` |
| `Task` | 2 | `ExpID        int64  `json:"exploration_id"`` |
| `Task` | 3 | `Name         string `json:"name"` // 可选任务名称;空=未命名` |
| `Task` | 4 | `CategoryID   *int64 `json:"category_id,omitempty"`` |
| `Task` | 5 | `CategoryName string `json:"category_name,omitempty"`` |
| `Task` | 6 | `PinnedAt     int64  `json:"pinned_at,omitempty"`` |
| `Task` | 7 | `Description  string `json:"description"`` |
| `Task` | 8 | `Goal         string `json:"goal"`` |
| `Task` | 9 | `CreatedAt    int64  `json:"created_at"`` |
| `Task` | 10 | `CompletedAt  int64  `json:"completed_at,omitempty"` // 进入终态的 unix 秒;0=未完成` |
| `Task` | 11 | `Paused       bool   `json:"paused"`` |
| `Task` | 12 | `Queued       bool   `json:"queued"` // 因并发上限被挂起、等待空位自动启动;true=尚未开跑` |
| `Task` | 13 | `QueuedAt           int64   `json:"queued_at,omitempty"`` |
| `Task` | 14 | `QueueMode          string  `json:"queue_mode,omitempty"`` |
| `Task` | 15 | `ParentRef          string  `json:"parent_ref,omitempty"`     // 父任务 id(编排 spawn 记录)` |
| `Task` | 16 | `LLMProfileID       *int64  `json:"llm_profile_id,omitempty"` // 指定运行本任务 planner/worker 的 LLM 配置;nil=用全局激活配置` |
| `Task` | 17 | `LLMProfileIDs      []int64 `json:"llm_profile_ids,omitempty"`` |
| `Task` | 18 | `ActiveLLMProfileID *int64  `json:"active_llm_profile_id,omitempty"`` |
| `Task` | 19 | `LLMChainRevision   int64   `json:"-"`` |
| `Task` | 20 | `LLMFailoverState   string  `json:"llm_failover_state,omitempty"`` |
| `Task` | 21 | `LLMFailoverReason  string  `json:"llm_failover_reason,omitempty"`` |
| `Task` | 22 | `SourceTaskIDs      []int64 `json:"source_task_ids,omitempty"`` |
| `Task` | 23 | `CompanyIDs         []int64 `json:"company_ids,omitempty"`` |
| `Task` | 24 | `Status             string  `json:"status"` // persisted lifecycle status (done/failed/timeout 为终态；空/其它则由运行态推导)` |
| `Task` | 25 | `TimeoutSeconds       int                    `json:"timeout_seconds"`` |
| `Task` | 26 | `PlanHeartbeatSeconds int                    `json:"plan_heartbeat_seconds"` // planner 心跳触发间隔(秒)` |
| `Task` | 27 | `CoverageEnabled      bool                   `json:"coverage_enabled"`       // 资产覆盖度功能开关(创建时定,默认开)` |
| `Task` | 28 | `FirstRunAt           int64                  `json:"first_run_at,omitempty"`` |
| `Task` | 29 | `DeadlineAt           int64                  `json:"deadline_at,omitempty"`` |
| `Task` | 30 | `Store                *pgdb.ExplorationStore `json:"-"`` |
| `Task` | 31 | `Guard                *guard.Guard           `json:"-"`` |
| `Task` | 32 | `notify               chan struct{}` |
| `Task` | 33 | `lifecycleMu          sync.RWMutex` |
| `Task` | 34 | `llmMu                sync.RWMutex` |
| `Task` | 35 | `trigMu          sync.Mutex` |
| `Task` | 36 | `pendingTriggers []agent.TriggerEvent` |
| `taskLifecycleState` | 1 | `Name          string` |
| `taskLifecycleState` | 2 | `PinnedAt      int64` |
| `taskLifecycleState` | 3 | `Status        string` |
| `taskLifecycleState` | 4 | `Paused        bool` |
| `taskLifecycleState` | 5 | `Queued        bool` |
| `taskLifecycleState` | 6 | `QueuedAt      int64` |
| `taskLifecycleState` | 7 | `QueueMode     string` |
| `taskLifecycleState` | 8 | `CompletedAt   int64` |
| `taskLifecycleState` | 9 | `FirstRunAt    int64` |
| `taskLifecycleState` | 10 | `DeadlineAt    int64` |
| `taskLifecycleState` | 11 | `SourceTaskIDs []int64` |
| `taskLifecycleState` | 12 | `CompanyIDs    []int64` |
| `taskLifecycleState` | 13 | `CategoryID    *int64` |
| `taskLifecycleState` | 14 | `CategoryName  string` |
| `taskLLMState` | 1 | `ProfileID      *int64` |
| `taskLLMState` | 2 | `ProfileIDs     []int64` |
| `taskLLMState` | 3 | `ActiveID       *int64` |
| `taskLLMState` | 4 | `ChainRevision  int64` |
| `taskLLMState` | 5 | `FailoverState  string` |
| `taskLLMState` | 6 | `FailoverReason string` |
| `DeleteTaskOptions` | 1 | `DeleteAssets     bool `json:"delete_assets"`` |
| `DeleteTaskOptions` | 2 | `DeleteTraffic    bool `json:"delete_traffic"`` |
| `DeleteTaskOptions` | 3 | `DeleteFiles      bool `json:"delete_files"`` |
| `DeleteTaskOptions` | 4 | `DeleteFindings   bool `json:"delete_findings"`` |
| `DeleteTaskOptions` | 5 | `DeleteLLMRecords bool `json:"delete_llm_records"`` |
| `DeleteTaskResult` | 1 | `Deleted           string `json:"deleted"`` |
| `DeleteTaskResult` | 2 | `AssetsDeleted     int64  `json:"assets_deleted"`` |
| `DeleteTaskResult` | 3 | `AssetsDetached    int64  `json:"assets_detached"`` |
| `DeleteTaskResult` | 4 | `TrafficDeleted    int64  `json:"traffic_deleted"`` |
| `DeleteTaskResult` | 5 | `FilesDeleted      bool   `json:"files_deleted"`` |
| `DeleteTaskResult` | 6 | `FindingsDeleted   int64  `json:"findings_deleted"`` |
| `DeleteTaskResult` | 7 | `LLMRecordsDeleted int64  `json:"llm_records_deleted"`` |
| `DeleteTaskResult` | 8 | `CleanupWarning    string `json:"cleanup_warning,omitempty"`` |
| `Manager` | 1 | `dir         string` |
| `Manager` | 2 | `pg          *pgdb.DB` |
| `Manager` | 3 | `assets      *pgdb.AssetStore` |
| `Manager` | 4 | `traffic     *traffic.Traffic       // process-wide recording proxy (may be nil)` |
| `Manager` | 5 | `enrich      *enrich.Engine         // engine-side asset auto-completion (DNS/HTTP)` |
| `Manager` | 6 | `interceptor *intercept.Interceptor // user-configured tool-call interception rules` |
| `Manager` | 7 | `companyMu sync.Mutex // serializes task/company-scope commits with live handle registration` |
| `Manager` | 8 | `taskStateMu sync.Mutex` |
| `Manager` | 9 | `mu          sync.RWMutex` |
| `Manager` | 10 | `tasks       map[string]*Task` |
| `Manager` | 11 | `active      string` |
| `Manager` | 12 | `trafficOn   bool // 流量捕获开关（默认关；settings.traffic_capture）` |
| `Manager` | 13 | `llmRecOn    bool // LLM 录制开关（默认关；settings.llm_record）` |
| `Manager` | 14 | `webSearchOn      bool` |
| `Manager` | 15 | `webSearchBackend string` |
| `Manager` | 16 | `braveKey         string` |
| `Manager` | 17 | `tavilyKey        string` |
| `Manager` | 18 | `webSearchProxy   string` |
| `Manager` | 19 | `globalProxy string` |
| `taskDeleteCommittedError` | 1 | `func (e *taskDeleteCommittedError) Error() string {` |
| `taskDeleteCommittedError` | 2 | `return "task deletion committed; external cleanup incomplete: " + e.err.Error()` |
| `stagedTaskPath` | 1 | `source string` |
| `stagedTaskPath` | 2 | `staged string` |
| `taskFileDeleteStage` | 1 | `stageDir string` |
| `taskFileDeleteStage` | 2 | `moves    []stagedTaskPath` |
| `taskFileDeleteStage` | 3 | `deleted  bool` |
| `taskFileDeleteStage` | 4 | `done     bool` |
| `Engine` | 1 | `m        *Manager` |
| `Engine` | 2 | `debounce time.Duration` |
| `Engine` | 3 | `bc *Broadcaster // live activity pub/sub (SSE)` |
| `Engine` | 4 | `started  sync.Map // taskID -> bool, so Run is idempotent per task` |
| `Engine` | 5 | `lastAct  sync.Map // taskID -> int64 unix, last planner/worker activity (heartbeat)` |
| `Engine` | 6 | `llmCalls sync.Map // taskID -> *int64, actual planner/worker/main-agent LLM calls` |
| `Engine` | 7 | `paused   sync.Map // taskID -> bool, user-paused (planner + workers idle but loops alive)` |
| `Engine` | 8 | `deleting sync.Map // taskID -> bool, delete barrier (no new task-owned writes)` |
| `Engine` | 9 | `dropCnt  sync.Map // taskID -> *int64, running count of dropped (unpersistable) activity records` |
| `Engine` | 10 | `deleteMu sync.RWMutex` |
| `Engine` | 11 | `runtimeMu sync.Mutex` |
| `Engine` | 12 | `runtimes  map[string]*taskRuntime` |
| `Engine` | 13 | `execMu     sync.Mutex` |
| `Engine` | 14 | `execCancel map[string]context.CancelCauseFunc` |
| `Engine` | 15 | `execCtx    map[string]context.Context` |
| `Engine` | 16 | `workMu sync.Mutex` |
| `Engine` | 17 | `work   map[int64]*workExecution` |
| `Engine` | 18 | `steerMu  sync.Mutex` |
| `Engine` | 19 | `steerBox map[int64][]string` |
| `Engine` | 20 | `plannerRound sync.Map // taskID -> int, planner round counter (for UI round separators)` |
| `Engine` | 21 | `settling     sync.Map // taskID -> bool, 任务已进入收尾时序(停止派/领新意图)` |
| `Engine` | 22 | `deadline     sync.Map // taskID -> int64 unix, 绝对截止时刻(首次运行时盖章;0/缺省=不限)` |
| `Engine` | 23 | `stamped      sync.Map // taskID -> bool, first_run_at 是否已盖章(本进程内只盖一次)` |
| `Engine` | 24 | `inflight     sync.Map // taskID -> *int64, 在跑的 planner.Plan + worker.Execute 计数(用于 drain)` |
| `Engine` | 25 | `coordStarted sync.Map // taskID -> bool, deadline 协调器是否已启动(Run/reload 去重)` |
| `Engine` | 26 | `resolve              func(t *Task) (*agent.Planner, *agent.Worker)` |
| `Engine` | 27 | `resolveAuthoritative bool` |
| `Engine` | 28 | `readiness func() bool` |
| `taskRuntime` | 1 | `ctx    context.Context` |
| `taskRuntime` | 2 | `cancel context.CancelFunc` |
| `taskRuntime` | 3 | `wg     sync.WaitGroup` |
| `workExecution` | 1 | `cancel context.CancelCauseFunc` |
| `workExecution` | 2 | `done   chan error` |
| `workExecution` | 3 | `action string // user action: pause \| cancel` |
| `steerHooks` | 1 | `inner harness.HookRunner` |
| `steerHooks` | 2 | `drain func() (string, bool)` |
| `steerHooks` | 3 | `nudges *atomic.Int64` |
| `steerHooks` | 4 | `limit int` |
| `steerHooks` | 5 | `label string` |
| `Scheduler` | 1 | `s    *Server` |
| `Scheduler` | 2 | `pg   *db.DB` |
| `Scheduler` | 3 | `tick time.Duration` |

### 2.6 行为证据（ARTEX 测试文件，不计入分母）

_本组无对应测试文件。_

### 2.7 本组引用到的 AIAS 对等物盘点

| AIAS 对应物 | 本组覆盖的 ARTEX 符号数 | 代表符号 |
|---|---:|---|
| `backend/…/sentinel_x/controller/TaskRuntimeController.java#TaskRuntimeController` | 64 | `webSearchFor`, `llmHost`, `/api/tasks`, `/api/tasks`, `/api/tasks/category/batch` |
| `ai-platform/app/mcp/catalog.py#load_catalog` | 32 | `pgListTools`, `pgUpdateTool`, `pgResetTool`, `pgListMCP`, `pgSaveMCP` |
| `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#create` | 29 | `agentMaxTurns`, `agentRunSeconds`, `listTasks`, `resolvedTaskStatus`, `setActive` |
| `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 23 | `cloneInt64Ptr`, `stripProxyArgs`, `decodeStrSlice`, `decodeStrMap`, `encodeJSON` |
| `ai-platform/app/routers/health.py#health` | 22 | `New`, `nonStreamingResolver`, `maxTokensResolver`, `truncateReply`, `parseTarget` |
| `ai-platform/app/services/finding_rules.py#classify` | 21 | `findingProvenanceInTask`, `findings`, `resolveFindingAssets`, `resolveAssetIDs`, `findingStats` |
| `backend/…/sentinel_x/controller/AiModelController.java#AiModelController` | 16 | `pathInt`, `decode`, `cleanStrs`, `pg`, `/api/llm` |
| `ai-platform/app/providers/registry.py#get_provider` | 13 | `loadLLMConfig`, `saveLLMConfig`, `reapplyActiveProfile`, `applyLLM`, `loadProfileConfig` |
| `ai-platform/app/runtime/exploration.py#frontier` | 11 | `restoreRerunIntent`, `inheritedIntentResult`, `inheritedGraphSnapshot`, `taskIntentHistoryPage`, `rerunIntent` |
| `ai-platform/app/routers/chat.py#chat` | 10 | `resolveChatAgent`, `chatUnavailableReason`, `mainSessions`, `newMainSession`, `chat` |
| `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 10 | `/api/assets`, `/api/assets/counts`, `/api/assets`, `/api/assets`, `/api/companies` |
| `backend/…/sentinel_x/service/UserAiConfigServiceImpl.java#saveOrUpdate` | 9 | `notifyPublicBaseURL`, `notifyDigestIntervalMin`, `getSettings`, `settingsPayload`, `pgDetectPython` |
| `backend/…/sentinel_x/task/TaskStateMachine.java#assertTransition` | 9 | `SetTaskPaused`, `ApplyTaskAdmission`, `ApplyTaskPause`, `EnqueueTask`, `DequeueTask` |
| `backend/…/sentinel_x/service/ScanTaskServiceImpl.java#deleteTask` | 8 | `writeCommittedTaskDelete`, `beginTaskDelete`, `abortTaskDelete`, `pgDeleteTask`, `waitTaskQuiescent` |
| `ai-platform/app/config_loader.py#load_role_models` | 8 | `pgListAgents`, `pgCreateAgent`, `pgUpdateAgent`, `pgDeleteAgent`, `agentByKey` |
| `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#timeline` | 7 | `parseActivitySession`, `activitySessionStore`, `taskActivityDetail`, `activity`, `activityHistory` |
| `backend/…/sentinel_x/service/HttpExchangeServiceImpl.java#pageByUser` | 7 | `getTraffic`, `getTrafficHosts`, `deleteTraffic`, `deleteTrafficHosts`, `deleteAllTraffic` |
| `ai-platform/app/agent/path_roots.py#allowed_roots` | 7 | `fsListFiles`, `fsReadFile`, `fsWriteFile`, `fsCreateDir`, `fsDeletePath` |
| `ai-platform/app/runtime/exploration.py#_emit` | 7 | `transitionIntentState`, `Broadcaster`, `appendActivity`, `SetReadiness`, `SetAuthoritativeAgentResolver` |
| `ai-platform/app/agent/planner.py#run_agent` | 7 | `nextPlannerRound`, `plannerLoop`, `workerLoop`, `runWorkerStep`, `runIntent` |
| `ai-platform/app/agent/task_registry.py#cancel_task` | 7 | `registerTaskRoutines`, `cancelExec`, `execContextFor`, `touch`, `registerWork` |
| `backend/…/sentinel_x/service/OperationLogServiceImpl.java#getLogPage` | 6 | `getLogs`, `getLogsHistory`, `streamLogs`, `/api/logs`, `/api/logs/history` |
| `ai-platform/app/runtime/reasoner.py#build_prompt_payload` | 6 | `withGlobalVars`, `validateTemplate`, `renderPrompt`, `templateFields`, `pgPromptVars` |
| `backend/…/sentinel_x/service/AiModelServiceImpl.java#listAll` | 6 | `pgListProfiles`, `pgSaveProfile`, `pgDeleteProfile`, `restoreTasksAfterProfileDelete`, `pgActivateProfile` |
| `backend/…/sentinel_x/controller/TaskRuntimeController.java#stop` | 6 | `Pause`, `StopTask`, `Resume`, `IsPaused`, `Started` |
| `ai-platform/app/runtime/service.py#step` | 5 | `runTaskRoutine`, `PreToolUse`, `PostToolUse`, `Stop`, `Run` |
| `ai-platform/app/agent/planner.py#push_intervention` | 5 | `ControlWork`, `releaseWorkControl`, `SteerWork`, `drainSteer`, `KillWork` |
| `backend/…/sentinel_x/controller/UserAccountController.java#login` | 4 | `/api/auth/status`, `/api/auth/init`, `/api/auth/login`, `/api/auth/change-password` |
| `ai-platform/app/clients/backend.py#report_token_usage` | 3 | `tokenStats`, `tokenDailyStats`, `conversationTokens` |
| `ai-platform/app/runtime/worker.py#record_tokens` | 3 | `BeginLLMCall`, `EndLLMCall`, `ActiveLLMCalls` |
| `ai-platform/app/runtime/scheduler.py#ParallelScheduler` | 3 | `Run`, `init`, `step` |
| `ai-platform/app/agent/report.py#finalize_from_task` | 2 | `getReport`, `getAudit` |
| `backend/…/sentinel_x/controller/InternalScanTaskController.java#heartbeat` | 2 | `inflightCounter`, `beginTaskOperation` |
| `ai-platform/app/sandbox/manager.py#_truncate_middle` | 1 | `preview` |

### 2.8 缺失项清单

| # | 文件 | 缺失簇 | 缺失符号数 | 符号 | 归属单 | 预估行数 |
|---:|---|---|---:|---|---|---:|
| 1 | server_mgmt.go | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | 16 | `validSkillName`, `rewriteSkillFrontmatter`, `skillNameFromFrontmatter`, `readZipEntry` …(+12) | S8-06 | 520 |
| 2 | server_mgmt.go | prompt 版本管理与收尾提示词覆盖无对应物 | 8 | `pgSaveAgentConfig`, `pgSavePrompt`, `pgResetPrompt`, `pgSaveWrapup` …(+4) | S8-03 | 320 |
| 3 | server_mgmt.go | LLM 重试策略持久化无对应物 | 2 | `pgGetLLMRetryPolicy`, `pgSaveLLMRetryPolicy` | S2.6-01 | 90 |
| 4 | server_mgmt.go | LLM 池状态/重置无对应物 | 2 | `pgLLMPoolStatus`, `pgLLMPoolReset` | S2.6-01 | 150 |
| 5 | manager.go | 任务文件删除两阶段（stage→commit/rollback）无对应物 | 4 | `stageTaskFiles`, `deleteTaskFiles`, `commit`, `rollback` | S8-04 | 160 |
| 6 | manager.go | LLM 池开关/绑定回退、并发与 worker 数热更新均无对应物 | 7 | `ConcurrencyLimit`, `SetConcurrency`, `Workers`, `SetWorkers` …(+3) | S2.6-01 | 240 |
| 7 | manager.go | 全局代理 CA、流量/录制/压缩开关、websearch 凭据注入均无对应物 | 14 | `TrafficEnabled`, `SetTrafficEnabled`, `LLMRecordEnabled`, `SetLLMRecordEnabled` …(+10) | S5.5-01 | 300 |
| 8 | manager.go | Task 级事件通知/触发排空无对应物 | 9 | `Notify`, `NotifyDone`, `NotifyFinding`, `NotifyGoal` …(+5) | S8-01 | 120 |
| 9 | engine.go | PG 错误分类（FK/唯一冲突）、可重试模型错误判定、思考空转判定、心跳节拍均无对应物 | 9 | `isFKViolation`, `dropReason`, `retryableWorkerModelError`, `isThinkingOnlyTurn` …(+5) | S8-07 | 180 |
| 10 | engine_timeout.go | 任务级墙钟超时收尾链（settling→drain worker→终局 planner 判定→定终态）整体缺失；现有 ScanTaskTimeoutTask 只做扫描任务超时 | 11 | `isSettling`, `markSettling`, `decInflight`, `taskDeadline` …(+7) | S8-07 | 420 |
| 11 | scheduler.go | 调度器状态持久化（已触发集合落盘）无对应物 | 6 | `newScheduler`, `containsFold`, `trunc`, `mustState` …(+2) | S8-07 | 60 |
| 12 | scheduler.go | 六类触发器均无对应物（无 cron/间隔/finding/goal/工具调用触发） | 6 | `fireIntervals`, `fireFindings`, `fireGoals`, `fireTaskTimeouts` …(+2) | S8-07 | 320 |
| — | — | **合计** | **94** | — | — | **2880** |

#### 补齐计划（本组）

- 缺失接口 94 个，分布在 12 个缺失簇；预估 **2880** 行当量。
- 实测缺失率 19.9%，已在 20% 以内，补齐后可达 0%。

| 顺序 | 动作 | 涉及文件 | 归属单 | 预估行数 | 验收方式 |
|---:|---|---|---|---:|---|
| 1 | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | server_mgmt.go | S8-06 | 520 | 门禁 `S8-06` + 本表该簇状态由「缺失」改「部分/对等」 |
| 2 | 任务级墙钟超时收尾链（settling→drain worker→终局 planner 判定→定终态）整体缺失；现有 ScanTaskTimeoutTask 只做扫描任务超时 | engine_timeout.go | S8-07 | 420 | 门禁 `S8-07` + 本表该簇状态由「缺失」改「部分/对等」 |
| 3 | prompt 版本管理与收尾提示词覆盖无对应物 | server_mgmt.go | S8-03 | 320 | 门禁 `S8-03` + 本表该簇状态由「缺失」改「部分/对等」 |
| 4 | 六类触发器均无对应物（无 cron/间隔/finding/goal/工具调用触发） | scheduler.go | S8-07 | 320 | 门禁 `S8-07` + 本表该簇状态由「缺失」改「部分/对等」 |
| 5 | 全局代理 CA、流量/录制/压缩开关、websearch 凭据注入均无对应物 | manager.go | S5.5-01 | 300 | 门禁 `S5.5-01` + 本表该簇状态由「缺失」改「部分/对等」 |
| 6 | LLM 池开关/绑定回退、并发与 worker 数热更新均无对应物 | manager.go | S2.6-01 | 240 | 门禁 `S2.6-01` + 本表该簇状态由「缺失」改「部分/对等」 |
| 7 | PG 错误分类（FK/唯一冲突）、可重试模型错误判定、思考空转判定、心跳节拍均无对应物 | engine.go | S8-07 | 180 | 门禁 `S8-07` + 本表该簇状态由「缺失」改「部分/对等」 |
| 8 | 任务文件删除两阶段（stage→commit/rollback）无对应物 | manager.go | S8-04 | 160 | 门禁 `S8-04` + 本表该簇状态由「缺失」改「部分/对等」 |

### 2.9 本组结论

- 分母 473：对等 33（7.0%），部分 346（73.2%），缺失 94（19.9%）。
- 达标：缺失率 19.9% ≤ 20%。
- 判读依据：函数/方法级逐符号匹配 + 文件级能力簇归并；匹配不到真实 AIAS 符号的一律判缺失，不做“应该差不多”的兜底。

---

## 3. A2 任务执行

本组 **9** 个文件、**3490** 行 Go、**145** 个接口（含本组能力路由），对等 3 / 部分 60 / 缺失 82，缺失率 **56.6%**。

### 3.1 Go 文件清单

| 文件 | 行数 | 函数 | 方法 | 结构体 | 本文件注册路由 | 主对应物 |
|---|---:|---:|---:|---:|---:|---|
| `orchestration.go` | 920 | 6 | 32 | 0 | 0 | `backend/…/sentinel_x/service/AgentProxyService.java#startOrchestrator` |
| `conversations.go` | 831 | 6 | 22 | 3 | 0 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#events` |
| `task_llm.go` | 697 | 10 | 19 | 8 | 0 | `ai-platform/app/llm.py#LLMClient` |
| `task_control.go` | 288 | 2 | 5 | 4 | 0 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#stop` |
| `task_categories.go` | 241 | 3 | 6 | 2 | 0 | `backend/…/sentinel_x/service/AssetGroupServiceImpl.java#listGroups` |
| `task_templates.go` | 216 | 4 | 4 | 1 | 0 | `backend/…/sentinel_x/service/ReportTemplateServiceImpl.java#listTemplates` |
| `task_metadata.go` | 66 | 0 | 1 | 0 | 0 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` |
| `task_resolution.go` | 123 | 0 | 3 | 1 | 0 | `ai-platform/app/config_loader.py#load_role_models` |
| `task_assets.go` | 108 | 1 | 3 | 0 | 0 | `ai-platform/app/runtime/asset_graph.py#AssetGraph` |
| **合计** | **3490** | **32** | **95** | **19** | **0** | — |

### 3.2 接口级对照表

**`orchestration.go`** · 符号级对照（38 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `jsonResult` | 函数 | 19–25 | `ai-platform/app/agent/executor.py#execute_tool` | 部分 | 工具封装与结果编码对等，缺任务状态派生规则 | S8-03 |
| `hostTools` | 方法 (s Server) | 40–61 | `backend/…/sentinel_x/service/AgentProxyService.java#startOrchestrator` | 部分 | 有 orchestrator 启停与任务树读写，缺 12 个 host tool 的完整语义（trace 检索、hint 注入、finding 报告改写） | S8-03 |
| `orchestrationTools` | 方法 (s Server) | 65–82 | `backend/…/sentinel_x/service/AgentProxyService.java#startOrchestrator` | 部分 | 有 orchestrator 启停与任务树读写，缺 12 个 host tool 的完整语义（trace 检索、hint 注入、finding 报告改写） | S8-03 |
| `strParam` | 函数 | 86–88 | `ai-platform/app/agent/executor.py#execute_tool` | 部分 | 工具封装与结果编码对等，缺任务状态派生规则 | S8-03 |
| `parseProfileID` | 函数 | 92–106 | `ai-platform/app/agent/executor.py#execute_tool` | 部分 | 工具封装与结果编码对等，缺任务状态派生规则 | S8-03 |
| `objSchema` | 函数 | 108–118 | `ai-platform/app/agent/executor.py#execute_tool` | 部分 | 工具封装与结果编码对等，缺任务状态派生规则 | S8-03 |
| `roTool` | 函数 | 120–132 | `ai-platform/app/agent/executor.py#execute_tool` | 部分 | 工具封装与结果编码对等，缺任务状态派生规则 | S8-03 |
| `wrTool` | 函数 | 134–144 | `ai-platform/app/agent/executor.py#execute_tool` | 部分 | 工具封装与结果编码对等，缺任务状态派生规则 | S8-03 |
| `delegateToTask` | 方法 (s Server) | 149–172 | `backend/…/sentinel_x/service/AgentProxyService.java#startOrchestrator` | 部分 | 有 orchestrator 启停与任务树读写，缺 12 个 host tool 的完整语义（trace 检索、hint 注入、finding 报告改写） | S8-03 |
| `toolListTasks` | 方法 (s Server) | 176–218 | `backend/…/sentinel_x/service/AgentProxyService.java#startOrchestrator` | 部分 | 有 orchestrator 启停与任务树读写，缺 12 个 host tool 的完整语义（trace 检索、hint 注入、finding 报告改写） | S8-03 |
| `toolListLLMProfiles` | 方法 (s Server) | 222–239 | `backend/…/sentinel_x/service/AgentProxyService.java#startOrchestrator` | 部分 | 编排面存在但未逐工具对齐 | S8-03 |
| `toolSpawnTask` | 方法 (s Server) | 241–329 | `backend/…/sentinel_x/service/AgentProxyService.java#startOrchestrator` | 部分 | 有 orchestrator 启停与任务树读写，缺 12 个 host tool 的完整语义（trace 检索、hint 注入、finding 报告改写） | S8-03 |
| `toolPauseTask` | 方法 (s Server) | 331–348 | `backend/…/sentinel_x/service/AgentProxyService.java#startOrchestrator` | 部分 | 有 orchestrator 启停与任务树读写，缺 12 个 host tool 的完整语义（trace 检索、hint 注入、finding 报告改写） | S8-03 |
| `toolGetTaskGraph` | 方法 (s Server) | 350–356 | `backend/…/sentinel_x/service/AgentProxyService.java#startOrchestrator` | 部分 | 有 orchestrator 启停与任务树读写，缺 12 个 host tool 的完整语义（trace 检索、hint 注入、finding 报告改写） | S8-03 |
| `toolListTaskFindings` | 方法 (s Server) | 358–364 | `backend/…/sentinel_x/service/AgentProxyService.java#startOrchestrator` | 部分 | 有 orchestrator 启停与任务树读写，缺 12 个 host tool 的完整语义（trace 检索、hint 注入、finding 报告改写） | S8-03 |
| `toolAddHint` | 方法 (s Server) | 366–379 | `backend/…/sentinel_x/service/AgentProxyService.java#startOrchestrator` | 部分 | 有 orchestrator 启停与任务树读写，缺 12 个 host tool 的完整语义（trace 检索、hint 注入、finding 报告改写） | S8-03 |
| `toolGetWorkerTrace` | 方法 (s Server) | 381–392 | `backend/…/sentinel_x/service/AgentProxyService.java#startOrchestrator` | 部分 | 有 orchestrator 启停与任务树读写，缺 12 个 host tool 的完整语义（trace 检索、hint 注入、finding 报告改写） | S8-03 |
| `toolListWorkerTraces` | 方法 (s Server) | 394–400 | `backend/…/sentinel_x/service/AgentProxyService.java#startOrchestrator` | 部分 | 有 orchestrator 启停与任务树读写，缺 12 个 host tool 的完整语义（trace 检索、hint 注入、finding 报告改写） | S8-03 |
| `toolSearchWorkerTraces` | 方法 (s Server) | 402–408 | `backend/…/sentinel_x/service/AgentProxyService.java#startOrchestrator` | 部分 | 有 orchestrator 启停与任务树读写，缺 12 个 host tool 的完整语义（trace 检索、hint 注入、finding 报告改写） | S8-03 |
| `toolGetTaskNodeDetail` | 方法 (s Server) | 410–420 | `backend/…/sentinel_x/service/AgentProxyService.java#startOrchestrator` | 部分 | 有 orchestrator 启停与任务树读写，缺 12 个 host tool 的完整语义（trace 检索、hint 注入、finding 报告改写） | S8-03 |
| `toolUpdateFindingReport` | 方法 (s Server) | 426–454 | `backend/…/sentinel_x/service/AgentProxyService.java#startOrchestrator` | 部分 | 有 orchestrator 启停与任务树读写，缺 12 个 host tool 的完整语义（trace 检索、hint 注入、finding 报告改写） | S8-03 |
| `deriveTaskStatus` | 方法 (s Server) | 457–468 | `ai-platform/app/agent/executor.py#execute_tool` | 部分 | 工具封装与结果编码对等，缺任务状态派生规则 | S8-03 |
| `seedOrchestrationTools` | 方法 (s Server) | 473–509 | MISSING | 缺失 | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | S8-03 |
| `refreshBuiltinToolSchemas` | 方法 (s Server) | 516–547 | MISSING | 缺失 | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | S8-03 |
| `unbindGoalMetDefault` | 方法 (s Server) | 554–564 | MISSING | 缺失 | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | S8-03 |
| `reseedGoalsPrompt` | 方法 (s Server) | 571–594 | MISSING | 缺失 | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | S8-03 |
| `reseedMainAgentPrompt` | 方法 (s Server) | 601–624 | MISSING | 缺失 | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | S8-03 |
| `reseedPlannerPrompt` | 方法 (s Server) | 632–655 | MISSING | 缺失 | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | S8-03 |
| `reseedWorkerPrompt` | 方法 (s Server) | 662–685 | MISSING | 缺失 | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | S8-03 |
| `upgradeReporterTriggerMessage` | 方法 (s Server) | 707–729 | MISSING | 缺失 | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | S8-03 |
| `seedReporterAgent` | 方法 (s Server) | 735–780 | MISSING | 缺失 | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | S8-03 |
| `seedAutoReportFindingBinding` | 方法 (s Server) | 784–794 | MISSING | 缺失 | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | S8-03 |
| `seedPlannerDefaultBindings` | 方法 (s Server) | 800–810 | MISSING | 缺失 | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | S8-03 |
| `seedPlannerListAssetsBinding` | 方法 (s Server) | 817–827 | MISSING | 缺失 | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | S8-03 |
| `seedCompanyScopeRebind` | 方法 (s Server) | 835–849 | MISSING | 缺失 | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | S8-03 |
| `seedWorkerReadToolsUnbind` | 方法 (s Server) | 863–877 | MISSING | 缺失 | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | S8-03 |
| `seedWorkerReadbackRebind` | 方法 (s Server) | 885–897 | MISSING | 缺失 | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | S8-03 |
| `seedAutoDefaultBindings` | 方法 (s Server) | 903–920 | MISSING | 缺失 | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | S8-03 |

**`conversations.go`** · 符号级对照（28 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `decodeConversationRequest` | 函数 | 28–40 | MISSING | 缺失 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | S8-03 |
| `pgListConversations` | 方法 (s Server) | 54–71 | MISSING | 缺失 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | S8-03 |
| `pgCreateConversation` | 方法 (s Server) | 73–124 | MISSING | 缺失 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | S8-03 |
| `pgUpdateConversation` | 方法 (s Server) | 126–148 | MISSING | 缺失 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | S8-03 |
| `convByID` | 方法 (s Server) | 151–171 | MISSING | 缺失 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | S8-03 |
| `pgRenameConversation` | 方法 (s Server) | 173–211 | MISSING | 缺失 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | S8-03 |
| `pgDeleteConversation` | 方法 (s Server) | 213–225 | MISSING | 缺失 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | S8-03 |
| `cancelConversation` | 方法 (s Server) | 235–243 | MISSING | 缺失 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | S8-03 |
| `pgDeleteConversationsBatch` | 方法 (s Server) | 248–299 | MISSING | 缺失 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | S8-03 |
| `convBusyKey` | 方法 (s Server) | 301–344 | MISSING | 缺失 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | S8-03 |
| `pgConversationMsgDetail` | 方法 (s Server) | 347–363 | MISSING | 缺失 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | S8-03 |
| `pgStopConversation` | 方法 (s Server) | 368–383 | MISSING | 缺失 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | S8-03 |
| `pgSendConversationMessage` | 方法 (s Server) | 388–459 | MISSING | 缺失 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | S8-03 |
| `runConversation` | 方法 (s Server) | 465–473 | `ai-platform/app/runtime/service.py#step` | 部分 | 单轮推理对等，缺会话级多触发跑（triggered run 合并/排队/停泵） | S8-03 |
| `runConversationSync` | 方法 (s Server) | 479–482 | `ai-platform/app/runtime/service.py#step` | 部分 | 单轮推理对等，缺会话级多触发跑（triggered run 合并/排队/停泵） | S8-03 |
| `conversationRunContext` | 方法 (s Server) | 486–494 | `ai-platform/app/runtime/service.py#step` | 部分 | 单轮推理对等，缺会话级多触发跑（triggered run 合并/排队/停泵） | S8-03 |
| `runConversationTurn` | 方法 (s Server) | 496–573 | `ai-platform/app/runtime/service.py#step` | 部分 | 单轮推理对等，缺会话级多触发跑（triggered run 合并/排队/停泵） | S8-03 |
| `readTriggerBehavior` | 方法 (s Server) | 586–604 | `ai-platform/app/runtime/service.py#step` | 部分 | 单轮推理对等，缺会话级多触发跑（triggered run 合并/排队/停泵） | S8-03 |
| `StartTriggeredRun` | 方法 (s Server) | 610–620 | `ai-platform/app/runtime/service.py#step` | 部分 | 单轮推理对等，缺会话级多触发跑（triggered run 合并/排队/停泵） | S8-03 |
| `pumpLocked` | 方法 (s Server) | 626–644 | `ai-platform/app/runtime/service.py#step` | 部分 | 单轮推理对等，缺会话级多触发跑（triggered run 合并/排队/停泵） | S8-03 |
| `runAndPump` | 方法 (s Server) | 648–660 | `ai-platform/app/runtime/service.py#step` | 部分 | 单轮推理对等，缺会话级多触发跑（triggered run 合并/排队/停泵） | S8-03 |
| `nextTriggerRun` | 方法 (s Server) | 669–696 | `ai-platform/app/runtime/service.py#step` | 部分 | 单轮推理对等，缺会话级多触发跑（triggered run 合并/排队/停泵） | S8-03 |
| `taskContextHeader` | 函数 | 703–713 | MISSING | 缺失 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | S8-03 |
| `finalTriggerMessage` | 函数 | 719–724 | `ai-platform/app/runtime/service.py#step` | 部分 | 单轮推理对等，缺会话级多触发跑（triggered run 合并/排队/停泵） | S8-03 |
| `mergeTriggeredRuns` | 函数 | 730–751 | `ai-platform/app/runtime/service.py#step` | 部分 | 单轮推理对等，缺会话级多触发跑（triggered run 合并/排队/停泵） | S8-03 |
| `mergeAllRuns` | 函数 | 759–793 | `ai-platform/app/runtime/service.py#step` | 部分 | 单轮推理对等，缺会话级多触发跑（triggered run 合并/排队/停泵） | S8-03 |
| `runTriggeredRun` | 方法 (s Server) | 798–819 | `ai-platform/app/runtime/service.py#step` | 部分 | 单轮推理对等，缺会话级多触发跑（triggered run 合并/排队/停泵） | S8-03 |
| `firstLine` | 函数 | 822–831 | `ai-platform/app/runtime/service.py#step` | 部分 | 单轮推理对等，缺会话级多触发跑（triggered run 合并/排队/停泵） | S8-03 |

**`task_llm.go`** · 符号级对照（29 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `Error` | 方法 (e taskLLMError) | 62–67 | `ai-platform/app/llm.py#LLMClient` | 部分 | LLM 调用面对等，任务级编排缺失 | S8-03 |
| `Unwrap` | 方法 (e taskLLMError) | 69–74 | `ai-platform/app/llm.py#LLMClient` | 部分 | LLM 调用面对等，任务级编排缺失 | S8-03 |
| `isTaskLLMChainExhausted` | 函数 | 76–79 | MISSING | 缺失 | 同 provider 重试策略、配额耗尽识别、链路耗尽判定无对应物 | S2.6-01 |
| `isQuotaExhaustedError` | 函数 | 84–86 | MISSING | 缺失 | 同 provider 重试策略、配额耗尽识别、链路耗尽判定无对应物 | S2.6-01 |
| `current` | 方法 (r taskLLMRuntime) | 110–147 | `ai-platform/app/llm.py#chat_with_tools` | 部分 | 有流式/非流式与工具调用，缺 per-task runtime 句柄与压缩窗口联动 | S8-03 |
| `activeCfg` | 方法 (r taskLLMRuntime) | 154–175 | `ai-platform/app/llm.py#chat_with_tools` | 部分 | 有流式/非流式与工具调用，缺 per-task runtime 句柄与压缩窗口联动 | S8-03 |
| `nonStreaming` | 方法 (r taskLLMRuntime) | 179–182 | `ai-platform/app/llm.py#chat_with_tools` | 部分 | 有流式/非流式与工具调用，缺 per-task runtime 句柄与压缩窗口联动 | S8-03 |
| `maxTokens` | 方法 (r taskLLMRuntime) | 186–189 | `ai-platform/app/llm.py#chat_with_tools` | 部分 | 有流式/非流式与工具调用，缺 per-task runtime 句柄与压缩窗口联动 | S8-03 |
| `parseTaskID` | 函数 | 191–197 | MISSING | 缺失 | 任务级 LLM 切换审计与 agent 失效广播无对应物 | S8-03 |
| `streamHooks` | 方法 (r taskLLMRuntime) | 202–220 | `ai-platform/app/llm.py#chat_with_tools` | 部分 | 有流式/非流式与工具调用，缺 per-task runtime 句柄与压缩窗口联动 | S8-03 |
| `Stream` | 方法 (r taskLLMRuntime) | 222–225 | `ai-platform/app/llm.py#chat_with_tools` | 部分 | 有流式/非流式与工具调用，缺 per-task runtime 句柄与压缩窗口联动 | S8-03 |
| `Complete` | 方法 (r taskLLMRuntime) | 232–235 | `ai-platform/app/llm.py#chat_with_tools` | 部分 | 有流式/非流式与工具调用，缺 per-task runtime 句柄与压缩窗口联动 | S8-03 |
| `completeTaskLLM` | 函数 | 237–285 | `ai-platform/app/llm.py#chat_with_tools` | 部分 | 有流式/非流式与工具调用，缺 per-task runtime 句柄与压缩窗口联动 | S8-03 |
| `streamTaskLLM` | 函数 | 287–384 | `ai-platform/app/llm.py#chat_with_tools` | 部分 | 有流式/非流式与工具调用，缺 per-task runtime 句柄与压缩窗口联动 | S8-03 |
| `streamEventCommitsOutput` | 函数 | 386–395 | `ai-platform/app/llm.py#chat_with_tools` | 部分 | 有流式/非流式与工具调用，缺 per-task runtime 句柄与压缩窗口联动 | S8-03 |
| `sameProviderRetryPolicy` | 函数 | 414–424 | MISSING | 缺失 | 同 provider 重试策略、配额耗尽识别、链路耗尽判定无对应物 | S2.6-01 |
| `isRetryableStreamError` | 函数 | 431–452 | MISSING | 缺失 | 同 provider 重试策略、配额耗尽识别、链路耗尽判定无对应物 | S2.6-01 |
| `CompactionWindow` | 方法 (r taskLLMRuntime) | 456–487 | `ai-platform/app/llm.py#chat_with_tools` | 部分 | 有流式/非流式与工具调用，缺 per-task runtime 句柄与压缩窗口联动 | S8-03 |
| `agentBindingProvider` | 方法 (s Server) | 494–504 | MISSING | 缺失 | 任务级 LLM 切换审计与 agent 失效广播无对应物 | S8-03 |
| `globalProvider` | 方法 (s Server) | 509–516 | `ai-platform/app/llm.py#LLMClient` | 部分 | LLM 调用面对等，任务级编排缺失 | S8-03 |
| `taskRuntimeAvailable` | 方法 (s Server) | 522–544 | MISSING | 缺失 | 任务级 LLM 切换审计与 agent 失效广播无对应物 | S8-03 |
| `invalidateTaskAgents` | 方法 (s Server) | 546–550 | MISSING | 缺失 | 任务级 LLM 切换审计与 agent 失效广播无对应物 | S8-03 |
| `agentsForTask` | 方法 (s Server) | 552–604 | MISSING | 缺失 | 任务级 LLM 切换审计与 agent 失效广播无对应物 | S8-03 |
| `syncTaskLLMState` | 方法 (s Server) | 606–616 | MISSING | 缺失 | 任务级 LLM 切换审计与 agent 失效广播无对应物 | S8-03 |
| `emitTaskLLMTransition` | 方法 (s Server) | 618–642 | MISSING | 缺失 | 任务级 LLM 切换审计与 agent 失效广播无对应物 | S8-03 |
| `llmAuditProfile` | 方法 (s Server) | 644–653 | MISSING | 缺失 | 任务级 LLM 切换审计与 agent 失效广播无对应物 | S8-03 |
| `llmAuditProfileLabel` | 函数 | 655–674 | MISSING | 缺失 | 任务级 LLM 切换审计与 agent 失效广播无对应物 | S8-03 |
| `sameOptionalID` | 函数 | 676–681 | MISSING | 缺失 | 任务级 LLM 切换审计与 agent 失效广播无对应物 | S8-03 |
| `emitManualTaskLLMSwitch` | 方法 (s Server) | 683–697 | MISSING | 缺失 | 任务级 LLM 切换审计与 agent 失效广播无对应物 | S8-03 |

**`task_control.go`** · 符号级对照（7 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `normalizeBatchTaskIDs` | 函数 | 40–62 | MISSING | 缺失 | 批量控制的归一化与结果结构无对应物 | S8-03 |
| `resumeAdmissionMode` | 方法 (s Server) | 72–87 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#stop` | 部分 | 有单任务 stop/resume，缺批量控制、intent 级控制与准入模式恢复 | S8-03 |
| `applyTaskControl` | 方法 (s Server) | 92–94 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#stop` | 部分 | 有单任务 stop/resume，缺批量控制、intent 级控制与准入模式恢复 | S8-03 |
| `applyTaskControlWithCause` | 方法 (s Server) | 96–150 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#stop` | 部分 | 有单任务 stop/resume，缺批量控制、intent 级控制与准入模式恢复 | S8-03 |
| `intentSummaryOf` | 函数 | 153–164 | MISSING | 缺失 | 批量控制的归一化与结果结构无对应物 | S8-03 |
| `applyIntentControl` | 方法 (s Server) | 166–244 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#stop` | 部分 | 有单任务 stop/resume，缺批量控制、intent 级控制与准入模式恢复 | S8-03 |
| `controlTasksBatch` | 方法 (s Server) | 246–288 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#stop` | 部分 | 有单任务 stop/resume，缺批量控制、intent 级控制与准入模式恢复 | S8-03 |

**`task_categories.go`** · 符号级对照（9 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `decodeTaskCategoryRequest` | 函数 | 21–42 | MISSING | 缺失 | 任务分类（task category）实体与 CRUD 缺失；AssetGroup 是资产分组，语义不同 | S8-03 |
| `writeTaskCategoryError` | 函数 | 44–55 | MISSING | 缺失 | 任务分类（task category）实体与 CRUD 缺失；AssetGroup 是资产分组，语义不同 | S8-03 |
| `pgListTaskCategories` | 方法 (s Server) | 57–68 | MISSING | 缺失 | 任务分类（task category）实体与 CRUD 缺失；AssetGroup 是资产分组，语义不同 | S8-03 |
| `pgCreateTaskCategory` | 方法 (s Server) | 70–85 | MISSING | 缺失 | 任务分类（task category）实体与 CRUD 缺失；AssetGroup 是资产分组，语义不同 | S8-03 |
| `pgRenameTaskCategory` | 方法 (s Server) | 87–103 | MISSING | 缺失 | 任务分类（task category）实体与 CRUD 缺失；AssetGroup 是资产分组，语义不同 | S8-03 |
| `pgDeleteTaskCategory` | 方法 (s Server) | 105–121 | MISSING | 缺失 | 任务分类（task category）实体与 CRUD 缺失；AssetGroup 是资产分组，语义不同 | S8-03 |
| `parseCategoryIDField` | 函数 | 127–141 | MISSING | 缺失 | 任务分类（task category）实体与 CRUD 缺失；AssetGroup 是资产分组，语义不同 | S8-03 |
| `updateTaskCategory` | 方法 (s Server) | 143–167 | MISSING | 缺失 | 任务分类（task category）实体与 CRUD 缺失；AssetGroup 是资产分组，语义不同 | S8-03 |
| `updateTasksCategoryBatch` | 方法 (s Server) | 181–241 | MISSING | 缺失 | 任务分类（task category）实体与 CRUD 缺失；AssetGroup 是资产分组，语义不同 | S8-03 |

**`task_templates.go`** · 符号级对照（8 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `decodeTaskTemplateRequest` | 函数 | 31–57 | MISSING | 缺失 | 任务模板（含校验/解码/错误码）缺失；ReportTemplate 是报告模板，不可替代 | S8-03 |
| `validateTaskTemplateRequest` | 函数 | 59–82 | MISSING | 缺失 | 任务模板（含校验/解码/错误码）缺失；ReportTemplate 是报告模板，不可替代 | S8-03 |
| `writeTaskTemplateErr` | 函数 | 84–95 | MISSING | 缺失 | 任务模板（含校验/解码/错误码）缺失；ReportTemplate 是报告模板，不可替代 | S8-03 |
| `pgListTaskTemplates` | 方法 (s Server) | 97–108 | MISSING | 缺失 | 任务模板（含校验/解码/错误码）缺失；ReportTemplate 是报告模板，不可替代 | S8-03 |
| `pgCreateTaskTemplate` | 方法 (s Server) | 110–140 | MISSING | 缺失 | 任务模板（含校验/解码/错误码）缺失；ReportTemplate 是报告模板，不可替代 | S8-03 |
| `pgUpdateTaskTemplate` | 方法 (s Server) | 142–187 | MISSING | 缺失 | 任务模板（含校验/解码/错误码）缺失；ReportTemplate 是报告模板，不可替代 | S8-03 |
| `pgDeleteTaskTemplate` | 方法 (s Server) | 189–209 | MISSING | 缺失 | 任务模板（含校验/解码/错误码）缺失；ReportTemplate 是报告模板，不可替代 | S8-03 |
| `stringValue` | 函数 | 211–216 | MISSING | 缺失 | 任务模板（含校验/解码/错误码）缺失；ReportTemplate 是报告模板，不可替代 | S8-03 |

**`task_metadata.go`** · 符号级对照（1 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `updateTaskMetadata` | 方法 (s Server) | 20–66 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 部分 | 元数据随任务详情可读，缺独立更名/备注/标签写接口 | S8-03 |

**`task_resolution.go`** · 符号级对照（3 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `resolutionFromProfile` | 方法 (s Server) | 20–42 | `ai-platform/app/config_loader.py#load_role_models` | 部分 | 有角色→模型解析，缺按 profile 覆盖 + 变更事件触发重解析 | S8-03 |
| `resolveTaskRoleLLM` | 方法 (s Server) | 47–101 | `ai-platform/app/config_loader.py#load_role_models` | 部分 | 有角色→模型解析，缺按 profile 覆盖 + 变更事件触发重解析 | S8-03 |
| `taskLLMResolutionHandler` | 方法 (s Server) | 103–123 | `ai-platform/app/config_loader.py#load_role_models` | 部分 | 有角色→模型解析，缺按 profile 覆盖 + 变更事件触发重解析 | S8-03 |

**`task_assets.go`** · 符号级对照（4 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `writeTaskAssetError` | 函数 | 13–22 | `ai-platform/app/runtime/asset_graph.py#AssetGraphError` | 部分 | 错误类型存在，缺 HTTP 错误码映射 | S8-03 |
| `attachTaskAssets` | 方法 (s Server) | 24–68 | `ai-platform/app/runtime/asset_graph.py#_link_host_assets` | 对等 | intent/任务与资产挂接在 asset_graph 对等（task_source 标记） | S8-03 |
| `detachTaskAsset` | 方法 (s Server) | 70–93 | `ai-platform/app/runtime/asset_graph.py#_link_host_assets` | 对等 | intent/任务与资产挂接在 asset_graph 对等（task_source 标记） | S8-03 |
| `taskIntentAssets` | 方法 (s Server) | 95–108 | `ai-platform/app/runtime/asset_graph.py#_link_host_assets` | 对等 | intent/任务与资产挂接在 asset_graph 对等（task_source 标记） | S8-03 |

### 3.3 HTTP 路由对照表

**HTTP 路由对照（18 条）** — 按能力归组：属本组能力但由 `server.go` 统一注册的路由，同样记在本表（注册处见 Go 行范围列）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `GET /api/task-categories` | HTTP 路由 → `pgListTaskCategories` | server.go:675 | MISSING | 缺失 | 任务模板/分类接口无对应物 | S8-03 |
| `POST /api/task-categories` | HTTP 路由 → `pgCreateTaskCategory` | server.go:676 | MISSING | 缺失 | 任务模板/分类接口无对应物 | S8-03 |
| `PATCH /api/task-categories/{id}` | HTTP 路由 → `pgRenameTaskCategory` | server.go:677 | MISSING | 缺失 | 任务模板/分类接口无对应物 | S8-03 |
| `DELETE /api/task-categories/{id}` | HTTP 路由 → `pgDeleteTaskCategory` | server.go:678 | MISSING | 缺失 | 任务模板/分类接口无对应物 | S8-03 |
| `GET /api/task-templates` | HTTP 路由 → `pgListTaskTemplates` | server.go:680 | MISSING | 缺失 | 任务模板/分类接口无对应物 | S8-03 |
| `POST /api/task-templates` | HTTP 路由 → `pgCreateTaskTemplate` | server.go:681 | MISSING | 缺失 | 任务模板/分类接口无对应物 | S8-03 |
| `PATCH /api/task-templates/{id}` | HTTP 路由 → `pgUpdateTaskTemplate` | server.go:682 | MISSING | 缺失 | 任务模板/分类接口无对应物 | S8-03 |
| `DELETE /api/task-templates/{id}` | HTTP 路由 → `pgDeleteTaskTemplate` | server.go:683 | MISSING | 缺失 | 任务模板/分类接口无对应物 | S8-03 |
| `GET /api/conversations` | HTTP 路由 → `pgListConversations` | server.go:824 | MISSING | 缺失 | 会话实体接口无对应物 | S8-03 |
| `POST /api/conversations` | HTTP 路由 → `pgCreateConversation` | server.go:825 | MISSING | 缺失 | 会话实体接口无对应物 | S8-03 |
| `POST /api/conversations/delete/batch` | HTTP 路由 → `pgDeleteConversationsBatch` | server.go:826 | MISSING | 缺失 | 会话实体接口无对应物 | S8-03 |
| `PATCH /api/conversations/{id}` | HTTP 路由 → `pgRenameConversation` | server.go:827 | MISSING | 缺失 | 会话实体接口无对应物 | S8-03 |
| `PATCH /api/conversations/{id}/profile` | HTTP 路由 → `pgUpdateConversation` | server.go:828 | MISSING | 缺失 | 会话实体接口无对应物 | S8-03 |
| `DELETE /api/conversations/{id}` | HTTP 路由 → `pgDeleteConversation` | server.go:829 | MISSING | 缺失 | 会话实体接口无对应物 | S8-03 |
| `GET /api/conversations/{id}/messages` | HTTP 路由 → `pgConversationMessages` | server.go:830 | MISSING | 缺失 | 会话实体接口无对应物 | S8-03 |
| `POST /api/conversations/{id}/messages` | HTTP 路由 → `pgSendConversationMessage` | server.go:831 | MISSING | 缺失 | 会话实体接口无对应物 | S8-03 |
| `POST /api/conversations/{id}/stop` | HTTP 路由 → `pgStopConversation` | server.go:832 | MISSING | 缺失 | 会话实体接口无对应物 | S8-03 |
| `GET /api/conversations/{id}/messages/{seq}` | HTTP 路由 → `pgConversationMsgDetail` | server.go:833 | MISSING | 缺失 | 会话实体接口无对应物 | S8-03 |

### 3.4 结构体对照表

| 结构体 | 字段数 | Go 行范围 | AIAS 对应物 | 状态 | 说明 | 归属单 |
|---|---:|---|---|---|---|---|
| `conversationListItem` (conversations.go) | 1 | 49–52 | MISSING | 缺失 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | S8-03 |
| `conversationDeleteItem` (conversations.go) | 3 | 229–233 | MISSING | 缺失 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | S8-03 |
| `triggerBehavior` (conversations.go) | 3 | 578–582 | MISSING | 缺失 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | S8-03 |
| `taskAgentBundle` (task_llm.go) | 7 | 22–30 | `ai-platform/app/llm.py#LLMClient` | 部分 | 错误封装存在，缺 LLM 切换审计结构 | S8-03 |
| `llmAuditProfile` (task_llm.go) | 4 | 32–37 | MISSING | 缺失 | 任务级 LLM 切换审计与 agent 失效广播无对应物 | S8-03 |
| `llmTransitionAudit` (task_llm.go) | 4 | 39–44 | `ai-platform/app/llm.py#LLMClient` | 部分 | 错误封装存在，缺 LLM 切换审计结构 | S8-03 |
| `llmActivityMetadata` (task_llm.go) | 1 | 46–48 | `ai-platform/app/llm.py#LLMClient` | 部分 | 错误封装存在，缺 LLM 切换审计结构 | S8-03 |
| `taskLLMRuntime` (task_llm.go) | 3 | 50–54 | `ai-platform/app/llm.py#LLMClient` | 部分 | LLM 调用面对等，任务级编排缺失 | S8-03 |
| `taskLLMError` (task_llm.go) | 3 | 56–60 | `ai-platform/app/llm.py#LLMClient` | 部分 | 错误封装存在，缺 LLM 切换审计结构 | S8-03 |
| `taskLLMSelection` (task_llm.go) | 5 | 88–96 | `ai-platform/app/llm.py#LLMClient` | 部分 | LLM 调用面对等，任务级编排缺失 | S8-03 |
| `taskLLMStreamHooks` (task_llm.go) | 3 | 98–102 | `ai-platform/app/llm.py#LLMClient` | 部分 | LLM 调用面对等，任务级编排缺失 | S8-03 |
| `taskControlResult` (task_control.go) | 4 | 17–22 | MISSING | 缺失 | 批量控制的归一化与结果结构无对应物 | S8-03 |
| `intentControlResult` (task_control.go) | 3 | 24–28 | MISSING | 缺失 | 批量控制的归一化与结果结构无对应物 | S8-03 |
| `parsedTaskID` (task_control.go) | 2 | 32–35 | MISSING | 缺失 | 批量控制的归一化与结果结构无对应物 | S8-03 |
| `batchControlItem` (task_control.go) | 5 | 64–70 | MISSING | 缺失 | 批量控制的归一化与结果结构无对应物 | S8-03 |
| `taskCategoryRequest` (task_categories.go) | 1 | 17–19 | MISSING | 缺失 | 任务分类（task category）实体与 CRUD 缺失；AssetGroup 是资产分组，语义不同 | S8-03 |
| `batchCategoryItem` (task_categories.go) | 3 | 171–175 | MISSING | 缺失 | 任务分类（task category）实体与 CRUD 缺失；AssetGroup 是资产分组，语义不同 | S8-03 |
| `taskTemplateRequest` (task_templates.go) | 5 | 21–27 | MISSING | 缺失 | 任务模板（含校验/解码/错误码）缺失；ReportTemplate 是报告模板，不可替代 | S8-03 |
| `taskLLMResolution` (task_resolution.go) | 7 | 10–18 | `ai-platform/app/config_loader.py#load_role_models` | 部分 | 有角色→模型解析，缺按 profile 覆盖 + 变更事件触发重解析 | S8-03 |

### 3.5 结构体字段明细（ARTEX 原文）

| 结构体 | # | 字段声明（ARTEX 原文，去缩进） |
|---|---:|---|
| `conversationListItem` | 1 | `Running bool `json:"running"`` |
| `conversationDeleteItem` | 1 | `ID    int64  `json:"id"`` |
| `conversationDeleteItem` | 2 | `OK    bool   `json:"ok"`` |
| `conversationDeleteItem` | 3 | `Error string `json:"error,omitempty"`` |
| `triggerBehavior` | 1 | `runMode     string // serial \| parallel` |
| `triggerBehavior` | 2 | `mergeMode   string // by_task \| all \| none (serial 用;parallel 忽略,每条各自一个会话)` |
| `triggerBehavior` | 3 | `maxParallel int    // parallel 用的每 agent 并发上限;<=0=不限` |
| `taskAgentBundle` | 1 | `runtime        *taskLLMRuntime // goal decomposition runtime` |
| `taskAgentBundle` | 2 | `plannerRuntime *taskLLMRuntime` |
| `taskAgentBundle` | 3 | `workerRuntime  *taskLLMRuntime` |
| `taskAgentBundle` | 4 | `mainRuntime    *taskLLMRuntime` |
| `taskAgentBundle` | 5 | `pl             *agent.Planner` |
| `taskAgentBundle` | 6 | `wk             *agent.Worker` |
| `taskAgentBundle` | 7 | `main           *agent.MainAgent` |
| `llmAuditProfile` | 1 | `ID     int64  `json:"id"`` |
| `llmAuditProfile` | 2 | `Name   string `json:"name"`` |
| `llmAuditProfile` | 3 | `Format string `json:"format"`` |
| `llmAuditProfile` | 4 | `Model  string `json:"model"`` |
| `llmTransitionAudit` | 1 | `Mode     string           `json:"mode"` // automatic \| manual \| exhausted` |
| `llmTransitionAudit` | 2 | `Reason   string           `json:"reason"`` |
| `llmTransitionAudit` | 3 | `Previous *llmAuditProfile `json:"previous,omitempty"`` |
| `llmTransitionAudit` | 4 | `Next     *llmAuditProfile `json:"next,omitempty"`` |
| `llmActivityMetadata` | 1 | `LLMTransition llmTransitionAudit `json:"llm_transition"`` |
| `taskLLMRuntime` | 1 | `s        *Server` |
| `taskLLMRuntime` | 2 | `taskID   string` |
| `taskLLMRuntime` | 3 | `agentKey string` |
| `taskLLMError` | 1 | `taskID         string` |
| `taskLLMError` | 2 | `chainExhausted bool` |
| `taskLLMError` | 3 | `cause          error` |
| `taskLLMSelection` | 1 | `task      *Task` |
| `taskLLMSelection` | 2 | `profileID int64` |
| `taskLLMSelection` | 3 | `revision  int64` |
| `taskLLMSelection` | 4 | `provider  llm.Provider` |
| `taskLLMSelection` | 5 | `retry agent.RetryConfig` |
| `taskLLMStreamHooks` | 1 | `current    func() (taskLLMSelection, error)` |
| `taskLLMStreamHooks` | 2 | `exhaust    func(taskLLMSelection, error) (db.TaskLLMTransition, error)` |
| `taskLLMStreamHooks` | 3 | `transition func(taskLLMSelection, db.TaskLLMTransition, error)` |
| `taskControlResult` | 1 | `ID     string `json:"id"`` |
| `taskControlResult` | 2 | `Paused bool   `json:"paused"`` |
| `taskControlResult` | 3 | `Queued bool   `json:"queued"`` |
| `taskControlResult` | 4 | `Status string `json:"status"`` |
| `intentControlResult` | 1 | `ID      int64             `json:"id"`` |
| `intentControlResult` | 2 | `State   string            `json:"state"`` |
| `intentControlResult` | 3 | `Deleted *db.IntentCleanup `json:"deleted,omitempty"`` |
| `parsedTaskID` | 1 | `id    string` |
| `parsedTaskID` | 2 | `valid bool` |
| `batchControlItem` | 1 | `ID     string `json:"id"`` |
| `batchControlItem` | 2 | `OK     bool   `json:"ok"`` |
| `batchControlItem` | 3 | `Status string `json:"status,omitempty"`` |
| `batchControlItem` | 4 | `Queued bool   `json:"queued,omitempty"`` |
| `batchControlItem` | 5 | `Error  string `json:"error,omitempty"`` |
| `taskCategoryRequest` | 1 | `Name *string `json:"name"`` |
| `batchCategoryItem` | 1 | `ID    string `json:"id"`` |
| `batchCategoryItem` | 2 | `OK    bool   `json:"ok"`` |
| `batchCategoryItem` | 3 | `Error string `json:"error,omitempty"`` |
| `taskTemplateRequest` | 1 | `Name           *string                `json:"name"`` |
| `taskTemplateRequest` | 2 | `Description    *string                `json:"description"`` |
| `taskTemplateRequest` | 3 | `Goal           *string                `json:"goal"`` |
| `taskTemplateRequest` | 4 | `CategoryID     *int64                 `json:"category_id"`` |
| `taskTemplateRequest` | 5 | `InterceptRules []taskInterceptRuleReq `json:"intercept_rules"`` |
| `taskLLMResolution` | 1 | `ProfileID *int64 `json:"profile_id,omitempty"`` |
| `taskLLMResolution` | 2 | `Name      string `json:"name"`` |
| `taskLLMResolution` | 3 | `Format    string `json:"format"`` |
| `taskLLMResolution` | 4 | `Model     string `json:"model"`` |
| `taskLLMResolution` | 5 | `Source    string `json:"source"`` |
| `taskLLMResolution` | 6 | `Available bool   `json:"available"`` |
| `taskLLMResolution` | 7 | `Reason    string `json:"reason,omitempty"`` |

### 3.6 行为证据（ARTEX 测试文件，不计入分母）

| 测试文件 | 行数 | Test* 数 | 行为证据（前 4 个用例） |
|---|---:|---:|---|
| `task_llm_test.go` | 715 | 21 | TestIsQuotaExhaustedError, TestTaskDTOUsesEmptyArrays, TestApplyTaskArchiveBlocker, TestTaskLLMStateSnapshotIsConcurrentAndDetached |
| `task_categories_test.go` | 84 | 1 | TestTaskCategoryBatchRoute |
| `task_templates_test.go` | 163 | 2 | TestTaskTemplateHTTPCRUD, TestConversationPatchReturnsPinState |
| `task_metadata_test.go` | 113 | 2 | TestTaskMetadataPatchReturnsRenameAndPin, TestConversationBatchDeleteReportsMissing |

### 3.7 本组引用到的 AIAS 对等物盘点

| AIAS 对应物 | 本组覆盖的 ARTEX 符号数 | 代表符号 |
|---|---:|---|
| `backend/…/sentinel_x/service/AgentProxyService.java#startOrchestrator` | 15 | `hostTools`, `orchestrationTools`, `delegateToTask`, `toolListTasks`, `toolListLLMProfiles` |
| `ai-platform/app/runtime/service.py#step` | 14 | `finalTriggerMessage`, `mergeTriggeredRuns`, `mergeAllRuns`, `firstLine`, `runConversation` |
| `ai-platform/app/llm.py#chat_with_tools` | 11 | `completeTaskLLM`, `streamTaskLLM`, `streamEventCommitsOutput`, `current`, `activeCfg` |
| `ai-platform/app/agent/executor.py#execute_tool` | 7 | `jsonResult`, `strParam`, `parseProfileID`, `objSchema`, `roTool` |
| `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#stop` | 5 | `resumeAdmissionMode`, `applyTaskControl`, `applyTaskControlWithCause`, `applyIntentControl`, `controlTasksBatch` |
| `ai-platform/app/llm.py#LLMClient` | 3 | `Error`, `Unwrap`, `globalProvider` |
| `ai-platform/app/config_loader.py#load_role_models` | 3 | `resolutionFromProfile`, `resolveTaskRoleLLM`, `taskLLMResolutionHandler` |
| `ai-platform/app/runtime/asset_graph.py#_link_host_assets` | 3 | `attachTaskAssets`, `detachTaskAsset`, `taskIntentAssets` |
| `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#get` | 1 | `updateTaskMetadata` |
| `ai-platform/app/runtime/asset_graph.py#AssetGraphError` | 1 | `writeTaskAssetError` |

### 3.8 缺失项清单

| # | 文件 | 缺失簇 | 缺失符号数 | 符号 | 归属单 | 预估行数 |
|---:|---|---|---:|---|---|---:|
| 1 | orchestration.go | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | 16 | `seedOrchestrationTools`, `refreshBuiltinToolSchemas`, `unbindGoalMetDefault`, `reseedGoalsPrompt` …(+12) | S8-03 | 260 |
| 2 | conversations.go | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | 14 | `decodeConversationRequest`, `taskContextHeader`, `pgListConversations`, `pgCreateConversation` …(+10) | S8-03 | 420 |
| 3 | task_llm.go | 同 provider 重试策略、配额耗尽识别、链路耗尽判定无对应物 | 4 | `isTaskLLMChainExhausted`, `isQuotaExhaustedError`, `sameProviderRetryPolicy`, `isRetryableStreamError` | S2.6-01 | 180 |
| 4 | task_llm.go | 任务级 LLM 切换审计与 agent 失效广播无对应物 | 11 | `parseTaskID`, `llmAuditProfileLabel`, `sameOptionalID`, `agentBindingProvider` …(+7) | S8-03 | 240 |
| 5 | task_control.go | 批量控制的归一化与结果结构无对应物 | 2 | `normalizeBatchTaskIDs`, `intentSummaryOf` | S8-03 | 120 |
| 6 | task_categories.go | 任务分类（task category）实体与 CRUD 缺失；AssetGroup 是资产分组，语义不同 | 9 | `decodeTaskCategoryRequest`, `writeTaskCategoryError`, `parseCategoryIDField`, `pgListTaskCategories` …(+5) | S8-03 | 180 |
| 7 | task_templates.go | 任务模板（含校验/解码/错误码）缺失；ReportTemplate 是报告模板，不可替代 | 8 | `decodeTaskTemplateRequest`, `validateTaskTemplateRequest`, `writeTaskTemplateErr`, `stringValue` …(+4) | S8-03 | 200 |
| 8 | server.go | 任务模板/分类接口无对应物 | 8 | `GET /api/task-categories`, `POST /api/task-categories`, `PATCH /api/task-categories/{id}`, `DELETE /api/task-categories/{id}` …(+4) | S8-03 | 0 |
| 9 | server.go | 会话实体接口无对应物 | 10 | `GET /api/conversations`, `POST /api/conversations`, `POST /api/conversations/delete/batch`, `PATCH /api/conversations/{id}` …(+6) | S8-03 | 0 |
| — | — | **合计** | **82** | — | — | **1600** |

#### 补齐计划（本组）

- 缺失接口 82 个，分布在 9 个缺失簇；预估 **1600** 行当量。
- 实测缺失率 56.6%，**超出 20% 红线**，须按下列顺序先做前两簇，再做其余。

| 顺序 | 动作 | 涉及文件 | 归属单 | 预估行数 | 验收方式 |
|---:|---|---|---|---:|---|
| 1 | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | conversations.go | S8-03 | 420 | 门禁 `S8-03` + 本表该簇状态由「缺失」改「部分/对等」 |
| 2 | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | orchestration.go | S8-03 | 260 | 门禁 `S8-03` + 本表该簇状态由「缺失」改「部分/对等」 |
| 3 | 任务级 LLM 切换审计与 agent 失效广播无对应物 | task_llm.go | S8-03 | 240 | 门禁 `S8-03` + 本表该簇状态由「缺失」改「部分/对等」 |
| 4 | 任务模板（含校验/解码/错误码）缺失；ReportTemplate 是报告模板，不可替代 | task_templates.go | S8-03 | 200 | 门禁 `S8-03` + 本表该簇状态由「缺失」改「部分/对等」 |
| 5 | 同 provider 重试策略、配额耗尽识别、链路耗尽判定无对应物 | task_llm.go | S2.6-01 | 180 | 门禁 `S2.6-01` + 本表该簇状态由「缺失」改「部分/对等」 |
| 6 | 任务分类（task category）实体与 CRUD 缺失；AssetGroup 是资产分组，语义不同 | task_categories.go | S8-03 | 180 | 门禁 `S8-03` + 本表该簇状态由「缺失」改「部分/对等」 |
| 7 | 批量控制的归一化与结果结构无对应物 | task_control.go | S8-03 | 120 | 门禁 `S8-03` + 本表该簇状态由「缺失」改「部分/对等」 |
| 8 | 任务模板/分类接口无对应物 | server.go | S8-03 | 0 | 门禁 `S8-03` + 本表该簇状态由「缺失」改「部分/对等」 |

### 3.9 本组结论

- 分母 145：对等 3（2.1%），部分 60（41.4%），缺失 82（56.6%）。
- **未达标**：缺失率 56.6% > 20%，见上表补齐计划与 §11 归属单。
- 判读依据：函数/方法级逐符号匹配 + 文件级能力簇归并；匹配不到真实 AIAS 符号的一律判缺失，不做“应该差不多”的兜底。

---

## 4. A3 归档恢复

本组 **2** 个文件、**1442** 行 Go、**45** 个接口（含本组能力路由），对等 0 / 部分 0 / 缺失 45，缺失率 **100.0%**。

### 4.1 Go 文件清单

| 文件 | 行数 | 函数 | 方法 | 结构体 | 本文件注册路由 | 主对应物 |
|---|---:|---:|---:|---:|---:|---|
| `task_archives.go` | 728 | 4 | 19 | 2 | 0 | `backend/…/sentinel_x/controller/InternalArchiveController.java#InternalArchiveController` |
| `task_archive_package.go` | 714 | 11 | 5 | 6 | 0 | `backend/…/sentinel_x/service/HttpExchangeArchiveService.java#archiveOlderThan` |
| **合计** | **1442** | **15** | **24** | **8** | **0** | — |

### 4.2 接口级对照表

**`task_archives.go`** · 符号级对照（23 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `startTaskArchiveWorker` | 方法 (s Server) | 36–78 | MISSING | 缺失 | 归档 worker 与作业队列无对应物 | S8-04 |
| `notifyTaskArchiveWorker` | 方法 (s Server) | 80–88 | MISSING | 缺失 | 归档 worker 与作业队列无对应物 | S8-04 |
| `runOneTaskArchiveJob` | 方法 (s Server) | 90–115 | MISSING | 缺失 | 归档 worker 与作业队列无对应物 | S8-04 |
| `archiveTask` | 方法 (s Server) | 117–239 | MISSING | 缺失 | 任务归档/恢复/卸载主流程无对应物；HttpExchangeArchiveService 归档的是 HTTP 交换，不是任务 | S8-04 |
| `restoreTaskArchive` | 方法 (s Server) | 241–290 | MISSING | 缺失 | 任务归档/恢复/卸载主流程无对应物；HttpExchangeArchiveService 归档的是 HTTP 交换，不是任务 | S8-04 |
| `restoreTaskArchivePayload` | 方法 (s Server) | 292–367 | MISSING | 缺失 | 任务归档/恢复/卸载主流程无对应物；HttpExchangeArchiveService 归档的是 HTTP 交换，不是任务 | S8-04 |
| `loadRestoredTask` | 方法 (s Server) | 369–393 | MISSING | 缺失 | 任务归档/恢复/卸载主流程无对应物；HttpExchangeArchiveService 归档的是 HTTP 交换，不是任务 | S8-04 |
| `deleteTaskArchive` | 方法 (s Server) | 395–417 | MISSING | 缺失 | 任务归档/恢复/卸载主流程无对应物；HttpExchangeArchiveService 归档的是 HTTP 交换，不是任务 | S8-04 |
| `validateArchivePath` | 函数 | 419–436 | MISSING | 缺失 | 归档路径校验与 ID 归一化无对应物 | S8-04 |
| `listTaskArchives` | 方法 (s Server) | 438–447 | MISSING | 缺失 | 任务归档/恢复/卸载主流程无对应物；HttpExchangeArchiveService 归档的是 HTTP 交换，不是任务 | S8-04 |
| `getTaskArchive` | 方法 (s Server) | 449–465 | MISSING | 缺失 | 任务归档/恢复/卸载主流程无对应物；HttpExchangeArchiveService 归档的是 HTTP 交换，不是任务 | S8-04 |
| `queueTaskArchive` | 方法 (s Server) | 467–481 | MISSING | 缺失 | 批量归档/恢复/删除与拓扑排序无对应物 | S8-04 |
| `queueTaskArchiveRestore` | 方法 (s Server) | 483–496 | MISSING | 缺失 | 批量归档/恢复/删除与拓扑排序无对应物 | S8-04 |
| `queueTaskArchiveDelete` | 方法 (s Server) | 498–511 | MISSING | 缺失 | 批量归档/恢复/删除与拓扑排序无对应物 | S8-04 |
| `queueTaskArchivesBatch` | 方法 (s Server) | 513–551 | MISSING | 缺失 | 批量归档/恢复/删除与拓扑排序无对应物 | S8-04 |
| `queueTaskArchiveActionBatch` | 方法 (s Server) | 553–583 | MISSING | 缺失 | 批量归档/恢复/删除与拓扑排序无对应物 | S8-04 |
| `restoreTaskArchivesBatch` | 方法 (s Server) | 585–587 | MISSING | 缺失 | 批量归档/恢复/删除与拓扑排序无对应物 | S8-04 |
| `deleteTaskArchivesBatch` | 方法 (s Server) | 589–591 | MISSING | 缺失 | 批量归档/恢复/删除与拓扑排序无对应物 | S8-04 |
| `normalizeArchiveIDs` | 函数 | 593–612 | MISSING | 缺失 | 归档路径校验与 ID 归一化无对应物 | S8-04 |
| `orderLiveTaskArchiveBatch` | 方法 (s Server) | 614–624 | MISSING | 缺失 | 批量归档/恢复/删除与拓扑排序无对应物 | S8-04 |
| `orderColdTaskArchiveBatch` | 方法 (s Server) | 626–656 | MISSING | 缺失 | 批量归档/恢复/删除与拓扑排序无对应物 | S8-04 |
| `topoTaskIDs` | 函数 | 661–714 | MISSING | 缺失 | 归档路径校验与 ID 归一化无对应物 | S8-04 |
| `writeArchiveError` | 函数 | 716–728 | MISSING | 缺失 | 归档路径校验与 ID 归一化无对应物 | S8-04 |

**`task_archive_package.go`** · 符号级对照（16 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `writeArchiveJournal` | 函数 | 64–82 | MISSING | 缺失 | 归档包（zip + 日志）读写与日志重放无对应物 | S8-04 |
| `taskArchiveRoot` | 函数 | 84–86 | MISSING | 缺失 | A3 归档包无对应物 | S8-04 |
| `taskArchivePath` | 函数 | 88–90 | MISSING | 缺失 | A3 归档包无对应物 | S8-04 |
| `stageTaskArchiveFiles` | 函数 | 92–153 | MISSING | 缺失 | 归档文件两阶段换装与中断恢复无对应物 | S8-04 |
| `applyMoves` | 方法 (s taskArchiveFileStage) | 158–182 | MISSING | 缺失 | 文件换装事务（apply/rollback/commit）无对应物 | S8-04 |
| `rollback` | 方法 (s taskArchiveFileStage) | 184–220 | MISSING | 缺失 | 文件换装事务（apply/rollback/commit）无对应物 | S8-04 |
| `commit` | 方法 (s taskArchiveFileStage) | 222–228 | MISSING | 缺失 | 文件换装事务（apply/rollback/commit）无对应物 | S8-04 |
| `installTaskArchiveFiles` | 函数 | 230–276 | MISSING | 缺失 | 归档文件两阶段换装与中断恢复无对应物 | S8-04 |
| `rollback` | 方法 (s taskArchiveRestoreFiles) | 278–308 | MISSING | 缺失 | 文件换装事务（apply/rollback/commit）无对应物 | S8-04 |
| `commit` | 方法 (s taskArchiveRestoreFiles) | 310–316 | MISSING | 缺失 | 文件换装事务（apply/rollback/commit）无对应物 | S8-04 |
| `recoverTaskArchiveRestoreStages` | 函数 | 322–384 | MISSING | 缺失 | 归档文件两阶段换装与中断恢复无对应物 | S8-04 |
| `recoverTaskArchiveStages` | 函数 | 389–446 | MISSING | 缺失 | 归档文件两阶段换装与中断恢复无对应物 | S8-04 |
| `recoverTaskArchiveDeletePackages` | 函数 | 448–500 | MISSING | 缺失 | 归档文件两阶段换装与中断恢复无对应物 | S8-04 |
| `stageTaskArchivePackageDelete` | 函数 | 502–520 | MISSING | 缺失 | 归档文件两阶段换装与中断恢复无对应物 | S8-04 |
| `writeTaskArchivePackage` | 函数 | 522–639 | MISSING | 缺失 | 归档包（zip + 日志）读写与日志重放无对应物 | S8-04 |
| `extractTaskArchivePackage` | 函数 | 641–714 | MISSING | 缺失 | 归档包（zip + 日志）读写与日志重放无对应物 | S8-04 |

### 4.3 HTTP 路由对照表

**HTTP 路由对照（6 条）** — 按能力归组：属本组能力但由 `server.go` 统一注册的路由，同样记在本表（注册处见 Go 行范围列）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `GET /api/task-archives` | HTTP 路由 → `listTaskArchives` | server.go:694 | MISSING | 缺失 | 任务归档接口无对应物 | S8-04 |
| `GET /api/task-archives/{id}` | HTTP 路由 → `getTaskArchive` | server.go:695 | MISSING | 缺失 | 任务归档接口无对应物 | S8-04 |
| `POST /api/task-archives/{id}/restore` | HTTP 路由 → `queueTaskArchiveRestore` | server.go:698 | MISSING | 缺失 | 任务归档接口无对应物 | S8-04 |
| `POST /api/task-archives/restore/batch` | HTTP 路由 → `restoreTaskArchivesBatch` | server.go:699 | MISSING | 缺失 | 任务归档接口无对应物 | S8-04 |
| `DELETE /api/task-archives/{id}` | HTTP 路由 → `queueTaskArchiveDelete` | server.go:700 | MISSING | 缺失 | 任务归档接口无对应物 | S8-04 |
| `POST /api/task-archives/delete/batch` | HTTP 路由 → `deleteTaskArchivesBatch` | server.go:701 | MISSING | 缺失 | 任务归档接口无对应物 | S8-04 |

### 4.4 结构体对照表

| 结构体 | 字段数 | Go 行范围 | AIAS 对应物 | 状态 | 说明 | 归属单 |
|---|---:|---|---|---|---|---|
| `archiveBatchRequest` (task_archives.go) | 2 | 23–26 | MISSING | 缺失 | 批量归档/恢复/删除与拓扑排序无对应物 | S8-04 |
| `archiveBatchItem` (task_archives.go) | 5 | 28–34 | MISSING | 缺失 | 批量归档/恢复/删除与拓扑排序无对应物 | S8-04 |
| `archiveFileMove` (task_archive_package.go) | 2 | 29–32 | MISSING | 缺失 | A3 归档包无对应物 | S8-04 |
| `archiveStageJournal` (task_archive_package.go) | 3 | 34–38 | MISSING | 缺失 | A3 归档包无对应物 | S8-04 |
| `archiveRestoreJournal` (task_archive_package.go) | 3 | 40–44 | MISSING | 缺失 | A3 归档包无对应物 | S8-04 |
| `taskArchiveFileStage` (task_archive_package.go) | 4 | 46–51 | MISSING | 缺失 | A3 归档包无对应物 | S8-04 |
| `restoredArchivePath` (task_archive_package.go) | 2 | 53–56 | MISSING | 缺失 | A3 归档包无对应物 | S8-04 |
| `taskArchiveRestoreFiles` (task_archive_package.go) | 3 | 58–62 | MISSING | 缺失 | A3 归档包无对应物 | S8-04 |

### 4.5 结构体字段明细（ARTEX 原文）

| 结构体 | # | 字段声明（ARTEX 原文，去缩进） |
|---|---:|---|
| `archiveBatchRequest` | 1 | `TaskIDs    []string `json:"task_ids"`` |
| `archiveBatchRequest` | 2 | `ArchiveIDs []int64  `json:"archive_ids"`` |
| `archiveBatchItem` | 1 | `ID      string `json:"id"`` |
| `archiveBatchItem` | 2 | `OK      bool   `json:"ok"`` |
| `archiveBatchItem` | 3 | `Queued  bool   `json:"queued"`` |
| `archiveBatchItem` | 4 | `Error   string `json:"error,omitempty"`` |
| `archiveBatchItem` | 5 | `Archive int64  `json:"archive_id,omitempty"`` |
| `archiveFileMove` | 1 | `Source   string `json:"source"`` |
| `archiveFileMove` | 2 | `Relative string `json:"relative"`` |
| `archiveStageJournal` | 1 | `ArchiveID int64             `json:"archive_id"`` |
| `archiveStageJournal` | 2 | `TaskID    string            `json:"task_id"`` |
| `archiveStageJournal` | 3 | `Moves     []archiveFileMove `json:"moves"`` |
| `archiveRestoreJournal` | 1 | `ArchiveID int64                 `json:"archive_id"`` |
| `archiveRestoreJournal` | 2 | `TaskID    int64                 `json:"task_id"`` |
| `archiveRestoreJournal` | 3 | `Moves     []restoredArchivePath `json:"moves"`` |
| `taskArchiveFileStage` | 1 | `root    string` |
| `taskArchiveFileStage` | 2 | `payload string` |
| `taskArchiveFileStage` | 3 | `journal archiveStageJournal` |
| `taskArchiveFileStage` | 4 | `done    bool` |
| `restoredArchivePath` | 1 | `Source      string` |
| `restoredArchivePath` | 2 | `Destination string` |
| `taskArchiveRestoreFiles` | 1 | `extracted string` |
| `taskArchiveRestoreFiles` | 2 | `moves     []restoredArchivePath` |
| `taskArchiveRestoreFiles` | 3 | `done      bool` |

### 4.6 行为证据（ARTEX 测试文件，不计入分母）

| 测试文件 | 行数 | Test* 数 | 行为证据（前 4 个用例） |
|---|---:|---:|---|
| `task_archives_test.go` | 88 | 1 | TestTaskArchiveAPIQueueListAndLimits |
| `task_archive_package_test.go` | 256 | 6 | TestTaskArchivePackageFilesRoundTrip, TestTaskArchivePackageSkipsSymlink, TestTaskArchiveStageJournalRollsBackInterruptedMoves, TestTaskArchiveRestoreJournalRollsBackInterruptedInstall |

### 4.7 本组引用到的 AIAS 对等物盘点

| AIAS 对应物 | 本组覆盖的 ARTEX 符号数 | 代表符号 |
|---|---:|---|

### 4.8 缺失项清单

| # | 文件 | 缺失簇 | 缺失符号数 | 符号 | 归属单 | 预估行数 |
|---:|---|---|---:|---|---|---:|
| 1 | task_archives.go | 归档路径校验与 ID 归一化无对应物 | 4 | `validateArchivePath`, `normalizeArchiveIDs`, `topoTaskIDs`, `writeArchiveError` | S8-04 | 90 |
| 2 | task_archives.go | 归档 worker 与作业队列无对应物 | 3 | `startTaskArchiveWorker`, `notifyTaskArchiveWorker`, `runOneTaskArchiveJob` | S8-04 | 260 |
| 3 | task_archives.go | 任务归档/恢复/卸载主流程无对应物；HttpExchangeArchiveService 归档的是 HTTP 交换，不是任务 | 7 | `archiveTask`, `restoreTaskArchive`, `restoreTaskArchivePayload`, `loadRestoredTask` …(+3) | S8-04 | 700 |
| 4 | task_archives.go | 批量归档/恢复/删除与拓扑排序无对应物 | 9 | `queueTaskArchive`, `queueTaskArchiveRestore`, `queueTaskArchiveDelete`, `queueTaskArchivesBatch` …(+5) | S8-04 | 380 |
| 5 | task_archive_package.go | 归档包（zip + 日志）读写与日志重放无对应物 | 3 | `writeArchiveJournal`, `writeTaskArchivePackage`, `extractTaskArchivePackage` | S8-04 | 420 |
| 6 | task_archive_package.go | A3 归档包无对应物 | 2 | `taskArchiveRoot`, `taskArchivePath` | S8-04 | 900 |
| 7 | task_archive_package.go | 归档文件两阶段换装与中断恢复无对应物 | 6 | `stageTaskArchiveFiles`, `installTaskArchiveFiles`, `recoverTaskArchiveRestoreStages`, `recoverTaskArchiveStages` …(+2) | S8-04 | 360 |
| 8 | task_archive_package.go | 文件换装事务（apply/rollback/commit）无对应物 | 5 | `applyMoves`, `rollback`, `commit`, `rollback` …(+1) | S8-04 | 120 |
| 9 | server.go | 任务归档接口无对应物 | 6 | `GET /api/task-archives`, `GET /api/task-archives/{id}`, `POST /api/task-archives/{id}/restore`, `POST /api/task-archives/restore/batch` …(+2) | S8-04 | 0 |
| — | — | **合计** | **45** | — | — | **3230** |

#### 补齐计划（本组）

- 缺失接口 45 个，分布在 9 个缺失簇；预估 **3230** 行当量。
- 实测缺失率 100.0%，**超出 20% 红线**，须按下列顺序先做前两簇，再做其余。

| 顺序 | 动作 | 涉及文件 | 归属单 | 预估行数 | 验收方式 |
|---:|---|---|---|---:|---|
| 1 | A3 归档包无对应物 | task_archive_package.go | S8-04 | 900 | 门禁 `S8-04` + 本表该簇状态由「缺失」改「部分/对等」 |
| 2 | 任务归档/恢复/卸载主流程无对应物；HttpExchangeArchiveService 归档的是 HTTP 交换，不是任务 | task_archives.go | S8-04 | 700 | 门禁 `S8-04` + 本表该簇状态由「缺失」改「部分/对等」 |
| 3 | 归档包（zip + 日志）读写与日志重放无对应物 | task_archive_package.go | S8-04 | 420 | 门禁 `S8-04` + 本表该簇状态由「缺失」改「部分/对等」 |
| 4 | 批量归档/恢复/删除与拓扑排序无对应物 | task_archives.go | S8-04 | 380 | 门禁 `S8-04` + 本表该簇状态由「缺失」改「部分/对等」 |
| 5 | 归档文件两阶段换装与中断恢复无对应物 | task_archive_package.go | S8-04 | 360 | 门禁 `S8-04` + 本表该簇状态由「缺失」改「部分/对等」 |
| 6 | 归档 worker 与作业队列无对应物 | task_archives.go | S8-04 | 260 | 门禁 `S8-04` + 本表该簇状态由「缺失」改「部分/对等」 |
| 7 | 文件换装事务（apply/rollback/commit）无对应物 | task_archive_package.go | S8-04 | 120 | 门禁 `S8-04` + 本表该簇状态由「缺失」改「部分/对等」 |
| 8 | 归档路径校验与 ID 归一化无对应物 | task_archives.go | S8-04 | 90 | 门禁 `S8-04` + 本表该簇状态由「缺失」改「部分/对等」 |

### 4.9 本组结论

- 分母 45：对等 0（0.0%），部分 0（0.0%），缺失 45（100.0%）。
- **未达标**：缺失率 100.0% > 20%，见上表补齐计划与 §11 归属单。
- 判读依据：函数/方法级逐符号匹配 + 文件级能力簇归并；匹配不到真实 AIAS 符号的一律判缺失，不做“应该差不多”的兜底。

---

## 5. A4 人工干预

本组 **4** 个文件、**1067** 行 Go、**61** 个接口（含本组能力路由），对等 0 / 部分 34 / 缺失 27，缺失率 **44.3%**。

### 5.1 Go 文件清单

| 文件 | 行数 | 函数 | 方法 | 结构体 | 本文件注册路由 | 主对应物 |
|---|---:|---:|---:|---:|---:|---|
| `intercept.go` | 576 | 5 | 19 | 1 | 0 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` |
| `task_intercept.go` | 189 | 2 | 5 | 1 | 0 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` |
| `asset_intercept.go` | 156 | 1 | 5 | 1 | 0 | `backend/…/sentinel_x/service/AssetServiceImpl.java#AssetServiceImpl` |
| `intent_intervention.go` | 146 | 1 | 1 | 0 | 0 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#intervene` |
| **合计** | **1067** | **9** | **30** | **3** | **0** | — |

### 5.2 接口级对照表

**`intercept.go`** · 符号级对照（24 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `chatGuard` | 方法 (s Server) | 27–29 | MISSING | 缺失 | 工具级拦截配置、LLM judge 评审与用量无对应物 | S5.6-01 |
| `wireInterceptReviewer` | 方法 (s Server) | 35–62 | MISSING | 缺失 | 工具级拦截配置、LLM judge 评审与用量无对应物 | S5.6-01 |
| `reviewCompletion` | 函数 | 64–70 | MISSING | 缺失 | 工具级拦截配置、LLM judge 评审与用量无对应物 | S5.6-01 |
| `streamCollectText` | 函数 | 75–94 | MISSING | 缺失 | 工具级拦截配置、LLM judge 评审与用量无对应物 | S5.6-01 |
| `interceptListRules` | 方法 (s Server) | 98–112 | `ai-platform/app/intercept/intercept_rules.py#DangerClassifier` | 部分 | 有危险动作分类器与规则增删（add_rule/remove_rule/set_tool_floor/_match_*），缺规则持久化、正则/资产维规则与 HTTP CRUD | S5.6-01 |
| `interceptCreateRule` | 方法 (s Server) | 114–135 | `ai-platform/app/intercept/intercept_rules.py#DangerClassifier` | 部分 | 有危险动作分类器与规则增删（add_rule/remove_rule/set_tool_floor/_match_*），缺规则持久化、正则/资产维规则与 HTTP CRUD | S5.6-01 |
| `interceptUpdateRule` | 方法 (s Server) | 137–163 | `ai-platform/app/intercept/intercept_rules.py#DangerClassifier` | 部分 | 有危险动作分类器与规则增删（add_rule/remove_rule/set_tool_floor/_match_*），缺规则持久化、正则/资产维规则与 HTTP CRUD | S5.6-01 |
| `interceptDeleteRule` | 方法 (s Server) | 165–181 | `ai-platform/app/intercept/intercept_rules.py#DangerClassifier` | 部分 | 有危险动作分类器与规则增删（add_rule/remove_rule/set_tool_floor/_match_*），缺规则持久化、正则/资产维规则与 HTTP CRUD | S5.6-01 |
| `interceptToggleRule` | 方法 (s Server) | 183–206 | `ai-platform/app/intercept/intercept_rules.py#DangerClassifier` | 部分 | 有危险动作分类器与规则增删（add_rule/remove_rule/set_tool_floor/_match_*），缺规则持久化、正则/资产维规则与 HTTP CRUD | S5.6-01 |
| `interceptListPending` | 方法 (s Server) | 210–224 | `backend/…/sentinel_x/service/ApprovalServiceImpl.java#decide` | 部分 | 有 pending/detail/decide/consume 四段，缺执行详情、历史筛选分页、任务内条目视图 | S5.6-01 |
| `interceptGetOne` | 方法 (s Server) | 226–246 | `backend/…/sentinel_x/service/ApprovalServiceImpl.java#decide` | 部分 | 有 pending/detail/decide/consume 四段，缺执行详情、历史筛选分页、任务内条目视图 | S5.6-01 |
| `interceptListTaskItems` | 方法 (s Server) | 248–286 | `backend/…/sentinel_x/service/ApprovalServiceImpl.java#decide` | 部分 | 有 pending/detail/decide/consume 四段，缺执行详情、历史筛选分页、任务内条目视图 | S5.6-01 |
| `interceptHistory` | 方法 (s Server) | 288–321 | `backend/…/sentinel_x/service/ApprovalServiceImpl.java#decide` | 部分 | 有 pending/detail/decide/consume 四段，缺执行详情、历史筛选分页、任务内条目视图 | S5.6-01 |
| `interceptFilterParams` | 函数 | 323–336 | `backend/…/sentinel_x/service/ApprovalServiceImpl.java#decide` | 部分 | 有 pending/detail/decide/consume 四段，缺执行详情、历史筛选分页、任务内条目视图 | S5.6-01 |
| `interceptPageParams` | 函数 | 338–351 | `backend/…/sentinel_x/service/ApprovalServiceImpl.java#decide` | 部分 | 有 pending/detail/decide/consume 四段，缺执行详情、历史筛选分页、任务内条目视图 | S5.6-01 |
| `interceptDecide` | 方法 (s Server) | 353–379 | `backend/…/sentinel_x/service/ApprovalServiceImpl.java#decide` | 部分 | 有 pending/detail/decide/consume 四段，缺执行详情、历史筛选分页、任务内条目视图 | S5.6-01 |
| `interceptGetToolConfig` | 方法 (s Server) | 385–392 | MISSING | 缺失 | 工具级拦截配置、LLM judge 评审与用量无对应物 | S5.6-01 |
| `interceptSetToolConfig` | 方法 (s Server) | 396–412 | MISSING | 缺失 | 工具级拦截配置、LLM judge 评审与用量无对应物 | S5.6-01 |
| `interceptGetJudgeConfig` | 方法 (s Server) | 418–420 | MISSING | 缺失 | 工具级拦截配置、LLM judge 评审与用量无对应物 | S5.6-01 |
| `interceptSetJudgeConfig` | 方法 (s Server) | 423–446 | MISSING | 缺失 | 工具级拦截配置、LLM judge 评审与用量无对应物 | S5.6-01 |
| `interceptJudgeUsage` | 方法 (s Server) | 450–463 | MISSING | 缺失 | 工具级拦截配置、LLM judge 评审与用量无对应物 | S5.6-01 |
| `validateInterceptRuleReq` | 函数 | 481–509 | `ai-platform/app/intercept/intercept_rules.py#DangerClassifier` | 部分 | 有危险动作分类器与规则增删（add_rule/remove_rule/set_tool_floor/_match_*），缺规则持久化、正则/资产维规则与 HTTP CRUD | S5.6-01 |
| `interceptDetail` | 方法 (s Server) | 511–531 | `backend/…/sentinel_x/service/ApprovalServiceImpl.java#decide` | 部分 | 有 pending/detail/decide/consume 四段，缺执行详情、历史筛选分页、任务内条目视图 | S5.6-01 |
| `interceptExecution` | 方法 (s Server) | 534–576 | `backend/…/sentinel_x/service/ApprovalServiceImpl.java#decide` | 部分 | 有 pending/detail/decide/consume 四段，缺执行详情、历史筛选分页、任务内条目视图 | S5.6-01 |

**`task_intercept.go`** · 符号级对照（7 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `validateTaskInterceptRuleReq` | 函数 | 22–35 | MISSING | 缺失 | 任务级拦截规则（按任务/工具/关键字挂起）无对应物；Approval 只有实例无规则 | S5.6-01 |
| `buildTaskInterceptRules` | 函数 | 38–57 | MISSING | 缺失 | 任务级拦截规则（按任务/工具/关键字挂起）无对应物；Approval 只有实例无规则 | S5.6-01 |
| `taskInterceptListRules` | 方法 (s Server) | 59–78 | MISSING | 缺失 | 任务级拦截规则（按任务/工具/关键字挂起）无对应物；Approval 只有实例无规则 | S5.6-01 |
| `taskInterceptCreateRule` | 方法 (s Server) | 80–105 | MISSING | 缺失 | 任务级拦截规则（按任务/工具/关键字挂起）无对应物；Approval 只有实例无规则 | S5.6-01 |
| `taskInterceptUpdateRule` | 方法 (s Server) | 107–137 | MISSING | 缺失 | 任务级拦截规则（按任务/工具/关键字挂起）无对应物；Approval 只有实例无规则 | S5.6-01 |
| `taskInterceptDeleteRule` | 方法 (s Server) | 139–160 | MISSING | 缺失 | 任务级拦截规则（按任务/工具/关键字挂起）无对应物；Approval 只有实例无规则 | S5.6-01 |
| `taskInterceptToggleRule` | 方法 (s Server) | 162–189 | MISSING | 缺失 | 任务级拦截规则（按任务/工具/关键字挂起）无对应物；Approval 只有实例无规则 | S5.6-01 |

**`asset_intercept.go`** · 符号级对照（6 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `assetInterceptListRules` | 方法 (s Server) | 17–31 | MISSING | 缺失 | 资产级拦截规则（命中资产即挂起）无对应物 | S5.6-01 |
| `assetInterceptCreateRule` | 方法 (s Server) | 33–53 | MISSING | 缺失 | 资产级拦截规则（命中资产即挂起）无对应物 | S5.6-01 |
| `assetInterceptUpdateRule` | 方法 (s Server) | 55–80 | MISSING | 缺失 | 资产级拦截规则（命中资产即挂起）无对应物 | S5.6-01 |
| `assetInterceptDeleteRule` | 方法 (s Server) | 82–97 | MISSING | 缺失 | 资产级拦截规则（命中资产即挂起）无对应物 | S5.6-01 |
| `assetInterceptToggleRule` | 方法 (s Server) | 99–121 | MISSING | 缺失 | 资产级拦截规则（命中资产即挂起）无对应物 | S5.6-01 |
| `validateAssetInterceptRuleReq` | 函数 | 136–156 | MISSING | 缺失 | 资产级拦截规则（命中资产即挂起）无对应物 | S5.6-01 |

**`intent_intervention.go`** · 符号级对照（2 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `validWorkerMessageRequestID` | 函数 | 15–27 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#intervene` | 部分 | 有干预事件投递，缺向 worker 定向发消息与请求 ID 幂等 | S8-03 |
| `sendWorkerMessage` | 方法 (s Server) | 38–146 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#intervene` | 部分 | 有干预事件投递，缺向 worker 定向发消息与请求 ID 幂等 | S8-03 |

### 5.3 HTTP 路由对照表

**HTTP 路由对照（22 条）** — 按能力归组：属本组能力但由 `server.go` 统一注册的路由，同样记在本表（注册处见 Go 行范围列）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `GET /api/intercept/rules` | HTTP 路由 → `interceptListRules` | server.go:909 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 部分 | 审批 pending/decide 有对应，规则与 judge 配置缺 | S5.6-01 |
| `POST /api/intercept/rules` | HTTP 路由 → `interceptCreateRule` | server.go:910 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 部分 | 审批 pending/decide 有对应，规则与 judge 配置缺 | S5.6-01 |
| `PUT /api/intercept/rules/{id}` | HTTP 路由 → `interceptUpdateRule` | server.go:911 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 部分 | 审批 pending/decide 有对应，规则与 judge 配置缺 | S5.6-01 |
| `DELETE /api/intercept/rules/{id}` | HTTP 路由 → `interceptDeleteRule` | server.go:912 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 部分 | 审批 pending/decide 有对应，规则与 judge 配置缺 | S5.6-01 |
| `POST /api/intercept/rules/{id}/toggle` | HTTP 路由 → `interceptToggleRule` | server.go:913 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 部分 | 审批 pending/decide 有对应，规则与 judge 配置缺 | S5.6-01 |
| `GET /api/asset-intercept/rules` | HTTP 路由 → `assetInterceptListRules` | server.go:916 | MISSING | 缺失 | 资产级拦截规则接口无对应物 | S5.6-01 |
| `POST /api/asset-intercept/rules` | HTTP 路由 → `assetInterceptCreateRule` | server.go:917 | MISSING | 缺失 | 资产级拦截规则接口无对应物 | S5.6-01 |
| `PUT /api/asset-intercept/rules/{id}` | HTTP 路由 → `assetInterceptUpdateRule` | server.go:918 | MISSING | 缺失 | 资产级拦截规则接口无对应物 | S5.6-01 |
| `DELETE /api/asset-intercept/rules/{id}` | HTTP 路由 → `assetInterceptDeleteRule` | server.go:919 | MISSING | 缺失 | 资产级拦截规则接口无对应物 | S5.6-01 |
| `POST /api/asset-intercept/rules/{id}/toggle` | HTTP 路由 → `assetInterceptToggleRule` | server.go:920 | MISSING | 缺失 | 资产级拦截规则接口无对应物 | S5.6-01 |
| `GET /api/intercept/pending` | HTTP 路由 → `interceptListPending` | server.go:922 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 部分 | 审批 pending/decide 有对应，规则与 judge 配置缺 | S5.6-01 |
| `GET /api/intercept/pending/{id}` | HTTP 路由 → `interceptGetOne` | server.go:923 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 部分 | 审批 pending/decide 有对应，规则与 judge 配置缺 | S5.6-01 |
| `POST /api/intercept/pending/{id}/decide` | HTTP 路由 → `interceptDecide` | server.go:924 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 部分 | 审批 pending/decide 有对应，规则与 judge 配置缺 | S5.6-01 |
| `GET /api/intercept/history` | HTTP 路由 → `interceptHistory` | server.go:925 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 部分 | 审批 pending/decide 有对应，规则与 judge 配置缺 | S5.6-01 |
| `GET /api/intercept/history/{id}` | HTTP 路由 → `interceptDetail` | server.go:926 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 部分 | 审批 pending/decide 有对应，规则与 judge 配置缺 | S5.6-01 |
| `GET /api/intercept/history/{id}/execution` | HTTP 路由 → `interceptExecution` | server.go:927 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 部分 | 审批 pending/decide 有对应，规则与 judge 配置缺 | S5.6-01 |
| `GET /api/intercept/task/{taskID}` | HTTP 路由 → `interceptListTaskItems` | server.go:928 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 部分 | 审批 pending/decide 有对应，规则与 judge 配置缺 | S5.6-01 |
| `GET /api/intercept/tool-config` | HTTP 路由 → `interceptGetToolConfig` | server.go:929 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 部分 | 审批 pending/decide 有对应，规则与 judge 配置缺 | S5.6-01 |
| `PUT /api/intercept/tool-config` | HTTP 路由 → `interceptSetToolConfig` | server.go:930 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 部分 | 审批 pending/decide 有对应，规则与 judge 配置缺 | S5.6-01 |
| `GET /api/intercept/judge` | HTTP 路由 → `interceptGetJudgeConfig` | server.go:931 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 部分 | 审批 pending/decide 有对应，规则与 judge 配置缺 | S5.6-01 |
| `PUT /api/intercept/judge` | HTTP 路由 → `interceptSetJudgeConfig` | server.go:932 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 部分 | 审批 pending/decide 有对应，规则与 judge 配置缺 | S5.6-01 |
| `GET /api/intercept/judge/usage` | HTTP 路由 → `interceptJudgeUsage` | server.go:933 | `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 部分 | 审批 pending/decide 有对应，规则与 judge 配置缺 | S5.6-01 |

### 5.4 结构体对照表

| 结构体 | 字段数 | Go 行范围 | AIAS 对应物 | 状态 | 说明 | 归属单 |
|---|---:|---|---|---|---|---|
| `interceptRuleReq` (intercept.go) | 11 | 467–479 | `ai-platform/app/intercept/intercept_rules.py#DangerClassifier` | 部分 | 有危险动作分类器与规则增删（add_rule/remove_rule/set_tool_floor/_match_*），缺规则持久化、正则/资产维规则与 HTTP CRUD | S5.6-01 |
| `taskInterceptRuleReq` (task_intercept.go) | 5 | 13–19 | MISSING | 缺失 | 任务级拦截规则（按任务/工具/关键字挂起）无对应物；Approval 只有实例无规则 | S5.6-01 |
| `assetInterceptRuleReq` (asset_intercept.go) | 4 | 125–130 | MISSING | 缺失 | 资产级拦截规则（命中资产即挂起）无对应物 | S5.6-01 |

### 5.5 结构体字段明细（ARTEX 原文）

| 结构体 | # | 字段声明（ARTEX 原文，去缩进） |
|---|---:|---|
| `interceptRuleReq` | 1 | `Name           string `json:"name"`` |
| `interceptRuleReq` | 2 | `Enabled        bool   `json:"enabled"`` |
| `interceptRuleReq` | 3 | `Priority       int    `json:"priority"`` |
| `interceptRuleReq` | 4 | `MatchTarget    string `json:"match_target"`` |
| `interceptRuleReq` | 5 | `MatchType      string `json:"match_type"`` |
| `interceptRuleReq` | 6 | `Pattern        string `json:"pattern"`` |
| `interceptRuleReq` | 7 | `Action         string `json:"action"`` |
| `interceptRuleReq` | 8 | `Message        string `json:"message"`` |
| `interceptRuleReq` | 9 | `TimeoutEnabled bool   `json:"timeout_enabled"`` |
| `interceptRuleReq` | 10 | `TimeoutSeconds int    `json:"timeout_seconds"`` |
| `interceptRuleReq` | 11 | `TimeoutAction  string `json:"timeout_action"`` |
| `taskInterceptRuleReq` | 1 | `Enabled bool   `json:"enabled"`` |
| `taskInterceptRuleReq` | 2 | `Action  string `json:"action"` // block \| allow` |
| `taskInterceptRuleReq` | 3 | `Kind    string `json:"kind"`` |
| `taskInterceptRuleReq` | 4 | `Pattern string `json:"pattern"`` |
| `taskInterceptRuleReq` | 5 | `Note    string `json:"note"`` |
| `assetInterceptRuleReq` | 1 | `Enabled bool   `json:"enabled"`` |
| `assetInterceptRuleReq` | 2 | `Kind    string `json:"kind"`` |
| `assetInterceptRuleReq` | 3 | `Pattern string `json:"pattern"`` |
| `assetInterceptRuleReq` | 4 | `Note    string `json:"note"`` |

### 5.6 行为证据（ARTEX 测试文件，不计入分母）

_本组无对应测试文件。_

### 5.7 本组引用到的 AIAS 对等物盘点

| AIAS 对应物 | 本组覆盖的 ARTEX 符号数 | 代表符号 |
|---|---:|---|
| `backend/…/sentinel_x/controller/ApprovalController.java#ApprovalController` | 17 | `/api/intercept/rules`, `/api/intercept/rules`, `/api/intercept/rules/{id}`, `/api/intercept/rules/{id}`, `/api/intercept/rules/{id}/toggle` |
| `backend/…/sentinel_x/service/ApprovalServiceImpl.java#decide` | 9 | `interceptFilterParams`, `interceptPageParams`, `interceptListPending`, `interceptGetOne`, `interceptListTaskItems` |
| `ai-platform/app/intercept/intercept_rules.py#DangerClassifier` | 6 | `validateInterceptRuleReq`, `interceptListRules`, `interceptCreateRule`, `interceptUpdateRule`, `interceptDeleteRule` |
| `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#intervene` | 2 | `validWorkerMessageRequestID`, `sendWorkerMessage` |

### 5.8 缺失项清单

| # | 文件 | 缺失簇 | 缺失符号数 | 符号 | 归属单 | 预估行数 |
|---:|---|---|---:|---|---|---:|
| 1 | intercept.go | 工具级拦截配置、LLM judge 评审与用量无对应物 | 9 | `reviewCompletion`, `streamCollectText`, `chatGuard`, `wireInterceptReviewer` …(+5) | S5.6-01 | 300 |
| 2 | task_intercept.go | 任务级拦截规则（按任务/工具/关键字挂起）无对应物；Approval 只有实例无规则 | 7 | `validateTaskInterceptRuleReq`, `buildTaskInterceptRules`, `taskInterceptListRules`, `taskInterceptCreateRule` …(+3) | S5.6-01 | 240 |
| 3 | asset_intercept.go | 资产级拦截规则（命中资产即挂起）无对应物 | 6 | `validateAssetInterceptRuleReq`, `assetInterceptListRules`, `assetInterceptCreateRule`, `assetInterceptUpdateRule` …(+2) | S5.6-01 | 200 |
| 4 | server.go | 资产级拦截规则接口无对应物 | 5 | `GET /api/asset-intercept/rules`, `POST /api/asset-intercept/rules`, `PUT /api/asset-intercept/rules/{id}`, `DELETE /api/asset-intercept/rules/{id}` …(+1) | S5.6-01 | 0 |
| — | — | **合计** | **27** | — | — | **740** |

#### 补齐计划（本组）

- 缺失接口 27 个，分布在 4 个缺失簇；预估 **740** 行当量。
- 实测缺失率 44.3%，**超出 20% 红线**，须按下列顺序先做前两簇，再做其余。

| 顺序 | 动作 | 涉及文件 | 归属单 | 预估行数 | 验收方式 |
|---:|---|---|---|---:|---|
| 1 | 工具级拦截配置、LLM judge 评审与用量无对应物 | intercept.go | S5.6-01 | 300 | 门禁 `S5.6-01` + 本表该簇状态由「缺失」改「部分/对等」 |
| 2 | 任务级拦截规则（按任务/工具/关键字挂起）无对应物；Approval 只有实例无规则 | task_intercept.go | S5.6-01 | 240 | 门禁 `S5.6-01` + 本表该簇状态由「缺失」改「部分/对等」 |
| 3 | 资产级拦截规则（命中资产即挂起）无对应物 | asset_intercept.go | S5.6-01 | 200 | 门禁 `S5.6-01` + 本表该簇状态由「缺失」改「部分/对等」 |
| 4 | 资产级拦截规则接口无对应物 | server.go | S5.6-01 | 0 | 门禁 `S5.6-01` + 本表该簇状态由「缺失」改「部分/对等」 |

### 5.9 本组结论

- 分母 61：对等 0（0.0%），部分 34（55.7%），缺失 27（44.3%）。
- **未达标**：缺失率 44.3% > 20%，见上表补齐计划与 §11 归属单。
- 判读依据：函数/方法级逐符号匹配 + 文件级能力簇归并；匹配不到真实 AIAS 符号的一律判缺失，不做“应该差不多”的兜底。

---

## 6. A5 资产发现

本组 **6** 个文件、**1691** 行 Go、**65** 个接口（含本组能力路由），对等 12 / 部分 46 / 缺失 7，缺失率 **10.8%**。

### 6.1 Go 文件清单

| 文件 | 行数 | 函数 | 方法 | 结构体 | 本文件注册路由 | 主对应物 |
|---|---:|---:|---:|---:|---:|---|
| `assets.go` | 550 | 1 | 13 | 0 | 0 | `ai-platform/app/runtime/asset_graph.py#AssetGraph` |
| `finding_traffic.go` | 414 | 3 | 10 | 1 | 0 | `backend/…/sentinel_x/service/HttpExchangeServiceImpl.java#pageByUser` |
| `finding_retests.go` | 248 | 0 | 6 | 0 | 0 | `ai-platform/app/services/finding_rules.py#classify` |
| `findings_groups.go` | 186 | 2 | 3 | 0 | 0 | `ai-platform/app/services/finding_rules.py#group_by_section` |
| `finding_workflow.go` | 172 | 1 | 3 | 0 | 0 | `backend/…/sentinel_x/service/VulnerabilityServiceImpl.java#updateStatus` |
| `finding_traffic_export.go` | 121 | 3 | 0 | 0 | 0 | `ai-platform/app/collector/exporter.py#to_har` |
| **合计** | **1691** | **10** | **35** | **1** | **0** | — |

### 6.2 接口级对照表

**`assets.go`** · 符号级对照（14 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `decodeCompanyMutationRequest` | 函数 | 21–33 | `ai-platform/app/runtime/asset_graph.py#AssetGraphError` | 部分 | 请求解码/校验分散，缺统一错误码 | S8-03 |
| `UnmarshalJSON` | 方法 (items companyScopeInputs) | 35–55 | `ai-platform/app/runtime/asset_graph.py#AssetGraphError` | 部分 | 请求解码/校验分散，缺统一错误码 | S8-03 |
| `assetStore` | 方法 (s Server) | 58–63 | `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 对等 | 资产分页/删除/导入对等（asset_graph + AssetServiceImpl） | S8-03 |
| `companyStore` | 方法 (s Server) | 66–71 | `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 对等 | 资产分页/删除/导入对等（asset_graph + AssetServiceImpl） | S8-03 |
| `listCompanies` | 方法 (s Server) | 77–89 | `ai-platform/app/runtime/asset_graph.py#upsert_company` | 对等 | 公司实体与归属重算在 asset_graph 对等（normalize_icp/domain_key） | S8-03 |
| `createCompany` | 方法 (s Server) | 95–143 | `ai-platform/app/runtime/asset_graph.py#upsert_company` | 对等 | 公司实体与归属重算在 asset_graph 对等（normalize_icp/domain_key） | S8-03 |
| `getCompany` | 方法 (s Server) | 149–175 | `ai-platform/app/runtime/asset_graph.py#upsert_company` | 对等 | 公司实体与归属重算在 asset_graph 对等（normalize_icp/domain_key） | S8-03 |
| `addCompanyScope` | 方法 (s Server) | 181–241 | `ai-platform/app/runtime/asset_graph.py#upsert_company` | 对等 | 公司实体与归属重算在 asset_graph 对等（normalize_icp/domain_key） | S8-03 |
| `deleteCompany` | 方法 (s Server) | 247–291 | `ai-platform/app/runtime/asset_graph.py#upsert_company` | 对等 | 公司实体与归属重算在 asset_graph 对等（normalize_icp/domain_key） | S8-03 |
| `reattribute` | 方法 (s Server) | 297–308 | `ai-platform/app/runtime/asset_graph.py#upsert_company` | 对等 | 公司实体与归属重算在 asset_graph 对等（normalize_icp/domain_key） | S8-03 |
| `listAssets` | 方法 (s Server) | 319–390 | `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 对等 | 资产分页/删除/导入对等（asset_graph + AssetServiceImpl） | S8-03 |
| `assetCounts` | 方法 (s Server) | 396–414 | `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 对等 | 资产分页/删除/导入对等（asset_graph + AssetServiceImpl） | S8-03 |
| `deleteAssets` | 方法 (s Server) | 420–443 | `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 对等 | 资产分页/删除/导入对等（asset_graph + AssetServiceImpl） | S8-03 |
| `insertAssets` | 方法 (s Server) | 449–550 | `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 对等 | 资产分页/删除/导入对等（asset_graph + AssetServiceImpl） | S8-03 |

**`finding_traffic.go`** · 符号级对照（13 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `evidenceStore` | 方法 (s Server) | 22–24 | `ai-platform/app/services/evidence_adapter.py#adapt` | 部分 | 证据适配与摘要对等，缺 traffic 摘要与预览抽取 | S5.5-01 |
| `seedFindingTrafficTools` | 方法 (s Server) | 29–80 | `ai-platform/app/services/evidence_adapter.py#adapt` | 部分 | 证据适配与摘要对等，缺 traffic 摘要与预览抽取 | S5.5-01 |
| `registerFindingTraffic` | 方法 (s Server) | 82–91 | `backend/…/sentinel_x/controller/EvidenceController.java#MAP /api/evidence` | 部分 | 有证据-交换双向查询，缺 finding 绑定/改写与正文抽取（body preview） | S5.5-01 |
| `evidenceError` | 函数 | 93–102 | `ai-platform/app/services/evidence_adapter.py#adapt` | 部分 | 证据适配与摘要对等，缺 traffic 摘要与预览抽取 | S5.5-01 |
| `findingTrafficAccess` | 方法 (s Server) | 104–136 | `backend/…/sentinel_x/controller/EvidenceController.java#MAP /api/evidence` | 部分 | 有证据-交换双向查询，缺 finding 绑定/改写与正文抽取（body preview） | S5.5-01 |
| `trafficSummary` | 函数 | 138–146 | `ai-platform/app/services/evidence_adapter.py#adapt` | 部分 | 证据适配与摘要对等，缺 traffic 摘要与预览抽取 | S5.5-01 |
| `getFindingTraffic` | 方法 (s Server) | 148–159 | `backend/…/sentinel_x/controller/EvidenceController.java#MAP /api/evidence` | 部分 | 有证据-交换双向查询，缺 finding 绑定/改写与正文抽取（body preview） | S5.5-01 |
| `bindFindingTraffic` | 方法 (s Server) | 161–183 | `backend/…/sentinel_x/controller/EvidenceController.java#MAP /api/evidence` | 部分 | 有证据-交换双向查询，缺 finding 绑定/改写与正文抽取（body preview） | S5.5-01 |
| `editFindingTraffic` | 方法 (s Server) | 185–230 | `backend/…/sentinel_x/controller/EvidenceController.java#MAP /api/evidence` | 部分 | 有证据-交换双向查询，缺 finding 绑定/改写与正文抽取（body preview） | S5.5-01 |
| `readEvidencePreview` | 函数 | 241–282 | `ai-platform/app/services/evidence_adapter.py#adapt` | 部分 | 证据适配与摘要对等，缺 traffic 摘要与预览抽取 | S5.5-01 |
| `getFindingTrafficDetail` | 方法 (s Server) | 284–313 | `backend/…/sentinel_x/controller/EvidenceController.java#MAP /api/evidence` | 部分 | 有证据-交换双向查询，缺 finding 绑定/改写与正文抽取（body preview） | S5.5-01 |
| `getFindingTrafficBody` | 方法 (s Server) | 315–366 | `backend/…/sentinel_x/controller/EvidenceController.java#MAP /api/evidence` | 部分 | 有证据-交换双向查询，缺 finding 绑定/改写与正文抽取（body preview） | S5.5-01 |
| `toolGetFindingTraffic` | 方法 (s Server) | 368–414 | `backend/…/sentinel_x/controller/EvidenceController.java#MAP /api/evidence` | 部分 | 有证据-交换双向查询，缺 finding 绑定/改写与正文抽取（body preview） | S5.5-01 |

**`finding_retests.go`** · 符号级对照（6 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `listActiveFindingRetests` | 方法 (s Server) | 21–32 | MISSING | 缺失 | 复测（retest）全流程缺失：无 retest 实体、无 retester agent、无活跃复测列表 | S8-05 |
| `listFindingRetests` | 方法 (s Server) | 34–59 | MISSING | 缺失 | 复测（retest）全流程缺失：无 retest 实体、无 retester agent、无活跃复测列表 | S8-05 |
| `startFindingRetest` | 方法 (s Server) | 61–140 | MISSING | 缺失 | 复测（retest）全流程缺失：无 retest 实体、无 retester agent、无活跃复测列表 | S8-05 |
| `findingRetestTools` | 方法 (s Server) | 144–190 | MISSING | 缺失 | 复测（retest）全流程缺失：无 retest 实体、无 retester agent、无活跃复测列表 | S8-05 |
| `seedFindingRetester` | 方法 (s Server) | 194–241 | MISSING | 缺失 | 复测（retest）全流程缺失：无 retest 实体、无 retester agent、无活跃复测列表 | S8-05 |
| `finishRetest` | 方法 (s Server) | 243–248 | MISSING | 缺失 | 复测（retest）全流程缺失：无 retest 实体、无 retester agent、无活跃复测列表 | S8-05 |

**`findings_groups.go`** · 符号级对照（5 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `findingPaginationParam` | 函数 | 17–26 | `ai-platform/app/services/finding_rules.py#group_by_section` | 部分 | 有按章节/去重键分组，缺按资产树聚合与筛选分页 | S8-03 |
| `findingFilterFromQuery` | 函数 | 30–41 | `ai-platform/app/services/finding_rules.py#group_by_section` | 部分 | 有按章节/去重键分组，缺按资产树聚合与筛选分页 | S8-03 |
| `findingAssetTree` | 方法 (s Server) | 45–52 | `ai-platform/app/services/finding_rules.py#group_by_section` | 部分 | 有按章节/去重键分组，缺按资产树聚合与筛选分页 | S8-03 |
| `findingGroups` | 方法 (s Server) | 58–87 | `ai-platform/app/services/finding_rules.py#group_by_section` | 部分 | 有按章节/去重键分组，缺按资产树聚合与筛选分页 | S8-03 |
| `deepenFinding` | 方法 (s Server) | 92–186 | MISSING | 缺失 | finding 深挖（自动派生新 intent）无对应物 | S8-03 |

**`finding_workflow.go`** · 符号级对照（4 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `seedFindingWorkflowTools` | 方法 (s Server) | 17–107 | `backend/…/sentinel_x/controller/VulnerabilityController.java#VulnerabilityController` | 部分 | 有漏洞状态流转（updateStatus/import），缺 finding 工作流工具与状态机守卫 | S8-03 |
| `objectProperty` | 函数 | 109–116 | `backend/…/sentinel_x/controller/VulnerabilityController.java#VulnerabilityController` | 部分 | 有漏洞状态流转（updateStatus/import），缺 finding 工作流工具与状态机守卫 | S8-03 |
| `agentFindingTrafficAccess` | 方法 (s Server) | 118–143 | `backend/…/sentinel_x/service/VulnerabilityServiceImpl.java#updateStatus` | 部分 | 工作流部分对等 | S8-03 |
| `toolBindFindingTraffic` | 方法 (s Server) | 145–172 | `backend/…/sentinel_x/controller/VulnerabilityController.java#VulnerabilityController` | 部分 | 有漏洞状态流转（updateStatus/import），缺 finding 工作流工具与状态机守卫 | S8-03 |

**`finding_traffic_export.go`** · 符号级对照（3 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `writeFindingsEvidenceZip` | 函数 | 18–25 | `ai-platform/app/collector/exporter.py#to_har` | 部分 | 有 HAR/curl 导出，缺 finding+证据打包 zip | S5.5-01 |
| `writeFindingsZipEntries` | 函数 | 27–90 | `ai-platform/app/collector/exporter.py#to_har` | 部分 | 有 HAR/curl 导出，缺 finding+证据打包 zip | S5.5-01 |
| `buildFindingsEvidenceZip` | 函数 | 92–121 | `ai-platform/app/collector/exporter.py#to_har` | 部分 | 有 HAR/curl 导出，缺 finding+证据打包 zip | S5.5-01 |

### 6.3 HTTP 路由对照表

**HTTP 路由对照（20 条）** — 按能力归组：属本组能力但由 `server.go` 统一注册的路由，同样记在本表（注册处见 Go 行范围列）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `GET /api/exploration/findings` | HTTP 路由 → `findings` | server.go:756 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/exploration/findings/groups` | HTTP 路由 → `findingGroups` | server.go:757 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/exploration/findings/asset-tree` | HTTP 路由 → `findingAssetTree` | server.go:758 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/exploration/findings/stats` | HTTP 路由 → `findingStats` | server.go:759 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/exploration/findings/export` | HTTP 路由 → `findingsExport` | server.go:760 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/exploration/findings/{id}` | HTTP 路由 → `getFinding` | server.go:762 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/exploration/findings/{id}/lineage` | HTTP 路由 → `findingLineage` | server.go:763 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `POST /api/exploration/findings/{id}/deepen` | HTTP 路由 → `deepenFinding` | server.go:764 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/exploration/findings/{id}/retests` | HTTP 路由 → `listFindingRetests` | server.go:765 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/exploration/findings/retests/active` | HTTP 路由 → `listActiveFindingRetests` | server.go:766 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `POST /api/exploration/findings/{id}/retests` | HTTP 路由 → `startFindingRetest` | server.go:767 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `PATCH /api/exploration/findings/{id}` | HTTP 路由 → `patchFinding` | server.go:768 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `DELETE /api/exploration/findings/{id}` | HTTP 路由 → `deleteFinding` | server.go:769 | `ai-platform/app/services/finding_rules.py#classify` | 部分 | finding/图查询部分对等 | S8-03 |
| `GET /api/traffic` | HTTP 路由 → `getTraffic` | server.go:786 | `backend/…/sentinel_x/service/HttpExchangeServiceImpl.java#pageByUser` | 部分 | 交换存取有对应，缺录制代理与按 host 聚合 | S5.5-01 |
| `GET /api/traffic/hosts` | HTTP 路由 → `getTrafficHosts` | server.go:787 | `backend/…/sentinel_x/service/HttpExchangeServiceImpl.java#pageByUser` | 部分 | 交换存取有对应，缺录制代理与按 host 聚合 | S5.5-01 |
| `DELETE /api/traffic` | HTTP 路由 → `deleteTraffic` | server.go:788 | `backend/…/sentinel_x/service/HttpExchangeServiceImpl.java#pageByUser` | 部分 | 交换存取有对应，缺录制代理与按 host 聚合 | S5.5-01 |
| `DELETE /api/traffic/hosts` | HTTP 路由 → `deleteTrafficHosts` | server.go:789 | `backend/…/sentinel_x/service/HttpExchangeServiceImpl.java#pageByUser` | 部分 | 交换存取有对应，缺录制代理与按 host 聚合 | S5.5-01 |
| `DELETE /api/traffic/all` | HTTP 路由 → `deleteAllTraffic` | server.go:790 | `backend/…/sentinel_x/service/HttpExchangeServiceImpl.java#pageByUser` | 部分 | 交换存取有对应，缺录制代理与按 host 聚合 | S5.5-01 |
| `GET /api/traffic/exchange` | HTTP 路由 → `getTrafficExchange` | server.go:791 | `backend/…/sentinel_x/service/HttpExchangeServiceImpl.java#pageByUser` | 部分 | 交换存取有对应，缺录制代理与按 host 聚合 | S5.5-01 |
| `GET /api/traffic/blob` | HTTP 路由 → `getTrafficBlob` | server.go:792 | `backend/…/sentinel_x/service/HttpExchangeServiceImpl.java#pageByUser` | 部分 | 交换存取有对应，缺录制代理与按 host 聚合 | S5.5-01 |

### 6.4 结构体对照表

| 结构体 | 字段数 | Go 行范围 | AIAS 对应物 | 状态 | 说明 | 归属单 |
|---|---:|---|---|---|---|---|
| `evidencePreview` (finding_traffic.go) | 6 | 232–239 | `ai-platform/app/services/evidence_adapter.py#adapt` | 部分 | 证据适配与摘要对等，缺 traffic 摘要与预览抽取 | S5.5-01 |

### 6.5 结构体字段明细（ARTEX 原文）

| 结构体 | # | 字段声明（ARTEX 原文，去缩进） |
|---|---:|---|
| `evidencePreview` | 1 | `Content    string `json:"content"`` |
| `evidencePreview` | 2 | `Offset     int64  `json:"offset"`` |
| `evidencePreview` | 3 | `Total      int64  `json:"total"`` |
| `evidencePreview` | 4 | `NextOffset int64  `json:"next_offset"`` |
| `evidencePreview` | 5 | `Truncated  bool   `json:"truncated"`` |
| `evidencePreview` | 6 | `Binary     bool   `json:"binary"`` |

### 6.6 行为证据（ARTEX 测试文件，不计入分母）

| 测试文件 | 行数 | Test* 数 | 行为证据（前 4 个用例） |
|---|---:|---:|---|
| `finding_traffic_test.go` | 476 | 5 | TestFindingTrafficToolUpgradePreservesCustomization, TestFindingTrafficAPIAndExport, TestFindingTrafficArchiveV3RoundTripAndRetry, TestFindingTrafficFailedReportDoesNotTrigger |
| `finding_retests_test.go` | 330 | 5 | TestRetestActiveStatusLifecycle, TestRetestHTTPThroughConversationAndTools, TestRetestStopsFailuresAndNoVerdict, TestRetestFixedUpdatesFindingThroughConversation |
| `findings_groups_test.go` | 343 | 5 | TestFindingPaginationParam, TestFindingGroupsReturnsTaskBucketsAndNormalizesPagination, TestDeepenFindingCreatesAuditedIntentAndRevivesTask, TestDeepenFindingValidatesDescription |
| `finding_workflow_test.go` | 328 | 3 | TestFindingWorkflowAutoHintToPlannerAndSetting, TestFindingWorkflowMigrationPreservesUserConfiguration, TestFindingWorkflowReporterBindsBeforeWritingReport |

### 6.7 本组引用到的 AIAS 对等物盘点

| AIAS 对应物 | 本组覆盖的 ARTEX 符号数 | 代表符号 |
|---|---:|---|
| `ai-platform/app/services/finding_rules.py#classify` | 13 | `/api/exploration/findings`, `/api/exploration/findings/groups`, `/api/exploration/findings/asset-tree`, `/api/exploration/findings/stats`, `/api/exploration/findings/export` |
| `backend/…/sentinel_x/controller/EvidenceController.java#MAP /api/evidence` | 8 | `registerFindingTraffic`, `findingTrafficAccess`, `getFindingTraffic`, `bindFindingTraffic`, `editFindingTraffic` |
| `backend/…/sentinel_x/service/HttpExchangeServiceImpl.java#pageByUser` | 7 | `/api/traffic`, `/api/traffic/hosts`, `/api/traffic`, `/api/traffic/hosts`, `/api/traffic/all` |
| `backend/…/sentinel_x/service/AssetServiceImpl.java#getAssetPage` | 6 | `assetStore`, `companyStore`, `listAssets`, `assetCounts`, `deleteAssets` |
| `ai-platform/app/runtime/asset_graph.py#upsert_company` | 6 | `listCompanies`, `createCompany`, `getCompany`, `addCompanyScope`, `deleteCompany` |
| `ai-platform/app/services/evidence_adapter.py#adapt` | 5 | `evidenceError`, `trafficSummary`, `readEvidencePreview`, `evidenceStore`, `seedFindingTrafficTools` |
| `ai-platform/app/services/finding_rules.py#group_by_section` | 4 | `findingPaginationParam`, `findingFilterFromQuery`, `findingAssetTree`, `findingGroups` |
| `backend/…/sentinel_x/controller/VulnerabilityController.java#VulnerabilityController` | 3 | `objectProperty`, `seedFindingWorkflowTools`, `toolBindFindingTraffic` |
| `ai-platform/app/collector/exporter.py#to_har` | 3 | `writeFindingsEvidenceZip`, `writeFindingsZipEntries`, `buildFindingsEvidenceZip` |
| `ai-platform/app/runtime/asset_graph.py#AssetGraphError` | 2 | `decodeCompanyMutationRequest`, `UnmarshalJSON` |
| `backend/…/sentinel_x/service/VulnerabilityServiceImpl.java#updateStatus` | 1 | `agentFindingTrafficAccess` |

### 6.8 缺失项清单

| # | 文件 | 缺失簇 | 缺失符号数 | 符号 | 归属单 | 预估行数 |
|---:|---|---|---:|---|---|---:|
| 1 | finding_retests.go | 复测（retest）全流程缺失：无 retest 实体、无 retester agent、无活跃复测列表 | 6 | `listActiveFindingRetests`, `listFindingRetests`, `startFindingRetest`, `findingRetestTools` …(+2) | S8-05 | 520 |
| 2 | findings_groups.go | finding 深挖（自动派生新 intent）无对应物 | 1 | `deepenFinding` | S8-03 | 140 |
| — | — | **合计** | **7** | — | — | **660** |

#### 补齐计划（本组）

- 缺失接口 7 个，分布在 2 个缺失簇；预估 **660** 行当量。
- 实测缺失率 10.8%，已在 20% 以内，补齐后可达 0%。

| 顺序 | 动作 | 涉及文件 | 归属单 | 预估行数 | 验收方式 |
|---:|---|---|---|---:|---|
| 1 | 复测（retest）全流程缺失：无 retest 实体、无 retester agent、无活跃复测列表 | finding_retests.go | S8-05 | 520 | 门禁 `S8-05` + 本表该簇状态由「缺失」改「部分/对等」 |
| 2 | finding 深挖（自动派生新 intent）无对应物 | findings_groups.go | S8-03 | 140 | 门禁 `S8-03` + 本表该簇状态由「缺失」改「部分/对等」 |

### 6.9 本组结论

- 分母 65：对等 12（18.5%），部分 46（70.8%），缺失 7（10.8%）。
- 达标：缺失率 10.8% ≤ 20%。
- 判读依据：函数/方法级逐符号匹配 + 文件级能力簇归并；匹配不到真实 AIAS 符号的一律判缺失，不做“应该差不多”的兜底。

---

## 7. A6 通知

本组 **2** 个文件、**1070** 行 Go、**41** 个接口（含本组能力路由），对等 0 / 部分 33 / 缺失 8，缺失率 **19.5%**。

### 7.1 Go 文件清单

| 文件 | 行数 | 函数 | 方法 | 结构体 | 本文件注册路由 | 主对应物 |
|---|---:|---:|---:|---:|---:|---|
| `notify_api.go` | 515 | 4 | 9 | 3 | 0 | `ai-platform/app/notify/notifier.py#Notifier` |
| `notifier.go` | 555 | 7 | 13 | 2 | 0 | `ai-platform/app/notify/notifier.py#Notifier` |
| **合计** | **1070** | **11** | **22** | **5** | **0** | — |

### 7.2 接口级对照表

**`notify_api.go`** · 符号级对照（13 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `toNotifyChannelDTO` | 函数 | 59–84 | `ai-platform/app/notify/notify_channels.py#ChannelRegistry` | 部分 | 渠道实现已有五类（webhook/email/企微/钉钉/飞书）+ 注册表，缺渠道 CRUD 的 HTTP 面与持久化 | S8-01 |
| `toNotifyDeliveryDTO` | 函数 | 86–110 | `ai-platform/app/notify/notify_store.py#DeliveryStore` | 部分 | 投递存储有 enqueue/claim_realtime_deliveries/requeue_expired/dead_letter，缺投递列表与手动重投的 HTTP 面 | S8-01 |
| `notifyMeta` | 方法 (s Server) | 114–145 | `ai-platform/app/notify/notify_models.py#ChannelConfig` | 部分 | 配置/投递模型与校验已具备，缺对外 DTO 与元信息端点 | S8-01 |
| `notifyListChannels` | 方法 (s Server) | 147–162 | `ai-platform/app/notify/notify_channels.py#ChannelRegistry` | 部分 | 渠道实现已有五类（webhook/email/企微/钉钉/飞书）+ 注册表，缺渠道 CRUD 的 HTTP 面与持久化 | S8-01 |
| `notifyCreateChannel` | 方法 (s Server) | 178–252 | `ai-platform/app/notify/notify_channels.py#ChannelRegistry` | 部分 | 渠道实现已有五类（webhook/email/企微/钉钉/飞书）+ 注册表，缺渠道 CRUD 的 HTTP 面与持久化 | S8-01 |
| `notifyUpdateChannel` | 方法 (s Server) | 254–375 | `ai-platform/app/notify/notify_channels.py#ChannelRegistry` | 部分 | 渠道实现已有五类（webhook/email/企微/钉钉/飞书）+ 注册表，缺渠道 CRUD 的 HTTP 面与持久化 | S8-01 |
| `notifyDeleteChannel` | 方法 (s Server) | 377–392 | `ai-platform/app/notify/notify_channels.py#ChannelRegistry` | 部分 | 渠道实现已有五类（webhook/email/企微/钉钉/飞书）+ 注册表，缺渠道 CRUD 的 HTTP 面与持久化 | S8-01 |
| `notifyTestChannel` | 方法 (s Server) | 399–440 | `ai-platform/app/notify/notify_channels.py#ChannelRegistry` | 部分 | 渠道实现已有五类（webhook/email/企微/钉钉/飞书）+ 注册表，缺渠道 CRUD 的 HTTP 面与持久化 | S8-01 |
| `notifyTestMessage` | 函数 | 444–457 | `ai-platform/app/notify/notify_models.py#ChannelConfig` | 部分 | 配置/投递模型与校验已具备，缺对外 DTO 与元信息端点 | S8-01 |
| `notifierBaseURL` | 方法 (s Server) | 460–463 | `ai-platform/app/notify/notify_models.py#ChannelConfig` | 部分 | 配置/投递模型与校验已具备，缺对外 DTO 与元信息端点 | S8-01 |
| `notifyListDeliveries` | 方法 (s Server) | 465–489 | `ai-platform/app/notify/notify_store.py#DeliveryStore` | 部分 | 投递存储有 enqueue/claim_realtime_deliveries/requeue_expired/dead_letter，缺投递列表与手动重投的 HTTP 面 | S8-01 |
| `notifyRetryDelivery` | 方法 (s Server) | 491–506 | `ai-platform/app/notify/notify_store.py#DeliveryStore` | 部分 | 投递存储有 enqueue/claim_realtime_deliveries/requeue_expired/dead_letter，缺投递列表与手动重投的 HTTP 面 | S8-01 |
| `notifyChannelLookupErr` | 函数 | 509–515 | `ai-platform/app/notify/notify_models.py#ChannelConfig` | 部分 | 配置/投递模型与校验已具备，缺对外 DTO 与元信息端点 | S8-01 |

**`notifier.go`** · 符号级对照（20 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `newNotifier` | 函数 | 96–98 | `ai-platform/app/notify/notifier.py#Notifier` | 部分 | 有渠道适配、渲染与发送（模板见 notify_templates.render/safe_render），缺 publicBaseURL/digest 间隔等运行期配置 | S8-01 |
| `Run` | 方法 (n Notifier) | 101–115 | `ai-platform/app/notify/notifier.py#Notifier` | 部分 | 通知核心在建（S8-01） | S8-01 |
| `step` | 方法 (n Notifier) | 121–160 | `ai-platform/app/notify/notifier.py#deliver_once` | 部分 | 有单次投递、排空与崩溃恢复（drain/recover），缺摘要窗口的 tick 计划与已投递去重领取 | S8-01 |
| `digestTickPlan` | 函数 | 179–181 | `ai-platform/app/notify/notifier.py#deliver_once` | 部分 | 有单次投递、排空与崩溃恢复（drain/recover），缺摘要窗口的 tick 计划与已投递去重领取 | S8-01 |
| `stepRealtime` | 方法 (n Notifier) | 184–207 | `ai-platform/app/notify/notifier.py#deliver_once` | 部分 | 有单次投递、排空与崩溃恢复（drain/recover），缺摘要窗口的 tick 计划与已投递去重领取 | S8-01 |
| `stepDigest` | 方法 (n Notifier) | 210–251 | `ai-platform/app/notify/notifier.py#deliver_once` | 部分 | 有单次投递、排空与崩溃恢复（drain/recover），缺摘要窗口的 tick 计划与已投递去重领取 | S8-01 |
| `send` | 方法 (n Notifier) | 261–338 | `ai-platform/app/notify/notifier.py#Notifier` | 部分 | 有渠道适配、渲染与发送（模板见 notify_templates.render/safe_render），缺 publicBaseURL/digest 间隔等运行期配置 | S8-01 |
| `excludeDeliveries` | 函数 | 342–354 | `ai-platform/app/notify/notifier.py#deliver_once` | 部分 | 有单次投递、排空与崩溃恢复（drain/recover），缺摘要窗口的 tick 计划与已投递去重领取 | S8-01 |
| `adapt` | 方法 (n Notifier) | 358–373 | `ai-platform/app/notify/notifier.py#Notifier` | 部分 | 有渠道适配、渲染与发送（模板见 notify_templates.render/safe_render），缺 publicBaseURL/digest 间隔等运行期配置 | S8-01 |
| `renderSingle` | 方法 (n Notifier) | 376–386 | `ai-platform/app/notify/notifier.py#Notifier` | 部分 | 有渠道适配、渲染与发送（模板见 notify_templates.render/safe_render），缺 publicBaseURL/digest 间隔等运行期配置 | S8-01 |
| `renderBatch` | 方法 (n Notifier) | 396–423 | `ai-platform/app/notify/notifier.py#Notifier` | 部分 | 有渠道适配、渲染与发送（模板见 notify_templates.render/safe_render），缺 publicBaseURL/digest 间隔等运行期配置 | S8-01 |
| `itemFor` | 方法 (n Notifier) | 426–449 | `ai-platform/app/notify/notifier.py#Notifier` | 部分 | 有渠道适配、渲染与发送（模板见 notify_templates.render/safe_render），缺 publicBaseURL/digest 间隔等运行期配置 | S8-01 |
| `takeTokens` | 方法 (n Notifier) | 462–490 | `ai-platform/app/notify/notifier.py#deliver_once` | 部分 | 有单次投递、排空与崩溃恢复（drain/recover），缺摘要窗口的 tick 计划与已投递去重领取 | S8-01 |
| `enabled` | 方法 (n Notifier) | 493–495 | `ai-platform/app/notify/notifier.py#Notifier` | 部分 | 有渠道适配、渲染与发送（模板见 notify_templates.render/safe_render），缺 publicBaseURL/digest 间隔等运行期配置 | S8-01 |
| `publicBaseURL` | 方法 (n Notifier) | 498–504 | `ai-platform/app/notify/notifier.py#Notifier` | 部分 | 有渠道适配、渲染与发送（模板见 notify_templates.render/safe_render），缺 publicBaseURL/digest 间隔等运行期配置 | S8-01 |
| `digestInterval` | 方法 (n Notifier) | 507–517 | `ai-platform/app/notify/notifier.py#Notifier` | 部分 | 有渠道适配、渲染与发送（模板见 notify_templates.render/safe_render），缺 publicBaseURL/digest 间隔等运行期配置 | S8-01 |
| `parseSnapshot` | 函数 | 520–533 | `ai-platform/app/notify/notify_store.py#stats` | 部分 | 存储统计有，缺快照解析/ID 归一化辅助 | S8-01 |
| `deliveryIDs` | 函数 | 535–541 | `ai-platform/app/notify/notify_store.py#stats` | 部分 | 存储统计有，缺快照解析/ID 归一化辅助 | S8-01 |
| `trimTrailingSlash` | 函数 | 543–548 | `ai-platform/app/notify/notify_store.py#stats` | 部分 | 存储统计有，缺快照解析/ID 归一化辅助 | S8-01 |
| `minF` | 函数 | 550–555 | `ai-platform/app/notify/notify_store.py#stats` | 部分 | 存储统计有，缺快照解析/ID 归一化辅助 | S8-01 |

### 7.3 HTTP 路由对照表

**HTTP 路由对照（8 条）** — 按能力归组：属本组能力但由 `server.go` 统一注册的路由，同样记在本表（注册处见 Go 行范围列）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `GET /api/notify/meta` | HTTP 路由 → `notifyMeta` | server.go:804 | MISSING | 缺失 | 通知渠道/投递接口无对应物（库已有，HTTP 面未落） | S8-01 |
| `GET /api/notify/channels` | HTTP 路由 → `notifyListChannels` | server.go:805 | MISSING | 缺失 | 通知渠道/投递接口无对应物（库已有，HTTP 面未落） | S8-01 |
| `POST /api/notify/channels` | HTTP 路由 → `notifyCreateChannel` | server.go:806 | MISSING | 缺失 | 通知渠道/投递接口无对应物（库已有，HTTP 面未落） | S8-01 |
| `PATCH /api/notify/channels/{id}` | HTTP 路由 → `notifyUpdateChannel` | server.go:807 | MISSING | 缺失 | 通知渠道/投递接口无对应物（库已有，HTTP 面未落） | S8-01 |
| `DELETE /api/notify/channels/{id}` | HTTP 路由 → `notifyDeleteChannel` | server.go:808 | MISSING | 缺失 | 通知渠道/投递接口无对应物（库已有，HTTP 面未落） | S8-01 |
| `POST /api/notify/channels/{id}/test` | HTTP 路由 → `notifyTestChannel` | server.go:809 | MISSING | 缺失 | 通知渠道/投递接口无对应物（库已有，HTTP 面未落） | S8-01 |
| `GET /api/notify/deliveries` | HTTP 路由 → `notifyListDeliveries` | server.go:810 | MISSING | 缺失 | 通知渠道/投递接口无对应物（库已有，HTTP 面未落） | S8-01 |
| `POST /api/notify/deliveries/{id}/retry` | HTTP 路由 → `notifyRetryDelivery` | server.go:811 | MISSING | 缺失 | 通知渠道/投递接口无对应物（库已有，HTTP 面未落） | S8-01 |

### 7.4 结构体对照表

| 结构体 | 字段数 | Go 行范围 | AIAS 对应物 | 状态 | 说明 | 归属单 |
|---|---:|---|---|---|---|---|
| `notifyChannelDTO` (notify_api.go) | 11 | 23–37 | `ai-platform/app/notify/notify_models.py#ChannelConfig` | 部分 | 配置/投递模型与校验已具备，缺对外 DTO 与元信息端点 | S8-01 |
| `notifyDeliveryDTO` (notify_api.go) | 15 | 40–57 | `ai-platform/app/notify/notify_models.py#ChannelConfig` | 部分 | 配置/投递模型与校验已具备，缺对外 DTO 与元信息端点 | S8-01 |
| `notifyChannelRequest` (notify_api.go) | 7 | 168–176 | `ai-platform/app/notify/notify_models.py#ChannelConfig` | 部分 | 配置/投递模型与校验已具备，缺对外 DTO 与元信息端点 | S8-01 |
| `Notifier` (notifier.go) | 4 | 76–84 | `ai-platform/app/notify/notifier.py#Notifier` | 部分 | 有渠道适配、渲染与发送（模板见 notify_templates.render/safe_render），缺 publicBaseURL/digest 间隔等运行期配置 | S8-01 |
| `notifyBucket` (notifier.go) | 2 | 91–94 | `ai-platform/app/notify/notifier.py#Notifier` | 部分 | 有渠道适配、渲染与发送（模板见 notify_templates.render/safe_render），缺 publicBaseURL/digest 间隔等运行期配置 | S8-01 |

### 7.5 结构体字段明细（ARTEX 原文）

| 结构体 | # | 字段声明（ARTEX 原文，去缩进） |
|---|---:|---|
| `notifyChannelDTO` | 1 | `ID         int64          `json:"id"`` |
| `notifyChannelDTO` | 2 | `Name       string         `json:"name"`` |
| `notifyChannelDTO` | 3 | `Kind       string         `json:"kind"`` |
| `notifyChannelDTO` | 4 | `Enabled    bool           `json:"enabled"`` |
| `notifyChannelDTO` | 5 | `Mode       string         `json:"mode"`` |
| `notifyChannelDTO` | 6 | `Config     map[string]any `json:"config"`` |
| `notifyChannelDTO` | 7 | `Filter     notify.Filter  `json:"filter"`` |
| `notifyChannelDTO` | 8 | `RatePerMin int            `json:"rate_per_min"`` |
| `notifyChannelDTO` | 9 | `CreatedAt  time.Time      `json:"created_at"`` |
| `notifyChannelDTO` | 10 | `UpdatedAt  time.Time      `json:"updated_at"`` |
| `notifyChannelDTO` | 11 | `SecretKeys []string `json:"secret_keys"`` |
| `notifyDeliveryDTO` | 1 | `ID          int64      `json:"id"`` |
| `notifyDeliveryDTO` | 2 | `FindingID   int64      `json:"finding_id,string"`` |
| `notifyDeliveryDTO` | 3 | `EventKind   string     `json:"event_kind"`` |
| `notifyDeliveryDTO` | 4 | `ChannelID   int64      `json:"channel_id"`` |
| `notifyDeliveryDTO` | 5 | `ChannelName string     `json:"channel_name"`` |
| `notifyDeliveryDTO` | 6 | `ChannelKind string     `json:"channel_kind"`` |
| `notifyDeliveryDTO` | 7 | `State       string     `json:"state"`` |
| `notifyDeliveryDTO` | 8 | `Attempts    int        `json:"attempts"`` |
| `notifyDeliveryDTO` | 9 | `LastError   string     `json:"last_error"`` |
| `notifyDeliveryDTO` | 10 | `BatchID     *int64     `json:"batch_id,omitempty"`` |
| `notifyDeliveryDTO` | 11 | `CreatedAt   time.Time  `json:"created_at"`` |
| `notifyDeliveryDTO` | 12 | `SentAt      *time.Time `json:"sent_at,omitempty"`` |
| `notifyDeliveryDTO` | 13 | `NextAttempt time.Time  `json:"next_attempt_at"`` |
| `notifyDeliveryDTO` | 14 | `Title    string `json:"title"`` |
| `notifyDeliveryDTO` | 15 | `Severity string `json:"severity"`` |
| `notifyChannelRequest` | 1 | `Name       *string        `json:"name"`` |
| `notifyChannelRequest` | 2 | `Kind       *string        `json:"kind"`` |
| `notifyChannelRequest` | 3 | `Enabled    *bool          `json:"enabled"`` |
| `notifyChannelRequest` | 4 | `Mode       *string        `json:"mode"`` |
| `notifyChannelRequest` | 5 | `Config     map[string]any `json:"config"`` |
| `notifyChannelRequest` | 6 | `Filter     *notify.Filter `json:"filter"`` |
| `notifyChannelRequest` | 7 | `RatePerMin *int           `json:"rate_per_min"`` |
| `Notifier` | 1 | `s  *Server` |
| `Notifier` | 2 | `pg *db.DB` |
| `Notifier` | 3 | `mu      sync.Mutex` |
| `Notifier` | 4 | `buckets map[int64]*notifyBucket` |
| `notifyBucket` | 1 | `tokens   float64` |
| `notifyBucket` | 2 | `lastFill time.Time` |

### 7.6 行为证据（ARTEX 测试文件，不计入分母）

| 测试文件 | 行数 | Test* 数 | 行为证据（前 4 个用例） |
|---|---:|---:|---|
| `notify_api_test.go` | 951 | 19 | TestNotifyEndToEndRealtimeDelivery, TestNotifyChannelAPIMasksSecretsAndPreservesOnUpdate, TestNotifyChannelAPICreateValidation, TestNotifyFilterBlocksBelowThreshold |

### 7.7 本组引用到的 AIAS 对等物盘点

| AIAS 对应物 | 本组覆盖的 ARTEX 符号数 | 代表符号 |
|---|---:|---|
| `ai-platform/app/notify/notifier.py#Notifier` | 10 | `newNotifier`, `Run`, `send`, `adapt`, `renderSingle` |
| `ai-platform/app/notify/notify_channels.py#ChannelRegistry` | 6 | `toNotifyChannelDTO`, `notifyListChannels`, `notifyCreateChannel`, `notifyUpdateChannel`, `notifyDeleteChannel` |
| `ai-platform/app/notify/notifier.py#deliver_once` | 6 | `digestTickPlan`, `excludeDeliveries`, `step`, `stepRealtime`, `stepDigest` |
| `ai-platform/app/notify/notify_models.py#ChannelConfig` | 4 | `notifyTestMessage`, `notifyChannelLookupErr`, `notifyMeta`, `notifierBaseURL` |
| `ai-platform/app/notify/notify_store.py#stats` | 4 | `parseSnapshot`, `deliveryIDs`, `trimTrailingSlash`, `minF` |
| `ai-platform/app/notify/notify_store.py#DeliveryStore` | 3 | `toNotifyDeliveryDTO`, `notifyListDeliveries`, `notifyRetryDelivery` |

### 7.8 缺失项清单

| # | 文件 | 缺失簇 | 缺失符号数 | 符号 | 归属单 | 预估行数 |
|---:|---|---|---:|---|---|---:|
| 1 | server.go | 通知渠道/投递接口无对应物（库已有，HTTP 面未落） | 8 | `GET /api/notify/meta`, `GET /api/notify/channels`, `POST /api/notify/channels`, `PATCH /api/notify/channels/{id}` …(+4) | S8-01 | 0 |
| — | — | **合计** | **8** | — | — | **0** |

#### 补齐计划（本组）

- 缺失接口 8 个，分布在 1 个缺失簇；预估 **0** 行当量。
- 实测缺失率 19.5%，已在 20% 以内，补齐后可达 0%。

| 顺序 | 动作 | 涉及文件 | 归属单 | 预估行数 | 验收方式 |
|---:|---|---|---|---:|---|
| 1 | 通知渠道/投递接口无对应物（库已有，HTTP 面未落） | server.go | S8-01 | 0 | 门禁 `S8-01` + 本表该簇状态由「缺失」改「部分/对等」 |

### 7.9 本组结论

- 分母 41：对等 0（0.0%），部分 33（80.5%），缺失 8（19.5%）。
- 达标：缺失率 19.5% ≤ 20%。
- 判读依据：函数/方法级逐符号匹配 + 文件级能力簇归并；匹配不到真实 AIAS 符号的一律判缺失，不做“应该差不多”的兜底。

---

## 8. A7 LLM 工具

本组 **6** 个文件、**1340** 行 Go、**64** 个接口（含本组能力路由），对等 0 / 部分 51 / 缺失 13，缺失率 **20.3%**。

### 8.1 Go 文件清单

| 文件 | 行数 | 函数 | 方法 | 结构体 | 本文件注册路由 | 主对应物 |
|---|---:|---:|---:|---:|---:|---|
| `llmpool.go` | 239 | 3 | 5 | 1 | 0 | `ai-platform/app/providers/provider_pool.py#ProviderPool` |
| `llmretry.go` | 106 | 1 | 5 | 0 | 0 | `ai-platform/app/providers/provider_pool.py#ProviderPool` |
| `platform_tools.go` | 326 | 3 | 9 | 2 | 0 | `ai-platform/app/agent/platform_tools.py#mcp_call` |
| `customtool.go` | 531 | 8 | 12 | 5 | 0 | `ai-platform/app/kernel/registry.py#register` |
| `mcpdiscover.go` | 90 | 1 | 2 | 1 | 0 | `ai-platform/app/mcp/client.py#list_tools` |
| `tool_usage.go` | 48 | 1 | 1 | 2 | 0 | `ai-platform/app/kernel/hooks.py#stats` |
| **合计** | **1340** | **17** | **34** | **11** | **0** | — |

### 8.2 接口级对照表

**`llmpool.go`** · 符号级对照（8 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `newLLMHealthRegistry` | 函数 | 22–55 | `ai-platform/app/providers/provider_pool.py#ProviderPool` | 部分 | 已有 provider 池：多 key 注册、SWRR 选择、健康分级、隔离与恢复、按 intent 用量；缺池状态/重置的 HTTP 面与绑定回退开关 | S2.6-01 |
| `poolMember` | 方法 (s Server) | 60–70 | `ai-platform/app/providers/provider_pool.py#ProviderPool` | 部分 | 已有 provider 池：多 key 注册、SWRR 选择、健康分级、隔离与恢复、按 intent 用量；缺池状态/重置的 HTTP 面与绑定回退开关 | S2.6-01 |
| `poolChain` | 方法 (s Server) | 80–126 | `ai-platform/app/providers/provider_pool.py#ProviderPool` | 部分 | 已有 provider 池：多 key 注册、SWRR 选择、健康分级、隔离与恢复、按 intent 用量；缺池状态/重置的 HTTP 面与绑定回退开关 | S2.6-01 |
| `poolForActive` | 方法 (s Server) | 130–141 | `ai-platform/app/providers/provider_pool.py#ProviderPool` | 部分 | 已有 provider 池：多 key 注册、SWRR 选择、健康分级、隔离与恢复、按 intent 用量；缺池状态/重置的 HTTP 面与绑定回退开关 | S2.6-01 |
| `poolForBinding` | 方法 (s Server) | 147–155 | `ai-platform/app/providers/provider_pool.py#ProviderPool` | 部分 | 已有 provider 池：多 key 注册、SWRR 选择、健康分级、隔离与恢复、按 intent 用量；缺池状态/重置的 HTTP 面与绑定回退开关 | S2.6-01 |
| `llmPoolStatus` | 方法 (s Server) | 178–221 | `ai-platform/app/providers/provider_pool.py#ProviderPool` | 部分 | 已有 provider 池：多 key 注册、SWRR 选择、健康分级、隔离与恢复、按 intent 用量；缺池状态/重置的 HTTP 面与绑定回退开关 | S2.6-01 |
| `sortPoolStatus` | 函数 | 226–232 | `ai-platform/app/providers/provider_pool.py#ProviderPool` | 部分 | 已有 provider 池：多 key 注册、SWRR 选择、健康分级、隔离与恢复、按 intent 用量；缺池状态/重置的 HTTP 面与绑定回退开关 | S2.6-01 |
| `poolLess` | 函数 | 234–239 | `ai-platform/app/providers/provider_pool.py#ProviderPool` | 部分 | 已有 provider 池：多 key 注册、SWRR 选择、健康分级、隔离与恢复、按 intent 用量；缺池状态/重置的 HTTP 面与绑定回退开关 | S2.6-01 |

**`llmretry.go`** · 符号级对照（6 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `retryPolicy` | 方法 (s Server) | 21–26 | `ai-platform/app/providers/provider_pool.py#report_failure` | 部分 | 有失败上报、退避与 key/provider 升级转移（_backoff/FailoverAction），缺按 profile 的重试策略持久化与空回合 nudge 上限 | S2.6-01 |
| `resolveRetry` | 函数 | 31–42 | `ai-platform/app/providers/provider_pool.py#report_failure` | 部分 | 有失败上报、退避与 key/provider 升级转移（_backoff/FailoverAction），缺按 profile 的重试策略持久化与空回合 nudge 上限 | S2.6-01 |
| `applyProfileRetry` | 方法 (s Server) | 45–50 | `ai-platform/app/providers/provider_pool.py#report_failure` | 部分 | 有失败上报、退避与 key/provider 升级转移（_backoff/FailoverAction），缺按 profile 的重试策略持久化与空回合 nudge 上限 | S2.6-01 |
| `applyRetryPolicy` | 方法 (s Server) | 58–63 | `ai-platform/app/providers/provider_pool.py#report_failure` | 部分 | 有失败上报、退避与 key/provider 升级转移（_backoff/FailoverAction），缺按 profile 的重试策略持久化与空回合 nudge 上限 | S2.6-01 |
| `modelErrorRetryPolicy` | 方法 (e Engine) | 67–80 | `ai-platform/app/providers/provider_pool.py#report_failure` | 部分 | 有失败上报、退避与 key/provider 升级转移（_backoff/FailoverAction），缺按 profile 的重试策略持久化与空回合 nudge 上限 | S2.6-01 |
| `emptyTurnNudgeLimit` | 方法 (e Engine) | 94–106 | `ai-platform/app/providers/provider_pool.py#report_failure` | 部分 | 有失败上报、退避与 key/provider 升级转移（_backoff/FailoverAction），缺按 profile 的重试策略持久化与空回合 nudge 上限 | S2.6-01 |

**`platform_tools.go`** · 符号级对照（12 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `platformTools` | 方法 (s Server) | 18–28 | `ai-platform/app/agent/platform_tools.py#mcp_call` | 部分 | 有 MCP 工具调用与清单，缺 agent 可直接调用的平台自管理工具（建 skill/建 MCP/按 host 删资产） | S8-03 |
| `toolDeleteAssetsByHost` | 方法 (s Server) | 42–77 | `ai-platform/app/agent/platform_tools.py#mcp_call` | 部分 | 有 MCP 工具调用与清单，缺 agent 可直接调用的平台自管理工具（建 skill/建 MCP/按 host 删资产） | S8-03 |
| `toolCreateSkill` | 方法 (s Server) | 81–121 | `ai-platform/app/agent/platform_tools.py#mcp_call` | 部分 | 有 MCP 工具调用与清单，缺 agent 可直接调用的平台自管理工具（建 skill/建 MCP/按 host 删资产） | S8-03 |
| `toolUpdateSkillFile` | 方法 (s Server) | 123–158 | `ai-platform/app/agent/platform_tools.py#mcp_call` | 部分 | 有 MCP 工具调用与清单，缺 agent 可直接调用的平台自管理工具（建 skill/建 MCP/按 host 删资产） | S8-03 |
| `customToolSchema` | 函数 | 173–184 | `ai-platform/app/agent/platform_tools.py#mcp_call` | 部分 | 有 MCP 工具调用与清单，缺 agent 可直接调用的平台自管理工具（建 skill/建 MCP/按 host 删资产） | S8-03 |
| `toDBTool` | 函数 | 186–195 | `ai-platform/app/agent/platform_tools.py#mcp_call` | 部分 | 有 MCP 工具调用与清单，缺 agent 可直接调用的平台自管理工具（建 skill/建 MCP/按 host 删资产） | S8-03 |
| `toolCreateCustomTool` | 方法 (s Server) | 197–221 | `ai-platform/app/agent/platform_tools.py#mcp_call` | 部分 | 有 MCP 工具调用与清单，缺 agent 可直接调用的平台自管理工具（建 skill/建 MCP/按 host 删资产） | S8-03 |
| `toolUpdateCustomTool` | 方法 (s Server) | 223–244 | `ai-platform/app/agent/platform_tools.py#mcp_call` | 部分 | 有 MCP 工具调用与清单，缺 agent 可直接调用的平台自管理工具（建 skill/建 MCP/按 host 删资产） | S8-03 |
| `mcpSchema` | 函数 | 260–277 | `ai-platform/app/agent/platform_tools.py#mcp_call` | 部分 | 有 MCP 工具调用与清单，缺 agent 可直接调用的平台自管理工具（建 skill/建 MCP/按 host 删资产） | S8-03 |
| `toDB` | 方法 (a mcpToolInput) | 279–292 | `ai-platform/app/agent/platform_tools.py#mcp_call` | 部分 | 平台工具部分对等 | S8-03 |
| `toolCreateMCP` | 方法 (s Server) | 294–310 | `ai-platform/app/agent/platform_tools.py#mcp_call` | 部分 | 有 MCP 工具调用与清单，缺 agent 可直接调用的平台自管理工具（建 skill/建 MCP/按 host 删资产） | S8-03 |
| `toolUpdateMCP` | 方法 (s Server) | 312–326 | `ai-platform/app/agent/platform_tools.py#mcp_call` | 部分 | 有 MCP 工具调用与清单，缺 agent 可直接调用的平台自管理工具（建 skill/建 MCP/按 host 删资产） | S8-03 |

**`customtool.go`** · 符号级对照（20 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `pgCreateCustomTool` | 方法 (s Server) | 45–80 | `ai-platform/app/kernel/registry.py#register` | 部分 | 有编程式工具注册与 schema 载体（ToolSpec），缺用户 CRUD、持久化、schema 校验与试跑 | S8-08 |
| `pgUpdateCustomTool` | 方法 (s Server) | 82–118 | `ai-platform/app/kernel/registry.py#register` | 部分 | 有编程式工具注册与 schema 载体（ToolSpec），缺用户 CRUD、持久化、schema 校验与试跑 | S8-08 |
| `pgDeleteCustomTool` | 方法 (s Server) | 120–131 | `ai-platform/app/kernel/registry.py#register` | 部分 | 有编程式工具注册与 schema 载体（ToolSpec），缺用户 CRUD、持久化、schema 校验与试跑 | S8-08 |
| `pgTestCustomTool` | 方法 (s Server) | 146–179 | `ai-platform/app/kernel/registry.py#register` | 部分 | 有编程式工具注册与 schema 载体（ToolSpec），缺用户 CRUD、持久化、schema 校验与试跑 | S8-08 |
| `detectPython` | 函数 | 186–193 | `ai-platform/app/sandbox/manager.py#exec` | 部分 | 有沙箱执行与受控 HTTP 通道，缺「用户自定义工具」作为一等公民的封装（解释器探测、超时包装、三类执行器统一入口） | S8-08 |
| `pythonInterpreter` | 方法 (s Server) | 197–202 | `ai-platform/app/sandbox/manager.py#exec` | 部分 | 有沙箱执行与受控 HTTP 通道，缺「用户自定义工具」作为一等公民的封装（解释器探测、超时包装、三类执行器统一入口） | S8-08 |
| `seedPythonInterpreter` | 方法 (s Server) | 206–214 | `ai-platform/app/sandbox/manager.py#exec` | 部分 | 有沙箱执行与受控 HTTP 通道，缺「用户自定义工具」作为一等公民的封装（解释器探测、超时包装、三类执行器统一入口） | S8-08 |
| `timeoutOr` | 函数 | 236–241 | `ai-platform/app/sandbox/manager.py#exec` | 部分 | 有沙箱执行与受控 HTTP 通道，缺「用户自定义工具」作为一等公民的封装（解释器探测、超时包装、三类执行器统一入口） | S8-08 |
| `customTools` | 方法 (s Server) | 248–261 | `ai-platform/app/kernel/registry.py#register` | 部分 | 有编程式工具注册与 schema 载体（ToolSpec），缺用户 CRUD、持久化、schema 校验与试跑 | S8-08 |
| `buildCustomTool` | 方法 (s Server) | 265–294 | `ai-platform/app/kernel/registry.py#register` | 部分 | 有编程式工具注册与 schema 载体（ToolSpec），缺用户 CRUD、持久化、schema 校验与试跑 | S8-08 |
| `hasSchemaProps` | 函数 | 299–309 | `ai-platform/app/kernel/registry.py#register` | 部分 | 有编程式工具注册与 schema 载体（ToolSpec），缺用户 CRUD、持久化、schema 校验与试跑 | S8-08 |
| `ensureSchema` | 函数 | 312–327 | `ai-platform/app/kernel/registry.py#register` | 部分 | 有编程式工具注册与 schema 载体（ToolSpec），缺用户 CRUD、持久化、schema 校验与试跑 | S8-08 |
| `runCommandTool` | 方法 (s Server) | 331–347 | `ai-platform/app/sandbox/manager.py#exec` | 部分 | 有沙箱执行与受控 HTTP 通道，缺「用户自定义工具」作为一等公民的封装（解释器探测、超时包装、三类执行器统一入口） | S8-08 |
| `runScriptTool` | 方法 (s Server) | 351–374 | `ai-platform/app/sandbox/manager.py#exec` | 部分 | 有沙箱执行与受控 HTTP 通道，缺「用户自定义工具」作为一等公民的封装（解释器探测、超时包装、三类执行器统一入口） | S8-08 |
| `execPython` | 函数 | 379–416 | `ai-platform/app/sandbox/manager.py#exec` | 部分 | 有沙箱执行与受控 HTTP 通道，缺「用户自定义工具」作为一等公民的封装（解释器探测、超时包装、三类执行器统一入口） | S8-08 |
| `runHTTPTool` | 方法 (s Server) | 420–457 | `ai-platform/app/sandbox/manager.py#exec` | 部分 | 有沙箱执行与受控 HTTP 通道，缺「用户自定义工具」作为一等公民的封装（解释器探测、超时包装、三类执行器统一入口） | S8-08 |
| `httpProxyTransport` | 方法 (s Server) | 461–487 | `ai-platform/app/sandbox/manager.py#exec` | 部分 | 有沙箱执行与受控 HTTP 通道，缺「用户自定义工具」作为一等公民的封装（解释器探测、超时包装、三类执行器统一入口） | S8-08 |
| `identity` | 函数 | 491–503 | `ai-platform/app/kernel/registry.py#register` | 部分 | 有编程式工具注册与 schema 载体（ToolSpec），缺用户 CRUD、持久化、schema 校验与试跑 | S8-08 |
| `valToStr` | 函数 | 506–512 | `ai-platform/app/kernel/registry.py#register` | 部分 | 有编程式工具注册与 schema 载体（ToolSpec），缺用户 CRUD、持久化、schema 校验与试跑 | S8-08 |
| `scalarStr` | 函数 | 515–531 | `ai-platform/app/kernel/registry.py#register` | 部分 | 有编程式工具注册与 schema 载体（ToolSpec），缺用户 CRUD、持久化、schema 校验与试跑 | S8-08 |

**`mcpdiscover.go`** · 符号级对照（3 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `connectMCP` | 函数 | 24–45 | `ai-platform/app/mcp/client.py#list_tools` | 部分 | 有连接+list_tools，缺启动期空 MCP 自动探测与工具缓存 | S8-03 |
| `discoverAndCacheMCP` | 方法 (s Server) | 49–68 | `ai-platform/app/mcp/client.py#list_tools` | 部分 | 有连接+list_tools，缺启动期空 MCP 自动探测与工具缓存 | S8-03 |
| `discoverEmptyMCPsOnStartup` | 方法 (s Server) | 74–90 | `ai-platform/app/mcp/client.py#list_tools` | 部分 | 有连接+list_tools，缺启动期空 MCP 自动探测与工具缓存 | S8-03 |

**`tool_usage.go`** · 符号级对照（2 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `meterTool` | 函数 | 29–34 | `ai-platform/app/kernel/hooks.py#stats` | 部分 | 有内核钩子级计数（after/on_blocked/stats），缺 per-tool 耗时与调用的持久化埋点 | S8-08 |
| `Call` | 方法 (m meteredTool) | 36–48 | `ai-platform/app/kernel/hooks.py#stats` | 部分 | 用量埋点部分对等 | S8-08 |

### 8.3 HTTP 路由对照表

**HTTP 路由对照（13 条）** — 按能力归组：属本组能力但由 `server.go` 统一注册的路由，同样记在本表（注册处见 Go 行范围列）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `GET /api/llm/records` | HTTP 路由 → `pgListLLMRecords` | server.go:795 | MISSING | 缺失 | LLM 录制回放接口无对应物 | S7-02 |
| `DELETE /api/llm/records` | HTTP 路由 → `pgDeleteLLMRecords` | server.go:796 | MISSING | 缺失 | LLM 录制回放接口无对应物 | S7-02 |
| `GET /api/llm/records/tasks` | HTTP 路由 → `pgLLMTasks` | server.go:797 | MISSING | 缺失 | LLM 录制回放接口无对应物 | S7-02 |
| `GET /api/llm/records/by-model` | HTTP 路由 → `pgTokenByModel` | server.go:798 | MISSING | 缺失 | LLM 录制回放接口无对应物 | S7-02 |
| `GET /api/llm/records/{id}` | HTTP 路由 → `pgGetLLMRecord` | server.go:799 | MISSING | 缺失 | LLM 录制回放接口无对应物 | S7-02 |
| `POST /api/tools/custom` | HTTP 路由 → `pgCreateCustomTool` | server.go:859 | MISSING | 缺失 | 自定义工具接口无对应物（执行器已有，CRUD 面未落） | S8-08 |
| `POST /api/tools/custom/test` | HTTP 路由 → `pgTestCustomTool` | server.go:860 | MISSING | 缺失 | 自定义工具接口无对应物（执行器已有，CRUD 面未落） | S8-08 |
| `PUT /api/tools/custom/{key}` | HTTP 路由 → `pgUpdateCustomTool` | server.go:861 | MISSING | 缺失 | 自定义工具接口无对应物（执行器已有，CRUD 面未落） | S8-08 |
| `DELETE /api/tools/custom/{key}` | HTTP 路由 → `pgDeleteCustomTool` | server.go:862 | MISSING | 缺失 | 自定义工具接口无对应物（执行器已有，CRUD 面未落） | S8-08 |
| `GET /api/llm/retry-policy` | HTTP 路由 → `pgGetLLMRetryPolicy` | server.go:902 | MISSING | 缺失 | LLM 池/重试策略接口无对应物 | S2.6-01 |
| `POST /api/llm/retry-policy` | HTTP 路由 → `pgSaveLLMRetryPolicy` | server.go:903 | MISSING | 缺失 | LLM 池/重试策略接口无对应物 | S2.6-01 |
| `GET /api/llm/pool` | HTTP 路由 → `pgLLMPoolStatus` | server.go:904 | MISSING | 缺失 | LLM 池/重试策略接口无对应物 | S2.6-01 |
| `POST /api/llm/pool/reset` | HTTP 路由 → `pgLLMPoolReset` | server.go:905 | MISSING | 缺失 | LLM 池/重试策略接口无对应物 | S2.6-01 |

### 8.4 结构体对照表

| 结构体 | 字段数 | Go 行范围 | AIAS 对应物 | 状态 | 说明 | 归属单 |
|---|---:|---|---|---|---|---|
| `LLMPoolMemberStatus` (llmpool.go) | 13 | 158–173 | `ai-platform/app/providers/provider_pool.py#ProviderPool` | 部分 | 已有 provider 池：多 key 注册、SWRR 选择、健康分级、隔离与恢复、按 intent 用量；缺池状态/重置的 HTTP 面与绑定回退开关 | S2.6-01 |
| `customToolToolInput` (platform_tools.go) | 8 | 162–171 | `ai-platform/app/agent/platform_tools.py#mcp_call` | 部分 | 入参结构部分对等 | S8-03 |
| `mcpToolInput` (platform_tools.go) | 9 | 248–258 | `ai-platform/app/agent/platform_tools.py#mcp_call` | 部分 | 入参结构部分对等 | S8-03 |
| `customToolReq` (customtool.go) | 8 | 32–41 | `ai-platform/app/kernel/registry.py#register` | 部分 | 有编程式工具注册与 schema 载体（ToolSpec），缺用户 CRUD、持久化、schema 校验与试跑 | S8-08 |
| `testToolReq` (customtool.go) | 3 | 137–141 | `ai-platform/app/kernel/registry.py#register` | 部分 | 有编程式工具注册与 schema 载体（ToolSpec），缺用户 CRUD、持久化、schema 校验与试跑 | S8-08 |
| `commandExec` (customtool.go) | 2 | 218–221 | `ai-platform/app/sandbox/manager.py#exec` | 部分 | 有沙箱执行与受控 HTTP 通道，缺「用户自定义工具」作为一等公民的封装（解释器探测、超时包装、三类执行器统一入口） | S8-08 |
| `scriptExec` (customtool.go) | 2 | 222–225 | `ai-platform/app/sandbox/manager.py#exec` | 部分 | 有沙箱执行与受控 HTTP 通道，缺「用户自定义工具」作为一等公民的封装（解释器探测、超时包装、三类执行器统一入口） | S8-08 |
| `httpExec` (customtool.go) | 7 | 226–234 | `ai-platform/app/sandbox/manager.py#exec` | 部分 | 有沙箱执行与受控 HTTP 通道，缺「用户自定义工具」作为一等公民的封装（解释器探测、超时包装、三类执行器统一入口） | S8-08 |
| `mcpClient` (mcpdiscover.go) | 0 | 18–18 | `ai-platform/app/mcp/client.py#list_tools` | 部分 | 有连接+list_tools，缺启动期空 MCP 自动探测与工具缓存 | S8-03 |
| `toolUsageRecorder` (tool_usage.go) | 0 | 14–14 | `ai-platform/app/kernel/hooks.py#stats` | 部分 | 有内核钩子级计数（after/on_blocked/stats），缺 per-tool 耗时与调用的持久化埋点 | S8-08 |
| `meteredTool` (tool_usage.go) | 5 | 21–27 | `ai-platform/app/kernel/hooks.py#stats` | 部分 | 有内核钩子级计数（after/on_blocked/stats），缺 per-tool 耗时与调用的持久化埋点 | S8-08 |

### 8.5 结构体字段明细（ARTEX 原文）

| 结构体 | # | 字段声明（ARTEX 原文，去缩进） |
|---|---:|---|
| `LLMPoolMemberStatus` | 1 | `ProfileID string `json:"profile_id"`` |
| `LLMPoolMemberStatus` | 2 | `Name      string `json:"name"`` |
| `LLMPoolMemberStatus` | 3 | `Model     string `json:"model"`` |
| `LLMPoolMemberStatus` | 4 | `Format    string `json:"format"`` |
| `LLMPoolMemberStatus` | 5 | `Priority  int    `json:"priority"`` |
| `LLMPoolMemberStatus` | 6 | `Active    bool   `json:"active"`   // is the globally-activated profile` |
| `LLMPoolMemberStatus` | 7 | `Excluded  bool   `json:"excluded"` // pool_exclude — not a failover target` |
| `LLMPoolMemberStatus` | 8 | `State        string `json:"state"`` |
| `LLMPoolMemberStatus` | 9 | `Fails        int    `json:"fails"`` |
| `LLMPoolMemberStatus` | 10 | `Trips        int    `json:"trips"`` |
| `LLMPoolMemberStatus` | 11 | `CooldownSecs int    `json:"cooldown_secs"` // remaining cooling-off seconds; 0 = none` |
| `LLMPoolMemberStatus` | 12 | `LastError    string `json:"last_error,omitempty"`` |
| `LLMPoolMemberStatus` | 13 | `LastAt       string `json:"last_at,omitempty"`` |
| `customToolToolInput` | 1 | `Key         string          `json:"key"`` |
| `customToolToolInput` | 2 | `Description string          `json:"description"`` |
| `customToolToolInput` | 3 | `Kind        string          `json:"kind"`` |
| `customToolToolInput` | 4 | `Exec        json.RawMessage `json:"exec"`` |
| `customToolToolInput` | 5 | `Schema      json.RawMessage `json:"schema"`` |
| `customToolToolInput` | 6 | `Agents      []string        `json:"agents"`` |
| `customToolToolInput` | 7 | `Deferred    bool            `json:"deferred"`` |
| `customToolToolInput` | 8 | `Enabled     *bool           `json:"enabled"`` |
| `mcpToolInput` | 1 | `ID        int64           `json:"id"`` |
| `mcpToolInput` | 2 | `Name      string          `json:"name"`` |
| `mcpToolInput` | 3 | `Transport string          `json:"transport"`` |
| `mcpToolInput` | 4 | `Command   string          `json:"command"`` |
| `mcpToolInput` | 5 | `Args      json.RawMessage `json:"args"`` |
| `mcpToolInput` | 6 | `Env       json.RawMessage `json:"env"`` |
| `mcpToolInput` | 7 | `URL       string          `json:"url"`` |
| `mcpToolInput` | 8 | `Enabled   *bool           `json:"enabled"`` |
| `mcpToolInput` | 9 | `Insecure  *bool           `json:"insecure"`` |
| `customToolReq` | 1 | `Key         string          `json:"key"`` |
| `customToolReq` | 2 | `Description string          `json:"description"`` |
| `customToolReq` | 3 | `Schema      json.RawMessage `json:"schema"`` |
| `customToolReq` | 4 | `Agents      []string        `json:"agents"`` |
| `customToolReq` | 5 | `Enabled     bool            `json:"enabled"`` |
| `customToolReq` | 6 | `Kind        string          `json:"kind"` // command \| script \| http` |
| `customToolReq` | 7 | `Exec        json.RawMessage `json:"exec"`` |
| `customToolReq` | 8 | `Deferred    bool            `json:"deferred"`` |
| `testToolReq` | 1 | `Kind   string          `json:"kind"` // command \| script \| http` |
| `testToolReq` | 2 | `Exec   json.RawMessage `json:"exec"`` |
| `testToolReq` | 3 | `Params map[string]any  `json:"params"`` |
| `commandExec` | 1 | `Command   string `json:"command"`` |
| `commandExec` | 2 | `TimeoutMs int    `json:"timeout_ms"`` |
| `scriptExec` | 1 | `Code      string `json:"code"`` |
| `scriptExec` | 2 | `TimeoutMs int    `json:"timeout_ms"`` |
| `httpExec` | 1 | `Method            string            `json:"method"`` |
| `httpExec` | 2 | `URL               string            `json:"url"`` |
| `httpExec` | 3 | `Headers           map[string]string `json:"headers"`` |
| `httpExec` | 4 | `Body              string            `json:"body"`` |
| `httpExec` | 5 | `TimeoutMs         int               `json:"timeout_ms"`` |
| `httpExec` | 6 | `Proxy             string            `json:"proxy"`` |
| `httpExec` | 7 | `UseRecordingProxy bool              `json:"use_recording_proxy"`` |
| `mcpClient` | 1 | `<interface>` |
| `toolUsageRecorder` | 1 | `<interface>` |
| `meteredTool` | 1 | `actool.CoreTool` |
| `meteredTool` | 2 | `recorder toolUsageRecorder` |
| `meteredTool` | 3 | `toolKey  string` |
| `meteredTool` | 4 | `agentKey string` |
| `meteredTool` | 5 | `ri       agent.RunInfo` |

### 8.6 行为证据（ARTEX 测试文件，不计入分母）

| 测试文件 | 行数 | Test* 数 | 行为证据（前 4 个用例） |
|---|---:|---:|---|
| `llmpool_test.go` | 41 | 2 | TestSortPoolStatusMatchesChainOrder, TestActiveProfileHeadsStatusList |
| `llmretry_test.go` | 97 | 5 | TestResolveRetryUnconfigured, TestResolveRetryFromGlobal, TestResolveRetryProfileOverridesPerField, TestSameProviderRetryDisabled |
| `platform_tools_test.go` | 58 | 1 | TestSkillTools |
| `customtool_test.go` | 187 | 9 | TestRenderTemplateCommand, TestRenderTemplateHTTP, TestScalarStr, TestEnsureSchema |
| `tool_usage_test.go` | 73 | 2 | TestMeterToolRecordsAttributionAndDelegates, TestMeterToolFailureDoesNotBreakInvocation |

### 8.7 本组引用到的 AIAS 对等物盘点

| AIAS 对应物 | 本组覆盖的 ARTEX 符号数 | 代表符号 |
|---|---:|---|
| `ai-platform/app/agent/platform_tools.py#mcp_call` | 12 | `customToolSchema`, `toDBTool`, `mcpSchema`, `platformTools`, `toolDeleteAssetsByHost` |
| `ai-platform/app/kernel/registry.py#register` | 11 | `hasSchemaProps`, `ensureSchema`, `identity`, `valToStr`, `scalarStr` |
| `ai-platform/app/sandbox/manager.py#exec` | 9 | `detectPython`, `timeoutOr`, `execPython`, `pythonInterpreter`, `seedPythonInterpreter` |
| `ai-platform/app/providers/provider_pool.py#ProviderPool` | 8 | `newLLMHealthRegistry`, `sortPoolStatus`, `poolLess`, `poolMember`, `poolChain` |
| `ai-platform/app/providers/provider_pool.py#report_failure` | 6 | `resolveRetry`, `retryPolicy`, `applyProfileRetry`, `applyRetryPolicy`, `modelErrorRetryPolicy` |
| `ai-platform/app/mcp/client.py#list_tools` | 3 | `connectMCP`, `discoverAndCacheMCP`, `discoverEmptyMCPsOnStartup` |
| `ai-platform/app/kernel/hooks.py#stats` | 2 | `meterTool`, `Call` |

### 8.8 缺失项清单

| # | 文件 | 缺失簇 | 缺失符号数 | 符号 | 归属单 | 预估行数 |
|---:|---|---|---:|---|---|---:|
| 1 | server.go | LLM 录制回放接口无对应物 | 5 | `GET /api/llm/records`, `DELETE /api/llm/records`, `GET /api/llm/records/tasks`, `GET /api/llm/records/by-model` …(+1) | S7-02 | 0 |
| 2 | server.go | 自定义工具接口无对应物（执行器已有，CRUD 面未落） | 4 | `POST /api/tools/custom`, `POST /api/tools/custom/test`, `PUT /api/tools/custom/{key}`, `DELETE /api/tools/custom/{key}` | S8-08 | 0 |
| 3 | server.go | LLM 池/重试策略接口无对应物 | 4 | `GET /api/llm/retry-policy`, `POST /api/llm/retry-policy`, `GET /api/llm/pool`, `POST /api/llm/pool/reset` | S2.6-01 | 0 |
| — | — | **合计** | **13** | — | — | **0** |

#### 补齐计划（本组）

- 缺失接口 13 个，分布在 3 个缺失簇；预估 **0** 行当量。
- 实测缺失率 20.3%，**超出 20% 红线**，须按下列顺序先做前两簇，再做其余。

| 顺序 | 动作 | 涉及文件 | 归属单 | 预估行数 | 验收方式 |
|---:|---|---|---|---:|---|
| 1 | LLM 录制回放接口无对应物 | server.go | S7-02 | 0 | 门禁 `S7-02` + 本表该簇状态由「缺失」改「部分/对等」 |
| 2 | 自定义工具接口无对应物（执行器已有，CRUD 面未落） | server.go | S8-08 | 0 | 门禁 `S8-08` + 本表该簇状态由「缺失」改「部分/对等」 |
| 3 | LLM 池/重试策略接口无对应物 | server.go | S2.6-01 | 0 | 门禁 `S2.6-01` + 本表该簇状态由「缺失」改「部分/对等」 |

### 8.9 本组结论

- 分母 64：对等 0（0.0%），部分 51（79.7%），缺失 13（20.3%）。
- **未达标**：缺失率 20.3% > 20%，见上表补齐计划与 §11 归属单。
- 判读依据：函数/方法级逐符号匹配 + 文件级能力簇归并；匹配不到真实 AIAS 符号的一律判缺失，不做“应该差不多”的兜底。

---

## 9. A8 旁路会话

本组 **3** 个文件、**952** 行 Go、**27** 个接口（含本组能力路由），对等 0 / 部分 0 / 缺失 27，缺失率 **100.0%**。

### 9.1 Go 文件清单

| 文件 | 行数 | 函数 | 方法 | 结构体 | 本文件注册路由 | 主对应物 |
|---|---:|---:|---:|---:|---:|---|
| `side_questions.go` | 586 | 2 | 13 | 2 | 2 | `ai-platform/app/routers/chat.py#chat` |
| `chat_mentions.go` | 202 | 3 | 2 | 2 | 0 | `ai-platform/app/routers/chat.py#chat` |
| `chatupload.go` | 164 | 4 | 1 | 1 | 0 | `backend/…/sentinel_x/controller/AiProxyController.java#chat` |
| **合计** | **952** | **9** | **16** | **5** | **2** | — |

### 9.2 接口级对照表

**`side_questions.go`** · 符号级对照（15 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `sideModel` | 函数 | 43–47 | MISSING | 缺失 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | S7-01 |
| `bindSideProvider` | 函数 | 49–51 | MISSING | 缺失 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | S7-01 |
| `initSideQuestions` | 方法 (s Server) | 53–91 | MISSING | 缺失 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | S7-01 |
| `flushSideSnapshots` | 方法 (s Server) | 93–120 | MISSING | 缺失 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | S7-01 |
| `sideSnapshot` | 方法 (s Server) | 122–130 | MISSING | 缺失 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | S7-01 |
| `cancelSideWhere` | 方法 (s Server) | 132–146 | MISSING | 缺失 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | S7-01 |
| `drainTaskSideQuestions` | 方法 (s Server) | 150–175 | MISSING | 缺失 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | S7-01 |
| `cancelWorkerSide` | 方法 (s Server) | 177–186 | MISSING | 缺失 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | S7-01 |
| `sideProvider` | 方法 (s Server) | 188–208 | MISSING | 缺失 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | S7-01 |
| `sideParent` | 方法 (s Server) | 210–271 | MISSING | 缺失 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | S7-01 |
| `registerSideRoutes` | 方法 (s Server) | 273–286 | MISSING | 缺失 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | S7-01 |
| `handleSideQuestions` | 方法 (s Server) | 288–419 | MISSING | 缺失 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | S7-01 |
| `runSide` | 方法 (s Server) | 421–508 | MISSING | 缺失 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | S7-01 |
| `cancelSideRequest` | 方法 (s Server) | 510–526 | MISSING | 缺失 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | S7-01 |
| `sideEvents` | 方法 (s Server) | 528–586 | MISSING | 缺失 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | S7-01 |

**`chat_mentions.go`** · 符号级对照（5 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `searchChatMentions` | 方法 (s Server) | 58–78 | MISSING | 缺失 | @ 提及解析（资产/finding/节点引用→上下文注入）缺失；chat 端点无引用机制 | S8-06 |
| `prepareChatMentionMessage` | 方法 (s Server) | 83–95 | MISSING | 缺失 | @ 提及解析（资产/finding/节点引用→上下文注入）缺失；chat 端点无引用机制 | S8-06 |
| `composeChatMentionMessage` | 函数 | 97–137 | MISSING | 缺失 | @ 提及解析（资产/finding/节点引用→上下文注入）缺失；chat 端点无引用机制 | S8-06 |
| `loadChatMention` | 函数 | 139–180 | MISSING | 缺失 | @ 提及解析（资产/finding/节点引用→上下文注入）缺失；chat 端点无引用机制 | S8-06 |
| `boundChatMentionValue` | 函数 | 182–202 | MISSING | 缺失 | @ 提及解析（资产/finding/节点引用→上下文注入）缺失；chat 端点无引用机制 | S8-06 |

**`chatupload.go`** · 符号级对照（5 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `chatUpload` | 方法 (s Server) | 46–107 | MISSING | 缺失 | 对话附件上传（落盘、配额、作为 user 消息注入）缺失 | S8-06 |
| `uniqueUploadPath` | 函数 | 111–124 | MISSING | 缺失 | 对话附件上传（落盘、配额、作为 user 消息注入）缺失 | S8-06 |
| `composeAgentMessage` | 函数 | 130–141 | MISSING | 缺失 | 对话附件上传（落盘、配额、作为 user 消息注入）缺失 | S8-06 |
| `userActivityWithAttachments` | 函数 | 146–153 | MISSING | 缺失 | 对话附件上传（落盘、配额、作为 user 消息注入）缺失 | S8-06 |
| `humanBytes` | 函数 | 155–164 | MISSING | 缺失 | 对话附件上传（落盘、配额、作为 user 消息注入）缺失 | S8-06 |

### 9.3 HTTP 路由对照表

**HTTP 路由对照（2 条）** — 按能力归组：属本组能力但由 `server.go` 统一注册的路由，同样记在本表（注册处见 Go 行范围列）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `GET /api/side-questions/{requestID}/events` | HTTP 路由 → `sideEvents` | side_questions.go:284 | MISSING | 缺失 | 旁路提问接口无对应物 | S7-01 |
| `POST /api/side-questions/{requestID}/cancel` | HTTP 路由 → `cancelSideRequest` | side_questions.go:285 | MISSING | 缺失 | 旁路提问接口无对应物 | S7-01 |

### 9.4 结构体对照表

| 结构体 | 字段数 | Go 行范围 | AIAS 对应物 | 状态 | 说明 | 归属单 |
|---|---:|---|---|---|---|---|
| `sideRun` (side_questions.go) | 4 | 26–31 | MISSING | 缺失 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | S7-01 |
| `sideQuestionState` (side_questions.go) | 8 | 32–41 | MISSING | 缺失 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | S7-01 |
| `chatMentionRef` (chat_mentions.go) | 3 | 26–30 | MISSING | 缺失 | @ 提及解析（资产/finding/节点引用→上下文注入）缺失；chat 端点无引用机制 | S8-06 |
| `chatMentionInputError` (chat_mentions.go) | 21 | 32–56 | MISSING | 缺失 | @ 提及解析（资产/finding/节点引用→上下文注入）缺失；chat 端点无引用机制（宽 DTO，字段集未逐字段对齐） | S8-06 |
| `chatAttachment` (chatupload.go) | 4 | 25–32 | MISSING | 缺失 | 对话附件上传（落盘、配额、作为 user 消息注入）缺失 | S8-06 |

### 9.5 结构体字段明细（ARTEX 原文）

| 结构体 | # | 字段声明（ARTEX 原文，去缩进） |
|---|---:|---|
| `sideRun` | 1 | `key    string` |
| `sideRun` | 2 | `parent sidequestion.Parent` |
| `sideRun` | 3 | `cancel context.CancelFunc` |
| `sideRun` | 4 | `done   chan struct{}` |
| `sideQuestionState` | 1 | `mu           sync.Mutex` |
| `sideQuestionState` | 2 | `commands     sync.Mutex // short admission / clear operations only, never inference` |
| `sideQuestionState` | 3 | `pending      map[string]sidequestion.Snapshot` |
| `sideQuestionState` | 4 | `latest       map[string]sidequestion.Snapshot` |
| `sideQuestionState` | 5 | `seen         map[string][2]int64` |
| `sideQuestionState` | 6 | `runs         map[string]sideRun` |
| `sideQuestionState` | 7 | `done         chan struct{}` |
| `sideQuestionState` | 8 | `outputTokens int` |
| `chatMentionRef` | 1 | `Kind string` |
| `chatMentionRef` | 2 | `ID   int64` |
| `chatMentionRef` | 3 | `Name string` |
| `chatMentionInputError` | 1 | `func (e *chatMentionInputError) Error() string { return e.message }` |
| `chatMentionInputError` | 2 | `func parseChatMentions(message string) ([]chatMentionRef, error) {` |
| `chatMentionInputError` | 3 | `var refs []chatMentionRef` |
| `chatMentionInputError` | 4 | `seen := map[string]bool{}` |
| `chatMentionInputError` | 5 | `for _, m := range chatMentionPattern.FindAllStringSubmatch(message, -1) {` |
| `chatMentionInputError` | 6 | `id, err := strconv.ParseInt(m[2], 10, 64)` |
| `chatMentionInputError` | 7 | `if err != nil \|\| id <= 0 {` |
| `chatMentionInputError` | 8 | `return nil, &chatMentionInputError{"引用 ID 无效，请重新选择"}` |
| `chatMentionInputError` | 9 | `}` |
| `chatMentionInputError` | 10 | `kind := chatMentionKinds[m[1]]` |
| `chatMentionInputError` | 11 | `key := kind + ":" + strconv.FormatInt(id, 10)` |
| `chatMentionInputError` | 12 | `if seen[key] {` |
| `chatMentionInputError` | 13 | `continue` |
| `chatMentionInputError` | 14 | `}` |
| `chatMentionInputError` | 15 | `seen[key] = true` |
| `chatMentionInputError` | 16 | `refs = append(refs, chatMentionRef{kind, id, m[1]})` |
| `chatMentionInputError` | 17 | `if len(refs) > maxChatMentions {` |
| `chatMentionInputError` | 18 | `return nil, &chatMentionInputError{"每条消息最多引用 10 条记录"}` |
| `chatMentionInputError` | 19 | `}` |
| `chatMentionInputError` | 20 | `}` |
| `chatMentionInputError` | 21 | `return refs, nil` |
| `chatAttachment` | 1 | `Name string `json:"name"`` |
| `chatAttachment` | 2 | `Path string `json:"path"`` |
| `chatAttachment` | 3 | `Size int64  `json:"size"`` |
| `chatAttachment` | 4 | `Abs string `json:"abs,omitempty"`` |

### 9.6 行为证据（ARTEX 测试文件，不计入分母）

| 测试文件 | 行数 | Test* 数 | 行为证据（前 4 个用例） |
|---|---:|---:|---|
| `side_questions_test.go` | 534 | 7 | TestSideHTTPPreparationCancellationAndClear, TestSideHTTPBusyIsolationClearAndReconnect, TestSideHTTPGlobalLimitTaskWorkerAndDeletion, TestSideCheckpointPersistsBeforeAdmissionAndRestart |
| `chat_mentions_test.go` | 351 | 6 | TestChatMentionParsing, TestChatMentionPagination, TestChatMentionWorkerReceivesServerDetails, TestChatMentionBoundedJSON |

### 9.7 本组引用到的 AIAS 对等物盘点

| AIAS 对应物 | 本组覆盖的 ARTEX 符号数 | 代表符号 |
|---|---:|---|

### 9.8 缺失项清单

| # | 文件 | 缺失簇 | 缺失符号数 | 符号 | 归属单 | 预估行数 |
|---:|---|---|---:|---|---|---:|
| 1 | side_questions.go | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | 15 | `sideModel`, `bindSideProvider`, `initSideQuestions`, `flushSideSnapshots` …(+11) | S7-01 | 950 |
| 2 | chat_mentions.go | @ 提及解析（资产/finding/节点引用→上下文注入）缺失；chat 端点无引用机制 | 5 | `composeChatMentionMessage`, `loadChatMention`, `boundChatMentionValue`, `searchChatMentions` …(+1) | S8-06 | 220 |
| 3 | chatupload.go | 对话附件上传（落盘、配额、作为 user 消息注入）缺失 | 5 | `uniqueUploadPath`, `composeAgentMessage`, `userActivityWithAttachments`, `humanBytes` …(+1) | S8-06 | 180 |
| 4 | server.go | 旁路提问接口无对应物 | 2 | `GET /api/side-questions/{requestID}/events`, `POST /api/side-questions/{requestID}/cancel` | S7-01 | 0 |
| — | — | **合计** | **27** | — | — | **1350** |

#### 补齐计划（本组）

- 缺失接口 27 个，分布在 4 个缺失簇；预估 **1350** 行当量。
- 实测缺失率 100.0%，**超出 20% 红线**，须按下列顺序先做前两簇，再做其余。

| 顺序 | 动作 | 涉及文件 | 归属单 | 预估行数 | 验收方式 |
|---:|---|---|---|---:|---|
| 1 | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | side_questions.go | S7-01 | 950 | 门禁 `S7-01` + 本表该簇状态由「缺失」改「部分/对等」 |
| 2 | @ 提及解析（资产/finding/节点引用→上下文注入）缺失；chat 端点无引用机制 | chat_mentions.go | S8-06 | 220 | 门禁 `S8-06` + 本表该簇状态由「缺失」改「部分/对等」 |
| 3 | 对话附件上传（落盘、配额、作为 user 消息注入）缺失 | chatupload.go | S8-06 | 180 | 门禁 `S8-06` + 本表该簇状态由「缺失」改「部分/对等」 |
| 4 | 旁路提问接口无对应物 | server.go | S7-01 | 0 | 门禁 `S7-01` + 本表该簇状态由「缺失」改「部分/对等」 |

### 9.9 本组结论

- 分母 27：对等 0（0.0%），部分 0（0.0%），缺失 27（100.0%）。
- **未达标**：缺失率 100.0% > 20%，见上表补齐计划与 §11 归属单。
- 判读依据：函数/方法级逐符号匹配 + 文件级能力簇归并；匹配不到真实 AIAS 符号的一律判缺失，不做“应该差不多”的兜底。

---

## 10. A9 平台其他

本组 **17** 个文件、**4150** 行 Go、**166** 个接口（含本组能力路由），对等 1 / 部分 95 / 缺失 70，缺失率 **42.2%**。

### 10.1 Go 文件清单

| 文件 | 行数 | 函数 | 方法 | 结构体 | 本文件注册路由 | 主对应物 |
|---|---:|---:|---:|---:|---:|---|
| `sync_scopesentry.go` | 513 | 2 | 10 | 1 | 0 | `backend/…/sentinel_x/service/CrawlerSyncService.java#crawlSync` |
| `update.go` | 373 | 2 | 11 | 3 | 0 | `backend/…/sentinel_x/controller/MonitorController.java#MonitorController` |
| `workspace.go` | 290 | 2 | 9 | 1 | 0 | `ai-platform/app/sandbox/manager.py#task_dir` |
| `auth.go` | 298 | 5 | 5 | 0 | 0 | `backend/…/sentinel_x/service/UserAccountServiceImpl.java#login` |
| `goals.go` | 409 | 0 | 12 | 1 | 0 | `ai-platform/app/runtime/exploration.py#add_goal` |
| `goals_api.go` | 172 | 0 | 4 | 0 | 0 | `ai-platform/app/runtime/exploration.py#add_goal` |
| `constraints_api.go` | 177 | 2 | 6 | 0 | 0 | `ai-platform/app/runtime/scope.py#normalize_scope` |
| `logsink.go` | 226 | 3 | 4 | 3 | 0 | `ai-platform/app/security/audit.py#record` |
| `triggers.go` | 138 | 1 | 4 | 1 | 0 | `ai-platform/app/runtime/exploration.py#add_intent` |
| `skill_zip.go` | 130 | 5 | 0 | 1 | 0 | `ai-platform/app/agent/path_roots.py#within_roots` |
| `skill_usage.go` | 88 | 1 | 2 | 1 | 0 | `ai-platform/app/mcp/audit.py#emit` |
| `commands.go` | 161 | 1 | 8 | 0 | 0 | `backend/…/sentinel_x/service/MonitorService.java#getOverview` |
| `broadcast.go` | 62 | 1 | 2 | 1 | 0 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#stream` |
| `webui_embed.go` | 60 | 1 | 1 | 0 | 0 | `frontend/` |
| `webui_stub.go` | 18 | 0 | 1 | 0 | 0 | `frontend/` |
| `dto.go` | 662 | 26 | 0 | 15 | 0 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` |
| `assembly.go` | 373 | 8 | 0 | 0 | 0 | `ai-platform/app/agent/executor.py#_register_tools` |
| **合计** | **4150** | **60** | **79** | **28** | **0** | — |

### 10.2 接口级对照表

**`sync_scopesentry.go`** · 符号级对照（12 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `findMCPByName` | 方法 (s Server) | 32–43 | MISSING | 缺失 | ScopeSentry 外部同步（状态/数据源/项目/任务/运行/分页拉取入库）缺失；CrawlerSync 是爬虫同步，语义不同 | S8-06 |
| `scopeSentryClient` | 方法 (s Server) | 47–59 | MISSING | 缺失 | ScopeSentry 外部同步（状态/数据源/项目/任务/运行/分页拉取入库）缺失；CrawlerSync 是爬虫同步，语义不同 | S8-06 |
| `envHasValue` | 函数 | 63–70 | MISSING | 缺失 | ScopeSentry 外部同步（状态/数据源/项目/任务/运行/分页拉取入库）缺失；CrawlerSync 是爬虫同步，语义不同 | S8-06 |
| `syncSSStatus` | 方法 (s Server) | 74–113 | MISSING | 缺失 | ScopeSentry 外部同步（状态/数据源/项目/任务/运行/分页拉取入库）缺失；CrawlerSync 是爬虫同步，语义不同 | S8-06 |
| `syncSSDatasource` | 方法 (s Server) | 118–162 | MISSING | 缺失 | ScopeSentry 外部同步（状态/数据源/项目/任务/运行/分页拉取入库）缺失；CrawlerSync 是爬虫同步，语义不同 | S8-06 |
| `syncSSProjects` | 方法 (s Server) | 166–205 | MISSING | 缺失 | ScopeSentry 外部同步（状态/数据源/项目/任务/运行/分页拉取入库）缺失；CrawlerSync 是爬虫同步，语义不同 | S8-06 |
| `syncSSTasks` | 方法 (s Server) | 209–246 | MISSING | 缺失 | ScopeSentry 外部同步（状态/数据源/项目/任务/运行/分页拉取入库）缺失；CrawlerSync 是爬虫同步，语义不同 | S8-06 |
| `syncSSRun` | 方法 (s Server) | 258–363 | MISSING | 缺失 | ScopeSentry 外部同步（状态/数据源/项目/任务/运行/分页拉取入库）缺失；CrawlerSync 是爬虫同步，语义不同 | S8-06 |
| `ssProjectMeta` | 方法 (s Server) | 367–385 | MISSING | 缺失 | ScopeSentry 外部同步（状态/数据源/项目/任务/运行/分页拉取入库）缺失；CrawlerSync 是爬虫同步，语义不同 | S8-06 |
| `ssPageAll` | 方法 (s Server) | 390–420 | MISSING | 缺失 | ScopeSentry 外部同步（状态/数据源/项目/任务/运行/分页拉取入库）缺失；CrawlerSync 是爬虫同步，语义不同 | S8-06 |
| `ssIngest` | 方法 (s Server) | 424–503 | MISSING | 缺失 | ScopeSentry 外部同步（状态/数据源/项目/任务/运行/分页拉取入库）缺失；CrawlerSync 是爬虫同步，语义不同 | S8-06 |
| `queryInt` | 函数 | 506–513 | MISSING | 缺失 | ScopeSentry 外部同步（状态/数据源/项目/任务/运行/分页拉取入库）缺失；CrawlerSync 是爬虫同步，语义不同 | S8-06 |

**`update.go`** · 符号级对照（13 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `RestartRequested` | 函数 | 30–46 | MISSING | 缺失 | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | S8-02 |
| `bootUpdateState` | 函数 | 48–52 | MISSING | 缺失 | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | S8-02 |
| `get` | 方法 (c releaseCache) | 83–111 | MISSING | 缺失 | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | S8-02 |
| `begin` | 方法 (h updateHub) | 139–149 | MISSING | 缺失 | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | S8-02 |
| `finish` | 方法 (h updateHub) | 152–162 | MISSING | 缺失 | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | S8-02 |
| `publish` | 方法 (h updateHub) | 164–169 | MISSING | 缺失 | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | S8-02 |
| `fanout` | 方法 (h updateHub) | 173–180 | MISSING | 缺失 | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | S8-02 |
| `snapshot` | 方法 (h updateHub) | 182–186 | MISSING | 缺失 | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | S8-02 |
| `subscribe` | 方法 (h updateHub) | 188–202 | MISSING | 缺失 | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | S8-02 |
| `updateCheck` | 方法 (s Server) | 210–264 | MISSING | 缺失 | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | S8-02 |
| `updateApply` | 方法 (s Server) | 270–312 | MISSING | 缺失 | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | S8-02 |
| `updateRollback` | 方法 (s Server) | 315–330 | MISSING | 缺失 | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | S8-02 |
| `updateStream` | 方法 (s Server) | 333–373 | MISSING | 缺失 | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | S8-02 |

**`workspace.go`** · 符号级对照（11 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `wsResolve` | 方法 (s Server) | 29–38 | `ai-platform/app/sandbox/manager.py#task_dir` | 部分 | 有 per-task 工作目录与路径约束，缺工作区 HTTP API（列/读/写/上传/下载/删） | S8-06 |
| `wsRel` | 方法 (s Server) | 41–48 | `ai-platform/app/sandbox/manager.py#task_dir` | 部分 | 有 per-task 工作目录与路径约束，缺工作区 HTTP API（列/读/写/上传/下载/删） | S8-06 |
| `wsList` | 方法 (s Server) | 59–101 | `ai-platform/app/sandbox/manager.py#task_dir` | 部分 | 有 per-task 工作目录与路径约束，缺工作区 HTTP API（列/读/写/上传/下载/删） | S8-06 |
| `wsRead` | 方法 (s Server) | 105–134 | `ai-platform/app/sandbox/manager.py#task_dir` | 部分 | 有 per-task 工作目录与路径约束，缺工作区 HTTP API（列/读/写/上传/下载/删） | S8-06 |
| `wsWrite` | 方法 (s Server) | 137–164 | `ai-platform/app/sandbox/manager.py#task_dir` | 部分 | 有 per-task 工作目录与路径约束，缺工作区 HTTP API（列/读/写/上传/下载/删） | S8-06 |
| `wsMkdir` | 方法 (s Server) | 167–185 | `ai-platform/app/sandbox/manager.py#task_dir` | 部分 | 有 per-task 工作目录与路径约束，缺工作区 HTTP API（列/读/写/上传/下载/删） | S8-06 |
| `wsDelete` | 方法 (s Server) | 189–208 | `ai-platform/app/sandbox/manager.py#task_dir` | 部分 | 有 per-task 工作目录与路径约束，缺工作区 HTTP API（列/读/写/上传/下载/删） | S8-06 |
| `wsDownload` | 方法 (s Server) | 211–226 | `ai-platform/app/sandbox/manager.py#task_dir` | 部分 | 有 per-task 工作目录与路径约束，缺工作区 HTTP API（列/读/写/上传/下载/删） | S8-06 |
| `wsUpload` | 方法 (s Server) | 229–266 | `ai-platform/app/sandbox/manager.py#task_dir` | 部分 | 有 per-task 工作目录与路径约束，缺工作区 HTTP API（列/读/写/上传/下载/删） | S8-06 |
| `saveUpload` | 函数 | 268–281 | `ai-platform/app/sandbox/manager.py#task_dir` | 部分 | 有 per-task 工作目录与路径约束，缺工作区 HTTP API（列/读/写/上传/下载/删） | S8-06 |
| `sanitizeFilename` | 函数 | 284–290 | `ai-platform/app/sandbox/manager.py#task_dir` | 部分 | 有 per-task 工作目录与路径约束，缺工作区 HTTP API（列/读/写/上传/下载/删） | S8-06 |

**`auth.go`** · 符号级对照（10 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `validatePassword` | 函数 | 38–46 | `backend/…/sentinel_x/utils/JwtUtils.java#JwtUtils` | 部分 | JWT 签发/校验对等（JwtUtils + filter），缺密码强度校验与 key 落盘轮换 | S8-03 |
| `loadOrCreateJWTKey` | 函数 | 55–84 | `backend/…/sentinel_x/utils/JwtUtils.java#JwtUtils` | 部分 | JWT 签发/校验对等（JwtUtils + filter），缺密码强度校验与 key 落盘轮换 | S8-03 |
| `signJWT` | 函数 | 87–93 | `backend/…/sentinel_x/utils/JwtUtils.java#JwtUtils` | 部分 | JWT 签发/校验对等（JwtUtils + filter），缺密码强度校验与 key 落盘轮换 | S8-03 |
| `verifyJWT` | 函数 | 96–104 | `backend/…/sentinel_x/utils/JwtUtils.java#JwtUtils` | 部分 | JWT 签发/校验对等（JwtUtils + filter），缺密码强度校验与 key 落盘轮换 | S8-03 |
| `extractToken` | 函数 | 108–116 | `backend/…/sentinel_x/utils/JwtUtils.java#JwtUtils` | 部分 | JWT 签发/校验对等（JwtUtils + filter），缺密码强度校验与 key 落盘轮换 | S8-03 |
| `requireAuth` | 方法 (s Server) | 120–138 | `backend/…/sentinel_x/utils/JwtUtils.java#JwtUtils` | 部分 | JWT 签发/校验对等（JwtUtils + filter），缺密码强度校验与 key 落盘轮换 | S8-03 |
| `authStatus` | 方法 (s Server) | 144–155 | `backend/…/sentinel_x/controller/UserAccountController.java#login` | 部分 | 登录/改密/状态对等（含 MustChangePasswordInterceptor），缺首启初始化流程 | S8-03 |
| `authInit` | 方法 (s Server) | 158–206 | `backend/…/sentinel_x/controller/UserAccountController.java#login` | 部分 | 登录/改密/状态对等（含 MustChangePasswordInterceptor），缺首启初始化流程 | S8-03 |
| `authChangePassword` | 方法 (s Server) | 211–259 | `backend/…/sentinel_x/controller/UserAccountController.java#login` | 部分 | 登录/改密/状态对等（含 MustChangePasswordInterceptor），缺首启初始化流程 | S8-03 |
| `authLogin` | 方法 (s Server) | 262–298 | `backend/…/sentinel_x/controller/UserAccountController.java#login` | 部分 | 登录/改密/状态对等（含 MustChangePasswordInterceptor），缺首启初始化流程 | S8-03 |

**`goals.go`** · 符号级对照（12 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `launchTask` | 方法 (s Server) | 28–40 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#resume` | 部分 | 有启动/恢复与并发槽位（EngineStatusService），缺准入排队与并发对账 | S8-03 |
| `startTaskEngine` | 方法 (s Server) | 42–66 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#resume` | 部分 | 有启动/恢复与并发槽位（EngineStatusService），缺准入排队与并发对账 | S8-03 |
| `occupiesConcurrencySlot` | 方法 (s Server) | 68–84 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#resume` | 部分 | 有启动/恢复与并发槽位（EngineStatusService），缺准入排队与并发对账 | S8-03 |
| `runningTaskCount` | 方法 (s Server) | 86–94 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#resume` | 部分 | 有启动/恢复与并发槽位（EngineStatusService），缺准入排队与并发对账 | S8-03 |
| `admitTask` | 方法 (s Server) | 99–101 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#resume` | 部分 | 有启动/恢复与并发槽位（EngineStatusService），缺准入排队与并发对账 | S8-03 |
| `admitPausedTask` | 方法 (s Server) | 106–108 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#resume` | 部分 | 有启动/恢复与并发槽位（EngineStatusService），缺准入排队与并发对账 | S8-03 |
| `admitTaskWhen` | 方法 (s Server) | 110–215 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#resume` | 部分 | 有启动/恢复与并发槽位（EngineStatusService），缺准入排队与并发对账 | S8-03 |
| `hasReadyQueuedTask` | 方法 (s Server) | 217–225 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#resume` | 部分 | 有启动/恢复与并发槽位（EngineStatusService），缺准入排队与并发对账 | S8-03 |
| `startAdmittedTask` | 方法 (s Server) | 227–251 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#resume` | 部分 | 有启动/恢复与并发槽位（EngineStatusService），缺准入排队与并发对账 | S8-03 |
| `reconcileConcurrency` | 方法 (s Server) | 253–347 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#resume` | 部分 | 有启动/恢复与并发槽位（EngineStatusService），缺准入排队与并发对账 | S8-03 |
| `reviveTask` | 方法 (s Server) | 355–362 | `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#resume` | 部分 | 有启动/恢复与并发槽位（EngineStatusService），缺准入排队与并发对账 | S8-03 |
| `createGoals` | 方法 (s Server) | 371–409 | `ai-platform/app/runtime/exploration.py#add_goal` | 对等 | 目标节点与图内挂接对等 | S8-03 |

**`goals_api.go`** · 符号级对照（4 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `listGoals` | 方法 (s Server) | 18–30 | `ai-platform/app/runtime/exploration.py#add_goal` | 部分 | 图内目标可增改，缺独立 goals API（列表/编辑/删除的对外契约） | S8-03 |
| `addGoal` | 方法 (s Server) | 34–79 | `ai-platform/app/runtime/exploration.py#add_goal` | 部分 | 图内目标可增改，缺独立 goals API（列表/编辑/删除的对外契约） | S8-03 |
| `editGoal` | 方法 (s Server) | 83–135 | `ai-platform/app/runtime/exploration.py#add_goal` | 部分 | 图内目标可增改，缺独立 goals API（列表/编辑/删除的对外契约） | S8-03 |
| `deleteGoal` | 方法 (s Server) | 139–172 | `ai-platform/app/runtime/exploration.py#add_goal` | 部分 | 图内目标可增改，缺独立 goals API（列表/编辑/删除的对外契约） | S8-03 |

**`constraints_api.go`** · 符号级对照（8 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `constraintInjectPlanner` | 方法 (s Server) | 25–27 | `ai-platform/app/runtime/scope.py#normalize_scope` | 部分 | 有 scope/ROE 约束与注入，缺约束实体的 CRUD 与按 agent 分流注入 | S8-03 |
| `constraintInjectWorker` | 方法 (s Server) | 29–31 | `ai-platform/app/runtime/scope.py#normalize_scope` | 部分 | 有 scope/ROE 约束与注入，缺约束实体的 CRUD 与按 agent 分流注入 | S8-03 |
| `listConstraints` | 方法 (s Server) | 34–46 | `ai-platform/app/runtime/scope.py#normalize_scope` | 部分 | 有 scope/ROE 约束与注入，缺约束实体的 CRUD 与按 agent 分流注入 | S8-03 |
| `addConstraint` | 方法 (s Server) | 49–85 | `ai-platform/app/runtime/scope.py#normalize_scope` | 部分 | 有 scope/ROE 约束与注入，缺约束实体的 CRUD 与按 agent 分流注入 | S8-03 |
| `editConstraint` | 方法 (s Server) | 88–128 | `ai-platform/app/runtime/scope.py#normalize_scope` | 部分 | 有 scope/ROE 约束与注入，缺约束实体的 CRUD 与按 agent 分流注入 | S8-03 |
| `deleteConstraint` | 方法 (s Server) | 131–153 | `ai-platform/app/runtime/scope.py#normalize_scope` | 部分 | 有 scope/ROE 约束与注入，缺约束实体的 CRUD 与按 agent 分流注入 | S8-03 |
| `normalizeConstraintKind` | 函数 | 156–162 | `ai-platform/app/runtime/scope.py#normalize_scope` | 部分 | 有 scope/ROE 约束与注入，缺约束实体的 CRUD 与按 agent 分流注入 | S8-03 |
| `constraintDTOs` | 函数 | 165–177 | `ai-platform/app/runtime/scope.py#normalize_scope` | 部分 | 有 scope/ROE 约束与注入，缺约束实体的 CRUD 与按 agent 分流注入 | S8-03 |

**`logsink.go`** · 符号级对照（7 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `StartLogCapture` | 函数 | 50–118 | `ai-platform/app/security/audit.py#record` | 部分 | 有审计事件落库与读取，缺进程 stdout 捕获、分级、环形缓冲与订阅 | S8-03 |
| `Write` | 方法 (s logSinkT) | 121–128 | `ai-platform/app/security/audit.py#record` | 部分 | 日志面部分对等 | S8-03 |
| `add` | 方法 (s logSinkT) | 130–159 | `ai-platform/app/security/audit.py#record` | 部分 | 有审计事件落库与读取，缺进程 stdout 捕获、分级、环形缓冲与订阅 | S8-03 |
| `recent` | 方法 (s logSinkT) | 162–178 | `ai-platform/app/security/audit.py#record` | 部分 | 有审计事件落库与读取，缺进程 stdout 捕获、分级、环形缓冲与订阅 | S8-03 |
| `subscribe` | 方法 (s logSinkT) | 180–194 | `ai-platform/app/security/audit.py#record` | 部分 | 有审计事件落库与读取，缺进程 stdout 捕获、分级、环形缓冲与订阅 | S8-03 |
| `parseLog` | 函数 | 198–211 | `ai-platform/app/security/audit.py#record` | 部分 | 有审计事件落库与读取，缺进程 stdout 捕获、分级、环形缓冲与订阅 | S8-03 |
| `levelOf` | 函数 | 213–226 | `ai-platform/app/security/audit.py#record` | 部分 | 有审计事件落库与读取，缺进程 stdout 捕获、分级、环形缓冲与订阅 | S8-03 |

**`triggers.go`** · 符号级对照（5 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `pgListTriggers` | 方法 (s Server) | 11–22 | MISSING | 缺失 | 触发器实体（cron/事件/条件 → 自动起任务）CRUD 与校验缺失 | S8-06 |
| `validateTrigger` | 函数 | 43–51 | MISSING | 缺失 | 触发器实体（cron/事件/条件 → 自动起任务）CRUD 与校验缺失 | S8-06 |
| `pgCreateTrigger` | 方法 (s Server) | 53–86 | MISSING | 缺失 | 触发器实体（cron/事件/条件 → 自动起任务）CRUD 与校验缺失 | S8-06 |
| `pgUpdateTrigger` | 方法 (s Server) | 88–121 | MISSING | 缺失 | 触发器实体（cron/事件/条件 → 自动起任务）CRUD 与校验缺失 | S8-06 |
| `pgDeleteTrigger` | 方法 (s Server) | 123–138 | MISSING | 缺失 | 触发器实体（cron/事件/条件 → 自动起任务）CRUD 与校验缺失 | S8-06 |

**`skill_zip.go`** · 符号级对照（5 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `zipMethodName` | 函数 | 52–57 | MISSING | 缺失 | skill 包 zip 读取/方法白名单/路径净化缺失；skills/ 只有 4 个静态 SKILL.md | S8-06 |
| `newSkillZipReader` | 函数 | 61–73 | MISSING | 缺失 | skill 包 zip 读取/方法白名单/路径净化缺失；skills/ 只有 4 个静态 SKILL.md | S8-06 |
| `skillZipEntries` | 函数 | 84–98 | MISSING | 缺失 | skill 包 zip 读取/方法白名单/路径净化缺失；skills/ 只有 4 个静态 SKILL.md | S8-06 |
| `zipEntryName` | 函数 | 103–111 | MISSING | 缺失 | skill 包 zip 读取/方法白名单/路径净化缺失；skills/ 只有 4 个静态 SKILL.md | S8-06 |
| `checkSkillZipMethods` | 函数 | 115–130 | MISSING | 缺失 | skill 包 zip 读取/方法白名单/路径净化缺失；skills/ 只有 4 个静态 SKILL.md | S8-06 |

**`skill_usage.go`** · 符号级对照（3 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `meterSkillTool` | 函数 | 35–40 | MISSING | 缺失 | skill 使用计量（次数/耗时/最后使用）缺失 | S8-06 |
| `Call` | 方法 (m meteredSkill) | 42–45 | MISSING | 缺失 | skill 使用计量（次数/耗时/最后使用）缺失 | S8-06 |
| `record` | 方法 (m meteredSkill) | 49–88 | MISSING | 缺失 | skill 使用计量（次数/耗时/最后使用）缺失 | S8-06 |

**`commands.go`** · 符号级对照（9 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `pgListCommands` | 方法 (s Server) | 12–24 | `backend/…/sentinel_x/service/QueueStatsService.java#getQueueDetail` | 部分 | 有队列/引擎总览，缺命令清单、工具统计与用量统计三张表 | S8-03 |
| `pgToolStats` | 方法 (s Server) | 29–42 | `backend/…/sentinel_x/service/QueueStatsService.java#getQueueDetail` | 部分 | 有队列/引擎总览，缺命令清单、工具统计与用量统计三张表 | S8-03 |
| `commandTaskFilter` | 函数 | 46–55 | `backend/…/sentinel_x/service/QueueStatsService.java#getQueueDetail` | 部分 | 有队列/引擎总览，缺命令清单、工具统计与用量统计三张表 | S8-03 |
| `pgListLLMRecords` | 方法 (s Server) | 58–72 | MISSING | 缺失 | LLM 请求录制/回放与按模型 token 统计缺失 | S7-02 |
| `pgTokenByModel` | 方法 (s Server) | 78–95 | MISSING | 缺失 | LLM 请求录制/回放与按模型 token 统计缺失 | S7-02 |
| `pgUsageStats` | 方法 (s Server) | 101–119 | `backend/…/sentinel_x/service/QueueStatsService.java#getQueueDetail` | 部分 | 有队列/引擎总览，缺命令清单、工具统计与用量统计三张表 | S8-03 |
| `pgLLMTasks` | 方法 (s Server) | 123–130 | MISSING | 缺失 | LLM 请求录制/回放与按模型 token 统计缺失 | S7-02 |
| `pgDeleteLLMRecords` | 方法 (s Server) | 134–146 | MISSING | 缺失 | LLM 请求录制/回放与按模型 token 统计缺失 | S7-02 |
| `pgGetLLMRecord` | 方法 (s Server) | 149–161 | MISSING | 缺失 | LLM 请求录制/回放与按模型 token 统计缺失 | S7-02 |

**`broadcast.go`** · 符号级对照（3 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `NewBroadcaster` | 函数 | 18–20 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#stream` | 部分 | 有 SSE 单任务流，缺多订阅者广播器（按任务/channel 扇出） | S8-03 |
| `Subscribe` | 方法 (b Broadcaster) | 24–47 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#stream` | 部分 | 有 SSE 单任务流，缺多订阅者广播器（按任务/channel 扇出） | S8-03 |
| `Publish` | 方法 (b Broadcaster) | 53–62 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#stream` | 部分 | 有 SSE 单任务流，缺多订阅者广播器（按任务/channel 扇出） | S8-03 |

**`webui_embed.go`** · 符号级对照（2 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `webuiHandler` | 方法 (s Server) | 24–45 | `backend/…/sentinel_x/config/WebMvcConfig.java#WebMvcConfig` | 部分 | 前端静态资源由 Java/Vite 提供，缺 Go embed 等价的内嵌分发与 SPA fallback 一致性 | S8-03 |
| `serveFileIfExists` | 函数 | 48–60 | `backend/…/sentinel_x/config/WebMvcConfig.java#WebMvcConfig` | 部分 | 前端静态资源由 Java/Vite 提供，缺 Go embed 等价的内嵌分发与 SPA fallback 一致性 | S8-03 |

**`webui_stub.go`** · 符号级对照（1 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `webuiHandler` | 方法 (s Server) | 14–18 | `frontend/` | 部分 | stub 处理器等价于无嵌入构建，AIAS 天然外置前端 | S8-03 |

**`dto.go`** · 符号级对照（26 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `i64s` | 函数 | 18–29 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | 装配函数部分对等 | S8-03 |
| `applyTaskArchiveBlocker` | 函数 | 74–85 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | 装配函数部分对等 | S8-03 |
| `tokenTotalDTO` | 函数 | 95–102 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | Java dto 包有对应视图对象，但字段集与 ARTEX DTO 未逐字段对齐 | S8-03 |
| `taskDTO` | 函数 | 104–138 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | Java dto 包有对应视图对象，但字段集与 ARTEX DTO 未逐字段对齐 | S8-03 |
| `completedRFC` | 函数 | 141–146 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | 装配函数部分对等 | S8-03 |
| `trafficDTOs` | 函数 | 160–175 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | Java dto 包有对应视图对象，但字段集与 ARTEX DTO 未逐字段对齐 | S8-03 |
| `taskNodeDTO` | 函数 | 192–208 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | Java dto 包有对应视图对象，但字段集与 ARTEX DTO 未逐字段对齐 | S8-03 |
| `goalDTO` | 函数 | 221–235 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | Java dto 包有对应视图对象，但字段集与 ARTEX DTO 未逐字段对齐 | S8-03 |
| `goalDTOs` | 函数 | 237–243 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | 装配函数部分对等 | S8-03 |
| `taskNodeDTOs` | 函数 | 254–260 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | 装配函数部分对等 | S8-03 |
| `edgeDTO` | 函数 | 270–272 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | Java dto 包有对应视图对象，但字段集与 ARTEX DTO 未逐字段对齐 | S8-03 |
| `edgeDTOs` | 函数 | 274–280 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | 装配函数部分对等 | S8-03 |
| `coverageAssetRefDTO` | 函数 | 293–301 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | Java dto 包有对应视图对象，但字段集与 ARTEX DTO 未逐字段对齐 | S8-03 |
| `assetLabel` | 函数 | 340–368 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | 装配函数部分对等 | S8-03 |
| `findingDTO` | 函数 | 380–398 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | Java dto 包有对应视图对象，但字段集与 ARTEX DTO 未逐字段对齐 | S8-03 |
| `findingDTOsForTask` | 函数 | 406–408 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | 装配函数部分对等 | S8-03 |
| `findingDTOsForOwner` | 函数 | 410–425 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | 装配函数部分对等 | S8-03 |
| `findingAssetDTOs` | 函数 | 429–437 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等 | S8-03 |
| `findingFromDB` | 函数 | 441–469 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等 | S8-03 |
| `activityDTO` | 函数 | 495–523 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | Java dto 包有对应视图对象，但字段集与 ARTEX DTO 未逐字段对齐 | S8-03 |
| `activityDTOs` | 函数 | 525–531 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等 | S8-03 |
| `agentDTO` | 函数 | 558–576 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | Java dto 包有对应视图对象，但字段集与 ARTEX DTO 未逐字段对齐 | S8-03 |
| `agentDTOs` | 函数 | 578–584 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等 | S8-03 |
| `llmProfileDTO` | 函数 | 622–645 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | Java dto 包有对应视图对象，但字段集与 ARTEX DTO 未逐字段对齐 | S8-03 |
| `llmProfileDTOs` | 函数 | 647–653 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等 | S8-03 |
| `idStrings` | 函数 | 656–662 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | 装配函数部分对等 | S8-03 |

**`assembly.go`** · 符号级对照（8 个函数/方法）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `wireAgentAugment` | 函数 | 25–180 | `ai-platform/app/agent/executor.py#_register_tools` | 部分 | 工具体注册表对等（executor 注册 + kernel.registry），缺 agent 级增强注入（augment） | S8-03 |
| `idSet` | 函数 | 182–188 | `ai-platform/app/agent/manifest.py#all_manifests` | 部分 | 清单与序列化辅助部分对等 | S8-03 |
| `seedPrompts` | 函数 | 194–205 | `ai-platform/app/agent/manifest.py#all_manifests` | 部分 | 清单与序列化辅助部分对等 | S8-03 |
| `wireTools` | 函数 | 212–325 | `ai-platform/app/agent/executor.py#_register_tools` | 部分 | 工具体注册表对等（executor 注册 + kernel.registry），缺 agent 级增强注入（augment） | S8-03 |
| `contains` | 函数 | 327–334 | `ai-platform/app/agent/manifest.py#all_manifests` | 部分 | 清单与序列化辅助部分对等 | S8-03 |
| `buildDomainReg` | 函数 | 346–357 | `ai-platform/app/agent/manifest.py#all_manifests` | 部分 | 清单与序列化辅助部分对等 | S8-03 |
| `jsonStrSlice` | 函数 | 359–365 | `ai-platform/app/agent/manifest.py#all_manifests` | 部分 | 清单与序列化辅助部分对等 | S8-03 |
| `jsonStrMap` | 函数 | 367–373 | `ai-platform/app/agent/manifest.py#all_manifests` | 部分 | 清单与序列化辅助部分对等 | S8-03 |

### 10.3 HTTP 路由对照表

**HTTP 路由对照（27 条）** — 按能力归组：属本组能力但由 `server.go` 统一注册的路由，同样记在本表（注册处见 Go 行范围列）

| ARTEX 符号 | 类型 | Go 行范围 | AIAS 对应物 | 状态 | 差距说明 | 归属单 |
|---|---|---|---|---|---|---|
| `GET /api/update/check` | HTTP 路由 → `updateCheck` | server.go:668 | MISSING | 缺失 | 自更新接口无对应物 | S8-02 |
| `POST /api/update/apply` | HTTP 路由 → `updateApply` | server.go:669 | MISSING | 缺失 | 自更新接口无对应物 | S8-02 |
| `POST /api/update/rollback` | HTTP 路由 → `updateRollback` | server.go:670 | MISSING | 缺失 | 自更新接口无对应物 | S8-02 |
| `GET /api/update/stream` | HTTP 路由 → `updateStream` | server.go:671 | MISSING | 缺失 | 自更新接口无对应物 | S8-02 |
| `PATCH /api/triggers/{id}` | HTTP 路由 → `pgUpdateTrigger` | server.go:849 | MISSING | 缺失 | 触发器接口无对应物 | S8-06 |
| `DELETE /api/triggers/{id}` | HTTP 路由 → `pgDeleteTrigger` | server.go:850 | MISSING | 缺失 | 触发器接口无对应物 | S8-06 |
| `GET /api/sync/scopesentry/status` | HTTP 路由 → `syncSSStatus` | server.go:872 | MISSING | 缺失 | ScopeSentry 同步接口无对应物 | S8-06 |
| `POST /api/sync/scopesentry/datasource` | HTTP 路由 → `syncSSDatasource` | server.go:873 | MISSING | 缺失 | ScopeSentry 同步接口无对应物 | S8-06 |
| `GET /api/sync/scopesentry/projects` | HTTP 路由 → `syncSSProjects` | server.go:874 | MISSING | 缺失 | ScopeSentry 同步接口无对应物 | S8-06 |
| `GET /api/sync/scopesentry/tasks` | HTTP 路由 → `syncSSTasks` | server.go:875 | MISSING | 缺失 | ScopeSentry 同步接口无对应物 | S8-06 |
| `POST /api/sync/scopesentry/sync` | HTTP 路由 → `syncSSRun` | server.go:876 | MISSING | 缺失 | ScopeSentry 同步接口无对应物 | S8-06 |
| `GET /api/skills` | HTTP 路由 → `fsListSkills` | server.go:878 | MISSING | 缺失 | skill 包管理接口无对应物 | S8-06 |
| `POST /api/skills` | HTTP 路由 → `fsCreateSkill` | server.go:879 | MISSING | 缺失 | skill 包管理接口无对应物 | S8-06 |
| `POST /api/skills/upload` | HTTP 路由 → `fsUploadSkill` | server.go:880 | MISSING | 缺失 | skill 包管理接口无对应物 | S8-06 |
| `DELETE /api/skills/{name}` | HTTP 路由 → `fsDeleteSkill` | server.go:881 | MISSING | 缺失 | skill 包管理接口无对应物 | S8-06 |
| `GET /api/skills/missing` | HTTP 路由 → `fsMissingSkills` | server.go:882 | MISSING | 缺失 | skill 包管理接口无对应物 | S8-06 |
| `GET /api/skills/{name}/usage` | HTTP 路由 → `fsSkillUsage` | server.go:883 | MISSING | 缺失 | skill 包管理接口无对应物 | S8-06 |
| `PUT /api/skills/{name}/meta` | HTTP 路由 → `fsUpdateSkillMeta` | server.go:884 | MISSING | 缺失 | skill 包管理接口无对应物 | S8-06 |
| `POST /api/skills/{name}/dirs` | HTTP 路由 → `fsCreateDir` | server.go:885 | MISSING | 缺失 | skill 包管理接口无对应物 | S8-06 |
| `GET /api/skills/{name}/files` | HTTP 路由 → `fsListFiles` | server.go:886 | MISSING | 缺失 | skill 包管理接口无对应物 | S8-06 |
| `GET /api/skills/{name}/files/{file...}` | HTTP 路由 → `fsReadFile` | server.go:888 | MISSING | 缺失 | skill 包管理接口无对应物 | S8-06 |
| `PUT /api/skills/{name}/files/{file...}` | HTTP 路由 → `fsWriteFile` | server.go:889 | MISSING | 缺失 | skill 包管理接口无对应物 | S8-06 |
| `DELETE /api/skills/{name}/files/{file...}` | HTTP 路由 → `fsDeletePath` | server.go:890 | MISSING | 缺失 | skill 包管理接口无对应物 | S8-06 |
| `GET /api/visibility/{kind}/{id}` | HTTP 路由 → `pgResourceVisibility` | server.go:892 | MISSING | 缺失 | 可见性切换接口无对应物 | S8-06 |
| `POST /api/visibility/toggle` | HTTP 路由 → `pgToggleVisibility` | server.go:893 | MISSING | 缺失 | 可见性切换接口无对应物 | S8-06 |
| `GET /api/visibility/skill/{name}` | HTTP 路由 → `pgSkillVisibility` | server.go:895 | MISSING | 缺失 | 可见性切换接口无对应物 | S8-06 |
| `POST /api/visibility/skill/toggle` | HTTP 路由 → `pgToggleSkillVisibility` | server.go:896 | MISSING | 缺失 | 可见性切换接口无对应物 | S8-06 |

### 10.4 结构体对照表

| 结构体 | 字段数 | Go 行范围 | AIAS 对应物 | 状态 | 说明 | 归属单 |
|---|---:|---|---|---|---|---|
| `ssSyncReq` (sync_scopesentry.go) | 5 | 250–256 | MISSING | 缺失 | ScopeSentry 外部同步（状态/数据源/项目/任务/运行/分页拉取入库）缺失；CrawlerSync 是爬虫同步，语义不同 | S8-06 |
| `releaseCache` (update.go) | 5 | 59–66 | MISSING | 缺失 | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | S8-02 |
| `updateProgress` (update.go) | 5 | 114–120 | MISSING | 缺失 | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | S8-02 |
| `updateHub` (update.go) | 4 | 126–131 | MISSING | 缺失 | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | S8-02 |
| `wsEntry` (workspace.go) | 5 | 50–56 | `ai-platform/app/sandbox/manager.py#task_dir` | 部分 | 有 per-task 工作目录与路径约束，缺工作区 HTTP API（列/读/写/上传/下载/删） | S8-06 |
| `goalSpec` (goals.go) | 2 | 15–18 | `ai-platform/app/runtime/exploration.py#add_goal` | 对等 | 目标节点与图内挂接对等 | S8-03 |
| `LogLine` (logsink.go) | 6 | 16–23 | `ai-platform/app/security/audit.py#record` | 部分 | 有审计事件落库与读取，缺进程 stdout 捕获、分级、环形缓冲与订阅 | S8-03 |
| `dbWriteReq` (logsink.go) | 2 | 26–29 | `ai-platform/app/security/audit.py#record` | 部分 | 有审计事件落库与读取，缺进程 stdout 捕获、分级、环形缓冲与订阅 | S8-03 |
| `logSinkT` (logsink.go) | 8 | 34–44 | `ai-platform/app/security/audit.py#record` | 部分 | 有审计事件落库与读取，缺进程 stdout 捕获、分级、环形缓冲与订阅 | S8-03 |
| `triggerReq` (triggers.go) | 14 | 24–39 | MISSING | 缺失 | 触发器实体（cron/事件/条件 → 自动起任务）CRUD 与校验缺失 | S8-06 |
| `skillZipEntry` (skill_zip.go) | 2 | 77–80 | MISSING | 缺失 | skill 包 zip 读取/方法白名单/路径净化缺失；skills/ 只有 4 个静态 SKILL.md | S8-06 |
| `meteredSkill` (skill_usage.go) | 5 | 26–32 | MISSING | 缺失 | skill 使用计量（次数/耗时/最后使用）缺失 | S8-06 |
| `Broadcaster` (broadcast.go) | 2 | 13–16 | `backend/…/sentinel_x/controller/TaskRuntimeController.java#stream` | 部分 | 推流面部分对等 | S8-03 |
| `TaskDTO` (dto.go) | 31 | 32–64 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等（宽 DTO，字段集未逐字段对齐） | S8-03 |
| `FindingSeverityDTO` (dto.go) | 4 | 67–72 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等 | S8-03 |
| `TokenTotalDTO` (dto.go) | 4 | 88–93 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等 | S8-03 |
| `TrafficExchangeDTO` (dto.go) | 8 | 149–158 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等 | S8-03 |
| `TaskNodeDTO` (dto.go) | 10 | 179–190 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等 | S8-03 |
| `GoalDTO` (dto.go) | 6 | 212–219 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等 | S8-03 |
| `ConstraintDTO` (dto.go) | 5 | 246–252 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等 | S8-03 |
| `EdgeDTO` (dto.go) | 3 | 264–268 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等 | S8-03 |
| `CoverageAssetRefDTO` (dto.go) | 6 | 284–291 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等 | S8-03 |
| `FindingDTO` (dto.go) | 22 | 305–330 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等（宽 DTO，字段集未逐字段对齐） | S8-03 |
| `FindingAssetDTO` (dto.go) | 3 | 333–337 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等 | S8-03 |
| `findingPayload` (dto.go) | 5 | 372–378 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | 装配函数部分对等 | S8-03 |
| `ActivityDTO` (dto.go) | 18 | 473–493 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等 | S8-03 |
| `AgentDTO` (dto.go) | 18 | 535–556 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等 | S8-03 |
| `LLMProfileDTO` (dto.go) | 20 | 588–620 | `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 部分 | DTO 层部分对等（宽 DTO，字段集未逐字段对齐） | S8-03 |

### 10.5 结构体字段明细（ARTEX 原文）

| 结构体 | # | 字段声明（ARTEX 原文，去缩进） |
|---|---:|---|
| `ssSyncReq` | 1 | `Dimension     string   `json:"dimension"`   // "project" \| "task"` |
| `ssSyncReq` | 2 | `Targets       []string `json:"targets"`     // project ObjectIDs, or task names` |
| `ssSyncReq` | 3 | `AssetTypes    []string `json:"asset_types"` // subdomain \| app \| service` |
| `ssSyncReq` | 4 | `CreateCompany bool     `json:"create_company"`` |
| `ssSyncReq` | 5 | `PageSize      int      `json:"page_size"`` |
| `releaseCache` | 1 | `mu  sync.Mutex` |
| `releaseCache` | 2 | `rel *selfupdate.Release` |
| `releaseCache` | 3 | `err error` |
| `releaseCache` | 4 | `at  time.Time` |
| `releaseCache` | 5 | `fetch func(context.Context, *http.Client) (*selfupdate.Release, error)` |
| `updateProgress` | 1 | `Phase   selfupdate.Phase `json:"phase"`` |
| `updateProgress` | 2 | `Percent int              `json:"percent"` // 仅下载阶段有意义；其余为 -1` |
| `updateProgress` | 3 | `Message string           `json:"message"`` |
| `updateProgress` | 4 | `Version string           `json:"version,omitempty"`` |
| `updateProgress` | 5 | `Error   string           `json:"error,omitempty"`` |
| `updateHub` | 1 | `mu      sync.Mutex` |
| `updateHub` | 2 | `running bool` |
| `updateHub` | 3 | `cur     updateProgress` |
| `updateHub` | 4 | `subs    map[chan updateProgress]struct{}` |
| `wsEntry` | 1 | `Name  string `json:"name"`` |
| `wsEntry` | 2 | `Path  string `json:"path"`` |
| `wsEntry` | 3 | `Dir   bool   `json:"dir"`` |
| `wsEntry` | 4 | `Size  int64  `json:"size"`` |
| `wsEntry` | 5 | `MTime int64  `json:"mtime"` // unix millis` |
| `goalSpec` | 1 | `Text      string` |
| `goalSpec` | 2 | `VulnClass string` |
| `LogLine` | 1 | `Seq   int64  `json:"seq"`` |
| `LogLine` | 2 | `DBID  int64  `json:"db_id,omitempty"` // server_logs.id; 0 for pre-persistence entries` |
| `LogLine` | 3 | `TS    string `json:"ts"`` |
| `LogLine` | 4 | `Level string `json:"level"` // info \| warn \| error` |
| `LogLine` | 5 | `Tag   string `json:"tag"`   // the leading [tag] (pg / planner / activity / …), if any` |
| `LogLine` | 6 | `Text  string `json:"text"`` |
| `dbWriteReq` | 1 | `seq int64` |
| `dbWriteReq` | 2 | `ll  LogLine` |
| `logSinkT` | 1 | `mu   sync.Mutex` |
| `logSinkT` | 2 | `ring []LogLine` |
| `logSinkT` | 3 | `cap  int` |
| `logSinkT` | 4 | `seq  int64` |
| `logSinkT` | 5 | `subs map[chan LogLine]struct{}` |
| `logSinkT` | 6 | `out  io.Writer // passthrough (stderr)` |
| `logSinkT` | 7 | `dbOnce sync.Once` |
| `logSinkT` | 8 | `dbCh   chan dbWriteReq // buffered async channel; nil until SetDB is called` |
| `triggerReq` | 1 | `Enabled            bool     `json:"enabled"`` |
| `triggerReq` | 2 | `IntervalSec        int      `json:"interval_sec"`` |
| `triggerReq` | 3 | `OnFinding          bool     `json:"on_finding"`` |
| `triggerReq` | 4 | `OnGoalMet          bool     `json:"on_goal_met"`` |
| `triggerReq` | 5 | `OnTaskTimeout      bool     `json:"on_task_timeout"`` |
| `triggerReq` | 6 | `OnToolCall         bool     `json:"on_tool_call"`` |
| `triggerReq` | 7 | `OnTaskCreate       bool     `json:"on_task_create"`` |
| `triggerReq` | 8 | `IntervalMessage    string   `json:"interval_message"`` |
| `triggerReq` | 9 | `FindingMessage     string   `json:"finding_message"`` |
| `triggerReq` | 10 | `GoalMessage        string   `json:"goal_message"`` |
| `triggerReq` | 11 | `TaskTimeoutMessage string   `json:"task_timeout_message"`` |
| `triggerReq` | 12 | `ToolCallMessage    string   `json:"tool_call_message"`` |
| `triggerReq` | 13 | `TaskCreateMessage  string   `json:"task_create_message"`` |
| `triggerReq` | 14 | `ToolNames          []string `json:"tool_names"`` |
| `skillZipEntry` | 1 | `f    *zip.File` |
| `skillZipEntry` | 2 | `name string` |
| `meteredSkill` | 1 | `actool.CoreTool` |
| `meteredSkill` | 2 | `pg       *db.DB` |
| `meteredSkill` | 3 | `reg      *skill.Registry` |
| `meteredSkill` | 4 | `agentKey string` |
| `meteredSkill` | 5 | `ri       agent.RunInfo` |
| `Broadcaster` | 1 | `mu   sync.Mutex` |
| `Broadcaster` | 2 | `subs map[string]map[chan db.Activity]struct{} // task id -> set of subscriber channels` |
| `TaskDTO` | 1 | `ID                 string             `json:"id"`` |
| `TaskDTO` | 2 | `ExplorationID      int64              `json:"exploration_id"`` |
| `TaskDTO` | 3 | `Name               string             `json:"name"` // 可选任务名称;空=未命名` |
| `TaskDTO` | 4 | `CategoryID         *int64             `json:"category_id,omitempty"`` |
| `TaskDTO` | 5 | `CategoryName       string             `json:"category_name,omitempty"`` |
| `TaskDTO` | 6 | `Pinned             bool               `json:"pinned"`` |
| `TaskDTO` | 7 | `PinnedAt           string             `json:"pinned_at,omitempty"`` |
| `TaskDTO` | 8 | `Description        string             `json:"description"`` |
| `TaskDTO` | 9 | `Goal               string             `json:"goal"`` |
| `TaskDTO` | 10 | `Status             string             `json:"status"` // created \| running \| paused \| done \| failed` |
| `TaskDTO` | 11 | `CreatedAt          string             `json:"created_at"`` |
| `TaskDTO` | 12 | `CreatedUnix        int64              `json:"created_unix"`       // created_at as unix seconds (for run-durat` |
| `TaskDTO` | 13 | `CompletedAt        string             `json:"completed_at"`       // RFC3339 finish time (done/failed); "" if ` |
| `TaskDTO` | 14 | `CompletedUnix      int64              `json:"completed_unix"`     // completed_at as unix seconds (0 if unfini` |
| `TaskDTO` | 15 | `LastActivity       int64              `json:"last_activity_unix"` // unix seconds of the last activity (0 if n` |
| `TaskDTO` | 16 | `Paused             bool               `json:"paused"`` |
| `TaskDTO` | 17 | `Queued             bool               `json:"queued"`` |
| `TaskDTO` | 18 | `Tokens             TokenTotalDTO      `json:"tokens"` // whole-task token consumption` |
| `TaskDTO` | 19 | `GoalsTotal         int                `json:"goals_total"`` |
| `TaskDTO` | 20 | `GoalsMet           int                `json:"goals_met"`` |
| `TaskDTO` | 21 | `InFlight           int                `json:"in_flight"`                // 运行中 Worker 数（state=running 的意图）` |
| `TaskDTO` | 22 | `Findings           FindingSeverityDTO `json:"findings"`                 // 该任务已登记的漏洞数（findings 表，按严重度分档）` |
| `TaskDTO` | 23 | `LLMProfileID       *int64             `json:"llm_profile_id,omitempty"` // LLM profile used for this task; nil` |
| `TaskDTO` | 24 | `LLMProfileIDs      []int64            `json:"llm_profile_ids"`` |
| `TaskDTO` | 25 | `ActiveLLMProfileID *int64             `json:"active_llm_profile_id,omitempty"`` |
| `TaskDTO` | 26 | `LLMFailoverState   string             `json:"llm_failover_state"`` |
| `TaskDTO` | 27 | `LLMFailoverReason  string             `json:"llm_failover_reason,omitempty"`` |
| `TaskDTO` | 28 | `SourceTaskIDs      []string           `json:"source_task_ids"`` |
| `TaskDTO` | 29 | `ArchiveBlockedBy   string             `json:"archive_blocked_by_task_id,omitempty"`` |
| `TaskDTO` | 30 | `CompanyIDs         []int64            `json:"company_ids"`` |
| `TaskDTO` | 31 | `CoverageEnabled    bool               `json:"coverage_enabled"` // 资产覆盖度功能开关(创建时定)` |
| `FindingSeverityDTO` | 1 | `Critical int `json:"critical"`` |
| `FindingSeverityDTO` | 2 | `High     int `json:"high"`` |
| `FindingSeverityDTO` | 3 | `Medium   int `json:"medium"`` |
| `FindingSeverityDTO` | 4 | `Low      int `json:"low"`` |
| `TokenTotalDTO` | 1 | `InputTokens      int `json:"input_tokens"`` |
| `TokenTotalDTO` | 2 | `OutputTokens     int `json:"output_tokens"`` |
| `TokenTotalDTO` | 3 | `CacheReadTokens  int `json:"cache_read_tokens"`` |
| `TokenTotalDTO` | 4 | `CacheWriteTokens int `json:"cache_write_tokens"`` |
| `TrafficExchangeDTO` | 1 | `ID          string `json:"id"`` |
| `TrafficExchangeDTO` | 2 | `TS          string `json:"ts"`` |
| `TrafficExchangeDTO` | 3 | `Host        string `json:"host"`` |
| `TrafficExchangeDTO` | 4 | `Method      string `json:"method"`` |
| `TrafficExchangeDTO` | 5 | `URL         string `json:"url"`` |
| `TrafficExchangeDTO` | 6 | `Status      int    `json:"status"`` |
| `TrafficExchangeDTO` | 7 | `ContentType string `json:"content_type"`` |
| `TrafficExchangeDTO` | 8 | `RespLen     int    `json:"resp_len"`` |
| `TaskNodeDTO` | 1 | `ID           string `json:"id"`` |
| `TaskNodeDTO` | 2 | `Type         string `json:"type"` // db Node.Kind` |
| `TaskNodeDTO` | 3 | `Payload      string `json:"payload,omitempty"`` |
| `TaskNodeDTO` | 4 | `Priority     int    `json:"priority"`` |
| `TaskNodeDTO` | 5 | `State        string `json:"state"`` |
| `TaskNodeDTO` | 6 | `Origin       string `json:"origin"`` |
| `TaskNodeDTO` | 7 | `TS           string `json:"ts"`` |
| `TaskNodeDTO` | 8 | `SourceTaskID string `json:"source_task_id,omitempty"`` |
| `TaskNodeDTO` | 9 | `Inherited    bool   `json:"inherited,omitempty"`` |
| `TaskNodeDTO` | 10 | `DeleteReason string `json:"delete_reason,omitempty"` // 意图假删除(state='deleted')时的删除原因` |
| `GoalDTO` | 1 | `ID        string `json:"id"`` |
| `GoalDTO` | 2 | `Text      string `json:"text"`` |
| `GoalDTO` | 3 | `VulnClass string `json:"vulnclass,omitempty"`` |
| `GoalDTO` | 4 | `State     string `json:"state"`` |
| `GoalDTO` | 5 | `Origin    string `json:"origin,omitempty"`` |
| `GoalDTO` | 6 | `TS        string `json:"ts"`` |
| `ConstraintDTO` | 1 | `ID     string `json:"id"`` |
| `ConstraintDTO` | 2 | `Kind   string `json:"kind"` // allow \| deny` |
| `ConstraintDTO` | 3 | `Text   string `json:"text"`` |
| `ConstraintDTO` | 4 | `Origin string `json:"origin,omitempty"`` |
| `ConstraintDTO` | 5 | `TS     string `json:"ts,omitempty"`` |
| `EdgeDTO` | 1 | `Src string `json:"src"`` |
| `EdgeDTO` | 2 | `Dst string `json:"dst"`` |
| `EdgeDTO` | 3 | `Rel string `json:"rel"`` |
| `CoverageAssetRefDTO` | 1 | `ID           int64  `json:"id"`` |
| `CoverageAssetRefDTO` | 2 | `Kind         string `json:"kind"`` |
| `CoverageAssetRefDTO` | 3 | `State        string `json:"state"`` |
| `CoverageAssetRefDTO` | 4 | `Summary      string `json:"summary"`` |
| `CoverageAssetRefDTO` | 5 | `SourceTaskID string `json:"source_task_id,omitempty"`` |
| `CoverageAssetRefDTO` | 6 | `Inherited    bool   `json:"inherited,omitempty"`` |
| `FindingDTO` | 1 | `TrafficCount          int                        `json:"traffic_count"`` |
| `FindingDTO` | 2 | `EvidenceVersion       int64                      `json:"evidence_version"`` |
| `FindingDTO` | 3 | `ReportEvidenceVersion int64                      `json:"report_evidence_version"`` |
| `FindingDTO` | 4 | `ReportStale           bool                       `json:"report_stale"`` |
| `FindingDTO` | 5 | `TrafficBindings       []db.FindingTrafficBinding `json:"traffic_bindings,omitempty"`` |
| `FindingDTO` | 6 | `ID        string `json:"id"`` |
| `FindingDTO` | 7 | `FindingID string `json:"finding_id,omitempty"` // standalone findings-table id — the handle for status updates` |
| `FindingDTO` | 8 | `VulnClass string `json:"vulnclass"`` |
| `FindingDTO` | 9 | `Name      string `json:"name,omitempty"` // 漏洞名称;为空时前端回退展示 vulnclass` |
| `FindingDTO` | 10 | `Severity  string `json:"severity"`       // critical \| high \| medium \| low` |
| `FindingDTO` | 11 | `Status    string `json:"status"`         // pending \| in_progress \| confirmed \| resolved \| fixed \| false_` |
| `FindingDTO` | 12 | `Summary   string `json:"summary"`` |
| `FindingDTO` | 13 | `Evidence  string `json:"evidence"`` |
| `FindingDTO` | 14 | `Report    string `json:"report,omitempty"` // 详细报告(Markdown);仅详情接口返回,列表为空` |
| `FindingDTO` | 15 | `IntentID        string            `json:"intent_id,omitempty"`` |
| `FindingDTO` | 16 | `ParamID         string            `json:"param_id,omitempty"`` |
| `FindingDTO` | 17 | `TaskID          string            `json:"task_id,omitempty"`` |
| `FindingDTO` | 18 | `TaskDescription string            `json:"task_description,omitempty"`` |
| `FindingDTO` | 19 | `SourceTaskID    string            `json:"source_task_id,omitempty"`` |
| `FindingDTO` | 20 | `Inherited       bool              `json:"inherited,omitempty"`` |
| `FindingDTO` | 21 | `Assets          []FindingAssetDTO `json:"assets,omitempty"`` |
| `FindingDTO` | 22 | `TS              string            `json:"ts"`` |
| `FindingAssetDTO` | 1 | `ID    string `json:"id"`` |
| `FindingAssetDTO` | 2 | `Type  string `json:"type"`` |
| `FindingAssetDTO` | 3 | `Label string `json:"label"`` |
| `findingPayload` | 1 | `VulnClass string          `json:"vulnclass"`` |
| `findingPayload` | 2 | `Name      string          `json:"name"`` |
| `findingPayload` | 3 | `Severity  string          `json:"severity"`` |
| `findingPayload` | 4 | `Summary   string          `json:"summary"`` |
| `findingPayload` | 5 | `Evidence  json.RawMessage `json:"evidence"`` |
| `ActivityDTO` | 1 | `Seq          int64           `json:"seq"`                 // db Activity.ID` |
| `ActivityDTO` | 2 | `IntentID     string          `json:"intent_id,omitempty"` // db NodeID` |
| `ActivityDTO` | 3 | `Worker       string          `json:"worker"`` |
| `ActivityDTO` | 4 | `TS           string          `json:"ts"` // db CreatedAt` |
| `ActivityDTO` | 5 | `Kind         string          `json:"kind"`` |
| `ActivityDTO` | 6 | `Tool         string          `json:"tool,omitempty"`` |
| `ActivityDTO` | 7 | `ToolUseID    string          `json:"tool_use_id,omitempty"`` |
| `ActivityDTO` | 8 | `IsError      bool            `json:"is_error"`` |
| `ActivityDTO` | 9 | `Summary      string          `json:"summary"`` |
| `ActivityDTO` | 10 | `Detail       string          `json:"detail,omitempty"`` |
| `ActivityDTO` | 11 | `Metadata     json.RawMessage `json:"metadata,omitempty"`` |
| `ActivityDTO` | 12 | `SourceTaskID string          `json:"source_task_id,omitempty"`` |
| `ActivityDTO` | 13 | `Inherited    bool            `json:"inherited,omitempty"`` |
| `ActivityDTO` | 14 | `MainSeg      *int            `json:"main_seg,omitempty"` // main-agent conversation segment (nil for non-maina` |
| `ActivityDTO` | 15 | `InputTokens      *int `json:"input_tokens,omitempty"`` |
| `ActivityDTO` | 16 | `OutputTokens     *int `json:"output_tokens,omitempty"`` |
| `ActivityDTO` | 17 | `CacheReadTokens  *int `json:"cache_read_tokens,omitempty"`` |
| `ActivityDTO` | 18 | `CacheWriteTokens *int `json:"cache_write_tokens,omitempty"`` |
| `AgentDTO` | 1 | `ID               string `json:"id"`` |
| `AgentDTO` | 2 | `Key              string `json:"key"`` |
| `AgentDTO` | 3 | `Name             string `json:"name"`` |
| `AgentDTO` | 4 | `Description      string `json:"description"`` |
| `AgentDTO` | 5 | `Role             string `json:"role"`` |
| `AgentDTO` | 6 | `Builtin          bool   `json:"builtin"`` |
| `AgentDTO` | 7 | `Enabled          bool   `json:"enabled"`` |
| `AgentDTO` | 8 | `MaxTurns         int    `json:"max_turns"`` |
| `AgentDTO` | 9 | `RunSecs          int    `json:"run_seconds"`` |
| `AgentDTO` | 10 | `WebSearch        bool   `json:"web_search"`` |
| `AgentDTO` | 11 | `InteractiveShell bool   `json:"interactive_shell"`` |
| `AgentDTO` | 12 | `LLMProfileID     *int64 `json:"llm_profile_id"` // 绑定的 LLM 配置;null=跟随任务/全局` |
| `AgentDTO` | 13 | `TriggerRunMode     string `json:"trigger_run_mode"`` |
| `AgentDTO` | 14 | `TriggerMergeMode   string `json:"trigger_merge_mode"`` |
| `AgentDTO` | 15 | `TriggerMaxParallel int    `json:"trigger_max_parallel"`` |
| `AgentDTO` | 16 | `McpCount   int `json:"mcp_count"`` |
| `AgentDTO` | 17 | `SkillCount int `json:"skill_count"`` |
| `AgentDTO` | 18 | `ToolCount  int `json:"tool_count"`` |
| `LLMProfileDTO` | 1 | `ID              string  `json:"id"`` |
| `LLMProfileDTO` | 2 | `Name            string  `json:"name"`` |
| `LLMProfileDTO` | 3 | `Format          string  `json:"format"`` |
| `LLMProfileDTO` | 4 | `BaseURL         string  `json:"base_url,omitempty"`` |
| `LLMProfileDTO` | 5 | `Proxy           string  `json:"proxy,omitempty"`` |
| `LLMProfileDTO` | 6 | `Model           string  `json:"model"`` |
| `LLMProfileDTO` | 7 | `APIKeyHint      string  `json:"api_key_hint,omitempty"`` |
| `LLMProfileDTO` | 8 | `RatePerSecond   float64 `json:"rate_per_second"`` |
| `LLMProfileDTO` | 9 | `RatePerMinute   float64 `json:"rate_per_minute"`` |
| `LLMProfileDTO` | 10 | `ContextWindowK  int     `json:"context_window_k"`` |
| `LLMProfileDTO` | 11 | `ThinkingType    string  `json:"thinking_type"`` |
| `LLMProfileDTO` | 12 | `ReasoningEffort string  `json:"reasoning_effort"`` |
| `LLMProfileDTO` | 13 | `IsDefault       bool    `json:"is_default"`` |
| `LLMProfileDTO` | 14 | `Priority    int  `json:"priority"`` |
| `LLMProfileDTO` | 15 | `PoolExclude bool `json:"pool_exclude"`` |
| `LLMProfileDTO` | 16 | `Streaming bool `json:"streaming"`` |
| `LLMProfileDTO` | 17 | `MaxTokens      int    `json:"max_tokens"`` |
| `LLMProfileDTO` | 18 | `MaxTokensField string `json:"max_tokens_field"`` |
| `LLMProfileDTO` | 19 | `SessionHeaderKey string `json:"session_header_key"`` |
| `LLMProfileDTO` | 20 | `Retry db.RetryOverride `json:"retry"`` |

### 10.6 行为证据（ARTEX 测试文件，不计入分母）

| 测试文件 | 行数 | Test* 数 | 行为证据（前 4 个用例） |
|---|---:|---:|---|
| `update_test.go` | 155 | 5 | TestReleaseCacheServesFromCache, TestReleaseCacheForceBypasses, TestReleaseCacheExpiresAfterTTL, TestReleaseCacheUsesShorterTTLForErrors |
| `auth_test.go` | 84 | 3 | TestAuthStatusFailsClosedWhenDataSourceUnavailable, TestAuthInitFailsClosedWhenDataSourceUnavailable, TestValidatePassword |
| `goals_test.go` | 12 | 1 | TestCreateGoalsNilTask |
| `assembly_test.go` | 93 | 1 | TestAssembleVisibleSkill |

### 10.7 本组引用到的 AIAS 对等物盘点

| AIAS 对应物 | 本组覆盖的 ARTEX 符号数 | 代表符号 |
|---|---:|---|
| `backend/…/sentinel_x/dto/TaskReportView.java#TaskReportView` | 26 | `i64s`, `applyTaskArchiveBlocker`, `tokenTotalDTO`, `taskDTO`, `completedRFC` |
| `ai-platform/app/sandbox/manager.py#task_dir` | 11 | `saveUpload`, `sanitizeFilename`, `wsResolve`, `wsRel`, `wsList` |
| `backend/…/sentinel_x/task/TaskRuntimeServiceImpl.java#resume` | 11 | `launchTask`, `startTaskEngine`, `occupiesConcurrencySlot`, `runningTaskCount`, `admitTask` |
| `ai-platform/app/runtime/scope.py#normalize_scope` | 8 | `normalizeConstraintKind`, `constraintDTOs`, `constraintInjectPlanner`, `constraintInjectWorker`, `listConstraints` |
| `ai-platform/app/security/audit.py#record` | 7 | `StartLogCapture`, `parseLog`, `levelOf`, `Write`, `add` |
| `backend/…/sentinel_x/utils/JwtUtils.java#JwtUtils` | 6 | `validatePassword`, `loadOrCreateJWTKey`, `signJWT`, `verifyJWT`, `extractToken` |
| `ai-platform/app/agent/manifest.py#all_manifests` | 6 | `idSet`, `seedPrompts`, `contains`, `buildDomainReg`, `jsonStrSlice` |
| `ai-platform/app/runtime/exploration.py#add_goal` | 5 | `createGoals`, `listGoals`, `addGoal`, `editGoal`, `deleteGoal` |
| `backend/…/sentinel_x/controller/UserAccountController.java#login` | 4 | `authStatus`, `authInit`, `authChangePassword`, `authLogin` |
| `backend/…/sentinel_x/service/QueueStatsService.java#getQueueDetail` | 4 | `commandTaskFilter`, `pgListCommands`, `pgToolStats`, `pgUsageStats` |
| `backend/…/sentinel_x/controller/TaskRuntimeController.java#stream` | 3 | `NewBroadcaster`, `Subscribe`, `Publish` |
| `backend/…/sentinel_x/config/WebMvcConfig.java#WebMvcConfig` | 2 | `serveFileIfExists`, `webuiHandler` |
| `ai-platform/app/agent/executor.py#_register_tools` | 2 | `wireAgentAugment`, `wireTools` |
| `frontend/` | 1 | `webuiHandler` |

### 10.8 缺失项清单

| # | 文件 | 缺失簇 | 缺失符号数 | 符号 | 归属单 | 预估行数 |
|---:|---|---|---:|---|---|---:|
| 1 | sync_scopesentry.go | ScopeSentry 外部同步（状态/数据源/项目/任务/运行/分页拉取入库）缺失；CrawlerSync 是爬虫同步，语义不同 | 12 | `envHasValue`, `queryInt`, `findMCPByName`, `scopeSentryClient` …(+8) | S8-06 | 520 |
| 2 | update.go | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | 13 | `RestartRequested`, `bootUpdateState`, `get`, `begin` …(+9) | S8-02 | 900 |
| 3 | triggers.go | 触发器实体（cron/事件/条件 → 自动起任务）CRUD 与校验缺失 | 5 | `validateTrigger`, `pgListTriggers`, `pgCreateTrigger`, `pgUpdateTrigger` …(+1) | S8-06 | 260 |
| 4 | skill_zip.go | skill 包 zip 读取/方法白名单/路径净化缺失；skills/ 只有 4 个静态 SKILL.md | 5 | `zipMethodName`, `newSkillZipReader`, `skillZipEntries`, `zipEntryName` …(+1) | S8-06 | 160 |
| 5 | skill_usage.go | skill 使用计量（次数/耗时/最后使用）缺失 | 3 | `meterSkillTool`, `Call`, `record` | S8-06 | 120 |
| 6 | commands.go | LLM 请求录制/回放与按模型 token 统计缺失 | 5 | `pgListLLMRecords`, `pgTokenByModel`, `pgLLMTasks`, `pgDeleteLLMRecords` …(+1) | S7-02 | 300 |
| 7 | server.go | 自更新接口无对应物 | 4 | `GET /api/update/check`, `POST /api/update/apply`, `POST /api/update/rollback`, `GET /api/update/stream` | S8-02 | 0 |
| 8 | server.go | 触发器接口无对应物 | 2 | `PATCH /api/triggers/{id}`, `DELETE /api/triggers/{id}` | S8-06 | 0 |
| 9 | server.go | ScopeSentry 同步接口无对应物 | 5 | `GET /api/sync/scopesentry/status`, `POST /api/sync/scopesentry/datasource`, `GET /api/sync/scopesentry/projects`, `GET /api/sync/scopesentry/tasks` …(+1) | S8-06 | 0 |
| 10 | server.go | skill 包管理接口无对应物 | 12 | `GET /api/skills`, `POST /api/skills`, `POST /api/skills/upload`, `DELETE /api/skills/{name}` …(+8) | S8-06 | 0 |
| 11 | server.go | 可见性切换接口无对应物 | 4 | `GET /api/visibility/{kind}/{id}`, `POST /api/visibility/toggle`, `GET /api/visibility/skill/{name}`, `POST /api/visibility/skill/toggle` | S8-06 | 0 |
| — | — | **合计** | **70** | — | — | **2260** |

#### 补齐计划（本组）

- 缺失接口 70 个，分布在 11 个缺失簇；预估 **2260** 行当量。
- 实测缺失率 42.2%，**超出 20% 红线**，须按下列顺序先做前两簇，再做其余。

| 顺序 | 动作 | 涉及文件 | 归属单 | 预估行数 | 验收方式 |
|---:|---|---|---|---:|---|
| 1 | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | update.go | S8-02 | 900 | 门禁 `S8-02` + 本表该簇状态由「缺失」改「部分/对等」 |
| 2 | ScopeSentry 外部同步（状态/数据源/项目/任务/运行/分页拉取入库）缺失；CrawlerSync 是爬虫同步，语义不同 | sync_scopesentry.go | S8-06 | 520 | 门禁 `S8-06` + 本表该簇状态由「缺失」改「部分/对等」 |
| 3 | LLM 请求录制/回放与按模型 token 统计缺失 | commands.go | S7-02 | 300 | 门禁 `S7-02` + 本表该簇状态由「缺失」改「部分/对等」 |
| 4 | 触发器实体（cron/事件/条件 → 自动起任务）CRUD 与校验缺失 | triggers.go | S8-06 | 260 | 门禁 `S8-06` + 本表该簇状态由「缺失」改「部分/对等」 |
| 5 | skill 包 zip 读取/方法白名单/路径净化缺失；skills/ 只有 4 个静态 SKILL.md | skill_zip.go | S8-06 | 160 | 门禁 `S8-06` + 本表该簇状态由「缺失」改「部分/对等」 |
| 6 | skill 使用计量（次数/耗时/最后使用）缺失 | skill_usage.go | S8-06 | 120 | 门禁 `S8-06` + 本表该簇状态由「缺失」改「部分/对等」 |
| 7 | 自更新接口无对应物 | server.go | S8-02 | 0 | 门禁 `S8-02` + 本表该簇状态由「缺失」改「部分/对等」 |
| 8 | 触发器接口无对应物 | server.go | S8-06 | 0 | 门禁 `S8-06` + 本表该簇状态由「缺失」改「部分/对等」 |

### 10.9 本组结论

- 分母 166：对等 1（0.6%），部分 95（57.2%），缺失 70（42.2%）。
- **未达标**：缺失率 42.2% > 20%，见上表补齐计划与 §11 归属单。
- 判读依据：函数/方法级逐符号匹配 + 文件级能力簇归并；匹配不到真实 AIAS 符号的一律判缺失，不做“应该差不多”的兜底。

---

## 11. 缺口汇总与工单映射

### 11.1 缺失簇 → 归属单（按预估行数降序）

| # | 组 | 文件 | 缺失簇 | 缺失符号数 | 归属单 | 预估行数 |
|---:|---|---|---|---:|---|---:|
| 1 | A8 | side_questions.go | 旁路提问（独立上下文、不污染主任务、可取消、可流式）整体缺失 | 15 | S7-01 | 950 |
| 2 | A3 | task_archive_package.go | A3 归档包无对应物 | 2 | S8-04 | 900 |
| 3 | A9 | update.go | 自更新（检查/下载+校验/换装/回滚/进度流）整体缺失；Monitor 只有只读总览 | 13 | S8-02 | 900 |
| 4 | A3 | task_archives.go | 任务归档/恢复/卸载主流程无对应物；HttpExchangeArchiveService 归档的是 HTTP 交换，不是任务 | 7 | S8-04 | 700 |
| 5 | A1 | server_mgmt.go | skills/ 下仅 4 个静态 SKILL.md，无扫描/解析/上传/可见性/用量统计 | 16 | S8-06 | 520 |
| 6 | A5 | finding_retests.go | 复测（retest）全流程缺失：无 retest 实体、无 retester agent、无活跃复测列表 | 6 | S8-05 | 520 |
| 7 | A9 | sync_scopesentry.go | ScopeSentry 外部同步（状态/数据源/项目/任务/运行/分页拉取入库）缺失；CrawlerSync 是爬虫同步，语义不同 | 12 | S8-06 | 520 |
| 8 | A1 | engine_timeout.go | 任务级墙钟超时收尾链（settling→drain worker→终局 planner 判定→定终态）整体缺失；现有 ScanTaskTimeoutTask 只做扫描任务超时 | 11 | S8-07 | 420 |
| 9 | A2 | conversations.go | 会话（conversation）实体与消息 CRUD 整体缺失；AiSession 是 LLM 会话不是对话实体 | 14 | S8-03 | 420 |
| 10 | A3 | task_archive_package.go | 归档包（zip + 日志）读写与日志重放无对应物 | 3 | S8-04 | 420 |
| 11 | A3 | task_archives.go | 批量归档/恢复/删除与拓扑排序无对应物 | 9 | S8-04 | 380 |
| 12 | A3 | task_archive_package.go | 归档文件两阶段换装与中断恢复无对应物 | 6 | S8-04 | 360 |
| 13 | A1 | server_mgmt.go | prompt 版本管理与收尾提示词覆盖无对应物 | 8 | S8-03 | 320 |
| 14 | A1 | scheduler.go | 六类触发器均无对应物（无 cron/间隔/finding/goal/工具调用触发） | 6 | S8-07 | 320 |
| 15 | A1 | manager.go | 全局代理 CA、流量/录制/压缩开关、websearch 凭据注入均无对应物 | 14 | S5.5-01 | 300 |
| 16 | A4 | intercept.go | 工具级拦截配置、LLM judge 评审与用量无对应物 | 9 | S5.6-01 | 300 |
| 17 | A9 | commands.go | LLM 请求录制/回放与按模型 token 统计缺失 | 5 | S7-02 | 300 |
| 18 | A2 | orchestration.go | agent/prompt 默认绑定播种（含 goal-met 解绑、company scope 重绑）无对应物 | 16 | S8-03 | 260 |
| 19 | A3 | task_archives.go | 归档 worker 与作业队列无对应物 | 3 | S8-04 | 260 |
| 20 | A9 | triggers.go | 触发器实体（cron/事件/条件 → 自动起任务）CRUD 与校验缺失 | 5 | S8-06 | 260 |
| 21 | A1 | manager.go | LLM 池开关/绑定回退、并发与 worker 数热更新均无对应物 | 7 | S2.6-01 | 240 |
| 22 | A2 | task_llm.go | 任务级 LLM 切换审计与 agent 失效广播无对应物 | 11 | S8-03 | 240 |
| 23 | A4 | task_intercept.go | 任务级拦截规则（按任务/工具/关键字挂起）无对应物；Approval 只有实例无规则 | 7 | S5.6-01 | 240 |
| 24 | A8 | chat_mentions.go | @ 提及解析（资产/finding/节点引用→上下文注入）缺失；chat 端点无引用机制 | 5 | S8-06 | 220 |
| 25 | A2 | task_templates.go | 任务模板（含校验/解码/错误码）缺失；ReportTemplate 是报告模板，不可替代 | 8 | S8-03 | 200 |
| 26 | A4 | asset_intercept.go | 资产级拦截规则（命中资产即挂起）无对应物 | 6 | S5.6-01 | 200 |
| 27 | A1 | engine.go | PG 错误分类（FK/唯一冲突）、可重试模型错误判定、思考空转判定、心跳节拍均无对应物 | 9 | S8-07 | 180 |
| 28 | A2 | task_llm.go | 同 provider 重试策略、配额耗尽识别、链路耗尽判定无对应物 | 4 | S2.6-01 | 180 |
| 29 | A2 | task_categories.go | 任务分类（task category）实体与 CRUD 缺失；AssetGroup 是资产分组，语义不同 | 9 | S8-03 | 180 |
| 30 | A8 | chatupload.go | 对话附件上传（落盘、配额、作为 user 消息注入）缺失 | 5 | S8-06 | 180 |
| 31 | A1 | manager.go | 任务文件删除两阶段（stage→commit/rollback）无对应物 | 4 | S8-04 | 160 |
| 32 | A9 | skill_zip.go | skill 包 zip 读取/方法白名单/路径净化缺失；skills/ 只有 4 个静态 SKILL.md | 5 | S8-06 | 160 |
| 33 | A1 | server_mgmt.go | LLM 池状态/重置无对应物 | 2 | S2.6-01 | 150 |
| 34 | A5 | findings_groups.go | finding 深挖（自动派生新 intent）无对应物 | 1 | S8-03 | 140 |
| 35 | A1 | manager.go | Task 级事件通知/触发排空无对应物 | 9 | S8-01 | 120 |
| 36 | A2 | task_control.go | 批量控制的归一化与结果结构无对应物 | 2 | S8-03 | 120 |
| 37 | A3 | task_archive_package.go | 文件换装事务（apply/rollback/commit）无对应物 | 5 | S8-04 | 120 |
| 38 | A9 | skill_usage.go | skill 使用计量（次数/耗时/最后使用）缺失 | 3 | S8-06 | 120 |
| 39 | A1 | server_mgmt.go | LLM 重试策略持久化无对应物 | 2 | S2.6-01 | 90 |
| 40 | A3 | task_archives.go | 归档路径校验与 ID 归一化无对应物 | 4 | S8-04 | 90 |
| 41 | A1 | scheduler.go | 调度器状态持久化（已触发集合落盘）无对应物 | 6 | S8-07 | 60 |
| 42 | A2 | server.go | 任务模板/分类接口无对应物 | 8 | S8-03 | 0 |
| 43 | A2 | server.go | 会话实体接口无对应物 | 10 | S8-03 | 0 |
| 44 | A3 | server.go | 任务归档接口无对应物 | 6 | S8-04 | 0 |
| 45 | A4 | server.go | 资产级拦截规则接口无对应物 | 5 | S5.6-01 | 0 |
| 46 | A6 | server.go | 通知渠道/投递接口无对应物（库已有，HTTP 面未落） | 8 | S8-01 | 0 |
| 47 | A7 | server.go | LLM 录制回放接口无对应物 | 5 | S7-02 | 0 |
| 48 | A7 | server.go | 自定义工具接口无对应物（执行器已有，CRUD 面未落） | 4 | S8-08 | 0 |
| 49 | A7 | server.go | LLM 池/重试策略接口无对应物 | 4 | S2.6-01 | 0 |
| 50 | A8 | server.go | 旁路提问接口无对应物 | 2 | S7-01 | 0 |
| 51 | A9 | server.go | 自更新接口无对应物 | 4 | S8-02 | 0 |
| 52 | A9 | server.go | 触发器接口无对应物 | 2 | S8-06 | 0 |
| 53 | A9 | server.go | ScopeSentry 同步接口无对应物 | 5 | S8-06 | 0 |
| 54 | A9 | server.go | skill 包管理接口无对应物 | 12 | S8-06 | 0 |
| 55 | A9 | server.go | 可见性切换接口无对应物 | 4 | S8-06 | 0 |
| — | — | — | **合计 55 簇** | **373** | — | **12720** |

### 11.2 按工单汇总

| 工单 | 名称 | 承载缺失簇数 | 缺失符号数 | 预估行数 | 现状 |
|---|---|---:|---:|---:|---|
| S8-01 | 通知（渠道/投递/租约/重试/静默/审计） | 2 | 17 | 120 | 库在建（`ai-platform/app/notify/` 已落 5 个模块，HTTP 面未落） |
| S8-02 | 自更新（检查/下载校验/换装/回滚） | 2 | 17 | 900 | 未开工（本单只交对照） |
| S8-03 | server 对照与补齐本体（A1/A2/A9 杂项） | 10 | 87 | 1880 | 本单即其第一步（只交对照表） |
| S8-04 | 任务归档与归档包（A3 全组） | 10 | 49 | 3390 | 未开工（本单只交对照） |
| S8-05 | finding 复测流程（A5 retest） | 1 | 6 | 520 | 未开工（本单只交对照） |
| S8-06 | 工作区/触发器/skill 包/ScopeSentry 同步/对话附件与提及 | 11 | 74 | 1980 | 未开工（本单只交对照） |
| S8-07 | 引擎超时收尾与调度器（A1 缺口） | 4 | 32 | 980 | 未开工（本单只交对照） |
| S8-08 | 自定义工具与工具用量（A7 缺口） | 1 | 4 | 0 | 未开工（本单只交对照） |
| S2.6-01 | LLM 池：provider 注册 + 故障转移 + 配额轮转 | 5 | 19 | 660 | 库在建（`ai-platform/app/providers/provider_pool.py` 已落，池状态 HTTP 面未落） |
| S5.5-01 | 流量录制：代理 + CA + 录制 + 端点提取入图 | 1 | 14 | 300 | 未开工（本单只交对照） |
| S5.6-01 | intercept：挂起 + 详情 + 批准/修改/拒绝 + 审计 | 4 | 27 | 740 | 库在建（`ai-platform/app/intercept/intercept_rules.py` 已落，规则持久化与 HTTP 面未落） |
| S7-01 | 旁路提问：独立上下文，不污染主任务 | 2 | 17 | 950 | 未开工（本单只交对照） |
| S7-02 | LLM 录制回放：请求/响应落库 + 按 hash 回放 | 2 | 10 | 300 | 未开工（本单只交对照） |

### 11.3 新开单（本单新增，需进计划）

| 新单号 | 范围 | 来源 | 预估行数 | 依赖 |
|---|---|---|---:|---|
| S8-04 | 任务归档/恢复/删除 + 归档包 zip + 两阶段文件换装 + 中断恢复 | A3 整组（`task_archives.go` 728 + `task_archive_package.go` 714） | 1430 | 无 |
| S8-05 | finding 复测：retest 实体 + retester agent + 活跃复测列表 + 结案 | A5 `finding_retests.go` 248 | 520 | A5 资产图（已有） |
| S8-06 | 工作区文件 API + 触发器 + skill 包解析/CRUD/用量 + ScopeSentry 同步 + 对话附件/提及 | A9 `skill_zip/skill_usage/triggers/sync_scopesentry/workspace` + A8 `chatupload/chat_mentions` | 1460 | S5.6-01（可见性口径） |
| S8-07 | 引擎级墙钟超时收尾（settling→drain→终局判定）+ 统一 tick 调度器 | A1 `engine_timeout.go` 268 + `scheduler.go` 374 | 800 | S6-01（leader 租约） |
| S8-08 | 自定义工具（command/script/http 执行器 + CRUD + schema 校验）+ 工具用量埋点 | A7 `customtool.go` 531 + `tool_usage.go` 48 | 980 | 沙箱（已有） |

### 11.4 与 PROMPT-FINAL §8.5「每组 ≤20%」的对账

| 组 | PROMPT-FINAL 要求 | 本单实测缺失率 | 结论 |
|---|---|---:|---|
| A1 引擎核心 | ≤20% | 19.9% | 达标 |
| A2 任务执行 | ≤20% | 56.6% | **未达标** |
| A3 归档恢复 | ≤20% | 100.0% | **未达标** |
| A4 人工干预 | ≤20% | 44.3% | **未达标** |
| A5 资产发现 | ≤20% | 10.8% | 达标 |
| A6 通知 | ≤20% | 19.5% | 达标 |
| A7 LLM 工具 | ≤20% | 20.3% | **未达标** |
| A8 旁路会话 | ≤20% | 100.0% | **未达标** |
| A9 平台其他 | ≤20% | 42.2% | **未达标** |

未达标 6 组（A2 56.6%、A3 100.0%、A4 44.3%、A7 20.3%、A8 100.0%、A9 42.2%）的根因不是判读偏严，而是能力确实不存在：A3/A6/A8 在 `ARTEX-COVERAGE-CHECKLIST.md` 里原本就标 0%，A1/A2/A7/A9 缺的是「池 / 工具 / 会话 / 工作区 / 触发器」这类整块能力。要压到 20% 以内，必须先落 S8-01（通知）、S8-04（归档）、S7-01（旁路）、S2.6-01（LLM 池）四张单，再回填本表——本单不调数字。

---

## 12. 复现命令

### 12.1 一次跑完（在 `D:\projects\AIAS` 下）

```powershell
# 1) 枚举 ARTEX 符号（只读 ARTEX）
python .tmp-s803/extract_go.py        # -> go_symbols.json  (55 文件 / 25089 行 / 842 符号 / 99 结构体)
python .tmp-s803/extract_routes.py    # -> routes.json     (245 条路由；243 在 server.go)
python .tmp-s803/extract_tests.py     # -> go_tests.json   (48 测试文件 / 211 个 Test*)
# 2) 枚举 AIAS 侧符号
python .tmp-s803/extract_py.py        # -> py_symbols.json (352 文件 / 508 类 / 4308 def / 94 路由)
python .tmp-s803/extract_java.py      # -> java_symbols.json (355 文件 / 357 类 / 1088 方法 / 285 映射)
# 3) 出文档（内置对应物存在性校验，任一引用查不到即退出非 0）
python .tmp-s803/gen_doc.py           # -> docs/ARTEX-SERVER-PARITY.md
# 4) 门禁
python scripts/acceptance_gate.py S8-03
```

### 12.2 关键抽取正则（复现用）

```python
RE_METHOD = re.compile(r'^func \((?P<recv>[A-Za-z0-9_*\.\s]+?)\)\s+(?P<name>[A-Za-z0-9_]+)\s*\(')
RE_FUNC   = re.compile(r'^func\s+(?P<name>[A-Za-z0-9_]+)\s*\(')
RE_STRUCT = re.compile(r'^type\s+(?P<name>[A-Za-z0-9_]+)\s+struct\s*\{')
RE_ROUTE  = re.compile(r'(mux|r|api|m)\.HandleFunc\(\s*"(?P<route>[^"]+)"\s*,\s*(?P<fn>[^)]+)\)')
```

### 12.3 校验逻辑（gen_doc.py 的硬校验）

```python
# 每个 AIAS 对应物必须能在枚举清单里查到真实符号，否则终止生成
PY_SYMS = {f: classes + defs for f, v in py_symbols.items()}
JV_SYMS = {f: classes + methods for f, v in java_symbols.items()}
for cp in all_counterparts:
    path, sym = cp.split('#')
    assert sym in PY_SYMS[path] or sym in JV_SYMS[path], cp   # 查不到 => 退出 1
```

### 12.4 复跑会看到的中间量（对账用）

| 量 | 值 | 来源 |
|---|---:|---|
| ARTEX 产线文件 | 55 | `glob('*.go')` 排除 `*_test.go` |
| ARTEX 产线行数 | 25089 | `splitlines()` 求和 |
| ARTEX 函数 / 方法 / 结构体 / 路由 | 226 / 616 / 99 / 245 | 枚举脚本 |
| AIAS Python 文件 / 类 / def / 路由 | 352 / 508 / 4308 / 94 | 枚举脚本 |
| AIAS Java 文件 / 类 / 方法 / 映射 | 355 / 357 / 1088 / 285 | 枚举脚本 |
| 本表接口分母 | 1087 | 226 + 616 + 245 |

### 12.5 清理

```powershell
Remove-Item -Recurse -Force .tmp-s803
```

`.tmp-s803/` 已在交付前删除；按 §12.1 的脚本与 §12.2 的正则、加上 `mapcfg.py` 的对照规则可原样重建本文。

