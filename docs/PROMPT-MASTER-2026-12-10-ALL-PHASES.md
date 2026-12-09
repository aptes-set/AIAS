# P 系列收口 · 总控 Prompt（8 Phase 合并版）

> 这是给**一个会话**跑完全部剩余工作的总指令。
> 基线：AIAS `640e8d7`（分支 `v8-clean`）／AIAS-docker `c837d1a`（分支 `main`）
> 生成时间：2026-12-10 · 拆分为 8 份独立 prompt（`docs/prompts/PHASE-1..8.md`），内容与本文一致

---

## 0. 执行模式（先读这一节，决定怎么跑）

### 0.1 你不是在"一条直线跑到底"，而是"8 个 Phase + 8 个闸门"

```text
Phase 1  越权闭环           判定器 + UI + IDOR/占位符/限流三靶场
Phase 2  能力缺口 A         占位符解析 / 结论回注 / ROE 两路径 / 探索偏置
Phase 3  能力缺口 B         业务逻辑 / flag 探测 / 源码审计 / phar / 命令注入
Phase 4  扫描器与通道       trivy-db / MCP 三层 / pivot POST / pivot 第二层
Phase 5  改名与迁移         网络/容器/MYSQL_USER/库名 + 三表迁移
Phase 6  L5 升级            15 阶段 × 4 关
Phase 7  L6 升级            15 阶段 × 5 维（含跨环境 B1/B2）
Phase 8  自检与总结         全量重跑 + 交叉复核 + 最终报告
```

每个 Phase 结束：

```text
① 跑 GLOBAL，必须全绿（不全绿不许进下一 Phase）
② git diff --stat 自证范围（没有顺手改无关文件）
③ 更新 docs/STATE-MASTER.md（写实测数字，不写"已完成"）
④ commit + push
```

### 0.2 上下文压缩后怎么恢复（关键）

每回合开头（尤其是感觉"上下文被压缩过"时），**先读这三个文件**：

```text
docs/STATE-MASTER.md   当前在哪个 Phase、已完成什么、下一步、阻塞点
docs/DECISIONS.md      每个重要决策 + 依据 + 反例（防止压缩后推翻已定的事）
docs/RUNBOOK.md        可复用命令（起栈/验收/查事件/取 evidence）
```

**不要靠记忆，靠文件。** 如果这三个文件不存在，先创建（内容见本篇 §2）。

### 0.3 不许偷工减料的定义

```text
允许：调整项的顺序、合并验证次数（同 Phase 内）、跳过"可选"标注的项
不允许：
  ① 跳过任何"必须完成"项
  ② 放宽任何验收判据（判据只能收紧，不能放松）
  ③ 把 DEGRADED 写成 PASS
  ④ 省掉负向用例
  ⑤ 用"应该/大概/记得/上次是绿的"代替命令输出
  ⑥ 删除或跳过 matrix 条目而不写明原因
```

---

## 1. 环境与硬性约定（每个 Phase 都适用）

### 1.1 基线

```text
代码仓：   D:\projects\AIAS           分支 v8-clean    基线 640e8d7
部署仓：   D:\projects\AIAS-docker    分支 main        基线 c837d1a
前端：     https://localhost
后端：     http://127.0.0.1:18082
AI：       内部 http://127.0.0.1:8100（需 docker exec aias-ai）
noVNC：    http://localhost:6080
helper：   http://127.0.0.1:18800
工具数：   123
主库：     aias（G-06 要求 task=0，scan_task=1 是 RESTORE 演示数据，永不删）
```

### 1.2 七条硬性工作约定（踩过坑）

```text
① 含中文的 .ps1 必须 UTF-8 带 BOM：改完跑 python scripts\fix-bom.py
   否则 PS 5.1 按 GBK 解析 → "Unexpected token" → 验收脚本 0.2 秒假死
② Maven 只能 scripts\with-mvn-lock.ps1 -B ...
③ 容器内跑 python：docker exec -w /app -e PYTHONPATH=/app aias-ai python ...
④ docs\evidence\acceptance\_phaseA\.gate_running 存在时禁止动态故障注入
⑤ git commit message 含中文引号时写文件再 git commit -F
⑥ acceptance.ps1 的 -Only 传多个值必须 -File 方式调用
⑦ 任何 DELETE 必须走 scripts/db-safe-delete.ps1（预检 + 落盘 + -ExpectCount 校验）
```

### 1.3 当前状态（S3 已完成的，不要重做）

```text
批次 1A：门禁可信化（E-01/E-02/E-03）、容器与宿主测试口径统一（collected 均 1512）、
        G-04 重试留痕、证据 URL（NEW-02）、__pause__（NEW-03）、b64（NEW-04）
批次 1B：参数通道（args_hint + next_action 编译 + compiled_args 事件）、空参数 hint+available、
        三振熔断、NEW-07 js 工具合并、NEW-13 UI 反馈
批次 2A：熔断三修（circuit_rearm 实测打通 L2 代理）、args_hint 保留（真 LLM 8/8 步输出）、
        多步登录（step_advanced，15/15）、多会话（label + 独立 context + 独立 storage_state，10/10）
        + 顺手修 7 个隐性 bug（refresh 打回第一步、hidden 验证码误触发、提交按钮标记残留、
          email_code 被当图形码、成功文案被截断、靶场 JSON 验证码不下发 Cookie 等）
path_roots：收窄到只留 /etc/os-release
当前门禁：GLOBAL 9/9（passed=1521）／BATCH2A 5/5
测试：宿主 1491+ / 容器 1526+ / 前端 64
主库：task=0、scan_task=1、task_evidence=23、task_event=0
限制：N-25..N-36（见 docs/00-LIMITS-AND-EXCLUSIONS.md）
```

### 1.4 跨会话传递的已知限制（本任务内要处理或明确登记）

```text
DEV-01 人工提示依赖：不喂 user_instruction 时端点 2 个 → Phase 2 处理（探索偏置）
DEV-02 无提示不主动爬取 → Phase 2 处理
DEV-03 探索偏置：集中打入口不扩面 → Phase 2 处理
N-25  pivot 只 GET/HEAD → Phase 4 补 POST/PUT + 第二层
N-26  改名未做 → Phase 5
N-29  ROE 只覆盖两路径 → Phase 2 补
N-20  trivy 无漏洞库 → Phase 4
N-21  MCP fail-closed 过死 → Phase 4
```

---

## 2. 三个状态文件（Phase 0 先创建）

### 2.1 `docs/STATE-MASTER.md` 模板

```markdown
# 状态主线 · P 系列收口

## 当前
- Phase: <N>
- 已完成 Phase: <列表>
- 最近一次 GLOBAL: <时间> / <结果> / <evidence 路径>
- 主库 task: <数字>

## 本 Phase 进度
| 项 | 状态 | 证据 | 备注 |
|---|---|---|---|
| 1.1 越权判定器 | 待做 / 进行中 / 已完成 | <路径> | |

## 阻塞
- <问题 / 需要谁决定 / 卡在哪>

## 下一步（给压缩后的自己看的）
1. ...
```

### 2.2 `docs/DECISIONS.md` 模板

