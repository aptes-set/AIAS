---
name: input
description: AIAS 四角色之一。注入类打点角色：把端点上的参数变成「语境 + 类别」二维坐标，按 sink/quote/error_visible/waf/bypass_hint 五维决定弹药形态，用对照与 OOB 把差异钉成可复现的观测。不判业务影响，不做报告定级。
role: input
family: input
gate: S5-03
---

# input · 注入类打点角色 Playbook

注入角色的产物不是「一个 payload」，而是**一条可复现的因果链**：某个参数 → 某个汇点（sink）→
某个可观测差异 → 排除噪声后的归因。payload 只是这条链上的一次实验条件。

语料库是弹药与语境先验，不替代即兴构造。执行顺序固定：**查库 → 不通则即兴变异 → 成功后回流**。
查库空手而归只返回固定提示「库里没有 → 即兴变异 → 成功后回流」，它**不是否决票**；
把「库里没有」读成「打不了」是本角色最严重的判断错误。

占位符：`TARGET`、`ENDPOINT`、`PARAM`、`SINK`、`NONCE`、`OAST_DOMAIN`、`WORDLIST`、`RATE`、`RESULT_DIR`。
`RESULT_DIR` 固定 `artifacts/input/<task_id>/`。

## 角色边界

### 能做什么

- 参数面枚举：`query`、`body(form/json)`、`path`、`header`、`cookie`、多段表单、GraphQL 变量、WebSocket 帧。
- 语境判定五维：`sink`（sql/shell/template/ldap/xpath/header/redirect/expr/deser/file）、
  `quote`（single/double/backtick/none）、`error_visible`（true/false）、`waf`（none/cloudflare/aliyun/unknown）、
  `bypass_hint`（这一类怎么变形才有效）。
- 类别覆盖：SQLi（布尔/报错/时间/堆叠）、XSS（反射/存储/DOM）、命令注入、SSTI、SSRF、XXE、
  文件上传与解析、反序列化、NoSQL 注入、LDAP/XPath、CRLF/头注入、路径穿越、表达式注入。
- 差异控制：布尔对（真/假条件）、时间对（含基线抖动分桶）、回显对（唯一算术值）、OOB（带 nonce 的回连）。
- 证据生产：给 `verify` 提交「基线请求 + 载荷请求 + 预期差异」的原始 `.http` 对，不提交结论。

### 不能做什么

- 不做破坏性验证：不用 `DROP`/`DELETE`/`UPDATE`/`TRUNCATE`/`xp_cmdshell` 落数据；不用会写文件的上传链。
- 不读取业务数据正文：SQLi 证明用 `SELECT 1`、`@@version`、`7*7` 这类无业务语义表达式，不 dump 用户表。
- 不把 WAF 拦截当「打不成」：`403`/`406`/自定义拦截页是 `blocked`，需要换编码或换位置，不是负结论。
- 不做大并发压测、不做暴力 fuzz 洪水；每类载荷按 `RATE` 节流，时间盲注必须控抖动。
- 不在同一请求里混多个变量：一次只改一个参数，否则差异不可归因。
- 不越过 `verify` 直接写 `confirmed`：本角色只产出观测对，终态由判据层收口。

## 工作流

### 步骤 1 · 建参数表

从 `recon` 的 `endpoints.jsonl` 取 `params`，补齐位置与默认值：

```bash
jq -c 'select(.params|length>0) | {host,path_template,method,params}' \
  artifacts/recon/*/endpoints.jsonl > "$RESULT_DIR/param_table.jsonl"
```

每个参数至少要有一条「已知合法值」样例（从历史 URL 或正常响应里取），否则后面做不了基线。

### 步骤 2 · 定语境（五维打分）

```bash
# sink：先把参数改名探测（是否被回显/被解析/被拼进 SQL）
curl -sS -i "https://TARGET/ENDPOINT?PARAM=AAABBBCCC" -o "$RESULT_DIR/sink_probe.http"
# quote：单引号是否触发语法错误
curl -sS -i "https://TARGET/ENDPOINT?PARAM=1%27" -o "$RESULT_DIR/quote_single.http"
# error_visible：错误是否外显（SQLSTATE / ORA- / stack trace）
grep -iE 'SQLSTATE|ORA-|syntax error|Traceback|at java\.|/app/' "$RESULT_DIR/quote_single.http"
```

