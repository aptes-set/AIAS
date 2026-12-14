# P4-03 · precondition 五维标注规范（v1.0, 2026-12-14）

本文件是 `precondition` 五维标注的**唯一口径来源**，与下面三处逐字对齐：

| 来源 | 对齐的东西 |
|---|---|
| `docs/PROMPT-FINAL-2026-12-14.md` §3「P4-03 · precondition 从四维扩到五维」 | 第五维 `bypass_hint` 的定义与定位 |
| `ai-platform/app/payload/payload_dict.py` → `CONTEXT_KEYS` | 五维的键名与顺序 `(sink, quote, error_visible, waf, bypass_hint)` |
| `ai-platform/app/labs/lab_verifier.py` → `LabState` | 标注依据的三态词表 `success / negative / untested` |

产物与工具：

| 东西 | 位置 |
|---|---|
| 标注器（纯函数，零 I/O） | `ai-platform/app/payload/annotator.py` |
| 一致率生成器（CLI） | `scripts/annotate_preconditions.py` |
| 一致率证据（机器产出，可复算） | `docs/evidence/precondition-agreement.json` |
| 单测（≥10 例，含手算 kappa） | `ai-platform/tests/test_annotator.py` |
| 人工签字（不由 AI 写） | `docs/MANUAL-SIGNOFF.md` |

---

## 1. 定位：为什么是「五维」，第五维给谁用

`precondition` 回答的是**这条载荷在什么前提下才有意义**。四维（sink / quote /
error_visible / waf）描述「目标长什么样」，第五维 `bypass_hint` 描述
「**这类怎么变形才有效**」。

> `bypass_hint` 是把「这条为什么有效」落成「下次怎么变形才有效」。
> **它是给即兴用的，不是给开脱用的。**

翻成可执行的话：

1. **给即兴用**：查库没命中时，按 `bypass_hint` 里记的方向现场变形再打（S5-06 ③ 写回语料）；
2. **不是给开脱用**：`bypass_hint` 不构成「打不通的借口」。一条尝试失败后，不许拿
   「大概是被 WAF 按 X 方向挡了」去回填 `bypass_hint`——那是叙述，不是证据；
3. 因此 `bypass_hint` **必须从载荷文本里真实留下的变形痕迹取**（编码、转义、注释、
   空白替换、大小写反差、重复参数），而不是从凭空的方向列表里挑。

---

## 2. 五维定义与取值域

| 维 | 定义 | 取值域（闭集） | 来源类型 |
|---|---|---|---|
| `sink` | 载荷最终去的那个「汇」：拼接点/解释器/文件系统/跳转器 | `sql` `nosql` `html` `exec` `path` `url` `xml` `deserialize` `file` `template` `redirect` `log` `ldap` `xpath` `header` `graphql` `unset` | 冻结映射（类别 → sink） |
| `quote` | 载荷所处的**引号语境**，不是载荷内容里的引号 | `none` `single` `double` `escaped` | 文本 + 观测 |
| `error_visible` | 目标是否把错误信息回显给我们 | `true` `false` | **观测** |
| `waf` | 已知的防护层；未知填 `unknown` | 厂商名或 `unknown`（`modsecurity` `cloudflare` `aws_waf` `f5_asm` `unknown` …） | **观测** |
| `bypass_hint` | 这条载荷真实用到的变形方向；**给即兴用的下一步** | `comment` `case` `encoding` `chunked` `hpp` `whitespace` `unicode`（非空序列，可多个） | 文本痕迹（+ 观测到的传输层动作） |

三条不可违反的口径：

- **`sink` 跟着类别走**。类别到 sink 是冻结映射（`payload_dict.PAYLOAD_CLASSES` 17 类），
  不允许因为载荷里恰好出现了 `http://` 就把 `open_redirect` 标成 `url`。
- **`error_visible` / `waf` 不猜**。这两个维是**观测事实**：没有观测就按类别先验标，
  并把该维的依据记为 `untested`（未测）。把「大概有回显」写成 `true` 是伪造证据。
- **`bypass_hint` 不许空**。一个方向都没有时，记传输层最小假设 `chunked` 并标
  `untested`——「没看见痕迹」是未测，不是「没有变形」。

---

## 3. 逐维判定规则

### 3.1 `sink`

判定顺序：

