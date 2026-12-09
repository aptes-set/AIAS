# 批 2A 交付报告 · 2026-12-10

> 任务书：`docs/PROMPT-SESSION-3-2026-12-10-BATCH-2A.md`
> 上游基线：AIAS `a085db7`（v8-clean）／AIAS-docker `c837d1a`（main）
> 本会话提交：`2b2f11c`（T1）、`413e475`（T1 补丁）、`00d3d90`（T3+T4）、`1b26054`（报告/矩阵/限制/证据）
> 验收脚本：`scripts/e2e/verify_batch2a.py`（宿主执行，真栈：backend + AI + helper + auth-lab + L2 靶场）

## 结论

| 项 | 结论 | 一句话 |
|---|---|---|
| T1 熔断三修 | **PASS 8/8** | 三振后建 channel，`circuit_rearm` 自动解禁，第 5 步 pivot_exec 真打通 L2 代理拿到 flag |
| T2 args_hint 取舍 | **保留（证据见 §3）** | 真 LLM 8 步里 8 步都给了 args_hint（1.0），`source=from_hint` 11/13 键；任务书里"从不出现"的前提不成立 |
| T3 多步登录 | **PASS 15/15** | 第 1 步提交后自动 `step_advanced` 到第 2 步并带出 5 个新字段；错码回显；全对后 `login_finished resumed=true` |
| T4 多会话架构 | **PASS 10/10** | alice/bob 各自 context + 独立 storage_state；删除只影响自己；第 5 个 label 与重复 label 均被拒；helper 重启后各自恢复 |
| 门禁 | **GLOBAL 9/9** | `docs/evidence/acceptance/GLOBAL-<ts>.json`；主库 task=0 |

**没有做到的**：越权判定器、UI 会话列表、三个新靶场 —— 按任务书 §1 属批 2B，本会话未动。

---

## 1. T1 · 熔断三修

### 1.1 修之前是什么现象（可复现）

```powershell
# 现场脚本（容器内真 runtime + 真 executor + 真 pivot 工具）
python scripts/e2e/verify_batch2a.py --only T1
# → docs/evidence/batch2a/batch2a-t1-20261210_023955.json  PASS=5 FAIL=3
```

```text
[FAIL] T1 ① 建 channel 后 circuit_rearm 事件（reason=new_channel） -> []
[FAIL] T1 ① re-arm 后 streak 清空、disabled_tools 为空 -> {'disabled': ['pivot_exec'], 'streak': {'pivot_exec': 3}}
[FAIL] T1 ① 第 5 步 pivot_exec 重新可用（路由里出现 + 真打通内网） -> {'routed': None, ...}
   … 第 5 步实际抛：ValueError: tool 'pivot_exec' is not in the routed top-k set
```

根因不止一个，两个都写在报告里：

```text
① 逻辑层：1B 的熔断只有"进"没有"出" —— 禁用写进 task_context 后永不解除，
   pivot_open 明明已经建好 channel，pivot_exec 仍然被永久过滤。
② 数据层（第一次修完才暴露）：pivot_open 返回 ok=true、summary 里 JSON 带 channel_id，
   但 observation.data 里没有 —— app/agent/observation.py 的 _data() 只保留
   status/url/headers/body_preview/links/forms/title。
   于是 (a) re-arm 取不到 new_id，(b) compile_args 的 from_observation 也永远抽不到会话 id。
```

### 1.2 改了什么

| 位置 | 改动 |
|---|---|
| `app/runtime/service.py` | `REARM_ON_SUCCESS`（pivot_open→new_channel：pivot_exec/pivot_close；session_create→new_session：session_create/session_switch/http_request/credential_use）；`_maybe_rearm()` 在工具成功后取新 id，**只在 id 是新的**时清 streak + 解禁 + 写 `circuit_rearm`；`_track_invalid_args` 同时写 `disabled_tools_detail`（reason/streak_at_disable/rearm_hint） |
| `app/runtime/models.py` | `TaskContext.disabled_tools: list[dict]`（T1 唯一碰的"红线文件"，见 §6） |
| `app/runtime/reasoner.py` | payload 增加 `disabled_tools` 段（有才出现），SYSTEM_PROMPT 增加一段"被禁不是不存在，先补前置" |
| `app/agent/observation.py` | `_data()` 透传有界句柄（channel_id/channelId/session_id/sessionId/current/label/role_tag/authToken 计数…） |

