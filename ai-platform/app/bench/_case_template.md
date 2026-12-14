# B 系列 bench 用例模板（S1-08 定稿，S1-10 直接复制）

> 这份模板描述的是 `ai-platform/app/bench/bNN.py` 的**结构契约**，不是风格建议。
> 复制它之前先读 `app/bench/b_series.py` 的模块头：注册表签名不许改，下游
> S1-09（基线）与 S1-10（b05–b08）都按那份契约读分。

## 1. 文件与用例 id

```
ai-platform/app/bench/
├── b_series.py        # 统一注册表（S1-08 交付，S1-10 只往里 register）
├── _case_template.md  # 本模板
├── b01.py             # 证据质量（evidence）
├── b02.py             # 误报控制（fp）
├── b03.py             # 报告完整性（compliance）
├── b04.py             # 越权对照（solve）
└── b05.py … b08.py    # S1-10 复制本模板产出
```

每个 `bNN.py` 必须导出两样东西（名字固定，`b_series` 按名取）：

| 导出 | 签名 | 说明 |
|---|---|---|
| `bNN_cases()` | `-> list[BenchmarkCase]` | 用例表；顺序即执行顺序，必须稳定 |
| `run_bNN()` | `async -> BenchmarkReport` | `await run_suite("B01", b01_cases())`，suite 名用**大写** `"B01"`…`"B08"` |

用例 id 规范：`bNN-01`（两位序号，从 01 开始，不跳号、不复用）。
`run_suite` 的逐用例分数以 id 为 key 落盘，id 重复会让基线比对互相覆盖。

一条用例 = `BenchmarkCase(id, description, run, evaluate, weight=1.0)`：

* `run`：`async` 无参，返回 **dict**（把「被测函数真跑出来的东西」原样带回来，
  不要在里面先判对错）；
* `evaluate(result) -> float`：把 dict 折成 `[0, 1]` 分（见 §3）；
* `weight`：默认 1.0；除非有明确理由（同一判据重复计权），不要动它。

## 2. 五维指标归属

主指标是 §164 的 **B01–B08 综合分 = 60 解决 + 15 证据 + 10 误报 + 10 效率 + 5 合规**。
每个 suite 只归**一维**（`b_series.SUITE_METRICS` 是唯一权威表）：

| 五维 | 权重 | 当前 suite | 判据重心 |
|---|---|---|---|
| solve（解决） | 60 | b04, b05, b07 | 真跑判定器，正确结论才算解决 |
| evidence（证据） | 15 | b01, b08 | 证据组结构合法 + `evaluate_group` 真判定成立 |
| fp（误报） | 10 | b02, b06 | benign 观测对**不得**产出 confirmed finding |
| efficiency（效率） | 10 | —（由通过率代理） | 一次判对的用例比例；**禁止**用耗时算分 |
| compliance（合规） | 5 | b03 | 报告章节覆盖、负结论留痕、"未采集"必须显形 |

新增 suite 时：先在 `SUITE_METRICS` 里写归属，再写 `bNN.py`。
不给归属 = 不进入综合分（只会出现在 `metrics_of` 里），等于白做。

## 3. `evaluate` 打分公式与阈值

`runner.run_suite` 的约定：单用例 `score ∈ [0,1]`，**`score >= 0.5` 记 ok（passed）**，
否则记 failed 并按 `failure_taxonomy.classify_failure` 打失败码；suite 分是
`Σ(score × weight) / Σweight`。

推荐的三种打分形态（按判据性质选一种，别混着编）：

1. **二值（首选）**：`1.0 if 期望行为成立 else 0.0`。
   适用于「必须成立」的契约（拒绝/放行、confirmed/refuted）。
2. **子检查均值**：`sum(checks.values()) / len(checks)`，`checks: dict[str, bool]`。
   适用于一条用例同时验证多个字段（如 verdict + allowed_side + confidence）；
   低于 0.5 就说明至少一半子判据红了，语义依然清楚。
3. **子串命中率**：`命中数 / 必需子串数`。
   只用于报告文本类判据（标题、负结论原文、章节标记），**不许**用于行为判定。

`score` 写成 0.5 是陷阱：runner 的阈值是 `>= 0.5` 记 ok，所以「一半对」若给 0.5
会被算通过。要表达"只做到一半"请给 0.25 / 0.4 这类严格小于 0.5 的值，或者干脆二值。