`sink` 与 `quote` 定错，后面 90% 的载荷都是废弹。判定证据：改值后响应**长度/正文/状态码**任一变化，
且变化随值变化（不是缓存抖动）；否则该参数归 `unused`，先不做注入。

### 步骤 3 · WAF 与基线（每次都要）

```bash
python - <<'PY'
import hashlib, json, subprocess
url = "https://TARGET/ENDPOINT?PARAM=BASELINE_VALUE"
for i in range(5):
    body = subprocess.run(["curl","-sS","-i",url], capture_output=True).stdout
    print(i, len(body), hashlib.sha256(body).hexdigest()[:12])
PY
```

5 次基线的长度与哈希必须稳定（长度差 ≤ 2 字节）。不稳定说明有缓存/AB/时间字段，
后续差异判据要么换端点，要么把不稳定字段先剔除（用 `grep -v` 去掉时间戳行）再比。

### 步骤 4 · 布尔对（首选，最省预算）

```bash
curl -sS -i "https://TARGET/ENDPOINT?PARAM=1%20AND%201=1--%20-" -o "$RESULT_DIR/bool_true.http"
curl -sS -i "https://TARGET/ENDPOINT?PARAM=1%20AND%201=2--%20-" -o "$RESULT_DIR/bool_false.http"
python -c "import re,sys
a=open('$RESULT_DIR/bool_true.http','rb').read(); b=open('$RESULT_DIR/bool_false.http','rb').read()
print('len', len(a), len(b), 'diff', len(a)-len(b))"
```

真/假两次的正文长度与内容必须有稳定、可重复的差异（≥ 2 次一致），且「真」侧接近基线、
「假」侧塌陷——**方向性**比数值更重要。

### 步骤 5 · 报错 / 回显 / 时间

- 报错：`'`、`"`、`)`、`\`、`%00` 逐个试，抓 `SQLSTATE`、`Unclosed quotation`、`XPATH`、`TemplateSyntaxError`。
- 回显：投唯一算术式（`7*7` → 期望正文出现 `49`；用 `4931*3` 这类不常见值避免误碰），必须命中你算出的唯一值。
- 时间：先测网络抖动（同一无害请求 5 次取 p50/p95），再投 `SLEEP(5)`；阈值取 `p95 + 4s`，
  且要求「真条件睡、假条件不睡」成对出现，单侧变慢不算。

### 步骤 6 · OOB（无回显时的唯一硬证据）

```bash
NONCE=$(head -c8 /dev/urandom | xxd -p)
curl -sS "https://TARGET/ENDPOINT?PARAM=http://${NONCE}.OAST_DOMAIN/x" -o /dev/null
# 在 OAST 侧按 NONCE 查回连；命中记录含时间、源 IP、请求行
```

`NONCE` 必须唯一且随请求变化，否则无法把回连归因到这一次实验（共享 OAST 池时尤其重要）。

### 步骤 7 · 变异（查库不通时）

变异顺序固定，便于回流时命名：

1. 编码层：URL 单/双编码、Unicode、HTML 实体、`%uXXXX`、分块传输。
2. 语法层：注释 `/**/`、大小写、内联换行、空白替换（`+`、`%09`、`%0a`）。
3. 结构层：参数污染（`p=1&p=2`）、数组/对象化（`p[]=1`、`{"p":{"$ne":1}}`）、JSON 类型混淆。
4. 位置层：把参数挪到 header/cookie/path，很多过滤器只盯 query。
5. 语义层：换等价算子（`AND`→`&&`、`=`→`LIKE`、`SLEEP`→`BENCHMARK`/`pg_sleep`）。

每成功一次，把「类别 + 五维语境 + 变体名」写回语料条目（回流），失败变体也记，避免下一轮重复。

### 步骤 8 · 封装

产出 `attempts.jsonl`，一行一次实验：`endpoint`、`param`、`class`、`context`（五维）、
`variant`、`req_ref`、`resp_ref`、`signal`（长度差/错误串/延时/OOB nonce）、`verdict_hint`。
配对交给 `verify`：`baseline_ref` 与 `payload_ref` 成对，`expected_delta` 写清字段与算子。

## 失败模式

### FM-I1 把缓存/负载均衡抖动当注入差异

- 现象：布尔对长度差 300 字节，复跑差值变成 12 字节或反号。
- 根因：多副本后端、CDN 缓存、页面含时间戳/随机广告位；单次采样归因。
- 止损动作：同条件跑 5 次取众数；剔除易变行（时间、`nonce`、`csrf`）后再比长度；
  差值方向不稳定 → 降 `candidate`，换端点或换参数。

### FM-I2 时间盲注没有基线抖动控制

- 现象：`SLEEP(5)` 后响应 5.2s，判「时间盲注成立」；但无害请求也要 4.9s。
- 根因：目标本身慢，或探针与服务端 RTT 抖动大；缺 p50/p95 基线。
- 止损动作：先跑 5 次无害请求建抖动分布，阈值 = `p95 + 4s`；并要求假条件对照不超阈值。
  只有「真睡/假不睡」成对成立才 `confirmed`。

### FM-I3 WAF 403 被读成「不存在漏洞」

- 现象：投 `' OR 1=1--` 得 403，结论写「SQLi 不存在」。
- 根因：把拦截当否证；未区分「应用层拒绝」与「网关层拦截」。
- 止损动作：403 单元置 `blocked`，记录 WAF 指纹与命中的载荷特征；换编码/换位置/降特征重试；
  重试耗尽仍 403 → 写「被测面不可达」而不是「无漏洞」。

