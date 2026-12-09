# 1B 前置报告 · 事故收口 + Q1/Q2 · 2026-12-10

- 目的：完成 1B 的三个前置条件（事故收口、口径统一、重试可观测）
- 基线：`9f67a3d`（1A 收口）→ 本报告对应提交见 §5
- 结论：**三项全部完成**；1B 可以开工

---

## 0. 摘要

| 项 | 结论 | 证据 |
|---|---|---|
| 事故写进缺陷台账 | `00-DEFECTS.md` 新增 `INC-20261210-01`（现象/影响/不可恢复/可接受/后续规则） | `docs/00-DEFECTS.md` |
| 删除三步法硬规则 | `00-RULES.md` **R6** + `scripts/db-safe-delete.ps1`（默认只预检） | §1.2 |
| 正确谓词教学 | `json_type(...)='STRING'` vs `->> ... IS NOT NULL` 实测对照 | §1.3 |
| Q1 口径 | **口径一致**：两边收集 1512/1512（差集 0）；35 的 passed 差 = 35 条"宿主缺依赖/缺网络"的 skip | §2 |
| Q2 重试留痕 | warning + JSONL + G-04 detail 三处可见；单测证明非静默 | §3 |

---

## 1. 事故收口

### 1.1 缺陷台账条目（INC-20261210-01）

写入 `docs/00-DEFECTS.md`（不是只写在批次报告），字段齐全：
现象（含错误 SQL）、影响（147→23 / 124 行）、不可恢复原因（备份早于产生时间）、
为何可接受（统计已固化在 `49b3f94`、孤儿数据、业务表未动）、后续规则（R6）。

### 1.2 硬规则 + 执行工具

`docs/00-RULES.md` 新增 **R6 数据删除三步法**：

```text
① 预检：先跑 SELECT COUNT(*)（同样的 WHERE），把数字打出来
② 落盘：命令 + 输出写进 docs/evidence/<date>/
③ 执行：确认数字与预期一致，才允许 DELETE；删后再数一次
禁止：直接 DELETE ... WHERE <JSON 谓词>；清理孤儿与清理业务数据写同一条 SQL
```

工具 `scripts/db-safe-delete.ps1`：

```powershell
# 只预检（安全默认）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\db-safe-delete.ps1 `
    -Table task_evidence `
    -Where "task_id NOT IN (SELECT id FROM task) AND json_type(payload->'`$.data.url') = 'STRING'"
```

```text
[1/3] 预检：SELECT COUNT(*) FROM task_evidence WHERE task_id NOT IN (SELECT id FROM task)
            AND json_type(payload->'$.data.url') = 'STRING';
      命中行数 = 0
[2/3] 预检结果已落盘：docs\evidence\db-delete\20261210_012504_aias_task_evidence.txt
[3/3] 未加 -Execute，只做预检（安全默认）。
```

保护措施：`Where` 少于 3 字符或为 `1=1` 直接拒绝；`-Execute` 必须带 `-ExpectCount` 且与预检一致，
否则退出码 2 且不执行；执行后再跑一次同谓词 `COUNT(*)` 并写入同一份证据文件。

### 1.3 正确谓词（教学材料，含实测）

错误写法为什么错 —— MySQL 对 **JSON null** 的三条语义（`q3-json-null-predicate.txt`）：

```sql
select json_type(json_extract('{"a":null}', '$.a'))                    as json_type_of_null,
       json_unquote(json_extract('{"a":null}', '$.a'))                 as as_string,
       (json_unquote(json_extract('{"a":null}', '$.a')) is not null)   as wrong_predicate_is_not_null,
       (json_type(json_extract('{"a":null}', '$.a')) = 'STRING')       as right_predicate_json_type;
```

```text
+-------------------+-----------+-----------------------------+---------------------------+
| json_type_of_null | as_string | wrong_predicate_is_not_null | right_predicate_json_type |
+-------------------+-----------+-----------------------------+---------------------------+
| NULL              | null      |                           1 |                         0 |
+-------------------+-----------+-----------------------------+---------------------------+
```

即：`->>` 把 JSON null 变成**字符串 `'null'`**，`IS NOT NULL` 恒真（错）；
`json_type()` 对 JSON null 返回 SQL NULL（对字符串才返回 `'STRING'`）。

正确写法（任选其一）：

```sql
-- 判类型（推荐，意图最清楚）
WHERE json_type(payload->'$.data.url') = 'STRING'

-- 判值（把 null 当 JSON 值比较，而不是当字符串）
WHERE payload->'$.data.url' <> CAST('null' AS JSON)

-- 兜底：先预览再删（三步法的 ①）
SELECT id FROM t WHERE COALESCE(payload->>'$.data.url', 'null') <> 'null';
```

---

## 2. Q1：容器 1511 vs 宿主 1476，差在哪

### 2.1 数据（逐条对比，脚本 + 原始输出都已入库）

```text
python docs\evidence\audit-20261210\q1_compare.py \
  docs\evidence\audit-20261210\q1-host-ids.txt docs\evidence\audit-20261210\q1-cont-ids.txt \
  docs\evidence\audit-20261210\q1-host-skips.txt docs\evidence\audit-20261210\q1-cont-skips.txt
```

```text
== 1) 采集集 ==
host collected = 1512
cont collected = 1512
only in host   = 0
only in cont   = 0
same collection = True

== 2) 跳过集 ==
host skipped = 36
cont skipped = 1

== 3) 只在宿主 skip（容器里真跑并通过）==
count = 35
   20  需要 compose 网络（backend:8080）
    5  需要真 Redis 租约
    4  migration 目录未挂载
    3  缺 weasyprint（PDF）
    2  需要 playwright chromium
    1  需要 Linux 二进制

