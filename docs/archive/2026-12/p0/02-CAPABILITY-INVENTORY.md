> **2026-12-08 注**：CP 系列已封存，本文为历史口径，不再作为当前能力/完成度依据。
> 当前状态看 [../00-CURRENT-STATE.md](../00-CURRENT-STATE.md) 与 [../P2-P3-P4-ACCEPTANCE-REPORT-2026-12-08.md](../P2-P3-P4-ACCEPTANCE-REPORT-2026-12-08.md)；
> 封存规则见 [../00-RULES.md](../00-RULES.md) 与 [../CP任务计划现状总结.md](../CP任务计划现状总结.md)。

# P0-02 · 现有能力盘点（Verified Capability Inventory）

> 目的：把规格书第 4 节的**声明**变成**可验证事实**，供 P1–P8 排期与“是否已做过”判断。
> 方法：静态阅读代码 + 查库 + 实跑测试；每条给证据位置（`文件:行` 或命令）。
> 图例：**✅ 绿** = 已实现且已接入主流程；**🟨 黄** = 有实现但未接入/仅可手动调用/覆盖不全；**🟥 红** = 不存在。

---

## 1. 总览（八层打分）

| 层（规格书 §5） | 现状 | 一句话 |
|---|---|---|
| 1 对话与意图 | 🟨 70% | 意图分析 + `clarify` + 计划合成都有，缺“多轮澄清 + 计划批准门禁” |
| 2 任务与治理 | 🟥 25% | 只有 `authorization_ref`（只提示不拦截）+ `operation_log`，无 Engagement/ROE/审批 |
| 3 知识与学习 | 🟨 45% | RAG 骨架 + 58 篇文档 + 797MB CVE 库；缺采集管道、引用、现场查询、无题解过滤 |
| 4 推理与链 | 🟥 30% | 静态能力图字典 + 叙事链；无搜索、无成本/置信度、无负经验回写 |
| 5 工具与执行 | 🟨 55% | 23 个工具（22 可用）+ 单次调用级沙箱；无工具目录/生成/回归、无任务级容器 |
| 6 领域能力 | 🟨 35% | Web/认证/业务/云原生(K8s)较好；二进制/密码/取证/ICS/社工/区块链为零 |
| 7 证据与报告 | ✅ 90% | 证据链 + 五维 + HTML/PDF + 攻击链章节，最成熟的一层 |
| 8 评测与进化 | 🟥 20% | `attack_experience` 有写入/召回；无 Lesson 粒度、无 benchmark、无回归门禁 |

---

## 2. 编排与运行时

| 能力 | 位置 | 触发 | 状态 | 缺口 |
|---|---|---|---|---|
| 四 Agent 闭环 | `app/agents/orchestrator.py`（589 行） | 任务启动 | ✅ | — |
| DAG 持久化（fact/intent） | `app/agents/persister.py` + `attack_state` 表 | 每步 | ✅ | 已有 `version` CAS |
| 分支验证 | `app/agents/verification.py`、`branches.py` | `branch_verification=True` | ✅ | 见 §5 |
| 反思/复盘 | `app/agents/reflection.py` | ctf/research 失败分支 | ✅ | 只转成经验载荷，未驱动“换策略” |
| 攻击树 | `app/agents/attack_tree.py` | 初始化/achieved | ✅ | 战术映射是静态表 |
| 攻击链 | `app/agents/attack_chain.py` | 有 confirmed 时 | ✅ | 叙事为主，非图搜索 |
| 预算（token/时长/exploits） | `orchestrator.py` + `scan_task.token_budget/max_duration_seconds` | 全程 | ✅ | 无“按阶段预算” |
| 停止/暂停/恢复 | `/pentest/{id}/stop`、`/pause-info`、`/resume` | 前端 | ✅ | 无“批准后继续”语义 |
| 事件流去重 | `since` 透传 + 前端 `next_since` | 全程 | ✅ | — |
| Mission Control | `app/agents/mission.py`（219 行） | 任务开始一次 | ✅ | 路由是规则，不含 LLM 二次判断 |

---

## 3. 意图与计划

