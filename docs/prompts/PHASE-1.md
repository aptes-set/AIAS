# P 系列收口 · 单 Phase 执行 Prompt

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

> 这是 **Phase 1** 的独立执行指令（单 Phase 可单独发给一个会话）。
> 全部 8 个 Phase 的完整版见 `docs/PROMPT-MASTER-2026-12-10-ALL-PHASES.md`。
> 前置与后续：通过本 Phase 闸门后才能进入 Phase 2。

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

# 附录 D · 不在本次执行范围（需产品决策）

```text
N-23  auth_session 的 tenant/actor 仍由调用方给出。
      多租户正式上线前必须由产品定义 tenant 来源，三选一：
        ① JWT claim（后端签发时写入 tenant_id）
        ② 请求头（网关注入 X-Tenant-Id，后端校验签名）
        ③ 后端在 auth_session 创建时自动下发（按 engagement 归属推导）
      这是产品/架构决策，不是技术任务，本次不实现，仅登记。
      影响：多租户环境下，auth_session 可能被跨租户引用（当前靠调用方自觉）。
```
