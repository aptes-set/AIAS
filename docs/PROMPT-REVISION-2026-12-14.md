# 目标修正：全面超过 ARTEX（2026-12-14 · v1）

> **本文件替换 PLAN-MASTER v2 的阶段 5，并修正阶段 4 的两个定义。**
> 其余阶段（0–3、6）不变。
> 起因：ARTEX 源码复核后发现三处判断错误（见 §0）。

---

## 0. 三处纠正（先读，否则会做错方向）

| # | 原判断 | 纠正 |
|---|---|---|
| 1 | payload 库能替代即兴构造 | **错。即兴构造才是打真实漏洞的主力。**库是「弹药 + 语境先验 + 回流沉淀」，不是替代品 |
| 2 | 攻击矩阵「系统枚举 cell」 | **错。矩阵当执行器就会乱扫。**它是覆盖率账本 + 兜底哨兵 |
| 3 | 资产图 550 行够用 | **错。**ARTEX 是 2173 行 Go，Python 功能等价需 ~980 行 |

---

## 1. 阶段 5 修正表（18 天 → 27 天 / 7 张单）

| 单 | 内容 | 行 | 天 | 变化 |
|---|---|---:|---:|---|
| **S5-01** | 资产图 + 查询 DSL（7 种资产 + 15 字段 DSL + company 归并 + `src` provenance） | **750** | **6** | 原 350/4 |
| **S5-07** | **探索图核心**（7 状态机 + 12 节点/边/事实 + FindingLineage） | **600** | **6** | **新增** |
| **S5-02** | 攻击矩阵（**账本定位**，见 §3） | 300 | 3 | 原 200/2 |
| S5-03 | 4 份 role playbook（各含失败模式/判据/工具表三段） | 1770 | 5 | 不变 |
| S5-04 | verifier（只读 + 干净上下文 + 写回 confidence） | 250 | 2 | 不变 |
| S5-05 | 模型分档 | 60 | 0.5 | 不变 |
| **S5-06** | 薯塔索引 + **回流层**（见 §4） | 380 | 2.5 | 原 280/2 |
| S5-08 | 观测层（Activity/Trace/Token UI） | 800 | 4 | **P2，可后置** |
| | **合计（不含 S5-08）** | **4110** | **25** | 原 2910/18 |

**总工期：68.5 天 → 77.5 天 ≈ 15.5 周。任务单 37 → 38 张。**

---

## 2. S5-01 · 资产图 + DSL（750 行 / 6 天）

### 必须覆盖 7 种资产类型

```
root_domain   根域（含 ICP 备案号）
ip            IP（含 C 段、绑定域名）
subdomain     子域
app           移动/桌面应用（app_name / bundle_id / category）
http_service  HTTP 服务（url / status_code / page_title / technologies）
other_service 非 HTTP 服务（service_name / port / service_type）
endpoint      端点（method / path / params）
```

**外加 company 归并**：`resolveCompanyWithICP` 的等价逻辑——按 ICP 备案号或 C 段把资产归到同一主体。缺这个，资产图只是张表。

### 查询 DSL（ARTEX 是 637 行 Go，Python 约 340 行）

```
语法：field op value  (and | or)  ...
op  ：= != ~（模糊）  contains（数组）
字段：15 个字符串 + 1 个数组（technology）+ 3 个数值（port / status_code）
别名：title→page_title  tech→technologies  status→status_code
输出：SQL WHERE + 参数列表（禁止字符串拼接）
```

**验收**：`S5-01b`（7 类型 + company）、`S5-01c`（DSL ≥15 字段）。

---

## 3. S5-02 · 攻击矩阵（300 行 / 3 天）—— 定位是账本，不是执行器

### 三条硬机制（不写这三条就变成乱扫）

**机制 1 · cell 资产驱动生成**

```
只有当资产图里存在对应资产类型时才生成 cell：
  没有上传点/文件参数        → 不生成 upload family 的 cell
  没有第二个身份凭证          → 不生成需要双身份对照的 cell
  还不知道有没有 admin 入口    → admin depth 的 cell 保持 queued，不执行
```

**机制 2 · 预算分配写死**

```
意图驱动（exploration）：80% 预算
矩阵兜底                ：≤20%，且仅在「意图连续 N 步无新 evidence」时触发
```

矩阵不并行跑，不抢意图的步数。

**机制 3 · 终止条件写死**

```
不是「打到预算耗尽」
而是「意图前沿为空」+「矩阵无 queued cell」
```

### cell 四态（无 dead）

```
queued     有资产、未打、预算未分配
done       打过且有结论（正/负）
blocked    缺前置（无凭证/无资产），等条件变化后再回 queued
abandoned  显式放弃，必须写理由
```