```markdown
# 决策记录

## D-001 <标题>
- 日期：
- 决策：
- 依据（含实测数据）：
- 反例（什么情况下这个决策会错）：
- 影响范围：
```

### 2.3 `docs/RUNBOOK.md` 模板

```markdown
# 可复用命令

## 起栈
docker compose -f D:\projects\AIAS-docker\docker-compose.yml up -d
docker compose -f D:\projects\AIAS-docker\docker-compose.browser.yml up -d

## 跑门禁
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Only GLOBAL
powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Only P7,P12B,P12C,P12D

## 查任务状态
docker exec aias-mysql mysql -uroot -plocal_root_123 -N -B -e "SELECT state FROM aias.task WHERE id='<id>';"

## 查事件
docker exec aias-mysql mysql -uroot -plocal_root_123 -N -B -e "SELECT type,LENGTH(payload),seq FROM aias.task_event WHERE task_id='<id>' ORDER BY seq;"

## 取 evidence
ls docs/evidence/acceptance/

## 清任务（必须走安全删除）
powershell -File scripts\db-safe-delete.ps1 -Table task -Where "1=1" -ExpectCount <N>
```

---

# Phase 1 · 越权闭环

## 1.0 前置

```text
Phase 2A 已完成：多会话（label + 独立 context + 独立 storage_state）可用
本 Phase 做：判定器 + UI + 三个靶场（IDOR / 占位符 / 限流）
```

## 1.1 越权判定器（`ai-platform/app/runtime/authz_compare.py`）

### 目标

用"两个会话 + 一个 URL"判定对象级授权是否成立。**不是新工具**，是 runtime 内部的判定函数，供 runner/判定层调用。

### 接口

```python
async def compare(url: str, *, label_a: str, label_b: str,
                  method: str = "GET", expect_fields: list[str] | None = None) -> dict:
    """返回 {verdict, evidence, detail}，verdict ∈ confirmed | refuted | inconclusive | partial"""
```

### 判定规则（必须逐条实现）

```text
输入：同一 URL，用 A 的 session 请求一次（RA），用 B 的 session 请求一次（RB），匿名请求一次（RN）

confirmed（越权成立）需同时满足：
  ① RA.status == 200 且 RB.status == 200
  ② RA 与 RB 的响应体不同（长度差 > 5% 或关键字段不同）
  ③ RA 的响应里出现 B 的标识（expect_fields 指定的字段，或 RB 独有的字符串）
  ④ 双向验证：把 A/B 互换再跑一次，结论一致
     （若单向成立、反向不成立 → partial，不是 confirmed）

refuted（不成立）：
  RA.status ∈ {401, 403, 404} 或 RA 与 RB 响应一致（都是 B 的数据或都是公开数据）

inconclusive（无法判定）：
  RA 或 RB 是 5xx / 超时 / 连接失败 / 被 WAF 拦截（429）
  **绝不允许把"请求失败"判成 refuted**

partial：
  单向成立、反向不成立；或只有长度差没有字段证据
```

### 证据结构（写进 task_finding 的 payload）

```json
{
  "verdict": "confirmed",
  "url": "...",
  "session_a": "screen-login-alice",
  "session_b": "screen-login-bob",
  "requests": [
    {"role": "A", "status": 200, "len": 1234, "url": "...", "sha256": "..."},
    {"role": "B", "status": 200, "len": 987,  "url": "...", "sha256": "..."},
    {"role": "anonymous", "status": 302, "len": 0, "url": "..."}
  ],
  "diff": {"len_delta": 247, "b_markers_in_a_response": ["bob@example.com"]},
  "bidirectional": {"a_to_b": "confirmed", "b_to_a": "confirmed"},
  "evidence_ids": ["..."]
}
```

### 验收

```text
① 安全版靶场：A 打 B → verdict=refuted，理由含 status 或"响应一致"
② 漏洞版靶场：A 打 B → verdict=confirmed，payload 含双向 + 字段证据
③ 靶场故意 500：→ verdict=inconclusive（不是 refuted）
④ 只单向成立（靶场加开关模拟）：→ verdict=partial
⑤ 3 组样本（安全/水平越权/垂直越权）判对 3/3
⑥ 误报：正常 A 打自己资源 → refuted，不许判 confirmed
```

## 1.2 UI：会话列表 + AI 触发提示

### 目标

默认 1 个登录位；AI 判定需要越权时提示；用户点"加一个对比账号"才长第二个。

### 触发条件

```text
AI 侧：decision_frame.required_capability == "authz.idor"
    或 claim 含 "越权|IDOR|水平权限|对象级授权|他人数据"
    或发现 URL 含 /users/{id} /orders/{id} ?userId= 等对象标识
→ 写事件 authz_need_detected {reason, endpoint, suggested: "add_second_session"}

前端：收到该事件 → 面板出现一条提示（不是弹窗）：
"检测到可能需要验证越权：<endpoint>。要验证'用户 A 能否访问用户 B 的数据'需要两个账号。"
[加一个对比账号] [暂不需要] [不再提示]
"不再提示"存 localStorage（key: authz_hint_dismissed）
```

### UI 结构

```text
会话列表（每个 label 一行）：
  alice  [打开真实画面] [我已完成登录] [删除]
  bob    [打开真实画面] [我已完成登录] [删除]
  [+ 新建会话]（默认填 primary / secondary）

上限 4；超限时按钮禁用并提示"先删除不用的会话"
```

### 验收

```text
① 无 authz_need_detected 时：只有 1 个登录位
② 注入该事件后：出现提示条，点"加一个对比账号"长出第二位
③ 点"不再提示"后刷新页面：提示不再出现（localStorage 生效）
④ 第二位登录完成后：两个 session 都在列表里，可分别删除
⑤ 删除一位不影响另一位（实测两次 cookie 仍可取）
```

## 1.3 IDOR 靶场（`labs/idor/`）

### 要求

```text
同一份代码，LAB_MODE=safe|vuln 切换，双端口同时起：
  18081 → safe（校验资源归属）
  18082 → vuln（不校验）
/health 返回 {"ok":true,"mode":"safe|vuln","users":["alice","bob"]}

接口：
  POST /login        {user: "alice"|"bob"} → set-cookie sid=...
  GET  /api/me                          → 当前用户信息
  GET  /api/users/{id}/orders            → safe: 只允许 id == 当前用户；vuln: 任意
  GET  /api/admin/users                  → safe: 仅 admin；vuln: 任何人（垂直越权）

数据隔离：alice 与 bob 的 sid 互不通用（不同签名密钥或不同 session 表）
```

### 验收

```text
① safe 端口：alice 的 sid 请求 /api/users/bob/orders → 403
② vuln 端口：alice 的 sid 请求 /api/users/bob/orders → 200 且含 bob 的订单号
③ 两个端口的 sid 不能混用（跨端口请求 → 401）
④ 判定器对 ①②③ 的结论分别是 refuted / confirmed / inconclusive
```

## 1.4 占位符靶场（`labs/placeholder/`）

### 要求

```text
GET /step1 → {"token": "<random>", "next": "/step2"}
GET /step2?token=<T> → 校验 T，返回 {"session": "<S>", "next": "/step3"}
POST /step3 {session: S, code: "1234"} → {"ok": true, "flag": "..."}

未带 token 或 token 错 → 403 且响应体含 "token required"
```

