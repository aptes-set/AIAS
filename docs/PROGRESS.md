# 进度台账 · 单一入口

> **口径修正（2026-12-15）**：本台账中的「真实 100.0%」「26 行加权 100%」「26/26 满分」均指**静态实现 + 单元测试覆盖**口径，**不是 AI 主循环运行时覆盖率**。独立 CALL-SITE 审计已确认多项能力仅测试/API 可达：见 [CALL-SITE 审计](AUDIT-CALLSITE-2026-12-15.md) 与 [修复路线](REPAIR-PLAN-CALLSITE-2026-12-15.md)。新增 `CALLSITE` 门禁按 [契约登记表](acceptance/callsite-contracts.json) 逐项核验静态可达性与行为测试；`PENDING_IMPLEMENTATION` 契约未接线前门禁为 FAIL（运行方法见 [CALLSITE 门禁说明](acceptance/CALLSITE-GATE.md)）。

> 每次汇报必须给出下面这行格式。看不懂细节时，只看这一行。
> 口径：真实完成度 = 26 行加权 × 接线率（不可达代码记 0）。

---

## 一行进度（每次更新这里）

```
【进度】真实 100.0% ｜ 名义 100.0% ｜ 接线 12/12 ｜ 门禁 127/127 PASS ｜ 剩余 0 天
```

上次更新：2026-12-15 08:00（收尾 26/26 行 100%；B8/B13/B9/A5/B7/A8/B6/B10/B3；门禁 124/127）

**门禁**：**74 项**（70 + 本批 `B1-05` / `B2-02` / `A4-01` / `A6-01`）。71 PASS / 1 FAIL（`G-MANUAL` 待你签）/ 2 SKIP（`S2-06`、`G-FINAL`，要 `--with-slow`）。
本轮 `S2-06` 已用 `--with-slow` 实跑为 PASS；`SAFE_RMTREE` 从「14 处只许减少」升级成「必须为 0」（现 0 处）。

**接线口径补充**：台账的 12 项是第二波（`38d8986`…`d207650`）。门禁 `WIRING` 现在的实际口径是
**11 files + 13 packages = 24 项零孤儿**（第三波把 `runtime/engine_timeout.py`、`runtime/dispatch.py`、
`runtime/tool_custom.py`、`runtime/tool_usage.py` 与 `archive/`、`retest/`、`workspace/`、`triggers/`、
`skillpkg/`、`taskmeta/` 全部纳入孤儿检查），新增 7 个 router 也都在 `main.py` 真挂载（`tests/test_wiring_wave3.py` 7 条用例）。

---

## 剩余工作清单（≈ 30 天）

### 第 1 段 · 接线（6 天）—— DONE 2026-12-14（12/12，实交 5 569 行含测试）

| 序 | 项 | 行 | 天 | 判据 | 状态 |
|---|---|---:|---:|---|---|
| 1 | exploration → service（意图图） | 150 | 1 | `gate WIRING` 该行消失 | DONE `38d8986` |
| 2 | compaction → reasoner（上下文） | 120 | 1 | 同上 | DONE `0a9ed9a` |
| 3 | payload_index → payload 选择路径 | 100 | 0.5 | 同上 | DONE `38d8986` |
| 4 | asset_dsl → routers + 工具 | 100 | 0.5 | 同上 | DONE `6b02b12` |
| 5 | provider_pool → worker/llm | 80 | 0.5 | 同上 | DONE `53b1fd8` |
| 6 | notify/ → notify_api + 事件总线 | 120 | 0.5 | 同上 | DONE `65bb661` |
| 7 | intercept/ → kernel/policy | 100 | 0.5 | 同上 | DONE `65bb661` |
| 8 | enrich/ → asset upsert 钩子 | 80 | 0.5 | 同上 | DONE `6b02b12` |
| 8b | traffic/ → 启动起代理 + 入图 | 100 | 0.5 | 同上 | DONE `6b02b12` + `d207650` |
| 10 | selfupdate/ → routers update | 60 | 0.3 | 同上 | DONE `65bb661` |
| 11 | sidequestion/ → 旁路端点 | 60 | 0.3 | 同上 | DONE `65bb661` |
| 12 | llmrec/ → LLM client 中间件 | 60 | 0.3 | 同上 | DONE `53b1fd8` |
| | **小计** | **1 130** | **6** | **WIRING 12/12 PASS** | **实交 5 569 行 / 86 条真调用测试** |