### 1.3 修之后（同一条命令）

```powershell
python scripts/e2e/verify_batch2a.py --only T1
# → docs/evidence/batch2a/batch2a-t1-20261210_024037.json  PASS=8 FAIL=0
```

```text
[PASS] T1 ① 前 3 步 pivot_exec 空参 → invalid_args（真 executor 判定）
[PASS] T1 ① 3 次后熔断：disabled_tools=[pivot_exec] + tool_disabled_for_task
[PASS] T1 ② 第 4 步 decision context 里能看到 disabled_tools（含 reason/streak/rearm_hint）
[PASS] T1 ① 建 channel 后 circuit_rearm 事件（reason=new_channel）
        -> {'tool': 'pivot_exec', 'new_id': 'ch-6c0a52f22aa24020', 'reason': 'new_channel',
            'trigger': 'pivot_open', 'was_disabled': True, 'streak_cleared': 3}
[PASS] T1 ① re-arm 后 streak 清空、disabled_tools 为空 -> {'disabled': [], 'streak': {}}
[PASS] T1 ① 第 5 步 pivot_exec 重新可用（路由里出现 + 真打通内网）
        -> {'routed': ['pivot_open','pivot_close','pivot_exec',...], 'filtered': [], 'ok': True,
            'summary': '{"ok":true,"service":"lab-l2-app","flag":"flag{pivot_ef75556086dd55a8}",...}'}
[PASS] T1 ③ 新任务没有继承熔断状态（task_context 里没有 disabled_tools）
```

### 1.4 decision context dump（要求 ② 的原始证据）

第 4 步（pivot_open 之前）runtime 交给模型的上下文里 `disabled_tools` 原样：

```json
"disabled_tools": [
  {
    "tool": "pivot_exec",
    "reason": "连续 3 次 invalid_args，本任务内不再路由该工具",
    "streak_at_disable": 3,
    "rearm_hint": "pivot_open 成功拿到 channel_id 后自动恢复；先把 channel 建起来"
  }
]
```

同一份内容也进了 reasoner 的 payload（`build_prompt_payload(...)["disabled_tools"]`），
`tests/test_runtime_circuit_rearm.py::test_disabled_tools_visible_in_reasoning_context` 双向断言。

### 1.5 保留原事件（要求 ③）

`tool_disabled_for_task`（含 streak/hint）与 `tool_route.excluded_by_circuit`/`filtered_reasons:
disabled_after_invalid_args` 一字未改，`tests/test_runtime_circuit_rearm.py::test_existing_circuit_events_unchanged`
回归这两条。**新增**的只有 `circuit_rearm` 一种事件。

### 1.6 任务级隔离（要求 ③）

新任务 `task_context` 里没有 `disabled_tools` 键（SQL 直接查 `JSON_EXTRACT(context,'$.disabled_tools') IS NOT NULL`
命中 0 行），与 1B 的结论一致：熔断是 per-task，不是进程/全局。

### 1.7 同一 id 不重复解禁（防"洗白"）

`_maybe_rearm` 只在 id **第一次出现**时动手：
`tests/test_runtime_circuit_rearm.py::test_same_channel_twice_does_not_rearm_again`
（再熔断一次 + 同一 channel 再 pivot_open → 不解禁，pivot_exec 仍在 disabled 里）。
不然每次 pivot_open 成功都会清 streak，三振就形同虚设。

---

## 2. T2 · args_hint 取舍（先查证，再决策）

### 2.1 ① prompt 里有没有要求输出 args_hint？—— 有，两处原文

`ai-platform/app/runtime/reasoner.py`（SYSTEM_PROMPT）：

```text
  "next_action": "one concrete next action",
  "args_hint": {"url": "http://host/path", "method": "GET", "body": "..."},
```

```text
- args_hint carries the tool arguments for this next_action (url/method/body/headers...).
  Only include keys you are sure about; omit anything uncertain.
```

### 2.2 ② 模型到底给不给？—— 给，而且几乎每步都给

命令（容器内真 LLM `deepseek-chat`，8 步，**先 `touch /tmp/runtime.pause` 停掉后台 worker**，
否则 worker 会同时推进同一任务、把它的自主帧混进样本）：

