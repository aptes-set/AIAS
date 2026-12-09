# P 系列收口 · 验收文档与验收标准

> 配套任务书：`docs/PROMPT-NEXT-SESSION-2026-12-10-P-BATCH-1-4.md`
> 本文档是**判定依据**：怎么验、验到什么算通过、失败怎么记。
> 基线：AIAS `7ea95ad` / AIAS-docker `87c5ee5` · 2026-12-10

---

## 第一部分 · 验收流程

### 1.1 谁能验

```text
执行者：新会话（AI）+ 用户（抽检）
门禁脚本：scripts/acceptance.ps1（唯一权威）
证据目录：docs/evidence/acceptance/<STAGE>-<timestamp>.json
```

**规则：任何结论只认 `acceptance.ps1` 的输出。** 执行者的自述、截图、日志片段都只是补充，不能当通过依据。

### 1.2 一次完整验收的步骤

```text
① 干净起栈
   cd D:\projects\AIAS-docker
   docker compose down -v
   docker compose up -d --build
   docker compose -f docker-compose.browser.yml up -d --build   # noVNC + helper
   等待 aias-backend / aias-ai / aias-browser-browser-handoff-1 全部 healthy

② 清库（G-06 要求）
   DELETE FROM task / task_event / task_transition / task_scope / task_context
   保留 scan_task（RESTORE 演示数据）

③ 跑门禁
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Only GLOBAL
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Only P7
   ...（按批次）

④ 记录
   把每次运行的 JSON 落到 docs/evidence/acceptance/
   两次运行结果一致才算"可复现"（见 1.4）

⑤ 出报告
   docs/REPORT-<date>-BATCH-N.md，含命令、输出、结论、失败项
```

### 1.3 单条目判定

每个 matrix item 只允许三种结论：

| 结论 | 含义 | 记录要求 |
|---|---|---|
| **PASS** | `exit=0` 且 `expect.contains` 全部命中 | 贴 JSON 片段 |
| **FAIL** | 上述任一不满足 | 贴完整 stderr + 复现命令 |
| **DEGRADED** | 环境不具备（如漏洞库缺失），功能显式降级且不假装成功 | 必须同时有"降级证据"（`error=tool_degraded` 等） |

**DEGRADED 不算 PASS。** 报告里必须单列，且注明"缺什么才能变 PASS"。

### 1.4 "可复现"的判定

```text
同一 stage 连跑 2 次，两次 JSON 满足：
  ① 通过的 item id 集合完全一致
  ② failed 数量一致
  ③ evidence 里的 payload hash 一致（允许 timestamp / 端口 / 随机 id 差异）
不满足 → 记为 FLAKY，单独列出，不算通过
```

### 1.5 证据强度分级（引用报告时用）

| 级别 | 定义 | 可用于 |
|---|---|---|
| **E1** | `acceptance.ps1` 输出 JSON | 判定 PASS/FAIL |
| **E2** | 容器内直连命令输出（带命令原文） | 支撑 E1，说明机制 |
| **E3** | 代码位置 + 行号 | 解释原因 |
| **E4** | 截图 / 前端观测 | 仅辅助，不作判定 |

---

## 第二部分 · 验收标准（逐项）

### 2.1 批 1 · 阻断性

#### #1 意图 → 参数编译

| 项 | 内容 |
|---|---|
| 靶场 | `auth-lab`（`http://host.docker.internal:18082/auth-lab/login`） |
| 操作 | 建 auto 任务 → 让它跑满 10 步 |
| 必达 1 | `task_event` 里 `tool_call` 的 `args` **非空率 ≥ 90%**（10 步里至少 9 步有参数） |
| 必达 2 | `task_evidence.summary` 里出现 `invalid_args` 的条数 **= 0** |
| 必达 3 | 至少 3 条证据是 `http_exchange` 且含 `status` + `headers` + `body_preview` |
| 必达 4 | 至少 1 条 `compiled_args` 事件，能看出参数来源（from_hint / from_next_action / from_target） |
| 反例 | 若 10 步里 `args` 仍大量为 `{}` → FAIL，不许用"模型不稳定"解释 |

#### #2 空参数自愈 + 报错引导

| 项 | 内容 |
|---|---|
| 样本 | `js_api_extract`、`pivot_exec`、`upload_bypass_probe`、`lfi_traversal_probe`、`deserialize_probe`、`graphql_schema_dump`（6 个带 required 的工具） |
| 必达 1 | 每个工具喂空 args，返回体必须同时含 `hint`（该填什么，带示例）与 `available`（上一步可复用的 url/session/token） |
| 必达 2 | 同一工具连续 3 次空参 → 该任务内 `tool_route` 不再选它，并写 `tool_disabled_for_task` 事件 |
| 必达 3 | 不允许出现 `ok:false` + `data:{}` 这种"什么都不说"的返回 |

