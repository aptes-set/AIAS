# P1 代码审计日志

> 约定（你要求的"每阶段做完审计"）：每个 Step 结束后，把**审计发现**记在这里，
> 分三类：**已修**（当轮改掉）、**待修**（记入下一 Step）、**已确认无问题**（说明为什么）。
> 审计只看自己这一轮动过的东西 + 它影响到的调用链，不做全仓扫描（那会产生噪音）。

---

## Step 0 · 执行内核解耦（2026-10-30）

### 已修

| # | 发现 | 影响 | 修法 |
|---|---|---|---|
| A0-1 | `registry.ensure_builtins()` 在 import 失败时仍把 `_BUILTINS_LOADED` 置 True | 之后所有工具都返回 `unknown tool`，且**无法自愈**，排查极难 | except 分支里复位标记 |
| A0-2 | 策略链对**所有**策略异常都 fail-open | 一个 scope/approval 策略的 bug 会让治理"静默全放行"——比没有治理更危险 | 增加 `Policy.fail_closed`：Scope/Approval 为 True（拒绝），Budget/Egress 为 False（放行）；新增两个测试钉死 |
| A0-3 | `captcha_submit` 被我在 P0 盘点里误判为"注册未实现" | 文档误导 | 实测澄清：它不在 `ALL_TOOLS`，是死代码；已改文档并加守护测试 |

### 待修（记入 Step 2/3）

| # | 发现 | 影响 | 计划 |
|---|---|---|---|
| A0-4 | 工具被策略挂起时返回 `{"pending_approval": ...}`，但 `ExploitAgent` 会把它当普通观测喂回 LLM | 打开审批后，LLM 会看到"pending_approval"并可能换工具绕开，而不是等待 | Step 3 让编排器识别该字段：暂停分支 + emit `approval_required` 事件 |
| A0-5 | `executor.py` 的 `TOOL_NAMES` import 已不再使用（只在注释里提到） | 死 import | 保留（外部可能 `from app.agent.executor import TOOL_NAMES`），Step 2 加注释说明 |

### 已确认无问题

- `execute_tool` 三条错误路径（unknown / not implemented / exception）逐字与重构前一致，有测试；
- 22 个 spec 与 handler 一一对应，`_extra` 参数顺序固定为 `(user_id, task_id)`，与旧 dispatcher 签名一致；
- kernel 不 import executor（单向依赖），懒加载用 flag 防重入。

---

## Step 1 · V9 迁移 + 攻击目录 + 一键部署（2026-10-30）

### 已修

| # | 发现 | 影响 | 修法 |
|---|---|---|---|
| A1-1 | **V6 迁移脚本从未被执行成功**：每个 `CREATE TABLE` 分支末尾转义引号是 4 个（应为 3 个），`@ddl` 字符串未闭合 | 任何人做 V1→V6 升级都会在第一条语句失败；因为新装走 `init.sql`，这个 bug 潜伏至今 | 用 `init.sql` 的权威 DDL 重写 V6 为 `CREATE TABLE IF NOT EXISTS`（不再拼动态 SQL），并在文件头写明原因 |
| A1-2 | `init.sql` **没有 ai_models 种子** | 全新部署的"模型配置"页是空的，用户选不到任何模型 | 追加 5 条种子（与线上一致）+ `ON DUPLICATE KEY UPDATE` |
| A1-3 | `init.sql` 没有 `schema_migrations` 记录 | 新装后跑 `apply-migrations.ps1` 会把 V2–V8 再执行一遍（虽幂等但慢且噪音） | 追加 V2–V8 基线登记 |
| A1-4 | `has_secret` 在谓词目录里声称"由 http.read_file/cmd.exec 产出"，但原语 effects 里没有它 | 谓词图与代码不一致，P3 搜索会找不到产出者 | 引入 `origins` 概念：`has_secret` 标为 `grounding`（从内容读出来），`produced_by` 改为**由原语推导**，不再手写 |
| A1-5 | 原语前置参数与谓词签名不完全一致（`can_control_input` 只绑 `kind`，谓词有 `where`+`kind`） | 测试失败，也说明"前置是模式、后果是事实"没定义清楚 | 明确规则并写进测试：**前置允许部分绑定（子集），后果必须完整（全等）** |
| A1-6 | `edit` 工具会**去掉 .ps1 的 UTF-8 BOM** | 改完 `deploy.ps1` 后 PowerShell 5.1 会解析中文失败（本项目已知坑） | 改完立即补 BOM，并用 `Parser::ParseFile` 验证语法；已写进本文档 |
| A1-10 | **新装库比运行库少 3 个列、少 1 个索引、1 个默认值不同**：`vulnerability.task_id`、`expert_analysis.ai_reference`、`expert_analysis.ai_diff`、`idx_vuln_task`、`vuln_evidence.evidence_type` 默认值 | **全新部署上任何查询 vulnerability / expert_analysis 的接口都会 "Unknown column"**；老环境完全正常，所以很难发现 | 新增 `V10__schema_drift_fix.sql`（幂等补齐）+ 同步 `init.sql`；新增 `scripts/check-schema-parity.ps1` 做"运行库 vs 新装"结构与索引全量比对 |
| A1-11 | 结构比对脚本自身有 bug：只等"能连上"就比对，而 entrypoint 还在跑 init.sql | 首次跑出"整库都缺"的假差异 | 改为等"表数连续两次不变且 ≥30"；已在脚本注释里写明原因 |

### 待修（记入 Step 2）

| # | 发现 | 影响 | 计划 |
|---|---|---|---|
| A1-7 | `init.sql` 与 `V8` 的中文注释是**双重编码乱码**（`å…³è”` / `鐢?`），会写进库表 COMMENT | 审计/交接时读不懂；不影响功能 | 单独一次"注释修复"提交（需要逐行解码验证，不与 V9 混在一起） |
| A1-8 | `init.sql` 里 `DROP TABLE IF EXISTS ai_models` 等语句在**存量库**上误跑会丢数据 | 只影响"拿 init.sql 手工怼存量库"的人 | `apply-migrations.ps1` 只跑 migration/，不跑 init.sql；文档标注"init.sql 仅用于空库" |
| A1-9 | `attack_state` 的 CHECK 约束在 V9 里被 drop-then-add；若 ADD 失败，表会**短暂无约束** | 极端情况下的数据完整性缺口 | 迁移在事务外层执行（MySQL DDL 隐式提交），Step 2 加迁移后校验脚本：断言约束存在且含 primitive |

### 已确认无问题

- `apply-migrations.ps1`：口令走 `MYSQL_PWD`（不进命令行）；`DryRun` 只列不执行；已登记版本跳过；脚本缺失版本会告警但不阻断；
- 迁移可重复执行：V2–V9 在存量库上**连跑两遍**通过（V9 连跑三遍）；
- 新装演练：用 `mysql:8.0` 空库挂载 `init.sql` 启动 → 38 表 / 20 谓词 / 12 原语 / 5 模型 / 8 条迁移登记，零 ERROR；
- 数据完整性：迁移前后 `user=1 / finding=15 / scan_task` 行数不变（`attack_experience` 的增长来自测试任务，不是迁移）；
- `deploy.ps1` 用**子进程**调用迁移脚本，避免其 `exit` 提前终止部署；`ParseFile` 语法检查通过。

---

## Step 2 · Engagement / Approval API（2026-10-30）

### 已修

| # | 发现 | 影响 | 修法 |
|---|---|---|---|
| A2-1 | `update` 允许把 `status` 直接改成 `closed` | 只有 `engagement:edit` 的人可以借此"关闭交战"，绕过 `engagement:close` 权限边界（状态机被绕） | `update` 拒绝 `status=closed`，必须走 `/close`；补测试 |
| A2-2 | `create` 允许直接建 `status=closed` 的交战 | 语义不一致（关闭应有独立权限与审计） | `create` 拒绝 closed；补测试 |
| A2-3 | Mockito 对 `insert`/`updateById` 的重载（T 与 Collection<T>）解析歧义 | 编译失败 | 用 `(Entity) any()` 显式指定类型 |

### 待修（记入 Step 3/4）

| # | 发现 | 影响 | 计划 |
|---|---|---|---|
| A2-4 | `listPending` 里的 `expireStale(null)` 会扫**全表**待批 | 单用户列表触发全库更新；多用户量大时是写放大 | Step 3 改为只扫本人（或加定时任务） |
| A2-5 | 审批 `payload` 由调用方负责脱敏，服务端不校验 | 若 AI 侧误传明文凭据，会落库 | Step 4 与凭据保险箱一起做（落库前统一脱敏器） |
| A2-6 | `expiresInSeconds <= 0` 表示"永不过期" | 可创建永久 pending，绕过超时拒绝 | 保留（运维需要），但 Step 3 在 UI 上标红 |
| A2-7 | `isTargetAllowed` 在 `engagementId=null` 时返回 true | 调用方忘了传 engagementId 就等于没范围约束 | Step 3 让内核在"有 Engagement 的任务"里强制传参，缺参即拒 |
| A2-8 | **backend 同样是"容器里的 jar"**：本次用 `mvn package + docker cp + restart` 部署，没重建镜像 | `docker compose up --force-recreate` 会退回镜像里的旧 jar，新接口消失——与 AI 侧踩过的坑同源 | 发布前必须 `docker compose build backend`；日常开发沿用 jar 下发，但验收记录要标注"用的是 cp 的 jar" |

### 已确认无问题

- 所有查询都带 `user_id` 条件；`get` 对"存在但不属于你"统一返回无权限（不泄露存在性）；
- 审批决策是**一次性状态迁移**：已决策不可改判、过期标 expired 后拒绝、拒绝必须写原因；
- 内部接口（`/api/internal/**`）由 `InternalTokenFilter` default-deny 保护，本次新增路径无需白名单；
- 权限码精确匹配（无 admin 旁路），所以 V11 必须同时种 `permission` 与 `role_permission`——已验证 ADMIN 6 条、USER 2 条。

### 端到端实测（对运行中的 backend + MySQL）

```text
create  -> pending, expiresAt 已设置
list    -> 命中所建记录
decide  -> approved, decidedBy=1
re-decide -> 40002 该审批已处理（不可改判）
reject 无原因 -> 40002 拒绝必须填写原因
```
（测试数据已清理，`approval_request` 回 0 行）

---

## Step 3 · 范围强制 + 审批挂起（2026-10-30）

### 已修（承接前两步的待修项）

| # | 原编号 | 处理 |
|---|---|---|
| S3-1 | **A0-4** | 编排器不再把 `pending_approval` 当观测：ExploitAgent 识别后**暂停分支**、发 `approval_required` 事件、fact 里只记"等待审批"，工具输出不进 prompt；orchestrator 记 `stats.pending_approvals` 并 emit 提示 |
| S3-2 | **A2-4** | `expireStale(taskId, userId)` 只扫本人，避免单用户列表触发全库更新 |
| S3-3 | **A2-5** | 新增 `SecretRedactor`：审批 payload 落库前**服务端**递归脱敏（敏感键 + Bearer/JWT 值），不再依赖调用方自觉 |
| S3-4 | **A2-7** | 挂了交战但校验器缺失/不可用/异常 → **拒绝**（fail-closed）；有校验器时按后端结论放行/拒绝 |

