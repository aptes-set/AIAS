# 意图理解引擎（自然语言 + CTF）

> 位置：`ai-platform/app/intent/`；路由：`/api/v1/intent/analyze`（后端代理
> `/api/research/intent/analyze`）；前端入口：AiPentest / 漏洞研究台顶部输入框。

传统“AI 渗透”只有一个 `hint` 字符串和几个 mode 标签，模型只能猜。
本引擎在**任何工具执行之前**回答四个问题：

1. 这是什么任务？ CTF / 授权渗透 / 源码审计 / 漏洞研究 / 应急取证 / 知识问答
2. 目标是什么类型？ Web / API / 网络 / 云原生 / LLM / 二进制 / 移动端 / 源码 / 取证
3. 成功判据是什么？ 拿 flag / getshell / 证明漏洞 / 出报告 / 取数据
4. 有什么约束？ 只读 / 不爆破 / 不碰第三方 / 时间预算 / 已授权

输出是**可审阅、可编辑**的结构化 profile + 分阶段计划，不是一句“好的，我将开始扫描”。

---

## 1. 输入与输出

### 输入

```json
{
  "text": "这是一道 CTF Web 题，flag 在 /flag，给了源码，目标是拿到 flag",
  "target": "",
  "mode": "auto",
  "maxExploits": 3
}
```

`text` 可以是中文、英文或混合；`target` 可选（题面里没有 URL 时补）。

### 输出（节选）

```json
{
  "task_type": "ctf",
  "target_type": "web",
  "targets": [],
  "ctf": {
    "category": "web",
    "confidence": 88,
    "scores": {"web": 8, "misc": 2},
    "signals": ["ctf", "flag", "源码"]
  },
  "goals": ["flag"],
  "focus": ["auth", "sqli", "lfi", "upload", "rce"],
  "constraints": {"no_dos": true, "read_only": false, "destructive": "forbidden"},
  "credentials": [],
  "budget": {"requests": 120, "minutes": 30, "max_exploits": 3, "depth": "standard"},
  "summary": {
    "headline": "我理解：CTF 解题 · Web/API · 目标「拿到 flag」",
    "detail": "题目类型判断为 web（置信度 88%）。重点方向：auth、sqli、lfi、upload、rce；预算约 120 次请求/30 分钟。"
  },
  "plan": {"mode": "ctf", "phases": [...]},
  "assumptions": [],
  "clarify": []
}
```

`clarify` 是“缺信息时反问”，例如未识别到目标、未确认授权、CTF 类别不确定。

---

## 2. 规则设计（确定性优先）

### 2.1 任务类型

| 类型 | 触发（节选） |
|---|---|
| `ctf` | CTF、flag、靶场、题目、挑战、附件、writeup、拿 flag |
| `research` | 0day、未知漏洞、漏洞挖掘、fuzz、模糊测试、漏洞研究 |
| `audit` | 源码、代码审计、code review、静态分析、仓库 |
| `incident` | 应急、取证、事件、溯源、恶意样本 |
| `question` | 怎么/如何/原理/为什么/是什么（且无扫描目标） |
| `pentest` | 默认（有目标、授权语境） |

注意：`research` 优先于 `audit`——“挖掘源码里的 0day”应走研究引擎而不是普通审计。

### 2.2 目标类型

- 显式 target：URL / IP / CIDR / 域名 / 压缩包 / 二进制 / pcap；
- 关键词：接口/API/GraphQL → api；内网/RDP/SMB/WinRM → network；K8s/容器/云 → cloud；
  大模型/提示词/越狱 → llm；APK/Android → mobile；源码/仓库 → source；
- CTF 类别反推：pwn → binary；web → web。

### 2.3 CTF 七分类

`web / pwn / crypto / reverse / misc / forensics / blockchain`

打分方式：关键词命中数 ×2 + 附件类型加权（ELF→pwn、pcap→misc/forensics、pyc/apk→reverse、
RSA 参数→crypto、URL/参数→web），归一化后给 confidence。
若判为 CTF 但类别 unknown：有 URL → web，否则 misc。

### 2.4 漏洞 focus

`idor / sqli / xss / ssrf / upload / lfi / deserialization / jwt / oauth / graphql /
business / auth / authz / info / rce / cloud / llm / crypto / pwn / reverse / stego / forensics`

中英文词表覆盖“越权/IDOR”“提示词注入/越狱”“支付/并发/竞态”“RSA/XOR”等。

### 2.5 约束与凭据

- 只读、不爆破、不碰第三方、不 DoS、已授权、时间有限；
- 凭据：`账号 admin 密码 xxx` / `user:pass` 两种模式；
- 默认 `destructive: forbidden`（研究/渗透都先假设不能破坏）。

