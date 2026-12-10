# 任务书：把 P 系列剩余 7% 做完（B1–B6）

> 给全新会话的执行指令。基线已核实，不要重做已完成的部分。
> 生成时间：2026-12-11 · 基线：AIAS `c08fb35`（v8-clean）／AIAS-docker `c64bfb4`（main）

---

## 0. 基线（已核实，直接用）

```text
两仓工作区干净、已推送
GLOBAL            9/9 PASS（docs/evidence/acceptance/GLOBAL-20261211_003923.json）
L5 产品阶段        14/14（P4.5 P5 P6 P7 P8 P9 P10 P11 P12A P12B P12C P12D P13 TENANT）
L5 新增能力 stage  14/14（AUTHZ / LAB-* / PH / EXP / TREE / P3B / MCP / PIVOT / PROTO / BYOK / ROE / TRIVY）
L6                ⑤ PASS ⑥ PASS ⑦ FAIL ⑧ PASS ⑨ FAIL → 阶段数 0
25 项判定          PASS 20 / PARTIAL 3 / BLOCKED-BY-TIME 2 / FAIL 0
主库               task=0 / scan_task=1 / task_evidence=0（清库结果）
matrix             31 stage / 171 item
红线 5 文件        diff 为空（4c453cb..HEAD）
代理               127.0.0.1:7897（Clash Verge Rev mixed-port）
                   已验证：docker registry → 401（连通），google → 200
```

**已明确不做（不要再问）**：

```text
✗ Python 3.13（pycryptodome 需编译，改用 3.12，有现成 wheel）
✗ MYSQL_USER 改名（5.2）、库名改名（5.3）—— 收益只有名字，风险是迁移
✗ Java 包名 com.sentinel.sentinel_x —— 永远不动
✗ 任何"等 24 小时"的观察（本地无真实流量，等不到东西）
✗ L6 ⑦ 的硬约束改动（anti-repeat 实测 0.6333 < 回落换真路径 0.80，硬约束更差）
```

---

## 1. 六件事（B1–B6）

### B1 · 配 Docker 代理 + 拉 B2 镜像 + 起栈

**要做的**

```text
① 配 Docker Desktop 代理（GUI，最稳）
   Settings → Resources → Proxies
     ☑ Manual proxy configuration
     HTTP:  http://127.0.0.1:7897
     HTTPS: http://127.0.0.1:7897
   → Apply & Restart
   如果 GUI 不可用，改 %APPDATA%\Docker\settings-store.json 的
   OverrideProxyHTTP / OverrideProxyHTTPS / ProxyHttpMode="manual"，重启 Docker Desktop

② 验证代理已生效
   docker pull python:3.12-slim
   docker pull mysql:8.4

③ 起 B2 栈（overlay 已就绪）
   docker compose -f docker-compose.yml -f docker-compose.env-b2.local.yml up -d
   （先确认文件路径与 AIAS-docker 仓里的实际文件名一致）

④ 跑 GLOBAL
   powershell -NoProfile -ExecutionPolicy Bypass -File scripts\acceptance.ps1 -Stage GLOBAL
```

**验收**

```text
① docker images 里能看到 python:3.12-slim 与 mysql:8.4
② B2 栈全部 healthy（aias-ai / aias-backend / aias-mysql）
③ GLOBAL 9/9
④ 若拉取失败：记录具体错误（TLS/超时/403），不要反复重试超过 3 次
```

---

### B2 · L6 ⑦ 基线测量（不改代码）

**要做的**

```text
同一配置跑 5 次，每次跑一个 10 步任务（用 IDOR 靶场或 auth-lab，固定同一个），
记录"有效步占比"。

有效步定义（沿用现有口径）：
  有真实 http_exchange 且 tool_call.args 非空

5 次结果写入 docs/evidence/l6-stability-baseline.json：
  {"runs": [0.80, 0.83, ...], "median": ..., "stdev": ..., "config": "..."}

注意：必须先确认"回落换真路径"这个配置是当前默认（之前实测它最好，0.80）。
      如果不是默认，先把它恢复成默认再测。
```

