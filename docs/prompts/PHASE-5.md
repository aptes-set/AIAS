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

> 这是 **Phase 5** 的独立执行指令（单 Phase 可单独发给一个会话）。
> 全部 8 个 Phase 的完整版见 `docs/PROMPT-MASTER-2026-12-10-ALL-PHASES.md`。
> 前置与后续：通过本 Phase 闸门后才能进入 Phase 6。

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