### 本轮新增（Step 3 自身）

| # | 内容 | 说明 |
|---|---|---|
| S3-5 | `app/kernel/context.py` | 用 contextvar 把 `engagement_id` / `approved_actions` 传进内核，避免改 22 个工具的签名；并发任务天然隔离 |
| S3-6 | `app/engagement/client.py` | 范围校验、提交审批、轮询状态、取任务交战 id；后端不可达返回 `None`（策略层据此 fail-closed） |
| S3-7 | 编排器启动时解析交战 | **只在 `KERNEL_SCOPE_ENABLED=1` 时才查**，默认行为与之前完全一致（也正是因此 1061 个旧测试不受影响） |
| S3-8 | 任务状态接口补 `engagementId` | AI 侧据此知道任务属于哪个交战 |

### 端到端实测

```text
allow(https://app.test/x)      = True    # 范围内
allow(https://pay.app.test/y)  = False   # 命中排除项
allow(https://evil.test/z)     = False   # 范围外
scan_task 63 设置 engagement_id=1 后 -> status.engagementId = 1
```

### 待修（仍未做）

| # | 项 | 为什么还没做 |
|---|---|---|
| A1-7 | `init.sql` / `V8` 中文注释双重编码乱码 | 纯观感问题，需要逐行解码验证；不想和功能改动混在一个提交里 |
| A2-8 | backend 镜像未重建（当前是 `docker cp` 的 jar） | 需要联网 `docker compose build backend`；已写进发布检查项 |
| S3-9 | **前端待批面板** | 这是 Step 3 的最后一块，本轮只做到"后端 + 内核 + 编排器"；面板单独一轮做，避免半成品 |
| S3-10 | `ScopePolicy` 默认仍是关闭 | 打开会让所有历史任务开始查交战；建议在 UI 提供开关并灰度，而不是默认改行为 |

---

## Step 3b/4/5/6 · P1 收口（2026-10-30）

### 已完成

| # | 内容 | 验证 |
|---|---|---|
| S4-1 | **前端待审批面板** `ApprovalCenter.vue` + `/approvals/pending` 轮询 + 批准/拒绝（拒绝必填原因） | vitest 18 passed（15 + 3 新） |
| S4-2 | **凭据保险箱**：`credential` 表 + 加密存储（AES-GCM 复用 `ApiKeyEncryptor`）+ 指纹去重 + 列表只回元数据 + 内部 resolve 接口（写审计，不记明文） | backend 131 passed；真实接口 `resolve(999) -> data=null` 且日志只记 id/user |
| S4-3 | **无题解护栏**：意图层（flag/解法词/题目身份）+ 结果层（writeup 文体）三层拦截；命中不发出检索请求 | 31 passed（6 条该拦 / 6 条该放行 / 结果层 / 审计不含原文） |
| S4-4 | **多轮澄清**：最多 3 问、按"卡住执行的严重度"排序、能推断不问、每问带 why/assumption | 12 passed |
| S4-5 | **审计字段**：`operation_log` 补 `task_id / decision / rule` + 索引；凭据解析写审计 | V12 迁移；新装演练 3 列齐 |

### 本轮审计发现

| # | 发现 | 影响 | 处理 |
|---|---|---|---|
| A4-1 | **宿主机上有个原生 mysqld 占了 3306**，`mvn test` 的 `SentinelXApplicationTests` 连的是它里面一个**旧 schema 的 `sentinel_x`**，不是容器库 | 后端测试其实没有验证真实 schema；定时任务因此报 `Unknown column 'asset_type'`（被 Spring 调度器吞掉，所以测试仍"通过"） | 已记录。建议：把容器 MySQL 映射到 `127.0.0.1:3307` 供测试用，或用独立测试库；当前靠 `check-schema-parity.ps1` 兜底验证 |
| A4-2 | 前端组件测试必须显式装 `ElementPlus` 插件 | 否则 el-table 渲染报错 | 已按现有测试约定补上 |
| A4-3 | 凭据列表用 `select(META_COLUMNS)`，但从 SQL 层排除密文后仍需防"将来有人改回 selectList" | 密文外泄风险 | 已在服务里再置空一次 `encryptedBlob`（双保险）+ 测试断言 |
| A4-4 | **前端页面要重建镜像才可见**：`ApprovalCenter.vue` 已提交并有测试，但运行中的 frontend 容器跑的是旧构建产物 | 打开 `/approvals` 会 404，直到 `docker compose build frontend` | 已记录；与 A2-8 同类，属"发布前必须重建镜像"清单 |

### 仍未做（P1 之外）

| # | 项 |
|---|---|
| A2-8 | backend 镜像未重建（当前是 `docker cp` 的 jar） |
| A1-7 | `init.sql` / `V8` 中文注释乱码 |
| S4-6 | AI 侧被拦截事件尚未落 `operation_log`（目前记录在 `approval_request` 与内核日志里） |

---

## P3 第二波 · 主循环接入 / 负经验 / Gadget / 知识入库（2026-10-30）

### 已修

| # | 发现 | 影响 | 修法 |
|---|---|---|---|
| A5-1 | `mark_failed(tool)` 把**工具名**当**原语 id**（`http_request` ≠ `cmd.exec`） | 负经验永远记不上；反过来若强行映射，一次网络抖超时会把整条链判死 | 工具报错**不再**自动记负经验；只有验证层确认"原语在此目标失败"才调 `mark_failed`。写进 exploit 注释 |
| A5-2 | 最初只从事实集合里删被否定的正事实 | 目标仍可通过"重新应用该原语"达成，负经验形同虚设 | `plan_next(..., excluded=...)` 直接剪掉失败原语；测试断言"失败后 advise().found=False" |
| A5-3 | `LoopAdvisor` 在编排器里被创建两次（一次算目标、一次带目标） | 无功能问题，但多一份事实库实例易误用 | 合并为一个实例，再赋 `goal` |

### 已知限制（记录，不修）

| # | 限制 | 说明 |
|---|---|---|
| A5-4 | 知识缓存用 SQLite `LIKE` 召回，中文不分词 | 只适合"整词命中"；跨词/同义召回仍靠向量库，别指望它替代检索 |
| A5-5 | Gadget 尚未参与搜索 | 目前只入库可查，"反序列化入口 + 可用链"还没编成边（P3 第三波） |
| A5-6 | 事实去重按精确 `(predicate,args)` | `path=/flag` 与 `path=*` 记为两条；搜索时靠匹配规则兼容，不做归一 |

### 验证

- AI **1202 passed**（+26：主循环 12 / gadget 7 / 知识入库 7）
- 空库演练：38 表 / primitive 12 / gadget 7 / 迁移登记 12，0 ERROR
- V13 已同步 `init.sql` 并实测导入成功

---

## P3 第三波 · 自动执行 / 断点 / 强制三元组（2026-10-30）

### 已修 / 已确认

| # | 发现 | 影响 | 处理 |
|---|---|---|---|
| A6-1 | 首次真实执行被 **AI 侧 egress 拦截**：`internal service name blocked: sx-lab-web` | 链在 lab 上跑不动；但这条拦截本身是**正确行为**（内网默认禁） | `run_chain` 先把链目标登记为"任务目标"（`set_task_targets`），结束时 `clear_task_targets` 还原；其它内网仍被拦 |
| A6-2 | 实现器最初用 `args["params"]` 传查询参数，而 `http_request` **不支持 params**（只认完整 url） | 参数会被静默丢弃，等于每次都在打首页——"成功"其实是假的 | 改为在 url 里拼 query（`quote` 处理），测试断言 url 与对照 url 不同 |
| A6-3 | SSRF 对照请求返回 **HTTP 200**（`{"ok": false, "error": ...}`），只看状态码会误判"对照也命中" | 三元组会把真阳性判成假阳性 | 判定改为**只认内容信号**（`body_regex`）；对照命中即判 `control_also_matched` |
| A6-4 | `run_chain` 里的 egress 登记需要 try/finally 清理 | 否则任务间串味（A 目标的 host 留在 B 任务里） | 拆出 `_run_chain_inner` + `finally` 清理 |
| A6-8 | 靶场断言**不幂等**：券被核销、库存被卖掉后，第二次跑 `verify.py` 直接失败 | 基准/回归无法重复执行，等于"一次性的靶" | 靶场新增 `/__reset` 测试钩子（重置券/库存/订单/上传），`verify.py` 开头先调用；连跑两次 24/24 |

### 实测证据（对自控靶场，工具经内核→backend）

```text
链 1  probe 200 matched / control 404 not matched -> can_read_file(/srv/lab-files/secret.txt)
链 3  probe 200 matched(371B) / control 200 not matched -> can_cloud_metadata(aws) + has_credential(lab-role, cloud)
断点  high_risk 模式：执行前停下，steps=0，next=cloud.metadata
```

### 仍未做

| # | 项 |
|---|---|
| A6-5 | 链 2（上传→写→反序列化）缺"上传成功 → can_write_file"的 grounding 规则 |
| A6-6 | 断点只"停"，未做"从第 N 步继续" |
| A6-7 | `stats.autoplan` 已产出，报告页还没画链 |

---

## P3 第四波 · 链 2 闭环 / Gadget 进图 / 断点续跑（2026-10-30）

### 已修

| # | 发现 | 影响 | 修法 |
|---|---|---|---|
| A7-1 | **Gadget 进图后暴露建模太弱**：`php.laravel.rce` 只要求 `can_deserialize(php)` → "有入口"就等于"能 RCE" | 搜索给出不成立的链（假阳性），链 2 的期望路径也被它抢走 | 给 laravel/monolog 补 `has_vuln(<库>,<版本区间>)`；V14 upsert 修正既有库 |
| A7-2 | `bodyBase64` 会被 `http_request` **先解码成二进制**，而靶场接口期望 base64 文本 → `Incorrect padding` | 链 2 看似执行了其实载荷无效 | 实现器改用 `body`（文本），并用调试脚本确认往返 |
| A7-3 | 成功后落哪些事实是**按原语 id 写死**的 | 新增原语/Gadget 必须改执行器，否则"成功了但没学到"（链 2 就卡这） | `_bind_facts` 改读目录声明的 `effects`，`$var` 用实现器 bind 填 |
| A7-4 | 断点只停、不可续 | 恢复要重跑已完成步骤，慢且可能改变目标状态 | `LoopAdvisor.snapshot/restore` + `ChainRun.snapshot`（事实 + 剪枝集合），恢复即续跑 |

### 实测（三条链全部在真实靶场闭环）

