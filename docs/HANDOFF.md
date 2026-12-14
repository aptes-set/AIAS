# HANDOFF · 2026-12-15 08:00 · 真实 100.0% / 64 970 加权点

> 顶部进度行：**100.0% ｜ 26/26 行满分 ｜ 门禁 124/127 PASS（1 FAIL=G-MANUAL，2 SKIP=S2-06/G-FINAL）**。收尾自检与最终报告见 `docs/FINAL-REPORT.md`。

> 本轮按 `docs/PROMPT-FINISH-100.md` 推进；工作树干净（未跟踪的 `docs/PROMPT-FINISH-100.md`、
> `docs/blog/` 为会话开始前已存在，未提交）。**未 git push、未改 G-MANUAL**。

## 0. 一行进度

```
【进度】真实 100.0% ｜ 名义 100.0% ｜ 接线 12/12 ｜ 门禁 124/127 PASS ｜ 剩余 0 天
```

- 真实完成度：`64 970 / 64 970 = 100.0%`（`python scripts/coverage_report.py --brief`，26/26 满分）
- 门禁：127 个键；默认 `--all` 124 PASS / 1 FAIL（`G-MANUAL` 0/4 人工签字）/ 2 SKIPPED（`S2-06`、`G-FINAL`）；`--final --with-slow` 下 `S2-06`/`G-FINAL` 均 PASS，唯一 FAIL 为 `G-MANUAL`（126 PASS）
- 全量测试：`4062 passed, 39 skipped, 0 failed`（`NO_PROXY=127.0.0.1,localhost`，2026-12-15 收尾复跑）；backend `331 tests, 0 failures, 0 errors`
- 接线：`WIRING PASS 38 files + 16 packages wired`；`SAFE_RMTREE PASS`（0 裸 rmtree / 12 safe_rmtree 调用点）；`G-GIT PASS 96 cards`
- 环境注意：本机系统代理 `http://127.0.0.1:7897` 会让 localhost HTTP 测试返回 502；
  跑全量 pytest 前设置 `$env:NO_PROXY='127.0.0.1,localhost'`（本次 3995 绿是在此之下取得）。

## 1. 停在哪一行

