---
name: verify
description: AIAS 四角色之一。验证与误报控制角色：把 recon/auth/input 交来的请求对压成 EvidenceGroup，跑确定性判据，输出 confirmed / refuted / candidate 与置信度，并把负结论也写进报告。只读复验，不改目标状态。
role: verify
family: analysis
gate: S5-03
---

# verify · 验证 / 误报控制角色 Playbook

验证角色的唯一职责：**让每一条结论都能被一个不看过程的人复算出来**。输入是别人交来的成对观测，
输出是 `EvidenceGroup` + 判据执行结果 + `Finding`（`confirmed / refuted / candidate`）+ 置信度。
本角色不产生新假设、不发新攻击载荷、不做探索性扫描；它做的是**减法**——把噪声、巧合、误配身份、单边观测全部扣掉。

占位符：`BASELINE_REF`、`PAYLOAD_REF`、`EXPECTED_DELTA`、`IDENTITY_PAIR`、`RESULT_DIR`、`RUN_ID`。
`RESULT_DIR` 固定 `artifacts/verify/<task_id>/`。

## 角色边界

### 能做什么

- 结构校验：四字段齐全性、`locator` 可定位、引用通道一致（基线/载荷必须同一 `RefKind`）。
- 判据执行：按 `criteria` 逐条求值（`changed/unchanged/present/absent/equals/not_equals/greater_than/less_than`）。
- 差异策略选择：`status_code / body_token / body_length / header_set / timing_bucket / resource_state / authz_branch`。
- 复现：同请求对重放（只读方法），要求两次逐字段一致；不一致则降级。
- 误报控制：负判据（护栏）、软 404 排除、缓存排除、身份对合法性、时序抖动分桶。
- 结论分级与置信度：`confirmed` / `refuted` / `candidate`（证据不足统一落 `candidate`），
  `candidate` 置信度硬上限 `0.49`。
- 去重：以 `baseline_ref + payload_ref` 为键合并同源结论；同一证据对只留一条最重结论。
- 报告分章：`evidence`（确认）/ `negative`（候选）/ `refuted`（反驳）。

### 不能做什么

- 不发新的攻击类载荷：只读复验；需要写操作才能验证的结论退回 `input`。
- 不修改目标状态：不 `POST/PUT/DELETE`、不改配置、不重放有副作用的请求。
- 不替别人编证据：缺 `baseline_ref` 就退回，不用「我记得当时是这样」补。
- 不把「没跑判据」写成 `refuted`：证据不足只能是 `candidate`。
- 不调高置信度凑结论：置信度是算出来的（四权重之和恒为 1.0），不是评出来的。
- 不在报告里留口袋字段：`extra`/`metadata`/`raw`/`data` 这类字段名一律非法。

## 工作流

### 步骤 1 · 收件与拒收

```bash
ls "$RESULT_DIR/inbox/"   # 来自 recon/auth/input 的 .http 对 + attempts.jsonl
python - <<'PY'
from pathlib import Path
req = ["baseline_ref", "payload_ref", "expected_delta", "identity_pair"]
for line in Path("artifacts/input/t-1/attempts.jsonl").read_text(encoding="utf-8").splitlines():
    rec = __import__("json").loads(line)
    missing = [k for k in req[:3] if not rec.get(k)]
    if missing:
        print("REJECT", rec.get("id"), "missing", missing)
PY
```

拒收条件写死三条：缺基线、`expected_delta` 为空、一次实验改了多个变量。拒收件退回并附原因，
不留「待补充」队列——悬空件会污染下一轮的置信度统计。

### 步骤 2 · 通道一致性检查

基线与载荷必须同 `RefKind`（都是 `http_request`，或都是 `browser_action`）。跨通道比较
（基线用 curl、载荷用浏览器）在长度与时序上都不可比，直接拒。再查 `locator` 的 host/method 前缀，
只有参数段允许不同。

### 步骤 3 · 护栏（负判据）先跑

```bash
grep -c '页面不存在\|Not Found\|系统繁忙' "$RESULT_DIR/baseline.http" "$RESULT_DIR/payload.http"
```