```powershell
python scripts/e2e/verify_batch2a.py --only T2
# → docs/evidence/batch2a/batch2a-t2-20261210_024234.json（干净样本）
# → docs/evidence/batch2a/batch2a-t2-20261210_024158.json（未停 worker，样本被污染）
```

| 样本 | decision_frame | 含 args_hint | 出现率 | compiled_args 来源分布 | hint_only 步数 | hint_diff 步数 |
|---|---|---|---|---|---|---|
| 停 worker（干净） | 8 | 8 | **1.000** | from_hint 11 / from_target 2 | 1 | 0 |
| 未停 worker（污染） | 13 | 8 | 0.615 | from_hint 15 / from_next_action 2 / from_target 2 | 2 | 0 |

hint 的键数分布（干净样本）：`{"3": 5, "2": 3}` —— 模型稳定给出 2~4 个键（url/method/body/headers）。

**任务书里"args_hint 事实：from_decision_frame = 0"的口径需要更正**：那个 0 来自
`docs/REPORT-2026-12-10-1B-FOLLOWUP.md` 第 2.1 节，是对**"喂了 user_instruction 的那一次"**
做来源分类的结论（10 条 hint 全部来自 user_instruction 复述，扣除后为 0）；
同一份报告第 2.2 节的自主模式数据是 `from_hint 13~28 条/次`。两个数不矛盾，但都不是
"模型从不输出 args_hint"。

### 2.3 ③ 有没有"hint 胜出"的场景？—— 有 1 个（干净样本）/ 2 个（污染样本）

判据：`source[key]=from_hint` 且该键在 `next_action` 里**抽不出来**（hint_only），
或能抽出来但**值不同**（hint_diff）。

```text
step 5  http_request   hint_keys=['body','method','url']   hint_only=['body']
  next_action: "POST http://host.docker.internal:18082/auth-lab/login with JSON body
                {\"username\":\"admin\",\"password\":\"admin\",\"captcha\":\"\"} to test ..."
  args:        {"url": ".../auth-lab/login", "method": "POST", "timeout": 10,
                "body": "{\"username\":\"admin\",\"password\":\"admin\",\"captcha\":\"\"}"}
  sources:     {"url":"from_hint","body":"from_hint","method":"from_hint","timeout":"from_target"}
```

为什么不抽 body：`compile_args.BODY_RE` 要求 `body=` / `body:`，模型写的是
`with JSON body {...}`（自然语言里没有等号）—— 这一步的请求体**只有 hint 里有**，
只靠 next_action 编译会发出一个空的 POST。`hint_diff=0`：没有"hint 与 next_action 抽取值冲突"
的样本（模型两边写的是同一份参数）。

### 2.4 决策：**保留**

依据（三条都要成立才能删，实际只成立 0 条）：

```text
① "出现率 ≈ 0" 不成立：8/8（1.0）；
② "无 hint 胜出案例" 不成立：step 5 的 body 只有 hint 能给；
③ 反向成本明确：删掉会让 from_hint 的 11/13 个键退回 from_next_action/from_target，
   而 from_next_action 对"with JSON body {...}"这种写法抽不出 body（上面那条就是反例）。
```

**本会话不改 args_hint 相关代码**（models/compile_args/arg_hints/executor 一行未动）。
同时把"任务书里那个 0"的来源写清楚，避免下一会话再按错误前提删功能。

### 2.5 一个必须记录的副作用（自己发现的问题，不悄悄改）

第一次跑 T2 时**没有**停后台 `RuntimeWorker`（`RUNTIME_WORKER_ENABLED=1`），
结果 8 步的样本里混进了 worker 的 5 个自主帧（13 帧）。第二次起在
`verify_batch2a.py` 里 `touch /tmp/runtime.pause` → 跑完 `rm -f`。
报告里两个数都写了，主结论用干净样本。

---

## 3. T3 · 多步登录

### 3.1 需求 → 实现映射

