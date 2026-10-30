> **【状态更新 2026-10-31】本文件的地位是"原始需求"，不是"当前进度"。**
> 实现进度请看 `docs/HANDOFF-P4-20261031.md`（交接总览）与 `docs/p0/07-CAPABILITY-LEDGER.md`（109 条能力逐项状态）。
> 现状速览：P0 规格与基线 ✅、P0.5 工程前置 ✅、P1 对话/治理 ✅、P2 知识层 🟨（第一/二波）、P3 原语图与链 ✅（三条基准链已在自控靶场闭环）、P4–P8 未开工。
> 本文件第 9 节的"尚未开工实现"写于开工前，现已过时，**以台账为准**。
> 另：第 9 节列出的 4 个"关键未知"中，"机器可判的验证信号"已由 ADR-005 三元组回答；"CTF 平台是否必要"已由用户决定暂缓。
# Sentinel-X 全能力演进规格书（AI Capability Roadmap）

> 版本：2026-10-30
> 状态：**需求基线（P0–P3 已实现，见下方状态更新与交接文档；P4–P8 未开工）**
> 读者：新窗口的 AI 开发者、后端/前端/引擎工程师、安全负责人
> 目标：把 Sentinel-X 从“会调工具的渗透编排器”升级成“能理解意图、能现场学习、能组合攻击链、能操作真实环境与 CTF 平台的通用安全智能体”。
> 重要口径：**CTF 只是训练/评测渠道之一，不是产品目标。** 产品目标是真实授权环境、企业环境、云/AD/二进制/社工等全域能力，CTF 用来做可重复、可评分的压力测试。

---

## 0. 一页结论

当前系统已经具备：

- 四 Agent 闭环（Recon / Planner / Exploit / Review）；
- Mission Control：意图、CTF 分类、策略 family、机制库、surface、taint、预算、能力路由；
- 分支验证、反射、攻击树、攻击链、Finding/证据、五维报告；
- 真实 HTTP 基线、认证 bootstrap、session、nuclei/sqlmap 引擎调用；
- phar / 命令注入 / flag 线索等少量 playbook；
- Web 控制台、登录持久化、模型配置、报告/思考时间线；
- Docker 一键部署、离线镜像、测试体系。

当前缺的不是“再多几个 payload”，而是五层能力：

1. **长逻辑链**：把单点漏洞组合成可执行的多步攻击链，而不是罗列 finding；
2. **攻击原语**：source/sink、文件读写、SSRF、反序列化 gadget、云角色、凭据、横向移动等可组合单元；
3. **跨域工具**：Web/API/云/AD/二进制/逆向/密码/取证/ICS/AI/社工，而不是只打 Web；
4. **持续学习**：本地知识 + 现场查询 + 引用 + 经验记忆 + 评测，而不是静态库；
5. **真实环境与平台操作**：账号登录、资产/范围、变更窗口、证据、回滚、CTF 平台选题/提交（可选）。

本规格书给出完整的目标架构、能力矩阵、分阶段计划、验收标准、治理边界和新窗口交接说明。**本轮不修改代码。**

---

## 1. 目标与非目标

### 1.1 目标

用户用自然语言描述目标/意图/约束，系统能够：

1. 复述并确认意图，提出必要的澄清问题，生成可读的计划；
2. 在授权范围内完成侦察、资产建模、威胁建模、假设生成、验证、利用链、证据、报告、修复建议、复测；
3. 对未知漏洞/新技术**现场查询、现场学习**，标注来源，不依赖预置清单；
4. 在 Web、API、云、容器、AD、网络、二进制、逆向、密码、取证、ICS、AI 应用、社工等域工作；
5. 用隔离环境执行重工具/自写脚本，资源可调，不因过度限制而无法完成任务；
6. 把每次成功/失败沉淀为经验、模板、工具、评测样本，持续迭代；
7. 可选：用用户提供的账号登录 CTF 平台，自己找题、下附件、打题、提交 flag；**不得搜索题解**；
8. 全流程可审计、可复现、可回滚、可解释。

### 1.2 非目标

- 不做无授权的第三方攻击；
- 不把“CTF 题解/flag”作为知识库内容；
- 不追求“本地存下世界上所有文章/CVE”；追求**类别全覆盖 + 实时查询 + 持续更新**；
- 不允许 AI 无审批地在生产环境做破坏性动作；
- 不允许绕验证码/反爬/平台规则；
- 不把社工做成无授权的真实钓鱼/诈骗。

### 1.3 “所有已知漏洞”的准确定义

不可能把每个 CVE、每篇 writeup 静态塞进本地。可交付的定义是：

- **类别全覆盖**：本规格书第 6 节的漏洞类别矩阵，每一类都有知识、工具、playbook、验证、评测；
- **实例可现场查**：CVE/产品/版本/补丁/利用条件通过 NVD、厂商公告、GitHub Advisory、Exploit-DB、Nuclei、搜索引擎/浏览器现场查询；
- **未知可推理**：没有已知 CVE 时，用 source→sink、原语、差分、fuzz、oracle 推理；
- **持续更新**：新公告/新文章进入采集管道，人工审核后入库；
- **可证明**：报告给出来源/时间/版本/证据，不把模型记忆当事实。

---

## 2. 用户体验：对话框 + 意图确认 + 计划批准

保留并强化现有「理解需求」能力。不要参数表单堆叠，不要一上来让用户填几十个字段。

### 2.1 交互流程