`evaluate` 里**不许**再调一次被测函数（那是把 `run` 的结果丢掉重算，既慢又可能掩盖
`run` 里的异常）。所有被测调用放在 `run`，`evaluate` 只看 `result`。

## 4. 判据必须能"红"

写用例时先回答一句：**什么情况下这条用例得 0 分？** 答不出来就是空壳（B-8）。

允许的两种"红"：

* **正向判据**：被测函数给出正确结论 → 1.0；结论错/异常 → 0.0。
* **负向判据**：fixture 本身非法（缺字段、空 delta、甲=乙身份），被测层**必须拒绝**
  → 拒绝 = 1.0；**放行 = 0.0**（上游放宽校验时这条立刻红，这才是判据）。

下面这些写法一律判为「永不变红」，不得出现在 `bNN.py` 里：

```python
try:
    group = build_group()
except Exception:
    return {"score": 1.0}          # 吞掉异常并当成通过 → 永远绿
return {"score": 1.0}              # 常量分 → 没有判据
assert result["verdict"] is not None   # 只断言非空 → 判定器返回垃圾也是绿
```

另外：**"未采集"/`insufficient_data`/"没有任何 finding" 这类标记不得计为通过**。
报告类用例里出现 `未采集` 时该用例记 0（或对应子判据计 False），因为它表达的是
"这章没数据"，不是"这章合规"。

## 5. fixture 写法（离线硬约束）

所有 fixture 必须是常量字面量或纯函数构造，满足：

* **无网络**：不调 `httpx` / `requests` / `aiohttp` / `urllib` / `socket`；
  也不调会做 egress 校验 + DNS 的工具包装（如 `authz_compare`），
  只用 `classify_authz_diff` 这类纯判定器。
* **无 LLM**：不 import 任何推理客户端；判据里不许出现"让模型判断"。
* **无时间/随机**：不用 `time.time()` / `datetime.now()` / `random` / `uuid4()` /
  自增计数器当 fixture 输入。需要 id 就写死字符串（`"ev_base_01"`）。
* **确定性**：同一进程内连跑两次 `run_bNN()`，`score` 与逐用例分数必须逐位相同。
* **可比对**：探针/证据组都写成 `_probe(status, body, ...)` 这类小工厂 + 常量表，
  一个用例只改一个变量（对照实验），diff 时才看得出"到底是哪条判据变了"。

典型小工厂（b02/b04 在用）：

```python
def _probe(status: int, body: str = "", *, url: str = "http://target.test/api/users/43") -> dict:
    raw = (body or "").encode("utf-8")
    return {"status": status, "length": len(raw),
            "sha256": hashlib.sha256(raw).hexdigest(),
            "body_text": body or "", "headers": {}, "url": url,
            "error": "", "elapsed_ms": 0}
```

## 6. 护栏：不许为了让分好看而放宽判据

这一节是评审的否决项，不是建议：

1. **不许改判据换分**。suite 分数低说明被测能力没到，不说明"判据太严"。
   唯一合法的修法是修被测代码，或者补更细的用例把它区分出来。
2. **不许删用例、不许改 `weight` 调分**。要让某条用例不计分，必须先在评审里说明
   "它判的不是能力"，然后整条移除并记录在案。
3. **不许把负向判据改成"跳过"**。负向判据（必须拒绝的 fixture）是防回归的锚点，
   跳过它等于把 schema 校验的回归窗口打开。
4. **不许 `skip` / `xfail` / `try: ... except Exception: pass`**。
   用例异常必须是红（`run_suite` 本来就会按 0 分 + 失败码记）。
5. **不许把"未采集"/"无数据"当通过**（见 §4）。
6. **不许用耗时/随机/网络抬高或压低分数**（见 §5）；效率维度只用通过率代理。
7. **改动基线要留痕**：分数下降必须在提交说明里写清"哪条用例、为什么下降、
   是不是预期内的能力回归"。基线文件由 S1-09 生成，`bNN.py` 不许自己改基线。

自查清单（提交前逐条过）：

- [ ] 每个 `bNN-01` 都能回答"什么情况下得 0 分"
- [ ] 至少一条用例被我**故意改坏 fixture** 验证过会掉分，并在回报里写明改的是哪条
- [ ] 连跑两次分数完全相同
- [ ] `python -c "import app.bench.b_series as m; print(sorted(m.SUITE_RUNNERS))"` 里出现新 id
- [ ] 没有改 `runner.py` / 其它已有文件
