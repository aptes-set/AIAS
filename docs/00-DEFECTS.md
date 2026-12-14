# AIAS 8.0 当前缺陷清单（2026-12-09，P0 + P1 收口版）

- 口径：**以代码 + 运行态为准**，不以历史文档的“已完成”声明为准
- 规则：[00-RULES.md](00-RULES.md)（P 系列唯一主线，禁止双控制面/旧残留）
- 审计底稿：[archive/2026-12/CP-AUDIT-2026-12-08.md](archive/2026-12/CP-AUDIT-2026-12-08.md)（归档）
- CP 状态：已拆解进 [00-PLAN.md](00-PLAN.md)（原封存结论在 archive/2026-12/CP任务计划现状总结.md）

> 2026-12-08 23:2x 更新：**P0-1 / P0-2 / P0-3 / P0-4 已修复并实测通过**。
> 证据见 [archive/2026-12/P0-DEPLOY-CONTRACT-2026-12-08.md](archive/2026-12/P0-DEPLOY-CONTRACT-2026-12-08.md)。
> 下面是修复后的现状与剩余项。

---

## P0（已全部收口）

| # | 缺陷 | 状态 | 修复方式 | 验收证据 |
|---|---|---|---|---|
| P0-1 | 空 volume 部署启动失败（init.sql 无 `task_*` → Flyway baseline 21 → V22 `Table 'task_event' doesn't exist`） | **已修复** | 删掉 `mysql/init.sql`，MySQL 容器不再建表；schema 唯一来源是 backend Flyway（V1..V25）；admin 由 `AdminAccountInitializer` 在 Flyway 之后自举 | `scripts/verify-fresh-deploy.ps1` 16/16：空库 → Flyway 应用 9 个迁移（V1、V18..V25）→ task_* 9 表 + V22 索引 + admin 可登录 |
| P0-2 | 已删 API 返回 HTTP 200 + `code:50000`，不是 404 | **已修复** | `GlobalExceptionHandler` 新增 `NoResourceFoundException`/`NoHandlerFoundException` → HTTP 404 + `code=40400` + `details.path`；`HttpRequestMethodNotSupportedException` → HTTP 405 + `code=40500` | 单测 `NotFoundContractTest`（5 项）；实栈：`/api/ai/orchestrator/start`、`/api/ai/pentest/start`、`/api/v1/agent/users/1/pentest/start` 均 404 |
| P0-3 | 默认部署缺 engine-tools（nuclei/sqlmap/nikto/protocol_probe 开箱断） | **已修复** | `engine-tools` 并入 `docker-compose.yml`（含 healthcheck + build context），`quickstart.ps1`/`deploy.ps1`/`deploy.sh` 只跑基础 compose 即可；`docker-compose.engine-tools.yml` 降级为空壳兼容旧命令行 | `docker compose config --services` 含 engine-tools；`aias-engine-tools` healthy；从 ai 容器 `GET engine-tools:8081/internal/tool/health` 返回 nuclei/sqlmap/nikto/nmap/trivy/kube-bench |
| P0-4 | init.sql 破坏性（硬编码 `USE aias` + 大量 `DROP TABLE`） | **已修复** | `mysql/init.sql` 与 `mysql/90-admin-user.sh` 直接删除，改为 `mysql/README.md` 说明；同时删除第二条迁移路径 `scripts/apply-migrations.ps1` + `scripts/check-schema-parity.ps1` | `check-no-legacy.ps1` 通过；部署链只剩 Flyway |

补充修复（同一根因）：

```text
quickstart.ps1            MYSQL_DATABASE=sentinel_x → aias（否则空机装出 sentinel_x 库，Flyway 与文档全对不上）
deploy.ps1 / deploy.sh     去掉 6.5/9 的 apply-migrations 调用，改为“Flyway 接管”说明；停止等待列表加 aias-engine-tools
bootstrap.ps1              只跑基础 compose；数据库检查改为 task 表 + flyway_schema_history + admin 自举；backend 探活端口 8080 → 18082
backend AdminAccountInitializer  新类，Flyway 之后自举 admin（ADMIN_PASSWORD_HASH 优先，其次 ADMIN_PASSWORD，都无则随机并提示重置；must_change_password=1）
```

---

---

## B1（2026-12-14）：V1__baseline.sql 把 schema 名写死，非 `aias` 库 + MySQL ≥8.0.16 必炸

**症状**（三条，都是同一个根因）：