| 能力 | 位置 | 状态 | 证据/缺口 |
|---|---|---|---|
| 自然语言意图解析 | `app/intent/planner.py`（390 行） | ✅ | 任务类型 6 类、目标类型、CTF 7 分类、focus 22 类、约束/凭据/预算 |
| CTF 玩法库 | `app/intent/ctf.py` | ✅ | 7 类 playbook（first_steps/techniques/flag_locations） |
| 澄清问题 | `profile["clarify"]` | 🟨 | 存在但**一次性**给出，没有“逐个追问最多 3 问”的交互 |
| 计划合成 | `app/intent/planner.py::build_plan` | ✅ | phases/steps/stop_conditions/budget 齐全 |
| 计划 API | `POST /api/v1/agent/users/{uid}/pentest/plan` | ✅ | 前端可展示 |
| 计划批准 | — | 🟥 | 无 `approved/rejected` 状态，任务直接开跑 |
| 目标校验 | backend 仅告警 | 🟨 | 有意为之（§13 说明），P1 需补“范围白名单” |

---

## 4. 侦察与攻击面

| 能力 | 位置 | 状态 | 说明 |
|---|---|---|---|
| 真实 HTTP 基线 | `agents/recon.py` + `baseline` | ✅ | status/headers/body，死目标快速失败 |
| 表单/链接/JS 接口/OpenAPI | `app/research/surface.py`（357 行） | ✅ | 经 `agents/research_bridge.py` 接入编排 |
| JS 内联污点分析 | `app/research/taint.py`（604 行） | ✅ | 最多 3 段/512KB |
| 爬虫 | 工具 `crawl_website` → backend `/api/crawler/sync-crawl` | ✅ | — |
| JS 内容抓取 | `fetch_js_content` | ✅ | — |
| JS API 提取 | `js_extract_apis` | ✅ | — |
| 认证 bootstrap | `agents/auth_bootstrap.py` | ✅ | 随机注册→登录→cookies 附加 |
| 浏览器 | `app/collector/browser_engine.py`（477 行）+ 工具 `browser_capture` | 🟨 | 能力在，**未默认进入自主循环**（需 LLM 主动选该工具） |

---

## 5. 验证与判定

| 能力 | 位置 | 状态 | 说明 |
|---|---|---|---|
| 确定性分支规划 | `app/agents/planning.py` + `agents/{authz,web,business}/planner.py` | ✅ | 先规则，LLM 兜底 |
| 期望判定 | `verification.py::judge_expectation` | ✅ | status/length/keyword 等 |
| 分支整合 | `agents/branch_integrator.py` | ✅ | — |
| Finding 落库去重 | `agents/finding_persister.py` + `finding.fingerprint` UNIQUE | ✅ | — |
| 经验召回 | `verification.py:382-399` | ✅ | 命中成功经验 → 置信度 +0.05 |
| 经验回写 | `verification.py:442-468` | ✅ | 失败不阻塞 |
| 误报抑制 | 只排 confirmed | ✅ | 规格书 §10 决策 |
| 判定器覆盖 | `agents/verdicts.py` | 🟨 | 覆盖 authz/web/business；其他域无判定器 |

---

## 6. 链 / 树 / 图

| 能力 | 位置 | 状态 | 说明 |
|---|---|---|---|
| 能力图（静态） | `app/research/chain.py` | 🟨 | 19 个 CWE→能力、14 条边 + 缺口探针；**常量查找，无搜索** |
| 战术树 | `attack_tree.py` | 🟨 | 静态 tactic 映射 |
| 链叙事 | `attack_chain.py` | 🟨 | 由 confirmed finding 生成，非原语组合 |
| 链搜索（A*/束/MCTS） | — | 🟥 | 不存在 |
| Gadget 注册表 | — | 🟥 | 只有 playbook 里零散 payload（phar/命令注入） |
| 负经验（哪条边失败/缺什么前置） | 部分 | 🟨 | `attack_experience.failure_reason` 有字段，但边级失败未记录 |

---

## 7. 知识与 CVE