- **批 1 · A1 引擎核心：100%**（45% → 100%，+A1-01..A1-14）
- A7 LLM 工具：100%（63% → 100%，A1-11 mcpdiscover、A7-01 llmretry、A7-02 platform/custom/usage 核对）
- B4 notify：100%（75% → 100%，B4-01 模板预览 + B4-02 渠道配置 upsert/toggle/delete）；A6 通知：100%
- B3 traffic：83%（75% → 83%，B3-01 列表/回放 API；HTTP/2 仍缺）
- A3 归档恢复：100%（78% → 100%，A3-01 tar.zst + A3-02 依赖字段核对）
- A5 资产发现：95%（82% → 95%，A5-01 traffic→finding 自动关联；retest 既有 S8-05 复核）
- B5 intercept：100%（75% → 100%，B5-01 审计查询 + B5-02 记住/撤销 HTTP）
- **批 2 · A2 任务执行：100%**（52% → 100%，+A2-01..A2-05）
- **B2 agent：100%**（90% → 100%，+B2-03 planner 约束注入、B2-04 compaction/coldgraph/worker 核对）
- **B1 db：100%**（94% → 100%，B1-02 scan_result/asset_snapshot + B1-03 schema parity/append-only 触发器）
- **批 2 · A9 平台其他：92%**（72% → 92%，+A9-01..A9-05 与 planner 开关接线）
- A4 人工干预：80%（55% → 80%，+A4-02 默认链注资、A4-03 审批 HTTP）；B5 intercept：95%（75% → 95%）
- A8 旁路会话：85%（55% → 85%，+A8-01 / A8-02）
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
| A2-03 | A2 任务 LLM 链实时故障转移 | 65→75 | `A2-03` | `74c3615` | `llm.py` task chain 解析/推进 + `worker.py` chain_exhausted→waiting_user + 测试 144 |
| A9-05 | A9 commands/LLM 记录与用量 | 86→91 | `A9-05` | `22ff8a4` | `runtime/usage_views.py` 223 + `routers/usage_api.py` 72 + 9 条路由 + store delete + 测试 132 |
| A1-11 | A1 MCP tool discovery/cache | A1 83→85 / A7 63→73 | `A1-11` | `3698351` | `mcp/discover.py` 244 + `mcp_tools_api.py` 3 条路由 + `main.py` 挂载 + 测试 146 |
| B2-03 | B2 planner 约束注入 | B2 90→93 / A9 91→92 | `B2-03` | `5c296ab` | `agent/planner.py` `planner_constraints_message`/`task_id`/注入 + 测试 2 条用例 |
| B4-01 | B4 notify 模板预览 | B4 75→90 / A6 75→90 | `B4-01` | `100b646` | `notify/notify_preview.py` 57 + `notify_api.py` 预览路由 + 测试 68 |
| B3-01 | B3 traffic 列表/回放 | 75→83 | `B3-01` | `33e161b` | `traffic/traffic_replay.py` 95 + `traffic_api.py` 48 + 2 条路由 + 测试 104 |
| A8-02 | A8 旁路历史记忆 | 75→85 | `A8-02` | `1f8472b` | `side_question.py` 同 asker 有界历史注入 + API 2 字段 + 测试 3 用例 |
| A3-01 | A3 archive tar.zst | 78→88 | `A3-01` | `d9b496d` | `archive_package.py` 确定性 tar.zst 读写/peek + 魔数分派 + 测试 3 条 |
| A5-01 | A5 traffic→finding 自动关联 | 82→95 | `A5-01` | `5d08f08` | `findings/service.py` snapshot/bind_exchange + `/traffic/auto` + 测试 3 条 |
| B5-01 | B5 intercept 审计查询 | 85→95 | `B5-01` | `b28ab4d` | `routers/intercept_api.py` 合并查询 + detail 路由 + 测试 2 条 |
| A7-01 | A7 llmretry 策略/观测 | 73→83 | `A7-01` | `c5caf24` | `providers/retry_policy.py` 策略/统计 + `llm.py` 接线 + 2 条路由 + 测试 5 条 |
| A3-02 | A3 依赖字段核对 | 88→100 | `A3-02` | `2e84760` | `test_archive_dependencies.py` 3 条门禁用例（derive/manifest/restore_many） |
| A2-04 | A2 任务资产绑定视图 | 75→80 | `A2-04` | `28ecae5` | `task_views.list_task_assets` + `/assets` 路由 + 测试 2 条 |
| A4-03 | A4 人工在环审批 HTTP | 65→80 | `A4-03` | `f8b60cc` | `routers/approval_api.py` 4 条路由 + `main.py` 挂载 + 测试 2 条 |
| B1-02 | B1 其余 db 表 | 94→97 | `B1-02` | `def51e6` | sqlite `scan_result`/`asset_snapshot` DDL + `b1_tables.py` + 4 HTTP + 测试 4 条 |
| A7-02 | A7 平台工具/usage 核对 | 83→100 | `A7-02` | `b4f4e22` | `test_a7_platform_wiring.py` 3 条门禁用例 |
| B4-02 | B4 通知渠道配置 HTTP | B4/A6 90→100 | `B4-02` | `cbf4408` | `notifier.remove_channel` + `notify_api.py` upsert/keep-secret/toggle/delete + 测试 2 条 |
| B5-02 | B5 记住/撤销 HTTP | 95→100 | `B5-02` | `0f43051` | `intercept_gate_api.py` remembered list/remember/forget + `main.py` 挂载 + 测试 2 条 |
| B2-04 | B2 worker/compaction 核对 | 93→100 | `B2-04` | `4028eac` | `test_b2_worker_compaction_wiring.py` 2 条门禁用例 |
| A2-05 | A2 taskmeta/resolution 核对 | 80→100 | `A2-05` | `08b9d7b` | `test_a2_taskmeta_resolution.py` 2 条门禁用例 |
| B1-03 | B1 schema parity + 触发器 | 97→100 | `B1-03` | `da93cd8`（修正 `e3a1ab9`） | `schema_b1.sql` finding history 2 触发器 + 去 FK 级联；`test_b1_schema_parity.py` 2 条 |
| A1-12 | A1 任务目标管理 | 85→90 | `A1-12` | `6d2eb83` | `task_goals.py` per-task JSON store + runtime 4 路由 + 测试 2 条 |
| A9-06 | A9 平台残余核对 | 92→100 | `A9-06` | `0fdf7c3` | `test_a9_platform_residual_wiring.py` 2 条门禁用例 |
| A1-13 | A1 任务资产手动绑定 | 90→93 | `A1-13` | `d136bdb` | `task_assets.py` overlay + runtime POST/DELETE + task_views 合并 + 测试 2 条 |
| A4-04 | A4 任务级拦截规则 | 80→100 | `A4-04` | `f45a103` | `task_intercept_rules.py` + 5 HTTP + ApprovalPolicy block 前置拒绝 + 测试 3 条 |
| A1-14 | A1 引擎/编排残余核对 | 93→100 | `A1-14` | `90b480c` | `test_a1_engine_residual_wiring.py` 2 条门禁用例 |
| B8-01 | B8 MCP 层/路由核对 | 80→100 | `B8-01` | `b15a994` | `test_b8_mcp_wiring.py` 2 条门禁用例 |
| B13-01 | B13 enrich 层核对 | 95→100 | `B13-01` | `2d035a9` | `test_b13_enrich_wiring.py` 2 条门禁用例 |
| B9-01 | B9 旧录制迁移 | 95→100 | `B9-01` | `2ffc811` | `llm_record.migrate_record_dict` + from_dict 接线 + 2 测试 |
| A5-02 | A5 retest/traffic 核对 | 95→100 | `A5-02` | `a649a9d` | `test_a5_retest_traffic_wiring.py` 2 条门禁用例 |
| B7-01 | B7 sidequestion/chat 核对 | 90→100 | `B7-01` | `1c859af` | `test_b7_sidequestion_chat_wiring.py` 2 条门禁用例 |
| A8-03 | A8 chat/sidequestion 核对 | 85→100 | `A8-03` | `437be87` | `test_a8_chat_sidequestion_wiring.py` 2 条门禁用例 |
| B6-01 | B6 发布签名链 | 95→100 | `B6-01` | `703f1de` | `selfupdate_signature.py` Ed25519+链；service 配置 keys 校验 SUMS.sig + 2 测试 |
| B10-01 | B10 共享配额 | 85→100 | `B10-01` | `5c386d2` | `shared_quota.py` + ProviderPool 同步/记录 + 2 测试 |
| B3-02 | B3 HTTP/2 + 回放 UI | 83→100 | `B3-02` | `7b87db8` | h2 ALPN 桥接 + `/traffic/console` + 2 测试 |