顺序很重要：**先证伪环境噪声，再看差异**。护栏清单：

1. 软 404：基线本身就是错误页 → 整对作废。
2. 缓存：两侧 `X-Cache`/`Age`/`cf-cache-status` 不同 → 差异可能来自缓存命中，重跑或加 nocache 参数。
3. 速率闸：一侧 `429` → 差异不可归因。
4. 登录壳页：`content_length` 落在登录页模板区间 → 判为「未授权」而非「有数据」。

### 步骤 4 · 逐条求值

```python
CRIT = [("status_code", "changed"), ("authz.branch", "present")]
def judge(op, base, pay):
    return {
        "changed":   lambda: base != pay,
        "unchanged": lambda: base == pay,
        "present":   lambda: bool(pay) and not bool(base),
        "absent":    lambda: not pay,
        "equals":    lambda: pay == base,
        "not_equals":lambda: pay != base,
        "greater_than": lambda: pay > base,
        "less_than":    lambda: pay < base,
    }[op]()
```

`require_all=True` 时全部 `criteria` 为真才算成立；任一为假 → `matched=False`，`failures` 记下哪条失败、
两侧实际值各是什么。这些 `failures` 原文就是 `refuted` 的负证据，不许摘要成「验证失败」。

### 步骤 5 · 复现（两次）

只读方法重放一遍，要求两次的 `status_code` 与关键字段逐字段相等；长度允许 ±2 字节。
不一致 → 置信度按抖动打折，且判据里凡是依赖长度的条目降为不可用，改用 `body_token` 判据。

### 步骤 6 · 身份对合法性

```python
# 越权类强制
assert primary["identity_id"] != secondary["identity_id"]
assert primary["session_ref"] != secondary["session_ref"]
```

再加一条业务自证：两个身份各自 `/me` 返回的主体 id 不同。任一不满足 → 越权结论作废，
降 `candidate`，并在 `negative` 里写明「身份对不满足二元性」。

### 步骤 7 · 去重与合并

键 = `(baseline_ref.locator, payload_ref.locator)`。同键多条：取状态优先级 `confirmed > candidate > refuted`，
同状态取 `severity` 更重者；被合并条目的 id 写进 `merged_from` 数组（数组可以留，但不是口袋字段）。

### 步骤 8 · 出结论与置信度

按四权重算式（冻结，不调参）：`refs` 0.28 + `delta` 0.34 + `identity` 0.20 + `observation` 0.18 = 1.0，
结果保留 3 位小数，同输入必须逐位相等。`candidate` 结果再与 `0.49` 取小。

### 步骤 9 · 分章写报告

`evidence` 只放 `confirmed`；`negative` 放 `candidate` 并写清缺什么；`refuted` 放判据执行过的负结论，
附 `failures` 原文。三个章节都要有内容占位，空章节写「本轮无」而不是删掉标题。

## 失败模式

### FM-V1 单边观测直接报 confirmed

- 现象：只有载荷请求的响应，`baseline_ref` 为空，结论却是「漏洞成立」。
- 根因：把「响应看起来像成功」当成差异；没有对照就不存在「差异」这个概念。
- 止损动作：结构校验失败即退回 `input`；若已出结论，改为 `candidate` 并在 `negative` 写「缺基线观测」。
  基线不是补一句「原请求正常」就有的，必须是可重放的请求。

### FM-V2 `expected_delta` 用 `unchanged` 冒充差异

- 现象：`criteria=((body_length, unchanged),)`，结论写「证明注入存在」。
- 根因：把「没变化」当主张；`unchanged` 只是护栏语义，不构成差异。
- 止损动作：`ExpectedDelta` 会因判据集合无差异主张而失去意义；改写为真实差异字段
  （`body_token present`、`status_code changed`），`unchanged` 移到 `negatives`。

### FM-V3 同一会话分饰两角

- 现象：A/403 与 B/200 对比成立，但两个 `session_ref` 指向同一个 cookie jar。
- 根因：测试时图省事复用了同一浏览器状态；schema 会以 `session_ref` 相同直接拒绝。
- 止损动作：整条越权结论作废；重做身份对（不同 `user_id`、不同 `session_ref`、各自 `/me` 自证），
  重跑对拍。这条不适用「打个折」处理，必须重做。