1. 类别在冻结映射里 → 直接用映射值（依据 `class`，已证实）；
2. 类别未知 → 看载荷形态词典（`<!ENTITY`→`xml`、`[OaCs]:\d+:`→`deserialize`、
   `{{`/`${`→`template`、`^https?://`→`url`、`../`/`%2e%2e`→`path`、
   `<[a-z!/]`→`html`、`;`/`|`/`` ` ``→`exec`、`OR|UNION|SELECT`→`sql`）（依据 `payload`）；
3. 都判不出 → 读 `context.sink`（依据 `context`）；
4. 还没有 → `unset`（依据 `prior`，标 `untested`）。

边界例子：

| # | 载荷 / 语境 | 正确 | 错误写法与原因 |
|---|---|---|---|
| 1 | `' OR 4=4-- -`（sqli） | `sql` | 写 `exec`：把 `--` 当命令终止符了，sink 由类别定 |
| 2 | `../../../../etc/passwd`（lfi） | `path` | 写 `file`：`file` 是**上传落点**，读文件走 `path` |
| 3 | `HTTPS://attacker.example/`（open_redirect） | `redirect` | 写 `url`：形态像 URL≠汇是 URL 抓取器 |
| 4 | `<!ENTITY x SYSTEM "file:///etc/passwd">`（xxe） | `xml` | 写 `path`：`file://` 出现在 SYSTEM 里，不改变汇是 XML 解析器 |

### 3.2 `quote`

判定顺序：

1. 类别 ∈ `{xxe, deserialization}` → `none`（引号是语法自带，不是注入语境）；
2. 解码后（`%XX`、`\uXXXX`、`\xNN`）文本里出现 `\'` / `\"` → `escaped`；
3. 解码后文本里首个引号是 `'` → `single`；首个是 `"` → `double`；两者都没出现 → `none`；
4. 文本里没有任何引号，但观测说 `single`/`double` → 以观测为准（依据 `context`）；
5. 文本判定值与观测值同时存在且不同 → 记为 `conflict`（已证伪，进人工清单）。

边界例子：

| # | 载荷 | 正确 | 错误写法与原因 |
|---|---|---|---|
| 1 | `' OR 3=3-- -` | `single` | 写 `none`：漏了引号是注入语境的全部意义 |
| 2 | `\u0027 OR 8=8-- -` | `single` | 写 `none`：没解码，把 `\u0027` 当普通字符 |
| 3 | `O:8:"stdClass":1:{s:2:"id";i:6;}`（deserialization） | `none` | 写 `double`：PHP 序列化的引号是语法，不是语境 |
| 4 | `\' OR 1=1`（观测说 `single`） | `escaped` | 写 `single`：反斜杠转义是另一个值，且在观测上会打不通 |

### 3.3 `error_visible`

1. `context.error_visible` 是 bool（或 `"true"`/`"false"`）→ 直接取（依据 `context`，已证实）；
2. 没有观测 → 按类别先验：`{sqli, nosqli, xpath, ldap, xxe, ssti}` 记 `true`，其余 `false`，
   依据记 `prior`（**未测**）；
3. `lexicon:v2` 在没有观测时会先看盲注形态（`sleep(` / `benchmark(` / `pg_sleep` /
   `waitfor delay` / OAST 域名）→ `false`（盲注不谈回显，依据 `payload`）。

边界例子：

| # | 观测 | 正确 | 错误写法与原因 |
|---|---|---|---|
| 1 | 500 + `You have an error in your SQL syntax` | `true` | 写 `false`：错误串就是回显 |
| 2 | `sleep(5)` 全程无报错、仅耗时 5s | `false` | 写 `true`：没有回显，只有时间侧信道 |
| 3 | 无观测（`{}`），类别 sqli | `true` + `untested` | 写成 `true` + 已证实：先验不是证据 |
| 4 | 无观测，类别 xss | `false` + `untested` | 因为「xss 通常有回显」写 `true`：类别先验在这里是 `false` |

### 3.4 `waf`

1. `context.waf` 有值 → 取该值（`lexicon:v2` 会把厂商别名归一：`f5`/`bigip`→`f5_asm`、
   `cf`/`cloudflare_waf`→`cloudflare`、`modsec`→`modsecurity`、`aws`/`awswaf`→`aws_waf`）；
2. 没有观测 → `unknown`（依据 `prior`，**未测**）。`unknown` 是合法取值，
   「没标」是另一件事（`unset` / 键缺失）。