### 职责边界（写进代码注释）

```
矩阵 = 「还有哪里没打」  ← 查漏
意图 = 「下一步打哪里」  ← 驱动
payload+即兴 = 「怎么打」 ← 执行
```

---

## 4. S5-06 · 薯塔索引 + 回流（380 行 / 2.5 天）

### 三层，第三层是复利

```
① 索引层：payload 按 (class × context × waf) 三维索引 + target_fp 指纹
② 语境层：precondition 四维（sink / quote / error_visible / waf）+ bypass_hint
③ 回流层：即兴打出来的成功变异必须写回库
   - 记录：payload / 上下文四维 / target_fp / 证据 id
   - 归并：同 target_fp 的同形 payload 合并，保留首现证据
   - 提升：成功 ≥N 次的条目提升为「种子」，下次优先取
```

**只索引不回流的库，第二次遇到同类目标还是从零开始。**这是 AIAS 相对 ARTEX 的复利来源。

---

## 5. 阶段 4 的两处定义修正

### P4-01 · 字典冻结

新增一句写进字典文档：

> **本库是弹药与语境先验，不替代即兴构造。**
> 执行顺序固定为：查库 → 不通则即兴变异 → 成功后回流（S5-06 ③）。
> 任何把"库里没有"当成"打不了"的判断都是错的。

### P4-03 · precondition 标注

四维扩成**五维**：

```
sink           参数进入的上下文（SQL/命令/模板/路径/反序列化）
quote          引号/转义状态（none/single/double/escaped）
error_visible  是否回显错误
waf            已知拦截特征（按指纹填，未知填 unknown）
bypass_hint    该 sink 下常见绕过方向（注释/大小写/编码/分块/参数污染）
```

`bypass_hint` 是关键新增：它把「这个 payload 有效」升级成「这类 payload 在这个 sink 下怎么变形才有效」——**这才是给即兴用的东西**。

---

## 6. 新增门禁（4 条）

```text
S5-01b  资产类型覆盖：7 种类型全在 + company 归并逻辑存在
        任一缺失 → FAIL（防止"只有 3 层也绿"）

S5-01c  DSL 字段覆盖：支持的字段数 >= 15，别名 >= 3
        少于 15 → FAIL（防止"能查 ip 就算有 DSL"）

S5-07   探索图状态机：7 个函数必须都在
        reopen_intent / reopen_blocked_intents / compare_and_set_intent_state
        / soft_delete_intent / reset_running_intents / claim_intent / set_intent_state
        缺一个 → FAIL

S5-06b  回流层存在：必须能写入「成功变异」记录，且带 target_fp 与 evidence_id
        只有索引没有回流 → FAIL
```

---

## 7. "超过 ARTEX"的可测判据（不是口号）

| 维度 | ARTEX | AIAS 必须达到 |
|---|---|---|
| 资产类型 | 7 种 | **7 种 + `src` provenance**（多一层来源追溯） |
| 查询 DSL | 15 字段 + 3 别名 | **≥15 字段 + ≥3 别名** |
| 探索图状态机 | 7 个 | **7 个 + FindingLineage 血缘** |
| 上下文压缩 | compaction + coldgraph | **压缩率 ≥ ARTEX**（同长度上下文 token 降幅，可测） |
| role playbook | 3 份 | **4 份，每份含失败模式/判据/工具表三段** |
| payload | LLM 即兴 | **即兴 + 1500 条语境库 + 回流**（ARTEX 无回流） |
| 误报控制 | intercept 人工 | **独立 verifier + confidence 回写**（ARTEX 无） |
| 覆盖率 | 意图驱动 | **意图 + 矩阵兜底**（ARTEX 无矩阵） |
| 可测性 | 无公开 bench | **B01–B08 + 42 项门禁** |

**前 4 项是追平，后 5 项是超过。** 全部达到才算"全面超过"。

---

## 8. 给正在执行的会话的指令

```text
1. 如果你还在阶段 0/1/2/3 —— 继续做，不要打断。
   本文件只影响阶段 5（和阶段 4 的两个定义）。
2. 阶段 4 开工前，必须重读本文件 §5（P4-01 / P4-03 定义变了）。
3. 阶段 5 开工前，必须重读本文件全部，并确认：
   - 新增 S5-07（600 行 / 6 天）
   - S5-01 从 350 改 750
   - S5-02 按 §3 的三条机制写，不是枚举
   - S5-06 必须有回流层
4. 台账里为 S5-07 单独建一行；S5-01 的行数下限从 210 改成 450。
5. 若已完成阶段 5（不太可能），按本文件回头补 S5-07 与回流层。
```