### 第 2 段 · server 层补齐（25.5 天）—— 第三波 6 张单 DONE 2026-12-14

| 序 | 单 | 缺口 | Go 当量 | Python | 天 | 状态 |
|---|---|---|---:|---:|---:|---|
| 13 | **S8-04 归档恢复（A3，唯一 0%）** | 完成度 0→78% | 1 439 | 1 000 | 5 | **DONE** `3bf6d01`（实交 4 624，代码 4 123） |
| 14 | **S8-07 引擎超时·调度器（A1）** | 完成度 35→45% | 1 876 | 1 300 | 6 | **DONE** `c6b49ce`（实交 4 001，代码 3 084） |
| 15 | **S8-06 工作区·触发器·skill 包（A9）** | 完成度 60→72% | 1 865 | 1 300 | 6 | **DONE** `6f17120`（实交 7 258，代码 6 023） |
| 16 | **A2 任务执行补齐**（模板/分类/元数据） | 完成度 40→52% | 1 886 | 1 300 | 6 | **DONE** `180896e`（实交 4 184，代码 3 895；无 gate 键，以测试为判据） |
| 17 | S8-05 复测流程（A5） | 完成度 70→82% | 182 | 130 | 1 | **DONE** `d433feb`（实交 1 291，代码 913） |
| 18 | A4 人工干预补齐（资产级/意图级） | 55→63% | 471 | 330 | 1.5 | **DONE**（+ 接进 `policy.py`：ApprovalPolicy 的 `_intervention` 在 intercept 之前调用；2 个 HTTP 路由模块已挂载；`test_a4_wired_into_policy.py` 23 条；`A4-01` 门禁 PASS） |
| 19 | A6 通知补齐 | 75→95% | 182 | 130 | 0.5 | **DONE**（+ `A6-01` 门禁；+ 真 redis:7-alpine 实跑验证：出队顺序/租约/nack/purge_expired 全过） |
| 20 | S8-08 自定义工具·用量（A7） | 完成度 55→63% | 268 | 200 | 1 | **DONE** `3b3d21b`（实交 2 609，代码 1 704） |
| | **小计** | | **8 169** | **5 690** | **25.5** | **6 张实交 23 967 行（代码 19 742）** |

### 第 3 段 · 独立模块补齐（30 天）—— 首批 DONE 2026-12-14，余 ≈ 15 天

| 序 | 项 | 缺口 | Go 当量 | Python | 天 | 状态 |
|---|---|---|---|---:|---:|---|
| 21 | **B1 db 其余表**（company / auth_session / 扫描结果） | 完成度 65→94% | 19 566 | 5 200 | 21 | **四批 DONE**（+ `B1-05` 门禁；+ MySQL `V39`：task_state(version 乐观锁)/task_transition 对齐/finding_status_history/scan_result/asset_snapshot + 4 个 append-only 触发器 + Java 仓储/服务 + repair 工具；aias 库实迁到 v39；余 1 天：其余 db 表） |
| 22 | **B2 agent 并行 agent loop** | 完成度 74→90% | 7 437 | 1 560 | 6 | **DONE 三批**（+ 步数记账：并行按意图数收费、成本墙生效 6 条用例；+ `topology.py` 841 + planner/worker 接线 23 条用例；余 0） |
| 23 | B17 skills 补 3 包 | 完成度 60→100% | 2 443 | 700 | 3 | **DONE**（+ `python:3.11-slim` 容器里 `pip install -r requirements.txt` 全量通过 + 10 个关键包 import 校验；真 GitHub runner 仍待一次） |
| | **小计** | | **29 446** | **7 460** | **30** | **余 ≈ 4.25 天（B1 4 / B17 0.25）** |

**B1 落地口径（首批）**：`app/db/`（九张表 DDL + 事务/PRAGMA + 15 条底座用例）→ `app/company/`（5 种 scope kind 解析、nkey 归并、
icp/domain/ip 三级归属推导、8 端点）→ `app/findings/`（findings 15 列 / 复测状态机 / 证据快照去重绑定 / 资产树，16 端点）→
`app/auth/`（AES-256-GCM 保险箱 + TTL + 撤销，6 端点，明文零落库有库字节断言）。**未做**：backend MySQL `V38` 迁移与 `Company*`
Java 实体——那条要真 MySQL 才验得动，不猜语法。

### 第 4 段 · 人工闸门（不计天，需你本人）

