# ARTEX 功能面对照矩阵（2026-12-14）

> **原则：覆盖单位是「字段」和「方法」，不是「类型名」。**
> 任何 ARTEX 有的字段/方法，AIAS 必须**对等或加强**，不得删减。
> 本文件是 S5 系列的验收依据，也是 `S5-01b/c/07` 门禁的取值来源。

---

## 0. 我之前删掉了什么（自查）

| 对象 | ARTEX 实际 | 我先前的计划 | 删减 |
|---|---|---|---|
| `Asset` 字段 | **40 个**（见 §1.1） | 7 个「类型」 | **按类型代替了字段，实际漏 33 个字段** |
| `AuthItem`（认证资产） | Type/Username/Password/Token/Description | **未提** | 全删 |
| `ParamItem`（参数资产） | Location/Name/Value/Type | **未提** | 全删 |
| `PortService` | Port/Service | 未提 | 全删 |
| upsert 方法 | 7 个 | 7 个 | 持平 |
| 删除方法 | 4 个（ByTaskID/ByCompanyID/ByHost/ByIDs） | **未提** | 全删 |
| 查询方法 | 12 个 | 未列全 | 部分删 |
| DSL 入口 | 4 个（Count/Query/**QueryInScope**/GetByIDsInScope） | 1 个 | **删了 scope 隔离** |
| `exploration` 方法 | **62 个** | 19 个（7 状态机 + 12 节点边） | **删 43 个** |
| Activity/Trace | 14 个方法 | 「可后置」 | 全删 |

**结论：我上一版是 ARTEX 的 31% 方法覆盖 + 17% 字段覆盖。用户的指责成立。**

---

## 1. 资产图（S5-01 / S5-01d）

### 1.1 `Asset` 字段：40 个，一个不能少

```text
标识/归属  : id, type, company_id, task_ids[], c_segment
域名/IP    : domain, root_domain, ip, bound_domains[]
端口/服务  : port, open_ports[], service_type, service_name
DNS        : record_type, record_value[]
HTTP       : url, status_code, content_length, page_title, technologies[],
             favicon_mmh3
应用       : bundle_id, app_name, category, app_description, app_icp, icp
端点       : method, params[]
认证       : auth[]
元数据     : extra, last_seen, task_source, task_source_summary, task_source_node_id
```

**AIAS 加强项（在 40 字段之上必须新增）**：

```text
matrix_cell_ids[]   该资产参与过哪些攻击 cell
evidence_ids[]      指向证据（可回源）
injection_points[]  从 ParamItem 派生的注入靶点（含 sink 类型）
first_seen / last_seen_ts   时间序（ARTEX 只有 last_seen 字符串）
```

### 1.2 `AuthItem`（认证资产）—— ARTEX 5 字段 → AIAS 7 字段

| 字段 | ARTEX | AIAS |
|---|---|---|
| Type | ✓ | ✓ |
| Username | ✓ | ✓ |
| Password | ✓ | ✓（**加密存储**） |
| Token | ✓ | ✓（**加密 + 过期时间**） |
| Description | ✓ | ✓ |
| **expires_at** | ✗ | **新增**：凭证过期判断 |
| **scope_hint** | ✗ | **新增**：该凭证能看什么（用于双身份对照时选对凭证） |

**为什么加强**：B04 判据要求"双账号对照"，没有 `scope_hint` 就不知道选哪两个身份；没有 `expires_at`，跑长任务时凭证过期会静默失败。

### 1.3 `ParamItem`（参数资产）—— ARTEX 4 字段 → AIAS 6 字段

| 字段 | ARTEX | AIAS |
|---|---|---|
| Location | ✓ | ✓（query/body/path/header/cookie） |
| Name | ✓ | ✓ |
| Value | ✓ | ✓ |
| Type | ✓ | ✓ |
| **sink** | ✗ | **新增**：该参数进入什么 sink（SQL/命令/模板/路径/反序列化） |
| **precondition_ref** | ✗ | **新增**：指向 P4-03 的 precondition 五维（sink/quote/error_visible/waf/bypass_hint） |

**为什么加强**：这是「payload 库怎么用」的落点。没有 `sink`，1500 条库无法匹配到参数；有了它，模型看到 `?id=` + `sink=SQL` + `quote=single` + `error_visible=true`，直接取 12 条，跳过 1488 条。