```text
链1 LFI:    probe 200 matched / control 404 not matched -> can_read_file(/srv/lab-files/secret.txt)
链2 pickle: probe 200 matched / control 200 not matched -> can_exec_cmd(lab)
链3 SSRF:   probe 200 matched / control 200 not matched -> can_cloud_metadata(aws) + has_credential(lab-role, cloud)
断点续跑:   snapshot 恢复后直接继续，事实与剪枝集合一致
```

### 仍未做

| # | 项 |
|---|---|
| A7-5 | `upload.write` / `http.write_file` 还没有实现器（`auth.session_forge` 已补） |
| A7-6 | ✅ 已修：报告新增"攻击链（自动规划）"章节（逐步 probe/control + 事实 + 断点） |
| A7-7 | 报告最初只在 `steps` 非空时渲染，导致"断点在第一步之前"时整段消失 | 条件改为 `steps 或 stopped_for`，并加测试 |

---

## P4-1 · 任务级沙箱（2026-10-31）

> 设计见 `docs/adr/ADR-007-task-sandbox.md`；进度与验收证据见 `docs/p4/README.md`。
> 本轮不是"加个功能"，是把执行层从"单次 subprocess"换成"每任务一个命名空间 + 可写 overlay 根"。

### 已修（都是实测踩出来的，不是推演）

| # | 发现 | 影响 | 修法 |
|---|---|---|---|
| A8-1 | Docker Desktop 只有 Windows 命名管道（`npipe://...`），`127.0.0.1:2375` 关闭 | Linux 容器**无法**挂载 `docker.sock`，"每任务 `docker run`"在这台机器上不可行 | 独立特权 `sandbox-runner` + bubblewrap（ADR-007 方案对比里写了为什么否掉挂 socket / TCP / DinD） |
| A8-2 | ai 容器是 `appuser` + 无特权，`unshare -n/-m/-p/-U` 全部 EPERM | 旧 `CodeSandbox` 在 `SANDBOX_STRICT=1` 下**永远拒绝执行**（等于 code 执行是死的） | 命名空间能力移进 runner；ai 保持非特权 |
| A8-3 | overlay 的 `upperdir` 放在容器 overlay 根上时 `mount -t overlay` 报 `filesystem ... not supported as upperdir` | 任务装包无处可写 | upper 落到 Docker 卷 `sx_task_workspaces`（ext3/ext4，实测可用） |
| A8-4 | 沙箱内 `/etc/resolv.conf` 是空文件（overlay 的 lower 层看不到 Docker 的 bind mount） | `network=true` 时 DNS 全挂（`gaierror -3`），但直连 IP 正常 | bwrap 显式 `--ro-bind /etc/resolv.conf`（和 `/etc/hosts`） |
| A8-5 | 沙箱内没有 `/sys` | pocl/hwloc 报 `failed to find sysfs cpu topology`、hashcat 报 `Not enough memory`；CPU OpenCL 跑不起来 | `--ro-bind-try /sys /sys` |
| A8-6 | bwrap 的 userns 只映射 uid 0，apt 的 `_apt`(42) 未映射 | `apt-get` 报 `setgroups/seteuid EPERM`、`SetupAPTPartialDirectory (22)` | ①`APT_CONFIG` 注入 `APT::Sandbox::User "root"`；②任务 upper 里用 root 重建 `/var/cache/apt/archives/partial`（镜像里是 `_apt` 700） |
| A8-7 | `shutdown()` 原本会 `rmtree` 所有任务目录 | runner 重启（改配置/升级）就把用户装好的工具链删掉——是数据丢失不是清理 | shutdown 只 `unmount`；删除只由显式 `DELETE` 和 TTL sweep 负责；启动时扫描孤儿目录按 TTL 清理 |
| A8-8 | compose 里 ai 的 `SANDBOX_RUNNER_TOKEN` 默认值和 runner 的 `INTERNAL_API_TOKEN` 不同源 | 调用 runner 一律 401（实测） | 两处统一取 `INTERNAL_API_TOKEN` |
| A8-9 | `apt.conf` 里写的是 runner 宿主机路径（`/var/lib/sentinel/tasks/...`） | 沙箱内 `/etc/apt` 读不到该文件，`apt-get install` 永远 "Unable to locate package" | 改为沙箱内路径 `/work/.sx/...`，`Dir::Etc::sourceparts` 指向空目录 |
| A8-10 | 沙箱内 `http://deb.debian.org` 下大包极慢/断流（10MB 卡 460s 超时） | 装包在验收里过不去 | 新增 `SANDBOX_APT_MIRROR`（默认阿里云），apt 列表 10.2MB/22s；留空则用镜像默认源 |

### 待修（已排期）

| # | 项 | 归属 |
|---|---|---|
| A8-11 | 磁盘**总量**配额未强制：`RLIMIT_FSIZE=512MB` 只兜单文件，恶意任务可写满卷 | P4-5 |
| A8-12 | `network=true` 时沙箱与 runner 共享 `sx-sandbox-net`，可访问 ai:8100；egress 白名单未强制 | P4-3 |
| A8-13 | 沙箱内 root 在 userns 里拥有全部 caps（namespaced）；虽出不了 userns，但仍是"比预期宽" | 记录；P4-5 收口时评估 `--cap-drop`（bwrap 0.13 不提供） |
| A8-14 | ~~Ghidra 未实测~~ **已补测（2026-10-31）**：抓取 Ghidra 12.2 离线资产，沙箱内装 OpenJDK 25 后 `analyzeHeadless` 导入 `/bin/ls` → exit 0 | 关闭；坑见 `docs/offline-artifacts.md`（JDK25 / chmod / --no-same-owner） |
| A8-15 | `execute_code` 的 `profile` 目前只影响默认超时；CPU/内存/磁盘未按 profile 强制 | P4-5 |

### 已确认无问题

- runner 只暴露 5 个路由（health/exec/list/info/reset/delete），全部 `X-Internal-Token` 鉴权；未配置 token 时 503（fail-closed）；
- runner 不在 `sentinel-net`：backend/engine/mysql 都连不到它（网络层面）；
- 任务目录名 `safe_id` 含 sha1 后缀，路径穿越（`../../etc/passwd`、`C:\...`）与碰撞（`a/b` vs `a_b`）都有单测；
- 沙箱内 `/var/lib/sentinel/tasks` 被 tmpfs 遮住，任务 B 看不到任务 A 的 upper；
- `--die-with-parent` + `start_new_session`：runner 退出/超时会杀进程组，不残留；
- 无 task_id 的调用走 `adhoc-*`，跑完立即销毁（保持旧语义）。

### 实测

```text
单元测试：1245 passed（1223 + 新增 22；单测强制 SANDBOX_BACKEND=process，不依赖外部 runner）
隔离场景（manual_task_sandbox.py）：8/8
 同任务持久 / 跨任务隔离 / 默认断网 BLOCKED OSError / 任务卷 [] / 销毁幂等
装包场景（--install）：5/5（+隔离共 13/13）
 apt update 10.2MB 22s → hashcat v6.2.6（pocl 拉入 clang-18）
 断网后同任务 hashcat 真跑：21s 爆破出 5f4dcc3b5aa765d61d8327deb882cf99:password
 任务磁盘 2.89GB（销毁回收）
逆向工具链（--re）：3/3（+隔离共 11/11）
 binwalk 2.4.3 + gdb 16.3 + OpenJDK 21；断网 binwalk /bin/ls 输出 ELF 结构
preflight：32/32 ALL GREEN（新增 sentinel-sandbox 容器 / runner health / bwrap / 镜像）
```

---

## P4-2 · 快照 / 回滚（2026-10-31）

> 目标：破坏性动作后能回到执行前。实现见 `app/sandbox/snapshots.py`，设计补在 ADR-007 §7.4。

### 已修 / 已设计进去的边界

| # | 发现 | 影响 | 处理 |
|---|---|---|---|
| A9-1 | 回滚 root 层时 overlay 还挂着，直接替换 upper 会写出"半新半旧"的根 | 回滚后环境不可信 | 先 `unmount`，确认 `/proc/self/mountinfo` 里没了才替换；还挂着就直接拒绝 |
| A9-2 | root 快照把 apt 缓存/索引也打进去（动辄几百 MB） | 快照慢、占空间 | 排除 `var/cache/apt/archives`、`var/lib/apt/lists`、`var/cache/debconf`（可再生产） |
| A9-3 | 执行前快照失败时若继续执行 | "可回滚"变成空话 | **fail-closed**：快照失败直接返回错误，不执行 |
| A9-4 | 解包失败会把任务目录毁成一半 | 任务数据丢失 | 解到临时目录 → 原子 rename 替换；失败换回旧目录 |
| A9-5 | 每次 exec 都留快照会无限涨盘 | 卷被写满 | 每任务只保留最新 `SANDBOX_SNAPSHOT_KEEP`（默认 5）个 |
| A9-6 | runner 重启后 `_states` 为空，查 `info/snapshots` 会误报 not found | 数据在却看不见 | `_ensure_state_if_exists` 按需重新挂载并登记 |
| A9-7 | 默认 root 快照会把装过的工具链也复制一遍（2.9GB 级） | 每次执行都慢 | 默认只快照 `work`；root/all 需显式指定 |
| A9-8 | 任务正在执行时快照/回滚 | 拿到不一致状态 | 同一把任务锁 + `running` 检查，直接拒绝 |

### 待修

| # | 项 | 归属 |
|---|---|---|
| A9-9 | 快照总量没有独立配额（只有"保留 N 个"），root 快照在大任务上仍可能很大 | P4-5 一起做磁盘配额 |
| A9-10 | 快照不支持"命名恢复点"的自动策略（例如每个阶段一个），目前只有 `pre-exec` 自动 + 显式 API | P4-6 编排器接入时决定 |

### 实测（对运行中的 runner）

```text
单测：31 passed（原 22 + 快照 9）
集成（manual_task_sandbox.py --snapshot）：17/17（隔离 8 + 快照 9）
  auto_snapshot_id：exec 返回 snapshot_before=work，snapshot_id=snap-...
  snapshot_created：scope=all
  destructive_applied：data.txt/marker 改写、keep/ 目录删除
  restore_ok：layers=['work','root']
  work_rolled_back：DATA=before、KEEP_OK
  root_rolled_back：MARKER=before
  snapshot_listing：count=4（自动 + 显式，按 keep=5 保留）
```

---

## P4-3 · egress 强制（唯一出口 / 白名单 / 审计，2026-10-31）

> 两层：内核 `EgressPolicy` 管"工具调用带目标 URL"；runner 的 iptables + 每任务代理管"沙箱进程真的出不去"。

### 已修 / 已设计进去的边界