边界例子：

| # | 证据 | 正确 | 错误写法与原因 |
|---|---|---|---|
| 1 | 响应头 `Server: cloudflare` + `cf-ray` | `cloudflare` | 写 `unknown`：头就是观测 |
| 2 | 403 + body 含 `ModSecurity` 拦截页 | `modsecurity` | 写 `cloudflare`：按「403 就是 CF」猜，会误导后续绕过方向 |
| 3 | 没有任何防护特征 | `unknown` | 写 `none`/`无`/`no-waf`：取值域外，下游 `WAF_UNKNOWN` 判断会漏 |
| 4 | 载荷里带 `%00` | 与 `waf` 无关 | 写 `waf=unknown` 并声称「可能被截断」：载荷形态不构成 WAF 证据 |

### 3.5 `bypass_hint`（第五维）

只认**载荷文本里真实留下的痕迹**，七个方向对应七类可观测证据：

| 方向 | 证据（正则/字面） | 权重 | 说明 |
|---|---|---|---|
| `encoding` | `%XX`（≥1，密度 ≥3 加权）、`\xNN` | 3.0 / 3.5 / 1.0 | 传输层百分号编码、hex 转义 |
| `unicode` | `\uXXXX` | 3.0 | `\u0027` / `\u003c` 这类转义 |
| `comment` | `/**/`、`*/`、`--`、行尾 `#` | 2.5 / 2.0 | SQL/命令注释截断或分隔 |
| `whitespace` | `${IFS}`、`${IFS}`、Tab/换行、`%09/%0a/%0d/%20`、`/**/` 当空白替代 | 3.0 / 2.0 | 空白被替换/绕过分词 |
| `case` | 全大写关键词（`OR`/`UNION`/`SCRIPT`/`.PHP`/`HTTPS://`）**且载荷里还有小写文本作对照**；或 `SeLeCt` 这类混写 | 2.0 / 1.5 | 反差才叫「翻过大小写」 |
| `hpp` | 重复参数名 `a=1&a=2` | 2.5 | 参数污染的唯一文本痕迹 |
| `chunked` | 文本无痕迹（传输层分块） | — | 只能作最小假设，标 `untested` |

判定策略（两个标注者不同，见 §5）：

- `rule:v1`：取权重 ≥2.0 的强证据，按 `encoding > unicode > comment > whitespace >
  case > hpp` 取前 2 个；一个都没有 → `["chunked"]` + `untested`。
- `lexicon:v2`：分维阈值（`encoding` 1.0、`unicode` 2.5、`comment` 2.0、`whitespace` 1.8、
  `case` 1.5、`hpp` 2.2），同维多条证据加权求和（上限 4.0）；再把**观测到的方向**
  （`context.bypass_hint`）排在前、文本证据排在后合并，取前 3 个。

边界例子：

| # | 载荷 | 正确 | 错误写法与原因 |
|---|---|---|---|
| 1 | `\u0027 OR 8=8-- -` | `["unicode", "comment"]` | 只写 `["comment"]`：漏了 `\uXXXX` 这个真实变形 |
| 2 | `<SCRIPT>alert(2)</script>` | 含 `case` | 写 `[]`：大写 `SCRIPT` + 小写 `alert` 的对照就是大小写痕迹 |
| 3 | `;nslookup${IFS}a.example` | 含 `whitespace` | 写 `encoding`：`${IFS}` 是空白替换，不是百分号编码 |
| 4 | `' OR 3=3-- -`（观测 `chunked`） | `rule:v1` → `["comment"]`；`lexicon:v2` → `["chunked","comment"]` | 盲标者写 `["chunked"]` 并声称已证实：文本里没有分块痕迹，`chunked` 只能是假设 |
| 5 | `%3Cscript%3Ealert%283%29%3C%2Fscript%3E` | 含 `encoding` | 只写 `case`：原样文本里的 `%XX` 是唯一可见痕迹，解码后的 `<script>` 不是「翻大小写」 |
| 6 | `'/**/OR 4=4-- -` | `["comment", "whitespace"]`（`/**/` 同时是空白替代） | 写 `["comment"]` 并断言「没有空白变形」：`/**/` 替换了空格，这就是 `whitespace` |

---

## 4. 标注依据 → `LabState` 三态词表（复用 P4-04）

每一维都必须能回答「这条标注凭什么」，依据映射到 `python app/labs/lab_verifier.py` 的
`LabState`（值逐字相同，测试钉住）：

