# HANDOFF · 2026-12-14 23:45 · 真实 86.2% / 56 003 加权点

> 本轮按 `docs/PROMPT-FINISH-100.md` 推进；工作树干净（未跟踪的 `docs/PROMPT-FINISH-100.md`、
> `docs/blog/` 为会话开始前已存在，未提交）。**未 git push、未改 G-MANUAL**。

## 0. 一行进度

```
【进度】真实 86.2% ｜ 名义 86.2% ｜ 接线 12/12 ｜ 门禁 89/92 PASS ｜ 剩余 ≈ 14 天
```

- 真实完成度：`56 003 / 64 970 = 86.2%`（`python scripts/coverage_report.py --brief`）
- 门禁：92 个键；89 PASS / 1 FAIL（`G-MANUAL` 0/4 人工签字）/ 2 SKIPPED（`S2-06`、`G-FINAL` 需 `--with-slow`）
- 全量测试：`3967 passed, 39 skipped, 0 failed`（`cd ai-platform && python -m pytest tests -q`，2026-12-14）
- 接线：`WIRING PASS 28 files + 16 packages wired`；`SAFE_RMTREE PASS`（0 裸 rmtree / 12 safe_rmtree 调用点）

## 1. 停在哪一行

- **批 1 · A1 引擎核心：83%**（45% → 83%，+A1-01..A1-10；未清完，账面剩余 17% ≈ 1 600 加权点；剩余接口已与 A2/A9 重叠）
- **批 2 · A2 任务执行：65%**（52% → 65%，+A2-01 / A2-02；未清完）
- **批 2 · A9 平台其他：86%**（72% → 86%，+A9-01..A9-04；仍缺 commands/assembly/dto 等）
- A4 人工干预：65%（55% → 65%，+A4-02 默认策略链注资）；B5 intercept：85%（75% → 85%）
- A8 旁路会话：75%（55% → 75%，+A8-01）
- 其余行未动；`A3/A5/A6/A7/B1...` 的旧缺口仍是后续批次。

本轮停在 **A1 未清完、A2/A9 批 2 进行中**。没有半改名、语法错误或未提交源码改动。

## 2. 本轮 DONE（均带独立 commit / gate / 台账）

| 单 | 行 | 变化 | gate 键 | commit | 实交 |
|---|---|---|---:|---|---:|
| A1-01 | A1 引擎控制面 | 45→48 | `A1-01` | `4f31897` | `runtime/engine_control.py` 704 + 测试 219；worker/reasoner 接线 |
| A1-02 | A1 manager 任务编排 | 48→55 | `A1-02` | `6a8f156` | `runtime/task_orchestrator.py` 989 + 测试 369；worker + 6 条控制路由 |
| A1-03 | A1 prompt 版本 | 55→57 | `A1-03` | `3884553` | `runtime/prompt_registry.py` 523 + 测试 256；reasoner + 9 条 prompt 路由 |
| A1-04 | A1 运行设置/LLM 策略 | 57→60 | `A1-04` | `8d7ee34` | `runtime/runtime_settings.py` 461 + 测试 196；worker/LLM/6 条 settings 路由 |
| A1-05 | A1 管理面 | 60→65 | `A1-05` | `12e3d23` | `runtime/agent_registry.py` 693 + `agent_admin_api.py` 264 + ToolRouter 工具过滤 + 测试 300 |
| A1-06 | A1 LLM 池状态/重置 + stats | 65→69 | `A1-06` | `750ab8a` | `providers/pool_control.py` 246 + 测试 192；LLMClient attach 注册 + 3 条路由 |
| A2-01 | A2 会话线程 | 52→60 | `A2-01` | `b60f987`（follow-up `f71373a`） | `conversations.py` 878 + 路由 359 + 测试 670 |
| A2-02 | A2 批量控制/LLM 链 | 60→65 | `A2-02` | `b2e3826` | `runtime/task_control.py` 137 + `runtime/task_llm.py` 196 + 测试 220 + 3 条路由 |
| A8-01 | A8 chat 提及/附件 | 55→75 | `A8-01` | `774000e` | `chat_mentions.py` 647 + `chat_upload.py` 495 + chat 442 + 测试 622 |
| A9-01 | A9 ScopeSentry 同步 | 72→79 | `A9-01` | `a44f5bb` | `scopesentry.py` 1152 + 路由 198 + 测试 865 |
| A9-02 | A9 broadcaster+SSE | 79→82 | `A9-02` | `8e67b86` | `broadcast.py` 189 + 测试 151；orchestrator + SSE |
| A9-03 | A9 日志 ring + SSE | 82→84 | `A9-03` | `d1b42b1` | `logsink.py` 189 + `observability_api.py` 83 + 测试 122 |
| A9-04 | A9 操作约束 | 84→86 | `A9-04` | `cedfba4` | `runtime/task_constraints.py` 294 + 测试 183 + 4 条路由 + reasoner 注入 |
| A1-07 | A1 任务覆盖度/图/scope | 69→73 | `A1-07` | `a56d01a` | `runtime/task_views.py` 417 + 测试 144 + 5 条路由 |
| A4-02 | A4 默认策略链装配 | A4 55→65 / B5 75→85 | `A4-02` | `8cfd182` | `kernel/policy.py` `build_approval_policy` + 测试 63 |
| A1-08 | A1 图 registry + rerun/refs | 73→77 | `A1-08` | `4e9c319` | `runtime/graph_registry.py` 111 + `runtime/rerun.py` 161 + 测试 162 + 3 条路由 |
| A1-09 | A1 LLM 链更新 + frontier | 77→79 | `A1-09` | `5a6f740` | `task_llm.py` validate/update + 2 条路由 + 测试 3 用例 |
| A1-10 | A1 runtime LLM 配置/models | 79→83 | `A1-10` | `21faa3e` | `runtime/llm_config.py` 334 + 测试 178；`llm.py`/`worker.py` 刷新 + 3 条路由 |

