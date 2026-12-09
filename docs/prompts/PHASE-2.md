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

> 这是 **Phase 2** 的独立执行指令（单 Phase 可单独发给一个会话）。
> 全部 8 个 Phase 的完整版见 `docs/PROMPT-MASTER-2026-12-10-ALL-PHASES.md`。
> 前置与后续：通过本 Phase 闸门后才能进入 Phase 3。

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
