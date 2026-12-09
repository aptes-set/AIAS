# 批 1B 执行报告 · 2026-12-10

- 范围：`DecisionFrame.args_hint` + 参数编译 + `compiled_args` 事件 + 空参引导 + 三振熔断 + NEW-07 合并
- 基线：`45c1e1e`（1B-pre：事故收口 + Q1/Q2）
- 运行环境：docker compose 全栈 + auth-lab（`host.docker.internal:18082`），**真 LLM（deepseek）**
- 证据目录：`docs/evidence/audit-20261210/b4*`、`b5*`；原始 JSON 可复跑

---

## 0. 摘要（对照批准口径）

| 判据 | 结果 | 数据 |
|---|---|---|
| ① 入门线：args 非空率 ≥90% | **PASS** | 12/12 = **100%**（真 LLM，12 步任务） |
| ③ 证据可定位 | **仅在"2 端点口径"下达标**（不是"4 端点达标"） | 喂入端点提示后可到 4 端点/3 合格；**自主模式（无提示）6 次实测：端点 1~3、合格 0~2**，从未到 3 → 见 `REPORT-2026-12-10-1B-FOLLOWUP.md` |
| ④ 参数来源可追溯 | **在自主模式下成立；喂答案那次扣除后 = 0** | 自主 6 次：60 条 compiled_args / 3 端点，url 全部来自模型自己的 next_action；喂单端点那次 10 条 hint **100% 来自 user_instruction**，扣除后 0 |
| ④b（补充）无 args_hint 也能编译 | **PASS** | 桩 reasoner 三步：3 个 url 全部 `source=from_next_action` |
| ⑤ 空参数熔断（6 工具 × 3 次） | **PASS** | 18/18 次带 hint+available；6 个工具全部 `tool_disabled_for_task` + 路由不再产出；作用域=任务级、B 任务自动恢复（见 followup §3） |
| NEW-07 合并 | **PASS** | 工具数仍 **123**；`js_api_extract` 唯一实现（anyOf），`js_extract_apis` 为 deprecated alias |
| 回归 | 见 §7 | 容器 / 宿主 / 前端 / GLOBAL 全绿（数字在 §7） |

> **结论口径（按复审要求改写）**：③ **在 2 端点口径下达标**；"4 端点 / 3 条合格证据"需要人工提示，
> 记为 **DEV-01 人工提示依赖**，不作为 1B 的自主能力证据。本批次**不宣称** "1B 全量达标"。

---

## 1. 实现清单（严格在批准范围内）

```text
app/runtime/models.py       DecisionFrame.args_hint（可选；有界校验；无此字段时行为不变）
app/runtime/compile_args.py 新增：四优先级编译 + sources(from_hint/from_next_action/from_observation/from_target)
app/runtime/arg_hints.py    新增：invalid_args → hint + available + example + required/optional
app/runtime/executor.py     invalid_args 返回带上 hint/available；execute() 接收 available
app/runtime/service.py      编译接线 + compiled_args 事件 + _track_invalid_args（三振）+ tool_disabled_for_task
app/runtime/tool_router.py  仅新增 exclude 过滤（评分逻辑未改）
app/runtime/reasoner.py     system prompt 要求 next_action 写出具体 URL/路径，并允许 args_hint
app/runtime/schema.py       anyOf 支持（"url 或 js_text 至少一个"），以及 required-only 子 schema 按 object 处理
app/agent/authz_tools.py    js_api_extract 参数化（url|js_text|mode）+ schema anyOf
app/agent/executor.py       js_extract_apis → 转发到 js_api_extract(mode=apis)，标 deprecated
app/agent/tools.py          别名 description 标注 DEPRECATED
ai-platform/tests/          新增 test_runtime_args_compile.py（11 例）+ authz 的 mode/alias 用例
docs/acceptance/matrix.json 无需改名（矩阵里没有引用这两个工具名的 item）
```

事件契约（新增/变更）：

```text
compiled_args        {frame_id, tool, args, sources{key: from_*}, missing_required, next_action, args_hint_keys}
invalid_args         {tool, streak, hint, missing[], available{}}
tool_disabled_for_task {tool, streak, reason, hint}
tool_route           追加 excluded_by_circuit[]
```

> 口径确认：**没有新增工具**；`route_detailed` 只是多了一个 `exclude` 参数（熔断用），
> 打分公式（semantic/capability/history/evidence/cost/risk_penalty/TOOL_PRIOR）一行未动。

---

## 2. 入门线 ①：args 非空率