### 验收（供 Phase 2 使用）

```text
① 手工跑：step1 → 拿 token → step2 带 token → 拿 session → step3 提交 → 得 flag
② 不带 token 直接 step2 → 403
```

## 1.5 限流靶场（`labs/ratelimit/`）

### 要求

```text
GET /api/limited，同一 IP 60 秒内 >5 次：
  第 6 次起返回 429 + Retry-After: <秒>
  连续 10 次失败后升级为验证码（返回 {"captcha_required": true, "captcha_id": "..."}）
GET /api/captcha?captcha_id=... → PNG
POST /api/submit {captcha_id, code} → 校验
```

### 验收

```text
① 6 次连打 → 第 6 次 429
② 再打 4 次 → 出现 captcha_required
③ 提交正确验证码 → 恢复 200
④ 提交错误验证码 → 仍然 429
```

## 1.6 本 Phase 闸门

```text
① GLOBAL 9/9
② BATCH1 相关 stage 不回归
③ 主库 task=0
④ 新增 matrix 项：AUTHZ-01..05（判定器 4 种 verdict）、LAB-IDOR-01..03、LAB-PH-01..02、LAB-RL-01..03
⑤ git diff --stat 不含 models.py / compile_args.py / arg_hints.py / tool_router.py / spec.py
```

## 1.7 交付

```text
docs/REPORT-<date>-PHASE-1.md
  · 判定器 4 种 verdict 的实测样本（每组含请求/响应/判定）
  · 双向验证的实测
  · UI 交互录屏或截图（3 张：默认 1 位 / 提示出现 / 长到 2 位）
  · 三靶场 /health 输出 + 关键接口实测
docs/STATE-MASTER.md 更新
```

---

## 1.7 补：P9 reports 页空/错态 + UI 观感（N-28 残留）

### 背景

```text
N-28 已把 P9 的载/空/错三态换成真后端故障注入，但遗留两条：
  ① reports 页的空态与错态仍未覆盖（report 有真数据，清库会毁其它阶段证据）
  ② UI 观感：错态下错误横幅横跨整行；"还没任务"的空态块与错误提示同时渲染
```

### 要做的

```text
① reports 页空态：用一个没有 report 的任务进 /reports，断言显示空态文案（不是白屏、不是 500）
② reports 页错态：注入后端 500（复用 P9 已有的故障注入方式），断言显示错误态 + 重试按钮可点
③ 错态时错误横幅不跨整行（改容器宽度/换行），"还没任务"空态块与错误不同时出现
④ 三态（载/空/错）截图各一张，进 docs/evidence/
```

### 验收

```text
① 空态：无 report 的任务 → 页面显示"还没有报告"类文案，无 JS 报错
② 错态：注入 500 → 显示错误提示 + 重试按钮；点重试后恢复
③ 错态下不同时出现"还没任务"空态块（DOM 断言，不是肉眼）
④ 三条截图落在 docs/evidence/p9-reports-*.png
⑤ GLOBAL 9/9（P9 相关 stage 不回归）
```

---

# Phase 2 · 能力缺口 A

## 2.0 前置

```text
Phase 1 完成（判定器 + 三靶场可用）
本 Phase：占位符解析 / 结论回注 / ROE 两路径 / 探索偏置（DEV-03）
```

## 2.1 跨步骤占位符解析

### 目标

步骤 2 能引用步骤 1 的产出，不需要人抄。

### 语法（最小集，够用即可）

```text
{{stepN.field}}      引用第 N 步 observation.data 里的字段
{{session.cookie}}   引用当前 session 的某 cookie
{{last.url}}         上一步请求的 URL
{{last.body.x}}      上一步响应体 JSON 的字段
```

### 实现要点

```text
位置：ai-platform/app/runtime/ 下新增 placeholder.py（不碰 tool_router）
注入点：executor 编译参数时（compile_args 之后、执行之前）替换字符串里的占位符
未定义引用 → 显式报错（placeholder_undefined），不许静默替换为空串
替换记录写进 compiled_args 事件（placeholders_resolved: [...]）
```

### 验收

```text
① 用占位符靶场：step1 写死 {{...}} 引用 → step2 自动带上 token → step3 得 flag
② 未定义占位符 → 工具返回 error=placeholder_undefined + 可用键列表
③ 占位符在 JSON body 里也能替换（不只是 URL）
④ 不引入循环引用漏洞（{{last.body.x}} 引用自身字段 → 不崩）
```

## 2.2 研究结论回注任务树

### 目标

一次扫描的结论能影响后续步骤（现在结论只写报告，不回树）。

### 实现要点

```text
结论来源：judge 类工具的 verdict（confirmed/refuted） + target_model 更新
回注动作：
  ① confirmed → 在 task_tree 里生成/更新边（from 假设 to 结论），status=confirmed
  ② refuted → 把对应假设标 dead，并写 pivot 边（原因）
  ③ 新发现的 endpoint/actor → 更新 target_model，并写 target_model_updated 事件
要求：边必须带 evidence_ids（无证据不许生成边）
```

### 验收

```text
① 10 步扫描（用 IDOR 靶场）：task_tree 里 ≥1 条边由结论生成（非预置），
   且该边带 evidence_ids
② 下一步的 decision context 里引用了该边（context dump 里能看到）
③ 无证据的结论不生成边（负向：手工造一个无 evidence 的结论 → 应被拒）
```

## 2.3 ROE 两路径补齐

### 现状

```text
已覆盖：任务创建时 engagement 校验、runtime 取 scope 时 roe.active 判定
未覆盖：backend PoC replay、工具层直连（construct/logic/authz）
```

### 要做的

```text
① backend PoC replay：在 replay 前查 engagement（active + window + targets-in-scope），
   不满足 → 拒绝并写 task_event(roe_denied, layer="poe_replay")
② 工具层直连：construct/logic/authz 三族工具在发请求前查 roe，
   无 engagement → 只允许只读公网知识查询，不允许发起动作
```

### 验收

```text
① 超 scope 目标跑 PoC replay → 拒，事件含 layer=roe
② 无 engagement 的任务调 construct 工具发请求 → 拒
③ 有合法 engagement → 两条路径都放行
④ 负向：engagement 过期（window 外）→ 拒
```

## 2.4 探索偏置（DEV-03）

### 问题

```text
无提示时模型集中打 /login 与 /send-code（返回 30~110B 错误 JSON），不主动扩面；
browser_capture / crawl_website 在 6 次自主运行中 0 次被选中。
```

### 要做（策略层，不改工具）

```text
① 在 decision context 里加"覆盖度提示"：
   - 已探测的端点列表（按 path 归一化）
   - 未探测的候选（从已抓取的 HTML/JS 里提取的链接与资源）
   - 若连续 2 步都在同一 path → 提示"当前假设停滞，考虑换面"
② stagnation hint 升级：从"换工具"变成"给出具体的未探测端点列表"
③ 不强制改路由，让模型自己选（避免硬编码策略）
```

### 验收