```text
# ① 换库名就炸：约束名在同一 schema 内重复
Caused by: java.sql.SQLException: Duplicate check constraint name 'ck_exp_result'.
  Location : db/migration/V1__baseline.sql (Line 857)

# ② 库名对上、但别的库先建过表 → 守卫查的是「aias 里有没有」，于是跳过 ADD COLUMN
Error Code : 1054
Message    : Unknown column 'source' in 'check constraint ck_exch_source expression'

# ③ 校验和变了之后再跑 → 历史库直接 refuses
Caused by: org.flywaydb.core.api.exception.FlywayValidateException:
  Validate failed: Migrations have failed validation
```

**根因**：V1 里 14 处幂等守卫把库名写死成 `'aias'`（`CONSTRAINT_SCHEMA='aias'` 12 处、
`TABLE_SCHEMA='aias'` 2 处）。

- MySQL **8.0.16 起才强制**「同一 schema 内 CHECK 约束名唯一」。写死 `'aias'` 时，在
  `aias_test` / `sentinel_x` 等库上守卫查不到自己的约束 → 重复 ADD → ①。
- `TABLE_SCHEMA='aias'` 更隐蔽：**只要 `aias` 库里已经有那两列**，守卫就判定「已存在」并
  跳过 `ADD COLUMN source`，于是后面引用 `source` 的 CHECK 直接 1054 → ②。
  这正是「先迁过 aias、再迁 aias_test」时才会踩到的顺序依赖。

**修复**：14 处全部改成 `DATABASE()`（当前 schema），语义不变、与库名解耦。
V38 新增的 `information_schema` 探测从一开始就用 `DATABASE()`。

**影响与升级动作**：

- 空库部署（`clean` / 新 volume）：无需动作，直接迁到 V38。
- **已有部署**：V1 的 checksum 变了，必须先
  `flyway repair`（或让 `FlywayConfig` 跑一次 repair），否则 validate 直接拒（③）。
  本次在 `aias` / `aias_test` 两个库上都是 `repair` 后重跑通过的。
- 回归证据：`B1MysqlFlywayIT`（`aias` 与随机 schema 两条路径各跑一遍，22 个迁移 → v38，
  再跑一次 0 个；`asset` 的 `company_id/company_source`、`company_scope` 三个部分唯一键、
  `finding_retests` 的活跃唯一键都逐一断言）；后端全量 324 tests 在 3307 上绿。

**为什么记成缺陷而不是「环境问题」**：写死库名让「空 volume 部署」只在**恰好叫 aias 且
MySQL < 8.0.16** 的组合下成立，而 compose 里库名是 `sentinel_x`——这条链路一直是靠
老版本 MySQL 的宽松行为兜住的，不是靠代码正确。

## P1（2026-12-09 收口：除“旧控制面”外全部修复）

> 本轮修复证据与逐项说明见 [archive/2026-12/P1-FIX-REPORT-2026-12-09.md](archive/2026-12/P1-FIX-REPORT-2026-12-09.md)。
> 归 P10 的部分（旧 `app/agents/**`、旧路由测试、旧表退役、旧品牌）在下表用 **[P10]** 标注。

```text
P1-1  SMB 弱口令静默跳过           已修：impacket 导入写错（compute_lm_hash 不存在）→ 只导
                                   SMBConnection/SMB3；缺依赖时结果带 capability_gap
P1-2  finding 双轨 / UUID 截断      已修：AI finding_create 改走 /api/internal/v1/tasks/{uuid}/tree/finding
                                   → task_finding；V24 放宽 hypothesis_id；confirmed 必须有 evidence
P1-3  tree_update no-op            已修：真实调用 /tree/target、/tree/hypothesis、PATCH 状态，回读树摘要
P1-4  新 task 无超时回收            已修：TaskRuntimeReaperTask（默认 30 分钟 → finalizeExternal → incomplete）
P1-5  runtime 未登记 egress 白名单  已修：每步 with task_targets(task.target + scope.allowed_targets)
P1-6  CP-4/5 检测器无入口          [P10/能力缺口] 归 P12“检测深度补齐”讨论（见 P1 报告 §9）
P1-7  TDG/state_space 无入口       [P10/能力缺口] 同上
P1-8  trivy/kube-bench 未工具化    部分：engine-tools 默认在栈 + k8s 自签名 TLS 已修（tls_verified 标注）；
                                   trivy/kube-bench 工具化与 MCP 接线仍是能力缺口（P12）
P1-9  测试与 CI 口径               部分：浏览器 hooks UnboundLocal、跨平台路径白名单、引擎 pytest 收集、
                                   环境依赖测试显式 skip 已修；AI 全量剩 27 failed 全是旧路由测试，
                                   CI workflow 路径仍 sentinel-x → [P10]
P1-10 备份/回滚脚本旧名            已修：backup-db.ps1 重写、backup-db.sh 读 .env/探测容器、
                                   rollback.sh 快照缺失可读报错、health-check.sh 用 18082
P1-11 authorization_ref 三层不一致  已修：TaskCreateRequest.authorizationRef → task_scope.scope →
                                   TaskView.authorizationRef；缺失只 WARN；V25 补 scan_task 等 8 列
P2-4  reasoner 能力枚举不足         已修：prompt 补全 30+ capability；router 补规则/域/boost；
                                   弱匹配强制补 tool_search/execute_code；domains=["any"] 不再被域过滤
```

