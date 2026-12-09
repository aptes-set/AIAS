# 会话 3 任务书 · 批 2A（熔断三修 + args_hint 取舍 + 多步登录 + 多会话架构）

> 这是给**全新会话**的执行指令，不依赖历史对话。
> 上游基线：AIAS `a085db7`（分支 `v8-clean`）／AIAS-docker（分支 `main`）
> 前置文档：`docs/PROMPT-NEXT-SESSION-2026-12-10-P-BATCH-1-4.md`（总任务书，先读第 0、1 节的环境与约定）
> 验收依据：`docs/acceptance/P-BATCH-ACCEPTANCE.md`

---

## 0. 你接手时的状态（不要重复做）

已完成，且有验收记录：

```text
批 1A：门禁可信化（E-01/E-02/E-03）、容器与宿主测试口径统一（collected 均 1512）、
       G-04 重试留痕、证据 URL（NEW-02）、__pause__（NEW-03）、b64（NEW-04）
批 1B：参数通道（DecisionFrame.args_hint + executor 从 next_action 编译 + compiled_args 事件）、
       空参数 hint+available、三振熔断、NEW-07 js 工具合并、NEW-13 UI 反馈
path_roots：收窄到只留 /etc/os-release（/etc/passwd、/etc/hosts、/etc/group 已拒）
当前门禁：GLOBAL 9/9 PASS（G-04 passed=1491，g04_retries_total=0）
当前测试：宿主 1491 passed / 容器 1526 passed / 前端 64 passed
主库：task=0、scan_task=1、task_evidence=23、task_event=0
```

**已知限制（本会话不改，但要知道）**：

```text
DEV-01 人工提示依赖：不喂 user_instruction 时端点 2 个（合格证据 1 条），喂了才到 4 个
DEV-02 无提示时不主动爬取：browser_capture / crawl_website 在 6 次自主运行中 0 次被选中
DEV-03 探索偏置：模型集中打 /login 与 /send-code，不主动扩面（与参数通道无关）
args_hint 事实：from_decision_frame = 0，实际生效的是 next_action 编译
```

---

## 1. 本会话要做的四件事

| 编号 | 任务 | 产出 |
|---|---|---|
| **T1** | 熔断三修（re-arm / 投影 / 保留事件） | 代码 + 实测 |
| **T2** | `args_hint` 取舍（查证后决定删或留） | 结论 + 代码（若删） |
| **T3** | 多步登录（提交后自动发现第二步字段） | 代码 + auth-lab 全流程 |
| **T4** | 多会话架构（label 化 + 独立 context + 独立 storage_state） | 代码 + 隔离实测 |

**不做**：越权判定器、UI 会话列表、三个新靶场 —— 那些属批 2B，留给下一个会话。

---

## 2. T1 · 熔断三修

### 2.1 要改的三处

```text
① 条件 re-arm：新的 channel_id / sessionId 出现时，清空该工具的 invalid_args streak
   场景：pivot_exec 前 3 步无 channel 被熔断，第 6 步 pivot_open 成功后应恢复可用
   实现要点：在 pivot_open / session_create 成功时，对相关工具的 streak 归零
             并在事件里写 circuit_rearm {tool, reason: "new_channel|new_session"}

② 投影给模型：把当前 disabled_tools 写进 reasoning context
   现在模型只感知"工具不见了"，看不到原因，会误判为工具不存在
   要求：context 里加一段 disabled_tools: [{tool, reason, streak_at_disable, rearm_hint}]

③ 保留现有事件：tool_disabled_for_task / tool_route.excluded_by_circuit 不动
```

### 2.2 验收

```text
① auth-lab 任务：前 3 步让 pivot_exec 触发熔断 → 建 channel → 第 4 步 pivot_exec 必须可用
   事件里能看到 circuit_rearm
② 同一任务的 decision context 里能看到 disabled_tools（把 context dump 出来贴报告）
③ 新建任务后 disabled_tools 为空（任务级隔离不变）
④ GLOBAL 9/9
```

---

## 3. T2 · `args_hint` 取舍

### 3.1 先查证（不改代码）

```text
① DecisionFrame 的 prompt 里有没有要求输出 args_hint？（贴 prompt 原文）
② 如果有要求，为什么模型从不输出？（查若干次真实 LLM 的 frame JSON，统计 args_hint 出现率）
③ 有没有"hint 胜出"的场景？即某次编译的 source=from_hint 且 hint 给出的值
   与 next_action 抽取结果不同
```

### 3.2 再决策

```text
若 ② 的出现率 ≈ 0 且 ③ 无案例：
    → 删掉 args_hint 相关代码（models 字段、prompt 要求、executor 的 from_hint 分支）
    → compiled_args 的 source 取值收敛为 from_next_action / from_observation / from_target
    → 报告里写明"删的依据是 N 次运行 0 次命中"

若确实有场景用到：
    → 保留，并在报告里给出至少 1 个实测案例
```