| 任务书要求 | 实现 |
|---|---|
| ① answer 提交后同一会话自动 refresh | `runtime.py::_refresh_after_submit()`（`reload=false`，只重读 DOM） |
| ② fields 变化 → `step_advanced{from_step,to_step,new_fields}` | 同文件，URL 或字段集合变化即写事件（payload 带 previous/current keys、url_from/url_to） |
| ③ 进入新步骤判定 = URL 变化 或 字段集合变化 | `_step_advance_check()`（纯函数，11 条单测） |
| ④ 刷新后仍无新字段 → 保持原状 | 不 advanced 时只返回原 payload，前端不重建表单 |
| 前端据此重建（不清空已填值） | `AuthPanel.applyHandoff(info,{keepValues:true})` + `seedValues(list,!sameSession && !keepValues)` |

### 3.2 修之前是什么现象（可复现，按发现顺序）

```powershell
python scripts/e2e/verify_batch2a.py --only T3
# → docs/evidence/batch2a/batch2a-t3-20261210_025122.json  PASS=5 FAIL=6
#   （step_advanced 事件 0 条，fields 仍是 username/password）
```

逐条（每一条都先复现、再修、再同一条命令复跑）：

| # | 现象 | 根因 | 修法 |
|---|---|---|---|
| 1 | 第一步提交被 422 `captcha_required` 挡住 | `PROBE_JS` 的 `captcha.kind` 把 hidden 的第二步验证码 img 算成"当前有验证码" | kind 只按**可见**元素判；`captcha_required` 只在输入框可见时拦 |
| 2 | 第一步过了但 `step_advanced` 不出 | `/captcha/refresh` 无条件 `page.goto(url)`，把前端异步切出来的第二步**打回第一步** | refresh 增加 `reload` 参数；提交后的探测传 `false` |
| 3 | 验证码填不进 | `_answer` 只在"其它字段一个都没填上"时才填 value | value 独立填，并回读数校验（`typed_matches`） |
| 4 | 点提交 15s 超时（`Page.click: Timeout`） | `data-aias-submit="1"` 残留在 DOM 上 → 选择器命中 2 个元素 | 每次寻找前先清旧标记；click 失败退回 Enter |
| 5 | 报"图形验证码错误"但图上码是对的 | `email_code` 里也有 `code`，`#email_code` 被当成图形码输入框（值填错地方） | 强关键词优先 + 排除已填字段的选择器；`PROBE_JS.input_selector` 同步修 |
| 6 | 全对也不认"登录成功" | `body_text_head` 只取前 300 字，成功文案在页面**底部** | `_answer` 增加 `body_text_tail`，runtime 用 head+tail 判 |
| 7 | 服务端校验的图与取到的图不是同一张 | 靶场 `/auth-lab/captcha` 的 **JSON 分支不下发 Cookie**（只有 PNG 分支下发），而页面提交时服务端按 Cookie 校验 | `AuthLabController` 两条分支都下发同语义 Cookie；helper 的 api-json 分支回传 `captcha_id` |

### 3.3 修之后（同一条命令）

```powershell
python scripts/e2e/verify_batch2a.py --only T3
# → docs/evidence/batch2a/batch2a-t3-20261210_030928.json  PASS=15 FAIL=0
```

关键输出（真栈，全流程日志见证据 JSON 的 `results`）：

```text
[PASS] ① 第 1 步提交后自动进入第 2 步（step_advanced 事件 + 新字段）
        -> {'step': 2, 'new_fields': ['captchacode','email_code','invite','nickname','question'],
            'events': [{'source':'answer_submit','from_step':None,'to_step':2,
                        'url_changed':False,'fields_changed':True,...}]}
[PASS] ① 第 2 步字段自动出现（email_code / 图形码 / question）
[PASS] ② 第 2 步验证码图自动加载（api-json / img-fetch，真 PNG）
        -> {'source': 'api-json', 'bytes': 2662, 'sha256': 'd1084eb378fd1ddd'}
[PASS] ③ 错码提交 → 站点原文回显，且任务仍在等人工（面板不卸载）
        -> {'outcome': 'still_login', 'site': '图形验证码错误或已失效，请刷新后重试',
            'state': 'waiting_captcha'}
[PASS] ④ 全部正确 → 站点确认登录成功
        -> {'outcome': 'login_succeeded', 'site': '登录成功，token：d226417c-...'}
[PASS] ④ login_finished 事件 resumed=true，任务回 running
        -> {'resumed': True, 'stored': True, 'cookie_count': 1, 'state': 'running'}
[PASS] ⑤ 第二步不是人工刷新出来的：step_advanced.source=answer_submit
```