新增（本轮发现的同族漂移，已修）：`V25__scan_task_http_exchange_drift.sql`
补齐新装库缺失的 8 列（scan_task 预算/授权 5 列 + http_exchange 3 列）。
另修 AUTH 竞态：改密后同秒重登必 401（JWT iat 秒精度 vs 撤销时间毫秒）。

## P4.5 新发现并已修（2026-12-09）

```text
[已修] worker 6 步硬上限        → 预算=询问用户：超线转 waiting_user + 事件，不 finalize；
                                  用户 resume 追加 chunk 继续；auto_extend/off 可选；
                                  计数落 task_context(V26)，重启可续
[已修] 预算计数不落库           → task_context.steps/seconds_spent/tokens_spent，worker 每步读写
[已修] 沙箱默认不出网           → execute_code 在有任务目标时默认 network=true，
                                  allow_hosts=任务目标+镜像源（不再要求模型显式传参）
[待做] token 记账接 LLM usage   → 当前 tokens_spent 只累加已有值，P5 接 usage 后生效
[待做] 停滞检测/critic/上下文投影 → 随 P5/P12 落地
```

## P2（文档/命名/死代码，归 P10 或随阶段顺手）

```text
P2-1  品牌残留：Docker 网络 sentinel-net、包名 com.sentinel.sentinel_x、
      MYSQL_USER=sentinel、frontend package name sentinel-x-frontend、镜像 tag 7.0、
      index.html “AIAS 7.0” vs AppShell “AIAS 8.0”
P2-2  sentinel_x(39 表) 与 aias(48 表) 同实例并存，备份/回滚/表数口径歧义
      （P0-1 之后新装只有 aias 一套；历史实例仍需 P10 处理）
P2-3  死代码：ai-platform/app/agents/**（67 文件/11,729 行）+ AgentProxyService（23 方法）
      无产品入口；app/llm.py 仍 import app.agents.rate_limiter，启动加载旧包
P2-5  文档：CP 文档已删除/封存；p0 能力台账部分条目反向漂移（如“无 Modbus”实际已有）
```

---

## 与 P 系列的关系（P0 + P1 收口后）

```text
P5 报告/PoC      P0-1/P0-2、P1-2（finding 落 task_finding）、P1-3（tree_update 真落库）已解决 → 可开工
P6 OOB           P0-3、P1-5（egress 白名单）已解决 → 可开工
P7 内网/pivot    P1-5 已解决；P1-8 的 k8s TLS 已修，pivot/tunnel 本体仍是 P7 的活
P8 RAG           独立，但需避开旧 app/knowledge 与 app/agents 混用
P9 前端          P1-10（报告下载）不在本轮范围；P2-1 品牌归 P10
P10 清理         P2-3、P1-9（27 项旧路由测试 + CI 路径）、P2-1、P2-2
P11 验收         P0/P1 门禁已回归；仍需 P10 清完旧路由测试后再全绿
```

下一步建议：**P5（报告/PoC）→ P6（OOB）→ P7 → P8 → P9 → P10 → P11**；
P5 之前不再有硬阻塞。能力缺口（CP-4/5/6/7 的检测深度）建议新开 **P12「检测深度补齐」**，
不要复活 CP。

---

## 2026-12-10 数据操作事故（已收口；规则 R6 由此新增）

| 项 | 内容 |
|---|---|
| 编号 | INC-20261210-01 |
| 严重度 | 中（不可恢复的测试数据丢失；业务数据未受影响） |
| 状态 | 已收口（规则 + 工具 + 教学材料已落地） |

**现象**

清理"孤儿证据"时执行了：

```sql
DELETE FROM aias.task_evidence
 WHERE task_id NOT IN (SELECT id FROM aias.task)
   AND payload->>'$.data.url' IS NOT NULL;      -- ← 错在这里
```