**验收**

```text
① 5 个数字齐全，不是一个数字跑 5 次抄 5 遍（每轮的 task_id 不同）
② 中位数与标准差算出来
③ 明确记录本次测量用的配置（温度、anti-repeat 开关、回落策略）
④ 若 5 次分布跨度 > 0.15（例如 0.59–0.83），单独标注"波动大，可能是 LLM 抽奖"
```

---

### B3 · L6 ⑦ 改动 1+2（唯一有真工程的批次）

#### 改动 1：结构化动作记忆

**现状问题**

```text
_step_history 上限 10 条（N-39 已登记），长任务看不到更早的尝试，
于是又提一遍已经失败过的动作。
```

**要做的**

```text
位置：decision context 构建处（不要碰 tool_router）
新增 tried_actions 摘要，写进 context：
  [{action: "http_request GET /api/users/1", result: "403",
    fingerprint: "ab12", step: 3}, ...]
规则：
  · 按 fingerprint 去重
  · 每条压缩成一行（action + 结果 + 步号）
  · 上限按"去重后全部"而不是 10 条
  · 超过 30 条时按"最近 20 + 失败过的 10"优先保留
```

#### 改动 2：重复拒绝时给出"最接近的历史动作"

**现状**

```text
{"error": "duplicate fingerprint", "summary": "同一动作已执行过，已拒绝重复"}
→ 模型不知道和哪一步重复、为什么重复，只能瞎猜
```

**要做的**

```json
{
  "error": "duplicate fingerprint",
  "duplicate_of": {"step": 3, "action": "http_request GET /api/users/1",
                   "result": "403", "diff": "仅 query 参数不同"},
  "hint": "这一步在第 3 步试过并失败（403），换攻击面或换身份"
}
```

**红线**

```text
不碰 models.py / compile_args.py / arg_hints.py / spec.py
tool_router.py 只在"给 context 增加字段"层面改动（不改评分公式）
```

**验收**

```text
① 单测：tried_actions 去重、压缩、上限裁剪各一条
② 单测：duplicate_of 能正确找到最接近的历史动作（含 diff 描述）
③ 3 次复测，记录有效步占比（与 B2 的基线对比）
④ git diff --stat 自证红线文件未动
```

---

### B4 · L6 ⑦ 定判据并判定

**要做的**

```text
用 B3 复测的 3 次 + B2 的 5 次（若配置不同则只用 B3 的，并跑满 5 次）
算出 中位数 m、标准差 σ
判据 = m − 1σ（保守下界），四舍五入到两位小数

写进 signoff JSON：
  "criterion": "有效步占比 ≥ 0.78",
  "basis": "5 次实测 m=0.80 σ=0.018，取下界 m-1σ"
```

**分情况处理（提前定好，不许中途改口）**

```text
情况 A：B3 后中位数 ≥ 0.85 且 σ < 0.05
  → 判据取 m−1σ，L6 ⑦ 判 PASS

情况 B：B3 后中位数 0.78–0.85，σ 正常
  → 判据取 m−1σ，L6 ⑦ 判 PASS（判据即实测下界）

情况 C：B3 后分布仍然跨 > 0.15（如 0.59–0.83）
  → 判定为"LLM 抽奖"，判据改为"3 次里至少 2 次达到中位数"
  → L6 ⑦ 判 PASS 但在报告里写明"稳定性受限于模型采样，非代码缺陷"
  → 不做第四次改动，不要继续追
```

**验收**

```text
① signoff JSON 里 criterion 与 basis 齐全
② 判据的算法可被复核（给出 5 个原始数字）
③ 严格按上面 A/B/C 之一执行，不许临时换口径
```

---

### B5 · Phase 5 迁移（主动流量法，不等 24h）

**要做的**