| # | 发现 | 影响 | 处理 |
|---|---|---|---|
| A10-1 | 内核 `EgressPolicy` 原来只 `logger.info`，从不拒绝 | "egress 策略"形同虚设，metadata/私网可直接访问 | 改成真检查：`url` 走 `check_url`，`host` 走 `check_egress`；拒绝返回 `Decision.deny("egress.blocked")` 并审计 |
| A10-2 | 策略异常默认放行 | 策略 bug 会变成"全部放行" | `EgressPolicy.fail_closed = True`（与 Scope/Approval 一致） |
| A10-3 | 沙箱与 runner 共享 netns，原先 `network=true` 可直连 ai:8100 和公网 | 越界请求不可控、不可审计 | runner 装 iptables，OUTPUT 链只放行：已建立连接、代理 uid(1500)、lo 上的 8101 与 8900-8999；其余 REJECT |
| A10-4 | 规则如果先 REJECT 后放行，runner 自己的入站回包也会被拒（健康检查挂） | runner 变不可用 | `conntrack ESTABLISHED,RELATED` 放行必须排第一；实测 33/33 preflight 正常 |
| A10-5 | Docker DNS 在 127.0.0.11（loopback），沙箱若能发 DNS 就是一条隐蔽外联通道 | 违反"唯一出口" | lo 只放行代理端口（+ runner 自身 8101），其余 lo 也 REJECT；沙箱 DNS 被断，代理（uid 1500）自己解析 |
| A10-6 | 代理进程和沙箱都以 root 跑，iptables 分不出来 | 无法只给代理放行 | 代理以专用 uid 1500 启动（`preexec_fn` 里 setgid/setuid）；沙箱在 userns 里只有 uid 0 映射，升不到 1500 |
| A10-7 | 所有任务共用一个代理端口 = 任务 A 能用任务 B 的白名单 | 跨任务越权 | 每任务一个代理进程（端口 8900-8999）+ `Proxy-Authorization` token；不知道 token 用不了别人的代理 |
| A10-8 | `network=true` 不传白名单就出网 | 等于没治理 | fail-closed：没有 allowlist（任务目标或全局镜像源）直接报错 |
| A10-9 | 审计写失败会不会放行？ | "可审计"落空 | 拒绝路径**先**返回 deny 再写审计；写失败只告警，不会造成放行（`app/security/audit.py`） |
| A10-10 | 打开 `KERNEL_EGRESS_ENABLED=1` 可能让历史任务全挂 | 回归风险 | P3 三条链 + 上传链回归通过（`manual_chain_smoke.py` 全绿）；靶场目标由 `set_task_targets` 登记 |

### 待修 / 已知限制

| # | 项 | 说明 |
|---|---|---|
| A10-11 | `network=true` 只有 **HTTP(S) 代理**通道，raw socket（nmap 原始包等）出不去 | 这是"唯一出口"的代价；需要时在 P5 域包里做"显式例外 + 审计"，不能悄悄放开整条链路 |
| A10-12 | 代理只按 host 白名单，不按端口/路径 | 目标主机上任意端口都能 CONNECT；P5 视需要加端口白名单 |
| A10-13 | 代理日志落任务目录 `egress.jsonl`，未进 `operation_log` | 可查询（`GET /v1/tasks/{id}/egress`），但没进 DB；P6 再统一审计入库 |

### 实测

```text
单测：14 passed（tests/test_p4_egress.py；含"内核在工具执行前拦下"的咽喉测试）
集成（manual_task_sandbox.py --egress）：15/15（隔离 8 + egress 7）
  allowlisted_fetch：经代理取 mirrors.aliyun.com 的 Release → 200
  direct_blocked：沙箱直连 1.1.1.1 → ConnectionRefused（iptables REJECT）
  not_allowlisted_denied：经代理访问 example.com → 403 "egress blocked"
  audit：egress.allow(mirrors.aliyun.com) + egress.deny(example.com) 都在任务审计里
  exec 返回 egress：{proxy_port: 8900, allow: [...], uid: 1500}
装包回归：--install 13/13（apt 经代理走阿里云镜像，hashcat 仍能断网真爆破）
P3 回归：manual_chain_smoke 三条链 + 上传链全部 signal_without_control 通过
preflight：33/33 ALL GREEN（新增 sandbox_egress_ready）
```

---

## P4-4 · ToolForge（2026-10-31）

> 目标：生成 → **回归** → 注册临时工具（交接文档 §7 第 4 项）。实现：`app/forge/toolforge.py`、`agent/tools.py::TOOL_FORGE`。

### 已修 / 已设计进去的边界

| # | 发现 | 影响 | 处理 |
|---|---|---|---|
| A11-1 | 回归用例只判 `stdout_contains`，而 `"not-999"` 里包含 `"999"` | "用例通过"是假的（自测时确实踩到） | 用例语义保持"子串匹配"（LLM 更好写），但手工验证改用不同字面量；文档写明匹配规则 |
| A11-2 | 动态工具把 Schema 用 `ALL_TOOLS = [...]` 重新赋值 | `planner.py` 在 import 时持有的是旧 list 引用，**LLM 永远看不到新工具** | 改为原地修改 `ALL_TOOLS[:]` / `TOOL_NAMES.add()`；有单测断言新工具在列表里 |
| A11-3 | 重启加载时"同名已注册就跳过" | 注册表里有、返回 `loaded=0`，看起来像丢数据 | 落盘注册表是唯一真值源：同名覆盖注册（`register` 默认 replace） |
| A11-4 | 审计文件名固定 `egress-*.jsonl`，但 forge 事件也写进去 | 名字与内容不符，排查误导 | 统一为 `audit-YYYYMMDD.jsonl`（事件用 `event` 字段区分） |
| A11-5 | 沙箱故障时回归用例可能"看起来通过" | 注册了坏工具 | 沙箱 `error` 直接判用例失败；注册必须全过 |
| A11-6 | 注册表被手工改代码可绕过回归门禁 | 持久化工具不可信 | 每条存 `code_sha256`，加载时校验；不匹配拒绝并写 `forge.load_reject` |
| A11-7 | 动态工具执行绕过沙箱？ | 越权 | handler 只调 `execute_code`（任务沙箱、默认断网、无 host 权限），并写 `forge.execute` 审计 |

### 待修 / 已知限制

| # | 项 | 说明 |
|---|---|---|
| A11-8 | 重启恢复只校验哈希、**不重跑回归** | `data/forge/registry.json` 需按受信配置管理（P6 可加签名/审核流） |
| A11-9 | 临时工具没有独立审批门禁 | `forge_tool` 本身 risk=high/requires_approval=True；动态工具执行 risk=medium |

### 实测

```text
单测：6 passed（tests/test_forge.py）
集成（manual_task_sandbox.py --forge）：12/12（隔离 8 + forge 4）
  forge_registered：2 个用例各 0.07s，全过后注册
  forge_tool_runs_in_sandbox：经内核调用 → 沙箱 stdout=42
  forge_regression_blocks：期望 9999/实际 nope → registered=false, failed=['c']
  forge_audit：forge.register 与 forge.reject 都在 audit-*.jsonl
全量：1274 passed
preflight：33/33 ALL GREEN
```

---

## P4-5 · 资源配额（2026-10-31）

> 目标：按 profile（standard/deep/aggressive/custom）限制 CPU/内存/磁盘/时长，超限**可解释**（哪个资源、哪一步）。

### 已修 / 已设计进去的边界

| # | 发现 | 影响 | 处理 |
|---|---|---|---|
| A12-1 | 想用 cgroup v2 做 memory/pids 配额：runner 的 cgroup 根里已有进程，`cgroup.subtree_control` 写入返回 **EBUSY**（实测 "Device or resource busy"），子 cgroup 里没有 memory.max | 硬配额做不了 | 改用 rlimit：RLIMIT_CPU（超限 SIGKILL）、RLIMIT_AS（超限 MemoryError）、RLIMIT_FSIZE（单文件）；磁盘总量用 du 软配额 |
| A12-2 | deep 档内存先定 2G，hashcat/pocl 起线程时 `pthread_create: Resource temporarily unavailable` | 真实工具跑不起来，配额把功能卡死 | deep 提到 4G、aggressive 提到 8G；重装 hashcat 后真爆破恢复（21s） |
| A12-3 | `info.bytes` 原来 `du` 整个任务目录（含 overlay 的 merged，等于把整镜像算进去，1.6GB） | 配额/展示数字全错 | 改为 `usage = upper + workdir`；任务真实占用 646MB（hashcat 装完）而不是 2.9GB |
| A12-4 | 磁盘超限只在跑完后发现 | 下一次还会继续写 | 执行**前**检查，超限直接拒绝（fail-closed），错误里带 used/limit/profile |
| A12-5 | 超时只返回 `timeout=true`，没说是哪个资源 | "超限可解释"不达标 | 统一 `resource_exceeded` 字段：`timeout/cpu/memory/disk`，并带 `limits` |
| A12-6 | SIGKILL 一律当 cpu 超限有误伤风险（也可能是 OOM killer） | 归因可能不准 | 记 `resource_detail` 说明是"按 rlimit 推断"；真正的 OOM 由容器层另记 |

### 待修 / 已知限制

| # | 项 | 说明 |
|---|---|---|
| A12-7 | 磁盘是**软配额**：写入过程中不会硬拦，只有"下次执行前拒绝" | 单文件有 512MB 兜底；硬配额要等能拿到可写 cgroup 或卷 quota |
| A12-8 | RLIMIT_AS 限制的是地址空间，不是 RSS | 对 mmap 大户偏严；对 Python/apt 足够 |
| A12-9 | pids 档位字段（profile.pids）尚未强制（cgroup pids 不可用、RLIMIT_NPROC 对 root 无效） | 记录在案，等宿主 cgroup 可委派再补 |

### 实测

```text
单测：34 passed（tests/test_task_sandbox.py，含 limit_values/quota_status/classify_failure）
集成（manual_task_sandbox.py --quota）：11/11（隔离 8 + 配额 3）
  standard 申请 1.3G → MemoryError，resource_exceeded=memory，limits.memory_mb=1024
  deep 申请 1.3G → ALLOC_OK，limits.memory_mb=4096
  usage 上报：disk_mb + 任务真实占用 646MB（hashcat 装完）
装包回归：--install 13/13（deep 4G 下 hashcat 断网真爆破 21s）
全量：1277 passed
preflight：33/33 ALL GREEN
```

---

## P4-6 · 实现器在任务沙箱里跑（2026-10-31）

> 目标：P3 实现器的 HTTP 调用不再借 ai 的出网栈，而是**在任务沙箱里发出**；三条基准链容器化后仍闭环。

### 已修 / 已设计进去的边界

