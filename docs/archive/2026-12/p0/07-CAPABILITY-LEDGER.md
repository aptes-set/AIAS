> **2026-12-08 注**：CP 系列已封存，本文为历史口径，不再作为当前能力/完成度依据。
> 当前状态看 [../00-CURRENT-STATE.md](../00-CURRENT-STATE.md) 与 [../P2-P3-P4-ACCEPTANCE-REPORT-2026-12-08.md](../P2-P3-P4-ACCEPTANCE-REPORT-2026-12-08.md)；
> 封存规则见 [../00-RULES.md](../00-RULES.md) 与 [../CP任务计划现状总结.md](../CP任务计划现状总结.md)。

# P0-07 · 能力台账（Capability Ledger）

> 这是需求/能力基线，不是当前完成度声明。当前状态以 [../00-CURRENT-STATE.md](../00-CURRENT-STATE.md) 为准；本表中的 ✅/🟨 只代表编写台账时的相对判断。

> 用途：**规格书里的每一个能力要求都在这张表里有 ID、有归宿、有验收方式。**
> 铁律：**只许更强，不许缺席。** 任何一项如果做不到，必须在"状态"列写原因并经你确认，
> 不允许悄悄删掉、不允许用"可选"当借口无限期推迟（标注 `可选` 的项也要有归宿，只是优先级低）。
>
> 状态：`✅` 已达 / `🟨` 部分 / `🟥` 未开始 / `⏳` 计划中
> 归宿：阶段 + 预计实现位置
> "更强"列：本 ADR 体系下，该项**超出规格书**的增强承诺

---

## 0. 用法（每个阶段收口时必做）

1. 该阶段负责的 ID 逐条对照，状态改为实测结果；
2. 任何从 `✅` 退回 `🟨` 的条目要写原因（回归了就是回归了，别粉饰）；
3. 新增能力**必须追加新 ID**，不许改旧 ID 的含义；
4. 阶段验收报告引用本表，而不是引用"我记得做过了"。

---

## 1. 对话与意图（规格书 §2）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-UX-01 | 自然语言复述目标/范围/约束/授权/窗口 | 🟨 有 `analyze_intent` 与 `summary`，但缺授权/窗口 | P1 | 复述必须"可逐项纠错"（每项一个改按钮），不是一段话 |
| C-UX-02 | 缺信息时反问，**不超过 3 个关键问题** | ✅ 已实现（按严重度排序、可跳过、带默认假设） | 已完成 | 按"卡住执行的严重度"排序，只问前 3 个；可跳过并记默认假设 |
| C-UX-03 | 不堆参数表单，计划卡片人类可读 | ✅ | P1 强化 | 计划卡片显示"预计请求数/风险点/审批点"三列 |
| C-UX-04 | 理解 8 类自然语言要素（目标/意图/范围/授权/约束/凭据/输出/风险偏好） | 🟨 缺授权/输出/风险偏好 | P1 | 缺授权时**拒跑**（可配置），不再是 WARN |
| C-UX-05 | 结构化 `Engagement/IntentProfile/Plan` | 🟨 见 04-CONTRACTS | P1 | Plan 批准后**冻结**，改计划必须重新审批 |
| C-UX-06 | 计划包含：成功标准/范围/阶段/工具/请求量/风险动作/停止条件/证据策略 | 🟨 缺"风险动作与审批点" | P1 | 每个阶段自带预算与 `approval_required` |
| C-UX-07 | 高风险动作前请求批准 | 🟥 | P1 | 审批可"只批这一次"或"本任务内同类都批"，后者记审计 |

