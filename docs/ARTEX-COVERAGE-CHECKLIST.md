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
| A1 | 引擎核心 | 9 426 | server.go / server_mgmt / manager / engine / scheduler | `runtime/worker.py` `runtime/service.py` | **30%** | 有 tick 循环，缺 manager 级任务编排、引擎超时、调度器 |
| A2 | 任务执行 | 3 333 | orchestration / conversations / task_llm / task_control / task_categories / task_templates / task_metadata / task_resolution / task_assets | `runtime/` `intent/` | **40%** | 有任务与意图，缺模板/分类/归档级元数据 |
| A3 | 归档恢复 | 1 439 | task_archives / task_archive_package | **无** | **0%** | 未开工，也没进计划 |
| A4 | 人工干预 | 1 063 | intercept / task_intercept / asset_intercept / intent_intervention | `approval` | **20%** | 有批准闸门，缺 detail / audit / 资产级 / 意图级干预 |
| A5 | 资产发现 | 1 689 | assets / finding_traffic / finding_retests / findings_groups / finding_workflow / finding_traffic_export | `asset_graph.py` `evidence_*` | **60%** | 资产图与证据强，缺 traffic 关联与复测流程 |
| A6 | 通知 | 934 | notify_api / notifier | **无** | **0%** | 未开工 |
| A7 | LLM 工具 | 1 318 | llmpool / llmretry / platform_tools / customtool / mcpdiscover / tool_usage | `providers/` `mcp/` | **40%** | 有 provider 与 MCP，缺池化/重试/自定义工具/用量统计 |
| A8 | 旁路会话 | 950 | side_questions / chat_mentions / chatupload | **无** | **0%** | 未开工 |
| A9 | 平台其他 | 4 420 | sync_scopesentry / update / workspace / auth / goals / engine_timeout / constraints / logsink / triggers / skill_zip / skill_usage / commands / broadcast / webui_embed / dto / assembly | `routers/` `services/` | **50%** | 有 API 与认证，缺 ScopeSentry 同步/工作区/触发器/skill 打包 |

## B · 独立模块（16 个）

| # | 模块 | Go 行 | 内容 | AIAS 对应 | 完成度 | 理由 |
|---|---|---:|---|---|---:|---|
| B1 | db | 19 566 | 资产/探索/状态机/会话/扫描结果/公司归并 | `asset_graph` `exploration` `asset_dsl` `evidence_schema` | **60%** | 双图对等；company / auth_session / 扫描结果表未对照 |
| B2 | agent | 7 437 | worker / planner / compaction / coldgraph / tools | `runtime/` `agent/` | **50%** | compaction 完成；**并行 agent loop 未做** |
| B3 | traffic | 2 493 | 流量录制代理 + 端点提取 | **无** | **0%** | 未开工 |
| B4 | notify | 2 561 | 通知渠道（邮件/webhook/IM）+ 投递租约 | **无** | **0%** | 未开工 |
| B5 | intercept | 1 178 | 拦截审批 + 详情 + 审计 | `approval` | **0%** | 只有雏形，未对齐 |
| B6 | selfupdate | 952 | 自更新（下载/校验/换装/回滚） | **无** | **0%** | 未开工 |
| B7 | sidequestion | 758 | 旁路提问（独立上下文） | **无** | **0%** | 未开工 |
| B8 | mcphttp | 578 | MCP HTTP/SSE 客户端 | `mcp/` | **80%** | 有客户端，未逐项对照 |
| B9 | llmrec | 550 | LLM 请求/响应录制回放 | **无** | **0%** | 未开工 |
| B10 | llmpool | 483 | 多 provider 池 + 配额 | `providers/` | **30%** | 无池化/故障转移/配额轮转 |
| B11 | evidence | 419 | 证据模型 | `evidence_schema` `evidence_adapter` `critic` | **120%** | 超出（四层 + gate） |
| B12 | report | 299 | 报告生成 | `report.py` `report_tools.py` | **100%** | 对等 |
| B13 | enrich | 292 | 资产自动补全 | **无** | **0%** | 未开工 |
| B14 | guard | 197 | 护栏 | `security/` | **100%** | 对等 |
| B15 | config | 192 | 配置 | `config/` | **100%** | 对等 |
| B16 | web | （TS） | Next.js 前端 370 文件 | `frontend/`（Vue 3） | **100%** | 对等（技术栈不同） |
| B17 | skills | 2 443 | 3 个 skill 包：api-recon 677 / playwright-cli 1 510 / scopesentry 256（13 个 md） | `skills/` 4 份 role playbook（1 370 行，auth/input/recon/verify） | **55%** | 4 份 role playbook 覆盖 recon/auth/input/verify 三段结构；缺 playwright-cli 浏览器自动化包与 scopesentry 包 |

---

## C · 总账（加权）

| 分类 | Go 行 | 加权完成 |
|---|---:|---:|
| server 九组（A1–A9 行内数字求和） | 24 572 | 8 124 |
| 独立模块 17 个（B1–B17） | 40 398 | 18 600 |
| **合计** | **64 970** | **26 724** |
| **覆盖率** | | **41.1%** |

> 三处口径对齐（2026-12-14）：
> 1. A 组行内数字求和 = 24 572，原表头写的 25 089 不是行求和；实测 ARTEX `server/` 产线 Go（55 文件，不含 `_test.go`）= **23 164 行**（含 `_test.go` 32 114）。差值是测试辅助与分组估算，不改变判定；加权仍按行内数字。
> 2. 原表 25 行（A1–A9 + B1–B16），本轮补 B17 `skills/`（2 443 行）后 **26 行成立**。
> 3. 修正前后：40.3%（25 行 / 63 044）→ **41.1%（26 行 / 64 970）**，全部来自口径补齐，无一行完成度上调。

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