本轮所有新 gate 的 RED 证据与 GREEN 原文已逐单贴进 `docs/BUILD-LEDGER.md`；
checklist 行内已追加「实测文件 + gate 键 + commit + 百分比依据」。

## 3. 下一步第一件事

A1 已到 83%，剩余接口与 A2/A9 重叠；按 §4 推进 **批 2**：开单 `A2-03`，把 task LLM 解析与
额度故障转移接进 worker/LLMClient 的每次请求异常路径。

1. 读 `docs/ARTEX-COVERAGE-CHECKLIST.md` A2 行与 `docs/ARTEX-PARITY-MATRIX.md` / `task_llm.go`；
2. 在 `LLMClient._completion()` 捕获到明确的额度耗尽错误（复用 `task_llm.is_quota_exhausted_error`）时，
   通过当前任务上下文（`app.kernel.context.task_context` / intent 上下文）找到 task_id，调用
   `task_llm.advance_task_llm_failover(task_orchestrator, task_id, failed_profile_id, reason)`；
   成功推进后刷新路由再试下一个 profile，耗尽时把 `chain_exhausted` 交给 worker 转人工/停止；
   普通 429/401/5xx/网络错误保持现有 provider 池重试，不换任务链；
3. 给 `LLMClient` 增加可注入的 task-context provider（默认从 kernel context 取），避免测试真调网络；
   新增 `tests/test_task_llm_live.py` 覆盖 quota→advance→next profile、non-quota→no rotation、
   chain exhausted→surface；路由/观测用 `GET /api/v1/runtime/tasks/{id}/llm-resolution`；
4. 先加 `A2-03` 到 `scripts/acceptance_gate.py`（CHECKS + PHASES["b"] + PHASES["final"]），
   跑 `--expect-red A2-03` 留红原文；实现 + 测试 + WIRING 零孤儿 + commit / 台账 / checklist / PROGRESS。

随后：`A9-05`（commands / assembly / dto / webui_embed）、`A1-11`（server_mgmt MCP tool discovery +
findings 导出），再进批 3 `B1 剩余 db 表 + B2 剩余`。

## 4. 未解决阻塞与注意项

1. **G-MANUAL 0/4**：P4-03 一致率 / S1-09 误报核 / S5-03 playbook 质量 / G-FINAL 总签核只有人能签。
   AI 不得代签；`MANUAL-SIGNOFF.md` 仍为空。`G-FINAL` 因人工未签必然不能 exit 0，这是设计。
2. **两个 slow 键**：`S2-06`、`G-FINAL` 在 `--all` 中显示 SKIPPED；全量 pytest 本轮已实跑绿，
   但本轮未重跑 `--with-slow` 的 G-FINAL。