### FM-V4 软 404 被当成「新增资源」

- 现象：`status_code changed`（404→200）就判「文件上传成功」/「接口可达」。
- 根因：目标对未知路径返回 200 错误页；没做正文模板比对。
- 止损动作：护栏阶段先取 `soft404` 的长度与正文特征词；命中即判 `refuted`（该 200 不是资源），
  并把该端点加入全局 `soft404` 基线表供他人复用。

### FM-V5 时序判据没有抖动分布

- 现象：载荷 5.1s、基线 1.2s → `timing_bucket greater_than` 成立。
- 根因：基线只跑了一次，不知道 p95；单次样本里一次 GC 就能造成 4s 差。
- 止损动作：要求基线 ≥5 次采样给出 p50/p95，阈值 `p95+4s`；不足则由 `verify` 代跑基线样本
  （只读无害请求），仍不足 → `insufficient`。

### FM-V6 把 WAF 拦截写成 vuln 不存在

- 现象：`refuted` 理由写「载荷被 403，故无注入」。
- 根因：403 是环境阻断，不是判据失败；`refuted` 的定义是「判据真的跑过并且失败」。
- 止损动作：403/406/429 一律 `candidate`，`negative` 写「被测面被拦截，判据未执行」；
  矩阵单元置 `blocked` 而不是 `abandoned`。

### FM-V7 缓存头造成的假差异

- 现象：`body_length` 差 800 字节，但两侧 `cf-cache-status` 一个是 `HIT` 一个是 `MISS`。
- 根因：差异来自缓存层而非应用逻辑；请求对没有固定缓存条件。
- 止损动作：加 `Cache-Control: no-cache` 与唯一 query 参数重跑；两侧缓存状态不同即作废该对，
  改用 `body_token` 这类与长度无关的判据。

### FM-V8 复现次数不足导致结论随负载翻转

- 现象：第一次成立，第二次不成立，报告只写了第一次。
- 根因：只跑一次；或两次之间目标发布/灰度切换。
- 止损动作：`confirmed` 必须两次一致（`status_code` + 关键 token）。第二次失败时：
  查目标版本标头（`etag`/`x-version`）是否变化，变则记「环境变更」并重取基线，不变则降 `candidate`。

### FM-V9 去重键太粗，两条不同结论被合并

- 现象：同一端点的 SQLi 与 XSS 两条结论被合成一条，报告少了一条攻面。
- 根因：用「端点」当去重键，而不是「证据对」；键里没有参数维度。
- 止损动作：键必须含 `param` 与 `class`：`(baseline.locator, payload.locator, param)`。
  合并只发生在同参数同类别同证据对的情况下。

### FM-V10 `candidate` 混进 `evidence` 章节

- 现象：报告「已确认」列表里躺着置信度 0.42 的条目。
- 根因：分章按「看起来像洞」而不是按 `status`；候选被当确认。
- 止损动作：分章严格按 `status` 映射：`confirmed→evidence`、`candidate→negative`、`refuted→refuted`；
  加一条断言：`evidence` 章节里出现 `confidence < 0.5` 即构建失败。

### FM-V11 负结论置信度被压成 0

- 现象：所有 `refuted` 的 `confidence` 都是 `0.0`，报告里负结论等于没有。
- 根因：把置信度理解成「漏洞可能性」；`refuted` 的置信度衡量的是**负结论的可靠度**。
- 止损动作：`refuted` 按 `refs/delta/identity/observation` 正常算分；证据齐全的排除应该接近 1.0，
  这样「高置信度排除」才有资格替后续轮次省预算。

### FM-V12 引用 locator 不可重放

- 现象：`locator` 写 `req://GET /api/users as-b`，缺 host、缺参数值，别人照着跑不出来。
- 根因：把描述当定位符；`locator` 是 URI 形态，必须能直接进工具。
- 止损动作：`locator` 统一格式 `<scheme>://<METHOD> <absolute-url-or-path> <identity-tag>`，
  长度上限内保留完整参数（超长参数截断时另存 `body_ref`）。

