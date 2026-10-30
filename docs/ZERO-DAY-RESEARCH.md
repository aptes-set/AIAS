# Sentinel-X 0day / 未知漏洞研究引擎

> 目标不是“多跑几个 nuclei 模板”，而是具备**主动发现未知问题**的闭环：
> 从攻击面与代码差异生成假设 → 用受控变异触发异常 → 用差分与重复确认 →
> 把单点升级为攻击链。规则与 oracle 是确定性的，LLM 只做叙述增强。

---

## 1. 为什么现有能力不够

| 能力 | 传统做法 | 问题 |
|---|---|---|
| 漏洞发现 | nuclei / sqlmap / nikto 模板 | 只能发现“已被写过规则”的问题 |
| CVE 覆盖 | 指纹 → CVE 库 | 对 0day、私有系统、业务逻辑无效 |
| 代码审计 | 正则/关键词 | 噪音大，无法证明可达性 |
| 业务逻辑 | 人工经验 | 不可复用、不可度量 |

本引擎补的是**没有签名时怎么办**：用基线 + 差分 + 可解释信号，而不是等厂商发模板。

---

## 2. 六段闭环

```
┌─────────────┐   ┌─────────────┐   ┌─────────────┐
│ 1 攻击面     │──▶│ 2 假设生成   │──▶│ 3 定向变异   │
│ surface.py  │   │ taint/patch │   │ fuzz.py     │
└─────────────┘   └─────────────┘   └─────────────┘
                                             │
┌─────────────┐   ┌─────────────┐   ┌─────────────┐
│ 6 攻击链     │◀──│ 5 确认       │◀──│ 4 差分 oracle│
│ chain.py    │   │ campaign.py │   │ oracle.py   │
└─────────────┘   └─────────────┘   └─────────────┘
```

### 2.1 攻击面（`app/research/surface.py`）

输入：seed URL、HTML、JS bundle、OpenAPI/Swagger、抓包请求列表（任填）。
输出：归一化端点 + 参数 + 语义 + 风险分。

- HTML：表单 action/method/input、带参链接、script src；
- JS：`fetch`、`axios.*`、`$.ajax`、`xhr.open`、绝对 API 路径；动态段归一化为 `{id}`；
- OpenAPI：path/method/parameters/requestBody properties；
- 抓包：`[{method,url,body}]`；
- 参数语义：identity/file/url/command/template/query/credential/authorization/
  business/state/serialized/text/pagination，每类带 CWE 候选与变异族；
- 风险分：路径关键词（admin/upload/debug/actuator）+ 参数风险 + 方法 + 高价值参数加权。

### 2.2 静态污点（`app/research/taint.py`）

- JS/TS：语句级扫描，识别 `req.query/body/params/headers`、`location.*`、`window.name`
  等 source；`eval/child_process/db.query/fs/res.redirect/fetch/innerHTML` 等 sink；
  支持赋值、`+=`、模板字符串、解构；识别 `parseInt/DOMPurify/path.basename` 等 sanitizer；
- Python：`ast` 分析 Flask/FastAPI handler，`request.args/form/json` → `os.system/
  subprocess/cursor.execute/pickle.loads/yaml.load/open/requests`；
- SQL 特判：`execute("... ?", [id])` 视为安全；`execute("..." + id)` / f-string 视为危险；
- 输出每条流的 source、sink、CWE、行号、赋值链、`sanitized` 标记。
  **sanitized 的流不会被静默丢弃**，而是降置信度，交人工复核。

已知限制：过程内、字段不敏感、无路径可行性、无跨文件。它不是 CodeQL，定位是
“在真实代码上快速给出可验证线索”。

### 2.3 补丁差分（`app/research/patchdiff.py`）

把“补丁”当作披露：**删除危险模式 + 新增防护 ≈ 旧版本可利用**。

- 解析 unified diff / 两棵源码树；
- 危险模式：SQL 拼接、命令执行、反序列化、路径、SSRF、XSS、弱加密、硬编码凭据、动态代码；
- 防护模式：authz、边界/长度、sanitize、validation、size limit、safe deserialization、参数化 SQL；
- 输出：`fixed_vuln`（最可信）、`introduced_risk`、`removed_guard`、`hardening`，
  每条带旧代码、新代码、CWE、置信度、**下一步探针**；
- 提交信息中的 `CVE-XXXX-XXXX` 会被提取，用于关联公开情报。

这是无 CVE 的 1day/nday 挖掘入口：拿到两个版本或一个安全补丁，就能反推旧版本该测什么。

### 2.4 定向变异（`app/research/fuzz.py`）

不是通用字典，而是“每个漏洞类需要什么输入”：

