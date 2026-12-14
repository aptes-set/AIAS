# ARTEX 全覆盖清单（唯一进度分母）

> **规则：分母是 `ARTEX-main/` 的目录结构，不是任何人的计划。**
> 26 行（server 拆成 9 组 + **17** 个独立模块）。任何一行不允许"不在计划里"。
> 完成度 = 判断值，理由必须写明。行数只用于加权，不作为完成度依据。
> 更新时间：2026-12-14
>
> **口径修正（2026-12-14 本节）**：原表 A1–A9 + B1–B16 = **25 行**，与"26 行"口径差 1 行——
> 缺的是 ARTEX `skills/`（3 个 skill 包、13 个 md、2 443 行），本轮补为 **B17**，26 行至此成立。
> 修正前后：40.3%（25 行 / 63 044 行）→ **40.8%（26 行 / 65 487 行）**，是口径补齐，不是刷分。

---

## A · server/（25 089 行 Go，拆 9 组）

| # | 组 | Go 行 | 内容 | AIAS 对应 | 完成度 | 理由 |
|---|---|---:|---|---|---:|---|
| A1 | 引擎核心 | 9 426 | server.go / server_mgmt / manager / engine / scheduler | `runtime/worker.py` `runtime/service.py` `runtime/scheduler.py` `runtime/intent_lease.py` | **35%** | +5：并行 intent 调度器（1 planner + N worker，峰值并发实测=3）与两级租约已落地；仍缺 manager 级任务编排、引擎超时（ARTEX engine_timeout 未对照） |
| A2 | 任务执行 | 3 333 | orchestration / conversations / task_llm / task_control / task_categories / task_templates / task_metadata / task_resolution / task_assets | `runtime/` `intent/` | **40%** | 未动：仍缺模板/分类/归档级元数据（S8-03 实测该组缺失率 56.6%） |
| A3 | 归档恢复 | 1 439 | task_archives / task_archive_package | **无** | **0%** | 未开工；S8-03 实测缺失率 100%，建议新开 S8-04 |
| A4 | 人工干预 | 1 063 | intercept / task_intercept / asset_intercept / intent_intervention | `app/intercept/`（1671 行）+ `kernel/policy.py` | **40%** | +20：参数级危险分级 / 挂起详情 / 批准·改参·拒绝 / 30 分钟超时 / 任务内记忆 / append-only 审计已建；**未接线进 `kernel/policy.py` 与 executor**，资产级与意图级干预仍缺 |
| A5 | 资产发现 | 1 689 | assets / finding_traffic / finding_retests / findings_groups / finding_workflow / finding_traffic_export | `asset_graph.py` `attack_matrix.py` `evidence_*` `traffic_extract.py` | **66%** | +6：矩阵账本（4 态/资产驱动/20% 预算）+ 流量 endpoint 入图（`task_source=traffic`）已通；仍缺 finding 复测流程（S8-05）与 traffic↔finding 关联 |
| A6 | 通知 | 934 | notify_api / notifier | `app/notify/`（3494 行） | **65%** | +65：五渠道 + 模板 + 投递租约（`claim_realtime_deliveries`）+ 退避重试 + 死信 + 静默窗 + 审计；缺 HTTP 路由层（S8-01 只交包，未挂 router） |
| A7 | LLM 工具 | 1 318 | llmpool / llmretry / platform_tools / customtool / mcpdiscover / tool_usage | `providers/provider_pool.py` `llmrec/` `mcp/` | **50%** | +10：provider 池（轮转/故障转移/配额排队）与 LLM 录制回放落地；缺 customtool / tool_usage 统计 / platform_tools（S8-08） |
| A8 | 旁路会话 | 950 | side_questions / chat_mentions / chatupload | `app/sidequestion/`（979 行） | **45%** | +45：旁路提问（独立上下文零污染）已建；缺 chat_mentions 提及与 chatupload 附件（S8-06） |
| A9 | 平台其他 | 4 420 | sync_scopesentry / update / workspace / auth / goals / engine_timeout / constraints / logsink / triggers / skill_zip / skill_usage / commands / broadcast / webui_embed / dto / assembly | `routers/` `services/` `selfupdate/`（1989 行） | **55%** | +5：自更新（检查/SHA256/冒烟/换装/回滚）落地；仍缺 ScopeSentry 同步、workspace、triggers、skill 打包/用量、约束 API |