```text
用户：帮我测一下这个系统，重点看越权和支付，别碰生产数据；账号是...
AI：我理解的目标/范围/约束/授权/时间窗口是...
    还需要确认 3 件事：...
    建议分 3 阶段：...
    [确认计划] [修改目标] [只看计划]
用户：确认
AI：开始执行；每步给出假设、证据、结论；高风险动作前请求批准。
```

### 2.2 必须支持的自然语言要素

- 目标：URL/APP/API/源码/云账号/AD 域/二进制/附件/公司名/CTF 平台；
- 目标意图：找漏洞、拿权限、读数据、验证修复、合规评估、红队演练、CTF 解题；
- 范围：域名/IP/网段/仓库/云账号/租户/排除项；
- 授权：授权书编号/客户/联系人/时间窗口；
- 约束：只读、不爆破、不碰生产、不社工、限速、维护窗口；
- 凭据：账号密码、Token、Cookie、API Key、SSH、云角色（加密存储）；
- 输出：报告语言、严重性标准、证据级别、是否要修复建议/复测；
- 风险偏好：标准/深度/激进（对应沙箱资源与工具权限）。

### 2.3 计划卡片（人类可读）

计划必须包含：

- 目标与成功标准；
- 范围与排除项；
- 阶段（侦察/建模/假设/验证/利用/报告/复测）；
- 每阶段工具与预计请求量；
- 风险动作与审批点；
- 时间/预算/停止条件；
- 证据与数据保留策略。

### 2.4 结构化数据（后端/前端共享）

```text
Engagement
  id, tenant, owner, authorization, roe, targets[], exclusions[],
  window, risk_profile, data_policy, status

IntentProfile
  raw_text, goals[], target_types[], constraints{}, credentials_ref,
  success_criteria[], assumptions[], clarifications[]

Plan
  phases[{name, goal, steps[], tools[], budget, approval_required}]
  stop_conditions[], rollback_plan
```

现有 `intent/planner.py`、`Mission Control`、`AiPentest.vue` 的「理解需求/计划」可直接演进，不重写。

---

## 3. 术语

| 术语 | 含义 |
|---|---|
| 原语 Primitive | 最小可验证能力：文件读、文件写、SSRF、命令执行、凭据获取、会话伪造、云角色、反序列化 gadget 等 |
| 链 Chain | 原语的有向组合，满足前置条件并产生目标效果 |
| Gadget | 反序列化/模板/表达式/协议中可复用的代码片段或对象链 |
| 证据 Evidence | 请求/响应、命令输出、文件哈希、截图、时间线、可复现步骤 |
| Finding | 已确认问题，含严重性、影响、证据、修复、复测 |
| ROE | Rules of Engagement，授权与交战规则 |
| 沙箱 Profile | 标准/深度/激进资源与网络策略 |
| 现场学习 | 运行时检索公开资料/公告/文档，抽取并引用，不把题解当答案 |
| 无题解约束 | 解题时禁止按题目名/URL/flag 搜索 writeup；只允许通用技术资料 |

---

## 4. 当前项目事实（新窗口必须知道）

### 4.1 代码与运行

- 仓库：`D:\projects\sentinel`，HEAD `7360527`；
- 部署仓库：`D:\projects\sentinel-docker`，HEAD `9dd6788`；
- 技术栈：Vue 3 + Vite 8、Spring Boot 3.5/JDK17、FastAPI、Python 3.13/3.11、MySQL/Redis/RabbitMQ/Qdrant；
- 容器：frontend/backend/ai/engine/engine-tools/mysql/redis/rabbitmq/qdrant；
- 当前 UI：`https://localhost` 200；backend/ai healthy。

### 4.2 已有 AI 能力

- `ai-platform/app/agents/orchestrator.py`：四 Agent、DAG、攻击树、攻击链、分支验证、反思、token/duration 预算；
- `mission.py`：意图/CTF/策略/机制/surface/CVE 指纹/能力/预算路由；
- `verification.py`：确定性分支 + LLM 兜底 + 分支整合 + Finding；
- `reflection.py`：失败模式→下一步；
- `attack_tree.py` / `attack_chain.py`：战术树/链叙事；
- `research_bridge.py`：surface + inline JS taint；
- `engine_baseline.py`：nuclei/sqlmap；
- `auth_bootstrap.py`：注册/登录/session；
- `phar_hunter.py` / `command_hunter.py` / `flag_hunter.py`：少量 CTF/通用 playbook；
- `code_audit.py`：正则 sink/source；
- `tool executor`：HTTP、浏览器、session、nuclei、sqlmap、nikto、mutate/oracle、JS 提取、协议探测等。

### 4.3 当前测试

| 套件 | 结果 |
|---|---|
| AI | 1061 passed |
| backend | 83 passed |
| frontend | 15 passed |
| engine | 188 passed |

### 4.4 当前已修复的关键问题

- 登录持久化/refresh 原子性；
- AI 限流只对非 GET，240/min；
- 事件 `since` 透传，前端 `next_since`，不再重复思考；
- 真实 HTTP 基线、认证 session；
- `http://target/...` 占位 host 重写；
- 死目标快速失败；
- 引擎/报告/五维/代码审计展示。

### 4.5 当前明确不足

- 攻击链是“finding→tactic 叙事”，不是原语图搜索；
- 没有通用 gadget 注册表与组合器；
- 没有跨域工具链（二进制/逆向/密码/取证/ICS/云/AD）；
- 没有社工/公司画像；
- 没有知识采集/RAG/现场学习；
- 没有经验记忆/评测/自迭代；
- 没有 CTF 平台登录、选题、附件、提交；
- 浏览器工具未接入自主任务循环；
- 研究流水线（surface/taint/fuzz/oracle/patchdiff/campaign）未全部接入；
- 0eeb 目标可认证、可读模板，但未组合出 flag；这是链能力的证据，不是网络问题。