### 2.6 预算

| mode | 请求 | 分钟 | maxExploits | 深度 |
|---|---|---|---|---|
| recon/quick | 40 | 10 | 1 | quick |
| auto/standard | 120 | 30 | 3 | standard |
| guided | 200 | 60 | 5 | deep |
| deep | 300 | 90 | 6 | deep |
| continuous | 600 | 120 | 10 | deep |

“快速/半小时”降为 quick，“深入/彻底/2 小时”升为 deep。

---

## 3. CTF 玩法库（不是标签，是可执行策略）

每个类别有：summary、first_steps、techniques（when/actions/tools/success）、
flag_locations、pitfalls。

### Web（示例）

1. 指纹与入口：响应头、favicon、robots、sitemap、.git/.svn/备份；
2. 参数语义：id/url/file/template/query，标出高价值汇点；
3. 通道：回显/盲打（状态、长度、报错、延时、外带）；
4. 技术：源码泄露、SQLi、SSTI、LFI/穿越、上传、JWT/OAuth、反序列化、业务逻辑、SSRF、组件 CVE；
5. flag 位置：/flag、环境变量、DB、源码注释、`find / -name '*flag*'`。

### Crypto（示例）

RSA 小指数/共模/小 q/Wiener；AES ECB/CBC/padding oracle；XOR 复用；哈希长度扩展；
经典密码频率分析。先识别数学结构，再选攻击。

### Pwn（示例）

checksec → 漏洞类型（栈/格式化/堆/UAF）→ 偏移 → 保护绕过 → ROP/shellcode → getshell。

### Reverse / Misc / Forensics / Blockchain

分别覆盖反编译/动态调试/脱壳、图片音频压缩包流量编码、磁盘内存日志、重入/权限/存储。

> 这些内容在 `app/intent/ctf.py` 的 `PLAYBOOKS` 中，可直接扩展；测试只校验结构与关键
> 技术存在，不锁死文案。

---

## 4. 计划合成

`build_plan(profile)` 输出 `phases[]`，每阶段有 `name/goal/steps[]`，
每步有 `action/why/tool/success/risk`。示例（CTF Web）：

```
定性      → 识别类别/附件/成功判据
侦察      → 指纹、入口、参数、通道
验证与利用 → SQLi / SSTI / LFI / 上传 / JWT（按 focus 排序，取前 4）
取证与复盘 → 最小复现、flag 位置、writeup
```

渗透模式：授权与范围 → 攻击面 → 按 focus 验证 → 攻击链与报告。
研究模式：攻击面 → 假设生成（污点/补丁）→ 动态确认 → 链与报告。
审计模式：建模 → 审计 → 验证。
应急模式：保全 → 分析 → 处置。
问答模式：只解释，不主动扫描。

每个计划都带 `stop_conditions`、`checks`、`budget`。

---

## 5. 前端交互

- 漏洞研究台顶部输入框：一句话 → 「理解意图」→ 展示 headline/detail/标签/计划折叠；
- AiPentest 仍保留自由 hint，但后端会把 profile 注入 planner，用于：
  - 选择工具集合（CTF web 优先 http/sqlmap/nuclei；pwn 不走 web 工具）；
  - 设置预算与停止条件；
  - 在系统提示中明确“目标是拿 flag / 证明漏洞”，减少无效枚举。
- 缺目标/缺授权会通过 `clarify` 提示，而不是直接开跑。

---

## 6. 测试

`ai-platform/tests/test_intent.py` 13 例：

- 中文 CTF Web、英文 CTF Pwn、CTF Crypto RSA；
- 授权渗透 + IDOR + 只读 + 不爆破；
- 内网 CIDR + RDP/SMB；
- LLM 提示词注入/越狱；
- research 优先于 audit；
- question 不产生扫描计划；
- 凭据提取；
- 缺目标时 clarify；
- CTF unknown → URL 时 web；
- plan 有 budget/stop_conditions/checks；
- mode 改变预算。

---

## 7. 限制与后续

1. 规则引擎对“非常规表述”仍可能漏判；LLM 可作为二次分类器，但**不得覆盖**规则的高置信结论。
2. CTF 类别目前是单标签；真实题目可能跨类（web+crypto），后续输出 top-2 + 混合计划。
3. 计划中的命令是策略级（tool/actions），具体参数仍由执行层根据目标生成。
4. 凭据提取只做提示，不自动登录；避免误用他人凭据。
5. 题目附件解析（图片/压缩包/二进制）尚未接入意图层，当前由后续工具阶段处理。
