# AIAS 7.0 项目开发总结

> 版本：7.0  
> 总结日期：2026-11-17  
> 角色：独立研发  
> 代码仓库：`D:\projects\AIAS`  
> 部署仓库：`D:\projects\AIAS-docker`

---

## 一、项目概况

AIAS 7.0（原 Sentinel-X）是一体化网络安全扫描与 AI 辅助研判平台。7.0 的重点不是继续增加扫描器数量，而是把“LLM 决策、工具执行、假设验证、证据沉淀、Finding 落库、报告收尾”收敛成统一运行时，使平台从“自动跑工具的脚本集合”升级为可恢复、可审计、可迭代的 AI 安全测试产品。

当前平台由 Java 业务后端、Python AI 中台、独立扫描引擎、Vue 3 控制台和 Docker Compose 部署体系组成，支持 Web、协议、认证、业务逻辑、云原生、LLM 安全、二进制、取证与密码学等方向。

---

## 二、7.0 开发目标与完成情况

| 目标 | 当前状态 | 说明 |
|---|---|---|
| 统一任务状态与报告收尾 | 已完成 | `planning/running/paused/finalizing/stopped/done/failed`；stop/cancel/error 均生成报告 |
| LLM-Core 原生工具调用 | 已完成 | 使用原生 Function Calling，不再依赖固定剧本 |
| 业务树突控制 | 已完成 | TargetModel / Hypothesis / Attempt，fingerprint、DEAD、pivot、后端持久化 |
| 工具契约与证据 | 已完成 | ToolManifest、Observation、HTTP exchange、HAR、JS、截图、artifact |
| Finding 与 UUID 契约 | 已完成 | verified hypothesis 自动落 Finding；Finding/Evidence/Checkpoint/AttackState 统一别名 |
| 漏洞知识库 | 已完成 | 本地 CVE/CPE/KEV/EPSS，默认工具与离线刷新接口 |
| 国内社区实时检索 | 已完成 | 百度/搜狗 + 先知/安全客/FreeBuf/看雪/CSDN/Gitee，不访问国外站点 |
| 学习闭环 | 已完成 | 任务结束生成 lesson，下一任务按目标与结果召回 |
| 前端控制台 | 已完成 | 任务、树突、证据、报告、Finding、artifact 展示与 Markdown 下载 |
| 意图分类 LLM 主导 | 已接入，待全量回归 | LLM 先判断任务性质；本地规则只做显式约束 guardrail 与故障兜底 |
| CTF 误判修复 | 已完成 | 靶场/靶机/题目/附件/challenge 不再自动触发 CTF；仅显式 CTF/flag 才进入 CTF 模式 |

---

## 三、总体架构

```text
Vue 3 / Vite / Element Plus
            │ HTTPS / SSE
            ▼
Spring Boot 4.1.2 业务后端
  ├─ 认证、RBAC、任务、Finding、报告、审计
  ├─ MySQL / Redis / RabbitMQ
  └─ 内部 Token、UUID 别名、任务级证据
            │
            ▼
Python 3.11 AI 中台（FastAPI）
  ├─ LLM-Core：原生 Function Calling
  ├─ 业务树突：Hypothesis / Attempt / DEAD / pivot
  ├─ ToolManifest / Observation / artifact
  ├─ CVE/CPE/KEV/EPSS、国内社区检索、RAG、lesson
  └─ Finding / finalizing 报告
            │
            ▼
独立扫描引擎（Python asyncio）
```

7.0 保留了 6.0 的 Orchestrator/DAG 能力作为兼容通道，但默认主链路已经转为 LLM-Core + 树突控制。这样既避免一次性重写带来的回归风险，也让新运行时逐步接管任务。

---

## 四、关键开发内容

### 4.1 LLM-Core 原生工具运行时

- 使用 LLM 原生 `tool_calls`，模型直接选择工具与参数。
- 首轮加载核心工具，其余通过 `tool_search` 渐进发现，控制上下文长度。
- 支持用户干预、暂停/恢复、异常换向、任务 `finalizing` 收尾。
- 去掉了固定步数/时间硬上限，改由任务状态、预算、停止事件和树突方向控制。
- 对重复思考、重复工具调用增加指纹与换向机制，避免长任务在同一个错误方向上打转。

### 4.2 业务树突控制面

- 三层结构：TargetModel（目标模型）、Hypothesis（可验证假设）、Attempt（工具尝试）。
- 每次工具调用记录 action fingerprint；重复动作拒绝或标记失败。
- 同一假设连续失败、重复推理或死分支达到阈值后标记 DEAD，自动生成 pivot 假设。
- 树由后端持久化，前端只读展示；树摘要与控制约束每轮注入 LLM，使树从“展示图”变成“调度面”。
- 这部分解决了旧版本“全局平均分、失败后仍反复重试”的问题。