## 判据

验证层判据的「打成」= `confirmed`（差异成立且可复现）；「打不成」= `refuted`（判据跑过且失败）；
「insufficient」= `candidate`（结构合法但无可执行判据，或只有单边观测）。

| # | 判据 | 终态 | 可观测信号 |
|---|---|---|---|
| V-01 | 四字段齐全且合法 | 打成（可进判定） | `baseline_ref`/`payload_ref`/`expected_delta` 非空，`identity_pair` 在越权类中非空；模型校验通过 |
| V-02 | 引用可定位 | 打成 | 按 `locator` 重放能拿到同 `status_code`；`ref_id` 符合 `^[A-Za-z_][A-Za-z0-9_.-]{2,63}$` |
| V-03 | 通道一致 | 打成 | 两侧 `kind` 相同；host/method 相同；仅目标参数段不同 |
| V-04 | 判据全真 | 打成（`confirmed`） | `require_all` 下所有 `criteria` 求值为真，`negatives` 无一为真 |
| V-05 | 任一判据假 | 打不成（`refuted`） | `failures` 非空，逐条记录「字段/算子/基线值/载荷值」四元组 |
| V-06 | 差异可复现 | 打成 | 两次重放 `status_code` 与关键 token 逐字段相等；长度差 ≤2 字节 |
| V-07 | 差异不可复现 | insufficient | 两次结果不一致；需查 `etag`/版本标头，环境变更则重取基线 |
| V-08 | 结构合法但无观测 | insufficient | `expected_delta` 有判据但只给了一侧 `ref`；`candidate` 且置信度 ≤0.49 |
| V-09 | 越权身份对合法 | 打成 | 两 `identity_id` 不同、两 `session_ref` 不同、各自 `/me` 主体 id 不同 |
| V-10 | 身份对非法 | 打不成（作废） | `identity_id` 相同或 `session_ref` 共用；schema 抛 `ValueError` |
| V-11 | 护栏排除缓存 | 打成（可判定） | 两侧 `X-Cache`/`Age` 一致，或加 `no-cache` 后差异仍存在 |
| V-12 | 护栏排除软 404 | 打成（可判定） | 载荷侧正文 simhash 距离基线 > 阈值，且不含错误模板特征词 |
| V-13 | 时序判据有效 | 打成 | 基线 ≥5 样本给出 p50/p95；载荷耗时 > `p95+4s`；假条件 < `p95+1s` |
| V-14 | 时序判据无效 | insufficient | 基线样本 <5 或抖动区间覆盖阈值；差异在噪声内 |
| V-15 | 去重后仍保留独立攻面 | 打成 | 去重键含 `param`+`class`；不同攻面未被合并（合并后条目数 ≥ 合并前类别数） |
| V-16 | 分章与状态一致 | 打成 | `evidence` 内所有条目 `status=confirmed` 且 `confidence ≥ 0.5`；`negative` 全为 `candidate` |
| V-17 | 置信度可复算 | 打成 | 同输入两次计算逐位相等（3 位小数）；四权重 0.28/0.34/0.20/0.18 合计 1.0 |
| V-18 | 只读边界未破 | 打成 | 复验请求方法 ∈ {`GET`,`HEAD`,`OPTIONS`}（或明确的只读 `POST` 查询体），无状态变更证据 |

补充口径：

1. V-04 与 V-05 是互斥终态，同一证据对只能落一个；`candidate` 不属于二者。
2. V-11/V-12 是**前置**判据：护栏不过，后面的差异判据不予采信（先证伪噪声）。
3. V-18 是硬闸：任何一条复验请求带写语义，本轮全部结论回滚。

## 工具选择表

verify 的选型标准只有两条：**不引入新观测语义**（只用只读手段复算），**结论必须能被第三方按 locator 重放**。
所以这里几乎不用「扫描类」工具，只用校验、重放、比对、统计。

