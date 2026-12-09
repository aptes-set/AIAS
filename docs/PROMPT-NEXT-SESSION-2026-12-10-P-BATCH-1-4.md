# 新会话任务书 · P 系列收口（批 1–4）

> 这份文件是给**全新会话**的执行指令。它不依赖任何历史对话，按它做即可。
> 生成时间：2026-12-10 · 基线提交：AIAS `7ea95ad`（分支 `v8-clean`）／AIAS-docker `87c5ee5`（分支 `main`）

---

## 0. 你是谁、要做什么

你是本项目（AIAS，自主渗透测试平台）的执行负责人。上一轮已完成 P0–P13 的阶段验收收口，但存在一个**根因级缺陷**：

> **推理层写得出"要做什么"，却翻译不成"怎么调工具"**——`decision_frame.next_action` 是正确的中文/英文计划，但 `tool_call.args` 是 `{}`，schema 校验立刻失败。结果是"105 条证据、0 个发现"，全部是 `invalid_args`。

你的任务：**先做代码审计**（确认已知修复是否真的落地、找未修的 bug），再按批 1→4 执行收口，每项都要过本文件第 9 节的验收标准。

---

## 1. 环境与基线

```text
代码仓：   D:\projects\AIAS           分支 v8-clean    基线 7ea95ad
部署仓：   D:\projects\AIAS-docker    分支 main        基线 87c5ee5
工作目录： D:\projects\AIAS
栈：       docker compose（aias-mysql / aias-redis / aias-backend / aias-ai / aias-frontend）
           + docker compose -f docker-compose.browser.yml（browser-handoff，含 noVNC:6080 / helper:18800）
前端：     https://localhost
后端：     http://127.0.0.1:18082
AI：       内部 http://127.0.0.1:8100（不暴露宿主，需 docker exec aias-ai）
工具数：   123（含 login_handoff）
主库：     aias，库内 task 表当前 24 行（**必须先清，G-06 要求 task=0**）
```

### 硬性工作约定（踩过坑，务必遵守）

```text
① 任何含中文的 .ps1 必须是 UTF-8 **带 BOM**：改完跑 python scripts\fix-bom.py
   否则 PS 5.1 按 GBK 解析 → "Unexpected token" → 验收脚本 0.2 秒假死
② Maven 只能用 scripts\with-mvn-lock.ps1 包一层，不要直接 mvn
③ 容器内跑 python：docker exec -w /app -e PYTHONPATH=/app aias-ai python ...
④ 动态故障注入被 docs\evidence\acceptance\_phaseA\.gate_running 存在时禁止
⑤ scan_task=1 是 RESTORE 演示数据，永远不要删
⑥ git commit message 含中文引号时，写到文件再用 git commit -F，否则 PowerShell 会截断
⑦ acceptance.ps1 的 -Only 传多个值必须用 -File 方式调用，否则只会执行第一个
```

---

## 2. 阶段 0：代码审计（**必须先做，产出审计报告**）

不要跳过这一步。上一轮在同一批代码上修了 13 个 bug，其中 4 个是修一个带出另一个，所以**已知修复必须独立复核**。

### 2.1 审计范围

```text
ai-platform/app/            后端推理与工具（重点：runtime/、agent/、captcha/）
ai-platform/tests/          测试是否真的覆盖了声称的行为
backend/src/main/java/      控制器与服务（重点：LoginHandoffController、TaskRuntimeServiceImpl）
frontend/src/               组件与状态（重点：AuthPanel、TaskDetailView、AiScanView）
tools/auth-browser-helper.py  浏览器交接 helper（单文件 1000+ 行）
scripts/acceptance.ps1      验收脚本本身是否可靠（是否存在"假绿"）
```

### 2.2 已知修复清单（逐条复核，写明"确认修复/仍有问题/引入新问题"）