| 能力 | 位置 | 状态 | 说明 |
|---|---|---|---|
| Markdown 知识库 | `knowledge/` 58 篇 | ✅ | front matter + 切片 |
| 索引 | `data/local_index.json`（1.08MB） | ✅ | — |
| 混合检索 | `app/kb/retriever.py`（464 行）`hybrid_search` | ✅ | 已作为工具 `search_knowledge` 接入 |
| 向量库 | Qdrant 容器 + `app/vector/*` | 🟨 | **client 1.20.0 vs server 1.12.4 版本错配** |
| CVE 数据 | `data/cve.db` 835MB；实测 `cve`=**416,408**、`cpe_match`=**2,717,764**、`kev=1` 行 **1,762**、`epss>0` 行 **397,508**；`meta.built_at=2026-10-30T02:10`，覆盖 NVD 2002–2026 + modified/recent | ✅ | `app/cve/{cpe,feed,store,matcher,experience}.py`；**注意**：KEV/EPSS 是 `cve` 表的**列**，不是独立表（`store.py:43-44`） |
| 指纹→CVE | `agents/cve_enrich.py` | 🟨 | 仅 Server/X-Powered-By/body 少量特征（`mission.py::_fingerprints`） |
| 知识采集管道 | — | 🟥 | 无 connector/fetch/parse/dedup |
| 引用与时间戳 | — | 🟥 | 检索结果无 source URL/时间 |
| 现场查询（LiveLookup） | — | 🟥 | 无 |
| 无题解过滤 | — | 🟥 | 无 |

---

## 8. 工具与执行

**工具总数 23，实际可用 22**（`app/agent/tools.py` ↔ `app/agent/executor.py::execute_tool` 逐一核对）：

`crawl_website, fetch_js_content, analyze_js, analyze_crypto, analyze_dev_mindset, analyze_psychology, analyze_dataflow, search_knowledge, http_request, session_create, session_switch, evidence_get, browser_capture, mutate_compare, nuclei_scan, sqlmap_scan, nikto_scan, protocol_probe, js_extract_apis, infer_state_machine, execute_code, raw_http`

| 项 | 状态 | 说明 |
|---|---|---|
| `captcha_submit` | 🟨 **死代码（不是缺陷）** | `tools.py:378` 定义了 schema，但**不在 `ALL_TOOLS`** 里 → `TOOL_NAMES` 只有 22 个，LLM 看不到它；实测 `execute_tool("captcha_submit")` 返回 `unknown tool`。属可清理的死代码，不影响运行 |
| 代码执行沙箱 | 🟨 | `app/agent/sandbox.py::CodeSandbox`：单次 subprocess、python/bash、`unshare -n`、rlimit、超时上限 300s、**无 netns 则 fail-closed 拒绝执行** |
| 工具锁/并发 | ✅ | `agents/tool_lock.py`（10.6KB），资源级互斥 |
| 输出截断 | ✅ | `_cap_tool_output` |
| 引擎调用重试 | ✅ | `_call_engine_tool`（瞬态重试 + 退避） |
| 出站策略 | 🟨 | `app/security/egress.py` 有策略，未在工具层强制（P4 收口） |
| 工具目录（能力元数据） | 🟥 | 只有 JSON Schema，没有“前置/效果/成本/风险” |
| ToolForge（生成/回归/注册） | 🟥 | 只有 `execute_code` 能跑临时脚本，无生成与回归 |

---

## 9. 领域能力包