## B · 独立模块（16 个）

| # | 模块 | Go 行 | 内容 | AIAS 对应 | 完成度 | 理由 |
|---|---|---:|---|---|---:|---|
| B1 | db | 19 566 | 资产/探索/状态机/会话/扫描结果/公司归并 | `asset_graph` `exploration` `asset_dsl` `evidence_schema` `attack_matrix` `intent_session` `intent_rollup` `optimistic` | **62%** | +2：矩阵账本状态表、intent 会话表、intent 级 token 账、CAS 版本写入落地；company / auth_session / 扫描结果表仍未对照 |
| B2 | agent | 7 437 | worker / planner / compaction / coldgraph / tools | `runtime/` `agent/` `runtime/scheduler.py` | **70%** | +20：**并行 agent loop 已做**（1 planner + N worker、CAS 抢意图、per-intent 上下文/租约/记账）；缺 planner 侧拓扑扩展策略与 agent 级重试预算 |
| B3 | traffic | 2 493 | 流量录制代理 + 端点提取 | `app/traffic/`（2616 行） | **70%** | +70：MITM 代理 + 自签 CA/动态证书 + 全量录制 + 归一化 + 端点/参数提取 + 入资产图 + task 隔离；缺 HTTP/2 帧级录制与 Web UI 回放 |
| B4 | notify | 2 561 | 通知渠道（邮件/webhook/IM）+ 投递租约 | `app/notify/`（3494 行） | **65%** | +65：五渠道 / 模板 / 租约自愈 / 退避 / 死信 / 静默窗 / 审计；缺 HTTP API 路由与外部队列后端（仅 memory+sqlite） |
| B5 | intercept | 1 178 | 拦截审批 + 详情 + 审计 | `app/intercept/`（1671 行） | **65%** | +65：规则分级 / 挂起 / 三选一（含改参）/ 超时转拒 / 记忆可撤销 / append-only 审计（sqlite 触发器）；缺 kernel 接线 |
| B6 | selfupdate | 952 | 自更新（下载/校验/换装/回滚） | `app/selfupdate/`（1989 行） | **90%** | +90：版本比较（semver+git describe）/ SHA256SUMS / 冒烟 / 原子换装 / 连败 3 次自动回滚 / `.failed` 留证；缺 HTTP 路由暴露三动作 |
| B7 | sidequestion | 758 | 旁路提问（独立上下文） | `app/sidequestion/`（979 行） | **85%** | +85：深拷贝切片 + 零容器共享 + 按 asker 隔离 + 配额/并发上限；缺 chat 侧入口（@提及） |
| B8 | mcphttp | 578 | MCP HTTP/SSE 客户端 | `mcp/` | **80%** | 未动：有客户端，未逐项对照 |
| B9 | llmrec | 550 | LLM 请求/响应录制回放 | `app/llmrec/`（851 行） | **90%** | +90：归一化 prompt hash / 双 store / 零调用回放 / 成本归因 / 脱敏 / JSONL；缺与 provider 池的自动挂接 |
| B10 | llmpool | 483 | 多 provider 池 + 配额 | `providers/provider_pool.py`（474 行） | **75%** | +45：加权轮转 / 401 整机隔离 / 429 退避冷却 / 全尽排队带 ETA / intent 维度记账；**未接线调用方** |
| B11 | evidence | 419 | 证据模型 | `evidence_schema` `evidence_adapter` `critic` | **120%** | 未动：超出（四层 + gate） |
| B12 | report | 299 | 报告生成 | `report.py` `report_tools.py` | **100%** | 未动：对等 |
| B13 | enrich | 292 | 资产自动补全 | `app/enrich/`（1357 行） | **90%** | +90：DNS 五记录 / HTTP 探测 / 纯 Python MMH3 favicon / 51 条技术栈指纹 / C 段候选 / 归并幂等回写；缺 C 段真扫描（只生成候选） |
| B14 | guard | 197 | 护栏 | `security/` | **100%** | 未动：对等 |
| B15 | config | 192 | 配置 | `config/` | **100%** | 未动：对等 |
| B16 | web | （TS） | Next.js 前端 370 文件 | `frontend/`（Vue 3） | **100%** | 未动：对等（技术栈不同） |
| B17 | skills | 2 443 | 3 个 skill 包：api-recon 677 / playwright-cli 1 510 / scopesentry 256（13 个 md） | `skills/` 4 份 role playbook（1 789 行） | **60%** | +5：四份补齐「工具选择表 + 决策树 + 反例 + 降级顺序」（+419 行，门禁 S5-03 三段落齐）；仍缺 playwright-cli 浏览器自动化包与 scopesentry 包 |

