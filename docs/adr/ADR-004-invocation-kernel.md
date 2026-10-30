# ADR-004 · 工具与 invoke 解耦，唯一执行咽喉

- 状态：**已接受**（2026-10-30）
- 约束阶段：P1（审批/审计）、P2（知识）、P4（沙箱/出站）
- 相关：ADR-001、ADR-005

## 背景

`app/agent/executor.py::execute_tool` 已经是**唯一入口**：23 个工具全部从这里分发，我逐一核对过。
这在架构上是个奢侈品——它就是天然的咽喉点。

但它现在只做分发。于是治理要"每个工具各写一遍"，结果必然是漏：

| 现状 | 证据 |
|---|---|
| 出站策略有，但没强制 | `app/security/egress.py` 存在，工具层不调用 |
| 授权只提示不拦截 | `scan_task.authorization_ref` 缺失只 WARN |
| 没有审批 | 全仓 grep 不到 approval 逻辑 |
| 证据留档靠工具自觉 | 有的工具写 `http_exchange`，有的不写 |
| 有工具 schema 但没有实现 | `captcha_submit` 定义了 schema，却不在 `ALL_TOOLS`、也没有 handler —— **死代码**，靠"没人把它加回列表"来避免出错 |

## 决策

把 `execute_tool` 升级为**唯一执行内核**，并把"工具实现"与"invoke 流程"彻底解耦。

### 4.1 分层

```
app/kernel/
  types.py      # Invocation / Decision / ToolSpec / InvocationContext
  registry.py   # ToolSpec 注册表（名字 → handler + 元数据），纯数据
  policy.py     # 策略链：Scope / Approval / Budget / Egress，每个都是可插拔 stage
  invoke.py     # 唯一编排：resolve → policy → execute → post-hooks
  hooks.py      # 证据留档 / 审计 / 事实落地（P3 接 grounding）
app/agent/
  executor.py   # 只剩"工具实现"（_dispatch_*）+ 注册 + 一个薄适配器
  tools.py      # LLM 看到的 JSON Schema（不变）
```

**关键**：`kernel` **不 import** `executor`。注册方向是 `executor → kernel`（executor 在模块尾把自己注册进去）。
这样避免循环依赖，也让"工具实现"可以随时替换/新增而不动内核。

### 4.2 十六步流水线（当前只落地前半，后半留钩子）

```python
async def invoke_tool(name, args, ctx):
    spec = registry.get(name)          # 1. 解析规格
    if not spec: return unknown_tool(name)
    inv = Invocation(spec, args, ctx)

    for stage in POLICY_STAGES:        # 2~5. 策略链（scope→approval→budget→egress）
        d = await stage.check(inv)
        if d.denied:  return blocked(d)          # 返回 {"blocked":true,"rule":...}
        if d.deferred: return needs_approval(d)  # 返回 {"pending_approval":id}

    result = await spec.call(inv)      # 6. 执行（唯一真正干活的点）
    result = await hooks.after(inv, result)      # 7. 证据/审计/事实落地
    return result
```

### 4.3 策略接口（默认全放行，按阶段收紧）

```python
class Policy(Protocol):
    name: str
    async def check(self, inv: Invocation) -> Decision: ...

Decision.allow()                    # 放行
Decision.deny(rule, reason)         # 拒绝（返回给 LLM 可读原因，避免它反复重试）
Decision.defer(approval_id, reason) # 挂起，等人工审批（P1）
```

| Stage | 现在（P1） | 后续 |
|---|---|---|
| `ScopePolicy` | 放行（记日志） | Engagement 的 targets/exclusions 强制 |
| `ApprovalPolicy` | 放行（`requires_approval=False`） | `high/critical` 风险原语挂起 |
| `BudgetPolicy` | 放行（计数） | 请求/时间/token 三线，超限停止并写 `stop_reason` |
| `EgressPolicy` | 放行（记目标） | 唯一出口，白名单强制（P4） |

> 默认全放行是**刻意的**：先保证 1061 个测试与线上行为不变，再逐条打开开关。
> 每条策略的开关用 `settings.kernel_<policy>_enabled`，默认 off；ADR 要求"可灰度可关闭"。

### 4.4 错误契约（不变，向后兼容）

| 情形 | 返回 | 为什么不变 |
|---|---|---|
| 未知工具 | `{"error": "unknown tool: X"}` | 现有 LLM 提示词已依赖这个措辞 |
| 已知未实现 | `{"error": "tool not implemented: X"}` | 保留此分支；当前无工具命中（`captcha_submit` 不在 `TOOL_NAMES`，走不到这里） |
| 工具抛异常 | `{"error": "TypeName: msg"}` | 现有测试/日志解析依赖 |
| 策略拒绝 | `{"blocked": true, "rule": ..., "reason": ...}` | **新增**，LLM 需要看到原因 |

### 4.5 一条硬规矩

**任何出网/落盘/起进程的动作，必须经过 `invoke`。**
不允许工具内部自己 `httpx.get` 出网（现在 `_http_post/_http_get` 是内部实现，需在 P4 收口到 egress 代理）。
这条规矩由测试守护：`test_kernel_coverage.py` 扫描 `app/agent/executor.py`，
发现 `httpx.` 直接调用就失败（P4 加）。

## 后果

**好处**

- P1 的审批门禁、P4 的出站管控、审计、证据留档，**各只在一个地方实现一次**；
- 新增工具只需：实现 handler → 注册 ToolSpec → 加 JSON Schema，不碰内核；
- `TOOL_NAMES`（给 LLM 看）与 registry（能执行）不一致时，测试会立刻发现
  ——`captcha_submit` 那种"schema 有、实现没有、靠没人加回列表来兜底"的状态不会再悄悄复发。

**代价**

- 一次重构，触及编排入口；必须保证 1061 测试全绿（本文档的验收条件）；
- 策略链是 async 的，每个策略多一次 await（可忽略，都是内存判断）。

## 验收条件

1. `TOOL_NAMES` 与 registry 的键集合**完全一致**（新增测试守护）；
2. `execute_tool` 的对外行为逐字不变（含错误字符串）；
3. 现有 90 处测试对 `_dispatch_*` / `executor.httpx` 的直接引用**不受影响**；
4. 1061 测试全绿。

## 推翻条件

若策略链让单次工具调用 P95 增加 >5%（用现有性能基线测），则合并 stage 或改成同步。
**性能不是不做的理由，是优化的目标。**