| 域 | 现状 | 覆盖 | 状态 |
|---|---|---|---|
| Web 高级 | `agents/web/{upload,lfi,deserialization}` + 判定器 | 上传/LFI/反序列化较全 | 🟨 |
| 认证/授权 | `agents/authz/{idor,jwt_toolkit,oauth,graphql,graphql_enum}` | IDOR/JWT/OAuth/GraphQL | ✅ |
| 业务逻辑 | `agents/business/{rules,state_space,tdg,models,judges}`（约 1.3k 行） | 状态机 + 规则倒推 + 真并发（CP-6） | ✅ |
| 网络协议 | `protocol_probe`（RDP/SMB/WinRM/MSSQL） | 弱口令/协议探测 | ✅ |
| 云原生 | engine `core/protocols/k8s.py`、`vuln_engine/{trivy_scanner,kube_bench}` | K8s/镜像/基线 | 🟨（AD/AWS/Azure/GCP 无） |
| AI 应用安全 | `agents/ai_security/{injection,jailbreak,leakage,guardrail,corpus}` | 注入/越狱/泄露/护栏 | ✅ |
| 二进制/Pwn/逆向 | — | 无 ghidra/pwntools/angr/z3 | 🟥 |
| 密码学 | 只有 `analyze_crypto`（识别/审计，非破解） | 无 hashcat/RsaCtfTool/sage | 🟨 偏弱 |
| 取证/Misc | — | 无 tshark/volatility/binwalk/steghide | 🟥 |
| ICS/IoT | — | 无 Modbus/DNP3/OPC UA | 🟥 |
| 社工/OSINT | 只有 `analyze_psychology`（心理模型分析，非 OSINT 采集） | 无公司画像/证书透明/招聘采集 | 🟥 |
| 区块链 | — | 无 Slither/Foundry | 🟥 |
| 移动端 | — | 无 jadx/apktool/Frida | 🟥 |

---

## 10. 证据与报告

| 能力 | 位置 | 状态 |
|---|---|---|
| HTTP 证据留档 | `http_exchange` / `http_exchange_archive` 表 + `evidence_get` | ✅ |
| 证据适配 | `app/services/evidence_adapter.py`（371 行） | ✅ |
| 五维研判 | `app/services/assessment.py`（402 行）+ `psychology.py`（340 行） | ✅ |
| 报告（HTML/PDF） | `agents/runner.py` + backend `ScanReportServiceImpl` | ✅ |
| 攻击链/修复建议章节 | CP-9 | ✅ |
| 五维/证据前端展示 | `AiPentest.vue` | ✅ |
| 引用（来源 URL） | — | 🟥 与知识层同缺 |

---

## 11. 治理（授权 / 审计 / 密钥 / 沙箱）

| 项 | 现状 | 状态 |
|---|---|---|
| 授权凭证 | `scan_task.authorization_ref`，缺失只 WARN 不拦截 | 🟨 |
| 范围白名单 | 目标校验仅告警（产品决策） | 🟨 需 Engagement 收口 |
| 审计日志 | `operation_log`（user/method/path/params/result） | 🟨 无 task_id / decision |
| 会话/凭据加密 | `ai_session.encrypted_data` | 🟨 仅 AI 会话，无通用凭据保险箱 |
| 内网鉴权 | `X-Internal-Token` + `app/internal_auth.py` | ✅ |
| 出站 egress | `app/security/egress.py` | 🟨 未强制 |
| 不可信输入隔离 | `app/security/untrusted.py` + 间接注入防护 | ✅ |
| 沙箱 fail-closed | `sandbox.py:121-133` | ✅ |
| 审批门禁 | — | 🟥 |

---

## 12. 前端 / API / 部署 / 测试

| 项 | 状态 | 说明 |
|---|---|---|
| 主界面 | ✅ | `frontend/src/views/AiPentest.vue`、`LoginView.vue`、漏洞研究台 |
| 后端代理 | ✅ | `PentestAgentController`、`AgentProxyService`（带内部 token） |
| AI 路由 | ✅ | `routers/{agent,intent,research,cve,ai_security,...}.py` 共 17 个 |
| 一键部署 | ✅ | `quickstart.ps1/.sh`、`preflight.ps1` 28 项、离线镜像 |
| 测试 | ✅ | AI 1061 / backend 83 / frontend 15 / engine 188（实测见 README §3） |
| **容器代码一致性** | ✅ **已修（P0.5）** | 原为 ai 容器无 volume、靠 `docker cp`，重建即漂移。现改为 bind mount（app/tests/knowledge/data + named volume 存 pytest），实测 5 个挂载点、175 py 一致、1061 测试通过 |
| 宿主可测性 | 🟨 | 宿主直跑 AI 测试会挂住，只能容器跑 |

---

## 13. 结构性缺口 Top 10（按对“通用安全智能体”目标的阻碍排序）