### 1.4 方法：ARTEX 27 个 → AIAS 30 个

| 类别 | ARTEX | AIAS 要求 |
|---|---|---|
| upsert | 7（root_domain / ip / subdomain / app / http_service / other_service / endpoint） | 7 对等 |
| 追加 | 2（AppendIPPort / AppendIPBoundDomain） | 2 对等 |
| 关联 | 1（linkHostAssets） | 1 + **自动建矩阵 cell**（加强） |
| 归并 | 2（resolveCompanyWithICP / calcCSegment） | 2 对等 |
| 删除 | 4（ByTaskID / ByCompanyID / ByHost / ByIDs） | 4 对等 |
| 查询 | 12（ByType/CountByType/ByCompany/CountByCompany/ByTask/CountByTask/CountsByTypeForTask/CountsByType/HostsByTask/GetByIDs/扫/分页） | 12 对等 |
| 校验/规范化 | 3（ValidateAssetIP / normalizeURL / parseURL） | 3 对等 |
| **AIAS 新增** | — | 3：`assets_by_sink()` / `stale_assets()` / `mark_seen()` |

**合计：27 对等 + 3 新增 = 30 方法。**

### 1.5 查询 DSL：ARTEX 4 入口 → AIAS 4 入口 + 1

| 方法 | ARTEX | AIAS |
|---|---|---|
| `ValidateDSL` | ✓ | ✓ |
| `CountDSL` | ✓ | ✓ |
| `QueryDSL` | ✓ | ✓ |
| **`QueryDSLInScope`** | ✓（任务隔离） | ✓ **必须保留**——我上一版漏了它，等于去掉权限边界 |
| `GetByIDsInScope` | ✓ | ✓ |
| **`QueryByEvidence`** | ✗ | **新增**：按证据反查资产 |

**DSL 语法对等**：`field op value (and|or) ...`，op = `= != ~ contains`，15 字符串 + 1 数组 + 3 数值字段 + 3 别名，输出参数化 SQL（禁止拼接）。

---

## 2. 探索图（S5-07）

### 2.1 方法：ARTEX 62 个 → AIAS ≥65 个

| 组 | ARTEX 数量 | 方法名 | AIAS |
|---|---:|---|---|
| 创建 | 5 | CreateExploration / AddNode / AddIntent / AddGoal / AddStandaloneFinding | 5 对等 |
| 关联 | 5 | Anchor / Link / SetNodeState / UpdateGoalPayload / DeleteGoal | 5 对等 |
| **状态机** | **8** | ResetRunningIntents / ReopenIntent / ReopenBlockedIntents / SetIntentState / CompareAndSetIntentState / SoftDeleteIntent / CancelIntent / ClaimIntent | 8 对等 |
| 查询/分页 | 10 | Root / ID / GetNode / Nodes / NodesPage / NodesByIDs / ListByKind / ListByKindPage / countByKindFiltered / listByKindPageFiltered | 10 对等 |
| 判定/计数 | 7 | Frontier / HasActiveIntent / HasOpenGoal / Stats / CountOpenIntents / CountFinishedIntents / OriginFactID | 7 对等 |
| 边 | 2 | Edges / EdgesTouching | 2 对等 |
| 事实/血缘 | 5 | FactsYielded / FindingLineage / FindingIntents / FindingIntentsTerminal / AssetRefs | 5 对等 |
| **Activity** | **14** | AppendActivity / ActivityList / ActivityListForTerminalIntent / ActivityPage / ActivityPageForTerminalIntent / ActivityDetail / ActivityMaxID / ActivityTrace / ActivityTraceForTerminalIntent / ActivityTraceSearch / ActivityTraceSearchExcluding / ActivityTraceSearchForTerminalIntent / ActivityTraceSearchTerminalIntents / ActivityByIDs / ActivityByIDsForTerminalIntents | 15 对等 |
| **Token** | **3** | TokenTotal / TokenStatsByWorker / TokenStatsBySession | 3 + **TokenDailyAll / intentTokenRollup**（成本墙已做，合并） |
| Session | 3 | CurrentMainSeg / ListMainSessions / NewMainSession | 3 对等 |
| 清理 | 2 | TaskListMetricsAll / GoalCountsAll / LastActivityAll | 3 对等 |
| **AIAS 新增** | — | — | **3：`intents_by_cell()` / `evidence_lineage()` / `verifier_verdicts()` |