== 4) 结论 ==
pass 差值预测 = host_only_skips - cont_only_skips = 35
口径一致（同一份收集集 + 同一套 skip 逻辑，差异只来自缺依赖/缺网络）
```

两边共有的那 1 条 skip 是 `tests/test_bench_p6.py:185`（`P5_REAL_LAB=1` 才跑）。

### 2.2 逐条清单（按文件）

| 文件 | 条数 | skip 原因 | 容器里 |
|---|---|---|---|
| `test_http_engine.py` | 20 | 需要 compose 服务 `backend:8080` | 真跑 + 通过 |
| `test_tool_lock_redis.py` | 5 | 需要真 Redis 租约 | 真跑 + 通过 |
| `test_catalog.py` | 3 | `migration/` 目录未挂载 | 真跑 + 通过 |
| `test_gadgets.py` | 1 | 同上 | 真跑 + 通过 |
| `test_report_pdf.py` | 2 | 宿主缺 weasyprint | 真跑 + 通过 |
| `test_report_router.py` | 1 | 同上 | 真跑 + 通过 |
| `test_browser_engine.py` | 2 | 宿主没装 playwright chromium | 真跑 + 通过 |
| `test_bench_p6.py` | 2 | ① `P5_REAL_LAB` opt-in（两边都 skip）② 需要 Linux `/bin/ls` | ① skip ② 真跑 |

### 2.3 结论：是"口径一致"，不是"两边各自全绿"

- **收集集完全相同**（1512 = 1512，双向差集 0）——不是"两套测试"；
- **同一套 skip 逻辑**，差异只来自运行环境（宿主机没有 compose 网络 / 真 Redis / weasyprint /
  chromium / Linux 二进制）；
- 数值上：`1511 = 1476 + 35`，`35 = 36(宿主 skip) − 1(两边共同 skip)`，**没有无法解释的差额**。

因此后续表述统一为：**"同一份收集集、同一套跳过逻辑；容器口径 1511 passed/1 skipped，
宿主口径 1476 passed/36 skipped，差异 35 条全部是环境依赖导致的 skip。"**
不再使用"两边各自全绿所以等价"这种含糊说法。

---

## 3. Q2：G-04 的传输层重试必须可观测

### 3.1 设计（三条通道，缺一不可）

```text
① warnings.warn("[g04-retry] attempt=1 error=ReadError… elapsed_ms=NN")
   → pytest 的 warnings summary 一定出现在 G-04 的 output_tail 里
② 追加一行 JSON 到 docs/evidence/acceptance/g04-retries.jsonl
   （ts / test / attempt / error / elapsed_ms；容器里 docs/ 没挂载则只 warn 不抛）
③ acceptance.ps1 把累计条数写进 G-04 的 detail：g04_retries_total=N
   → 下次 GLOBAL 的 evidence JSON 直接能看到（即使本轮没触发）
```

断言保持原样：`ok is False` / `introspection_enabled is False` / `"不是 JSON" in reason`。

### 3.2 代码

```python
if "ReadError" in str(out.get("reason") or ""):
    _record_retry(1, str(out.get("reason") or ""), elapsed_ms)
    out = await graphql_schema_dump({"url": f"{base}/page"})
```

### 3.3 证明"不是静默的"

单测 `test_retry_is_observable`（`tests/test_authz_tools.py`）同时校验两条通道：

```text
python -m pytest -q tests/test_authz_tools.py
26 passed
```

- 断言 `warnings.catch_warnings` 里出现 `[g04-retry]`
- 断言 JSONL 里写入了 `attempt=2 / elapsed_ms=37 / error 含 ReadError`

> 本轮 GLOBAL 未触发重试（没有 flake），所以 JSONL 还没有记录；但 `g04_retries_total=0`
> 会出现在下一次 GLOBAL 的 evidence JSON 里 —— 通道已接通，触发即可见。

### 3.4 未做（登记）

W-06 仍在：`local_server()` 没有 ready 探测，根治方案（启动后先握手一次）留批 4；
本轮只保证"重试可见"，不假装已经解决抖动本身。

---

## 4. 变更清单

```text
docs/00-DEFECTS.md                       + INC-20261210-01
docs/00-RULES.md                         + R6 数据删除三步法
scripts/db-safe-delete.ps1               新增（预检/落盘/执行；-Execute 需 -ExpectCount 一致）
scripts/acceptance.ps1                   G-04 detail 追加 g04_retries_total
ai-platform/tests/test_authz_tools.py    _record_retry + 单测（重试留痕）
docs/evidence/audit-20261210/q1_*.txt    Q1 原始输入与对比输出
docs/evidence/audit-20261210/q3-json-null-predicate.txt   JSON null 语义实测
docs/evidence/db-delete/*.txt             三步法预检记录
```

---

## 5. 提交与下一步

见下一条提交（`docs(1B-pre): 事故收口 + Q1/Q2`）。

**1B 开工顺序**（按批准口径）：

```text
1. DecisionFrame.args_hint（可选字段，兼容旧 frame）
2. compile：args_hint > next_action 的 URL/方法 > 上一步 observation 与 current session > task.target
3. compiled_args 事件：source ∈ {from_hint, from_next_action, from_observation, from_target}
4. invalid_args 返回 hint + available；三振熔断 + tool_disabled_for_task 事件
5. 验收 ③④⑤（含证据判定代码）+ 入门线 ①
6. NEW-07 合并（js_api_extract 参数化 + js_extract_apis 降为 alias，工具数保持 123）
7. path_roots 事实调查与按族拆分（可排 1B 之后）
```