### 3.4 auth-lab 第 2 步验证码是 api-json 形态（任务书提醒过）

`_grab` 的 api-json 分支现在是唯一"图 + id 同源"的路径：
返回 `source=api-json`、`image=data:image/png;base64,...`、`captcha_id=<同一次响应的 id>`。
`verify_batch2a.py` 用 `captcha_id` 去 Redis 取原文（`GET captcha:<id>`），
并在提交前校验 `cookie==captcha_id`（`_grab_with_consistent_id`）。
**没有**假设它是 `<img>`；`img-fetch` / `data-url` 两个分支的单测仍在
`tests/test_auth_browser_helper.py` 里通过。

### 3.5 前端

`AuthPanel.vue`：handoff 模式渲染"**分析器给出的字段**"表单（`__analyzed` 才渲染，
纯 roles 兜底的账号密码框仍然不渲染 —— 1B 的决定没有被推翻）；提交时把每个字段
连同选择器发过去；`step_advanced` 复用 `applyHandoff(...,{keepValues:true})`，
已填值不清空；`outcome=login_succeeded` 时自动 `finish` 落库并回 running。
`frontend/tests/auth-panel.test.js` 新增 3 条（字段渲染/进入第二步/错码保留）。

---

## 4. T4 · 多会话架构

### 4.1 改动清单（按任务书 §5 的既定设计，没有再讨论）

| 层 | 改动 |
|---|---|
| helper | `_screen_contexts: dict[label, {context,page,state}]`；`storage_state` → `/tmp/aias_screen_state_<label>.json`（旧的单文件自动迁给 primary）；`/screen/show`、`/screen/cookies`、**新增** `/screen/close` 接受 `label`；`label` 规则 `^[a-z0-9][a-z0-9-]{0,15}$`；上限 4；`create=true` 时重复 label 拒绝 |
| AI | `/login-handoff/screen|finish|screen/cookies` 透传 label，`sessionId=screen-login-<label>`；新增 `/login-handoff/screen/close`；`http_request` 自动恢复依次试 `screen-login-primary` → `screen-login`（旧任务不断） |
| Java | `LoginHandoffController` 三个端点透传 `label` + 新增 `/screen/close` |
| 前端 | `finish` / `screen` 带 label（label 列表 UI 留批 2B） |

### 4.2 修之前是什么现象

```text
helper 只有一套全局 _screen_context + 一个 /tmp/aias_screen_state.json：
第二个账号打开画面就会顶掉第一个的 context（cookie 互相覆盖），
storage_state 也只有一个文件，重启后只能恢复"最后一个登录的人"。
verify_batch2a.py --only T4 在改之前根本没有 label 参数可传（`_normalize_label` 不存在）。
```

### 4.3 修之后

```powershell
python scripts/e2e/verify_batch2a.py --only T4
# → docs/evidence/batch2a/batch2a-t4-20261210_030307.json  PASS=10 FAIL=0
```

```text
[PASS] ① 建 label=alice → sessionId=screen-login-alice
[PASS] ② 建 label=bob   → sessionId=screen-login-bob
[PASS] ② 两个 label 的 cookie 都非空且互不覆盖（值不同）
        -> {'alice': {'LAB_CAPTCHA_ID': '338f1248-...'}, 'bob': {'LAB_CAPTCHA_ID': '7d43aa26-...'}}
[PASS] ② 两个 storage_state 文件都存在且内容不同
        -> alice sha 93acf4c0a08647d3… / bob sha 6b4718c7f80040b2…
[PASS] ③ 删除 alice：context 关闭 + storage_state 文件消失（bob 不受影响，cookie 仍可取）
[PASS] ④ 第 5 个 label 被拒（too_many_labels + 提示先删哪个）
        -> "…上限 4 个，当前 ['bob','carol','dave','primary']；先删除一个…"
[PASS] ⑤ 重复 label=alice（create=true）被拒（label_exists）
[PASS] ⑥ 容器重启后 alice 与 bob 的 cookie 各自恢复（非空且各自不同）
```