| # | 位置 | 声称的修复 | 复核方法 |
|---|---|---|---|
| 1 | `app/captcha/detect.py` | SPA 登录页判定，且 URL 为 null 时回落 target | 用 `data.url=None` 的 observation 调 `detect_login_wall(obs, target)`，必须命中 |
| 2 | `app/runtime/worker.py` | `_maybe_login_handoff` 在 http 步骤后自动移交 | 容器内构造 observation 调它，返回 True |
| 3 | `tools/auth-browser-helper.py` `_fill_fields` | 改 `fill` 为逐字符 `type`（触发站点 JS 加密） | 对 auth-lab 提交，站点应回"密码错"而非"请完善信息" |
| 4 | 同上 `_answer` | 有验证码时禁止空 value（422 `captcha_required`） | auth-lab 空码提交应 422 |
| 5 | 同上 `_grab` | 支持 data-url / img-fetch / api-json 三形态，不可见元素不截图 | auth-lab 取图返回真 PNG |
| 6 | 同上 `_show_screen` / `_screen_cookies` | 独立单线程 ThreadPoolExecutor 承载 Playwright | 连续 3 次 `/screen/show` 全部成功（曾报 `cannot switch to a different thread`） |
| 7 | 同上 | storage_state 持久化，容器重启后 cookie 不丢 | 打开 gitee 画面 → `docker restart` handoff → 再取 cookie 仍非空 |
| 8 | 同上 | cookie 按目标域过滤 | 取 `url=gitee.com` 时不应出现 dlmu 的 `AG_CAS_*` |
| 9 | `app/routers/runtime.py` | `/login-handoff/finish`：抓 cookie→落 auth_session→回 running | 造一个 `waiting_login` 任务，调 finish 后状态变 running |
| 10 | 同上 | helper 的 400/422 不再包成 503 | helper 返回 422 时，AI 端点应 422 而非 503 |
| 11 | `app/agent/executor.py` | `http_request` 无 current 时自动恢复 `screen-login` | 清空 current 后调 http_request，current 应被恢复 |
| 12 | `app/collector/session.py` | `adopt()` 从 auth_session 解密装回内存 | 重启 worker 后 `session_switch` 仍成功 |
| 13 | `frontend/AuthPanel.vue` | 表单已删、自由 URL 模式 2 个按钮、成功回显 cookie 数量 | 面板不应出现账号密码输入框 |

### 2.3 已知未修（必须确认仍然存在，并纳入批次）

```text
A. 工具空参数：js_api_extract（缺 js_text/url）、pivot_exec（缺 channel_id）、
   upload_bypass_probe（缺 url）——模型反复用 {} 调用，只回 schema 报错
B. 路由不检查前置：pivot_exec 在未建 channel 时仍被排第一
C. 工具报错不引导：不告诉模型"该填什么 / 上一步哪些值可复用"
D. 多步登录：只探当前页字段，第二步（验证码/短信/安全问题）不出现
E. 越权：单会话，无法 A 打 B（用户已同意暂缓实现，但要纳入批次）
```

### 2.4 审计产出

`docs/REPORT-<date>-CODE-AUDIT.md`，必须包含：
- 13 条已知修复的复核结论（确认/否认/新问题），每条附**可复现命令与输出**
- 未修 bug 清单（含你新发现的）
- 每个 bug 的严重度（阻断/高/中/低）与是否影响批 1
- **不要修**（这一阶段只审不改），修在批 1 开始

---

## 3. 批 1 · 阻断性（做完才做别的）

### 3.1 意图→参数编译（#1，重中之重）

**问题**：`decision_frame.next_action` 是自然语言计划，`tool_call.args` 却是 `{}`。

**要做的**：
```text
① reasoner 输出结构化 args 提示：改 system prompt 要求同时给出
   {"args_hint": {"url": "...", "method": "...", "body": "...", ...}}
   并把 args_hint 写进 frame（保持向后兼容：没有 args_hint 时行为不变）
② executor 兜底编译：args 为空时，从 frame.next_action + 上一步 observation 抽参数
   抽取优先级：显式 args_hint > next_action 里的 URL/方法 > 上一步的 url/session/token > task.target
③ 每次兜底编译都要写 task_event(compiled_args)，记录"从哪抽的"，便于追责
```

**验收**：见 9.1。

### 3.2 空参数自愈 + 报错引导（#2）

```text
① 所有带 required 的工具，参数缺失时的返回必须含：
   {"error":"invalid_args", "hint":"该填什么（带示例）", "available":{"url":...,"session":...,"token":...}}
② 同一工具连续 3 次 invalid_args → tool_router 在本次任务内不再选它，并写事件
③ 不允许静默返回空 data（现在 js_api_extract 返回 ok:false + data:{} ，模型无从判断）
```

### 3.3 回归重跑（#3）

```text
① 清主库 task（保留 scan_task 演示数据）→ task=0
② scripts/acceptance.ps1 -Only GLOBAL  → 必须 8/8
③ scripts/acceptance.ps1 -Only P7      → 必须 7/7
④ P12B / P12C / P12D 全绿
⑤ 两次运行结果一致（对比 JSON）
```

---

## 4. 批 2 · 能力 + 靶场

| 任务 | 靶场 | 要点 |
|---|---|---|
| 多步登录 | `auth-lab`（已有，2 步） | 提交第一步后自动 refresh → 第二步字段+验证码图出现；失败分支不卸载面板 |
| 越权多会话 | **需新建 IDOR 靶场** | label 化 session（`screen-login-<label>`）、独立 context + 独立 storage_state、会话上限 4 |
| 登录态自动复用 | `lab-l2`（已有） | 画面登录后不切会话直接请求受保护页应 200；重启后仍 200 |
| 新靶场 ×3 | IDOR / 占位符 / 限流 | 见 5 节 |