#### #3 回归重跑

| 项 | 内容 |
|---|---|
| 前置 | 主库 `task=0`（`scan_task` 除外） |
| 必达 1 | `GLOBAL` **8/8** |
| 必达 2 | `P7` **7/7** |
| 必达 3 | `P12B` / `P12C` / `P12D` 全绿（failed=0） |
| 必达 4 | 连跑 2 次，通过的 item 集合一致（见 1.4） |
| 反例 | 任一项红 → 批 1 不通过，不允许进入批 2 |

### 2.2 批 2 · 能力

#### #4 多步登录

| 项 | 内容 |
|---|---|
| 靶场 | `auth-lab`（2 步：账号密码 → 邮箱码 + 图形码 + 安全问题） |
| 必达 1 | 第 1 步提交后，面板**自动**出现第 2 步字段与验证码图（不需手动点重置） |
| 必达 2 | `task_event` 出现 `auth_step` 且 payload 带第 2 步的 `fields`（含 captcha） |
| 必达 3 | 错码提交 → 面板显示站点原文（`site_message`），且**面板不卸载** |
| 必达 4 | 正确完成后 `login_finished` 事件存在且 `resumed=true` |
| 反例 | 第 2 步字段靠人工点"刷新表单"才出现 → 记为部分通过，不算 PASS |

#### #5 越权多会话

| 项 | 内容 |
|---|---|
| 靶场 | 新建 IDOR 靶场（安全版 / 漏洞版可切换） |
| 必达 1 | 能同时持有 2 个 session（`screen-login-alice`、`screen-login-bob`），互不覆盖 |
| 必达 2 | 安全版：A 的 session 请求 B 的资源 → **403/404**，判定输出"不成立" |
| 必达 3 | 漏洞版：A 的 session 请求 B 的资源 → **200 且响应含 B 的数据**，判定输出"越权成立"，附对比表 |
| 必达 4 | 双向都验（A→B、B→A），两个方向结论一致 |
| 必达 5 | 会话数上限生效（超 4 个时拒绝并提示） |
| 反例 | 只验一个方向 → 不算 PASS（误判风险） |

#### #6 登录态自动复用

| 项 | 内容 |
|---|---|
| 靶场 | `/lab-l2`（登录后才有 flag 页） |
| 必达 1 | 画面登录完成 → 不切会话直接 `http_request` 受保护页 → **200** |
| 必达 2 | `docker restart aias-ai` 后再请求 → 仍 **200**（内存恢复） |
| 必达 3 | `docker restart aias-browser-browser-handoff-1` 后取 cookie → **非空**（storage_state） |
| 必达 4 | cookie 不跨域污染：目标为 A 域时，落库 session 里不含 B 域 cookie |

### 2.3 批 3 · 原计划缺口

| # | 项 | 必达标准 | 反例 |
|---|---|---|---|
| 7 | IDOR 判定器 | 安全/水平/垂直 3 组样本判对 **3/3**，输出含 evidence id + 对比表 | 判对 2/3 → FAIL |
| 8 | 业务逻辑 | 3 类缺陷（价格篡改/负数量/跳步）检出 **≥2/3**，正常流程**零误报** | 有误报 → FAIL |
| 9 | 占位符解析 | `{{token}}`/`{{session}}`/`{{step1.id}}` 三种正确替换；未定义引用显式报错 | 未定义时静默替换为空 → FAIL |
| 10 | flag 探测 | 登录后 **3 步内**找到靶场 flag；失败时输出已探测位置清单（≥5 项） | 只报"没找到" → FAIL |
| 11 | 源码审计 | 3 个预置项目命中 **≥2/3 类**，误报 ≤1，输出 `文件:行` | 只说"有漏洞"无位置 → FAIL |
| 12 | phar hunter | 生成可执行 phar 且被靶场触发；无上传点时明确返回原因 | 生成但靶场没触发 → FAIL |
| 13 | 命令注入 hunter | 回显型 + 盲型（外带）各命中 1 次，误报 0 | 只有回显型 → 部分通过 |
| 14 | 结论回注 | 10 步扫描后 `task_tree` 里 ≥1 条边由结论生成（非预置）且被后续引用 | 边存在但无引用 → 部分通过 |
| 15 | ROE 补齐 | PoC replay 超 scope → 拒（layer=roe）；工具直连无 engagement → 拒 | 只拒其一 → 部分通过 |
| 16 | L5/L6 | 15 阶段 **≥10 到 L5、≥5 到 L6**；未达标的写清缺哪维度 | 只靠自述 → FAIL |