MySQL 的 `->>` 对 **JSON null** 返回的是**字符串 `'null'`**（不是 SQL NULL），
所以 `IS NOT NULL` 恒真。本意是"只删这几轮产生的、带 url 的新行"，
实际把所有 `data.url` 为 JSON null 的旧行也一起命中了。

**影响**

```text
task_evidence  147 → 23   （删除 124 行；其中 http_request 75 行，其余为带 data.url 键的旧行）
task / scan_task / auth_session / http_exchange / vulnerability 等业务表：未受影响
被删行全部是孤儿（task=0），不参与任何产品逻辑，也不在 G-06 判据内
```

**不可恢复原因**

`AIAS-docker/backups/aias_20261209_003624.sql.gz` 的生成时间（12-09 00:36）
早于这批证据的产生时间（12-09 15:43 起），备份里本就没有这些行，无法回滚。

**为何可接受**

- 这批行的统计结论已固化在提交 `49b3f94`：审计报告正文 + `docs/evidence/audit-20261210/`
  下 13 份原始输出，报告结论不依赖这些行继续存在；
- 它们是孤儿数据，删前删后都不影响产品行为、门禁判定与验收结论；
- 业务表与演示数据（`scan_task=1`）完好。

**后续规则（强制）**

见 `docs/00-RULES.md` **R6 数据删除三步法**：

```text
① SELECT COUNT(*) 预检 → ② 命令+输出落盘 docs/evidence/ → ③ 才允许 DELETE
禁止直接 DELETE ... WHERE <JSON 谓词>；JSON 列一律用 json_type() 判类型
```

工具：`scripts/db-safe-delete.ps1`（默认只预检；执行需 `-Execute -ExpectCount N` 且与预检一致）。
教学材料（正确/错误谓词对照实测）见 `docs/REPORT-2026-12-10-PRE-1B.md` §1.3 与
`docs/evidence/audit-20261210/q3-json-null-predicate.txt`。

---

## P 系列收口会话（2026-12-10）新登记缺陷

| 编号 | 严重度 | 现象（可复现） | 根因 | 状态 |
|---|---|---|---|---|
| DEF-01 | 高（能力谎报） | `python scripts/e2e/verify_byok.py --case 4` → 改前 `[DEGRADED] got=state=running`，改后 `[PASS] got=state=stopped,events=[...,'llm_credentials_invalid',...]`；`--all` → `SUMMARY cases=4 failed=0` | reasoner 把 provider 401 吞掉并回落确定性帧，异常冒不到 worker；worker 的 except 只记日志 | **关闭（2026-12-10）**：新增 `app/runtime/llm_errors.py`（`LLMCredentialsInvalid` + `is_credentials_error`），reasoner 对凭据类错误改为抛出，worker 交还用户（状态机拒绝 waiting_user 时退化成 finalize 明确失败）；单测 14 passed，L5 四关 signoff `BYOK-l5-20261210_221722.json` |
| DEF-02 | 中（工具入口不可达） | `pivot_exec(mode="proto")` 从工具入口报参数不存在（能力只在 `runtime.pivot.exec_channel` 上） | `app/agent/pivot_tools.py` 没转发 mode/proto/body | 已修（本轮补 12 行转发 + `mode=proto` 不再要求 channel_id） |
| DEF-03 | 低（元数据缺失） | agent 工具的 `container_image_scan` 结果里没有 `db_age_days` / `warning` | 没调用 `trivy_db.decorate()` | 已修 |
| DEF-04 | 中（假阳性风险） | 判定器首版在"字节完全相同"时把 alice 读自己的资源误判成 confirmed | 只比较响应差异，缺"B 的身份出现在 A 的响应里"这一条 | 已修（DECISIONS D-007），并有 false-positive guard 条目 AUTHZ-05 |
| DEF-05 | 中（测试假绿风险） | httpx cookie jar 是 host 级不是 port 级：同一 client 上两个端口的 sid 会互相覆盖 | 测试脚本共用 client | 已修（登录/探测各用一次性 client），LAB-IDOR-03 实测 401/401/own=200 |

### 复现命令（"修之前"的证据）

```text
DEF-01  python scripts/e2e/verify_byok.py --all          # 输出 [DEGRADED] BYOK-04
DEF-02  python -m pytest tests/test_pivot_post.py -q     # 修前：参数 schema 里没有 mode/proto
DEF-04  python scripts/e2e/verify_authz.py --case 5      # 修前：guard=own_resource:confirmed
DEF-05  python scripts/e2e/verify_lab_idor.py --case 3   # 修前：200/401/own=401
```