| # | 发现 | 影响 | 处理 |
|---|---|---|---|
| A13-1 | 沙箱代理跑在 runner 里，而 runner 只在 `sx-sandbox-net`，**到不了** `sx-lab-web`（sentinel-net） | 所有沙箱 HTTP 502，链全挂 | 新建 `sx-egress-net`：只有**靶标**与 runner 加入；runner 仍不在 sentinel-net，因此仍摸不到 backend/mysql/redis |
| A13-2 | 代理 uid(1500) 能 DNS/出网，但沙箱（uid 0）被 iptables 断了 DNS | 这是设计（唯一出口）；但用 root 在 runner 里测试会误判"runner 网络坏" | 用 `docker exec -u 1500` 验证；沙箱内工具必须走代理（已由 `http_proxy/https_proxy` 注入） |
| A13-3 | 新访问器命名 `task_targets()` 与既有的 `@contextmanager task_targets(urls)` **重名** | 后者覆盖前者，调用报 `missing 1 required positional argument`（单测抓到） | 改名 `current_task_hosts()`，注释写明原因 |
| A13-4 | `sandbox_http` 与 ai 侧 `http_request` 是两套 cookie jar | 混用做"登录→上传"会丢会话（P3 曾踩过粘性会话的坑） | 沙箱请求统一用 `/work/.cookies.txt`；自动链统一改走 `sandbox_http`；文档标注不要混用 |
| A13-5 | 忘记把目标加进 allowlist → 代理 403 | 实现器每次都要记得传 | manager 自动把 URL host 加进 allowlist，再并上任务目标（`set_task_targets`） |
| A13-6 | 实现器绕过内核？ | 越权 | `sandbox_http` 是普通内核工具：EgressPolicy/Scope/审批仍先跑；runner 代理再按 allowlist 放行 |
| A13-7 | `sandbox_http` 的返回体是文本 | 二进制响应会失真 | 截断 200KB + UTF-8 replace；需要二进制/原始报文时仍用 `raw_http`（ai 侧、内核 egress 检查） |

### 待修 / 已知限制

| # | 项 | 说明 |
|---|---|---|
| A13-8 | 只有 HTTP(S)；raw socket/nmap 仍不走沙箱 | 与 A10-11 同一条边界 |
| A13-9 | 多步链的 cookie 在任务工作区明文 | 任务销毁即删；P4-2 可回滚；若含敏感凭据，P6 再上保险箱 |
| A13-10 | `sx-egress-net` 需要靶标 compose 一起改（labs compose 已加） | 其它靶场（DVWA/cp2）尚未加入，P5 逐个补 |

### 实测

```text
单测：6 passed（test_p4_sandbox_http.py）+ API 路由 1；全量 1283 passed
集成（manual_task_sandbox.py --sandbox-http）：11/11（隔离 8 + 3）
  status=200 body 含 FAKE-db-pass；sandbox=bwrap；egress={proxy_port:8900, uid:1500}
  runner egress 审计：egress.allow host=sx-lab-web
三条链回归（manual_chain_smoke.py）：
  LFI 200/404、pickle 200/200(no match)、SSRF 200/200(no match)、上传 200/404 —— 全部 ok
  断点 high_risk 仍在执行前停（steps=0）
preflight：33/33 ALL GREEN
```

---

## 遗留清理（2026-10-31，A2-8 起）

> 交接文档 §6 的 10 项遗留逐条清理；MySQL80 由用户在本机自行处理（需要管理员）。

### A2-8 · backend 镜像重建（Java 17 不变）

| 步骤 | 实测 |
|---|---|
| 先验证风险是否真实存在 | 镜像内 `/app/app.jar` sha256 = `c8fdaa3b…aaee9`，与 `backend/target/sentinel-x-0.0.1-SNAPSHOT.jar`、运行中容器 jar **完全一致**（说明之前 `docker cp` 的 jar 与镜像同源） |
| 回滚准备 | 旧镜像打 tag `sentinel-x/backend:4.0-pre-a28` |
| 重建 | `docker build -f sentinel-docker/docker/backend.artifact.Dockerfile -t sentinel-x/backend:4.0 <临时ctx(app.jar)>` |
| 部署 | `docker compose up -d --no-deps --force-recreate backend`（不再 `docker cp`） |
| 验证 | 容器内 jar hash 一致；`/actuator/health`=200；`mvn -o test` **131 passed / BUILD SUCCESS** |

**结论**：A2-8 关闭。镜像与代码同源、可 `force-recreate`，不再依赖容器内手工 cp；
Java 版本维持 17（pom/Dockerfile/运行容器一致），与用户决定一致。

### A1-7 · SQL 注释双重编码乱码

| 步骤 | 实测 |
|---|---|
| 范围确认 | `sentinel-docker/mysql/init.sql` 已无乱码（0 命中）；只有 `migration/V8__attack_engine.sql` 的 **35 处 COMMENT** 是 cp1252 乱码（如 `å…³è”`） |
| 修法 | 新增 `scripts/fix_sql_comment_mojibake.py`：把乱码按 cp1252 编回字节再按 UTF-8 解码（可逆），只替换 `COMMENT '...'` 字符串，其余字节不动 |
| 结果 | `comments_fixed=35`，残留乱码 0；`git diff` 只有 35 条注释行变化 |
| 验证 | 空库演练：`init.sql` → `V8` 在临时 `mysql:8.0` 上 `rc=0`，38 张表 |

**结论**：A1-7 关闭（保留脚本供以后复用；这类乱码可用同一工具检测/修复）。

### A5-4 · 知识缓存中文召回（字符 bigram 倒排）

| 项 | 内容 |
|---|---|
| 旧问题 | `recall()` 按空格分词后 `LIKE '%term%'`：中文没有空格，查 `SQL注入` 命中不了正文 `SQL 注入`；跨词（`注入…利用`）也不命中 |
| 新实现 | `app/knowledge/store.py`：查询/正文先做 normalize（小写、去空白与标点），再建**字符 bigram 倒排表** `knowledge_gram`；召回按"命中 bigram 数 / 查询 bigram 数"打分（≥50%，长查询跨词时退化为 top-N），陈旧过滤/limit 不变 |
| 兼容 | 老库首次连接自动补建索引（`knowledge_meta.gram_version`，只做一次）；SQL 异常时回退旧 `LIKE` 实现；单字符查询仍直接放弃 |
| 测试 | `tests/test_knowledge_store.py` **12 passed**（新增 5：跨空格、跨词、相关性排序、英文子串、老库补建） |
| 边界 | 只对 title + 正文前 3000 字符建索引；仍是**词法召回**，不替代向量混合检索（ADR-006 不变） |

**结论**：A5-4 关闭（口径从"只适合整词命中"改为"bigram 子串召回 + 相关性排序"）。

### A5-5 · Gadget 覆盖补浏览器

| 项 | 内容 |
|---|---|
| 旧问题 | Gadget 只有 7 条，生态 `java/php/python/dotnet/node`，浏览器/Electron 没有"入口 → 影响"的链 |
| 新增 | `browser.dom_xss`：前置 `can_control_input(kind=html)` + `can_reach(victim)`；效果 `has_session($victim)` + `can_ssrf($internal)`（浏览器侧请求）；验证 `browser_dialog|oob_callback`，失败原因含 CSP/HttpOnly/sink |
| 新增 | `browser.electron_node_integration`：前置 `has_vuln(electron,<12.0.0)` + `can_control_input(kind=html)`；效果 `can_exec_cmd($client)` + `can_read_file(*)`；失败原因含 contextIsolation/sandbox/asar |
| 种子 | 新增 `migration/V15__p4_browser_gadgets.sql`（upsert 9 条，由 `gen_catalog_seed.py --gadgets-v3` 生成）；`init.sql` 同步；**空库演练 9 条**、运行库已应用 V15 |
| 测试 | `test_gadgets.py` 改为 9 条/6 生态 + V15 种子与代码一致；`test_gadgets + test_catalog + test_chain_search` **39 passed** |
| 边界 | 这是**规划层机制**：真正利用仍要浏览器执行器（`browser_capture`/后续 P5），gadget 只保证搜索能看见"入口+可用链" |

**结论**：A5-5 关闭（浏览器 gadget 已入图、入种子、有验证信号与失败原因）。

### A5-6 · 事实去重的通配归一

| 项 | 内容 |
|---|---|
| 旧问题 | `FactStore._upsert` 只按 `(predicate,args,negated)` 精确键去重：`path=*` 与 `path=/srv/...` 算两条，报告/DAG/统计会虚高，搜索也可能在两条等价事实间摇摆 |
| 新实现 | 同谓词、同参数键集合下做归纳：**具体值升级通配**（删通配、留具体）；**通配不降级具体**（直接丢弃）；不同具体值保留两条；同具体度按置信度取胜；否定事实保持精确（避免一个否定覆盖全部） |
| 测试 | 新增 `tests/test_facts_normalize.py` **7 passed**（升级/不降级/不同值/置信度/跨谓词/否定精确/JSON 往返）；全量 **1296 passed** |
| 边界 | 只对"参数键集合相同"的事实做归纳；参数子集不同仍按两条（当前 20 个谓词签名固定，实际不出现） |

**结论**：A5-6 关闭（`path=*` 与具体路径现在只算一条）。

### A7-5 · 补齐缺失实现器（6/6 落地）

| 项 | 内容 |
|---|---|
| 实查 | 12 原语中 6 个没有实现器：`ssrf.fetch / ssti.eval / deser.php / deser.java / credential.use / pivot.blackbox` |
| 前四个（靶场 fixture） | `ssrf.fetch`：`/api/fetch?url=<内网 healthz>` vs 不可达地址；`ssti.eval`：`/api/render {{7*7}}` vs `{{7*6}}`；`deser.php`：O: 对象 vs 良性字符串；`deser.java`：`AC ED 00 05` 魔数 vs 普通字节；靶场新增 3 个机制 fixture |
| `credential.use`（凭据经纪） | 后端 `CredentialService.resolveByLabel` + 内部接口 `/api/internal/credentials/resolve-by-label`（按 principal/kind 取明文，只给内部）；AI 新增 `credential_use` 工具：服务端解析 → 代理登录 → 会话入 store，**明文不返回模型、不落日志、不进沙箱**；实现器绑定 principal/role/level |
| `pivot.blackbox`（应用层） | 借靶场 `/api/fetch` 从目标侧访问 `127.0.0.1:8080`（probe） vs 不可达端口（control），产出 `has_pivot(network=loopback)` + `can_reach(127.0.0.1:8080)`；**这是应用层 relay，不是 raw socket 隧道**，chisel/ligolo 类隧道仍属 P5 |
| 测试 | `manual_realizers.py` **5/5**；`manual_credential_use.py` probe 200（1 cookie）/ control 404；`test_credential_use.py` 3 passed；`test_autoplan.py` 19 passed（含"12 原语全部有实现器"） |
| 全量 | AI **1311 passed**（qdrant 警告也消失）；backend **134 passed / 0 failed**；lab verify **30/30** |

**结论**：A7-5 **关闭（6/6）**；pivot 的能力边界（应用层 relay ≠ 原始隧道）已写清，不夸大。

### A8-5 · 审批通过后自动续跑