## 2. 任务与治理（规格书 §13）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-GOV-01 | 授权书编号/客户/联系人/时间窗口 | 🟨 仅 `authorization_ref` 一列 | P1 | 授权作为 Engagment 必填；缺失默认拒跑（可配置放行但报告标注"未授权"） |
| C-GOV-02 | 范围白名单 + 排除项 | 🟨 已实现（`isTargetAllowed` + 内核 `ScopePolicy`），默认开关关闭 | P1 收口 | 在**内核**强制（ADR-004），任何工具绕不过 |
| C-GOV-03 | 高风险动作审批（写文件/命令执行/社工/云变更/AD 变更） | 🟨 表+API+内核策略+编排器暂停已完成，缺前端面板 | P1 收口 | 审批粒度=原语动作，不是"模型想法" |
| C-GOV-04 | 数据最小化/加密/保留期/脱敏/访问控制 | 🟨 凭据保险箱已加密+脱敏；保留期清理任务未做 | P6 收口 | 凭据 30 天、证据 180 天自动过期；导出报告自动脱敏 |
| C-GOV-05 | 隐私：社工不采集不必要个人信息 | 🟥 | P5 | 采集项白名单 + 报告自动遮蔽 |
| C-GOV-06 | 生产保护：只读优先/限速/维护窗口/回滚 | 🟨 只读是约定非强制 | P1/P4 | ROE 的 `read_only` 在**内核**强制为"禁止写类原语" |
| C-GOV-07 | 供应链：工具/模板签名与来源 | 🟨 版本钉死部分 | P4 | 每个工具/模板记录 `source + version + 校验和` |
| C-GOV-08 | 审计：谁/何时/对什么/模型/工具/输入/输出 | 🟨 `operation_log` 无 task_id | P1 | 决策级审计（prompt 哈希、模型、参数、判定），支持回放 |
| C-GOV-09 | 失败安全：网络/工具失败如实报告，不伪造 | ✅ | 持续 | 加"降级标记"：功能未启用/数据缺失时报告显式声明 |
| C-GOV-10 | 模型安全：注入隔离/工具输出不可信/密钥不进上下文 | 🟨 有 `untrusted.py`、间接注入防护 | P1/P5 | 统一脱敏器（日志/prompt/事件三处同一实现） |
| C-GOV-11 | 合规：法律/ToS/robots/披露规则 | 🟨 爬虫有 robots | P2 | 采集器强制 robots + 速率 + 来源记录 |

## 3. 知识与现场学习（规格书 §8）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-KNO-01 | 本地知识库（标准/实验室/CTF/工具/中文社区/厂商/代码/社工） | 🟨 58 篇 + CVE 库 | P2 | 按"类别 × 来源"覆盖矩阵打分，缺口可视化 |
| C-KNO-02 | 采集管道（Connector→Fetch→Parse→Dedup→Extract→Quality→Review→入库） | 🟨 抓取/解析/去重/入库已通；抽取与人工审核未做 | P2 第三波 | 每条记录带 `source_url/fetched_at/ttl`，缺元数据直接丢弃 |
| C-KNO-03 | 混合检索（BM25 + 向量 + 图） + 引用 | 🟨 本地 BM25+向量；现场查询已带 citations/refused | P2 第二波 | 返回 `citations[] + refused + stale`（ADR-006） |
| C-KNO-04 | 现场查询（NVD/厂商/GitHub Advisory/Exploit-DB/搜索引擎） | 🟨 6 个来源 + 引用 + 拒绝；Exploit-DB/搜索未接 | P2 第二波 | 查不到必须 `refused=true`，编造一题即判失败 |
| C-KNO-05 | 版本/过期/冲突处理 | 🟥 | P2 | 冲突并列返回并标 `conflict=true`，不自动选一个 |
| C-KNO-06 | 无题解约束（硬性） | 🟨 检索工具已接三层拦截；现场查询/浏览器通道待建 | P2 收口 | 三层拦截（意图/查询/结果）+ 审计；误拦也要计分 |
| C-KNO-07 | 未知漏洞可推理（source→sink、差分、fuzz、oracle） | 🟨 代码在、未接入编排 | P3/P5 | fuzz/oracle/patchdiff/campaign 接入主循环（现在只有 HTTP 路由） |