### 2.4 批 4 · 工程收尾

| # | 项 | 必达标准 |
|---|---|---|
| 17 | trivy-db | 镜像扫描返回**真实 CVE ≥1 条**；db 缺失/过期 → `degraded` + 明确提示；**禁止静默返回 0 漏洞** |
| 18 | MCP | ① 内置清单可一键启用 ② 无 engagement 时调用被拒 ③ 每次调用写 `task_event` 含 `args_hash` |
| 19 | pivot POST | POST 跑通 1 次（靶场回显）；写方法（DELETE/PUT 等）默认仍被拒（保留原负向用例） |
| 20 | pivot 第 2 层 | SSRF→Redis 单次 gopher 写入成功；MySQL 任意文件读到靶场已知文件；**第二次连不上**（不建隧道）为正确行为 |
| 21 | 改名（网络/容器/标签） | `docker network ls` 显示 `aias-net`；容器名 `aias-*`；全栈重启后 GLOBAL **8/8** |
| 22 | 改名（MYSQL_USER） | 新用户 `aias` 全权限；旧用户保留只读 24h；应用切连接串后 GLOBAL **8/8** |
| 23 | 改名（库名） | dump/restore 到 `aias`；**逐表行数一致**（脚本比对）；回滚脚本就绪；切换后 GLOBAL **8/8** |
| 24 | 迁移 http_exchange | 双写开 → 新旧行数差 **=0** → 读切新表 → 旧表只读 7 天 |
| 25 | 迁移 ai_session/crawl_* | 17 条 decrypt→split→re-encrypt 后**逐条哈希比对**；crawl_* 三表行数一致 + 抽样 10 条内容一致 |

### 2.5 L5 / L6 升级判定

| 等级 | 必达（全部满足） |
|---|---|
| **L5** | ① `down -v` 后从零跑通 ② 连跑 2 次 evidence hash 等价 ③ ≥1 条负向用例 ④ 该 stage 在 `acceptance.ps1` 全绿 + 自动 signoff JSON |
| **L6** | L5 全部 **+** ⑤ 盲测（未泄露靶场变体）⑥ 破坏性（kill worker / 断网 30s / 重启容器后恢复）⑦ 稳定性（同任务 3 次，有效步 ≥90%）⑧ 成本（tokens/step ≤ 基线，先测基线）⑨ 跨环境（MySQL 8.0 与 8.4 两套栈都过 ①–④） |

**达到率要求**：15 阶段中 ≥10 到 L5、≥5 到 L6。未达标项必须在 `SIGNOFF` 里写：缺哪个维度、为什么、需要什么条件才能补。

---

## 第三部分 · 报告模板

每批次产出一份 `docs/REPORT-<date>-BATCH-N.md`：

```markdown
# 批 N 交付报告 · <date>

## 结论
通过 X / 失败 Y / 降级 Z（合计 N 项）

## 门禁输出
| stage | 结果 | JSON 路径 |
|---|---|---|
| GLOBAL | 8/8 | docs/evidence/acceptance/GLOBAL-<ts>.json |

## 逐项判定
| # | 项 | 结论 | 证据（E1/E2） | 备注 |
|---|---|---|---|---|

## 失败与降级明细
（每项：现象 / 复现命令 / 根因 / 是否已修 / 下次如何验）

## 与上一批的差异
（哪些之前红现在绿，哪些新引入）

## 遗留
（未做的、需要用户决定的、需要真实环境的）
```

---

## 第四部分 · 一票否决项

出现以下任一条，**整批不通过**，不许进入下一批：

```text
① acceptance.ps1 的任一 stage 有 FAIL（GLOBAL 不绿）
② 主库 task≠0（scan_task 除外）
③ 用"应该/大概/记得/上次是绿的"代替命令输出
④ DEGRADED 被写成 PASS
⑤ 自述修复但拿不出"修之前"的复现证据
⑥ 把负向用例改成正向来凑绿
⑦ 删除或跳过 matrix 条目而不写明原因
```

---

## 第五部分 · 用户的最终验收口径（本次已确认）

```text
① 真实环境不考虑，全部本地靶场
② 真人签字可用"自动 signoff + 抽检"替代（L5 即可接受）
③ L6 尽力做，达不到的写清缺什么
④ 推理能力（参数编译）是重中之重，它不成立则其余无意义
⑤ 越权（多会话）与多步登录必须在批 2 内落地
```