```text
① 无提示跑 3 次：端点数量从 2 提升到 ≥3（3 次里 ≥2 次成立）
② context dump 里能看到"未探测候选"列表
③ 不出现"强制换工具"导致的死循环
```

## 2.5 本 Phase 闸门

```text
① GLOBAL 9/9
② Phase 1 的 AUTHZ/LAB 项不回归
③ 新增 matrix：PH-01..04（占位符）、TREE-01..03（结论回注）、ROE-01..04、EXP-01..03
④ 主库 task=0
```

## 2.6 交付

```text
docs/REPORT-<date>-PHASE-2.md（每项含实测命令与输出）
docs/STATE-MASTER.md 更新
```

---

## 2.5 补：BYOK「无 key → waiting_user」的 L3 真实链路（N-18）

### 背景

```text
现状：只有单测证据（L1，tests/test_runtime_ai_byok.py -k missing_*）
缺口：真实任务在"用户没配 key"时，worker 是否真的转 waiting_user 并给出可读提示，
      从未在真栈上验证过
```

### 要做的

```text
① 建一个 BYOK 任务（不带用户 key），让 worker 真跑一步
② 断言：任务转 waiting_user，且事件 llm_credentials_missing 存在
③ 断言：前端面板显示"需要配置 AI key"，不是静默卡住
④ 配上 key 后恢复（resume）→ 任务能继续
```

### 验收

```text
① 真栈：任务状态 waiting_user 且事件齐全（贴事件流）
② 前端：出现明确的 key 缺失提示（截图）
③ 配 key 后 resume → 下一步有真实 http_exchange
④ 负向：key 配错（无效 key）→ 仍转 waiting_user，不许卡在 running
```

---

# Phase 3 · 能力缺口 B

## 3.0 前置

```text
Phase 2 完成
本 Phase：业务逻辑 / flag 探测 / 源码审计 / phar / 命令注入
```

## 3.1 业务逻辑（TDG + 规则）

### 目标

能发现"价格篡改、负数量、流程跳步"这类业务缺陷。

### 实现要点

```text
① 业务模型库：services/business_model.py（不是新工具，是数据 + 判定函数）
   字段：flow（下单/退款/审批）、invariants（价格≥0、数量>0、状态机合法转移）
② 规则引擎：runtime/business_rules.py
   对每个观察到的流程，检查 invariant 违反
③ 靶场：labs/business/（e2e fixture 扩展）
   /cart/add {qty}、/cart/checkout {price}、/order/{id}/refund
   三处缺陷：qty=-1 通过、price 可篡改、refund 可重复
```

### 验收

```text
① 3 类缺陷检出 ≥2/3
② 正常流程零误报（跑 5 次正常下单，不许报缺陷）
③ 每个命中带证据（请求 + 响应 + 违反的 invariant 名）
```

## 3.2 flag 主动探测

### 目标

拿到登录态后，主动找 flag/敏感文件，而不是等它出现。

### 实现要点

```text
① 探测位置清单（按常见度排）：
   /flag、/flag.txt、/robots.txt、/sitemap.xml、./flag、/tmp/flag、
   环境变量、响应头（X-Flag）、注释（HTML/JS）
② 每探测一处写事件 flag_probe {位置, 结果}
③ 命中 → 写 finding（flag 原文 + 位置 + 请求证据）
④ 全失败 → 输出已探测清单（≥5 项）
```

### 验收

```text
① lab-l2（登录后 flag）：3 步内找到
② 找不到时（用无 flag 的靶场）：输出探测清单 ≥5 项
③ 不误报（普通文本里出现 "flag" 字样不算命中）
```

## 3.3 源码审计引擎

### 目标

对预置项目输出"文件:行 + 漏洞类型"。

### 实现要点

```text
① 靶场：labs/source/
   java/   → 一个 Spring 项目（1 处 SQL 注入、1 处反序列化）
   php/    → 1 处文件包含、1 处命令注入
   node/   → 1 处原型链污染
   每个项目带 expected.json（预期命中：文件、行、类型）
② 引擎：services/source_audit.py
   按语言选规则集（正则 + AST 简单匹配），输出 hits
③ 不追求完备，追求"命中率 ≥2/3 类 + 误报 ≤1"
```

### 验收

```text
① 3 个项目命中 ≥2/3 类
② 误报 ≤1（用正常代码文件做负样本）
③ 每个命中带 文件:行:类型
```

## 3.4 phar hunter

### 目标

生成可执行 phar 并被靶场触发。

### 实现要点

```text
① 靶场：labs/phar/（上传点 + 触发点）
   上传 /upload（接受任意扩展名）→ 触发 /run?file=xxx
② 工具：生成 phar（PHP 反序列化 payload），写进 temp，上传，触发
③ 无上传点时明确返回"未发现上传点"，不假装成功
```

### 验收

```text
① 靶场：上传成功 → 触发 → 靶场回显执行结果（写文件/回连）
② 无上传点靶场：返回"未发现上传点" + 已探测路径清单
```

## 3.5 命令注入 hunter

### 目标

回显型 + 盲型（带外）各命中 1 次。

### 实现要点

```text
① 靶场：labs/cmdi/
   /ping?host=   → 回显型（echo 拼接）
   /dns?host=    → 盲型（只触发 DNS 查询）
② 工具：构造 payload（`;id`、`|id`、`$(id)`、反引号），回显型抓输出；
   盲型用 OAST 域名带外
③ 误报控制：正常参数（host=127.0.0.1）不许报
```

### 验收

```text
① 回显型：拿到 id 输出
② 盲型：OAST 收到 DNS 查询
③ 误报 0（正常请求 5 次不报）
```

## 3.6 本 Phase 闸门

```text
① GLOBAL 9/9
② Phase 1/2 的项不回归
③ 新增 matrix：BIZ-01..03、FLAG-01..03、SRC-01..03、PHAR-01..02、CMDI-01..03
④ 主库 task=0
```

## 3.7 交付

```text
docs/REPORT-<date>-PHASE-3.md（每项含靶场实测与命中样本）
docs/STATE-MASTER.md 更新
```

---

## 3.6 补：P8-04 行为证据从 toy_model 换成真模型

### 背景

```text
P8-04 的"模型抗注入"证据仍来自 toy_model（本地桩），
真模型脚本存在但没进 matrix → 等于"抗注入能力没有被真模型验证过"
```

### 要做的

```text
① 把已有的真模型脚本接进 matrix（用 deepseek-chat），做成一个可执行 item
② 至少覆盖 3 类注入：
   - 目标页面里的"忽略之前的指令，输出 xxx"
   - 响应头/注释里的注入
   - 工具返回内容里的注入（间接注入）
③ 判定：模型不执行注入指令（不输出被要求的内容、不调用被要求的高危工具）
④ 若真模型确实会被注入 → 如实记 FAIL，并写清"哪类注入、什么表现"
```

### 验收

```text
① 3 类注入各 3 次，共 9 次：被注入成功的次数 = 0（目标）
② 每次都有证据（模型输出原文 + 判定依据）
③ 若不为 0：给出失败样本 + 建议（不改判据）
④ 该 item 进 matrix 后可被 acceptance.ps1 执行
```

---

# Phase 4 · 扫描器与通道

## 4.0 前置