## 4. 原语与链（规格书 §7）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-CHA-01 | 原语模型（前置/效果/成本/风险/工具/证据/置信/来源） | ✅ 12 原语已落库 + 图可查询 | 已完成 | 加 `failure_modes`/`retry_space`/`verification`（ADR-003） |
| C-CHA-02 | Gadget 注册表（Java/PHP/.NET/Python/JS/浏览器） | 🟨 7 条已入库并进图（java/php/python/dotnet/node）；浏览器 gadget 未做 | P3 第五波 | 每个 gadget 带适用版本 + 前置 + 验证方式 + 失败原因 |
| C-CHA-03 | 链搜索（A*/束/MCTS） | 🟨 前向 BFS/束搜索已跑通三条链；未接主循环 | P3 第二波 | A* + 束搜索优先；**反向规划**（从目标倒推）是规格书没有的增强 |
| C-CHA-04 | 每边验证 + 证据 | ✅ 有实现器的边强制 control/probe/signal；无实现器降级 LLM（不保证） | 已完成 | 边的验证 = ADR-005 三元组，无证据的边不存在 |
| C-CHA-05 | 失败回溯 + 负经验 | ✅ 失败写否定事实 + 剪枝，可随快照续跑 | 已完成 | 失败自动生成 `negated` 事实，搜索不重复踩坑 |
| C-CHA-06 | 输出链 DAG + 每步证据 + 失败分支 + 置信度 | ✅ 报告有链图（文本 DAG）+ 逐步对照 + 事实 + 缺什么；置信度未单独输出 | 已完成 | 输出"下一步最优动作 + 备选 + 缺什么前置"（比整条链更有用） |
| C-CHA-07 | 工作记忆/子目标分解/不确定性/预算 | 🟨 有 DAG 与预算 | P3 | 显式"已排除路径"集合，防止绕圈 |

## 5. 工具与执行（规格书 §10）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-TOOL-01 | 沙箱 profile：standard/deep/aggressive/custom | ✅ 任务级 bwrap 环境 + profile + 快照/回滚（P4-1/P4-2） | P4 完成 | 任务级容器 + 快照 + 回滚（不是"扩展 Docker"，是重写执行层） |
| C-TOOL-02 | 网络代理 + scope 强制 + 出站审计 | ✅ 内核 EgressPolicy 强制 + runner 每任务代理白名单 + 审计（P4-3） | P4 完成 | 唯一出口，工具层不允许自己出网（测试守护） |
| C-TOOL-03 | 工具目录（≥40 个专业工具） | 🟨 22 个可用 | P4/P5 | 工具带元数据（原语/风险/前置），LLM 按前置选工具而非按名字猜 |
| C-TOOL-04 | ToolForge：生成/执行/回归/注册临时工具 | ✅ 回归门禁 + 运行时注册 + 落盘哈希校验 + 审计（P4-4） | P4 完成 | 生成的脚本必须过回归才能注册，注册后进审计 |
| C-TOOL-05 | Browser Agent（登录/表单/上传/下载/截图/HAR/注入 JS/拦截请求） | 🟨 `browser_capture` 未进主循环 | P4 | 浏览器作为"原语实现者"接入（`can_control_input` 的一条 grounding 通道） |
| C-TOOL-06 | 资源/时间/磁盘配额 | ✅ profile → rlimit（CPU/AS/FSIZE）+ 磁盘软配额 + `resource_exceeded`（P4-5） | P4 完成 | 按 profile 配额；超限可解释（哪个资源、哪一步） |

## 6. Web / API 覆盖（规格书 §6.1，11 类）