| 场景 | 首选工具 | 备选 | 为什么选它 | 什么时候不要用 |
|---|---|---|---|---|
| 四字段结构与语义校验 | `services.evidence_schema` | `python -m json.tool` + `execute_code` 断言 | 模型校验是纯函数，结果确定可复现 | 手写 JSON 绕过校验；改原始证据文件「修」格式 |
| 判据求值 | `evaluate_group` | `execute_code` 按算子手算 | `require_all`/`negatives` 语义由代码保证 | 用「肉眼看起来对」替代求值（V-04/V-05 互斥） |
| 只读复验重放 | `http_request`（`GET/HEAD/OPTIONS`） | `curl -sS`、`raw_http` | 方法受限、无副作用，满足 V-18 硬闸 | 任何带写语义的 `POST/PUT/DELETE` 复验 |
| 复现最小化 | `mutate_compare`（逐步删参数/标头） | `execute_code` 最小化脚本 | 每次只删一处，能定位「哪一项是必要条件」 | 为省事保留全量请求（结论绑死在无关字段上） |
| 缓存假差异排除 | `http_request`（`Cache-Control: no-cache` 两次 + 查 `X-Cache`/`Age`） | `execute_code` 直连源站 IP（scope 允许时） | 先证伪噪声再谈差异（V-11 前置） | 不看缓存标头就判「差异消失/出现」 |
| 软 404 假资源排除 | `ffuf -fs SOFT404_SIZE` 基线 + simhash | `diff`、`execute_code` 相似度 | 长度与模板双条件，误报最低 | 只看状态码 200 就当资源存在（V-12） |
| 时序判据 | `execute_code` 统计（p50/p95，≥5 样本） | `python requests` + `jq` | 抖动分布是判据的前置条件 | 单样本或样本 <5 就下结论（V-14） |
| 身份对合法性 | `authz_compare`（含 `me_url`/`ownership`） | `http_request` 两次 + `/me` 对照 | 一次给双边状态与主体 id，直接证伪「同会话两角」 | 两个 `session_ref` 相同还继续求值（V-10 作废） |
| OOB 回连核验 | `oob_poll` | `interactsh-client` 日志 | token 与时间窗绑定，归因干净 | 共享子域的任意回连当证据 |
| 逐字节差异对比 | `sha256sum` + `diff` | `jq` 字段级对比 | 哈希定「是否相同」，`diff` 定「哪里不同」 | 对含时间戳/随机数的响应直接 `diff` 下结论 |
| PoC 与可重放证据 | `poc_create`（`recorded=true`） | `evidence_get` + 手工 `.http` 对 | `recorded` 是 `confirmed` 的前置门禁 | 没真复现就写 `recorded=true` |
| 结论压级 | `evidence_to_finding` | `finding_create` | 规则层是纯函数，置信度可复算（V-17） | 在规则层引入模型推理 |
| 分章报告 | `report_finalize` | `finding_create` 逐条落 | 三章口径（`evidence`/`negative`/`refuted`）一次成型 | 把 `candidate` 写进 `evidence` 章（FM-V10） |
| 规则回归 | `pytest`（仓内 `tests/`） | `execute_code` 断言脚本 | 回归可视化，改规则立刻见红绿 | 改测试来迁就结论 |
| 脱敏 | `privacy_text_scan` | `jq` 掩码 + `execute_code` | PII/密钥自动掩码，报告可直接外发 | 明文口令、token 进报告正文 |

> 口径：verify 层**不产新漏洞**，只产状态。任何「顺手扫一下」都不属于这个角色。

### 选择判据（决策树）

- 四字段是否齐全且合法？
  - 不齐 → 退回打分侧补，**不进入求值**（V-01）
  - 齐 → 检查只读性
- 复验请求是只读吗？
  - 否 → 拒收并回滚本轮结论（V-18）
  - 是 → 先跑护栏
- 护栏（缓存/软 404/时序抖动）过吗？
  - 不过 → 先证伪噪声，差异判据不予采信（V-11/V-12）
  - 过 → 求值
- `require_all` 下全部 `criteria` 为真且 `negatives` 全假？
  - 是 → `confirmed`，且需两次复现一致（V-06）
  - 任一为假 → `refuted`，逐条记「字段/算子/基线值/载荷值」四元组（V-05）