---

## 5. 目标架构（八层）

```text
1 对话与意图层  Conversation / Intent / Plan Approval
2 任务与治理层  Engagement / Scope / ROE / Policy / Approval
3 知识与学习层  Knowledge Graph + Vector + Live Lookup + Citations
4 推理与链层    Primitive Graph / Gadget Registry / Chain Search / Uncertainty
5 工具与执行层  Tool Catalog / Tool Forge / Sandbox Profiles / Sessions
6 领域能力层    Web/API/Cloud/AD/Binary/Crypto/Forensics/ICS/AI/Social
7 证据与报告层  Evidence / Finding / Timeline / Report / Retest
8 评测与进化层  Experience / Metrics / Benchmark / Regression / Release
```

### 5.1 组件

| 组件 | 职责 | 复用/新增 |
|---|---|---|
| `IntentDialog` | 多轮澄清、计划卡片、批准 | 演进现有「理解需求」 |
| `EngagementService` | 授权、范围、ROE、窗口、数据策略 | 新增（后端） |
| `MissionControl` | 目标感知能力路由/预算 | 现有 `mission.py` 扩展 |
| `KnowledgePlane` | 采集、解析、图谱、向量、引用 | 新增 |
| `LiveLookup` | 现场搜索/浏览器/API 查询 | 新增，复用 web_search/browser |
| `PrimitiveGraph` | 原语节点/边/前置条件/效果 | 新增 |
| `GadgetRegistry` | Java/PHP/.NET/Python/JS gadget | 新增 |
| `ChainSearch` | A*/MCTS/束搜索、回溯、风险 | 新增 |
| `Verification` | 每边验证、证据、失败反馈 | 现有扩展 |
| `ToolForge` | 生成脚本/临时工具、回归、注册 | 新增 |
| `SandboxManager` | 容器 profile、快照、配额、网络策略 | 现有 Docker 扩展 |
| `SocialEngine` | OSINT/公司画像/ pretext/审批 | 新增 |
| `CTFAdapter` | 登录/选题/附件/提交 | 新增，可选 |
| `ExperienceStore` | 假设/结果/教训/技术评分 | 新增 |
| `EvalHarness` | labs/CTF/真实环境基准 | 新增 |
| `Report` | 证据/五维/链/修复 | 现有扩展 |

---

## 6. 漏洞与领域覆盖矩阵（类别全覆盖）

> 每一类必须有：知识条目、工具、playbook、验证器、评测样本。实例 CVE 通过现场查询补全。

### 6.1 Web / API

| 类别 | 子类 | 代表来源 |
|---|---|---|
| 注入 | SQL/NoSQL/LDAP/XPath/OS 命令/SSTI/CRLF/ORM/HQL/GraphQL | OWASP A05、PortSwigger、CTF Wiki |
| 客户端 | 反射/存储/DOM XSS、mXSS、CSP、点击劫持、DOM clobbering、postMessage、原型链 | PortSwigger、HackTricks |
| 请求层 | 请求走私/desync、缓存投毒/欺骗、Host 头、CORS、重定向 | PortSwigger、安全客 |
| 文件 | 上传绕过、路径穿越、LFI/RFI、phar、zip slip、临时文件 | CTF Wiki、Seebug、HackTricks |
| 反序列化 | Java/PHP/Python/.NET/Node、gadget、JNDI、phar | PortSwigger、看雪、奇安信 |
| 认证 | 密码/MFA/OAuth/OIDC/SAML/JWT/会话固定/密码重置 | PortSwigger、OWASP A07 |
| 授权 | IDOR/BOLA/BFLA/租户隔离/功能级/字段级 | OWASP A01、PortSwigger |
| 业务 | 竞态、金额/数量/优惠券/状态机/库存/退款 | PortSwigger、实战案例 |
| API | REST/GraphQL/WebSocket/gRPC、mass assignment、rate limit | PortSwigger、OWASP API |
| 供应链 | 依赖混淆、恶意包、CI/CD、制品签名 | OWASP A03、安全客/FreeBuf |
| LLM/AI 应用 | prompt injection、RAG 投毒、工具滥用、越权、数据外泄 | OWASP LLM、奇安信 AI 安全 |

### 6.2 云 / 容器 / 基础设施

- AWS/Azure/GCP：IAM、STS、S3/Blob、Lambda/Functions、元数据、日志、密钥；
- K8s：RBAC、ServiceAccount、etcd、kubelet、网络策略、容器逃逸；
- CI/CD：GitHub Actions/GitLab/Jenkins、制品、Secrets、供应链；
- 网络：VPN、防火墙、代理、DNS、TLS、邮件网关；
- 云原生：Serverless、服务网格、IaC（Terraform/CloudFormation）。

### 6.3 AD / Windows / 企业内网

- 枚举、Kerberoast/AS-REP、ACL、委派、ADCS、NTLM relay、SMB/LDAP、Exchange、MSSQL；
- 横向、凭据、域控、信任关系、组策略、防御规避；
- 工具：Impacket、BloodHound、Certipy、Responder、Rubeus、Mimikatz（仅授权/受控）。

### 6.4 二进制 / Pwn / 逆向 / 移动

- 栈/堆/UAF/double free/格式化字符串/整数溢出/类型混淆/竞态；
- ROP/SROP/ret2libc/IO_FILE/FSOP/沙箱逃逸；
- Linux/Windows/macOS/Android/iOS/固件/浏览器 V8；
- 静态/动态/脱壳/反调试/VM/混淆/约束求解/模拟执行；
- 工具：Ghidra/IDA/radare2/gdb/pwntools/angr/z3/Frida/jadx/apktool。