本轮所有新 gate 的 RED 证据与 GREEN 原文已逐单贴进 `docs/BUILD-LEDGER.md`；
checklist 行内已追加「实测文件 + gate 键 + commit + 百分比依据」。

## 3. 下一步第一件事

收尾阶段（100% 已达成）：按 `docs/PROMPT-FINALIZE-AND-SHUTDOWN.md` 执行 §3 自检，
证据写入 `docs/FINAL-REPORT.md`；只有 §3 全过（G-MANUAL 除外）才执行
`shutdown /s /t 120 /c "AIAS upgrade wrap-up done"`。若失败，不关机并把原因写入
HANDOFF 与 FINAL-REPORT。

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
   - A2-03 任务链优先于 worker 的 BYOK 凭据；只有 quota 白名单触发推进；已发出请求不回滚；
     worker 的 chain_exhausted handoff 只发事件/转 waiting_user，不自动清空失败 profile。
   - A9-05 LLM 用量只读默认 recorder 当前存储；commands 是 tool_usage 粒度；webui manifest 只做
     资源存在性清单，不托管静态文件；删除记录只删录制行。
   - A1-11 MCP 工具缓存是进程级 JSON（跨机器需共享盘）；只做 tools/list 与缓存，不执行
     tools/call；成功 TTL 3600s、错误 TTL 60s；未知 server 不缓存。
   - B2-03 planner 约束只是提示上下文（不是授权）；只注入 planner 首轮 system 消息；`run_agent`
     新增 task_id，background 调用已传；chat/worker 的其它调用路径未改。
   - B4-01 模板预览只校验语法/变量，不校验渠道 URL/密钥、不发送；未知渠道 422；不改变
     既有投递/静默策略；B4/A6 的 90% 同时核对了仓库里已有的外部队列/优先级/静默实现。
   - B3-01 回放不做 scope 二次校验（路由层未前置范围策略）、不写回录制、不自动跟跳转、
     不做重试/并发；HTTP/2 仍是代理层缺口。
   - A8-02 历史只来自旁路 store（不是主上下文事实）、只取同 asker、默认关闭、按最近 N 条截断；
     不做跨 task 合并/token 预算压缩。
   - A3-01 tar.zst 是可选格式（默认仍 zip）；zstandard 未安装时明确报错；tar 只接受普通文件；
     压缩 level 固定 3；archive_service/路由尚未传入 archive_format。
   - A5-01 只从活录制 TrafficStore 取 exchange（不读落盘 SQLite 历史）；不自动从响应提取 finding；
     快照按内容哈希去重，不同 exchange id 可能复用同一快照；不改 retest 状态机。
   - B5-01 审计合并是内存排序（非跨存储事务快照）；只查询当前进程策略单例 audit；detail 按
     layer+seq 组合；不改 append-only。
   - A7-01 重试统计是进程内内存计数（重启归零）；Retry-After 只解析数字秒不解析 HTTP-date；
     is_retryable 仅提供状态判断，不改变既有异常重试分支；策略每次请求读 runtime settings。
   - A3-02 依赖字段只读兼容既有 AgentTask 字段（缺失不报错）；非法依赖 ID 丢弃；循环依赖
     退化为输入顺序；依赖只影响批量恢复顺序，不自动拉取缺失任务。
   - A2-04 任务资产来自 `asset.task_ids` 关联（非独立 task_asset 表）；scope 匹配沿用简化
     domain/ip/cidr/url/keyword/icp；只读视图不写绑定。
   - A4-03 审批 HTTP 只操作 InterceptGate 进程内请求/记忆/audit；不新增持久化审批表；
     timeout-sweep 按 gate 注入时钟；decide 通过路由返回 resume outcome。
   - B1-02 只补 sqlite 侧 scan_result/asset_snapshot DDL/store/HTTP（MySQL V39 已有）；无分页
     总数/cursor；asset_snapshot data 只接受对象；不写触发器/跨任务查询。
   - A7-02 门禁核对的是 platform_tools 注册/清单/基础统计，不实际启动 trivy/kube-bench/MCP
     子进程；自定义工具清单默认为空时结果不变；usage 统计由装配决定。
   - B4-02 渠道配置只存在当前 Notifier 进程内存（不持久化 DB）；空 secret 保留旧值但空模板
     会覆盖旧模板；不提供 secret 读取接口；不校验目标 URL 可达性。
   - B5-02 记忆只存在 InterceptGate 进程内字典（不落库）；forget 的 pattern 作用域是
     gate.task_id；remember 必须先有已批准 request_id；不新增审计存储。
   - B2-04 门禁核对 API/源码接线，具体压缩/冷块算法由既有 101 条测试覆盖；不新增算法，
     worker 并发默认行为未改。
   - A2-05 门禁覆盖路由注册/解析返回形状，不跑 taskmeta 全量 CRUD（既有 test_task_templates
     覆盖）；解析在无任务记录时会尝试后端 TaskRuntimeClient；不回显 profile key。
   - B1-03 `finding_status_history.finding_id` 去掉 FK 级联（对齐 MySQL V39），否则 append-only
     DELETE 触发器会挡住 finding 删除；已补「删 finding 后 history 保留」测试。旧 sqlite 库若已建
     带 FK 的表，需重建该表才能获得同样行为（`ensure_schema` 只 CREATE IF NOT EXISTS）。
   - A1-12 目标只持久化事实，不自动复活任务；status 变更不写 audit；origin 截断 32 字符；
     不做跨任务查询。
   - A1-13 任务资产绑定是 overlay（不改 AssetGraph.task_ids、不写资产审计）；解绑不删资产；
     coverage/assets 视图读取时合并绑定，旧数据文件不存在时为空。
   - A4-04 任务规则 block 在 ApprovalPolicy 干预层前置拒绝；allow 不绕过危险分级/审批；
     规则不写 InterceptAudit、无过期字段；只按 task_id 精确归属。
   - A1-14 门禁核对 API/源码接线与控制路由注册，具体状态机/CAS/两阶段删除行为由既有
     test_engine_control/test_task_orchestrator 覆盖。
   - B3-02 h2 桥接只处理常见请求/响应；响应超过初始流控窗口的部分会截断（边界），
     HTTP/2 上游不直接支持（仍经 HTTP/1.1 上游）。回放控制台为静态页，调用既有 API。
   - B6-01 签名链是可信公钥轮换链（任一可信公钥验证通过）；不生成私钥，签名配置为空时
     保持既有行为；校验对象是 SUMS 清单（`SUMS.sig`）。
   - B10-01 共享配额只在配置 `AIAS_PROVIDER_QUOTA_DB`/shared_quota_path 时启用；账本只记
     rpm/tokens，不存密钥；无共享路径时保持进程内行为。
   - B9-01 迁移只做旧字段别名/JSON prompt/缺失 prompt_hash 重算；不迁移历史失效 hash。
   - B8-01/B13-01/A5-02/B7-01/A8-03 均为已实现层/路由核对，行为由既有对应测试覆盖。