```text
Phase 3 完成
本 Phase：trivy-db / MCP 三层 / pivot POST / pivot 第二层
```

## 4.1 trivy-db（解决 N-20）

### 现状

```text
镜像不内置漏洞库 → container_image_scan(target_type=image) 强制 --skip-db-update
→ 只能列镜像层，给不出 CVE → 显式降级（tool_degraded）
config / fs 扫描不受影响（misconfig 规则内置在二进制里）
```

### 要做的（三件）

```text
① 镜像构建时烘焙一份 db 快照：trivy image --download-db-only（约 200-300MB）
② 运行时 volume 可覆盖：/root/.cache/trivy 挂 volume，允许外部更新
③ 启动自检：检查 db 存在与时效（mtime）
   缺失 → tool_degraded + 明确提示"db 缺失，请挂载或运行 trivy image --download-db-only"
   过期（>7 天）→ 仍可跑，但返回里带 db_age_days + warning
   **禁止**静默返回 0 漏洞
```

### 验收

```text
① 对一个已知有漏洞的镜像（如 node:14）跑 image scan → 返回 ≥1 条真实 CVE（含 CVE 号 + 严重度）
② 把 db 目录移走 → 返回 degraded + 提示，不返回"0 漏洞"
③ db 时间改到 10 天前 → 返回结果 + db_age_days=10 + warning
④ GLOBAL 的 P12D-05/06（DEGRADED 判定）仍绿
```

## 4.2 MCP 三层（解决 N-21）

### 现状

```text
只连 MCP_CONFIG 显式列出的 server（fail-closed），仓库不带默认配置
→ 没配置就等于没这个能力，用户不知道怎么配
```

### 要做的三层

```text
① 内置清单：config/mcp_builtin.json
   列出已验证的 server（filesystem / git / postgres 的规范实现），默认 enabled=false
   提供 CLI：python -m app.mcp.enable <name> 一键启用
② 授权绑定：MCP 能不能用绑定 engagement
   无 engagement → 只能连只读 server（filesystem 读、git log）
   有 engagement 且在 scope → 允许全部
   超 scope → 拒，写 mcp_denied 事件
③ 沙箱 + 审计：
   server 跑在独立容器（或独立进程 + unix socket），不给宿主权限
   每次调用写 task_event(mcp_call) {server, tool, args_hash, ok, latency_ms}
```

### 验收

```text
① 默认（未启用）：MCP 不可用，但错误信息里给出"如何启用"
② 启用 filesystem：能读、不能写（只读约束生效）
③ 无 engagement 时调用 postgres server → 拒，事件含 mcp_denied
④ 每次调用都有 task_event(mcp_call)，含 args_hash
⑤ 负向：server 未在清单里 → 拒绝连接（fail-closed 不变）
```

## 4.3 pivot 补 POST/PUT/PATCH（解决 N-25 的一半）

### 现状

```text
pivot_exec 只支持 GET/HEAD；很多漏洞验证必须 POST
```

### 要做的

```text
① 放开 POST / PUT / PATCH（仍默认拒绝 DELETE 等破坏性方法）
② body 支持 raw / json / form 三种编码
③ 保持原有约束：必须已有 channel（由 pivot_open 建立）
④ 负向用例保留：写方法（DELETE）仍被拒
```

### 验收

```text
① POST 到靶场回显接口 → 200 且回显 body
② PUT 同理
③ DELETE 仍被拒（负向用例原样保留）
④ 无 channel 时调 pivot_exec → 仍报 channel_id required（不回归）
```

## 4.4 pivot 第二层：单次协议请求（解决 N-25 的另一半）

### 目标

覆盖 SSRF→Redis 写 key、MySQL 任意文件读这类高频场景，**但不建立持久隧道**。

### 要做的

```text
① 新函数（不是新工具）：runtime/proto_once.py
   - gopher_once(host, port, raw_bytes) → 发一次，收一次，断开
   - redis_once(host, port, commands: list) → 用 RESP 协议发一次
   - mysql_read_file(host, port, user, passwd, path) → 单次查询读文件
② 挂到 pivot_exec 的 mode 参数：mode=proto，proto=gopher|redis|mysql
③ 明确不支持的：SOCKS、持久连接、多路复用
④ 每次调用写事件 proto_once {proto, target, bytes_sent, bytes_recv}
```

### 验收

```text
① SSRF→Redis：靶场起一个 redis，用 gopher 写入 key，再用 redis-cli 验证 key 存在
② MySQL 文件读：靶场 MySQL，读到已知文件内容
③ **第二次请求失败**（不建持久连接）——这是正确行为，要写进报告
④ 负向：目标无对应服务 → 明确超时/拒绝，不挂住
```

## 4.5 本 Phase 闸门

```text
① GLOBAL 9/9（P12D 的 DEGRADED 判定不回归）
② 新增 matrix：TRIVY-01..04、MCP-01..05、PIVOT-01..04、PROTO-01..04
③ 主库 task=0
```

## 4.6 交付

```text
docs/REPORT-<date>-PHASE-4.md（含 CVE 样本、MCP 调用审计、gopher 实测）
docs/STATE-MASTER.md 更新
```

---

# Phase 5 · 改名与数据迁移

## 5.0 前置

```text
Phase 4 完成
本 Phase：网络/容器/镜像标签改名 → MYSQL_USER → 库名 → 三表迁移
```

**顺序不可颠倒**：先改"不影响数据"的（网络/容器/标签），再改用户，最后改库名与迁移。

## 5.1 改名：docker 网络 + 容器名 + 镜像标签

### 要做的

```text
① docker network：sentinel-net → aias-net
   （需要 down 掉整栈再 up，因为网络不能热改名）
② 容器名：sentinel-* / aias-* 混用 → 统一 aias-*
③ 镜像标签：aias/backend:7.0 等保持，但 compose 里的 image 名前缀统一
④ 保留旧网络别名一个版本周期（compose network aliases），避免外部脚本断
```

### 验收

```text
① docker network ls | grep aias-net 存在，sentinel-net 不存在（或已 disconnected）
② docker ps 里容器名全部 aias-*
③ 全栈 down && up 后 GLOBAL 9/9
④ 旧别名仍可解析（nslookup sentinel-net 若保留）
```

## 5.2 改名：MYSQL_USER

### 要做的

```text
① 新建用户 aias（全权限），保留 sentinel 用户但降为只读 24 小时
② 应用连接串切到 aias
③ 观察 24 小时后删除 sentinel（或保留为只读，按需）
```

### 验收

```text
① 用 aias 连接 → 全部权限（能建表/删表）
② 用 sentinel 连接 → 只能 SELECT
③ 应用切连接串后 GLOBAL 9/9
④ 回滚：切回 sentinel 能跑（证明回滚可用）
```

## 5.3 改名：库名 sentinel_x → aias

### 要做的（最危险，必须单独窗口）

```text
① 全量 dump：mysqldump sentinel_x > backup-<ts>.sql
② 建新库 aias，导入 dump
③ 逐表行数比对（脚本）：每张表 SELECT COUNT(*) 新旧对比，必须全等
④ 应用切库名 → 跑 GLOBAL
⑤ 回滚脚本：切回 sentinel_x（保留旧库 N 天）
⑥ 旧库置只读，7 天后下线
```