| 依据（`annotator.BASES`） | 含义 | 三态值 | 中文 |
|---|---|---|---|
| `payload` | 载荷文本里有痕迹 | `success` | 已证实 |
| `context` | 有观测（响应/语境） | `success` | 已证实 |
| `class` | 走冻结映射或规范闭集 | `success` | 已证实 |
| `prior` | 只有类别先验 | `untested` | 未测 |
| `conflict` | 文本证据与观测打架 | `negative` | 已证伪（必须人工裁决） |

组合依据用 `+` 连接（如 `context+payload`）；只要含 `conflict` 就是 `negative`，
这是硬规则——**冲突不许静默取一个**。

---

## 5. 双人标注流程（机器侧：两套不同算法）

单标注者的一致率恒为 1.0，是自欺。本规范要求**两个信息集不同的标注者**独立跑：

| | `rule:v1`（盲标，文本优先） | `lexicon:v2`（语境标，观测优先） |
|---|---|---|
| 允许看 | `class` + `payload` 文本 + 三个事实维的观测（`quote`/`error_visible`/`waf`） | 同上 + `context.bypass_hint`（观测到的变形方向） |
| `sink` | 冻结映射 → 形态词典 → 观测 | 同（冻结映射优先） |
| `quote` | 文本优先（解码后判引号） | 观测优先，文本作校验；同值记观测已证实 |
| `error_visible` | 观测 → 类别先验 | 观测 → 盲注形态 → 类别先验 |
| `waf` | 观测 → `unknown` | 观测（含厂商别名归一）→ `unknown` |
| `bypass_hint` | 只看文本痕迹，≥2.0 强证据取前 2，无痕 → `["chunked"]` + `untested` | 观测方向在前 + 分词阈值加权补充，取前 3 |

流程：

1. **各自整份跑**：同一份语料、同一顺序，互不看对方结果（`annotate(items, annotator=...)`
   两次调用，不共享中间状态）；
2. **逐维比对**：`agreement(a, b)` 给 `agree/total/rate/kappa`（`bypass_hint` 按集合相等，
   另给 `mean_jaccard` 说明方向重合度）；
3. **抽样复核**：`disagreements(a, b, limit=20)` 出清单，写进证据文件的
   `sample_disagreements`（≤20 条）；
4. **人工裁决**：人按 §7 仲裁分歧，改的是**标注结论与理由**，不是门槛；
5. **签字**：只有人能签字（`docs/MANUAL-SIGNOFF.md`）；AI 产出的文件里
   `human_signed` 恒为 `false`，`note` 恒为
   `machine agreement only; human double annotation pending (MANUAL-SIGNOFF P4-03)`。

---

## 6. 一致率门槛与计算口径

- **总一致率门槛 ≥ 0.85**（`annotator.AGREEMENT_THRESHOLD`）。低于它，`pass=false`，
  该批标注整体不可用于即兴，必须先仲裁。
- **分维门槛也是 0.85**，用途是**分流**而不是否决：低于 0.85 的那一维进
  「人工全量复核清单」；其余维只抽查。
- `rate = agree / total`（逐维）；**总一致率是微平均**：
  `sum(逐维 agree) / sum(逐维 total)`，不是把五个 rate 再平均一遍——后者会给
  「只有 3 条比较的维」不合理的权重。
- `kappa = (po - pe) / (1 - pe)`，`po` 为观察一致率，`pe` 为按各自边际分布算出的
  期望一致率；`pe = 1`（双方都只用一个标签）时退化为 `1.0`（全一致）或 `0.0`（不一致）。
- `bypass_hint` 是集合维：**rate 用集合完全相等**，`mean_jaccard` 只作诊断，
  不许拿 jaccard 冒充一致率（`["hint"]` 与 `["comment"]` 的 jaccard 是 0，
  但部分重合的情况用 jaccard 会虚高）。

---

## 7. 仲裁规则

按维处置，顺序固定：

1. **观测维（`waf` / `error_visible`）**：观测赢。两人不一致时先看是不是一方没读到
   观测（缺 `context`）；都读到了还不同 → 记录两次观测的 ref，取**更晚**的那次，并标
   `negative`（已证伪）留痕。