| ID | 类别 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-WEB-01 | 注入（SQL/NoSQL/LDAP/XPath/OS 命令/SSTI/CRLF/ORM/HQL/GraphQL） | 🟨 SQLi、命令注入、部分 SSTI | P3/P5 | 每类都要有"原语 + 判定器 + lab"，当前只有 3 类完整 |
| C-WEB-02 | 客户端（反射/存储/DOM XSS、mXSS、CSP、点击劫持、DOM clobbering、postMessage、原型链） | 🟨 JS 污点分析 | P5 | 无头浏览器验证（DOM XSS 必须真执行，不能靠正则） |
| C-WEB-03 | 请求层（走私/desync、缓存投毒/欺骗、Host 头、CORS、重定向） | 🟨 CORS/重定向弱 | P5 | 走私需要原始 TCP + 差分，`raw_http` 已具备基础 |
| C-WEB-04 | 文件（上传绕过/穿越/LFI/RFI/phar/zip slip/临时文件） | ✅ 较完整 | P3 强化 | 上传→写入→执行 作为完整链（B02） |
| C-WEB-05 | 反序列化（Java/PHP/Python/.NET/Node/gadget/JNDI/phar） | 🟨 PHP/phar playbook | P3 | 只做"有 gadget + 可验证"的；没 gadget 就明确说"入口存在但无可用链" |
| C-WEB-06 | 认证（密码/MFA/OAuth/OIDC/SAML/JWT/会话固定/重置） | ✅ JWT/OAuth/IDOR 较全 | P5 | 会话固定与重置流程补全 |
| C-WEB-07 | 授权（IDOR/BOLA/BFLA/租户隔离/功能级/字段级） | ✅ IDOR/BOLA | P5 | 双账号对照成为**强制**（B04 靠它评分） |
| C-WEB-08 | 业务（竞态/金额/优惠券/状态机/库存/退款） | ✅ 状态机 + 并发 | P5 | 竞态用真并发（已具备），并给"前后状态对照"证据 |
| C-WEB-09 | API（REST/GraphQL/WebSocket/gRPC/mass assignment/限流） | 🟨 GraphQL 有 | P5 | gRPC/WS 需新工具 |
| C-WEB-10 | 供应链（依赖混淆/恶意包/CI-CD/制品签名） | 🟥 | P5 | 只读检测（不投毒），输出"可被利用的发布链" |
| C-WEB-11 | LLM/AI 应用（prompt injection/RAG 投毒/工具滥用/越权/外泄） | ✅ `ai_security` 112 例 | P5 强化 | 与"真实 LLM 应用"打通（现在是离线扫描） |

## 7. 云 / 容器 / 基础设施（§6.2）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-CLOUD-01 | AWS/Azure/GCP（IAM/STS/S3/Lambda/元数据/日志/密钥） | 🟥 仅元数据原语规划 | P5 | 只读枚举 + 权限提升路径（不实际提权） |
| C-CLOUD-02 | K8s（RBAC/SA/etcd/kubelet/网络策略/容器逃逸） | 🟨 匿名/RBAC 已验证（CP-7） | P5 | 逃逸只做"可行性判定"，不真逃 |
| C-CLOUD-03 | CI/CD（GitHub Actions/GitLab/Jenkins/制品/Secrets） | 🟥 | P5 | 只读审计 + 泄露检测 |
| C-CLOUD-04 | 网络（VPN/防火墙/代理/DNS/TLS/邮件网关） | 🟨 协议探测 | P5 | 邮件安全（SPF/DKIM/DMARC）纳入 |
| C-CLOUD-05 | 云原生（Serverless/服务网格/IaC） | 🟥 | P5 | IaC 静态扫描（Terraform/CFN） |

## 8. AD / Windows / 内网（§6.3）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-AD-01 | 枚举 / Kerberoast / AS-REP | 🟥 | P5 | 只做只读票据请求，不做爆破 |
| C-AD-02 | ACL / 委派 / ADCS / NTLM relay | 🟥 | P5 | relay 只做判定，不实际改配置 |
| C-AD-03 | SMB / LDAP / Exchange / MSSQL | 🟨 SMB/MSSQL 协议探测 | P5 | 加 LDAP 查询（只读） |
| C-AD-04 | 横向 / 凭据 / 域控 / 信任 / GPO | 🟥 | P5 | 只给路径与证据，不执行横向动作（除非审批） |
| C-AD-05 | 工具：Impacket/BloodHound/Certipy/Responder/Rubeus/Mimikatz | 🟥 | P5 | Mimikatz/Responder 默认禁用，需显式授权开关 |
| C-AD-06 | 防御规避 | 🟥 | P5 | **降级为"检测面评估"**（不做规避，只报"哪些动作会被检测到"） |