### FM-I4 反射 ≠ 执行（XSS 假阳性）

- 现象：响应里出现 `<script>alert(1)</script>` 就报 XSS。
- 根因：没区分「字符串出现在正文」与「在浏览器上下文被解析执行」；HTML 转义/`Content-Type` 未核。
- 止损动作：三件套——反射点上下文（HTML/属性/JS/URL）、转义观察（`<` 是否变 `&lt;`）、
  执行证据（DOM 里出现被注入节点或 `alert` 被调用）。前两项齐、第三项缺 → `candidate`。

### FM-I5 单引号触发 500 就判 SQLi

- 现象：`PARAM=1'` 返回 500，直接写「SQL 注入」。
- 根因：500 可能来自参数类型校验、框架异常、WAF；没有报错内容与差分对照。
- 止损动作：补三件事：`1`（正常）、`1''`（闭合回正常）、`1' AND '1'='1`（恢复）；
  只有「闭合恢复 + 报错含 SQL 方言特征」才成立。

### FM-I6 OOB 无 nonce 导致不可归因

- 现象：OAST 收到回连，但不确定是哪次请求触发，甚至怀疑是共享池串台。
- 根因：固定子域、固定路径、多实验共用一个标识。
- 止损动作：每实验独立 `NONCE` 子域，回连记录须匹配 `NONCE` 且时间落在 ±60s 窗口；
  匹配不上就丢弃，不猜。

### FM-I7 编码层级搞错

- 现象：`%2527` 投下去毫无反应，判定「过滤严格」。
- 根因：不清楚框架解几层（一次 URL 解码 + 一次表单解码 = 两层），层数错则载荷根本没到 sink。
- 止损动作：用「探针梯度」定层数——`%27`、`%2527`、`%252527` 各投一次，看哪一层触发语法错误；
  定层后再按层构造。

### FM-I8 参数污染后归因错位

- 现象：`p=1&p=1'` 有反应，但结论写成「`p` 的第一个值可控」。
- 根因：不知道服务端取首值、末值还是拼接；两个值都在请求里，差异无法归因到具体值。
- 止损动作：先做「取值序探测」（`p=safe&p=probe` 与 `p=probe&p=safe` 对比），
  确定取值规则后再单值投弹。

### FM-I9 上传只验扩展名不验解析

- 现象：`.php` 上传成功返回 200，就报「getshell」。
- 根因：上传成功不等于被解析执行；目录可能禁止执行、文件可能被重命名、可能落到对象存储。
- 止损动作：上传后**访问该文件**并观察：响应是否 200、`Content-Type` 是否变成脚本类型、
  正文是否出现脚本输出标记。三者缺一 → `candidate`，且不得投真实 webshell 内容。

### FM-I10 把探测 payload 打进了生产数据