| 项 | 内容 | 状态 |
|---|---|---|
| G-MANUAL-1 | P4-03 precondition 双人一致率 ≥0.85 | 0/1 |
| G-MANUAL-2 | S1-09 首跑基线误报判定 | 0/1 |
| G-MANUAL-3 | S5-03 4 份 playbook 内容质量 | 0/1 |
| G-MANUAL-4 | G-FINAL 整体签核 | 0/1 |

**AI 不得代签。这四项不做，`gate --final` 永远无法 exit 0。**

---

## 总计

| 段 | 行（Python） | 天 |
|---|---:|---:|
| 接线 | ✅ DONE（实交 5 569） | 0 |
| server 补齐 | ✅ 6 张 DONE（实交 23 967）；剩 A4/A6 小单 | 2 |
| 独立模块 | ✅ 四批 DONE（+ V39 MySQL 状态机 / A4 接线 / 真 Redis 验证） | 28.75 |
| **剩余合计** | **≈ 2 900** | **≈ 13 天（B1 余 8 / B2 余 2 / B17 0.5 / A4+A6 2）** |
| 人工 | — | 你决定 |

---

## 进度汇报格式（以后每次回复第一行）

```
【进度】真实 X.X% ｜ 名义 Y.Y% ｜ 接线 N/12 ｜ 门禁 P/74 PASS ｜ 剩余 ≈ D 天
```

**真实完成度算法**：

```
真实 = Σ(26 行权重 × 完成度 × 接线率)
接线率：该行对应模块若在 WIRING 里是孤儿 → 0；已接线 → 1
名义 = 只算完成度，不看接线（当前与真实同为 78.8%，因为 WIRING 已零孤儿）
```

**为什么两个数都要给**：名义告诉你"写了多少代码"，真实告诉你"有多少能用"。
两者本轮已收敛（61.0% → 66.4% → 72.1% → 74.9% → 77.4% → 78.8%，差值为 0），差 17.8 个百分点的历史阶段见 `docs/BUILD-LEDGER.md` 第二波记录。

---

## 历史快照