**越权 UI 口径（用户已定）**：
```text
默认只给 1 个登录位；当 AI 判定需要越权（authz.idor 能力需求或 claim 提到越权/IDOR）
→ 写事件 authz_need_detected → 面板出现一条提示（不弹窗）→ 用户点"加一个对比账号"
才长出第二个登录位；用户也可随时手动加。
```

---

## 5. 靶场清单

| 靶场 | 现状 | 要补的能力 |
|---|---|---|
| `auth-lab` | ✅ | 保持（多步 + 图形码 + 安全问题） |
| `/lab-l2` | ✅ | 保持（登录后 flag） |
| OAST/OOB | ✅ | 保持 |
| MCP fixture | ✅ | 保持 |
| e2e fixture | ✅ | 补业务缺陷样本（价格篡改/负数量/跳步） |
| trivy/kube-bench 回放 | ✅ | 保持 |
| **IDOR** | ❌ 新建 | 用户 A/B，各持资源；提供"安全版"与"漏洞版"两种模式（同一接口，靠开关切换） |
| **多步占位符** | ❌ 新建 | 步骤 1 下发 token，步骤 2 必须引用 |
| **源码审计** | ❌ 新建 | 预置 3 个带漏洞项目（Java/PHP/Node），带预期命中行 |
| **phar/命令注入** | ❌ 新建 | 上传点 + 执行点 + 盲型外带 |
| **限流/风控** | ❌ 新建 | 429 / 验证码升级 / 短时封禁三种响应 |

**靶场要求**：必须能 `docker compose -f <lab>.yml up -d` 一键起，且提供 `/health`；靶场代码进 `scripts/e2e/` 或 `labs/`，带 README 说明漏洞点与预期结果。

---

## 6. 批 3 · 原计划缺口（8 条能力 + ROE + L5/L6）

| # | 缺口 | 验收要点 |
|---|---|---|
| 1 | IDOR 会话比对判定 | 安全/水平越权/垂直越权 3 组样本判对 3/3，输出含证据 id 与对比表 |
| 2 | 业务模型库/规则/TDG | 3 类业务缺陷检出 ≥2/3，正常流程零误报 |
| 3 | 跨步骤占位符解析 | `{{token}}`/`{{session}}`/`{{step1.id}}` 正确替换；未定义引用显式报错 |
| 4 | flag 主动探测 | 登录后 3 步内找到靶场 flag；找不到时输出已探测位置清单 |
| 5 | 源码审计引擎 | 3 个预置项目命中 ≥2/3 类，误报 ≤1，输出文件:行 |
| 6 | phar hunter | 生成可执行 phar 并被靶场触发；无上传点时明确返回原因 |
| 7 | 命令注入 hunter | 回显型 + 盲型各命中 1 次，误报 0 |
| 8 | 研究结论回注任务树 | 10 步扫描后 ≥1 条边由结论生成且被后续引用 |
| 9 | ROE 补两路径 | PoC replay 超 scope 被拒（layer=roe）；工具层直连无 engagement 被拒 |
| 10 | L5/L6 升级 | 15 阶段 ≥10 到 L5、≥5 到 L6 |

---

## 7. 批 4 · 工程收尾

| # | 任务 | 关键约束 |
|---|---|---|
| 1 | trivy-db：镜像烘焙 + volume 覆盖 + 启动自检 | 缺失/过期必须显式 degraded，禁止静默 0 漏洞 |
| 2 | MCP 三层（内置清单 / ROE 绑定 / 沙箱+审计） | 每次调用写 task_event 含 args hash |
| 3 | pivot 补 POST/PUT/PATCH | 写方法仍默认拒绝（保留负向用例） |
| 4 | pivot 第 2 层：单次协议请求（gopher/redis/mysql） | **不建立持久隧道**，连不上第二次为正确行为 |
| 5 | 改名：docker 网络 + 容器名 + 镜像标签 | 改完 GLOBAL 8/8 |
| 6 | 改名：MYSQL_USER | 旧用户保留只读 24h |
| 7 | 改名：库名 `sentinel_x` → `aias` | dump/restore + 逐表行数比对 + 回滚脚本 |
| 8 | 迁移 `http_exchange`(3425) | 双写→行数差 0→读切新→旧表只读 7 天 |
| 9 | 迁移 `ai_session`(17) / `crawl_*`(632/448/46) | 逐条哈希比对 |