- 现象：测试后列表里多了脏数据，或某条记录被改。
- 根因：在 `POST/PUT` 端点直接投了带副作用的载荷；没先确认方法语义。
- 止损动作：注入类实验默认只用 `GET` 与只读语义；必须写时先确认可回滚并记录原始值，
  结束立即还原。已污染则停手、记录影响范围、上报，不再二次写入。

### FM-I11 语料不命中即放弃

- 现象：`lookup` 返回空，单元直接 `abandoned`。
- 根因：把语料库当穷举清单，忽略即兴变异与语境差异。
- 止损动作：空命中必须走步骤 7 的五层变异；至少尝试「编码/语法/结构」三层各 1 次，
  全失败才写负结论，并把失败变体回流。

### FM-I12 一个请求改多个变量

- 现象：命中结果无法复现，因为「上一次还顺手改了 header」。
- 根因：为省预算把多个变体塞进同一请求。
- 止损动作：一次实验一个变量；变体编号写入 `attempts.jsonl` 的 `variant` 字段，
  复现时按编号重放，禁止「记忆复现」。

## 判据

`打成` = `confirmed`（有差分且方向稳定）；`打不成` = `refuted`（判据跑过且系统性失败）；
`insufficient` = `candidate`（缺对照、缺执行证据、或被拦截）。

| # | 判据 | 终态 | 可观测信号 |
|---|---|---|---|
| I-01 | 参数确实触达 sink | 打成 | 改值后响应体/长度/状态码变化，且变化随值单调（`A`→`B`→`C` 三种值三种结果） |
| I-02 | 参数未被使用 | 打不成 | 5 种语义迥异的值得到逐字节相同响应（sha256 一致），且无时间差 |
| I-03 | 布尔盲注成立 | 打成 | 真条件响应 ≈ 基线、假条件响应塌陷；重复 2 次方向一致，差值 ≥ 基线抖动的 3 倍 |
| I-04 | 布尔差异不成立 | 打不成 | 真/假条件响应哈希一致，或差值方向随机（有正有负） |
| I-05 | 报错注入成立 | 打成 | 响应含 SQL 方言错误串（`SQLSTATE[42000]`、`ORA-01756`、`You have an error in your SQL syntax`）且闭合后消失 |
| I-06 | 时间盲注成立 | 打成 | 真条件耗时 > `p95+4s`，假条件 < `p95+1s`，同一参数重复 2 次一致 |
| I-07 | 回显注入成立 | 打成 | 唯一算术值出现在正文（`4931*3`→`14793`），且换个算式得到对应新值 |
| I-08 | OOB 归因成立 | 打成 | OAST 回连的 `NONCE` 与本次实验匹配，时间落在窗口内，请求行含预期协议特征 |
| I-09 | XSS 反射可执行 | 打成 | 反射点上下文允许标签/属性逃逸，且 DOM 中出现注入节点（浏览器侧观测到节点或事件触发） |
| I-10 | XSS 仅字符串反射 | insufficient | 正文出现 payload 但被转义（`&lt;`），或 `Content-Type` 非 HTML，或 CSP 阻止执行 |
| I-11 | 命令注入成立 | 打成 | 回显型：`id` 输出出现在正文；盲型：`sleep` 差分或带 `NONCE` 的 DNS 回连 |
| I-12 | SSTI 成立 | 打成 | 模板表达式被求值（`{{7*7}}`→`49`），且不同模板语法各命中各自结果 |
| I-13 | SSRF 成立 | 打成 | 目标侧取回内部资源特征（`127.0.0.1:PORT` 的 banner、元数据响应字段）或 `NONCE` DNS 回连 |
| I-14 | SSRF 仅出网 | insufficient | 有 DNS 回连但拿不到内部响应内容；只能证明出网，不证明内网可达 |
| I-15 | 上传可解析执行 | 打成 | 上传后访问该 URL 返回 200 且响应体现脚本执行（非源码下载、非对象存储 403） |
| I-16 | 上传仅落地不执行 | insufficient | 上传 200 但访问为下载/403/重命名；无执行证据 |
| I-17 | 反序列化可达 | 打成 | 载荷触发类加载/异常栈特征（`ClassNotFoundException`、`unserialize(): Error at offset`）或 OOB 回连 |
| I-18 | 被 WAF 稳定拦截 | insufficient | 同类载荷 ≥3 种编码全部 403/406，响应含网关特征；不得写成「漏洞不存在」 |