| 族 | 例子 | 期望信号 |
|---|---|---|
| sqli | `'`、布尔真/假、`SLEEP(3)`、UNION | 报错/长度/延时 |
| xss | 唯一 marker、`<svg/onload>` | 反射（原始/编码） |
| ssti | `{{7*7}}`、`${7*7}`、`<%= 7*7 %>` | 模板求值 |
| command | `;id`、`$(id)`、`|id` | 命令回显/延时 |
| traversal | `../../etc/passwd`、编码/空字节 | 文件内容 |
| ssrf | 回环/元数据/十进制 IP/协议 | 服务端请求/OOB |
| open_redirect | 绝对/协议相对/反斜杠 | 外部 Location |
| nosqli/ldap | `$ne`、`)(uid=*` | 错误/长度 |
| crlf/unicode/format | `%0d%0a`、overlong、`%s%n` | 头注入/报错 |
| boundary/type | 0/-1/2^31/NaN/null/数组/对象 | 状态/长度 |

`plan_probes()` 按端点风险排序、轮转分配预算，保证多样性；默认排除 DELETE 等破坏性方法。

### 2.5 差分 oracle（`app/research/oracle.py`）

对每个探针与 benign 基线比较，输出**有类型的信号**而不是一个黑盒分数：

- `status_class_change` / `status_5xx`
- `error_signature`：SQL（MySQL/Postgres/Oracle/SQLite/Sequelize）、模板（Jinja/Twig/
  Freemarker/Thymeleaf）、文件内容（passwd/win.ini）、命令回显（uid=/Volume）、堆栈、
  NoSQL、LDAP、JWT；
- `reflection`：唯一 marker 是否原样/编码反射；
- `length_delta`：相对 + 绝对阈值，避免随机页面误报；
- `timing`：>900ms 且 >2.5x 才计信号，重复确认后加权；
- `sensitive_leak`：跨响应敏感标记（手机号/身份证/AK/私钥/邮箱）；
- `header_injection`、`content_type_change`。

`classify_anomaly()` 把信号映射为 CWE 假设 + 验证计划，例如：

```
error_signature(sql) → CWE-89 82%
  verify: 布尔真/假对照；时间盲注 >=3 次；确认参数化是否可绕过
```

### 2.6 确认（`app/research/campaign.py`）

安全闸门在代码里，不在文档里：

- `authorizationConfirmed=true` 必填；
- `allowlist` 必填，host 必须精确/子域匹配；
- 私网/回环需 `allowPrivate=true`；云元数据 `169.254.169.254/100.100.100.200/
  metadata.google.internal` **永久阻断**；
- 只允许 http/https；不跟随重定向（避免跨 host）；请求预算 + 速率限制；
- 流程：基线 → 变异 → 异常 → 重复 ≥2 次 → benign 对照 → 只有“重复命中 + 对照正常”
  才生成 finding；
- 输出 finding 带：CWE、severity、confidence、请求/响应摘要、signals、重复结果、
  对照结果、修复建议、备选假设。

### 2.7 攻击链（`app/research/chain.py`）

节点是“能力”，边是“使能关系”：

```
read_file ──▶ credential ──▶ auth_bypass ──▶ privilege
data_access ─▶ credential
server_fetch ▶ credential / data_access
write_file ─▶ rce
client_exec ─▶ credential
```