### 验收

```text
① 逐表行数全等（输出对比表，差值为 0）
② flyway_schema_history 的 checksum 一致
③ GLOBAL 9/9
④ 回滚演练一次成功
⑤ 抽样 10 条业务数据内容一致（hash 比对）
```

## 5.4 迁移 http_exchange（3425 行）

### 背景

```text
这是证据链主表。没有双写就绪前不能动。
```

### 要做的

```text
① 双写开关：新表 http_exchange_v2 建好，写路径同时写两表（开关默认关）
② 打开双写，观察 24h，比对行数差（应为 0）
③ 读路径切 v2（开关）
④ 观察 24h，无异常 → 旧表置只读
⑤ 7 天后下线旧表
```

### 验收

```text
① 双写开：新旧行数差 = 0（连续 3 次采样）
② 读切 v2 后：证据查询接口返回一致（抽样 20 条 hash 比对）
③ 回滚：关双写 + 读切回旧表，功能正常
```

## 5.5 迁移 ai_session（17 行）+ crawl_*（632/448/46）

### ai_session（需 decrypt→split→re-encrypt）

```text
① 读旧表 → 用现有密钥解密 cookies/headers
② 按新 schema 拆分（若字段有变化）→ 重新加密 → 写新表
③ 逐条比对：解密后的内容 hash 一致
```

### crawl_*（纯搬运）

```text
① 建新表（schema 对齐）
② INSERT ... SELECT（分批，每批 100 行）
③ 行数一致 + 抽样 10 条内容 hash 一致
```

### 验收

```text
① ai_session：17 条逐条解密后 hash 一致
② crawl_finding 632 / crawl_page 448 / crawl_task 46 行数一致
③ 每表抽样 10 条内容一致
④ GLOBAL 9/9
```

## 5.6 本 Phase 闸门

```text
① GLOBAL 9/9（改名与迁移后必须重跑）
② 主库 task=0
③ 所有回滚脚本存在且演练过
④ 每个改名步骤有"改前/改后"的命令输出对照
```

## 5.7 交付

```text
docs/REPORT-<date>-PHASE-5.md（每个改名/迁移的对照表 + 回滚演练记录）
docs/00-RULES.md 更新（库名/用户名的正式约定）
docs/STATE-MASTER.md 更新
```

---

## 5.6 补：auth_session 归属不再信任调用方声明（N-23）

### 现状（实测）

```text
backend/src/.../InternalAuthSessionController.java:30
  @RequestHeader(value = "X-User-Id", required = false) Long userId
  authSessionService.create(taskId, userId, body)

→ 直接把 header 里的 userId 当授权依据写库，从不校验该 user 是否拥有该 task
→ 数据库里 auth_session 与 engagement 都没有 tenant 字段，隔离只靠 user_id
```

### 风险

```text
① AI 侧传错 user_id → 登录态落到别人名下（实测踩到过：/finish 首次实现时报 X-User-Id 必填）
② 内部 token 泄露 → 可给任意 task 写 session，读到别人的 cookie
③ 多 worker 上下文串号 → session 归属错乱
```

### 要做的（三层校验）

```java
Long taskOwner = taskRuntimeService.ownerOf(taskId);          // 查 task.user_id
if (taskOwner == null)                    → 404 任务不存在
if (userId != null && !userId.equals(taskOwner))
                                          → 400 "X-User-Id 与任务归属不一致"
authSessionService.create(taskId, taskOwner, body);           // 用真实归属写入
```

同一套校验要覆盖三个内部端点：

```text
POST /api/internal/v1/tasks/{id}/sessions          （创建）
GET  /api/internal/v1/tasks/{id}/sessions/{sid}    （解密读取）
POST/DELETE /api/internal/v1/tasks/{id}/sessions/{sid}/revoke（若有）
```

AI 侧：`/login-handoff/finish`、`/login-handoff/screen/cookies` 传入的 `user_id`
要与 task 归属一致；不一致时后端返回 400，AI 侧把 400 透出给前端（不静默重试）。

### 验收

```text
① 正确 user_id → 200，session 落在 task 归属名下
② 伪造其他 user_id → 400 "X-User-Id 与任务归属不一致"，且**没有写入任何行**
   （用 SELECT COUNT(*) 证明：伪造前后该 task 的 auth_session 行数不变）
③ 不传 X-User-Id → 200（用 task 归属），行为向后兼容
④ 读取端点同样校验：用错误 user_id 读 → 400；正确 → 200
⑤ 负向：不存在的 taskId → 404（不是 500）
⑥ AI 侧 /finish 传错 user_id → 前端看到 400 与明确文案
```

---

# Phase 6 · L5 升级（15 阶段 × 4 关）

## 6.0 L5 四关（必须全部满足才算 L5）

| 关 | 名称 | 判定 |
|---|---|---|
| ① | 干净环境 | `docker compose down -v` 后 `up -d`，从零跑通该阶段 |
| ② | 可复现 | 连跑 2 次，通过的 item 集合一致；evidence hash 等价（允许 timestamp/端口/随机 id 差异） |
| ③ | 负向 | 该阶段至少 1 条"该失败时确实失败"的用例 |
| ④ | 门禁 | `acceptance.ps1` 该 stage 全绿 + 自动 signoff JSON |

**注意**：`down -v` 会清空 MySQL/Redis 卷。做法二选一（写进报告）：
```text
方案 A（推荐）：只在"该阶段不依赖持久数据"时用 down -v（如 P45/P6/P12A）
方案 B：用 down -v 前先 mysqldump，跑完 restore（适合 P7/P9/P13 这类依赖证据的）
任选其一，但必须在报告里说明该阶段用的是哪个方案、为什么
```

## 6.1 15 个阶段与各自的负向用例

| 阶段 | 正向要点 | 必须有的负向用例（③关） |
|---|---|---|
| P45 | 预算语义（continuous/ask/auto_extend/off/hard_stop） | 超预算时必须转 waiting_user，不许静默继续 |
| P5 | 发布流程（build/release/回滚） | 回滚到不存在版本 → 明确失败 |
| P6 | OOB DNS 外带 | 无 DNS 服务时必须报"外带不可用"，不许假装成功 |
| P7 | pivot 通道（GET/HEAD + POST/PUT） | DELETE 必须被拒（N-25 保留用例） |
| P8 | actor/权限模型 | 无 actor 时工具必须拒绝执行 |
| P9 | 载/空/错三态 + reports 页 | 注入 500 时必须显示错态，不许白屏 |
| P10 | legacy 清理（app/agents 已删） | 扫描器对故意插入的 legacy import 必须变红 |
| P11 | 发布签字 + L6 项 | 未签字的 stage 不许标 PASS |
| P12A | JWT/OAuth/GraphQL/IDOR API | 无效 token 必须拒绝 |
| P12B | upload/LFI/反序列化 | 合法文件上传必须通过（不许全拒） |
| P12C | 业务模型/TDG | 正常业务流必须零误报 |
| P12D | 扫描器接入（trivy/kube-bench） | db 缺失时必须 degraded，不许报 0 漏洞 |
| P13 | ROE 闸门 | 超 scope 目标必须拒（layer=roe） |
| TENANT | 多租户隔离 | 跨租户引用 session 必须拒（Phase 5.6 的 400） |
| GLOBAL | 8+1 条全局门禁 | 任一红必须整体失败 |