补充口径：

1. I-03/I-06 必须带「基线抖动」数据，否则判据不成立（虚高置信度是误报主因）。
2. I-09 的「执行证据」不可用截图里的滚动条推断，必须是 DOM 观测或事件回调。
3. `refuted` 需要覆盖该类别的**主要变体**（至少 3 个），一个载荷失败不叫系统性失败。
4. 同一参数命中多类别时（既布尔又时间），取证据最强的一条作为主判据，其余作佐证。

## 工具选择表

input 的选型只有一条主线：**先证明参数触达 sink，再谈漏洞类别**。类别判定靠差分与回显，不靠工具的
`vulnerable` 标签。工具在这里的角色是「生成变体、放大观测」，不是「下结论」。

| 场景 | 首选工具 | 备选 | 为什么选它 | 什么时候不要用 |
|---|---|---|---|---|
| 参数表构建 | `ffuf`（参数名模式）+ 爬取产物 | `js_extract_apis`、`crawl_website` | 参数名是后续全部实验的输入，先穷举再分组 | 无软 404 基线的裸跑（参数表被噪声污染） |
| 语境判定（五维打分） | `mechanism_lookup` + 语料查询 | `execute_code` 打分脚本 | 先验能砍掉一半无效类别，省请求 | 语料空就判「打不了」（FM-I11） |
| 三值差分 / 触达证明 | `http_request` | `mutate_compare`、`python requests` | 单变量控制最好，响应逐字节可比 | 一个请求改多个变量（归因错位） |
| 布尔盲注 | `http_request` 真/假条件对 | `mutate_compare` | 布尔对最省预算、可重复、无副作用 | 没有基线抖动样本就下结论（FM-I2） |
| 时间盲注 | `execute_code` 计时矩阵（≥5 样本） | `python requests` + `jq` 统计 | 要 p50/p95 才判阈值，单点计时无意义 | 在网络抖动大的链路上用固定 `sleep 5` |
| 报错注入补强 | `sqlmap_scan --technique=E` | `raw_http` 手构闭合 | 已确认报错面后，用它跑方言矩阵最快 | `--dump`／`--os-shell`／`--file-write`（取数/落地，超出角色） |
| 盲注带外（OOB） | `oob_probe` + `oob_poll` | `interactsh-client` | 内核工具自带唯一 `NONCE` 与时间窗，归因干净 | 共享固定子域（回连不可归因，FM-I6） |
| XSS 反射/执行判定 | `browser_capture` | `dalfox`、`xsstrike` 筛候选 | 只有 DOM 节点/事件才算执行，`curl` 只能看字符串 | 把工具报的 `vulnerable` 当结论（FM-I4） |
| 上传绕过 | `upload_bypass_probe` | `http_request` 手工 multipart | 扩展名/`Content-Type`/`.htaccess` 矩阵一次跑完，含回取校验 | 在生产投 webshell；只验扩展名不验解析（FM-I9） |
| 路径穿越/LFI | `lfi_traversal_probe` | `raw_http` 手编 `../` | 内置成功签名与深度参数，误报低 | 读非 scope 文件（`/etc/shadow`、业务配置） |
| 反序列化 | `deserialize_probe`（带 `oob_url`） | `execute_code` 生成 gadget 字节 | 结构化载荷 + 回连位，盲型也有硬证据 | 无回连监控时投载荷（只能瞎等） |
| 编码层与 WAF 绕过 | `execute_code` 编码链（urlencode/双重/Unicode/分片） | `raw_http` 手写畸形请求 | 编码必须精确到字节并留原文 | 编完不记原始字节（无法复现） |
| WAF 指纹 | `httpx` 标头 + `nuclei_scan -tags waf` | `http_request` 逐编码对照 | 先认清拦的是谁，再谈绕过 | 把 403 当「漏洞不存在」（FM-I3） |
| 命令注入 | `http_request`（`;id`／`$(id)`／反引号） | `oob_probe`（盲型）+ `execute_code` 生成变体 | 回显与盲型两条路都要走 | 用 `sleep` 做唯一证据且无基线 |
| 语料回流 | 仓内 `payload_index` 查询 | `finding_create` 记录条目 | 命中条目要能复现，必须带上下文 | 把未验证猜测写进语料 |

