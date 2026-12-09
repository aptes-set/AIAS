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

> 这是 **Phase 4** 的独立执行指令（单 Phase 可单独发给一个会话）。
> 全部 8 个 Phase 的完整版见 `docs/PROMPT-MASTER-2026-12-10-ALL-PHASES.md`。
> 前置与后续：通过本 Phase 闸门后才能进入 Phase 5。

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