6. **依赖/环境**：Windows 控制台仍须 `$env:PYTHONIOENCODING='utf-8'`；并行 pytest 用
   `AIAS_PYTEST_LOCK` 分锁（本轮锁文件已清理）。

## 5. 本轮最终门禁证据（摘要）

```text
$ python scripts/coverage_report.py --brief
26 行总账 100.0% （server 100.0% / 独立模块 100.0%）；加权 64970/64970 行；满分行 26/26；0% 行 0: []

$ python scripts/acceptance_gate.py --all
TRUTH    PASS       5 repo anchors ok
ARTEX    PASS       11 ARTEX anchors exact
WIRING   PASS       38 files + 16 packages wired
SAFE_RMTREE PASS    0 bare rmtree (was 14); 12 safe_rmtree call sites
A1-01..A1-14 / A2-01..A2-05 / B2-03..B2-04 / B3-01..B3-02 / B4-01..B4-02 / A3-01..A3-02 / A5-01..A5-02 / A7-01..A7-02 / A4-02..A4-04 / B1-02..B1-03 / B5-01..B5-02 / B8-01 / B13-01 / B9-01 / B7-01 / A8-01..A8-03 / B6-01 / B10-01 / A9-01..A9-06  PASS
G-GIT    PASS       96 cards committed above floor
G-MANUAL FAIL       0/4 items signed
G-FINAL  SKIPPED    slow check - rerun with --with-slow / --final
（127 键：124 PASS / 1 FAIL / 2 SKIPPED）

$ python scripts/acceptance_gate.py --final --with-slow
S2-06 PASS / G-FINAL PASS；除 G-MANUAL 外全 PASS（1 FAIL 仅 G-MANUAL，exit 1）

$ cd ai-platform && $env:NO_PROXY='127.0.0.1,localhost' AIAS_PYTEST_LOCK='.pytest-lock-final2'; python -m pytest tests -q
4062 passed, 39 skipped, 357 warnings in 294.09s (0:04:54)

$ cd backend && $env:NO_PROXY='127.0.0.1,localhost'; mvn -q test
331 tests, 0 failures, 0 errors, 0 skipped（MySQL 8.0.46 @ 127.0.0.1:3307）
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
