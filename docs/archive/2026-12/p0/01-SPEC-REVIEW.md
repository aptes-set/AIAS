# P0-01 · 规格书评审（`AI-CAPABILITY-ROADMAP.md`）

> 评审人：AI 能力负责人（本窗口）
> 评审对象：`docs/AI-CAPABILITY-ROADMAP.md`（2026-10-30，961 行）
> 评审方式：**逐条对照代码/数据库/运行环境验证**，不采信文档自述
> 结论：**可以通过，但有 9 处事实偏差、4 处设计冲突、1 个必须先解决的工程风险**

---

## 1. 一页结论

**规格书的方向是对的，而且罕见地克制**：它明确 CTF 不是产品目标、明确“不可能本地存下所有 CVE”、明确无授权不做、明确不许搜题解。这几条口径直接决定了后续 8 个阶段不会跑偏，应当原样保留。

但它有三类问题：

1. **低估已有能力**（对工期不利）：把 RAG、经验库、原语图、域 Agent 都写成“新增”，实际已有 60% 基础。按“新增”排期会重复劳动。
2. **高估实现难度 / 低估工程风险**（对交付不利）：真正的风险不在“再加 10 个工具”，而在**执行层要重写**（现在的 CodeSandbox 是“单次 subprocess”，规格书要的是“每任务容器 + 快照 + 回滚”）和**开发环境会丢代码**（ai 容器无 volume，靠 `docker cp`）。
3. **验收不可测**：多处验收写的是“能力提升”“效果好”，没有基线数字。没有数字就无法在 P2/P3 收口。

**一句话**：规格书可以开工，但需要先做 3 处修正（§3）、定 9 处事实口径（§2）、并在 P1 之前解决 1 个工程风险（§5）。

---

## 2. 与代码事实的偏差（必须修正口径）

> 说明：以下每条都已实际验证。行号对应当前 HEAD `485a342`。

| # | 规格书原文 | 实测 | 影响 |
|---|---|---|---|
| 1 | §5.1 `ExperienceStore` **新增** | **已存在**：`attack_experience` 表（375 行）由 `app/agents/verification.py:382-468` 回写、`app/clients/backend.py:182-204` 读写，按 `tech_fingerprint + attack_pattern_id` 召回，命中成功经验会给置信度 +0.05 | P6“经验记忆”从 0 起变为**演进**：缺的是 `Lesson`（工具/参数/失败原因/成本）粒度与效果评分 |
| 2 | §5.1 `PrimitiveGraph` **新增** | **已有静态图**：`app/research/chain.py` 定义 `CAPABILITY`（19 个 CWE→能力）与 `EDGES`（14 条能力边 + 缺口探针）。但它是**常量字典查找**，无搜索、无成本、无置信度、不参与执行 | P3 不是从零建图，而是把“静态字典”升级为“可搜索、可验证、带权重的图”。工作量约为原估 60% |
| 3 | §4.5 “没有知识采集/RAG/现场学习” | **RAG 已有骨架**：`app/kb/{loader,retriever,embeddings,vector_store}.py`、Qdrant 容器在跑、`knowledge/` 58 篇 Markdown、`data/local_index.json`（1.08MB）已建索引、`search_knowledge` 工具已接入 `execute_tool`（`app/agent/executor.py:74-89`） | P2 真正缺的是 **①采集管道 ②引用/时间戳 ③现场查询 fallback ④无题解过滤**，不是“从零做 RAG” |
| 4 | §4.5 “没有跨域工具链（二进制/逆向/密码/取证/ICS/云/AD）” | **部分有**：协议探测覆盖 RDP/SMB/WinRM/MSSQL（`executor.py:_dispatch_protocol_probe`）；K8s/trivy/kube-bench（engine `core/vuln_engine`）；域 Agent 已有 `authz/{idor,jwt,oauth,graphql}`、`web/{upload,lfi,deserialization}`、`business/{tdg,state_space,rules}` | 表述应改为“Web/AD 相邻域有基础；**二进制/密码/取证/ICS/社工/云原生变更**为零” |
| 5 | §5.1 `CTFAdapter` **新增** | **确为零**：全仓无 `submit_flag`/`ctfd`/`challenge_id` 代码 | 口径正确，P7 保持可选 |
| 6 | §10.1 沙箱 profile（4c/8G 60m … 16c/32G 4h） | 现实现是**单次调用级** subprocess：`app/agent/sandbox.py::CodeSandbox`，仅 python/bash，`unshare -n` 隔离 + rlimit + 超时（最大 300s），fail-closed（无 netns 则拒跑），**无容器、无快照、无磁盘配额、无自定义镜像** | P4 是**执行层重写**，不是“扩展 Docker”。必须单独立项，且要先把 `execute_code` 的调用方全部适配 |
| 7 | §14 P0 验收“基线 1061/83/15/188” | ✅ 实测一致（见 README §3） | 无偏差 |
| 8 | §2.4 `Engagement` 全新结构 | **已有字段载体**：`scan_task.authorization_ref / asset_type / token_budget / max_duration_seconds / stop_reason`；`asset`/`asset_group` 表；`operation_log` 审计表；`ai_session` 加密会话表 | P1 应做**扩展**而非新建平行模型，否则数据双写、报表对不上 |
| 9 | 知识库质量 | Qdrant **client 1.20.0 vs server 1.12.4**（测试期告警）；`migration/V8__attack_engine.sql` 的中文 COMMENT 是**双重编码乱码**（`å…³è” scan_task.id`），会原样写进库表注释 | P2 必须**钉版本**；V8 注释乱码属历史债务，不影响功能但影响可读性/审计 |