### 4.3 工具、证据与 Finding

- 统一 97 个 Function Calling 工具的参数、风险、副作用、证据类型。
- 工具结果规范化为 Observation，保留 evidence_ids、artifacts、错误与摘要。
- HTTP exchange、Playwright HAR、JS、截图按任务隔离；artifact 路径做任务根校验。
- verified hypothesis 自动生成 Finding；Finding、Evidence、Checkpoint、AttackState 使用稳定 UUID 60-bit 别名，兼容旧 Long 表。
- 报告进入 `finalizing` 后保留五位一体、证据链、未验证项与收尾原因；前端支持 Markdown 下载。

### 4.4 漏洞知识与国内检索

- 本地知识库：CVE 416,408、CPE 2,717,764、KEV 1,762、EPSS 397,508。
- 默认工具：`cve_search`、`cve_get`、`cpe_search`、`kev_lookup`、`epss_lookup`。
- 国内社区检索：百度/搜狗、先知、安全客、FreeBuf、看雪、CSDN、Gitee。
- 支持离线 NVD/CPE/KEV/EPSS 刷新与本地 feed；不依赖国外站点。
- 任务结束后生成 lesson，形成经验召回闭环。

### 4.5 意图分类：从本地模板到 LLM 主导

7.0 修复了一个关键误判：原规则把“靶场/靶机/题目/附件/challenge/比赛”直接视为 CTF 信号，导致授权渗透测试也被判成 `CTF 解题 · misc`。

现在的策略是：

- LLM 先读取用户原始需求，判断 `ctf / pentest / audit / research / incident / question`。
- 本地只保留用户显式约束：用户明确说 CTF/flag 才进入 CTF；用户说“不是 CTF”时必须保持非 CTF。
- 靶场、靶机、题目、挑战、附件、比赛等词不再触发 CTF。
- LLM 不可用时才使用确定性规则兜底，并且不默认判为 CTF。
- `mission`、`orchestrator`、`flag_hunter` 和穷尽 flag 分支同步收紧，避免“分类正确但执行层仍然找 flag”。

这部分仍在做全量回归；当前已通过意图相关 31 项测试。

### 4.6 前端与工程化

- Vue 3 + Vite + Element Plus + Pinia。
- 任务页支持目标输入、意图预览、任务队列、事件流、Finding 实时列表。
- 树突、证据、报告、artifact、Finding 详情均可查看。
- 报告类型区分 `final` 与 `incomplete`，未完成收尾不会伪装成最终报告。
- Docker Compose 统一 `aias` project、`aias-*` 容器、`aias/*:7.0` 镜像。

---

## 五、开发过程

本次开发不是一次性重写，而是按“可运行优先、证据优先、兼容迁移”的顺序推进：

1. **底座清理**：统一产品名、容器名、镜像名、数据库名和部署路径；处理旧 UUID 接口与旧表兼容。
2. **运行时替换**：引入 LLM-Core 原生工具调用，保留旧 Orchestrator 作为回退通道。
3. **控制面建设**：加入 Hypothesis/Attempt 树、fingerprint 去重、DEAD 分支与 pivot。
4. **证据与交付**：把 HTTP exchange、HAR、JS、截图、Finding、报告串成任务级证据链。
5. **知识与学习**：接入 CVE/CPE/KEV/EPSS、国内检索、RAG 和 lesson。
6. **误判修复**：先修关键词误判，再推进 LLM 主导意图分类。
7. **回归加固**：补充测试、修复循环、报告收尾、UUID、artifact 所有权和国内检索重定向。

---

## 六、质量与验证

### 6.1 代码体量

| 项目 | 当前值 |
|---|---:|
| 核心代码 | 约 143,000 行 |
| Java | 305 文件 / 22,059 行 |
| Python | 651 文件 / 106,321 行（AI 中台 + 引擎 + 脚本/靶场） |
| Vue | 32 文件 / 12,045 行 |
| SQL / JS+TS / Shell | 1,539 / 1,207 / 282 行 |
| 后端结构 | 46 Controller / 68 Service / 31 Mapper / 31 Entity / 60 DTO |
| 数据库表 | 38 |
| 工具 schema | 97 |

### 6.2 测试基线

```text
AI：1455 passed（最近一次全量基线）
Java：152 passed
前端：15 passed
preflight：ALL GREEN
```

本轮 LLM-first 意图分类改动已完成意图相关 31 项测试；由于当前本机 Docker/VBS 状态不稳定，尚未执行完整回归。该部分在提交前必须补齐全量测试。