### 6.5 密码学

- RSA（小 e、共模、Wiener、Coppersmith、padding、选择密文）；
- AES/DES/分组模式（ECB/CBC/CTR/CFB/OFB）、padding oracle、bit flipping；
- 流密码/PRNG/LCG/LFSR、哈希长度扩展、签名（ECDSA/DSA/EdDSA）、TLS、格、ECC、量子相关。

### 6.6 取证 / Misc

- pcap/HTTP2/DNS/USB/WiFi、内存/磁盘、日志、隐写、图片/音频、压缩包、编码、区块链、OSINT；
- 工具：Wireshark/tshark、Volatility、binwalk、steghide、exiftool、foremost、zsteg。

### 6.7 ICS / IoT / 硬件

- Modbus/DNP3/OPC UA/S7、固件提取、串口/JTAG、无线电、PLC；
- 仅在授权实验室/隔离环境。

### 6.8 社工 / OSINT / 公司画像

见第 9 节。

### 6.9 区块链 / Web3

- 智能合约重入/整数/权限/预言机/闪电贷/MEV/桥/钱包/签名重放；
- 仅授权合约/测试网；工具：Slither、Foundry、Cast、Mythril。

### 6.10 无线 / RF / 物理

- WiFi（WPA/WPS/Evil Twin）、BLE、RFID/NFC、SDR、锁具/门禁/尾随；
- 仅书面授权红队演练；遵守频谱/人身安全法规。

### 6.11 终端 / 浏览器扩展 / Electron

- 扩展权限、内容脚本、消息传递、Electron nodeIntegration/contextIsolation、自动更新；
- 供应链签名/更新劫持。

### 6.12 遗留系统 / 主机 / 大型机

- 旧版 Windows/Linux、AS/400、CICS、COBOL 服务、打印/文件共享；
- 只读优先，避免破坏业务。

### 6.13 隐私 / 数据安全

- PII 发现、数据最小化、跨境、日志泄漏、备份暴露、密钥管理；
- 数据分类/保留/脱敏；与社工/取证共享边界。

---

## 7. 攻击原语与链搜索

### 7.1 原语模型

```text
Primitive:
  id, name, domain, preconditions[], effects[], cost, risk,
  required_tools[], evidence_schema, confidence, source
```

示例：

- `http.read_file(path)`：前置=路径可控/读权限；效果=文件内容；证据=响应体/哈希；
- `http.write_file(path, content)`：前置=写权限/路径；效果=落地文件；
- `ssti.eval(expr)`：前置=模板注入；效果=表达式结果/命令；
- `deser.phar(metadata)` / `deser.java(gadget)`：前置=反序列化入口；效果=对象方法/命令；
- `cloud.metadata()`：前置=SSRF；效果=临时凭据；
- `ad.kerberoast()`：前置=域账号；效果=哈希；
- `auth.session_forge()`：前置=密钥/算法缺陷；效果=会话；
- `pivot.socks()`：前置=命令执行；效果=内网可达。

### 7.2 Gadget Registry

- Java：ysoserial 链、JNDI、Spring、Fastjson/Jackson、XStream、Shiro；
- PHP：`__destruct/__wakeup/__toString`、phar、Monolog/Laravel/Symfony gadget；
- Python：pickle、PyYAML、Jinja2；
- .NET：BinaryFormatter/ViewState/TypeConfuseDelegate；
- Node：prototype pollution→RCE、`child_process`；
- 浏览器：DOM clobbering/prototype pollution/JSONP。

每个 gadget 必须有：适用版本、前置条件、依赖库、验证方式、失败原因、来源。

### 7.3 链搜索

- 状态：`facts, access, credentials, capabilities, constraints`；
- 边：原语/工具，带前置/效果/成本/风险/置信度；
- 搜索：A*（目标距离=flag/RCE/数据）、束搜索、MCTS（不确定性）；
- 验证：每条边真实执行，失败进入负经验；
- 回溯：失败后换 gadget/入口/身份/协议；
- 输出：链 DAG + 每步证据 + 失败分支 + 置信度；
- 目标：不是“列漏洞”，而是“从入口到目标的最短可验证链”。

### 7.4 长逻辑链所需状态

- 工作记忆：当前假设、已确认事实、已排除路径、待验证；
- 子目标分解：拿会话→拿文件读→拿配置→拿凭据→拿写→RCE；
- 不确定性：置信度/证据不足时主动补侦察，不硬打；
- 失败反思：为什么失败、缺哪个前置、下一步最小验证；
- 预算：请求/时间/token/风险，超限停止并报告。

---

## 8. 知识层与现场学习

### 8.1 来源（必须支持，按优先级）

| 类型 | 来源 |
|---|---|
| 标准 | OWASP Top 10/WSTG/API/LLM、MITRE ATT&CK、CWE Top 25、CAPEC、NVD/CVE、CVSS |
| 实验室 | PortSwigger Web Security Academy、OWASP Juice Shop、HackTheBox/TryHackMe（账号） |
| CTF | CTF Wiki、picoCTF、CTFtime 题档（仅通用技术，不用题解） |
| 工具/模板 | Nuclei Templates、Exploit-DB、Metasploit、PayloadsAllTheThings、HackTricks |
| 中文社区 | Seebug Paper、安全客、FreeBuf、看雪、奇安信攻防社区、先知社区 |
| 厂商 | 微软/Adobe/Oracle/VMware/Cisco/Fortinet 等安全公告 |
| 代码 | GitHub Advisory/OSV、依赖生态、源码仓库 |
| 社工 | 公司官网、招聘、证书透明、DNS、WHOIS、公开新闻、授权数据源 |

