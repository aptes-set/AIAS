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

> 这是 **Phase 7** 的独立执行指令（单 Phase 可单独发给一个会话）。
> 全部 8 个 Phase 的完整版见 `docs/PROMPT-MASTER-2026-12-10-ALL-PHASES.md`。
> 前置与后续：通过本 Phase 闸门后才能进入 Phase 8。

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