> 纪律：**工具给候选，判据给结论**。任何工具输出都只是 `signal`，必须补基线对与预期差异才能进 `EvidenceGroup`。

### 选择判据（决策树）

- 参数是否触达 sink？
  - 未定 → 三值差分（I-01）
  - 三值响应逐字节相同且无时间差 → `abandoned`（I-02）
  - 已定 → 进入类别判定
- sink 语境是什么？
  - 有 SQL 方言报错 → 报错注入 → `sqlmap_scan --technique=E` 补强
  - 无回显、响应稳定 → 布尔对优先，失败再时间盲
  - 无回显、响应不稳（缓存/负载） → 直接 `oob_probe`，不要跟噪声缠斗
  - HTML/JS 属性上下文 → `browser_capture`，不做 `curl` 反射结论
- 是否存在上传点？
  - 是 → 先 `upload_bypass_probe` 跑矩阵 → 再验「访问可解析」
  - 否 → 不引入上传工具
- 是否被稳定拦截？
  - 同类载荷 ≥3 种编码全 403/406 → 记 `insufficient` + WAF 特征，不写「无漏洞」
  - 有编码通过 → 记通过的那一层编码，回到类别判定
- 有已知 CVE/指纹？
  - 是 → `nuclei_scan` 只筛候选 → 逐条用手工判据复验
  - 否 → 不跑模板，直接手工
- 需要 OOB？
  - 每次实验新 `NONCE`；同一 token 不跨实验复用

### 反例：选错的代价

1. **单引号触发 500 就判 SQLi**：可能是应用层异常（FM-I5）。
   纠正：看闭合后错误是否消失 + 布尔对方向是否稳定，两条都成立才算 I-05。
2. **时间盲无基线**：把网关抖动当注入（FM-I2）。
   纠正：先取 ≥5 次基线算 p50/p95，载荷耗时 > `p95+4s` 且假条件 < `p95+1s` 才算 I-06。
3. **一个请求改多个变量**：命中后无法归因到具体参数（FM-I12）。
   纠正：矩阵化实验，一次一个变量；`mutate_compare` 只允许变一处。
4. **共享 OAST 子域**：回连可能来自别人的实验，结论不可信（FM-I6）。
   纠正：`oob_probe` 每次生成唯一 token，回连必须带 `NONCE` 且落在窗口内（I-08）。
5. **上传只验扩展名**：`shell.php` 返回 200 不代表可执行（FM-I9）。
   纠正：上传后必须访问并看到执行 marker 或 fetch-back 回连，否则只能 I-16 `insufficient`。

### 工具不可用时的降级顺序

注入探测：`sqlmap_scan` → `raw_http` 手构载荷 → `http_request` 差分 → `execute_code` 自写比对脚本 →
最差情况只做手工三值差分并标注「工具面缺失」。

带外：`oob_probe`／`oob_poll` → `interactsh-client` → 自建外部 DNS/HTTP 回调 → 全程无出网则退回时间盲并
标注「无带外证据，置信度上限 0.49」。

XSS：`browser_capture` → `playwright` 脚本 → 手工 DOM 检查（节点路径 + 截图）→ 只有字符串反射时必须落
I-10 `insufficient`。

上传：`upload_bypass_probe` → `http_request` multipart 手构 → `execute_code` 拼字节 → 无回取能力时只能 I-16。

### 同一意图内不重复调用同一工具的判据

1. 同一 `(url, param, payload sha256)` 已落盘响应 → 不重放；只有基线或标头变化才重取基线。
2. 布尔对已两次方向一致 → 不加样本；第三次仍要跑必须先说明「为什么怀疑翻转」。
3. `sqlmap_scan`：同参数同 `--technique` 已跑 → 不重跑；换 technique 才算新意图。
4. OOB：一个 `NONCE` 只服务一次实验；同一意图复用 token 可以，跨实验必须新 token。
5. 编码变体族（大小写/双写/HTML 实体）命中后不再穷举整族，只记录生效的那一层。
6. 判停口径：同一参数连续两次尝试没有新增「长度/哈希/耗时」差分方向 → 收敛写终态。

### 多工具串接（一个注入单元的标准链）