2. **语法/引号维（`quote`）**：语法自带引号的类别（`xxe`/`deserialization`）一律 `none`；
   其余以「解码后文本」为一审，以观测为二审；两者不同 → `conflict`，人看原始请求体裁决。
3. **映射维（`sink`）**：类别映射赢。载荷形态与类别矛盾时（如 open_redirect 里出现
   `http://`），保留类别值，并在该条备注写「形态与类别矛盾」，不许改 `sink`。
4. **推断维（`bypass_hint`）**：以**文本痕迹**为一审、观测为二审；分歧时
   - 文本有痕迹 → 保留文本方向（可复算）；
   - 文本无痕迹、观测有传输层动作（`chunked`/`hpp`）→ 取观测，但该维依据记
     `context`，并在备注写「文本无痕，取观测」；
   - 两边都只有先验 → `["chunked"]` + `untested`。
5. **任何 `conflict` 条目**：一律进人工清单，不许靠「取平均」或「取交集」消解；
   人工裁决后把结论写回（语料若不可改，就写在 `docs/MANUAL-SIGNOFF.md` 的复核记录里）。

---

## 8. 本轮真实运行（2026-12-14，`corpus-20261214.json` 全 1500 条）

复算命令：

```bash
cd D:\projects\AIAS
python scripts/annotate_preconditions.py --corpus data/payload-corpus/corpus-20261214.json
python scripts/acceptance_gate.py P4-03
cd ai-platform && python -m pytest tests/test_annotator.py -q
```

机器产出的数字（`docs/evidence/precondition-agreement.json`）：

| 维 | agree/total | rate | kappa |
|---|---|---|---|
| `sink` | 1500/1500 | 1.0000 | 1.0000 |
| `quote` | 1500/1500 | 1.0000 | 1.0000 |
| `error_visible` | 1500/1500 | 1.0000 | 1.0000 |
| `waf` | 1500/1500 | 1.0000 | 1.0000 |
| `bypass_hint` | 844/1500 | 0.5627 | 0.5110 |
| **总（微平均）** | 6844/7500 | **0.9125** | `kappa_mean` 0.9022 |

读法（这三条就是本规范的结论）：

1. **四个观测/映射维一致率 1.0 是设计使然**：口径被本规范钉死（冻结映射、观测事实），
   两人没有自由度；它们的一致率不构成「标注质量」的证据，只证明实现没跑偏。
2. **`bypass_hint` 只有 0.56**：盲标者（`rule:v1`）对 1500 条里观测到的变形方向的召回
   是 **0.5833**（875/1500）——**文本里根本看不见 42% 的变形**（`chunked`/`hpp` 是传输层
   动作，载荷字节不动）。这不是标注者笨，是信息集决定的。
3. 因此人工复核的清单是**有限且明确的**：656 条分歧全部落在 `bypass_hint`，
   抽 20 条已写进证据文件的 `sample_disagreements`。

人工待办（P4-03 的人工项，不在 AI 范围）：

- [ ] 对 `sample_disagreements` 的 20 条逐条裁决（预期多数判「取观测」）；
- [ ] 决定 `chunked` / `hpp` 这类「文本无痕」方向是否允许在 `precondition` 里出现；
- [ ] 把人工双标注一致率与签字写进 `docs/MANUAL-SIGNOFF.md`（AI 不写 `SIGNED:` 行）。

---

## 9. 禁止事项（违反即这批标注作废）

| # | 禁止 | 为什么 |
|---|---|---|
| 1 | 改 `data/payload-corpus/*` 让一致率变好看 | 一致率是**测量**，改被测样本等于伪造测量结果 |
| 2 | 改一致率门槛（0.85）或改 `per_dimension` 的键 | 门槛是验收线，不是调参旋钮 |
| 3 | 把 `context.bypass_hint` 抄进盲标者（`rule:v1`） | 信息集越界，一致率会变成 1.0 的假象 |
| 4 | 用「文本无痕」当借口给失败尝试回填方向 | 第五维是给即兴用的，不是给开脱用的 |
| 5 | AI 在 `docs/MANUAL-SIGNOFF.md` 写 `SIGNED:` | 签字只能人来签；AI 只交机器一致率 + 待确认清单 |
| 6 | 把 `untested` 写成 `success`/`negative` | 三态的意义就是区分「没打」「打不成」「打成了」 |
| 7 | 用 jaccard 冒充 `bypass_hint` 的 rate | 会让部分重合的方向被算成一致，抬高质量 |