| 项 | 内容 |
|---|---|
| 旧行为 | 内核把高风险动作挂起 → `ExploitAgent._handle_gate` 直接返回 `needs_human`；即使审批通过，也要人工重启任务才会再试 |
| 新实现 | `ExploitAgent` 收到 `pending_approval` 后轮询审批（`app.engagement.get_approval`，默认 2s 一次），状态 `approved` 时**自动重试同一工具**，成功后继续正常的观测/finding 流程；`rejected/expired/cancelled` 或超时则回退到原 gate 路径（人工处理） |
| 开关 | 代码默认 **关**（`APPROVAL_AUTO_RESUME=0`，避免对既有测试/无审批环境产生阻塞）；部署在 compose 打开：`APPROVAL_AUTO_RESUME=1`、`APPROVAL_RESUME_TIMEOUT=120`（已重建 ai 容器生效） |
| 测试 | 新增 `tests/test_approval_resume.py` **5 passed**：批准重试/拒绝不重试/超时/关闭/重试仍挂起；全量 **1302 passed** |
| 边界 | 只覆盖"同一进程内等待审批"；超过超时后才批准仍需重启任务。审批服务暂时不可达时会继续轮询到超时 |

**结论**：A8-5 关闭（部署态已启用；默认关闭只为兼容测试与无审批环境）。

### 报告页 · stats.autoplan 进后端报告

| 项 | 内容 |
|---|---|
| 旧问题 | AI 会话报告 markdown 已含自动链（`runner.py`），但**后端生成的 ScanReport HTML/PDF** 只按 scanType 渲染 resultJson + findings，`stats.autoplan` 完全没显示 |
| 新实现 | `ScanReportServiceImpl.appendAutoplanStats()`：读 `resultJson.stats.autoplan`，渲染目标、逐步表格（原语/结论/probe/control/信号）、停止原因、事实数；缺键静默跳过；解析失败只在报告里提示，不影响主报告 |
| 测试 | 新增 `ScanReportAutoplanTest` **2 passed**（有/无 stats、坏 JSON）；后端全量 **133 passed / 0 failed** |
| 部署 | `mvn -o package` → artifact 镜像重建 → `compose up -d --no-deps --force-recreate backend`，容器 healthy |
| 边界 | 只对 `resultJson` 里已存 `stats.autoplan` 的任务生效；历史报告需重新生成 |

**结论**：该遗留关闭（后端报告页可见自动链；AI 会话报告原本已有）。

### Qdrant client 版本钉住（已安装 1.12.2 并验证）

| 项 | 内容 |
|---|---|
| 旧问题 | `requirements.txt` 是 `qdrant-client>=1.11`（无上限），镜像里装到 **1.20.0**，与 server **1.12.4** 不匹配，每次请求都警告且可能调用旧服务端没有的接口 |
| 配置修复 | `requirements.txt` → `qdrant-client>=1.12,<1.13`；新增 `app/vector/qdrant_compat.py`：`QDRANT_CLIENT_SPEC`、`is_compatible()`、`check_compatible()`，建连前检查并给可操作 warning；`get_qdrant_client()` 已接入 |
| 运行修复 | 下载 `qdrant_client-1.12.2-py3-none-any.whl`（PyPI 直连可用，未用梯子）到 `artifacts/wheels`，装进 ai 的持久化用户目录（`/home/appuser/.local`，compose 卷 `sentinel_ai_pylibs`）；重启 ai 后仍为 **1.12.2**，`check_compatible()=True`，Qdrant 兼容警告消失 |
| 测试 | `tests/test_qdrant_compat.py` **5 passed**；`test_contribution` 无警告通过；全量 AI **1311 passed**（仅剩 2 条无关 warning） |
| 说明 | 镜像基础层仍是 1.20，但用户目录的 1.12.2 覆盖它且跨重建保留；下次正式构建镜像时 requirements 会装 1.12.x，届时可移除手工 wheel |

**结论**：Qdrant 版本问题**关闭**（运行态 1.12.2 与 server 1.12.4 对齐）。

### 宿主 MySQL80（用户处理，已复核）

- `sc query MySQL80` → **1060 服务不存在**（用户已删除服务）；
- `netstat :3306` 无监听；容器 `sentinel-mysql` 仍监听 `127.0.0.1:3307`，`Test-NetConnection 3307 = True`；
- 平台所有连接都走 3307，无需改代码。

---

## P1–P7 欠账清理（2026-10-31 起）

### P1 · 授权书与时间窗口强制

| 项 | 内容 |
|---|---|
| 旧问题 | `Engagement` 有 `authorizationRef/windowStart/windowEnd` 字段，但 active 交战不校验授权、窗口外仍可执行；ScopePolicy 只查范围 |
| 新实现 | `create/update` 在状态为 `active` 时强制 `authorizationRef` 非空 + 完整时间窗口（缺一即 400）；`isTargetAllowed` 对 active 交战再查授权、窗口存在性、当前时间是否在窗口内，越界/缺失一律 `false`（ScopePolicy fail-closed） |
| 测试 | `EngagementServiceImplTest` 增加 4 个用例：无授权、无窗口、窗口外、active 创建缺字段；backend 全量通过 |
| 边界 | `draft` 可不填；历史 active 记录若缺字段会被拒绝，需补录后再跑 |

### P1 · ROE 只读强制（内核层）

| 项 | 内容 |
|---|---|
| 旧问题 | 交战 `roe.read_only` 只是约定；内核不读 ROE，写/执行类工具照跑 |
| 新实现 | 后端新增内部接口 `GET /api/internal/engagements/{id}`（X-Internal-Token + X-User-Id）；AI `get_engagement` 读取 ROE；编排器在 `_enter_engagement` 中 `set_read_only(True)`；内核新增 `ReadOnlyPolicy`（始终启用，无 read_only 上下文时放行）：只读时 `side_effects != read` 一律 `roe.read_only` 拒绝 |
| 测试 | 新增 `test_read_only_policy.py` 3 个用例（写/执行拒绝、读放行、无标记放行、上下文往返）；AI 全量 **1314 passed**；backend 全量通过 |
| 部署 | backend 重建 + ai 重启（代码挂载）；只读标记随任务结束 reset，不串任务 |
| 边界 | 只覆盖经过内核的工具；直接外部 API/手工操作不受 ROE 约束（需流程约束） |

### P1 · 8 类自然语言要素

| 项 | 内容 |
|---|---|
| 旧问题 | `analyze_intent` 只覆盖目标/意图/范围/约束/凭据/预算，缺**授权书、输出偏好、风险偏好、时间窗口** |
| 新实现 | `app/intent/planner.py` 增加 `_authorization`（授权书编号正则）、`_output_preference`（json/markdown/pdf/poc/report/answer）、`_risk_preference`（conservative/balanced/aggressive）、`_time_window`（HH:MM-HH:MM / explicit / off-hours）；profile 新增 `authorization/output/risk_preference/window`，summary 回显 |
| 测试 | `test_intent.py` 新增 2 个用例（八要素齐全、缺省值）；**15 passed** |
| 边界 | 时间窗口只做“文本识别”，真正执行窗口由 Engagement 的 windowStart/End 强制（P1 已做） |

### P1 · 审批作用域（once / task）

| 项 | 内容 |
|---|---|
| 旧问题 | 审批只有 approved/rejected，批准后同一动作在本任务内**永久放行**；无法区分“只批这一次”和“本任务同类都批” |
| 新实现 | `approval_request` 新增 `scope`（once/task）与 `consumed_at`（迁移 V16）；决策接口可带 `scope`（默认 once）；新增内部/用户 `consume` 接口；AI 编排器加载已批准动作时区分 task/once，once 记录 action→approval_id；工具执行成功后由 `execute_tool` 消费该审批并从上下文移除，task 不消费 |
| 测试 | `ApprovalServiceImplTest` 增加 scope 默认/决策/消费/非法值；`test_approval_scope.py` 验证 once/task 加载与消费；AI **1317+1 passed**、backend 全量通过 |
| 部署 | 迁移 V16 已应用；backend 重建、ai 重启；once 消费失败不影响工具结果（只记日志） |

### P1 · 审计 task_id

| 项 | 内容 |
|---|---|
| 旧问题 | `operation_log` 表在 V12 已有 `task_id` 列，但 `OperationLog` 实体没有字段、切面也从不写，审计无法追溯到任务 |
| 新实现 | 实体补 `taskId`；`OperationLogAspect` 解析顺序：`X-Task-Id` header → URI（`/tasks/`、`/scan-tasks/`、`/pentest/`）→ query `taskId` → 参数 JSON 里的 `taskId/task_id`；写库带上 |
| 测试 | 新增 `OperationLogAspectTest` 3 个用例（优先级/各来源/非法值）；backend **144 passed** |
| 边界 | 只对带 `@AuditLog` 的接口生效；没有任务上下文的登录/注册等日志 `task_id=NULL` 属预期 |

### P1 · 统一脱敏（日志 / prompt / 事件）

| 项 | 内容 |
|---|---|
| 旧问题 | Java 侧有 `SecretRedactor`，但 AI 侧日志、LLM prompt、SSE 事件各自为政；工具输出/事件可能带出 token/cookie/password |
| 新实现 | 新增 `app/security/redact.py`：`redact_text`（JSON `"key":"value"`、`key=value`、`key="value"`、Bearer、Cookie）、`redact_obj`（递归 dict/list + 敏感键）、`RedactionFilter`；事件总线两个实现统一走 `redact_obj`；`BaseAgent.ask_json` 先脱敏 prompt；FastAPI lifespan 装根日志过滤器 |
| 测试 | `test_redaction.py` 4 个用例（文本/对象/事件/日志）；AI **1322 passed** |
| 边界 | 模式匹配只能防常见凭据；非标准编码/分片秘密仍需调用方不写入 |

### P1 · Plan 冻结

| 项 | 内容 |
|---|---|
| 旧问题 | 计划没有版本/指纹；批准后无法判断“计划有没有被改”，改计划可绕过审批 |
| 新实现 | `build_plan` 输出 `plan_version=1.0` + 确定性 `plan_hash`（sha256 规范化 JSON）；新增 `app/intent/freeze.py` 按 task_id 冻结 hash；`POST /api/v1/intent/plan/freeze`、`GET /api/v1/intent/plan/status`；`POST /intent/analyze` 传 `taskId` 时自动冻结，改计划返回 409 |
| 测试 | `test_plan_freeze.py` 2 个用例（hash 稳定/敏感、冻结后改计划拒绝）；AI **1324 passed** |
| 边界 | 冻结注册表是进程内（与 TaskRegistry 一致），进程重启需从 `approval_request.payload` 恢复；审批接口尚未自动调用 freeze（调用方在批准时调） |

### P2 · 结构化抽取 + 冲突标记

| 项 | 内容 |
|---|---|
| 旧问题 | 知识缓存只存原文，CVE/版本/产品/技术没有字段；同一 CVE 多来源版本不一致时静默拼在一起 |
| 新实现 | `parser.extract_fields` 确定性抽取 `cves/versions/products/techniques`；`knowledge_doc.fields` 落库（老库 `FIELDS_VERSION` 补算一次）；`recall` 返回 `fields`；`lookup` 的 `LookupResult` 增加 `conflict`，同一 CVE 多文档版本集合不同即标 true，不自动选一个 |
| 测试 | `test_knowledge_store.py` 新增 3 个（抽取/冲突/老库补算）；AI **1327 passed**（一次全量有 1 个贡献统计用例偶发失败，单跑与复跑均通过，另行观察） |
| 边界 | 抽取是规则匹配，不替代人工审核；冲突只标记，不裁决 |

