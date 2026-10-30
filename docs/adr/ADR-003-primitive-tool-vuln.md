# ADR-003 · 原语 / 工具 / 漏洞 / 战术四层收敛（增强版）

- 状态：**已接受**（2026-10-30）
- 约束阶段：P3（图）、P5（每域扩展）
- 相关：ADR-001、ADR-002

## 背景

系统里现在有**四套词汇**描述同一件事，它们各自为政：

| 词汇 | 位置 | 本质 | 现在的用途 |
|---|---|---|---|
| 工具 | `app/agent/tools.py`（23 个） | 实现手段 | LLM 选它 |
| 漏洞类型 | `finding.vuln_type`（sqli/idor/…） | 前置条件可满足的证据 | 报告分类 |
| 能力 | `app/research/chain.py::CAPABILITY`（19 条） | 原语 | 静态字典，不能搜索 |
| 战术 | `app/agents/attack_tree.py`（ATT&CK） | 叙事分类 | 报告叙事 |

后果很具体：`research/chain.py` 的 `EDGES` 是 **14 条硬编码边**，所以它永远只能是"查表"，
不可能搜索、不可能组合、不可能解释"为什么这条边成立"。

## 决策

**只有原语（Primitive）是图谱语言，其余三个降级。**

```
原语    = 状态转移契约：preconditions → effects（都是 ADR-002 的谓词模式）
   ├─ 工具   = 能实现一个或多个原语的执行器（实现细节，可替换）
   ├─ 漏洞   = "某前置条件可满足"的证据 + 它解锁哪个原语
   └─ 战术   = 只用于报告分类，不进图、不参与搜索
```

### 3.1 原语规格（`attack_catalog` 表，`kind='primitive'`）

```jsonc
{
  "id": "http.read_file",
  "name": "任意文件读取",
  "domain": "web",
  "preconditions": [
    {"predicate": "can_control_input", "args": {"kind": "path_or_param"}},
    {"predicate": "can_reach", "args": {"port": 80}}
  ],
  "effects": [
    {"predicate": "can_read_file", "args": {"path": "$target_path"},
     "bind": {"target_path": "from_param"}}
  ],
  "cost": {"requests": 1, "tokens": 0},
  "risk": "low",
  "required_tools": ["http_request", "raw_http"],
  "verification": {                       // 机器可判据（ADR-005 三元组）
    "signal": "body_regex|hash_match|length_diff",
    "control_required": true
  },
  "failure_modes": ["filtered_traversal", "not_found", "auth_required"],
  "retry_space": ["path_encoding", "path_deepening", "wrapper"],
  "source": "internal(knowledge:file-inclusion.md)",
  "version": 1
}
```

### 3.2 比规格书更强的三处

规格书 §7.1 只要求 `preconditions/effects/cost/risk/required_tools/evidence_schema/confidence/source`。
本 ADR 在此基础上加三项，都是**为了让搜索能真的跑起来**：

| 增强 | 作用 | 不做的后果 |
|---|---|---|
| `failure_modes` | 失败原因可枚举 → 自动生成**负事实**（`negated` 谓词），搜索不再重复踩坑 | 每次失败只能记字符串，无法参与推理 |
| `retry_space` | 限定"同一原语可换什么再试"（编码/深度/包装）→ 重试不需要 LLM | 失败后只能问 LLM，成本高且不可复现 |
| `verification` | 每个原语自带"怎么证明它成了" | 只能靠人判断，ADR-005 无法落地 |

### 3.3 漏洞（Finding）的新定义

Finding 不再是"漏洞类型 + 严重性"的孤儿记录，而是**解锁证据**：

```jsonc
{
  "vuln_type": "path_traversal",
  "unlocks": [{"predicate": "can_read_file", "args": {"path": "*"}}],
  "evidence_triad": {"control": 8810, "probe": 8811, "signal": {...}},
  "severity": "high",        // 由"解锁了哪个原语 + 影响了哪类数据"推导，不是拍脑袋
  "confidence": 0.92
}
```

严重性推导规则（替代现在的经验分档）：

```
severity = f(原语的 effects 的"最高价值谓词", has_data 的数据类别, is_privileged 的级别)
例：can_exec_cmd + is_privileged(root) → critical
    can_read_file(配置) + has_secret(db) → critical
    can_read_file(公开模板)            → low
```

**好处**：同一个"文件读取"在"读模板"和"读 `.env`"下自动分出 low / critical，
不再依赖人工填 severity，也不会出现"全部 critical"的评分通胀。

### 3.4 链的输出

链 = `attack_state` 里从入口到目标的**有向路径**，不落库、按需派生（见 04-CONTRACTS §2.6）。

但**对外输出不是"一条大链"，而是"下一步"**：

```jsonc
{
  "next": {"primitive": "http.read_file", "bind": {"target_path": "/var/www/.env"},
           "why": "已确认 can_control_input(path) 且目标可读 .env（同类路径已验证）",
           "expected_evidence": {"signal": "body_regex", "pattern": "DB_PASSWORD"}},
  "alternatives": [...],
  "blocked": [{"primitive": "cmd.exec", "missing": ["can_write_file"]}],
  "confidence": 0.8
}
```

理由：真实渗透是逐步验证的；一次给 8 步的链，7 步都是猜的，还会诱发"无证据的链"。

## 后果

**好处**：P5 每加一个域只需"原语 + 工具 + 判定器"三样；severity 可推导；失败可参与推理。

**代价**：`attack_chain.py` / `attack_tree.py` / `research/chain.py` 要从"推理解释者"降级为"报告视图"，
需要改它们的调用点（P3 里做，保留 API 兼容）。

## 推翻条件

若 12 条 v0 原语在三条链上都无法覆盖一个真实步骤，则说明原语粒度错了——
**先拆/并原语，不要回退到"漏洞列表 + 叙事"。**
