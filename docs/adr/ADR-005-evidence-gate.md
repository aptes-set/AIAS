# ADR-005 · 证据门禁：control / probe / signal 三元组

- 状态：**已接受**（2026-10-30）
- 约束阶段：P1（判定器改造）、P3（链边校验）、P5（每域判定器）
- 相关：ADR-001、ADR-003

## 背景

`app/agents/verification.py::judge_expectation` 现在是"确定性判定优先，不成立让 LLM 兜底"。
问题在于：**只要 LLM 参与"是否成立"的判断，幻觉就会进 finding，再进报告，最后进经验库**——
污染是级联的，而且几乎不可逆（经验库会被错误结论反复强化）。

## 决策

### 5.1 确认必须由三元组构成，缺一不可

| 元素 | 定义 | 要求 |
|---|---|---|
| **control**（对照） | 与 probe 同形但输入"干净"的请求 | 同一会话、同一时间窗、同一路径，只换参数值 |
| **probe**（探测） | 带攻击输入的请求 | 就是"我以为能打穿"的那一发 |
| **signal**（信号） | control 与 probe 的**可计算差异** | 必须是机器可算的，不能是"看起来像" |

### 5.2 信号类型（白名单，可枚举）

```jsonc
{"kind": "status_diff",      "from": 200, "to": 500}
{"kind": "length_diff",      "ratio": 3.2}            // probe 长度 / control 长度
{"kind": "body_regex",       "pattern": "root:.*:0:0:"}
{"kind": "timing_diff",      "control_ms": 40, "probe_ms": 3200, "min_ratio": 5}
{"kind": "oob_callback",     "channel": "dns", "token": "abc123"}
{"kind": "hash_match",       "control_sha": "...", "probe_sha": "..."}   // 写入后回读
{"kind": "session_diff",     "control_role": "user", "probe_role": "admin"}
{"kind": "error_signature",  "pattern": "SQL syntax.*MySQL"}
{"kind": "header_diff",      "header": "Location", "equals": "https://attacker.tld"}
```

新增信号类型必须改这个白名单，**不允许**"其他"兜底——否则等于没有门禁。

### 5.3 状态机（替代现在的"LLM 说了算"）

```
observation ──(有 control，无 signal)──► candidate ──(有 control + signal)──► confirmed
     │                                        │
     └──────────(无 control)──────────────────┘
                    （永远到不了 confirmed，只能停在 candidate）
```

**规则**：

1. **没有 control → 最高只能到 `candidate`**；
2. **没有 signal → 只能是 `observation`，不能产出 finding**；
3. **只有 `confirmed` 才进报告正文、才写经验库、才能作为链的边**；
4. LLM **不得**设置 `status`。它只能写：影响叙述、修复建议、严重性建议（严重性由 ADR-003 推导，LLM 只能申辩）。

### 5.4 LLM 的合法位置

| 活动 | 允许 | 禁止 |
|---|---|---|
| 生成 probe 参数 | ✅ | — |
| 解释 signal 的含义（"这说明数据库报错回显"） | ✅ | — |
| 写影响与修复 | ✅ | — |
| 判断"是否成立" | ❌ | 一律由门禁判 |
| 在无 signal 时"补充判断" | ❌ | 这就是幻觉入口 |

### 5.5 对链的约束（P3）

一条边（原语执行）算"已验证"，同样需要三元组：

- `control`：该原语在**不满足前置**时的对照（例如不带 `../` 的请求）；
- `probe`：满足前置的请求；
- `signal`：差异。

**因此"无证据的链"在数据层面就不可能存在**——因为边就是由三元组构成的。

## 后果

**好处**

- 误报断崖式下降（大量"看起来像"的 finding 卡在 candidate）；
- 经验库只吸收 validated 的边，不会被污染；
- 报告里每一条 confirmed 都能给出"对照 vs 探测"的证据对，客户可复核。

**代价（必须提前讲清）**

- **短期 finding 数量会明显下降**。这不是能力退化，是把"噪音"从"信号"里分离出来；
- 判定器要重构：每个域都要能构造 control（有些场景没有天然对照，例如存储型 XSS 需要二次访问）；
- 需要"控制组不可得"的例外通道：显式标记 `control_unavailable_reason`，
  该 finding 只能到 candidate，**不允许**特批成 confirmed。

## 验收条件

1. `test_evidence_gate.py`：无 control → 不 confirmed；无 signal → 不 finding；两者齐全 → confirmed；
2. LLM 桩返回"我确认这是漏洞"时，门禁**不得**采信（用桩模拟）；
3. 现有 `test_verification.py` / `test_cp4_verification.py` 的用例全部映射到新状态机，语义不变或更严；
4. 1061 测试全绿（允许少量用例从 confirmed 降为 candidate —— 降级必须写进变更说明）。

## 推翻条件

若某域（如"逻辑漏洞"）确实无法构造对照，导致该域 solve rate 归零，则：
为该域定义**专用信号类型**（如 `state_diff`：订单状态从 A 变 B），
而不是放宽"没有 signal 也算确认"。
