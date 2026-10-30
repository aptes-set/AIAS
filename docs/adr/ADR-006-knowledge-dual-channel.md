# ADR-006 · 知识双通道：文档不得直接造链边

- 状态：**已接受**（2026-10-30）
- 约束阶段：P2（知识层）、P3（图）、P6（经验）
- 相关：ADR-001、ADR-002、ADR-003

## 背景

系统里已经有两类"知识"混在一起用：

| 类型 | 现状 | 规模 |
|---|---|---|
| 结构化 | `data/cve.db`（41.6 万 CVE / 271 万 cpeMatch / KEV / EPSS） | 大，结构化，可查询 |
| 非结构化 | `knowledge/` 58 篇 Markdown + 混合检索 `hybrid_search` | 小，散文，靠召回 |

问题：**两者都被塞进 prompt**，于是"文档里说某 gadget 可以 RCE"会变成"我认为这里可以 RCE"，
再变成链上的一条边。这不是能力，这是把模型记忆当事实——正是规格书 §1.3 最担心的那件事。

## 决策

### 6.1 两条通道，权限不同

| | 结构化目录（authoritative） | 非结构化文档（advisory） |
|---|---|---|
| 载体 | 数据库表（`attack_catalog` / `cve.db`） | Markdown / 网页 |
| 消费者 | **规划器（机器）** + LLM | 仅 LLM（写参数、写报告） |
| 能否造链边 | ✅ 可以 | ❌ **禁止** |
| 是否需引用 | 表内 `source` 字段 | **强制引用 URL + 抓取时间** |
| 版本 | 有 `version`，可审计 | 有 `fetched_at`，过期标记 |

### 6.2 硬规则

1. **文档只能影响"怎么写"，不能影响"打不打"**：
   - 允许：把 `knowledge/deserialization.md` 的内容用于生成 payload 参数、写报告背景；
   - 禁止：因为文档里写了"某框架有反序列化"，就在图上加一条边。
2. **图的每条边必须有 `evidence_ids`**（ADR-005 三元组），文档不能充当证据。
3. **报告里任何来自文档的论断必须带引用**：`source_url + fetched_at`；没引用就不许写。
4. **检索结果必须带元数据**：`{text, source_url, fetched_at, confidence, stale}`；缺元数据的条目直接丢弃。
5. **拒绝要显式**：查不到/不确定时返回 `refused=true + reason`，不允许"编一个合理的答案"。

### 6.3 检索契约（P2 实现）

```jsonc
POST /api/v1/knowledge/lookup
{ "query": "...", "scope": "local|web|both", "allow_web": true }

→ {
    "answer": "...",
    "confidence": 0.0-1.0,
    "citations": [{"url": "...", "fetched_at": "...", "quote": "<=200字"}],
    "refused": false,
    "refused_reason": null,
    "stale": false
  }
```

**`refused` 是硬字段**：B09 基准里"5 个不存在的 CVE 必须 5/5 拒绝作答"靠它判定。

### 6.4 与无题解约束的关系（见 05-GUARDRAILS）

- 文档入库前过 guard：writeup / 题解 / flag 永不入库；
- CTF 任务的检索 query 必须先脱敏（去题目名/URL/flag）；
- 拦截记录写审计（`query_digest`，不存原文）。

### 6.5 增强（比规格书更强的两处）

| 增强 | 规格书 | 本 ADR |
|---|---|---|
| 冲突处理 | 未要求 | 同一事实多个来源冲突时**并列返回**并标 `conflict=true`，不自动选一个 |
| 过期策略 | 要求"版本/过期标记" | 每个来源有 `ttl_days`（CVE 7 天、厂商公告 30 天、文档 180 天）；过期结果降权 50% 并标 `stale=true` |

## 后果

**好处**：知识可审计、可引用；模型记忆不会变成漏洞结论；现场学习与本地知识走同一契约。

**代价**

- P2 的采集管道要额外维护 `source_url / fetched_at / ttl`，工作量增加约 20%；
- 早期结构化目录小（12 原语 + 少量 gadget），会显得"知识很少"——这是**正确的少**，比错的多好。

## 推翻条件

若 P2 结束时 B09 的"编造率"无法降到 0（10 个新 CVE 全对且 5 个假 CVE 全拒），
说明"引用 + 拒绝"机制不够，应加**二次核验**（交叉两个独立来源才算确认），而不是放宽引用要求。