| 排名 | 缺口 | 为什么排这里 | 对应阶段 |
|---|---|---|---|
| 1 | 执行层是“单次 subprocess”，不是“任务级容器” | 一切“放开手脚”的前提（装包/编译/起服务/raw socket/快照回滚）都不成立 | P4 |
| 2 | 无审批门禁（`approval`） | 高风险动作无法“先批准再执行”，治理层形同虚设 | P1 |
| 3 | 无 Engagement/ROE/Scope 模型 | 授权、排除项、窗口、只读约束无处落库，报告无法自证合规 | P1 |
| 4 | 链是叙事不是搜索 | “组合攻击链”是产品核心卖点，现在做不到 | P3 |
| 5 | 无原语元数据（前置/效果/成本/风险） | 没有它就无法搜索、无法组合、无法验证边 | P3 |
| 6 | 知识只有“查”，没有“采/引/查网” | 新 CVE/新技术只能靠模型记忆，违反 §1.3 | P2 |
| 7 | 无无题解 guard | 一旦打 CTF 就可能作弊，且不可审计 | P1 前置 |
| 8 | 工具无元数据目录 | 无法按“前置/效果”选工具，只能靠 prompt 罗列 | P4 |
| 9 | 领域能力只有 Web/云原生 | 二进制/密码/取证/社工为零 | P5 |
| 10 | 无 benchmark / 回归门禁 | 改了不知道是变强还是变弱 | P6（P0.5 先建） |

---

## 14. 本次盘点新发现的实现缺陷（小但真实，建议随手修）

| ID | 缺陷 | 证据 | 影响 | 建议 |
|---|---|---|---|---|
| D1 | `captcha_submit` 是死代码（**已澄清，非缺陷**） | `tools.py:378` 有 schema，但不在 `ALL_TOOLS`；`TOOL_NAMES`=22，实测返回 `unknown tool` | 无运行时影响；但证明"schema 与实现会漂移" | ✅ 已加守护：`test_kernel.py::test_registry_matches_tool_names`，注册表与 `TOOL_NAMES` 必须完全一致 |
| D2 | Qdrant client/server 版本错配 | 测试期 `UserWarning: 1.20.0 vs 1.12.4` | 检索结果可能静默退化 | P2 钉版本 |
| D3 | `migration/V8` 中文注释双重编码 | 全仓扫描：**仅此 1 个文件**，208 处（`å…³è” scan_task.id`）；其余 `.py/.md/.ps1/.txt` 均正常 | 库表注释乱码，影响审计阅读 | 一次性修复脚本 |
| D4 | 宿主直跑 AI 测试挂死 | 进程 CPU 停在 ~5s | 开发体验差，易误判“测试坏了” | P1 后单独立项 |
| D5 | 5 个 research 模块未接入编排 | `fuzz/oracle/patchdiff/campaign/chain` 仅 `/api/research/*` | “研究流水线”名不副实 | P3/P5 接线 |
| D6 | **运行中的 AI 容器丢失 CVE 库** | 重建前 `/app/data` 只有 `agent_tasks/`、`artifacts/`，无 `cve.db` | CVE 富化**静默失效**（`available=False` 不报错，只是匹配不出任何 CVE） | ✅ 已修：`data` 目录挂载宿主，实测 `cve_count=416408`（见 06 §2.4） |
| D7 | 自控靶场缺失（无 IDOR/JWT/业务在线目标） | CP-4/5/6 verify 均标“无靶机口径” | 基准 B04/B05/B06 无法评分 | ✅ 已修：`labs/sx-lab-web`，19/19 断言通过 |

---

## 15. 能力计数小结（给排期用）

| 分类 | 数量 |
|---|---|
| 已接入主流程的可用工具 | 22 |
| 已注册未实现 | 1 |
| AI 路由端点 | 17 个 router（约 60+ 端点） |
| 领域 Agent 模块 | 3 包 / 16 文件 / 约 5k 行 |
| 研究模块 | 8 个（2 个接入、5 个仅路由、1 个常量图） |
| 知识文档 | 58 篇 |
| CVE 记录 | 416,408 |
| 数据库表 | 32 |
| 测试 | 1061 + 83 + 15 + 188 = **1347** |