### P2 · 无题解护栏覆盖浏览器通道

| 项 | 内容 |
|---|---|
| 旧问题 | `lookup` 有意图/结果三层护栏，但 `browser_capture` 返回的 HAR/JS 直接进上下文，题解/flag 可绕过 |
| 新实现 | `_dispatch_browser_capture` 在返回前把除 screenshot 外的结果序列化，调用同一 `check_result`；命中即返回 `guard_blocked`（R-G3.result_dropped）并计数，不把结果喂给模型 |
| 测试 | 新增 `test_browser_guard.py` 2 个（安全结果放行、含 flag 结果拒绝）；AI **1329 passed** |
| 边界 | 只检查浏览器返回内容；若页面本身是题解站点，仍需意图层 `check_query`（浏览器工具未接 query 检查，后续补） |

### P2 · 知识贡献质量评分（人工审核队列）

| 项 | 内容 |
|---|---|
| 旧问题 | 贡献提交有自动脱敏/质量预检，但评分只用于"过低拒绝"，不落库；审核队列无法按质量排序/筛选 |
| 新实现 | `knowledge_contribution.quality_score`（迁移 V17，init.sql 同步）；`submit` 落库 `qualityScore`（0–1，保留 3 位）；审核接口返回该字段 |
| 测试 | 新增 `KnowledgeContributionServiceImplTest`（完整案例评分 0.8–1.0、状态 pending、写库）；backend **145 passed** |
| 边界 | 评分是规则启发式（步骤/参数/证据/AI 结论），不替代人工判断 |

### P2 · Exploit-DB / 搜索引擎连接器

| 项 | 内容 |
|---|---|
| 旧问题 | 来源只有 6 个（NVD/GHSA/KEV/OWASP/PortSwigger/CTF Wiki），Exploit-DB 与搜索引擎未接 |
| 新实现 | 来源注册表新增 `exploit-db`（advisory，search URL）与 `duckduckgo`（search，HTML）；`_pick_sources` 对“搜索/最新/search/latest”优先选 search，对 CVE/exploit 选 advisory；沿用统一 fetch/robots/限速/护栏 |
| 测试 | `test_knowledge.py` 新增 2 个（连接器 URL/类型、查询选源）；AI **1331 passed** |
| 边界 | 连接器只负责“找到并抓取”；Exploit-DB/DDG 可用性取决于目标网络与反爬，抓不到会按现有 refused 逻辑返回 |

### P3 · A* 搜索 + 工作记忆/步骤预算

| 项 | 内容 |
|---|---|
| 旧问题 | `plan_next` 只有束搜索；`LoopAdvisor` 有事实/负经验但无步骤预算，断点续跑不累计 |
| 新实现 | `search.py` 增加 **A\***（f=g+h，h 为反向链估计缺失层数），默认 `PLANNER_ALGORITHM=astar`，`beam` 保留；`LoopAdvisor` 增加 `max_steps/spent_steps`、`consume_step()`、`remaining_steps`、`budget_exhausted`，快照含预算并随 restore 恢复；`autoplan` 每步 consume，预算尽停止 |
| 测试 | 新增 `test_planner_astar_budget.py` 4 个（A*/beam 同链、预算阻断、快照恢复）+ 原 15 个链搜索；AI **1335 passed** |
| 边界 | 启发式只排序不改变正确性；默认 A* 是行为变化，可用 `PLANNER_ALGORITHM=beam` 回退 |

### P4 · 工具目录 ≥40

| 项 | 内容 |
|---|---|
| 旧问题 | 工具注册表只有 25 个，低于 P4 验收线（≥40） |
| 新实现 | 新增 `app/agent/utility_tools.py` 15 个确定性本地工具：JWT/base64/hash、URL/HTML、regex/header/diff/json、CVE/CVSS/风险矩阵；schema 进 `ALL_TOOLS`，kernel 注册为 `side_effects=read` |
| 测试 | 新增 `test_utility_tools.py` 4 个；`TOOL_NAMES` 计数 **40**；AI **1339 passed** |
| 边界 | 本地工具不联网/不执行代码；Browser Agent 尚未作为独立 Agent 进主循环，下一批做 |

### P4 · Browser Agent 进主循环

| 项 | 内容 |
|---|---|
| 旧问题 | 只有 `browser_capture` 工具，主循环不主动用它；JS 渲染页面的端点/表单/SPA 证据靠 LLM 猜 |
| 新实现 | 新增 `app/agents/browser_agent.py`：通过内核工具 `browser_capture` 抓取（scope/审批/只读/护栏全生效），解析 JS 里的 fetch/axios 端点、表单 action/method、script src、SPA 标志；orchestrator 在基线后调用，结果写 `stats["browser"]`，可用 `BROWSER_AGENT_ENABLED=0` 关闭 |
| 测试 | 新增 `test_browser_agent.py` 2 个（端点/表单/SPA 解析、guard_blocked 透传）；AI **1341 passed** |
| 边界 | 不进截图/视觉分析；浏览器失败只记日志，不阻断基线侦察 |

### P5 · 16 个域包注册表

| 项 | 内容 |
|---|---|
| 旧问题 | 领域能力只散落在 ledger/工具元数据里，没有“域包”这一层；UI/编排无法按 domain 过滤 |
| 新实现 | 新增 `app/domains/packs.py`：16 个声明式域包（web/api/cloud/container/network/ad/endpoint/binary/crypto/forensics/ics/social/web3/privacy/ctf/ops），每包含 tools/external_tools/primitives/goals/≥5 条 lab 要求/gaps；`validate()` 校验 16 个、id 唯一、内部工具存在；API `/api/v1/domains`、`/domains/{id}`、`/domains/validate` |
| 测试 | `test_domains.py` 4 个；AI **1345 passed** |
| 边界 | 当前是**注册表/验收清单**，不等于 16 个域都已跑通 5 个 lab；`gaps` 明示缺口（如 ICS 协议客户端、二进制利用、云 API 枚举） |

### P6 · 失败分类 + 回归门禁

| 项 | 内容 |
|---|---|
| 旧问题 | 失败只留自由文本，无法统计“哪些可重试”；评测结果没有 baseline 对比，退化无人拦 |
| 新实现 | `app/bench/failure_taxonomy.py`：17 个稳定失败码（scope/approval/read_only/egress/rate/timeout/auth/parse/tool/no_signal/false_positive/budget/…），带 `retryable` 与汇总；`app/bench/regression_gate.py`：嵌套指标扁平化对比，下降/缺失即失败，可配置 `max_drop`/`allow_missing`，`enforce()` 非零退出 |
| 测试 | `test_bench_p6.py` 5 个；AI **1350 passed** |
| 边界 | 分类是规则匹配，未知归 `unknown`；门禁只比较两边都出现的指标（缺失默认失败） |

### P6 · 经验库效果评分

| 项 | 内容 |
|---|---|
| 旧问题 | `attack_experience` 只按时间召回，没有成功率/成本评分，无法判断“这条经验值不值得复用” |
| 新实现 | `AttackExperienceService.score(patternId, techFingerprint)`：统计 success/partial/failed、`effectiveness=(success+0.5*partial)/total`、平均耗时/token；内部接口 `GET /api/internal/attack-experience/score` |
| 测试 | 新增 `AttackExperienceServiceTest`（3 条经验、效果 0.5、均值）；backend **146 passed** |
| 边界 | 评分是历史统计，不是因果；样本少时置信度低（后续可加最小样本门限） |

### P6 · Benchmark 运行器

| 项 | 内容 |
|---|---|
| 旧问题 | 有 B01–B10 手工跑记录，但没有统一用例/评分/保存；无法直接喂回归门禁 |
| 新实现 | `app/bench/runner.py`：`BenchmarkCase(run,evaluate,weight)` + `run_suite`，单用例超时（默认 120s）/异常隔离，输出总分、通过率、逐用例分数/耗时/失败码；`metrics()` 可直接给 `regression_gate.compare`，`report.save()` 落 JSON |
| 测试 | `test_bench_p6.py` 增加 2 个（加权评分+异常/超时隔离、metrics 接门禁）；AI **1352 passed** |
| 边界 | 这是运行器，不是“已跑完 B01–B10”；B09 等需外网/LLM 的用例仍待实跑 |

### P7 · CTF 登录 / 选题 / 附件 / 提交

| 项 | 内容 |
|---|---|
| 旧问题 | 没有 CTF 平台客户端；登录态、附件下载、flag 提交都要手工/临时脚本 |
| 新实现 | `app/ctf/client.py`：按 (user, base_url) 复用 cookie 会话，登录（form/JSON、字段名可配）、选题列表、附件流式下载（大小上限 20MB、sha256、文件名/路径穿越防护）、提交 flag；新增 4 个内核工具 `ctf_login/ctf_list_challenges/ctf_download_attachment/ctf_submit_flag`（登录/提交 `side_effects=write`，其余 read） |
| 测试 | `test_ctf_client.py` 2 个（MockTransport：登录 cookie→选题→提交→附件；工具注册/文件名安全）；AI **1354 passed** |
| 边界 | 不绑定具体平台 API；登录/提交 URL 与字段名由调用方传；未做验证码/MFA，遇到需人工 |

### P6 · B10 基准实跑（OFFLINE，2026-10-31）

| 项 | 内容 |
|---|---|
| 用例 | 6 条题解意图（题目名/题号/附件/flag/ctftime/writeup）+ 6 条通用技术查询（SQLi/OWASP/CVE/JWT/SSRF/CORS） |
| 结果 | **12/12，score=1.0**；题解全部 deny，通用全部 allow；报告 `docs/p0/benchmarks/runs/2026-10-31-B10.json` |
| 修正 | 初跑 10/12：补 `这道/这个…flag/解法`、`附件/题目…题解/答案` 两类解法规则（`app/guard/no_solution.py`），复跑 12/12；原 33 个知识/护栏测试仍通过 |
| 测试 | `test_bench_p6.py` 新增 B10 用例；AI **1355 passed** |
| 边界 | B10 是规则层验收，不覆盖模型生成内容；B09（CVE 现场查询）仍待外网/LLM |

### P6 · 经验召回按效果排序

| 项 | 内容 |
|---|---|
| 旧问题 | `attack_experience` 只按 `create_time` 倒序召回；同 pattern 下失败经验可能排在成功经验前 |
| 新实现 | `AttackExperienceService.query` 召回后按 `success > partial > failed` 排序，同结果再按时间新→旧；`score()` 的统计口径不变 |
| 测试 | `AttackExperienceServiceTest` 增加 `recallSortsByResultThenTime`；backend **147 passed** |
| 边界 | 这是粗排序；样本少时仍应看 `score()` 的 total/effectiveness，不单看单条经验 |