补充入口：[OWASP WSTG](https://owasp.org/www-project-web-security-testing-guide/)、[CWE Top 25](https://cwe.mitre.org/top25/)、[CAPEC](https://capec.mitre.org/)、[Exploit-DB](https://www.exploit-db.com/)、[GitHub Advisory](https://github.com/advisories)、[OSV](https://osv.dev/)、[Metasploit](https://www.metasploit.com/)。

### 8.2 采集管道

```text
Connector -> Fetch（API/RSS/sitemap/browser）
 -> Parse/Readability -> Dedup -> Language
 -> Extract（CVE/product/version/technique/tool/payload/precondition/effect）
 -> Quality/Trust -> Human review（高风险/低质量）
 -> Vector + Graph + Metadata
 -> Retrieval（BM25+vector+graph） -> Citation
```

- 遵守 robots/ToS/rate limit；优先官方 API/RSS；
- 用户可提供论坛 URL/账号/Cookie，按授权采集；
- 不存整篇付费内容；存结构化摘要、短引用、链接；
- 版本/时间/过期标记；冲突来源并列；
- 采集失败/登录墙要显式报告，不假装“已学习”。

### 8.3 现场查询

- 未知 CVE/产品：NVD/厂商/GitHub Advisory/Exploit-DB/搜索引擎；
- 未知技术：官方文档/PortSwigger/HackTricks/CTF Wiki；
- 查询结果必须带 URL/时间/置信度；
- 不能把搜索结果当命令执行；先验证；
- 无网络/被墙时降级本地知识并标注。

### 8.4 无题解约束（硬性）

- 解题/打靶时，禁止按 challenge 名称、URL、flag、题解标题搜索；
- 检索 query 脱敏；CTF writeup 域名/具体题解排除；
- 只允许通用技术/机制/工具文档；
- 报告记录知识来源，审计可查；
- 赛后可以把“机制”入库，但不能把具体题解/flag 写成模板。

---

## 9. 社会工程 / OSINT / 公司画像

### 9.1 目标

在**明确授权**的红队/钓鱼演练中，理解目标组织的人、流程、技术、供应商，设计可验证的社会工程假设；不是无差别诈骗。

### 9.2 公司画像 Schema

```text
CompanyProfile:
  legal_name, brand, industry, size, revenue, locations, timezone, language
  products, customers, suppliers, partners, recent_news, M&A, incidents
  tech_stack (MX, DNS, certs, headers, SaaS, cloud, email gateway, VPN)
  org_structure (departments, roles, names where public/authorized)
  communication (email format, phone, chat, social)
  security_posture (MFA, awareness, reporting, EDR, email auth SPF/DKIM/DMARC)
  compliance (GDPR/PCI/ISO), remote/hybrid, hiring, third parties
```

### 9.3 OSINT 采集

- 官网/新闻/招聘（技术栈、邮箱格式、组织）；
- 证书透明、DNS、WHOIS、ASN、子域；
- GitHub/GitLab 泄露、公开文档、云存储；
- 社交平台公开信息（遵守平台 ToS/隐私）；
- 供应商/外包/邮件网关/云厂商；
- 授权提供的泄露数据/内部文档；
- 物理位置/门禁/快递/前台流程（仅授权红队）。

### 9.4 社工 playbook

- 目标：凭据/访问/信息/执行；
- 渠道：邮件、电话、短信、IM、物理、供应商；
- pretext：IT 支持、合规审计、招聘、发票、供应商、密码到期、会议邀请；
- 成功判据：点击/回复/提供信息/转接/门禁；
- 记录：时间线、话术、目标反应、证据、风险；
- 保护：不采集真实密码/不安装恶意软件（除非授权）、不骚扰个人、不超范围；
- 人工审批：每次真实外发前审批；演练使用受控域名/邮箱；
- 报告：组织弱点、流程、培训建议，不暴露个人隐私。

### 9.5 心理学/业务分析

- 攻击者视角：最省力路径、信任链、权限边界、时间压力；
- 防御者视角：检测点、告警、流程；
- 现有 `psychology-model-guide.md`、五维报告可扩展为 `behavior` lens。

---

## 10. 工具与隔离执行（放开手脚，但不失控）

### 10.1 沙箱 Profile

| Profile | CPU/RAM | 时长 | 磁盘 | 网络 | 适用 |
|---|---|---|---|---|---|
| standard | 4c/8G | 60m | 20G | 目标+知识白名单 | 常规 Web/API |
| deep | 8c/16G | 2h | 50G | 目标+工具源+知识 | 代码审计/二进制/云 |
| aggressive | 16c/32G | 4h | 100G | 授权范围+研究白名单 | 复杂链/逆向/大规模 |
| custom | 用户指定 | 用户指定 | 用户指定 | 用户指定 | 红队/特殊 |

- 用户可提升配额；高风险动作（写文件/命令执行/社工/云变更）单独审批；
- 不允许挂宿主 docker socket；不允许 host network；快照/回滚；
- 网络代理记录所有出站；目标 scope 强制；
- 允许安装工具/编译/起本地服务/raw socket（在容器内）；
- 每个任务独立 workspace；证据/产物持久化。

### 10.2 工具目录（至少）

- 侦察：nmap/masscan/httpx/ffuf/feroxbuster/amass/subfinder/dnsx；
- Web：Burp/ZAP/mitmproxy/sqlmap/nuclei/nikto/commix/tplmap；
- 代码：semgrep/codeql/joern/bandit/gitleaks/trufflehog；
- 二进制：ghidra/radare2/gdb/pwntools/ROPgadget/one_gadget/angr/z3；
- 密码：hashcat/john/RsaCtfTool/sage（可选）；
- AD/云：impacket/bloodhound/certipy/responder/awscli/az/kubectl/trivy；
- 取证：tshark/volatility/binwalk/foremost/exiftool/zsteg；
- 浏览器：Playwright；
- 自研：ToolForge 生成的临时脚本/工具。

### 10.3 ToolForge 与 Browser

- AI 根据任务生成 Python/JS/Go 脚本；
- 在沙箱执行，返回结构化输出；
- 自动测试/回归；合格后注册为临时工具；
- 记录作者/输入/输出/依赖/风险/有效期；
- 禁止直接改平台源码/宿主配置；代码审查后可转正式工具。

Browser Agent 能力（仅授权 scope）：

- 登录/表单/点击/上传/下载/截图/HAR；
- 注入 JS、读取 DOM/localStorage、拦截请求；
- 在沙箱内编辑本地 HTML/JS/模板做 payload 验证；
- 不修改第三方生产页面；不绕验证码/ToS。

---

## 11. 持续学习与自迭代

### 11.1 经验模型

```text
Lesson:
  task, target_type, hypothesis, tool, params, outcome,
  failure_reason, evidence, cost, confidence, source
```

- 成功链→模板/原语边；
- 失败→负经验/前置条件缺失；
- 同技术在不同目标的效果评分；
- 任务结束自动写经验，人工可纠正。

### 11.2 评测

- 基准：PortSwigger labs、OWASP Juice Shop、CTF Wiki/CTF 题、HTB/TryHackMe（授权账号）、企业内部靶场；
- 指标：分类 solve rate、中位时间、请求数、token、链深度、误报、证据完整度、无题解审计；
- 每次能力更新跑回归；不达标不发布。

### 11.3 训练路线

1. RAG/经验记忆（不训练权重，先解决知识）；
2. 工具轨迹 SFT（成功/失败轨迹，人工过滤）；
3. 偏好优化（成功链 > 失败链 > 无效重复）；
4. 小规模 LoRA/蒸馏（成本可控）；
5. 人工红队评估，防止过拟合/题解泄漏。

### 11.4 自迭代闭环

```text
失败/新题 -> 根因 -> 新原语/工具/模板 -> 单测 -> 评测 -> 人工审核 -> 发布 -> 监控
```

不能自动把网上 writeup 直接变成能力；必须抽象成机制并验证。

---

## 12. CTF 平台适配（可选，不是目标）

### 12.1 能力

- 用户提供平台 URL/账号/密码/验证码/2FA；
- 浏览器登录；会话加密保存；
- 题目列表/分类/分值/状态/附件；
- 选择题目（用户目标/类别/难度/未解）；
- 下载附件到沙箱；
- 解题、提交 flag、验证、记录；
- 失败保存卡点，换策略。

### 12.2 适配器接口

```text
login(credentials) -> session
list_challenges(filters) -> Challenge[]
open_challenge(id) -> ChallengeDetail
download_attachment(id) -> file
submit_flag(id, flag) -> Result
```

支持 CTFd/自定义平台 DOM/API；验证码/2FA 人工接管；遵守平台规则；不绕反爬。

### 12.3 无题解

同 8.4：解题时不查题解；只用通用知识；审计。

---

## 13. 治理、安全、合规

- 授权：Engagement 必须有 authorization/ROE；无授权只允许自有资产/明确靶场；
- 范围：域名/IP/账号/仓库/云资源白名单；排除项；
- 高风险动作：写文件、命令执行、社工、云变更、AD 变更需审批；
- 数据：最小化、加密、保留期、脱敏；证据访问控制；
- 隐私：社工不收集不必要的个人信息；
- 生产保护：只读优先、限速、维护窗口、回滚；
- 供应链：工具/模板签名/来源；
- 审计：谁在何时对什么做了什么，模型/工具/输入/输出；
- 失败安全：网络/工具失败如实报告，不伪造 finding；
- 模型安全：prompt injection 隔离、工具输出不可信、密钥不进入上下文；
- 合规：遵守当地法律、平台 ToS、robots、漏洞披露规则。

---

## 14. 分阶段计划（P0–P8）

> 每阶段可独立验收；未过验收不进入下一阶段。时间以团队规模估算，不是承诺。

### P0 规格与基线（1 周）

**目标**：冻结需求/现状/评测基线，不写功能代码。

交付：

- 本规格书评审通过；
- 现有能力 inventory（第 4 节）；
- 10 个真实/靶场基准任务清单；
- 数据模型/接口草案；
- 无题解 guard 规则；
- 安全/合规 checklist。

验收：

- 新窗口能只读本文件复述目标/边界/阶段；
- 基线测试全绿（1061/83/15/188）；
- 基准任务可重复执行并有当前分数。

### P1 对话与 Engagement（2 周）

**目标**：自然语言意图→确认→计划→批准→执行。

交付：

- `IntentDialog` 多轮澄清；
- `Engagement/ROE/Scope` 模型与 UI；
- 计划卡片/审批/暂停/恢复；
- 凭据保险箱；
- 审计日志。

验收：

- 用户只输入一段自然语言，系统能复述目标/范围/约束并问不超过 3 个关键问题；
- 不展示参数表单；计划可读；
- 未批准不执行高风险动作；
- 现有 AI 测试不回归。

### P2 知识层与现场学习（3 周）

**目标**：本地知识 + 现场查询 + 引用 + 持续更新。

交付：

- 连接器：OWASP/PortSwigger/CTF Wiki/HackTricks/ATT&CK/CWE/CAPEC/NVD/Nuclei/Seebug/安全客/FreeBuf/看雪/奇安信/先知；
- 解析/去重/抽取/embedding/graph；
- 混合检索/引用；
- 现场搜索 fallback；
- 版本/过期/冲突；
- 无题解过滤。

验收：

- 任选 20 个 CVE/技术问题，返回带 URL 的答案，无编造；
- 本地没有的新 CVE 能现场查到并引用；
- 搜不到时明确说“不知道”，不伪造；
- 题解/flag 查询被拦截并审计。

### P3 原语图与链搜索（4 周）

**目标**：从 finding 列表升级为可执行链。

交付：

- Primitive schema/Graph；
- GadgetRegistry（Java/PHP/Python/.NET/Node 最小集）；
- ChainSearch（A*/束搜索/回溯）；
- 每边验证/证据；
- 失败负经验；
- 与 attack_tree/attack_chain 合并。

验收：

- 3 条预定义链（文件读→配置→凭据；上传→写模板→RCE；SSRF→元数据→云凭据）在 lab 复现；
- 每步有证据；失败能回溯；
- 不再输出“无证据的链”。

### P4 工具工坊与沙箱（3 周）

**目标**：自由但不失控的执行环境。

交付：

- standard/deep/aggressive profile；
- 网络代理/scope/审计；
- 工具目录；
- ToolForge 生成/执行/回归/注册；
- 快照/回滚；
- 资源/时间/磁盘配额。

验收：

- 能在 8c/16G/2h 内跑自定义脚本/编译/起服务；
- 出站只到目标/白名单；越界阻断；
- 高风险动作审批；
- 任务结束可回滚。

### P5 领域能力包（6–10 周，可分波）

**目标**：跨域能力，不是只 Web。

波次：

1. Web/API 高级（请求走私、缓存、OAuth、GraphQL、WebSocket、LLM 应用）；
2. 云/K8s/CI-CD；
3. AD/Windows/内网；
4. 二进制/Pwn/逆向/移动；
5. 密码/取证/Misc/ICS；
6. 社工/OSINT（第 9 节）；
7. 供应链。

每包交付：知识条目、工具、playbook、验证器、lab/评测、报告模板。

验收：每包至少 5 个 lab/案例通过；证据完整；无越权。

### P6 学习与评测（4 周，与 P5 并行）

**目标**：经验记忆、效果评分、自迭代。

交付：

- ExperienceStore；
- 技术/工具效果评分；
- Benchmark harness；
- 失败根因分类；
- SFT/偏好数据管道（可选）；
- 回归门禁。

验收：

- 同类别任务第二次成功率提升；
- 失败原因可解释；
- 新能力上线前自动回归；
- 无题解审计通过。

### P7 CTF 平台适配（可选，2 周）

**目标**：账号登录、选题、附件、提交。

交付：CTFAdapter、Browser 登录、ChallengeManager、Submit、审计。

验收：

- 用测试账号在 1 个平台完成 5 道 easy；
- 不查题解；
- 提交结果可验证。

### P8 性能/可靠性/部署（持续）

- 并发/限流/缓存/超时；
- 事件不重复、断线恢复；
- 资源隔离/多租户；
- 观测（指标/日志/追踪）；
- 一键部署/离线镜像/升级/回滚；
- 文档/用户手册。

验收：压测/故障注入/升级回滚演练通过；无 P0/P1 回归。

---

## 15. 验收标准（总）

### 15.1 产品验收

1. 用户用自然语言描述真实目标，系统能确认意图并生成计划；
2. 系统在授权范围内完成至少一条真实链（侦察→假设→验证→证据→报告）；
3. 遇到本地没有的 CVE/技术，能现场查询/学习并引用；
4. 能在隔离环境运行自定义脚本/工具，资源可调；
5. 能输出可复现证据、影响、修复建议；
6. 失败时给出根因/下一步，不伪造；
7. 社工模块在授权演练中能生成公司画像/pretext/报告，且有人工审批；
8. 可选：CTF 平台登录/选题/提交，且无题解。

### 15.2 工程验收

- 测试：AI/后端/前端/引擎全绿；
- 性能：任务 P95 时延/资源/成本有基线；
- 安全：scope/egress/审批/审计/密钥；
- 可观测：每步事件/证据/引用；
- 可回滚：镜像/数据库/配置；
- 文档：新窗口可独立接手。

### 15.3 “全漏洞”验收

不以“收录文章数”验收；以：

- 第 6 节类别矩阵每类有知识/工具/验证；
- 随机 50 个 CVE（含新 CVE）可现场查询并给出利用条件；
- 未知漏洞机制题可推理；
- 引用可追溯；
- 题解/flag 不进入解题路径。

---

## 16. 关键决策与待确认

1. **社工边界**：是否允许真实外发钓鱼/电话？需要客户书面授权、受控域名、人工审批；默认只做 OSINT + 演练方案。
2. **沙箱激进程度**：aggressive 是否允许更大网络/安装任意包；建议按 Engagement 配置。
3. **知识采集**：论坛登录/Cookie 由用户提供；是否允许保存全文？建议只存结构化摘要+短引用。
4. **模型训练**：先 RAG/经验，后 SFT/LoRA；需要 GPU/数据预算。
5. **CTF 平台**：优先支持哪些平台（CTFd/自定义）；只做授权账号。
6. **生产变更**：是否允许写操作/云变更；默认只读，写操作逐次审批。
7. **数据保留**：证据/凭据保留期与脱敏策略。

---

## 17. 风险

| 风险 | 影响 | 缓解 |
|---|---|---|
| 过度自动化导致误伤 | 生产事故 | scope/ROE/审批/只读默认/回滚 |
| 知识污染/题解泄漏 | 作弊/错误结论 | 来源分级/无题解 guard/人工审核 |
| 工具/脚本逃逸 | 宿主风险 | 容器/无 docker socket/网络代理/快照 |
| 模型幻觉 | 假 finding | 证据门禁/验证器/引用 |
| 成本/时延 | 不可用 | 预算/缓存/并发/分层模型 |
| 社工滥用 | 法律/伦理 | 授权/审批/受控演练/隐私 |
| 供应链 | 工具被投毒 | 签名/固定版本/隔离 |

---

## 18. 新窗口交接：从这里开始

### 18.1 必读顺序

1. 本文件；
2. `docs/AI-MISSION-CONTROL.md`（当前能力）；
3. `docs/UX-20261030.md`（UI/登录/报告/事件）；
4. `docs/HANDOFF-20261030-final.md`（部署/测试）；
5. `docs/ZERO-DAY-RESEARCH.md`、`docs/INTENT-ENGINE.md`；
6. 代码：`ai-platform/app/agents/{mission,orchestrator,verification,planner_agent,recon,research_bridge}.py`；
7. `frontend/src/views/AiPentest.vue`。

### 18.2 当前基线

- sentinel HEAD `7360527`；
- docker HEAD `9dd6788`；
- AI 1061 / backend 83 / frontend 15 / engine 188；
- UI `https://localhost` 200；
- 已知未解：`0eeb...` 可认证、可读模板，未组合出 flag；不要声称已打穿。

### 18.3 开工顺序

- 先做 P0 评审，不改功能；
- P1 对话/Engagement；
- P2 知识层；
- P3 链；
- P4 沙箱/工具；
- P5 领域包；
- P6 学习/评测；
- P7 CTF 可选；
- P8 性能/部署。

### 18.4 不得破坏

- 现有「理解需求」交互；
- 登录持久化/权限；
- 事件 `since` 去重；
- 真实基线/认证 session；
- 报告/证据/五维；
- 一键部署/离线镜像；
- 现有测试。

### 18.5 测试命令

```powershell
cd D:\projects\sentinel\ai-platform
$env:PYTHONPATH="."
py -3.10 -m pytest tests -q

cd D:\projects\sentinel\backend
mvn -o test

cd D:\projects\sentinel\frontend
npx vitest run

cd D:\projects\sentinel\engine
py -3.10 -m pytest tests/tests -q
```

### 18.6 新窗口启动提示词（可直接粘贴）

```text
你是 Sentinel-X 的 AI 能力负责人。先读：
D:\projects\sentinel\docs\AI-CAPABILITY-ROADMAP.md
再读 docs/AI-MISSION-CONTROL.md、docs/UX-20261030.md、docs/HANDOFF-20261030-final.md。
当前只做 P0 规格评审，不改代码。
要求：
1. 保留现有「理解需求」对话交互；
2. 以真实授权环境为主，CTF 只是可选评测；
3. 任何实现都不得依赖题解/flag 搜索；
4. 先给计划/验收/风险，得到“开工”后再写代码；
5. 不破坏现有 1061/83/15/188 测试和 Docker 部署。
```

---

## 19. 完成定义（DoD）

一个能力只有同时满足以下条件才算完成：

1. 有明确输入/输出/前置条件；
2. 有工具/原语/链的实现；
3. 有单元/集成/端到端测试；
4. 有证据/引用/失败处理；
5. 有权限/scope/审批；
6. 有性能/成本数据；
7. 有文档/示例；
8. 通过回归；
9. 不依赖题解；
10. 新窗口可独立复现。

---

## 附录 A：当前文件地图

- 对话/UI：`frontend/src/views/AiPentest.vue`、`frontend/src/views/LoginView.vue`；
- API：`backend/.../PentestAgentController.java`、`AgentProxyService.java`；
- AI 编排：`ai-platform/app/agents/orchestrator.py`；
- 能力路由：`mission.py`；
- 验证：`verification.py`；
- 规划：`planner_agent.py`、`planning.py`；
- 侦察：`recon.py`；
- 研究：`research_bridge.py`、`app/research/*`；
- 引擎：`engine_baseline.py`、`app/agent/executor.py`；
- 认证：`auth_bootstrap.py`、`app/collector/session.py`；
- 报告：`runner.py`、`FindingController`；
- 测试：`ai-platform/tests/*`、`backend/src/test/*`、`frontend/src/**/*.test.js`。

## 附录 B：参考来源

- [OWASP Top 10:2025](https://top10.owasp.org/2025/)
- [MITRE ATT&CK](https://attack.mitre.org/)
- [PortSwigger Web Security Academy](https://portswigger.net/web-security/all-materials)
- [CTF Wiki](https://ctf-wiki.org/)
- [HackTricks](https://book.hacktricks.xyz/zh/pentesting-web/web-vulnerabilities-methodology)
- [Seebug Paper](https://paper.seebug.org/)
- [安全客](https://www.anquanke.com/)
- [FreeBuf](https://www.freebuf.com/)
- [看雪](https://bbs.kanxue.com/)
- [奇安信攻防社区](https://forum.butian.net/)
- [先知社区](https://xz.aliyun.com/)
- [Nuclei Templates](https://github.com/projectdiscovery/nuclei-templates)

---

**本文件是需求与阶段计划，不是实现。新窗口在得到“开工”指令前，不得改代码。**