**不许**在没查证的情况下直接删或直接留。这一步的产出是**结论 + 证据**，不是代码。

---

## 4. T3 · 多步登录

### 4.1 现状问题

```text
probe 只探"当前页可见字段"，第二步（验证码/短信/安全问题）不出现。
用户点了提交后，如果站点进入第二步，前端拿不到新字段。
```

### 4.2 要做的

```text
① answer 提交后，在同一会话里自动 refresh 一次（已有 /login-handoff/refresh）
② refresh 返回的 fields 与当前 session 的 fields 不同时：
   - 写事件 step_advanced {from_step, to_step, new_fields}
   - 前端据此重建表单（复用现有 applyHandoff，注意不要清空已填值）
③ 结束后端"下一步"判定：refresh 后 URL 变化 或 字段集合变化 → 视为进入新步骤
④ 若 refresh 后仍无新字段 → 保持原状，不做无意义刷新
```

### 4.3 验收（auth-lab 两步）

```text
① 第 1 步（email + password）提交 → 面板自动出现第 2 步字段（email_code / captchaCode / question）
② 第 2 步验证码图自动加载（复用已有 grab）
③ 错码提交 → 面板显示站点原文，且**面板不卸载**
④ 全部正确 → login_finished 事件 resumed=true，任务回 running
⑤ 全流程不出现"人工点刷新表单"这一步（自动完成）
```

**注意**：auth-lab 的第 2 步验证码是 `api-json` 形态，图由接口返回，不要假设是 `<img>`。

---

## 5. T4 · 多会话架构

### 5.1 设计（已定，不要再讨论）

```text
sessionId = screen-login-<label>
label 规则：^[a-z0-9][a-z0-9-]{0,15}$，默认 primary / secondary
会话上限：4（超限拒绝，提示先删除哪个）
重复 label：拒绝（覆盖会让越权判定失真）
label 可删除：释放 context + 删除对应 storage_state 文件
```

### 5.2 改动范围

| 层 | 文件 | 改动 |
|---|---|---|
| helper | `tools/auth-browser-helper.py` | `_screen_context` → `_screen_contexts: dict[label, ctx]`；`storage_state` 路径按 label 分文件；`/screen/show`、`/screen/cookies`、`/screen/close` 接受 `label` |
| AI | `app/routers/runtime.py` | `/login-handoff/screen`、`/finish` 透传 `label`；sessionId 拼成 `screen-login-<label>` |
| Java | `LoginHandoffController.java` | 三个端点透传 `label` |
| 前端 | `AuthPanel.vue`（本会话只加最小支持） | `finish` 调用带 label；UI 列表留批 2B |

**红线**：不碰 `models.py` / `compile_args.py` / `arg_hints.py` / `tool_router.py` / `spec.py`。

### 5.3 验收

```text
① 建 label=alice → 打开画面登录 → 取 cookie 非空
② 建 label=bob   → 打开画面登录 → 取 cookie 非空
   关键：alice 的 cookie 不含 bob 的站点 cookie（若同站不同账号，cookie 名字可能相同，
   必须验证"两次获取的值不同"，且 storage_state 两个文件内容不同）
③ 删除 alice → 其 context 关闭、storage_state 文件消失、bob 不受影响
④ 建第 5 个 label → 拒绝并提示
⑤ 重复 label=alice → 拒绝
⑥ 容器重启后，alice 与 bob 的 cookie 各自恢复
⑦ GLOBAL 9/9
```

---

## 6. 本会话交付

```text
① docs/REPORT-<date>-BATCH-2A.md
   含：T1 实测（re-arm 前后对比 + context dump）、T2 查证数据与决策依据、
       T3 auth-lab 全流程日志、T4 隔离实测（两 label 的 cookie 对比 + 删除验证）
② docs/acceptance/matrix.json 新增项（多步登录、多会话隔离）登记为可执行 item
③ 红自证：git diff --stat <基线>..HEAD -- models.py compile_args.py arg_hints.py tool_router.py spec.py 期望为空
④ GLOBAL 9/9，主库 task=0
⑤ 两个仓库 commit + push
```

---

## 7. 执行纪律（与总任务书一致，重申三条）

```text
① 每个结论来自命令输出，不接受"应该/大概/记得"
② 每修一处，附"修之前是什么现象"的复现命令
③ 发现自己判断错了，立即在报告里写明，不要悄悄改
④ 每完成一个 T 就 commit + 报告片段，保证上下文耗尽也能续
```

---

## 8. 起点

```text
1. 读本文件 → 读总任务书第 0/1 节（环境与约定）→ 读 00-LIMITS-AND-EXCLUSIONS.md 的 N-25..N-30
2. 确认基线：git log -3、GLOBAL 跑一次确认 9/9、主库 task=0
3. 按 T1 → T2 → T3 → T4 顺序做（T2 是查证，不阻塞 T1；T4 依赖 T3 的 refresh 逻辑）
4. 每个 T 完成后跑一次相关测试，全部完成后跑 GLOBAL
```