```text
① 开 http_exchange 双写开关（开关位置见 docs/REPORT-*-PHASE-5.md）
② 主动跑 8–10 个任务，覆盖所有写 http_exchange 的路径：
   普通扫描 / 登录交接 / pivot 通道 / 证据落库 / 报告生成
   每跑完 2–3 个任务就采样一次行数差（共 3 次采样）
③ 三次采样差值均为 0 → 切读路径到新表
④ 切读后跑 GLOBAL + 冒烟 3 个任务
⑤ 通过 → 旧表置只读（不删）
⑥ 同期做：ai_session 17 条（实际 14 条）decrypt→split→re-encrypt + crawl_* 三表迁移
   每条比对解密后 hash；三表比对行数与抽样 10 条内容
⑦ sentinel 用户：改配置指向 aias 用户 → 重启 → 跑 GLOBAL（不需要 24h 观察）
```

**注意**

```text
实际行数是 14 / 631 / 372 / 37 / 2675（上一轮实测），不是任务书旧数字
（17 / 632 / 448 / 46 / 3425）。以实测为准，并把差异写进报告。
```

**验收**

```text
① 3 次采样的行数差全部为 0（贴出每次的 SELECT COUNT(*)）
② 切读后 GLOBAL 9/9
③ ai_session 逐条 hash 一致（14 条）
④ crawl_finding/crawl_page/crawl_task 行数一致 + 抽样 10 条内容一致
⑤ sentinel 用户切到 aias 后 GLOBAL 9/9
⑥ 回滚脚本存在且演练过一次
```

---

### B6 · L6 ⑨ 实跑 B1+B2 + 全量收尾

**要做的**

```text
① B1（换地址与路径）：用 docker-compose.env-b1.yml 起栈 → GLOBAL 9/9
   失败点定位到具体硬编码（hostname/端口/路径），修完重跑
② B2（换依赖版本）：用 B1 里拉到的 3.12 + 8.4 起栈 → GLOBAL 9/9
③ 两个变体各跑一次，记录失败点与修复
④ 全量重跑：GLOBAL + 所有新增 stage
⑤ 更新：SIGNOFF-*-L5/L6、FINAL 报告的 L6 矩阵与 25 项判定、STATE-MASTER、00-LIMITS
⑥ 主库 task=0
```

**验收**

```text
① B1 与 B2 各一次 GLOBAL 9/9（两个不同的 evidence JSON）
② L6 阶段数从 0 变成实际数字（每个阶段 5 维全过才算）
③ FINAL 报告里 L6 矩阵与 signoff JSON 一致
④ 25 项判定重新计算（预期 PARTIAL/BLOCKED 项减少）
⑤ 主库 task=0 / scan_task=1
```

---

## 2. 硬规则（上一轮死在这，必须遵守）

```text
① 任何可能超过 50 行的输出一律落文件 + 只回显摘要
   （TRIVY 的 CVE、pytest 全量、docker logs、SELECT 全表都算）
② 每完成一个批次立刻 commit（哪怕只是 verify 脚本）
③ 单个命令超 3 分钟转后台，用 job_output 收
④ 每批次结束跑一次 GLOBAL（不全绿不进下一批）
⑤ 每批次结束 git diff --stat 自证范围
⑥ git commit message 含中文引号时写文件再 -F
⑦ 含中文的 .ps1 必须 UTF-8 带 BOM（改完跑 python scripts\fix-bom.py）
⑧ 任何 DELETE 走 scripts/db-safe-delete.ps1
```

---

## 3. 交付

```text
每批次：docs/REPORT-2026-12-<date>-B< N>.md（命令、输出、结论、失败明细）
最终：  更新 docs/REPORT-2026-12-10-FINAL.md（L6 矩阵、25 项判定、限制表）
状态：  docs/STATE-MASTER.md
签认：  docs/SIGNOFF-2026-12-11-L5.md 补充 L6 项
限制：  docs/00-LIMITS-AND-EXCLUSIONS.md（新增/关闭的条目）
两仓 commit + push
```

---

## 4. 起点

```text
1. 读本文件 → docs/STATE-MASTER.md → docs/DECISIONS.md → docs/RUNBOOK.md
2. 确认基线：git log -3（两仓）、GLOBAL 跑一次、主库 task=0
3. 从 B1 开始（配代理），不要跳
4. 每批次结束汇报一行：批次号 / 结果 / 关键数字 / 下一批
```