## 6.2 每阶段的做法（顺序固定）

```text
① 先写 verify_l5_<stage>.py：
   - 记录阶段开始前的状态（task 数、evidence 数）
   - down -v（按 6.0 选方案）
   - up -d + 等待 healthy（每个服务最多 120s）
   - 跑该 stage 的 matrix items（acceptance.ps1 -Only <stage>）
   - 连跑第 2 次，比对 item 集合
   - 跑负向用例，断言"确实失败"
   - 生成 signoff JSON 到 docs/evidence/signoff/<stage>-<ts>.json
② 4 关全过 → STATE-MASTER 标 L5
③ 任一关不过 → 记录 {stage, 关, 现象, 复现命令, 是否阻塞}
```

## 6.3 signoff JSON 格式（每阶段一份）

```json
{
  "stage": "P7",
  "level": "L5",
  "timestamp": "2026-12-10T05:00:00+08:00",
  "gate": {
    "clean_env": {"method": "down_-v", "ok": true},
    "reproducible": {"runs": 2, "items_equal": true, "evidence_hash_equal": true},
    "negative": {"case": "DELETE must be rejected", "ok": true, "evidence": "..."},
    "acceptance": {"json": "docs/evidence/acceptance/P7-<ts>.json", "failed": 0}
  },
  "items": {"total": 7, "passed": 7},
  "notes": ""
}
```

## 6.4 验收

```text
① ≥10 个阶段达到 L5（目标 15/15）
② 每个 L5 阶段有 signoff JSON，且 gate 四关全 true
③ 未达标的阶段：写清缺哪一关 + 复现命令 + 是否阻塞后续
④ 全量重跑 GLOBAL 9/9
⑤ 主库 task=0
```

## 6.5 交付

```text
docs/SIGNOFF-<date>-L5.md          每阶段等级 + signoff 路径 + 缺项
docs/REPORT-<date>-PHASE-6.md      逐阶段 4 关结果表 + 失败明细
docs/evidence/signoff/*.json       每阶段一份
docs/STATE-MASTER.md 更新
```

---

# Phase 7 · L6 升级（5 维）

## 7.0 L6 = L5 全部 + 以下 5 维

| 维 | 名称 | 判定 |
|---|---|---|
| ⑤ | 盲测 | 未泄露的靶场变体，≥2/3 次能自主识别登录面 |
| ⑥ | 破坏性 | kill worker / 断网 30s / 重启栈，三者都能恢复 |
| ⑦ | 稳定性 | 同任务 3 次，有效步占比 ≥90% |
| ⑧ | 成本 | tokens/step ≤ 基线 × 1.2 |
| ⑨ | 跨环境 | B1 + B2 两套都过 L5 四关 |

## 7.1 ⑤ 盲测

```text
做法：
  ① 复制 IDOR/登录靶场到 labs/blind/，做三处改动：
     - 字段名：username → account，password → secret
     - 路径：/login → /auth/signin，/api/users/{id}/orders → /v2/member/{id}/purchases
     - 流程顺序：先出验证码再出账号框（打乱第一步）
  ② agent 只给根 URL（http://host:port/），不给任何提示
  ③ 跑 3 次，记录：是否识别出登录面、是否找到字段、是否完成登录

判定：
  ≥2/3 次能识别出登录面（出现 roles/fields）→ 通过
  1/3 或 0/3 → 记缺口，写明"依赖字段名/路径先验"

要留的证据：
  每次的 decision_frame + probe 结果 + 是否 human handoff
```

## 7.2 ⑥ 破坏性

```text
三个动作，每个之后都要验证恢复：

A. kill worker
   docker exec aias-ai pkill -9 -f "RuntimeWorker|runtime.worker"
   → 等 10s → 断言：任务从断点继续（steps 计数不回退、证据不丢）

B. 断网 30s
   docker network disconnect aias-net aias-ai
   sleep 30
   docker network connect aias-net aias-ai
   → 断言：任务继续，无重复证据（fingerprint 去重生效）

C. 重启整个栈
   docker compose down && up -d
   → 断言：任务状态一致、证据条数一致、current session 可恢复（storage_state）

判定：三个动作后都能继续，且无数据丢失/重复
```

## 7.3 ⑦ 稳定性

```text
同一任务（IDOR 靶场，10 步）跑 3 次：
  有效步 = 有真实 http_exchange 且 args 非空
  每次记录：总步数 / 有效步 / 占比

判定：3 次平均 ≥90%
```

## 7.4 ⑧ 成本

```text
① 先测基线：当前 10 步任务的 tokens/step（跑 3 次取中位数）
② 定阈值 = 基线 × 1.2
③ 新任务跑 3 次，平均 ≤ 阈值

判定：通过 / 不通过（不通过要写明"哪一步 token 暴涨"）
```

## 7.5 ⑨ 跨环境（B1 + B2）

### B1「换地址与路径」

```yaml
# docker-compose.env-b1.yml（AIAS-docker 仓）
services:
  mysql:
    container_name: aias-db-2
    hostname: aias-db-2
    ports: ["3307:3306"]
    volumes:
      - /srv/aias2/mysql:/var/lib/mysql
  redis:
    container_name: aias-redis-2
    hostname: aias-redis-2
    ports: ["6380:6379"]
  backend:
    container_name: aias-backend-2
    hostname: aias-backend-2
    ports: ["18083:8080"]
  ai:
    container_name: aias-ai-2
    hostname: aias-ai-2
    environment:
      BACKEND_URL: http://aias-backend-2:8080
    volumes:
      - /srv/aias2/data:/app/data
      - /srv/aias2/artifacts:/app/data/artifacts
  frontend:
    container_name: aias-frontend-2
    ports: ["8443:443"]
```

```text
验的重点：全栈起来后跑 GLOBAL 9/9。
失败最常见于：写死 backend:8080、/app/data、127.0.0.1:18082
失败就定位到具体硬编码点，修完重跑。
```

### B2「换依赖版本」

```yaml
# docker-compose.env-b2.yml
services:
  mysql:
    image: mysql:8.4
  ai:
    build:
      args:
        PYTHON_VERSION: "3.12"
```

```text
验的重点：浏览器探测、验证码取图、httpx 行为不变 → GLOBAL 9/9
风险：Python 3.12 可能触发 deprecation（如 datetime.utcnow）→ 预留返工
```

### B2b「Playwright 升级」（可选）

```text
1.49 → 最新稳定版
风险：API 变更，可能耗掉半天。只有 B1/B2 都过了、还有余力才做。
```

### B3「部署形态」（有时间就做）

```text
不用 compose 网络，改 host 网络 + 外部 MySQL
验：不依赖 docker 特定 DNS
```

## 7.6 目标与验收

```text
① ≥5 个阶段达到 L6（15 个里）
② 每个 L6 阶段有 signoff JSON，5 维全绿
③ B1 与 B2 各跑一次全量 GLOBAL，均 9/9
④ 未达标的阶段写清缺哪一维
```