输出：可达链、每条链的 MITRE 映射、**缺口（gaps）** 与下一步探针。
例如只有 `read_file` 时，缺口会明确写“读取 .env/config/*.yml/~/.aws/credentials”。

---

## 3. 实测证据（不是 PPT）

`ai-platform/tests/test_research_campaign.py::test_campaign_discovers_planted_sqli`：

- 用 `httpx.MockTransport` 起一个“未知”处理器：只有参数含 `'` 或 `SLEEP` 时返回
  500 + `You have an error in your SQL syntax`；
- 引擎只知道 `/api/item?id=1` 这个端点，没有任何签名/规则指向它；
- 引擎自动完成：基线 200 → 变异 `'` → 500+SQL 指纹 → 分类 CWE-89 → 重复 2 次 →
  对照正常 → 输出 finding（critical，含 payload/信号/修复）。

同一测试文件还覆盖：预算上限、未授权拒绝、元数据阻断、allowlist 阻断、
静态响应不误报。

其他测试：

| 文件 | 覆盖 |
|---|---|
| `test_research_surface.py` | 表单/JS/OpenAPI/抓包、语义、评分、ReDoS 回归 |
| `test_research_taint.py` | JS/Python source→sink、参数化、sanitizer、命令/路径/反序列化 |
| `test_research_patchdiff.py` | fixed_vuln/introduced/hardening/removed_guard/CVE 提取/树差分 |
| `test_research_oracle.py` | 错误指纹、反射、长度、延时、敏感泄露、分类 |
| `test_research_chain.py` | 能力图、边、缺口、机会点 |
| `test_research_api.py` | HTTP 契约、授权闸门、离线计划 |

---

## 4. API 用法

所有接口经 backend `/api/research/*` 代理到 AI 中台（带内网 token）：

```bash
# 1) 攻击面
curl -k https://localhost/api/research/surface \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"js":"fetch(\"/api/item?id=1\")"}'

# 2) 污点
curl -k https://localhost/api/research/taint \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"code":"const id=req.query.id; db.query(\"select * from u where id=\"+id)","language":"javascript"}'

# 3) 补丁差分
curl -k https://localhost/api/research/patch-diff \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"diff":"--- a/x.py\n+++ b/x.py\n@@ -1,1 +1,2 @@\n-    db.execute(\"select * from u where id=\"+uid)\n+    uid=int(uid)\n+    db.execute(\"select * from u where id=?\",(uid,))"}'

# 4) 离线计划（不发请求）
curl -k https://localhost/api/research/plan \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"target":"http://127.0.0.1:8000","js":"fetch(\"/api/item?id=1\")","allowlist":["127.0.0.1"],"allowPrivate":true,"budget":40}'

# 5) 受控验证（必须显式确认授权）
curl -k https://localhost/api/research/campaign \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"target":"http://127.0.0.1:8000","js":"fetch(\"/api/item?id=1\")","allowlist":["127.0.0.1"],"allowPrivate":true,"authorizationConfirmed":true,"budget":40,"maxRequests":60}'

# 6) 攻击链
curl -k https://localhost/api/research/chain \
  -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"findings":[...]}'
```

前端入口：左侧「漏洞研究台」（`/research`），五个标签页分别是
攻击面 / 静态污点 / 补丁差分 / 实战验证 / 攻击链；顶部自然语言框可直接理解任务。

---

## 5. 与四 Agent 闭环的关系

| 阶段 | 本引擎 | 四 Agent |
|---|---|---|
| 发现 | 攻击面/污点/补丁/变异 | Recon/Planner/Exploit/Review |
| 判定 | 差分 oracle + 重复/对照 | BranchIntegrator + Finding |
| 利用 | 能力图 + 缺口 | AttackChainAgent |
| 知识 | finding 可回写经验库 | attack_experience |

推荐用法：四 Agent 负责“广度与执行”，研究引擎负责“深度与未知”。
对同一目标，先把 surface/taint/patch 结果作为 Planner 的 fact，再让 Exploit 执行
高置信探针；研究引擎的 finding 可直接进入 Review 状态机。

---

## 6. 限制（必须诚实）

1. 污点是过程内、字段不敏感、无路径可行性；跨函数/跨文件需要人工或后续引入 CodeQL/Semgrep。
2. 动态确认只证明“输入导致可解释差异”，不等于“可利用”；利用链需人工确认。
3. `authorizationConfirmed` 由调用方自证，平台无核验手段（与 CP-10 口径一致）。
4. 未内置 OOB 回连监听；SSRF 目前靠响应差异，盲 SSRF 需要外接 interactsh。
5. 变异是确定性语法，不替代 AFL/libFuzzer 的覆盖率引导；二进制 0day 需另接 AFL++/AFLNet。
6. 补丁差分需要“旧版本/补丁”作为输入；没有补丁流时退化为静态+动态。

---

## 7. 下一步（按价值排序）

1. **OOB 回调**：campaign 接入一次性 DNS/HTTP 监听，盲 SSRF/盲命令注入可确认；
2. **覆盖率引导**：把变异器接到 AFL++/AFLNet，对二进制/协议做真实 fuzz；
3. **差分语料**：定时拉取上游安全补丁，自动生成“旧版本探针”队列；
4. **语义去重**：把 finding 指纹从 (endpoint,param,cwe) 升级为 (sink,source,payload-family)；
5. **符号执行**：对关键路径接 angr/KLEE，做约束求解而非纯变异；
6. **修复回归**：finding 修复后自动重放，形成“发现→修复→验证”的闭环指标。

---

## 8. 评估指标

| 指标 | 定义 | 当前 |
|---|---|---|
| 未知漏洞发现 | 无签名的植入漏洞能否发现 | 1/1（测试） |
| 误报控制 | 对照正常 + 重复命中才确认 | 静态响应 0 误报（测试） |
| 可解释性 | 每条 finding 有 signals/重复/对照 | 100% |
| 安全性 | 未授权/元数据/越界目标拒绝 | 单测覆盖 |
| 性能 | 80 探针在本地 mock 上 <1s | 实测通过 |