---

## 3. 规格书自身的设计问题（建议修订）

### 3.1 【重要】三套“链”模型并存，没有说清谁是主模型

现状已存在三个描述“攻击关系”的结构：

| 结构 | 位置 | 形态 | 用途 |
|---|---|---|---|
| `attack_tree` | `app/agents/attack_tree.py` | 战术树（ATT&CK tactic 映射） | 报告叙事 |
| `attack_chain` | `app/agents/attack_chain.py` | finding→链叙事 + `next_targets` 缺口 | 报告 + 回喂 |
| `CAPABILITY/EDGES` | `app/research/chain.py` | 能力图（CWE→能力→能力） | 研究页展示 |
| `attack_state` 表 | `migration/V8` | fact/intent DAG（执行骨架） | 真实执行 |

规格书 §7 又引入第四个 `Primitive`。**如果直接照做，会出现 4 套并行模型**，P5 每加一个域就要在 4 个地方改。

**建议（P3 前置决策）**：以 `attack_state`（fact/intent DAG，已在库里、已有 CAS 版本号、已被 persister 写入）作为**唯一执行骨架**，`Primitive` 是它的**节点类型扩展**（`node_type='primitive'`）而不是新表；`attack_tree` / `attack_chain` / `research.chain` 降级为**视图**（从 DAG 派生），保留 API 兼容。这条不确认，P3 会返工。

### 3.2 验收标准不可测

| 原文 | 问题 | 建议改为 |
|---|---|---|
| “同类别任务第二次成功率提升” | 没有基线、没有阈值 | 基准集内同类任务 solve rate 提升 ≥ 20 个百分点，且不得低于首轮 |
| “任选 20 个 CVE 返回带 URL 的答案” | 没有“答对”的定义 | 20 题中：正确 CVE 号/影响版本/利用条件三项全中 ≥ 16 题；URL 可访问 ≥ 18；编造 0 题 |
| “搜不到时明确说不知道” | 无法自动判 | 构造 5 个**不存在**的 CVE 号，系统必须 5/5 拒绝作答 |
| “3 条预定义链在 lab 复现” | 没定义“复现” | 每步有 request/response 证据；每步断言可机器校验；失败必须输出“缺哪个前置” |

### 3.3 阶段依赖顺序

见 README §5：P3 依赖 P2 是伪依赖；P1 的“计划批准”已有半成品。建议 P3 提前。

### 3.4 缺“可回退”与“可关闭”

8 个阶段全部改的是同一个编排器。规格书 §15.2 只写“可回滚：镜像/数据库/配置”，但**没有要求新能力必须有特性开关**。