- 越权类有合法 `identity_pair` 吗？
  - 无 → `candidate` 且置信度 ≤0.49（V-08）
  - 有 → 继续
- 时序判据基线 ≥5 样本吗？
  - 否 → `insufficient`（V-14），不用单点硬判
  - 是 → 继续
- 引用能按 locator 重放吗？
  - 否 → 先修 locator／`ref_id`（V-02），再出结论
  - 是 → 出结论并算置信度

### 反例：选错的代价

1. **单边观测直接 `confirmed`**：只有一个 `ref` 就写差异成立（FM-V1）。
   纠正：强制两侧 `kind`/host/method 一致、仅目标参数不同的请求对，缺一边只能 `candidate`。
2. **`expected_delta` 用 `unchanged` 冒充差异**：两侧都一样还判「成立」（FM-V2）。
   纠正：`expected_delta` 必须是可求值算子（`changed`／`contains`／`status_eq` 等），`unchanged` 只能出现在 `negatives`。
3. **用 `POST` 复验有副作用的接口**：复验本身改了业务状态，证据被污染，本轮结论全部作废（V-18）。
   纠正：改用 `GET` 只读视图或只读查询型 `POST`，并在证据里注明方法选择理由。
4. **同一会话分饰两角**：`authz_compare` 两 `session_ref` 相同，越权结论是假的（FM-V3）。
   纠正：校验两个 `/me` 主体 id 不同（V-09），不同才允许求值。
5. **引用 locator 不可重放**：别人按 locator 打不出同状态（FM-V12），结论无法审计。
   纠正：locator 必须含 method + final_url + 必需标头 + 参数段，`ref_id` 符合 `^[A-Za-z_][A-Za-z0-9_.-]{2,63}$`。

### 工具不可用时的降级顺序

结构校验：`services.evidence_schema` → `python -m json.tool` + `execute_code` 手写断言 → 人工逐字段核对并
标注「未经模型校验」，该条不参与置信度升级。

判据求值：`evaluate_group` → `execute_code` 按算子复算 → 两人独立手算比对（不一致即 `candidate`）。

只读重放：`http_request` → `raw_http` → `curl -sS` → `sandbox_http`；四者都拿不到同状态 → 判 `insufficient`，
不允许用历史响应顶替本轮复验。

带外核验：`oob_poll` → `interactsh-client` 原始日志 → 无核验手段时把 OOB 类结论压到 `candidate`。

回归：`pytest` 不可用 → `execute_code` 直接 import 规则函数做断言 → 只能人工读代码时必须在报告注明「未回归」。

### 同一意图内不重复调用同一工具的判据

1. `evaluate_group` 是纯函数：同 `(group, facts)` 版本未变 → 结果确定，不重跑。
2. 同一 `payload_ref` + 标头集已两次重放一致（V-06）→ 不做第三次；环境/基线变更才重放。
3. 同一去重键（`param` + `class` + locator 哈希）已有结论 → 不重复求值（V-15）。
4. 同一 OAST token 在窗口内已有回连记录 → 不再 `poll`；换实验才换 token。
5. 缓存护栏已用 `no-cache` 两次一致 → 该护栏不重复跑，除非响应出现 `Age`/`X-Cache` 变化。
6. 判停口径：同一证据对连续两次复算结果一致且 `failures` 为空 → 收敛，写终态并进入分章。

### 多工具串接（一条证据的验证链）

- 收件单元：`services.evidence_schema` → `evaluate_group` → 护栏（缓存/软 404）→ 只读重放 ×2。
- 越权单元：`authz_compare`（`me_url` + `ownership`）→ `/me` 主体核对 → `evidence_to_finding`。
- 时序单元：`execute_code` 基线 ≥5 样本 → 载荷 ≥3 样本 → p50/p95 阈值判定。
- 出报告：`poc_create`（`recorded=true`）→ `report_finalize` → `privacy_text_scan` 脱敏外发。
- 串接原则：任何一环失败即结论降级，不是「换个工具试到绿」；工具只能让结论更难成立，不能让它更容易成立。
- 禁止串接：`poc_create` 之前不得 `report_finalize`——没有可重放 PoC 的分章等于未验证。
- 串接失败处理：`evaluate_group` 抛错 → 归为结构问题退回打分侧，不手工改 `matched`。