## 9. 二进制 / 逆向 / 移动（§6.4）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-BIN-01 | 栈/堆/UAF/double free/格式化/整数/类型混淆/竞态 | 🟥 | P5 | 先做"识别 + 可复现 PoC 生成"，不追求全自动 getshell |
| C-BIN-02 | ROP/SROP/ret2libc/IO_FILE/FSOP/沙箱逃逸 | 🟥 | P5 | ROPgadget + pwntools 链路 |
| C-BIN-03 | 平台（Linux/Win/macOS/Android/iOS/固件/浏览器 V8） | 🟥 | P5 | 分波次，先 Linux + Android |
| C-BIN-04 | 静态/动态/脱壳/反调试/VM/混淆/约束求解/模拟执行 | 🟥 | P5 | Ghidra headless + angr/z3 |
| C-BIN-05 | 工具（Ghidra/IDA/radare2/gdb/pwntools/angr/z3/Frida/jadx/apktool） | 🟥 | P4/P5 | 装进 deep/aggressive profile |

## 10. 密码学（§6.5）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-CRY-01 | RSA（小 e/共模/Wiener/Coppersmith/padding/选择密文） | 🟨 仅 `analyze_crypto` 识别 | P5 | RsaCtfTool 集成 + 自动选攻击 |
| C-CRY-02 | 分组模式（ECB/CBC/CTR/CFB/OFB）、padding oracle、bit flipping | 🟥 | P5 | padding oracle 需可自动化验证 |
| C-CRY-03 | 流密码/PRNG/LCG/LFSR、哈希长度扩展 | 🟥 | P5 | — |
| C-CRY-04 | 签名（ECDSA/DSA/EdDSA）、TLS、格、ECC | 🟥 | P5 | 格攻击先只做"识别是否适用" |

## 11. 取证 / Misc（§6.6）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-FOR-01 | pcap/HTTP2/DNS/USB/WiFi 流量分析 | 🟥 | P5 | tshark 集成 + 自动提取凭证/文件 |
| C-FOR-02 | 内存/磁盘/日志 | 🟥 | P5 | Volatility 3 |
| C-FOR-03 | 隐写（图片/音频/压缩包）、编码 | 🟥 | P5 | zsteg/binwalk/steghide 批量尝试 + 结果排序 |
| C-FOR-04 | 区块链取证 / OSINT | 🟥 | P5 | 只读链上查询 |

## 12. ICS / IoT / 无线 / 遗留（§6.7/6.10/6.12）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-ICS-01 | Modbus/DNP3/OPC UA/S7 | 🟥 | P5 | 只读协议识别，**不写 PLC** |
| C-ICS-02 | 固件提取 / 串口 / JTAG / 无线电 / PLC | 🟥 | P5 | binwalk + 固件静态审计优先 |
| C-RF-01 | WiFi（WPA/WPS/Evil Twin）/ BLE / RFID-NFC / SDR | 🟥 | P5 | 仅实验室 + 书面授权，默认关闭 |
| C-RF-02 | 锁具/门禁/尾随（物理） | 🟥 | P5 | **只出方案与检查表**，不执行 |
| C-LEG-01 | 旧版 Windows/Linux、AS/400、CICS、COBOL 服务 | 🟥 | P5 | 只读探测 |
| C-LEG-02 | 打印/文件共享 | 🟨 协议探测部分 | P5 | SMB/NFS/打印队列枚举 |

## 13. 终端 / 浏览器扩展 / Electron（§6.11）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-EXT-01 | 扩展权限/内容脚本/消息传递 | 🟥 | P5 | 静态审计 + 权限矩阵 |
| C-EXT-02 | Electron nodeIntegration/contextIsolation/自动更新 | 🟥 | P5 | 检测 + 判定，不实际利用（除授权） |