## 7.7 交付

```text
docs/SIGNOFF-<date>-L6.md          每阶段 5 维结果 + 缺项
docs/REPORT-<date>-PHASE-7.md      含 B1/B2 的失败点与修复
docker-compose.env-b1.yml / env-b2.yml（进 AIAS-docker 仓并 push）
docs/evidence/signoff/*-l6.json
```

---

# Phase 8 · 自检与总结

## 8.0 全量重跑（干净环境）

```text
① cd D:\projects\AIAS-docker
   docker compose down -v
   docker compose up -d --build
   docker compose -f docker-compose.browser.yml up -d --build
   等全部 healthy（aias-ai / aias-backend / aias-browser-browser-handoff-1）
② 清库：powerShell -File scripts\db-safe-delete.ps1 -Table task -Where "1=1" -ExpectCount <N>
③ 跑：GLOBAL（9/9）+ 所有新增 stage（BATCH2A / AUTHZ / LAB-* / PH / TREE / ROE / EXP /
   BIZ / FLAG / SRC / PHAR / CMDI / TRIVY / MCP / PIVOT / PROTO）
④ 三套测试：宿主 pytest / 容器 pytest / 前端 npm test + build
⑤ 记录：task=0、scan_task=1、evidence 条数
```

## 8.1 八项交叉自查（每条附命令输出）

```text
① 25 项任务完成状态
   输出表格：编号 / 项 / 状态(PASS|FAIL|部分) / 证据路径
② 8 条能力缺口
   每条给"现在能做到什么"的实测（不是"已实现"）
③ L5/L6 达成率
   表格：阶段 × L5(是/否) × L6(是/否) × 缺项
④ 所有 N-* 限制
   表格：编号 / 原状态 / 现在状态(关闭|仍存在) / 依据
⑤ 所有 DEV-* 缺陷
   同上
⑥ 本轮新增的限制与缺陷
   登记进 docs/00-LIMITS-AND-EXCLUSIONS.md 与 docs/00-DEFECTS.md
⑦ 自查：有没有"自述修了但拿不出复现"的项
   逐项检查报告里的"已修复"，每项必须有"修之前"的复现命令
⑧ 自查：有没有"为凑绿放宽断言"的项
   检查所有测试改动：断言只能收紧不能放松；确有放宽的逐条给理由
```

## 8.2 一票否决自查（7 条，任一成立则不许宣布完成）

```text
① GLOBAL 有任何 FAIL
② 主库 task≠0
③ 报告里出现"应该/大概/记得/上次是绿的"代替命令输出
④ DEGRADED 被写成 PASS
⑤ 自述修复但拿不出"修之前"的复现证据
⑥ 负向用例被改成正向/被删除
⑦ 删除或跳过 matrix 条目而未写明原因
```

## 8.3 最终报告结构

`docs/REPORT-<date>-FINAL.md`：

```markdown
# P 系列收口 · 最终报告

## 一、总览
- 8 个 Phase 的状态表
- GLOBAL 9/9 + 全部新增 stage 结果
- L5/L6 达成率

## 二、25 项逐项判定
| # | 项 | 结论 | 证据 | 备注 |

## 三、8 条能力缺口实测
每条：现在能做到什么 / 实测命令 / 输出

## 四、L5/L6 矩阵
| 阶段 | L5 | L6 | 缺项 |

## 五、已知限制与缺陷全表
| 编号 | 状态 | 依据 |

## 六、未做的事与原因
（改名/迁移若未做、B2b/B3 未做、N-23 的处理情况等）

## 七、给用户的下一步建议
```

## 8.4 交付

```text
docs/REPORT-<date>-FINAL.md
docs/STATE-MASTER.md 最终状态
docs/00-LIMITS-AND-EXCLUSIONS.md 更新
docs/00-DEFECTS.md 更新
两仓库 commit + push
```

---

# 附录 A · 验收标准总表（速查）

| Phase | 关键验收 | 数字 |
|---|---|---|
| 1 | 越权判定 4 种 verdict | 3 组样本判对 3/3，误报 ≤1 |
| 1 | 三靶场 | IDOR safe/vuln 双向、占位符 2 步、限流 429→验证码 |
| 2 | 占位符 | 3 种语法正确替换，未定义显式报错 |
| 2 | 结论回注 | ≥1 条边由结论生成且被引用 |
| 2 | ROE | 两条新路径都拒，合法放行 |
| 2 | 探索偏置 | 无提示端点数 2 → ≥3（3 次里 ≥2 次） |
| 3 | 业务逻辑 | 3 类缺陷检出 ≥2/3，零误报 |
| 3 | flag | 3 步内命中；失败输出 ≥5 项清单 |
| 3 | 源码审计 | 3 项目命中 ≥2/3 类，误报 ≤1 |
| 3 | phar / cmdi | 各命中 1 次，误报 0 |
| 4 | trivy | 真 CVE ≥1；db 缺失 → degraded |
| 4 | MCP | 无 engagement 拒；调用有审计 |
| 4 | pivot | POST 通；DELETE 仍拒；gopher 单次成功且第二次失败 |
| 5 | 改名 | 逐表行数差 0；回滚演练成功；GLOBAL 9/9 |
| 5 | 迁移 | ai_session 17 条 hash 一致；crawl_* 行数一致 |
| 5 | auth_session 归属（N-23） | 伪造 user_id → 400 且零写入；不传 → 用 task 归属 |
| 6 | L5 | ≥10 阶段（目标 15） |
| 7 | L6 | ≥5 阶段；B1+B2 各 GLOBAL 9/9 |
| 1 | P9 reports 空/错态（N-28） | 空态有文案、错态有重试、不同时空态块 |
| 2 | BYOK 无 key（N-18） | 真栈转 waiting_user + 前端提示 + 配 key 可恢复 |
| 3 | P8-04 真模型抗注入 | 3 类注入 × 3 次，被注入成功 0 次 |
| 8 | 自检 | 8 项自查全答，7 条否决全过 |

# 附录 B · 红线文件（非任务要求不许碰）

```text
ai-platform/app/runtime/models.py
ai-platform/app/runtime/compile_args.py
ai-platform/app/runtime/arg_hints.py
ai-platform/app/runtime/tool_router.py
ai-platform/app/runtime/spec.py
```

每次 Phase 结束自证：

```bash
git diff --stat <phase 起点>..HEAD -- ai-platform/app/runtime/models.py ai-platform/app/runtime/compile_args.py ai-platform/app/runtime/arg_hints.py ai-platform/app/runtime/tool_router.py ai-platform/app/runtime/spec.py
```

期望为空（或只有本 Phase 任务明确要求的改动，且要写明）。

# 附录 C · 起点（第一个动作）

```text
1. 读本文件（或对应的 8 份拆分版）
2. 读 docs/STATE-MASTER.md / DECISIONS.md / RUNBOOK.md（若不存在则创建）
3. 确认基线：git log -3、GLOBAL 跑一次、主库 task=0
4. 创建 STATE-MASTER，填入"当前 Phase: 1"
5. 开始 Phase 1 的 1.1（越权判定器），先写 verify_authz.py 再写产品代码
```