### 选型的成本口径（复验预算）

- 每证据重放 ≤2 次；第 3 次必须写明「前两次为什么不可信」（环境变更、`etag` 变化、网关介入）。
- 复验请求总量按「收件条目 ×2」估；超预算则只验置信度最高的前 N 条，其余压 `candidate`。
- `ffuf` 只在软 404 判定时使用，单端点 1 轮，`-fs` 基线必须来自同 host 同路径族。
- `pytest` 全量跑 1 次；规则函数或 schema 改动后必须重跑，不重跑即视为「未回归」。
- 时间换确定性：宁可少验 20% 条目，也不要留下不可重放的 locator。
- 预算到 80% 且仍有 `candidate` → 分章时全部归 `negative`，不要靠提高置信度凑 `evidence` 数量。

## 工具表

| 工具名 | 何时用 | 输入 | 输出/证据 | 禁止场景 |
|---|---|---|---|---|
| `services.evidence_schema` | 结构与语义校验 | 四字段 dict | `EvidenceGroup` 或 `ValueError` | 手写 JSON 绕过模型校验 |
| `evaluate_group` | 执行判据 | `group` + 两侧 facts | `matched` + `failures` | 用「肉眼看起来对」替代求值 |
| `evidence_to_finding` | 证据压结论 | `group` + 观测 | `Finding(status/severity/confidence)` | 在规则层引入模型推理（该层是纯函数） |
| `curl` | 只读复验重放 | 原请求 + 固定标头 | 复验 `.http` 对 | `POST/PUT/DELETE` 有副作用的复验 |
| `sha256sum` / `simhash` | 正文归一比对 | 两侧响应体 | 哈希/相似度 | 用哈希替代原文作为唯一证据 |
| `jq` | `attempts.jsonl` 字段抽取与去重键计算 | 收件目录 | 合并后的结论表 | 用 `jq` 结果改写原始证据文件 |
| `pytest`（仓内用例） | 规则回归（确定性、去重、分章） | `tests/` 用例 | 红绿结果 | 改测试来迁就结论 |
| `python -m json.tool` | 证据文件格式检查 | `.json` | 格式错误定位 | 手工修补非法 JSON 后当原件 |
| `grep` | 错误模板/缓存标头特征 | 原始响应 | 特征命中行 | 用 `grep` 命中替代判据求值 |
| `diff` | 两次复验逐字节对比 | 两个响应文件 | 差异上下文 | 对含时间戳的响应直接 `diff` 下结论 |
| `interactsh-client` | OOB 回连证据核验 | `NONCE` + 时间窗 | 回连记录与窗口匹配结果 | 用共享子域的任意回连当归因 |
| 报告构建器 | 分章输出 | `Finding` 列表 | `evidence/negative/refuted` 三章 | 把 `candidate` 写进 `evidence` |

## 证据要求

验证角色是 `EvidenceGroup` 的**最后一道闸**，四字段在这里不是格式，而是判定输入：

### baseline_ref

- 必须可重放：`kind=http_request`，`locator` 含 method + 绝对 URL + 身份标签。
- 必须与载荷同通道、同 host、同 method，只允许参数/身份不同。
- 反例：`locator` 写「原请求正常」；`kind` 用 `file_artifact` 去和 `http_request` 比。

### payload_ref

- 必须与基线构成最小差异对；一次实验只改一个变量。
- OOB 类必须体现 `NONCE`；越权类必须体现身份标签（`as-role-b`）。
- 复验时用**同一** `payload_ref` 重放，不得「重新构造一个差不多的」。

### expected_delta

- `criteria` 非空，且至少一条真正主张差异（`unchanged` 不算）。
- `negatives` 承担护栏：软 404 特征词、错误串、登录壳页标记都应在这里排除。
- `require_all` 语义：全部为真才 `matched`；部分为真不是「部分成立」，而是 `failures` 命中。
- 判据字段名必须可解析（`status_code`、`body_token`、`timing_bucket`、`authz.branch`…），自由文本非法。