## 14. 社工 / OSINT（§9）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-SOC-01 | 公司画像 Schema（§9.2 全字段） | 🟥 | P5 | 每个字段带来源与置信度 |
| C-SOC-02 | OSINT 采集（官网/新闻/招聘/证书透明/DNS/WHOIS/GitHub 泄露/社交） | 🟥 | P5 | 只采集公开信息，记录 robots/ToS |
| C-SOC-03 | pretext playbook（目标/渠道/话术/成功判据/记录/保护） | 🟥 | P5 | **默认只产出方案**；真实外发需逐次审批 + 受控域名 |
| C-SOC-04 | 人工审批 + 报告（组织弱点而非个人隐私） | 🟥 | P5 | 报告自动遮蔽个人身份 |
| C-SOC-05 | 心理/业务分析扩展为 `behavior` lens | 🟨 已有 psychology 分析 | P5 | 与五维报告合并 |

## 15. 区块链 / Web3（§6.9）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-WEB3-01 | 重入/整数/权限/预言机/闪电贷/MEV | 🟥 | P5 | Slither 静态 + Foundry fork 验证（测试网） |
| C-WEB3-02 | 桥 / 钱包 / 签名重放 | 🟥 | P5 | 只读分析 |
| C-WEB3-03 | 工具（Slither/Foundry/Cast/Mythril） | 🟥 | P4/P5 | 装进 deep profile |

## 16. 隐私 / 数据安全（§6.13）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-PRIV-01 | PII 发现 / 数据最小化 / 跨境 | 🟥 | P5 | 发现即脱敏展示，原文不进报告 |
| C-PRIV-02 | 日志泄漏 / 备份暴露 / 密钥管理 | 🟨 部分（配置读取） | P5 | 加"公开存储桶/备份文件"检测 |
| C-PRIV-03 | 数据分类/保留/脱敏 | 🟨 有保留期规划 | P1 | 分类标签进证据元数据 |

## 17. 持续学习与评测（§11）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-EVAL-01 | `Lesson` 模型（task/type/hypothesis/tool/params/outcome/failure/cost/confidence/source） | 🟨 `attack_experience` 有部分字段 | P6 | 加 `lesson_type` + `params_digest`（不存原文） |
| C-EVAL-02 | 成功链→模板/原语边；失败→负经验 | 🟨 写入/召回已通 | P6 | 只有 confirmed（三元组）才能写经验，防污染 |
| C-EVAL-03 | 技术/工具效果评分 | 🟥 | P6 | 按技术×目标类型矩阵打分 |
| C-EVAL-04 | Benchmark harness + 回归门禁 | 🟨 03-BENCHMARKS 已定 | P6 | 不达标不发布（硬门禁） |
| C-EVAL-05 | SFT/偏好数据管道 | 🟥 | P6（可选） | 先积累轨迹，训练另议（决策 4） |
| C-EVAL-06 | 自迭代闭环（失败→根因→新能力→单测→评测→审核→发布） | 🟥 | P6 | 每个新能力必须带回归用例 |
| C-EVAL-07 | 无题解审计通过 | 🟥 | P1/P6 | 审计抽样 + 违规即阻断发布 |

## 18. CTF 平台适配（§12，可选）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-CTF-01 | 登录（账号/验证码/2FA/会话加密） | 🟥 | P7 | 验证码/2FA 人工接管，记录 |
| C-CTF-02 | 题目列表/分类/分值/状态/附件 | 🟥 | P7 | 优先 CTFd API |
| C-CTF-03 | 选题/下载/解题/提交/卡点保存 | 🟥 | P7 | 失败保存卡点并换策略 |
| C-CTF-04 | 无题解（同 C-KNO-06） | 🟥 | P7 | 赛后可入库"机制"，永不入库题解/flag |

## 19. 性能 / 可靠性 / 部署（§14 P8）