---

## C · 总账（加权）

| 分类 | Go 行 | 加权完成 |
|---|---:|---:|
| server 九组（A1–A9 行内数字求和） | 24 572 | 10 297 |
| 独立模块 17 个（B1–B17） | 40 398 | 27 252 |
| **合计** | **64 970** | **37 549** |
| **覆盖率** | | **57.8%** |

> 三处口径对齐（2026-12-14）：
> 1. A 组行内数字求和 = 24 572，原表头写的 25 089 不是行求和；实测 ARTEX `server/` 产线 Go（55 文件，不含 `_test.go`）= **23 164 行**（含 `_test.go` 32 114）。差值是测试辅助与分组估算，不改变判定；加权仍按行内数字。
> 2. 原表 25 行（A1–A9 + B1–B16），本轮补 B17 `skills/`（2 443 行）后 **26 行成立**。
> 3. 2026-12-14 本轮：41.1% → **57.8%**（+16.7 点，加权 +10 825 行），逐行证据见 §F；0% 行只剩 A3（归档恢复）。

---

## F · 本轮上调的逐行证据（2026-12-14 · 13 张单）

> 规则 E-2：每次上调必须给「实测文件 + 门禁键 + 行数」。下表即本轮全部上调；未列出的行完成度未动。

| 行 | 上调 | 单号 | 门禁键（原样） | 实测文件（splitlines） | commit |
|---|---|---|---|---|---|
| A1 | 30→35 | S2.5-03 / S6-01 | `S2.5-03  PASS  N workers + concurrency primitive`；`S6-01  PASS  two-level lease present` | `runtime/scheduler.py` 488 + `runtime/intent_lease.py` 322 + `worker.py` +101 | `f05d00c` |
| A4 | 20→40 | S5.6-01 | `S5.6-01  PASS  suspend + approve/modify/reject + audit` | `app/intercept/` 1 671（4 文件） | `bceaee4` |
| A5 | 60→66 | S5-02 / S5.5-01 | `S5-02  PASS  4 cell states, no dead, asset-driven + budget-capped`；`S5.5-01  PASS  proxy + CA + capture + endpoint->asset` | `runtime/attack_matrix.py` 668 + `asset_graph.py` +84；`app/traffic/` 2 616 | `55852f6` / `e1427bf` |
| A6 | 0→65 | S8-01 | `S8-01  PASS  channels + lease + retry + dedupe` | `app/notify/` 3 494（6 文件） | `a41c5ae` |
| A7 | 40→50 | S2.6-01 / S7-02 | `S2.6-01  PASS  pool + failover + quota rotation`；`S7-02  PASS  record + prompt hash + replay` | `providers/provider_pool.py` 474；`app/llmrec/` 851 | `20a927c` / `142ebff` |
| A8 | 0→45 | S7-01 | `S7-01  PASS  isolated context` | `app/sidequestion/` 979（2 文件） | `53048de` |
| A9 | 50→55 | S8-02 | `S8-02  PASS  check + sha256 + smoke + rollback` | `app/selfupdate/` 1 989（5 文件） | `a0347de` |
| B1 | 60→62 | S5-02 / S2.5-02 / S2.5-04 / S2.5-05 | 见 A1/A5 行；`S2.5-05  PASS  intent-level token rollup` | `attack_matrix` 668；`intent_session` 288；`optimistic` 302；`intent_rollup` 248 | `55852f6` / `3260357` |
| B2 | 50→70 | S2.5-02/03/04/05 + S6-01/02 | `S2.5-03 PASS`；`S6-01 PASS`；`S6-02 PASS`；`S2.5-05 PASS` | 同上 + `scheduler.py` 488 + `intent_lease.py` 322 | `f05d00c` / `3260357` |
| B3 | 0→70 | S5.5-01 | `S5.5-01  PASS  proxy + CA + capture + endpoint->asset` | `app/traffic/` 2 616（5 文件） | `e1427bf` |
| B4 | 0→65 | S8-01 | `S8-01  PASS  channels + lease + retry + dedupe` | `app/notify/` 3 494 | `a41c5ae` |
| B5 | 0→65 | S5.6-01 | `S5.6-01  PASS  suspend + approve/modify/reject + audit` | `app/intercept/` 1 671 | `bceaee4` |
| B6 | 0→90 | S8-02 | `S8-02  PASS  check + sha256 + smoke + rollback` | `app/selfupdate/` 1 989 | `a0347de` |
| B7 | 0→85 | S7-01 | `S7-01  PASS  isolated context` | `app/sidequestion/` 979 | `53048de` |
| B9 | 0→90 | S7-02 | `S7-02  PASS  record + prompt hash + replay` | `app/llmrec/` 851 | `142ebff` |
| B10 | 30→75 | S2.6-01 | `S2.6-01  PASS  pool + failover + quota rotation` | `providers/provider_pool.py` 474 | `20a927c` |
| B13 | 0→90 | S5.5-02 | `S5.5-02  PASS  DNS + HTTP + favicon + tech` | `app/enrich/` 1 357（5 文件） | `0b31e6a` |
| B17 | 55→60 | S5-03b | `S5-03  PASS  4 playbooks, all >=300 lines with 3 sections` | `skills/*/SKILL.md` 1 789（+419） | `59bf23c` |

