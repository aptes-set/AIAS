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

> 这是 **Phase 3** 的独立执行指令（单 Phase 可单独发给一个会话）。
> 全部 8 个 Phase 的完整版见 `docs/PROMPT-MASTER-2026-12-10-ALL-PHASES.md`。
> 前置与后续：通过本 Phase 闸门后才能进入 Phase 4。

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