3. **本轮未跑 `--expect-red` 的新键**：无；每张新单都先 RED 后实现。
4. **未跟踪文件**：`docs/PROMPT-FINISH-100.md`、`docs/blog/` 会话开始前就在工作区，本轮未改未提交。
5. **已记录的实现边界（不得在汇报里抹掉）**：
   - A1-01 的取消回调只登记/触发；HTTP 暂停经 engine_control 安装暂停屏障 + 取消回调，
     未接管任意 asyncio 任务强制中断。
   - A1-02 的暂停/排队控制缓存默认进程内；`AIAS_TASK_ORCHESTRATOR_DB` 才 SQLite 跨重启。
   - A1-03 prompt 模板支持 `{{Var}}` / `{{.Var}}`，没有实现 Go template 的 if/range 语法。
   - A1-04 `proxy_env()` 尚未注入所有工具子进程；全局代理只做设置/校验/脱敏与派生视图。
   - A1-05 LLM profile 的 api_key 以本机 JSON 明文保存、对外脱敏；MCP 只管理内置清单启停；
     工具启停只影响 `ToolRouter` 的 manifest 视图，不改变已缓存实例。
   - A1-06 池注册表以进程内 id(pool) 索引、强引用池对象；未做跨进程池状态汇总。
   - A2-02 任务链推进由 `POST /api/v1/runtime/tasks/{id}/llm-failover` 显式触发，尚未包进
     LLMClient 的每次请求异常回调；普通 429 仍走 provider 池自己的重试/冷却。
   - A8-01 上传是 raw body + `X-Filename`（仓库无 python-multipart）；单请求一个文件。
   - A9-01 不发 MCP `initialize`/不消费长连接 SSE 推送；app/ip 不参与后置公司重算。
   - A9-02/A9-03 SSE 用 200ms 短轮询线程安全队列；A9-03 日志 ring 是进程内、重启清空。
   - A9-04 约束只是提示上下文，不是授权；reasoner 当前只走 worker 注入开关。
   - A2-01 answer_turn 复用 RAG `app.services.chat.answer`，不是 ARTEX ChatAgent 工具循环；
     会话与任务图独立。
   - A1-07 只做 coverage/graph/scope；未做 assetRefs 与 rerunIntent（探索图进程级注册表留 A1-08）；
     scope 匹配是简化版（domain/ip/cidr/url/keyword/icp），未接公司级 scope 继承。
   - A4-02 只在 KERNEL_APPROVAL_ENABLED=1 时把 asset/intent 单例注入默认链；关闭时保持原四件套；
     两个策略自身仍为进程内规则/计数（重启清空）。
   - A1-08 graph registry 是进程内强引用；rerun 的 admission 失败回滚只尝试 CAS，不做队列重排；
     asset_refs 只看 ASSET 边，不追溯未连边的 anchor。
   - A1-09 frontier 只读 ExplorationGraph.frontier(limit)，无图 404；LLM 链更新只改链/active，
     不重排意图，也不触发模型重建。
   - A1-10 runtime LLM 配置只覆盖当前进程里新建/worker 持有的 LLMClient；已发出的请求不回滚；
     provider 构造没有完整 SDK 校验；models 网络失败返回 ok=false（HTTP 200）。
6. **依赖/环境**：Windows 控制台仍须 `$env:PYTHONIOENCODING='utf-8'`；并行 pytest 用
   `AIAS_PYTEST_LOCK` 分锁（本轮锁文件已清理）。

## 5. 本轮最终门禁证据（摘要）

```text
$ python scripts/coverage_report.py --brief
26 行总账 86.2% （server 78.3% / 独立模块 91.0%）；加权 56003/64970 行；满分行 6/26；0% 行 0: []

$ python scripts/acceptance_gate.py --all
TRUTH    PASS       5 repo anchors ok
ARTEX    PASS       11 ARTEX anchors exact
WIRING   PASS       28 files + 16 packages wired
SAFE_RMTREE PASS    0 bare rmtree (was 14); 12 safe_rmtree call sites
A1-01..A1-10 / A2-01 / A2-02 / A4-02 / A8-01 / A9-01..A9-04  PASS
G-GIT    PASS       61 cards committed above floor
G-MANUAL FAIL       0/4 items signed
G-FINAL  SKIPPED    slow check - rerun with --with-slow / --final
（92 键：89 PASS / 1 FAIL / 2 SKIPPED）

$ cd ai-platform && $env:AIAS_PYTEST_LOCK='.pytest-lock-full8'; python -m pytest tests -q
3967 passed, 39 skipped, 310 warnings in 292.09s (0:04:52)
```

## 6. 开工三步

```powershell
cd D:\projects\AIAS
$env:PYTHONIOENCODING='utf-8'
git status --short
python scripts/coverage_report.py --brief
python scripts/acceptance_gate.py --all
python scripts/acceptance_gate.py A1-01 A1-02 A1-03 A1-04 A1-05 A1-06 A2-01 A2-02 A8-01 A9-01 A9-02 A9-03 A9-04 WIRING
```