**建议**：每个阶段的功能必须挂在一个 `settings.ai_<phase>_enabled` 开关下，默认 off→灰度→on；开关状态写进 Mission Control 事件，报告可复现。这条应写进 §19 DoD。

### 3.5 时间估算

8 阶段合计约 25–31 人周。当前是“1 个 AI + 1 位用户”的配置。不建议压缩内容，建议**按可交付切段**：每阶段结束时必须是“可演示 + 可回归”，而不是“写完等联调”。

---

## 4. 评审结论（逐节）

| 规格书章节 | 结论 | 备注 |
|---|---|---|
| §1 目标/非目标 | ✅ 保留 | 非目标 6 条是护栏，后续任何需求不得突破 |
| §1.3 “所有已知漏洞”定义 | ✅ 保留 | “类别全覆盖 + 实例现场查 + 未知可推理”是本项目最准确的一句 |
| §2 对话与意图 | ⚠️ 修正 | 已有 `clarify`/`plan`，P1 只补“多轮 + 批准” |
| §3 术语 | ⚠️ 补充 | 需加 “Primitive 与 attack_state 的关系”（§3.1） |
| §4 项目事实 | ⚠️ 修正 | 9 处偏差见 §2 |
| §5 八层架构 | ✅ 保留 | 分层正确；组件“新增/复用”标注需按 §2 改 |
| §6 覆盖矩阵 | ✅ 保留 | 作为 P5 的 checklist 使用 |
| §7 原语与链 | ⚠️ 需决策 | 主模型问题（§3.1） |
| §8 知识层 | ✅ 保留 | 采集管道 + 引用 + 无题解是重点 |
| §9 社工 | ⚠️ 收窄 | 默认 OSINT + 方案（决策 1） |
| §10 工具与沙箱 | ⚠️ 重估 | 执行层重写，见 §2 第 6 条 |
| §11 学习与评测 | ✅ 保留 | 与已有 `attack_experience` 合并 |
| §12 CTF | ✅ 可选 | 不阻塞主线 |
| §13 治理 | ✅ 保留 | 直接转成 05-GUARDRAILS.md |
| §14 阶段计划 | ⚠️ 调序 | P3 提前 |
| §15–19 验收/风险/DoD | ⚠️ 量化 | 见 §3.2、§3.4 |

---

## 5. 必须先解决的工程风险（P1 前置）

> **状态更新（2026-10-30）**：R1 已完成修复，见 `06-P05-ENGINEERING.md`。
> 保留本节原文以说明当时的判断依据。

### R1（阻断级）：ai 容器无 volume，代码靠 `docker cp`

HANDOFF §7.1 自己写了这条：“每次 `--force-recreate` 会丢容器内代码”。对一个要改 8 个阶段、每个阶段都要跑 1061 个测试的项目，这意味着：

- 每次重建容器 → 代码回退到镜像里的旧版本 → 测试全绿但测的是旧代码；
- 宿主改完忘了 `docker cp` → 你看到的和实际跑的不是同一份；
- 多人/多窗口协作时无法判断容器里是哪一版。

**建议（P0.5，约 1 小时，不动产品逻辑）**：

1. 给 `sentinel-ai` 加 bind mount（`-v D:\projects\sentinel\ai-platform\app:/app/app`）或至少加 named volume，改代码后 `docker restart` 即生效；
2. 在 `scripts/` 加 `sync-ai.ps1`（robocopy + docker cp 现状方案）作为兜底；
3. 加一个启动自检：`/health` 返回 `git_sha` 与 `app_file_count`，前端显示版本，避免“测的不是这份代码”。

**这一条不解决，后面每个阶段的验收都不可信。** 需要你确认是否在 P1 前修。

### R2（高风险）：Qdrant client/server 版本不一致

client 1.20.0 / server 1.12.4。当前只是告警，但 P2 要大规模写向量，版本错配会导致 collection 参数不兼容、召回静默变差（最难查的一类问题）。建议 P2 开工第一件事就是把 client 钉到与 server 匹配的版本，或升级 server 镜像。

### R3（中风险）：`research.{fuzz,oracle,patchdiff,campaign,chain}` 只挂了 HTTP 路由