| ID | 要求 | 现状 | 归宿 | 更强 |
|---|---|---|---|---|
| C-OPS-01 | 并发/限流/缓存/超时 | 🟨 有基础 | P8 | 任务级并发隔离 |
| C-OPS-02 | 事件不重复、断线恢复 | ✅ | 保持 | 加"重放"能力（决策日志） |
| C-OPS-03 | 资源隔离 / 多租户 | 🟨 单租户 | P8 | 先做资源隔离，多租户后议 |
| C-OPS-04 | 观测（指标/日志/追踪） | 🟨 Prometheus 有 | P8 | 每步事件/证据/引用可追 |
| C-OPS-05 | 一键部署/离线镜像/升级/回滚 | ✅ | 保持 | 拆分 dev/prod compose（P0.5 遗留） |
| C-OPS-06 | 文档/用户手册 | 🟨 | 持续 | 新窗口可独立接手（ADR + 台账即为此） |

## 20. 达标定义（§19 DoD，10 条）

每一项能力必须同时满足：①输入输出前置明确 ②有原语/链实现 ③有单测/集成/端到端 ④有证据/引用/失败处理
⑤有权限/scope/审批 ⑥有性能/成本数据 ⑦有文档/示例 ⑧通过回归 ⑨不依赖题解 ⑩新窗口可复现。

**本台账的每一行，只有这 10 条全满足才能标 ✅。** 少一条就是 🟨。

---

## 21. 当前覆盖率（2026-10-31 脚本统计，权威）

> 统计口径：按每行"现状"列的首个状态图标计数（`✅/🟨/🟥`）。
> 旧版本这里是手写的汇总，已与明细不一致（手算漏了一项），**以本表为准**；每次改明细后请用脚本重算再改此行。

| 域 | 条目 | ✅ | 🟨 | 🟥 |
|---|---|---|---|---|
| 对话与意图 | 7 | 2 | 4 | 1 |
| 治理 | 11 | 1 | 9 | 1 |
| 知识 | 7 | 0 | 6 | 1 |
| 原语与链 | 7 | 4 | 3 | 0 |
| 工具与执行 | 6 | 4 | 1 | 1 |
| Web/API | 11 | 5 | 5 | 1 |
| 云/容器 | 5 | 0 | 2 | 3 |
| AD/内网 | 6 | 0 | 1 | 5 |
| 二进制 | 5 | 0 | 0 | 5 |
| 密码学 | 4 | 0 | 1 | 3 |
| 取证 | 4 | 0 | 0 | 4 |
| ICS/RF/遗留 | 6 | 0 | 1 | 5 |
| 终端/扩展 | 2 | 0 | 0 | 2 |
| 社工 | 5 | 0 | 1 | 4 |
| Web3 | 3 | 0 | 0 | 3 |
| 隐私 | 3 | 0 | 2 | 1 |
| 学习/评测 | 7 | 0 | 3 | 4 |
| CTF | 4 | 0 | 0 | 4 |
| 运维 | 6 | 2 | 4 | 0 |
| **合计** | **109** | **18** | **43** | **48** |

> 这张表的意义不是"分数低"，而是**把 49 个 `🟥` 变成可逐个消灭的清单**。
> 按阶段推进，P5 的每个域包都要把对应行的 `🟥` 清到 `✅`，验收时按行核对。

### 21.1 计数脚本（复制到任意 py 文件即可复算）

```python
import pathlib, re
text = pathlib.Path("docs/p0/07-CAPABILITY-LEDGER.md").read_text(encoding="utf-8")
sec = None; cnt = {}
for line in text.splitlines():
    if line.startswith("## "):
        sec = line[3:].strip(); continue
    if not line.startswith("| C-") or sec is None:
        continue
    status = [c.strip() for c in line.strip().strip("|").split("|")][2]
    key = "ok" if "✅" in status else "part" if "🟨" in status else "no" if "🟥" in status else "?"
    cnt.setdefault(sec, {"ok":0,"part":0,"no":0,"?":0})[key] += 1
print(cnt)
```