单测覆盖内存/文件层隔离（`tests/test_auth_browser_helper_labels.py`，10 条，用假浏览器）：
两 label 隔离、删除只影响自己、上限、重复 label、按 label 恢复、旧文件迁移 primary。

### 4.4 边界（写清楚，不糊过去）

```text
① /screen/close 只释放浏览器 context + 删 storage_state；DB 里的 auth_session 行
   仍按 TTL（28800s）/任务清理回收 —— 没有做"删 label 同时删 auth_session"，
   因为那会顺手删掉可能仍被 pivot 通道引用的会话（批 2B 连同越权判定一起做）。
② 前端只加了 label 透传；label 列表/切换/删除按钮属批 2B（任务书 §5 明确）。
③ 同一 label 的"重复打开页面"是复用（幂等），只有 create=true 才判重复 ——
   否则"回看登录页"就会被自己的重复检查挡死。
```

---

## 5. 门禁与回归

| 项 | 结果 | 证据 |
|---|---|---|
| GLOBAL | **9/9 PASS**（G-04 `passed=1521 skipped=36`，`g04_retries_total=0`） | `docs/evidence/acceptance/GLOBAL-20261210_031349.json` |
| BATCH2A（新增阶段，5 项） | **5/5 PASS** | `docs/evidence/acceptance/BATCH2A-20261210_031852.json` |
| ai-platform 全量 pytest | **1521 passed / 36 skipped**（基线 1491） | 新增 30 条：circuit 8 / handoff steps 12 / helper labels 10 |
| 前端 vitest | **67 passed**（基线 64；新增 3 条多步登录） | `npm test` |
| 前端 build（vue-tsc+vite） | OK | `npm run build` |
| matrix 规则（G-08） | 7/7 PASS（17 个阶段） | `python scripts/check-matrix-rules.py` |
| 主库 | task=0 / task_event=0 / task_evidence=23（与基线一致） | 每次 e2e 自己清理（`cleanup()` 删 13 张表 + auth_session） |

### 5.1 红线自证

```powershell
# T4 的改动是否碰了红线文件（任务书 §5 红线）：
git diff --stat 00d3d90^..00d3d90 -- ai-platform/app/runtime/models.py `
    ai-platform/app/runtime/compile_args.py ai-platform/app/runtime/arg_hints.py `
    ai-platform/app/runtime/tool_router.py ai-platform/app/runtime/spec.py
# → 空（T4 一行未碰）

# 整个会话（a085db7..HEAD）对同一组文件的改动：
git diff --stat a085db7..HEAD -- <同上五个文件>
# → ai-platform/app/runtime/models.py | 3 +++
```

**如实记录**：整会话对 `models.py` 有 3 行改动，来自 **T1**（`TaskContext.disabled_tools`
字段 —— 任务书 §2 ② 要求"把 disabled_tools 写进 reasoning context"，不新增字段就得塞进
`projection` 字典，语义会变成"投影段的一部分"）。T4 自身对五个红线文件 0 改动。
`compile_args.py` / `arg_hints.py` / `tool_router.py` / `spec.py` 整会话**没有改动**
（T2 的结论是"保留"，本来就不需要动）。

### 5.2 本会话末次 GLOBAL 与 BATCH2A（最终代码状态）

```text
===== GLOBAL: 全局门禁（每阶段收口必跑）（最低 L3）=====
[PASS] G-01 L0 无旧控制面残留
[PASS] G-02 L2 后端全量测试
[PASS] G-03 L3 空 volume 部署 16/16
[PASS] G-04 L2 AI 全量：只允许 known-red 失败
      -> failed=0 allowed_max=0 unexpected=0 collect_errors=0 | counts passed=1521 skipped=36
         | g04_retries_total=0
[PASS] G-05a L2 前端单元测试（vitest）
[PASS] G-05b L2 前端构建（vue-tsc + vite build）
[PASS] G-06 L2 主库无测试残留
[PASS] G-07 L2 代码自检
[PASS] G-08 L0 矩阵规则校验
结果: PASS=9 FAIL=0 TODO=0 PENDING-HUMAN=0
      -> docs/evidence/acceptance/GLOBAL-20261210_031349.json

===== BATCH2A: 批 2A（最低 L3）=====
[PASS] B2A-01 L3 多步登录
[PASS] B2A-02 L3 多会话隔离
[PASS] B2A-03 L3 负向：重复 label / 超上限 / 错码提交都必须被拒
[PASS] B2A-04 L3 熔断 re-arm
[PASS] B2A-05 L2 args_hint 取舍取证
结果: PASS=5 FAIL=0
      -> docs/evidence/acceptance/BATCH2A-20261210_031852.json
```