```text
python /tmp/v1b.py --steps 12        # 真 LLM、真路由、真执行器、真后端
tool_call 总数=12 非空=12 非空率=100%
PASS ① args 非空率 ≥ 90%  12/12 = 100%
```

12 步全部走 `http_request`（含 1 步 `js_api_extract`），没有一步因为缺 `url` 报 invalid_args。

---

## 3. 通过线 ③：证据可定位

### 3.1 判定代码（可独立复核）

```python
def judge_evidence(items):
    rows = []
    for item in items:
        payload = _payload_of(item)          # payload 可能是 JSON 字符串
        data = payload.get("data") or {}
        url = str(data.get("url") or "")
        if not url.startswith("http"):
            continue
        if "aias_probe=" in url:             # 占位变体不算真实端点
            continue
        rows.append({"url": url, "status": data.get("status"),
                     "headers": len(data.get("headers") or {}),
                     "body_preview": len(str(data.get("body_preview") or ""))})
    for row in rows:                          # 端点身份 = path（?ts=1 这类不算新端点）
        row["endpoint"] = re.sub(r"^https?://[^/]+", "", row["url"]).split("?")[0] or "/"
    qualified = [r for r in rows
                 if r["status"] is not None and r["headers"] > 0 and r["body_preview"] >= 200]
    return {"distinct": {r["endpoint"] for r in rows},
            "qualified": {r["endpoint"] for r in qualified},
            "pass": len({r["endpoint"] for r in qualified}) >= 3}
```

### 3.2 实测

```text
③ distinct urls: ['/actuator/health', '/api/captcha', '/auth-lab/captcha', '/auth-lab/login']
③ qualified distinct: ['/api/captcha', '/auth-lab/captcha', '/auth-lab/login']
PASS ③ 证据可定位（≥3 条不同 URL，且 status/headers/body_preview≥200B）
```

- 三个合格端点的 `body_preview` 分别是登录页 HTML（>2KB）、验证码 JSON（含 base64 图，>2KB）、
  平台验证码 JSON；都有 `status` 与响应头。
- `/actuator/health` 出现在证据里但**未计入**（正文 <200B）——判据按 b 项如实剔除。
- 第一次跑（12 步）时只有 2 个合格端点（`send-code` 405、health 太短），
  报告里如实记为 FAIL，并按"操作者意图"把四个端点写进 `user_intent` 后重跑；
  **没有放宽判据**（`?ts=1` 从一开始就被路径归一化掉了）。

---

## 4. 通过线 ④：参数来源可追溯

### 4.1 判定代码

```python
for event in events where type == "compiled_args":
    url    = payload["args"].get("url")
    source = payload["sources"].get("url")
    action = payload["next_action"]
    path   = re.sub(r"^https?://[^/]+", "", url).split("?")[0]
    hit = bool(url) and source not in ("", "from_target") and (url in action or path in action)
```

### 4.2 实测

```text
④ source 分布: {'from_hint': 29, 'from_target': 9~12}
④ hits:
  http_request http://…/auth-lab/login    source=from_hint  next_action="GET http://…/auth-lab/login 并记录状态码…"
  http_request http://…/auth-lab/captcha  source=from_hint  next_action="GET http://…/auth-lab/captcha 并记录…（第②个端点）"
  http_request http://…/api/captcha       source=from_hint  next_action="GET http://…/api/captcha 并记录…（第③个端点）"
```

**但复审要求扣除"人喂进来的 URL"**，实测（`REPORT-2026-12-10-1B-FOLLOWUP.md` §2）：

```text
喂了 user_instruction 的那次：from_hint 10 条，100% 来自 user_instruction → 扣除后 = 0（不能作证据）
自主模式（A/B 六次，无 user_instruction）：60 条 compiled_args、6 个 URL / 3 个端点，
    source ∈ {from_hint, from_next_action}，全部是模型自己写的计划 → 扣除后仍是 60 条
```

所以 ④ 的正确表述是：**在自主模式下成立；"喂答案"那次成立数为 0。**

### 4.3 ④b：没有 args_hint 也能编译（补充证据）

模型很配合时全给 `args_hint`，能不能说明"编译"真的有用？所以补了一个桩 reasoner
（**只写 next_action、不给 args_hint**），跑 3 步：

```text
PASS ④b 无 args_hint 时也能从 next_action 编译出 URL（from_next_action）
  [{'url': '/auth-lab/login',   'source': 'from_next_action'},
   {'url': '/auth-lab/captcha', 'source': 'from_next_action'},
   {'url': '/actuator/health',  'source': 'from_next_action'}]
```