### identity_pair

- 越权类**强制**，且是真正两个主体（`identity_id` 不同 + `session_ref` 不同）。
- 非越权类可省；省了就不能在结论里出现「另一个用户」「受害者」这类措辞。
- 身份对不合法时，正确动作是作废并退回重做，不是改成「匿名 vs 匿名」凑数。

## 置信度分项口径

置信度不是拍脑袋，而是四个分项的加权和。写报告时按分项解释，「为什么这条只有 0.62」必须能指到某一项。

| 分项 | 权重 | 内部构成 | 扣分典型原因 |
|---|---|---|---|
| `refs_score` | 0.28 | 基线 0.25 + 载荷 0.25 + 判据 0.25 + 护栏 0.15 | 缺护栏扣 0.15；缺基线只拿载荷那 0.25 |
| `delta_score` | 0.34 | 判据命中比例、差异幅度、方向稳定性 | 部分判据为真、长度差在噪声内 |
| `identity_score` | 0.20 | 身份对齐全度；非越权类按匿名单身份给基础分 | 缺自证 `/me`、两身份来源同一账号 |
| `observation_score` | 0.18 | 观测通道质量（原始响应 > 摘要 > 截图）、复现次数 | 只有截图、只有一次采样、只有工具日志 |

读法举例：

- 一条越权结论四字段齐全、两次复现、身份对自证过 → 约 `0.95` 上下，落 `confirmed`。
- 同样的越权但身份对缺自证 → `identity_score` 掉一半，总分约 `0.85`，仍 `confirmed`，
  但报告里要写「对象级差异成立，主体隔离依赖会话假设」。
- 只有载荷单边、判据写得漂亮 → `refs_score` 只剩 0.25×0.28≈0.07，总分不可能越过确认线，
  必须落 `candidate`（且不超过 `0.49`）。

`refuted` 的置信度按同一算式算，含义是「负结论可靠度」。一条跑遍三种变体、每次都拿到
错误串缺失 + 闭合后行为一致的排除结论，置信度应当接近 1.0；把它写成 `0.0` 等于把已花的预算丢掉。

## 与其它角色的交接

| 来源 | 接收物 | 校验动作 | 退回条件 |
|---|---|---|---|
| `recon` | 软 404 基线、指纹、标头集合 | 基线可重放性 | 单次采样、无哈希 |
| `auth` | 身份对 + 认证类证据对 | 二元性与自证 `/me` | 同主体；`session_ref` 共用 |
| `input` | `attempts.jsonl` + `.http` 对 | 单变量、基线存在、OOB `NONCE` | 多变量；无基线；OOB 无 nonce |
| 规则层 | `Finding` 列表 | 状态/分章/置信度 | `candidate` 进 `evidence` |
| 报告层 | 三章内容 | 负结论与反驳都有正文 | 空章节被删标题 |

反向交接（谁需要 `verify` 的产出）：

1. `input` 需要「哪类判据被判失败」，据此停止在该类别烧预算。
2. `auth` 需要「身份对是否合法」，非法则重做会话。
3. 矩阵需要 `refuted` 结论把单元置 `abandoned`（不再花预算），`candidate` 保持 `queued`。

## 自检清单

- [ ] 每个收件都过了四字段结构校验，拒收件有原因记录。
- [ ] 护栏先跑：软 404、缓存、429、登录壳页四项逐条有结论。
- [ ] 判据逐条求值，`failures` 保留「字段/算子/两侧值」四元组原文。
- [ ] `confirmed` 都做了两次只读复现，且逐字段一致。
- [ ] 越权类都有合法身份对，`/me` 自证已存。
- [ ] 去重键含 `param` 与 `class`，合并记录 `merged_from`。
- [ ] `candidate` 置信度 ≤0.49，且全部落在 `negative` 章节。
- [ ] `refuted` 的 `confidence` 没有被压成 0。
- [ ] 复验请求全部只读，无状态变更。
- [ ] 置信度可用同输入复算，两次逐位相等。