**最后又改了一处判定语义（如实记录）**：GLOBAL 之前把 `_step_advance_check` 的
"字段集合变化"细化为"提交后算变化、reload 刷新（重置本步）只认 URL 变化"。
原因是前端"重置本步"会让多步站点退回第一步（字段 5→2），按"集合不等"会误记成
"进入下一步"。改完重跑了 T3（`batch2a-t3-20261210_031908.json` 15/0）、整个
BATCH2A 阶段（5/5）与 GLOBAL（9/9）—— 上面贴的是**改后**的结果。
单测 `test_fields_shrinking_is_not_advance_on_reload` 同时钉住两种语义。

---

## 6. 与上一批的差异

```text
新增能力：
  · 熔断可恢复（1B 只有单向禁用）+ 模型能看到"为什么被禁/怎么恢复"
  · observation.data 开始透传句柄（channel_id/sessionId）—— 1B 的参数通道第一次
    真正能从"上一步"抽到会话 id（此前 from_observation 对 pivot/session 是死路）
  · 多步登录：第二步字段自己长出来，人工只需要"填 + 提交"
  · 多会话：同站两个账号可以同时持有登录态，互不覆盖
修掉的隐性 bug（不在任务书里，做的时候撞出来的）：
  · /captcha/refresh 的 goto 会把多步表单打回第一步
  · 提交按钮标记残留导致 click 超时
  · 验证码值只有"其它字段都没填上"时才填
  · email_code 被当成图形验证码输入框（两个地方各一份正则）
  · 成功判定只看页面顶部 300 字
  · 靶场 JSON 验证码接口不下发 Cookie（图与校验对象不同源）
没有变：
  · 越权判定器 / UI 会话列表 / 三个新靶场（批 2B）
  · args_hint（查证后保留）
  · 1B 的"自由 URL 模式不渲染猜测字段表单"决定（新表单只在分析器给出字段时出现）
```

---

## 7. 遗留与已知限制（登记到 00-LIMITS-AND-EXCLUSIONS）

```text
N-32  args_hint 保留的依据：真 LLM 8/8 步输出、from_hint 11/13 键、1 例 hint_only（body）。
      下一会话不要再按"from_decision_frame=0"删它 —— 那个数只属于"喂 user_instruction 的那次"。
N-33  T4 的 label 上限 4 是硬编码常量（AUTH_HELPER_MAX_LABELS 可覆盖）；
      删除 label 不删 DB auth_session（按 TTL 回收），越权判定器（批 2B）需要时再补。
N-34  多步登录的"第几步"由 auth_step/step_advanced 事件回读得出（不落独立表），
      容器重启后仍可续算；但同一会话若被 /probe 重新探测（新 session_id），步数从头开始。
N-35  T3 的 captcha 取值链依赖 auth-lab 的调试开关（AUTH_LAB_DEBUG=true）才能拿到邮箱码；
      生产站点走人工填码，这条只是验收便利，不是产品依赖。
N-36  /login-handoff/* 的 label 透传已到前端，但"选哪个 label 登录"的 UI 在批 2B；
      本会话前端固定用 handoff 事件里的 label（默认 primary）。
```

---

## 8. 复跑方式（下一步的人照着跑）

```powershell
# 四个 T 单独跑（真栈；T2 需要 LLM key，T3/T4 需要 helper 容器）
python scripts/e2e/verify_batch2a.py --only T1
python scripts/e2e/verify_batch2a.py --only T2
python scripts/e2e/verify_batch2a.py --only T3
python scripts/e2e/verify_batch2a.py --only T4

# 门禁（新增 BATCH2A 阶段）
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage BATCH2A
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage GLOBAL
```

`verify_batch2a.py` 自己会：登录真后端 → 建任务/engagement/auth_session →
暂停后台 worker（避免样本污染）→ 跑 → 删任务/engagement → 恢复 worker。