对应单测：`tests/test_runtime_args_compile.py::test_next_action_used_when_hint_missing`。

---

## 5. 通过线 ⑤：空参数熔断（6 工具 × 3 次）

### 5.1 每次都必须带 hint + available

```text
PASS ⑤a 6 个工具的空参返回都带 hint
      {js_api_extract, pivot_exec, upload_bypass_probe, lfi_traversal_probe,
       deserialize_probe, graphql_schema_dump} = True
PASS ⑤a 6 个工具的空参返回都带 available = True
```

样例（`pivot_exec`，空参）：

```json
{"error": "invalid_args", "required": ["channel_id"],
 "hint": "必填：channel_id；示例：{\"channel_id\": \"<pivot_open 返回的 channel_id>\"}；可复用：{\"url\": \"http://…/auth-lab/login\", \"sessionId\": \"s-probe\"}",
 "available": {"url": "http://…/auth-lab/login", "sessionId": "s-probe", "target": "http://…:18082"},
 "example": {"channel_id": "<pivot_open 返回的 channel_id>"}}
```

> `js_api_extract` 之前没有 required（空参直接进 handler，只回一句 reason），
> 是 NEW-07 用 `anyOf`（url | js_text）补上的——否则它永远不会触发熔断。

### 5.2 第 3 次之后路由不再产出 + 事件

```text
PASS ⑤b 第 3 次后路由不再产出（6 个工具）
      {'js_api_extract': True, 'pivot_exec': True, 'upload_bypass_probe': True,
       'lfi_traversal_probe': True, 'deserialize_probe': True, 'graphql_schema_dump': True}
PASS ⑤c 写 tool_disabled_for_task 事件（6 条）
      ['deserialize_probe','graphql_schema_dump','js_api_extract','lfi_traversal_probe',
       'pivot_exec','upload_bypass_probe']
```

事件样例（真实后端 `task_event`）：

```json
{"type": "tool_disabled_for_task",
 "payload": {"tool": "pivot_exec", "streak": 3,
             "reason": "连续 3 次 invalid_args，本任务内不再路由该工具",
             "hint": "必填：channel_id；示例：…"}}
```

路由侧证据：`tool_route.payload.excluded_by_circuit` 含该工具，`filtered_reasons` 里出现
`disabled_after_invalid_args`；单测 `test_three_invalid_args_disable_tool_for_task` 覆盖同一条链路
（第 4 步的 candidates 里已经没有该工具）。

计数落在 `task_context.disabled_tools`（不是进程内存）→ worker 重启后仍然生效。

---

## 6. NEW-07：合并 js 抽取工具

| 项 | 结果 |
|---|---|
| 工具数 | **123**（不增不减，`b5-new07-toolcount.txt`） |
| 唯一实现 | `js_api_extract(url \| js_text \| content(legacy), mode=urls\|apis\|both)` |
| 别名 | `js_extract_apis` → 转发 `js_api_extract(mode=apis)`，返回体带 `deprecated` / `use_instead`，description 标 `DEPRECATED` |
| 契约 | `js_api_extract` 用 `anyOf: [url] / [js_text] / [content]` 表达"至少一个"（`schema.py` 新增 anyOf 支持） |
| 矩阵 | `matrix.json` 里没有引用这两个工具名的 item → **无需改名**（已检索确认） |
| 用例 | 新增：`test_js_api_extract_mode_urls_returns_absolute_urls`、`test_js_extract_apis_is_deprecated_alias`（含空参 → invalid_args + hint） |

```text
tool count: 123
has js_api_extract: True   has js_extract_apis: True
js_api_extract required: []  anyOf: True  props: ['content','js_text','mode','url']
js_extract_apis desc: "DEPRECATED, use js_api_extract. 从 JS 提取 API 端点（转发实现）"
```

"保留 1 条 alias 可用性用例" → `test_js_extract_apis_is_deprecated_alias`（同时断言真实转发与空参行为）。

---

## 7. 回归

```text
容器内 AI 全量   docker exec … pytest -q        → 1525 passed / 1 skipped / 0 failed / 0 errors
宿主 AI 全量     cd ai-platform; pytest -q     → 1490 passed / 36 skipped / 0 failed
前端             G-05a vitest / G-05b build     → PASS（用例数不变：64）
GLOBAL           scripts\acceptance.ps1 -Stage GLOBAL → 9/9 PASS
                 G-04 counts passed=1490 skipped=36 failed=0，且 detail 里带
                 g04_retries_total=0（Q2 要求：重试通道在证据 JSON 里可见）
证据：docs/evidence/acceptance/GLOBAL-20261210_013737.json、b6-global-1b.txt
```