**合计：62 对等 + 3 新增 = 65 方法。Activity/Trace 不得后置——它是"为什么走这一步"的可解释性来源，砍了就无法回答 §2.3 的成功判据③。**

---

## 3. 攻击矩阵（S5-02，AIAS 独有）

ARTEX 没有矩阵。但"独有"不能成为简化的借口——它必须建立在上述双图之上：

```text
cell 生成：资产驱动（ParamItem.sink + Asset.type + AuthItem.scope_hint）
cell 状态：queued / done / blocked / abandoned（无 dead）
预算    ：≤20%，仅意图前沿为空或连续 N 步无 evidence 时触发
终止    ：意图前沿空 + 无 queued cell
记录    ：每 cell 关联 evidence_ids + 消耗步数 + 结论
```

---

## 4. 真实工作量（按方法/字段计数，不按行数换算）

| 单 | 内容 | 方法/字段数 | Python 行 | 天 |
|---|---|---:|---:|---:|
| S5-01 | 资产模型 40 字段 + AuthItem/ParamItem/PortService + 30 方法 | 30 方法 | 1190 | 9 |
| S5-01d | 查询 DSL（lexer/parser/where/5 入口/InScope） | 5 入口 | 450 | 3 |
| S5-07 | 探索图 65 方法（含 Activity/Trace/Token/Session） | 65 方法 | 1500 | 10 |
| S5-02 | 攻击矩阵（cell + 资产驱动 + 预算 + 4 态） | — | 400 | 4 |
| S5-03 | 4 份 role playbook（每份三段） | — | 1770 | 5 |
| S5-04 | verifier | — | 300 | 2.5 |
| S5-05 | 模型分档 | — | 60 | 0.5 |
| S5-06 | 索引 + 回流 | — | 450 | 3 |
| | **合计** | | **6120** | **37** |

**测试按 1:0.6 = 3670 行。阶段 5 总量 ≈ 9790 行 / 37 天。**

**总工期：68.5 − 18 + 37 = 87.5 天 ≈ 17.5 周。**

---

## 5. 分批交付（每批都是完整可用状态）

| 批 | 内容 | 行 | 天 | 交付后能力 |
|---|---|---:|---:|---|
| **批 1 · 对齐** | S5-01 + S5-01d + S5-07 | 3140 | 22 | 资产图 + DSL + 探索图**全功能对等** ARTEX |
| **批 2 · 加强** | S5-02 + S5-04 + S5-06 + S5-03 + S5-05 | 2980 | 15 | 矩阵 + verifier + 回流 + playbook（ARTEX 没有的部分） |

**批 1 完成 = 不再弱于 ARTEX；批 2 完成 = 全面超过。**

---

## 6. 门禁（字段级/方法级，不是类型级）

```text
S5-01b  资产字段覆盖：Asset 必须有 >=40 个字段名；
        且 AuthItem 有 7 字段（含 expires_at/scope_hint）、
        ParamItem 有 6 字段（含 sink/precondition_ref）
          → 缺任一 → FAIL

S5-01c  DSL：>=15 字符串字段 + >=3 别名 + >=3 入口（含 InScope）
          → 缺 InScope → FAIL（权限边界）

S5-01d  资产方法数 >=30（7 upsert + 2 append + 1 link + 2 归并 + 4 删除
        + 12 查询 + 3 校验 + 3 新增）

S5-07   探索图方法数 >=62，且下列 8 个状态机函数必须按名存在：
        reset_running_intents / reopen_intent / reopen_blocked_intents /
        set_intent_state / compare_and_set_intent_state / soft_delete_intent /
        cancel_intent / claim_intent
        且 Activity 方法 >=14、Token 方法 >=3、Session 方法 >=3

S5-06b  回流层：成功变异写回 + target_fp + evidence_id
```

---

## 7. 一句话

**"更强的功能"= ARTEX 的每一个字段、每一个方法都在，然后在其上增加。**
不是"用更少的行做同样的事"——那是删减，不是超过。