**未动的行（理由写在各行）**：A2 40 / A3 0 / B8 80 / B11 120 / B12 100 / B14 100 / B15 100 / B16 100。
**新增缺口（S8-03 实测 373 符号，见 `docs/ARTEX-SERVER-PARITY.md` §11）**：建议新开 S8-04 归档恢复（A3，0%）、S8-05 finding 复测、S8-06 工作区/触发器/skill 包、S8-07 引擎超时+调度器、S8-08 自定义工具+用量。

---

## D · 计划外的三块（本轮补入）

| 项 | 行（Python 当量） | 天 | 备注 |
|---|---:|---:|---|
| notify（邮件/webhook/IM + 投递租约 + 重试） | 1 600 | 8 | 从未进过计划 |
| selfupdate（下载+SHA256+换装+回滚） | 900 | 4 | 从未进过计划 |
| server 层逐项对照与补齐（A1–A9） | 4 000 | 18 | 40% 的盲区 |

**加上这三块：计划单 50 → 53，行数 17 870 → 24 370，工期 124.5 → 154.5 天。**

---

## E · 使用规则

```text
1. 本表是唯一进度口径。汇报时必须给这 26 行的完成度，不允许只报"计划完成 78%"。
2. 任何行的完成度上调，必须同时给出：实测文件 + 门禁键 + 行数。
3. 任何行不允许从表中消失。若判定不做，写成 "0%（明确不做，理由）" 而不是删除。
4. 新增能力必须新增行，并注明对应 ARTEX 出处（或标注"AIAS 独有"）。
```