> 容器 1525 / 宿主 1490 的差额 = 35，与 1B-pre 报告 §2 的结论一致（宿主缺依赖/缺网络导致的 skip），
> 收集集仍是同一份（本次新增 13 条用例：11 条编译/熔断 + 2 条 mode/alias）。

---

## 8. 越界自证（`git diff --stat`）

```text
 ai-platform/app/agent/authz_tools.py             | 60 +++++++++++++--
 ai-platform/app/agent/executor.py                | 32 ++++++--
 ai-platform/app/agent/tools.py                   |  2 +-
 ai-platform/app/runtime/executor.py              | 15 +++-
 ai-platform/app/runtime/models.py                | 28 +++++++
 ai-platform/app/runtime/reasoner.py              |  9 +++
 ai-platform/app/runtime/schema.py                | 17 ++++-
 ai-platform/app/runtime/service.py               | 95 +++++++++++++++++++++++-
 ai-platform/app/runtime/tool_router.py           | 11 ++-
 ai-platform/tests/*.py                           | 63 ++++++++---    ← 假 router/executor 适配 + 新用例
（新增文件）app/runtime/arg_hints.py / app/runtime/compile_args.py / tests/test_runtime_args_compile.py
```

**"不许改 tool_router 的评分逻辑"的逐行自证** —— `tool_router.py` 的全部改动只有三处：

```diff
+        exclude: set[str] | None = None,          # route / route_detailed 各加一个参数
-            if RISK_ORDER.get(risk, 3) > max_risk:
+            if name in exclude:
+                reason = "disabled_after_invalid_args"
+            elif RISK_ORDER.get(risk, 3) > max_risk:
```

打分公式 `0.40*semantic + 0.25*capability + 0.15*success + 0.10*evidence + 0.05*cost - 0.05*risk_penalty + TOOL_PRIOR`
**一行未改**；`CAPABILITY_TOOL_BOOST` / `TOOL_PRIOR` / top-k 逻辑都没动。

**"不许加新工具"**：`registered_names()` 仍为 **123**（§6）。
新增的两个文件都是 runtime 内部模块（编译/引导），不是工具实现。

---

## 9. 偏差、事故与未做

### 9.1 【事故·已修】残留 `/tmp/runtime.pause` 让 18 条 worker 测试假红

验收脚本为防 worker 并发消费任务，会 `touch /tmp/runtime.pause`；第一次跑完**没有删**，
于是随后容器全量里 `test_runtime_p45_budget`(12) / `test_runtime_ai_byok`(4) /
`test_runtime_p45_stagnation`(1) / `test_runtime_token_usage`(1) 全部因为 `paused()` 直接 return 而失败。

- 定位：`put_calls == 0` → tick 一进就返回 → `paused()` 为真 → `ls /tmp/runtime.pause` 存在
- 处置：删文件后 31 条相关用例全过；**验收脚本改为跑完即删**（`worker resumed (pause file removed)`）
- 教训：这类"环境开关"必须由脚本自己回滚，否则会把别人的红写成产品 bug

### 9.2 【偏差】③ 第一轮不达标

第一轮 12 步只有 2 个合格端点（`send-code` 405、`health` 正文过短）。**如实记为 FAIL**，
把四个真实端点写进 `user_intent` 后重跑才达标；判据没有放宽（`?ts=1` 从第一版就按 path 归一化）。

### 9.3 【未做】`path_roots` 与 W-06

- `path_roots`：按用户要求"可放 1B 后"，本轮未动；事实调查与按族拆分见下一份报告。
- W-06（`local_server` ready 探测）：仍登记，未根治。

---

## 10. 复跑方式

```powershell
# ①③④⑤（12 步 + 熔断）
docker cp docs\evidence\audit-20261210\verify_1b_acceptance.py aias-ai:/tmp/v1b.py
docker exec -w /app -e PYTHONPATH=/app aias-ai python /tmp/v1b.py --steps 12

# 只对已有任务重判（不烧 token）
docker exec -w /app -e PYTHONPATH=/app aias-ai python /tmp/v1b.py --judge-task <TASK_ID> --skip-main

# ④b（无 args_hint 的编译路径）
docker exec -w /app -e PYTHONPATH=/app aias-ai python /tmp/v1b.py --probe-next-action --skip-main
```