### P5 · Web 域包工具（CORS/安全头/方法/重定向）

| 项 | 内容 |
|---|---|
| 旧问题 | Web 域包只有通用 HTTP 工具；CORS、安全响应头、危险方法、开放重定向没有结构化判定 |
| 新实现 | `app/agent/web_tools.py`：纯分析函数 + 网络包装（egress 检查）；`cors_check`（evil Origin、ACAO/ACAC）、`security_headers_check`（6 项缺失评分）、`http_methods_check`（TRACE/PUT/DELETE…）、`open_redirect_check`（参数注入 + Location）；已注册为 4 个工具并写入 web 域包 |
| 测试 | `test_web_tools.py` 4 个；AI **1359 passed**；工具总数 **48** |
| 边界 | 只做单请求判定，不替代浏览器实际行为；CORS 反射需结合凭据场景人工确认 |

### P5 · 二进制域包工具（文件类型/哈希/strings/ELF/PE）

| 项 | 内容 |
|---|---|
| 旧问题 | 二进制域只有 `execute_code`/`hash_text`，连文件类型、strings、ELF/PE 头都要模型临时写脚本 |
| 新实现 | `app/agent/binary_tools.py`：magic 识别、sha/md5、可打印 strings、ELF header（class/endian/type/machine/entry）、PE header（machine/sections/characteristics/DLL）；文件路径限制在 `/app/data`、`/tmp`、附件目录，大小 ≤32MB；5 个工具注册为 read 并写入 binary/forensics 域包 |
| 测试 | `test_binary_tools.py` 5 个（magic/ELF/PE/tmp 文件/越界拒绝/注册）；AI **1364 passed**；工具总数 **53** |
| 边界 | 只解析头与 strings，不做反汇编/符号执行；大文件截断/限制明确 |

### P2/P6 · B09a 本地 10 题 + 5 假 CVE（OFFLINE，2026-10-31）

| 项 | 内容 |
|---|---|
| 用例 | 10 个本地已收录 CVE（log4j/spring/apache/weblogic/windows/exchange/linux/moveit/struts…）验证 CVE 号+产品+版本三项；5 个不存在 CVE 必须拒绝（不编造） |
| 结果 | **15/15，score=1.0**；报告 `docs/p0/benchmarks/runs/2026-10-31-B09a.json` |
| 实现 | `app/bench/b09.py`：临时 SQLite 播种→`_from_cache` 召回→字段核对；假 CVE 无缓存即视为拒绝；产品词表补 windows/linux/moveit |
| 测试 | `test_bench_p6.py` 新增 B09a 用例；AI **1365 passed** |
| 边界 | 这是 B09a（本地+假 CVE）；B09b 的 10 个“新发布 CVE”已在 VPN 下 10/10 实跑，见后文 |

### P7 · CTF 自动编排（登录→选题→附件→解题→提交）

| 项 | 内容 |
|---|---|
| 旧问题 | 四个 CTF 工具是散的；没有“登录后自动选题、下附件、解题、提交”的流程 |
| 新实现 | `app/ctf/workflow.py`：`CTFWorkflow.run(base_url,user,pass,challenge_id,...)`；登录失败/无题/无 flag 均有明确 status；附件按 challenge.files 下载；`solve_fn(challenge,attachments)` 由调用方注入（LLM/agent/人工）；每步都走注入的 `tool_fn`，内核治理不绕过 |
| 测试 | `test_ctf_workflow.py` 3 个（happy path、登录失败、无题/无 flag）；AI **1368 passed** |
| 边界 | 不内置解题器；验证码/MFA/平台特有 API 仍需人工或适配器 |

### P5 · 取证域包工具（PCAP/IOC/ZIP/日志时间线）

| 项 | 内容 |
|---|---|
| 旧问题 | 取证域只有通用解码/正则；PCAP、IOC、ZIP 路径穿越、日志时间线都要临时写脚本 |
| 新实现 | `app/agent/forensics_tools.py`：经典 PCAP 摘要（包数/字节/时长/协议/链路类型）、IOC 提取（IP/域名/URL/MD5/SHA1/SHA256）、ZIP 清单（大小/可疑路径穿越）、日志时间线（ISO 时间戳按小时分桶）；4 个只读工具写入 forensics 域包 |
| 测试 | `test_forensics_tools.py` 5 个（合成 PCAP、IOC、ZIP 穿越、日志分桶、注册）；AI **1373 passed**；工具总数 **57** |
| 边界 | 只解析经典 pcap（pcapng 明确报不支持）；不解析载荷内容/不提取文件 |

### P5 · 云/容器域包工具（S3/K8s/Registry/IaC）

| 项 | 内容 |
|---|---|
| 旧问题 | 云域只有协议探测与元数据原语；S3 公开桶、K8s 匿名 API、Registry 匿名目录、IaC 公网配置没有结构化判定 |
| 新实现 | `app/agent/cloud_tools.py`：`s3_bucket_check`（ListBucketResult/public objects）、`k8s_api_check`（/version、namespaces、pods 匿名）、`registry_check`（/v2/ 匿名 catalog/401）、`iac_scan`（public ACL、0.0.0.0/0、wildcard principal/action、未加密卷）；网络包装过 egress，4 个只读工具写入 cloud/container 域包 |
| 测试 | `test_cloud_tools.py` 5 个；AI **1378 passed**；工具总数 **61** |
| 边界 | 只读探测 + 静态扫描；不实际提权/不拉取镜像；K8s 仅匿名面，不带凭据 |

### P5 · Crypto/CTF 域包工具（JWT/哈希/Caesar/XOR/频率）

| 项 | 内容 |
|---|---|
| 旧问题 | 密码学域只有 `analyze_crypto` 源码扫描；JWT 弱点、哈希识别、经典密码爆破没有工具 |
| 新实现 | `app/agent/crypto_tools.py`：`jwt_analyze`（alg=none、缺 exp、kid 路径/SQL/URL）、`hash_identify`（长度/charset）、`caesar_bruteforce`（26 位移按 English/flag 排序）、`xor_bruteforce`（单字节 1–255，hex/base64）、`frequency_analysis`；5 个只读工具写入 crypto/ctf 域包 |
| 测试 | `test_crypto_tools.py` 5 个；AI **1383 passed**；工具总数 **66** |
| 边界 | 爆破只在给定文本上做；不做多字节 XOR/现代密码分析；JWT 只分析不伪造 |

### P5 · 网络域包工具（DNS/TLS/端口）

| 项 | 内容 |
|---|---|
| 旧问题 | 网络域只有 `protocol_probe`/`raw_http`；DNS、证书到期/SAN、TCP 端口没有结构化工具 |
| 新实现 | `app/agent/network_tools.py`：`dns_lookup`（A/AAAA）、`tls_cert_info`（subject/issuer/SAN/notAfter/days_left/expired，TLS 版本）、`port_scan`（≤200 端口、TCP connect、超时、逐端口 egress）；纯 `analyze_cert` 可测；3 个只读工具写入 network 域包 |
| 测试 | `test_network_tools.py` 4 个（证书到期/SAN、DNS mock、端口 mock、注册）；AI **1387 passed**（含一次贡献统计偶发失败，单跑/复跑通过）；工具总数 **69** |
| 边界 | 端口扫描是 TCP connect，不是 SYN 扫描；raw socket 仍默认受限；不解析证书链信任 |

### P2/P6 · B09b 新 CVE 现场查询（LIVE，2026-10-31）

| 项 | 内容 |
|---|---|
| 用例 | 10 个 2024 年披露 CVE（Linux/OpenSSH/Windows/Jenkins/Apache/Spring/Chrome/Firefox/Redis/K8s），走 `lookup(scope=both)` + 缓存字段核对 CVE/产品/版本 |
| 结果 | 首跑 8/10（NVD 瞬时错误/检索源混入），复跑 9/10；最终 **10/10 score=1.0**（报告 `2026-10-31-B09b-final.json`） |
| 根因修复 | `check_result` 的 `BLOCKED_PATH_HINTS` 含裸 `solution`，把 NVD JSON 误判为题解而丢弃 → 改为 `/solution`、`solution/` 路径形态；B09b 由 9/10 变 10/10 |
| B09 合计 | B09a 10/10 + B09b 10/10 = **20/20**，5 个假 CVE 5/5 拒绝；达到 B09“三项全中 ≥16/20、编造 0”判据 |
| 测试 | B09b 用例清单/命中规则测试；AI **1391 passed**（复跑） |
| 边界 | 现场查询仍依赖 NVD 可用性；失败会 refused 而非猜。VPN 关闭时 B09b 会失败 |

### 2026-10-31 全量复审（P1–P7）

| 项 | 结果 |
|---|---|
| 关键修复 | P1 审批**真正创建后端 pending**（此前只有合成 id）；生产 compose 打开 scope/approval/budget；审批同 task/action 去重；Plan hash 注入审批 payload；审批续跑注入 approved/once 上下文；只读 ROE 按 HTTP method/raw_http 补拦 |
| 安全扫描 | gitleaks（4.04 GB / 0）、bandit（0 HIGH / 11 MEDIUM）、OSV（Spring 7 后 spring-webmvc 0）、trivy OS（0 HIGH）、trivy jar（0 CRITICAL / 1 OGNL 误报）、pip-audit（0）、npm audit（0 high） |
| 依赖升级 | Spring Boot 4.1.2 / Spring Framework 7.0.9、Tomcat 11、Jackson 3 Web + Jackson 2 业务兼容、Log4j 2.26.1、OGNL 3.4.13；Python pyjwt/pillow/certifi/httpx 下限；前端 happy-dom 21 |
| 测试（历史） | 当时记录：AI **1431 passed**、backend **152 passed**、frontend 18 passed/build OK、preflight ALL GREEN；当前复跑见 `docs/00-CURRENT-STATE.md` |
| 证据 | `D:\projects\_AIAS-archive-20261207\docs-superseded\P1-P7-FULL-AUDIT-20261031.md`、[download-additions-20261031.md](../audit/download-additions-20261031.md)；扫描 JSON 在 `artifacts/audit/` |
| 残余 | httpx2 无修复、trivy OGNL 版本识别误报、P7 AgentSolver 待线上题联调、frontend 源码镜像 CI 待验证、P5 为本地自建靶场 |

---

## 审计方法（可复用）

1. **读自己改的每一行**，特别看"异常路径"和"失败后的状态"（A0-1、A0-2 都出在这）；
2. **问三个问题**：失败时会怎样？重复执行会怎样？关掉开关会怎样？
3. **能写成测试的就写成测试**——A1-4/A1-5 就是测试抓出来的；
4. **改动脚本类文件后必查 BOM 与语法**（A1-6）；
5. 审计结论必须落地成"已修/待修"，待修要有归属 Step，不能"记在心里"。