### 6.3 真实靶场验证

- `sx-lab-web`：完成业务建模、JWT 伪造、越权、SSTI、SSRF、反序列化与攻击链构建，取得 `SXLAB{admin_via_forged_jwt}`。
- DASCTF 练习靶场：取得 non-admin flag，完成信息收集与部分验证；高难题未全部完成，未将未完成挑战写成已解决。
- 闲鱼 MCN DOM XSS：独立完成数据流定位、复现、影响评估和 ASRC 提交；结果为重复提交，但复现与报告链路完整。

---

## 七、主要难点与处理

### 7.1 旧 DAG 与新运行时并存

旧 Orchestrator/DAG 仍有价值，但直接替换风险高。处理方式是保留兼容通道，让 7.0 主链路逐步接管；通过任务状态、事件流和 Finding 兼容层减少割裂。

### 7.2 长任务重复思考

LLM 在长任务中容易重复同一推理。通过思考指纹、重复检测、上下文清理、假设 DEAD 与 pivot 换向，将“无限重试”改为“失败后换方向”。

### 7.3 报告丢失与“假完成”

旧逻辑在 stop/cancel/error 时可能没有最终报告，或把未完成收尾当最终答案。现在统一进入 `finalizing`，明确 `report_kind=incomplete`，保留最后思考与证据，但不伪装成最终报告。

### 7.4 UUID 迁移

Finding/Evidence/Checkpoint/AttackState 新旧 ID 契约不一致。通过 `TaskIdAlias` 把 UUID 前 15 位十六进制映射为稳定 Long，兼容旧表与新前端。

### 7.5 意图误判

“靶场”被当成 CTF 是典型的本地模板问题。先收窄 CTF 关键词，再把分类主责交给 LLM；本地只保留显式约束和故障兜底。

### 7.6 LLM 供应商故障

当前环境出现 DeepSeek `402 Payment Required`，任务在 `execute_code` 阶段中断，最终只生成未完成收尾报告。这不是代码异常，而是账户额度/计费问题；平台需要把此类错误明确展示为“LLM 不可用”，暂停任务并提示充值或切换 BYOK，而不是继续产出低质量报告。

---

## 八、当前问题与风险

1. **LLM 额度不足**：DeepSeek 402 会直接中断任务；需要充值、切换用户 BYOK，或接入备用 Provider。
2. **LLM-first 意图分类未全量回归**：代码已接入，仍需完整测试、提交和前端验证。
3. **DASCTF 高难题未全部完成**：只记录已取得的 non-admin flag，不把未完成目标写成成功。
4. **旧文档仍有历史路径**：部分归档文档还写着 `sentinel`/`sentinel-docker`，不影响运行，但应逐步清理。
5. **本机部署环境受 VBS/Hyper-V 状态影响**：运行 Docker 网站前需确保 Hypervisor 开启；游戏整合包关闭 VBS 后 Docker 无法启动。
6. **CTF 与授权测试的产品边界**：需要继续用“用户显式意图 + LLM 判断”约束，不能让本地关键词重新成为事实上的分类器。

---

## 九、下一步计划

1. 完成 LLM-first 意图分类的全量回归、提交和前端联调。
2. 增加 LLM Provider 故障处理：402/401/超时暂停任务、提示切换配置，禁止静默降级为假报告。
3. 继续完善树突 UI：分支证据、DEAD 原因、pivot 记录可追溯。
4. 完成 artifact 深度预览与下载（HAR/JS/截图）。
5. 继续真实靶场验证，优先完成尚未解决的 DASCTF 目标。
6. 完善离线 NVD/CPE/KEV/EPSS 刷新与失败重试。
7. 清理历史 UUID/旧接口遗留，补齐兼容性测试。
8. 整理部署文档，统一 `AIAS` / `AIAS-docker` 路径，避免旧 `sentinel` 引用。

---

## 十、总结

AIAS 7.0 的核心变化，是把 AI 安全测试从“工具调用演示”推进到“可运行、可恢复、可审计、可学习”的平台：

- LLM 负责决策，而不是死模板；
- 树突负责约束和换向，而不是无限重试；
- 工具负责执行，证据负责证明；
- Finding 和报告负责交付，UUID 和 artifact 负责可追溯；
- 本地规则只做安全边界和故障兜底，不再代替 LLM 做任务性质判断。

当前平台已经具备完整的核心闭环和可验证的真实靶场经验，但仍存在 LLM 额度、全量回归、高难题目标和部署环境等现实问题。下一阶段的重点不是继续堆功能，而是把 LLM 主导、证据链、报告质量和可恢复性做扎实，让平台在真实授权测试中稳定交付。