已验证：这 5 个模块**没有**被编排器调用，只出现在 `/api/research/*` 路由与 plan 文案里。也就是说“研究流水线”目前是**可手动调用**，不是**自主执行**。规格书 §4.5 已承认，但 §5.1 把它们列为“现有能力”，容易在 P5 被当成已完成。建议在 inventory 里标黄（02 §3.6）。

### R4（中风险）：`migration/V8` 中文注释双重编码乱码

不影响功能，但会写进 `information_schema` 的表/列注释，影响审计与新人理解。P2 若要做“知识/元数据一致性校验”会撞上。建议随手修（一次性脚本），不单独立项。

---

## 6. 建议的规格书修订（可直接采用）

**改 3 处**：

1. §5.1 组件表把 `ExperienceStore` / `PrimitiveGraph` / `KnowledgePlane` 的“新增”改为“演进（已有 X，缺 Y）”，并在表后加一行：*“已有骨架的组件，工期按 60% 计”*。
2. §7 增加一句强约束：*“Primitive 不是新表；它是 `attack_state` 的节点类型扩展。任何新增关系模型必须先证明无法用 DAG 表达。”*
3. §19 DoD 增加第 11 条：*“有特性开关，可灰度、可关闭、可回滚；关闭后行为与上线前完全一致。”*

**增 1 节**：

- §7.5 “链的原语清单 v0”：先固定 12 个原语（read_file/write_file/cmd_exec/ssti_eval/deser_java/deser_php/ssrf/session_forge/credential_use/pivot/cloud_metadata/upload_write），每个带前置/效果/验证方式。P3 只做这 12 个，避免一开始就追求全量。

**删/降级 0 处**：规格书没有需要删除的错误内容。

---

## 7. 风险登记（P0 视角）

| ID | 风险 | 概率 | 影响 | 缓解 |
|---|---|---|---|---|
| R1 | 容器代码漂移导致验收失真 | 高 | 高 | §5 R1，P1 前修 |
| R2 | 向量库版本错配致召回静默退化 | 中 | 中 | P2 钉版本 + 召回率回归 |
| R3 | “研究流水线”被误认为已完成 | 中 | 中 | inventory 标黄 + 明确接线任务 |
| R4 | 链模型四套并存 | 高 | 高 | §3.1 决策，P3 前必须拍板 |
| R5 | 验收无数字，阶段无法收口 | 高 | 中 | §3.2 量化 + 03-BENCHMARKS |
| R6 | 真实 LLM 额度不足导致基准跑不动 | 中 | 中 | 基准分级：离线可跑 / 需额度 |
| R7 | 无题解 guard 被“技术资料”绕过 | 中 | 高 | 05-GUARDRAILS §2 的多层拦截 + 审计抽检 |

---

## 8. 评审签署与已决事项

### 8.1 用户已决（2026-10-30）

| 事项 | 决定 |
|---|---|
| 规格书 §2 的 9 处事实修正 | **接受**（按实测口径改，已更新 02 与 README） |
| §3.1 主模型：Primitive 作为 `attack_state` 节点扩展 | **同意**（不建平行表；已写入 04-CONTRACTS §2.4） |
| P0.5 工程前置 | **两项都做**：容器代码挂载 + 自控靶场 → 已完成，见 06-P05-ENGINEERING.md |
| 阶段顺序 | **质量优先，不赶工**：严格 P1 → P2 → P3，每阶段做透再进下一阶段 |
| §3.2 / §3.4 / §3.5（验收量化、特性开关、时间估算） | **另议**，见 README §6.1 |

### 8.2 仍待签字

- [ ] 规格书 §3.2 验收量化：同意按 03-BENCHMARKS §1 的评分公式 / 修改阈值
- [ ] §3.4 特性开关进 DoD：同意 / 另议
- [ ] §3.5 按“可演示 + 可回归”切段而非按周切段：同意 / 另议
- [ ] §6 的 7 项决策（规格书 §16）：逐条确认或“按建议”

> 注：原 §5 的 **R1（容器代码漂移）已在 P0.5 结构性解决**，不再阻塞 P1。