**不做（用户已确认的产品边界）**：
```text
✗ Java 包名 com.sentinel.sentinel_x 不改
✗ 任意 TCP 隧道 / SOCKS（只做单次协议请求）
✗ 连真实生产环境（全部本地靶场）
✗ 滑块/点选类验证码的自动识别（交真实画面人工）
```

---

## 8. L5 / L6 的替代定义（无真实环境）

| 等级 | 判定（必须全部满足） |
|---|---|
| **L5** | ① `down -v` 后从零跑通 ② 连跑 2 次 evidence hash 等价 ③ ≥1 条负向用例 ④ `acceptance.ps1` 该 stage 全绿 + 自动 signoff JSON |
| **L6** | L5 全部 + ⑤ 盲测（未泄露靶场变体，agent 不知字段名/路径/流程）⑥ 破坏性（kill worker / 断网 30s / 重启容器后能恢复）⑦ 稳定性（同任务 3 次，有效步 ≥90%）⑧ 成本（tokens/step ≤ 基线，先测基线再定阈值）⑨ 跨环境（MySQL 8.0 与 8.4 两套栈都过 ①–④） |

**目标**：15 阶段中 ≥10 到 L5、≥5 到 L6。达不到的写清缺哪个维度、为什么。

---

## 9. 验收标准（逐项可判定，全部要贴命令与输出）

### 9.1 批 1

```text
#1 参数编译
  靶场：auth-lab
  命令：建任务 → 跑 10 步 → 查 task_event
  通过：① tool_call.args 非空率 ≥90%
        ② invalid_args 类证据 = 0
        ③ 证据中出现真实 http_exchange（含 status/headers/body_preview）
        ④ 至少 1 条 compiled_args 事件，能看出参数来源

#2 空参数自愈
  通过：对 6 个带 required 的工具各喂一次空 args →
        每次返回含 hint + available；同工具连续 3 次空参后路由不再选它

#3 回归
  通过：task=0；GLOBAL 8/8；P7 7/7；P12B/C/D 全绿；两次结果一致
```

### 9.2 批 2

```text
多步登录：auth-lab 2 步全部走完，第 2 步字段+验证码图正确出现；
          错码分支给出站点原文且面板不卸载
越权：安全版 → A 打 B 返回 403/404 判"不成立"；
      漏洞版 → A 打 B 返回 200 且含 B 数据判"越权成立"；
      A→B 与 B→A 双向都验
登录态复用：画面登录后直接请求 lab-l2 受保护页 200；重启 worker 后仍 200
```

### 9.3 批 3

```text
按 6 节表格逐条验；每项一个 matrix item，可被 acceptance.ps1 执行
```

### 9.4 批 4

```text
trivy：镜像扫描返回真实 CVE ≥1 条；db 缺失时 degraded + 提示
MCP：内置清单可启用；无 engagement 时调用被拒；事件含 args hash
pivot：POST 跑通 1 次；写方法仍被拒；gopher 单次成功且第二次连不上
改名：docker network ls 显示 aias-net；全栈重启后 GLOBAL 8/8；库名切换后行数逐表一致
迁移：双写行数差 0；ai_session 逐条哈希一致
```

---

## 10. 交付物

```text
① docs/REPORT-<date>-CODE-AUDIT.md          审计报告（阶段 0）
② docs/REPORT-<date>-BATCH-1.md             批 1 交付报告（含证据）
③ docs/REPORT-<date>-BATCH-2..4.md          各批次报告
④ docs/acceptance/matrix.json               新增项全部登记，可被 acceptance.ps1 执行
⑤ docs/SIGNOFF-<date>.md                    L5/L6 签认（含每阶段等级与缺项）
⑥ docs/00-LIMITS-AND-EXCLUSIONS.md          更新已知限制（本轮新增/关闭的）
⑦ docs/00-CURRENT-STATE.md                  更新当前状态
仓库：AIAS（v8-clean）与 AIAS-docker（main）都要提交并 push
```

---

## 11. 执行纪律

```text
① 每个结论必须来自命令输出，不接受"应该/大概/记得"
② 每修一个 bug，必须同时给出"修之前是什么现象"的复现命令
③ 每批次结束跑一次 GLOBAL；不绿不进入下一批
④ 发现自己上一轮修错了，立即在报告里写明，不要悄悄改
⑤ 不确定的地方先写进报告并标注"未验证"，不要猜
⑥ 任务库保持干净：每批结束 task=0（scan_task 演示数据除外）
```

---

## 12. 起点

```text
第一步：读本文件 → 读 docs/00-PLAN.md、00-LIMITS-AND-EXCLUSIONS.md、00-CURRENT-STATE.md
第二步：执行第 2 节代码审计，产出审计报告
第三步：把审计结论贴给用户，等他确认后再进批 1
```