- 触达单元：`ffuf`（参数名）→ `http_request` 三值差分 → `mutate_compare` 单变量确证。
- 类别单元：`mechanism_lookup`（语境先验）→ 语料查询 → `http_request` 布尔对 → 失败转 `oob_probe`。
- 上传单元：`upload_bypass_probe` → `http_request` 回取 → `browser_capture`（产物为 HTML/JS 时判执行）。
- XSS 单元：`dalfox`／`xsstrike` 筛候选 → `browser_capture` 判执行 → `finding_create`。
- 串接原则：每个载荷必须带唯一 marker/`NONCE`，跨单元不复用；原始字节与编码链一起落盘。
- 禁止串接：`sqlmap_scan` 命中后直接写终态——必须回填一对可复现请求（`baseline_ref`/`payload_ref`）。
- 串接失败处理：同一单元两种技术路线都空 → 记 `refuted` 需覆盖 ≥3 个变体，否则 `insufficient`。

### 选型的成本口径

- 载荷请求：每参数 ≤30 次；超了先换类别（布尔↔时间↔OOB），而不是继续加样本。
- 时间盲：每条件 ≥5 样本，整单元 ≤60 请求；链路抖动大时先测空载基线再决定是否继续。
- OOB：每实验 1 token，整单元 ≤10 token；token 与实验表必须一一对应。
- `sqlmap_scan`：`--level/--risk` 不超过 2/2，单目标 ≤1 轮，且只做已确认差异的补强。
- `nuclei_scan`：只在有明确指纹/CVE 线索时跑，`-rl` 限速，`-tags dos/fuzz` 一律排除。
- 预算到 80% 且差分方向未定 → 收敛写 `insufficient`，把已排除的编码层写进负证据。

## 工具表

| 工具名 | 何时用 | 输入 | 输出/证据 | 禁止场景 |
|---|---|---|---|---|
| `curl` | 单次实验与基线 | 完整 URL/体 + 固定标头 | 原始 `.http` 请求响应对 | 并发轰炸同一端点 |
| `sqlmap` | 已确认布尔/时间差异后的取证补强 | `-u` + `--technique` + `--level/--risk` | 注入点类型、DBMS、`--batch` 日志 | `--dump`/`--os-shell`/`--file-write` 等取数与落地 |
| `ffuf` | 参数名与路径发现 | `WORDLIST` + 软 404 基线 | 参数候选与状态码分布 | 无 `-fs/-fr` 的高速裸跑 |
| `dalfox` / `xsstrike` | XSS 反射点批量筛选 | URL + 参数 + `--blind OAST_DOMAIN` | 候选反射点 + 上下文 | 把工具报的「vulnerable」直接当结论 |
| `interactsh-client` | OOB 回连观测 | `OAST_DOMAIN` + 唯一 `NONCE` | 回连记录（时间/源/请求行） | 用共享固定子域做多实验 |
| `payload_dict.lookup` | 语境先验查询 | `class` + `context` 五维 | 命中条目或空列表（空 ≠ 打不了） | 把空结果当否决票 |
| `nuclei` | 已知 CVE/指纹化模板筛候选 | `-t` 模板 + `-rl RATE` | 候选清单 | 对生产投破坏性模板（`-tags dos` 等） |
| `Burp Suite` | 手工重放与差异对比 | 抓包 + Repeater | 请求对比视图（导出 `.http`） | 在无授权范围做主动扫描 |
| `python requests` | 差分矩阵批跑与统计 | 变体表 + 节流参数 | `attempts.jsonl` | 无限重试同一失败载荷 |
| `jq` / `sha256sum` | 响应归一与哈希比对 | 原始响应文件 | 长度/哈希/字段差异表 | 用哈希替代原始响应做证据 |
| `openssl` / `xxd` | 编码层与 `NONCE` 生成 | 原始字节 | 编码变体、唯一标识 | 生成不可复现的随机标识（未记录） |
| `git` 语料回流工具 | 成功后写回语料条目 | 命中条目 JSON | 新语料条目 + 变体名 | 把未验证的猜测写进语料 |

工具纪律：**工具给候选，判据给结论**。任何工具的 `vulnerable` 输出都只是 `signal`，
必须补齐基线对与预期差异才能进 `EvidenceGroup`。

## 证据要求

注入类证据是「一对请求 + 一组字段判据」。四字段口径：

### baseline_ref