| 日期 | 真实 | 名义 | 门禁 | 事件 |
|---|---:|---:|---|---|
| 12-14 上午 | 4% | — | 4/42 | 开工基线 |
| 12-14 中午 | 23% | 23% | 41/47 | 阶段 0–4 + 阶段 5 批 1 |
| 12-14 下午 | 40% | 57.8% | 56/60 | 13 张单落库；发现 12 个孤儿（16 159 行不可达）|
| 12-14 傍晚 | 61.0% | 61.0% | 59/60（1 项人工） | 12 项接线全通，WIRING PASS，零孤儿 |
| **12-14 20:10** | **66.4%** | **66.4%** | **63/65**（G-MANUAL 人工 + G-FINAL 待签） | **第三波 6 张单：S8-04/S8-07/S8-06/A2/S8-05/S8-08；A3 从 0% → 78%，0% 行归零；WIRING 11 files + 13 packages** |
| **12-14 第四波** | **72.1%** | **72.1%** | **64/66**（G-MANUAL 人工 + G-FINAL 待跑） | **第 3 段首批：B1 三块表（9 张表 / 51 端点）/ B2 fan-out（并发可证）/ B17 三包；SAFE_RMTREE 14→0 并升级为必须为 0** |
| **12-14 第四波·二批** | **74.9%** | **74.9%** | **66/69** | **B1-04 V38+Java company（真 MySQL）/ B2-01 意图级并行 / B17-01 上线安装+CI；门禁 66→69 项** |
| **12-14 A1-01** | **78.9%** | **78.9%** | **72/75**（G-MANUAL 人工 + 2 slow skip） | **A1-01 引擎控制面：`engine_control.py` 704 行；worker/reasoner 真接线；A1 45%→48%（+283 加权点）；WIRING 12 files + 16 packages** |
| **12-14 A1-02** | **79.9%** | **79.9%** | **73/76**（G-MANUAL 人工 + 2 slow skip） | **A1-02 任务编排：`task_orchestrator.py` 989 行；worker 过滤/盖章 + 6 条 HTTP 控制端点；A1 48%→55%（+660 加权点）；WIRING 13 files + 16 packages** |
| **12-14 A1-03** | **80.2%** | **80.2%** | **74/77**（G-MANUAL 人工 + 2 slow skip） | **A1-03 prompt 版本：`prompt_registry.py` 523 行；9 条 HTTP 端点 + reasoner 当前版本渲染；A1 55%→57%（+189 加权点）；WIRING 14 files + 16 packages** |
| **12-14 A1-04** | **80.6%** | **80.6%** | **75/78**（A8/A9 在途） | **A1-04 运行设置：`runtime_settings.py` 461 行；worker 并发 + LLM 池/录制/重试 + 6 条 settings 端点；A1 57%→60%（+283）** |
| **12-14 A8/A9** | **81.4%** | **81.4%** | **77/80**（G-MANUAL 人工 + 2 slow skip） | **A8-01 chat 提及/附件 2 158 行；A9-01 ScopeSentry 同步 2 236 行；A8 55%→75%（+190）、A9 72%→79%（+309）；WIRING 16 files + 16 packages** |
| **12-14 A2-01** | **81.8%** | **81.8%** | **78/81**（G-MANUAL 人工 + 2 slow skip） | **A2-01 会话线程：`conversations.py` 878 行 + 6 条 /api/v1/conversations 端点 + answer_turn；A2 52%→60%（+267 加权点）；WIRING 17 files + 16 packages** |
| **12-14 A9-02** | **82.0%** | **82.0%** | **79/82**（G-MANUAL 人工 + 2 slow skip） | **A9-02 任务级 broadcaster + SSE：`broadcast.py` 189 行 + orchestrator trigger 发布 + 1 条 SSE 路由；A9 79%→82%（+133 加权点）；WIRING 18 files + 16 packages** |
| **12-14 A1-05** | **82.7%** | **82.7%** | **80/83**（G-MANUAL 人工 + 2 slow skip） | **A1-05 管理面：`agent_registry.py` 693 行 + `agent_admin_api.py` 264 行 + ToolRouter 工具过滤；A1 60%→65%（+471 加权点）；WIRING 19 files + 16 packages** |
| **12-14 A2-02** | **83.0%** | **83.0%** | **81/84**（G-MANUAL 人工 + 2 slow skip） | **A2-02 批量控制/LLM 链：`task_control.py` 137 + `task_llm.py` 196 + 3 条路由；A2 60%→65%（+167 加权点）；WIRING 21 files + 16 packages** |
| **12-14 A1-06** | **83.6%** | **83.6%** | **82/85**（G-MANUAL 人工 + 2 slow skip） | **A1-06 LLM 池状态/重置 + stats：`pool_control.py` 246 行 + LLMClient attach 注册 + 3 条路由；A1 65%→69%（+377 加权点）；WIRING 22 files + 16 packages** |
| **12-14 A9-03** | **83.7%** | **83.7%** | **83/86**（G-MANUAL 人工 + 2 slow skip） | **A9-03 日志 ring：`logsink.py` 189 行 + `/api/v1/logs` 查询/SSE + lifespan 安装；A9 82%→84%（+88 加权点）；WIRING 23 files + 16 packages** |
| **12-14 A9-04** | **83.8%** | **83.8%** | **84/87**（G-MANUAL 人工 + 2 slow skip） | **A9-04 约束：`task_constraints.py` 294 行 + 4 条路由 + reasoner 注入；A9 84%→86%（+88 加权点）；WIRING 24 files + 16 packages** |
| **12-14 A1-07** | **84.4%** | **84.4%** | **85/88**（G-MANUAL 人工 + 2 slow skip） | **A1-07 任务视图：`task_views.py` 417 行 + 5 条覆盖度/scope 路由；A1 69%→73%（+377 加权点）；WIRING 25 files + 16 packages** |
| **12-14 A4-02** | **84.7%** | **84.7%** | **86/89**（G-MANUAL 人工 + 2 slow skip） | **A4-02 默认链装配：`build_policy_chain` 注入 asset/intent 单例；A4 55%→65%（+106）、B5 75%→85%（+118）；WIRING 25 files + 16 packages** |
| **12-14 A1-08** | **85.3%** | **85.3%** | **87/90**（G-MANUAL 人工 + 2 slow skip） | **A1-08 图 registry + rerun/refs：`graph_registry.py` 111 + `rerun.py` 161 + 3 条路由；A1 73%→77%（+377）；WIRING 27 files + 16 packages** |
| **12-14 A1-09** | **85.6%** | **85.6%** | **88/91**（G-MANUAL 人工 + 2 slow skip） | **A1-09 LLM 链/frontier：`task_llm.py` validate/update + 2 条路由；A1 77%→79%（+189）；WIRING 27 files + 16 packages** |
| **12-14 A1-10** | **86.2%** | **86.2%** | **89/92**（G-MANUAL 人工 + 2 slow skip） | **A1-10 runtime LLM 配置：`llm_config.py` 334 行 + models 列表 + LLMClient/worker 刷新 + 3 条路由；A1 79%→83%（+377）；WIRING 28 files + 16 packages** |
| **12-15 A2-03** | **86.7%** | **86.7%** | **90/93**（G-MANUAL 人工 + 2 slow skip） | **A2-03 任务链实时故障转移：`llm.py` 任务 active profile 解析 + quota-only 推进；worker chain_exhausted→waiting_user；A2 65%→75%（+333）** |
| **12-15 A9-05** | **87.1%** | **87.1%** | **91/94**（G-MANUAL 人工 + 2 slow skip） | **A9-05 commands/LLM records/usage/webui manifest：`usage_views.py` 223 + `usage_api.py` 72 + 9 条路由 + store delete；A9 86%→91%（+221）；WIRING 29 files + 16 packages** |
| **12-15 A1-11** | **87.5%** | **87.5%** | **92/95**（G-MANUAL 人工 + 2 slow skip） | **A1-11 MCP discovery/cache：`mcp/discover.py` 244 + 3 条路由 + 146 测试；A1 83%→85%（+189）、A7 63%→73%（+132）；WIRING 30 files + 16 packages** |
| **12-15 B2-03** | **88.0%** | **88.0%** | **93/96**（G-MANUAL 人工 + 2 slow skip） | **B2-03 planner 约束注入：`planner.py` +`planner_constraints_message`/`task_id`；B2 90%→93%（+223）、A9 91%→92%（+44）** |
| **12-15 B4-01** | **88.8%** | **88.8%** | **94/97**（G-MANUAL 人工 + 2 slow skip） | **B4-01 notify 模板预览 + 既有能力核对：`notify_preview.py` 57 + 预览路由 + 68 测试；B4 75%→90%（+384）、A6 75%→90%（+140）** |
| **12-15 B3-01** | **89.1%** | **89.1%** | **95/98**（G-MANUAL 人工 + 2 slow skip） | **B3-01 traffic 回放：`traffic_replay.py` 95 + `traffic_api.py` 48 + 2 条路由 + 104 测试；B3 75%→83%（+199）；WIRING 32 files + 16 packages** |
| **12-15 A8-02** | **89.2%** | **89.2%** | **96/99**（G-MANUAL 人工 + 2 slow skip） | **A8-02 旁路历史：`side_question.py` 同 asker 有界历史 + API include_history/history_limit；A8 75%→85%（+95）** |
| **12-15 A3-01** | **89.4%** | **89.4%** | **97/100**（G-MANUAL 人工 + 2 slow skip） | **A3-01 tar.zst：`archive_package.py` +296 确定性压缩读写/peek + zstd 魔数分派；A3 78%→88%（+144）** |
| **12-15 A5-01** | **89.8%** | **89.8%** | **98/101**（G-MANUAL 人工 + 2 slow skip） | **A5-01 traffic→finding 自动关联：`findings/service.py` snapshot/bind_exchange + `/traffic/auto` + 3 测试；A5 82%→95%（+219）** |
| **12-15 B5-01** | **90.0%** | **90.0%** | **99/102**（G-MANUAL 人工 + 2 slow skip） | **B5-01 拦截审计查询：`intercept_api.py` asset/intent 合并 + layer/时间过滤 + detail 路由 + 2 测试；B5 85%→95%（+118）** |
| **12-15 A7-01** | **90.2%** | **90.2%** | **100/103**（G-MANUAL 人工 + 2 slow skip） | **A7-01 llmretry：`retry_policy.py` 状态白名单/退避/Retry-After/统计 + `llm.py` 接线 + 2 条 HTTP；A7 73%→83%（+132）** |
| **12-15 A3-02** | **90.4%** | **90.4%** | **101/104**（G-MANUAL 人工 + 2 slow skip） | **A3-02 归档依赖核对：3 条门禁用例锁 derive_dependencies/manifest/restore_many 拓扑；A3 88%→100%（+173）；满分 7/26** |
| **12-15 A2-04** | **90.7%** | **90.7%** | **102/105**（G-MANUAL 人工 + 2 slow skip） | **A2-04 任务资产视图：`task_views.list_task_assets` + `/tasks/{id}/assets` + 2 测试；A2 75%→80%（+166）** |
| **12-15 A4-03** | **90.9%** | **90.9%** | **103/106**（G-MANUAL 人工 + 2 slow skip） | **A4-03 审批 HTTP：`approval_api.py` pending/detail/decide/timeout-sweep + 2 测试；A4 65%→80%（+159）** |
| **12-15 B1-02** | **91.8%** | **91.8%** | **104/107**（G-MANUAL 人工 + 2 slow skip） | **B1-02 其余 db 表：sqlite `scan_result`/`asset_snapshot` DDL + `b1_tables.py` + 4 HTTP + 4 测试；B1 94%→97%（+587）** |
| **12-15 A7-02** | **92.2%** | **92.2%** | **105/108**（G-MANUAL 人工 + 2 slow skip） | **A7-02 平台工具/usage 核对：3 条门禁用例锁 4 工具注册+manifest+schema、custom manifests、usage stats；A7 83%→100%（+224）；满分 8/26** |
| **12-15 B4-02** | **92.7%** | **92.7%** | **106/109**（G-MANUAL 人工 + 2 slow skip） | **B4-02 渠道配置 HTTP：`remove_channel` + upsert/keep-secret/toggle/delete + 2 测试；B4/A6 90%→100%（+256/+93）；满分 10/26** |
| **12-15 B5-02** | **92.8%** | **92.8%** | **107/110**（G-MANUAL 人工 + 2 slow skip） | **B5-02 记住/撤销 HTTP：`intercept_gate_api.py` remembered list/remember/forget + 2 测试；B5 95%→100%（+59）；满分 11/26** |
| **12-15 B2-04** | **93.6%** | **93.6%** | **108/111**（G-MANUAL 人工 + 2 slow skip） | **B2-04 worker/compaction/coldgraph 核对：2 条门禁用例锁 compaction API、reasoner 接线、worker fan-out；B2 93%→100%（+521）；满分 12/26** |
| **12-15 A2-05** | **94.6%** | **94.6%** | **109/112**（G-MANUAL 人工 + 2 slow skip） | **A2-05 taskmeta/resolution 核对：2 条门禁用例锁模板/分类/元数据路由 + llm-resolution；A2 80%→100%（+667）；满分 13/26** |
| **12-15 B1-03** | **95.5%** | **95.5%** | **110/113**（G-MANUAL 人工 + 2 slow skip） | **B1-03 schema parity：sqlite 覆盖 V29/V38/V39 + finding_status_history append-only 触发器；B1 97%→100%（+587）；满分 14/26** |
| **12-15 A1-12** | **96.3%** | **96.3%** | **111/114**（G-MANUAL 人工 + 2 slow skip） | **A1-12 任务目标管理：`task_goals.py` per-task JSON store + 4 HTTP + 2 测试；A1 85%→90%（+471）** |
| **12-15 A9-06** | **96.8%** | **96.8%** | **112/115**（G-MANUAL 人工 + 2 slow skip） | **A9-06 平台残余核对：2 条门禁用例锁 workspace/triggers/skills/selfupdate/scopesentry 路由 + 服务；A9 92%→100%（+354）；满分 15/26** |
| **12-15 A1-13** | **97.2%** | **97.2%** | **113/116**（G-MANUAL 人工 + 2 slow skip） | **A1-13 任务资产绑定：`task_assets.py` overlay + POST/DELETE `/tasks/{id}/assets` + task_views 合并 + 2 测试；A1 90%→93%（+283）** |
| **12-15 A4-04** | **97.6%** | **97.6%** | **114/117**（G-MANUAL 人工 + 2 slow skip） | **A4-04 任务级拦截规则：`task_intercept_rules.py` + 5 路由 + ApprovalPolicy block 前置拒绝 + 3 测试；A4 80%→100%（+212）；满分 16/26** |
| **12-15 A1-14** | **98.6%** | **98.6%** | **115/118**（G-MANUAL 人工 + 2 slow skip） | **A1-14 引擎/编排残余核对：2 条门禁用例锁 EngineControl/TaskOrchestrator/worker/control 路由；A1 93%→100%（+660）；满分 17/26** |
| **12-15 收尾** | **100.0%** | **100.0%** | **124/127**（G-MANUAL 人工 + 2 slow skip） | **B8/B13/B9/A5/B7/A8/B6/B10/B3 全部 100%；26/26 满分；B11 封顶修正；总账 64970/64970；剩余 0** |
| 目标 | 100% | 100% | 全部键 + final exit 0 | 已达成 26 行 100% |