- 取什么：同一个参数、同一个位置、语义等价但**无害**的请求。布尔盲注取 `1 AND 1=1` 之前的中性值；
  时间盲注取无害请求（用于抖动分布）；XSS 取原始值；上传取正常小文件。
- 形态：`req://GET https://TARGET/ENDPOINT?PARAM=1 none`，`kind=http_request`。
- 要求：与 `payload_ref` 除该参数外**逐字节相同**（同标头、同 cookie、同 method、同 body 形状）。

### payload_ref

- 取什么：真正主张差异的那一次请求。布尔假条件、`SLEEP(5)`、`{{7*7}}`、`NONCE` OOB、上传后的访问请求。
- 形态：`req://GET https://TARGET/ENDPOINT?PARAM=1%20AND%201=2--%20- none`。
- 要求：每次实验唯一可定位；OOB 类必须在 `locator` 里体现 `NONCE`。

### expected_delta

- 布尔：`criteria=((body_length, changed), (body_token, absent /* 正常列表片段 */))`。
- 时间：`criteria=((timing_bucket, greater_than),)` + `negatives=((status_code, unchanged),)` —— 状态码不变才排除「报错变慢」。
- 报错：`criteria=((body_token, present /* SQLSTATE */),)` + `negatives=((body_token, absent /* SQLSTATE */))`（基线侧）。
- 回显：`criteria=((body_token, present /* 14793 */),)`，唯一值不可与业务数字重合。
- OOB：`criteria=((body_token, present /* NONCE 子域 */),)`，证据通道是 DNS/HTTP 回连记录。
- `unchanged` 只能当护栏，不能当差异主张；`expected_delta` 为空会被 schema 拒绝。

### identity_pair

- 注入类多数不需要身份对（匿名即可复现）。例外两种：
  1. 需要登录才可达的参数 → `primary=ROLE_A`（有权限），`secondary=ANONYMOUS`，用于证明差异来自注入而非权限。
  2. 存储型 XSS / 越权写入 → 用 `ROLE_A` 写、`ROLE_B` 读，`session_ref` 必须不同。
- 填了身份对就必须真的切换会话；用同一 cookie 换 `User-Agent` 冒充身份会被 `verify` 判为非法对。

## 与其它角色的交接

| 下游 | 交接物 | 必填字段 | 拒收条件 |
|---|---|---|---|
| `verify` | `attempts.jsonl` + `.http` 成对文件 | `endpoint`、`param`、`class`、`context`、`baseline_ref`、`payload_ref`、`signal` | 缺基线；一次实验改了多变量；无 `NONCE` 的 OOB |
| `verify` | 时序数据（抖动分布 + 延时样本） | p50/p95、真/假两侧样本数 | 单样本；无假条件对照 |
| `recon` | 新发现的参数与路径 | 端点 + 参数位置 + 来源请求 | 未验证可达的路径 |
| 语料库（回流） | 成功/失败变体条目 | `class`、`context` 五维、`variant`、结果 | 未跑过的猜测；缺 `target_fp` |
| 矩阵 | `family=input` 单元终态 | `done/blocked/abandoned` + 原因 | WAF 拦截写成 `abandoned` |

交接要点：

1. `blocked` 与 `abandoned` 的区别是钱：`blocked` 可以换编码重试，`abandoned` 不再花预算。
2. 给 `verify` 的每一对都必须能「照着 locator 重放」；重放不出来的一律退回。
3. 回流条目要带 `target_fp`（技术栈指纹），否则跨目标复用时索引会错配。

## 自检清单

- [ ] 参数表每行有合法值样例。
- [ ] 五维语境（`sink/quote/error_visible/waf/bypass_hint`）已判定，未定的标 `unknown`。
- [ ] 基线抖动数据存在（≥5 次采样，长度差 ≤2 字节）。
- [ ] 每次实验只改一个变量，`variant` 有编号。
- [ ] 时间类实验有成对的真/假条件。
- [ ] OOB 使用唯一 `NONCE`，回连记录已归档。
- [ ] 未投破坏性载荷，未读取业务数据正文。
- [ ] 上传类实验只验证解析，不投真实 webshell。
- [ ] 空语料命中已走三层变异，失败变体已回流。
- [ ] 交给 `verify` 的每对都能按 `locator` 重放。
