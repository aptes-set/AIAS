# 全量 CALL-SITE 审计 prompt（给新会话）

> 复制下面整段给新会话。仓库：`D:\projects\AIAS`，HEAD 应为 `5a5547b`（v9.0.0 tag 在 `bfbcf84` 之后）。
> 目标：**找出所有「写了、有测试、但没接入真实 AI 运行链路」的功能**，给出证据，不改代码（只写审计报告）。

---

## 背景（必须知道，但不要当作结论——要去代码里复核）

- 项目 9.0.0 已发布，26 行对等覆盖表显示 100%。
- 但这个 100% 的口径是「实现存在 + 单测绿 + 被 import 过」，**不等于「在 AI 主循环里真的被调用」**。
- 已知的一个例子（待复核）：
  - 探索图 `ExplorationGraph` 在 `service._graph_for` 里被用（是真运行链路的一部分）；
  - 资产图 `AssetGraph` 被 `asset_service` / `routers/assets.py` / `traffic_boot` / `enrich` / `scopesentry` 用着，
    但 `worker.py` / `reasoner.py` / `service.py` 里几乎不引用它（`service.py` 只有一句注释）；
  - `ExplorationGraph.add_asset()` 全仓无调用方；`add_intent(anchors=...)` 无调用方传 anchors；
  - `MatrixBridge` 只在 `tests/test_attack_matrix.py` 里被使用；
  - `attack_matrix.py` 只被 `asset_graph.py` 末尾 import 一次（为了桥），worker/service 不引用。
- **不要只查这几个**。目标是全量。

## 先定义：什么叫「真实 AI 运行链路」

以代码为准，先读这些文件确认入口（不要凭印象）：

```text
ai-platform/app/main.py
ai-platform/app/routers/runtime.py  （HTTP 触发 runtime.step 的入口）
ai-platform/app/runtime/worker.py   （tick 循环：_process_task → _intent_plan → _parallel_step / step）
ai-platform/app/runtime/service.py  （step / step_many / reasoning 主流程）
ai-platform/app/runtime/reasoner.py （LLM 决策）
ai-platform/app/runtime/tool_router.py（工具路由/工具表）
ai-platform/app/agent/*.py          （工具实现、planner、executor 等）
```

把「AI 运行链路」定义为**从任务 tick / step 入口出发，能通过静态或明确的动态调用到达的代码**。

分四类判定，每个模块/功能必须归一类：

| 判定 | 含义 |
|---|---|
| **R1 运行时可达** | 从 worker/service/reasoner/tool_router 的调用链能到达，且真的被执行 |
| **R2 仅 API/数据管道** | 只被 HTTP 路由、流量录制、enrich、同步等间接链路使用；AI 决策链不读它 |
| **R3 仅测试** | 只有 unit/contract test 里 new/调用，生产入口不引用 |
| **R4 孤立** | 只有定义、同包 `__init__`、或纯注释引用；无生产调用方 |

## 方法（必须这样做，不许只 grep 名字就下结论）

1. **枚举全部模块与公开符号**：`ai-platform/app/` 下所有 `.py`，静态提取 `class`/`def` 及文件路径。
2. **建立调用图**：写一个可复跑的 AST 脚本（放 `scripts/`），从入口文件出发解析 import 和调用：
   - `import x` / `from x import f` / `x.f()` / `f()`；
   - **动态分发必须单独处理**：工具注册表/工具名 manifest、`getattr(...)`、FastAPI 路由注册、
     `asyncio.create_task`、回调注入（`client`/`emit`/`adder` 参数）、字符串拼名（如 `run_<name>`）；
     对动态点逐个人工确认（在报告里标出你是如何确认的）。
3. **可达性计算**：从入口集（worker/service/reasoner/tool_router + routers/runtime + main 的 lifespan/background loop）做 BFS；
   把「可达模块」与「全部模块」做差集。
4. **测试使用统计**：对差集里的每个符号，找出 `tests/` 里对它的调用点（`grep`/AST），证明是「仅测试」还是「孤立」。
5. **按 26 行清单分组**：`docs/ARTEX-COVERAGE-CHECKLIST.md` 的 A1–A9 / B1–B17 每行对应哪些模块、
   该行哪些功能是 R1 / R2 / R3 / R4；给出每行的「运行时可达率」。
6. **产出报告**：`docs/AUDIT-CALLSITE-2026-12-15.md`，包含：
   - 入口点清单 + 方法 + 脚本路径 + 复跑命令；
   - 全量模块分类表：模块 | 符号 | 实现位置(file:line) | 调用方（file:line） | 判定(R1–R4) | 证据（命令/片段摘要）；
   - **只列值得注意的**：R3/R4 全部列出；R2 里「AI 决策不读、只数据管道写」的单独列；
   - 26 行的运行时可达率与「按运行时可达重新算的完成度」（例如 `覆盖 × 可达率`）；
   - 最严重的 10 个缺口（按对 AI 能力的影响排序：资产图/矩阵/证据链/上下文/verifier 等）；
   - 门禁盲区：为什么 `WIRING` 没抓到（引用 `scripts/acceptance_gate.py` 的 `c_WIRING` 实现）；
   - 建议的 CALL-SITE 门禁设计（只写设计，不改 gate，除非另说）；
   - 「之前 100% / 对等 / 更强」的说法哪些被证伪，如实写。

## 硬规则（防幻觉）

- **每一条结论必须能落到 `文件:行` 或一段命令输出**；给不出就别写。
- 区分 **import ≠ 调用**；区分 **HTTP 路由调用 ≠ AI 决策链调用**；区分 **测试里调用 ≠ 运行时调用**。
- 不许把 `docs/` 里的自述当作事实；一律以代码为准。
- 发现动态调用（工具表/字符串名/回调）时，要写清「谁注册的、谁触发」，不要猜。
- **不要修改生产代码、不要 git commit、不要 push**；只写审计报告（和可复跑的审计脚本）。
- 报告用中文，代码标识符/命令原样保留。
- 结束时报：模块总数、R1/R2/R3/R4 数量、最严重缺口 top 10、重新算的完成度。

## 可参考的审计命令（示例，自行完善）

```powershell
cd D:\projects\AIAS
$env:PYTHONIOENCODING='utf-8'

# 已知线索，自己复核（不是结论）
Select-String -Path ai-platform\app\runtime\worker.py,ai-platform\app\runtime\reasoner.py -Pattern 'asset' -CaseSensitive:$false
Select-String -Path ai-platform\app\runtime\exploration.py -Pattern 'def add_asset|anchors'
Get-ChildItem ai-platform\app -Recurse -Filter *.py | Select-String -Pattern 'MatrixBridge|attack_matrix'
Get-ChildItem ai-platform\app -Recurse -Filter *.py | Select-String -Pattern 'add_asset\('
Get-ChildItem ai-platform\app -Recurse -Filter *.py | Select-String -Pattern 'add_intent\([^)]*anchors'

# 门禁 WIRING 的实现（看它到底查什么）
Select-String -Path scripts\acceptance_gate.py -Pattern 'def c_WIRING' -Context 0,45
```

## 输出示例（表格列）

| 模块 | 符号 | 实现 | 调用方 | 判定 | 证据 |
|---|---|---|---|---|---|
| runtime/asset_graph.py | AssetGraph.upsert_asset | asset_graph.py:xxx | routers/assets.py:95, asset_service.py:xxx | R2（仅 API/管道） | 命中命令…；worker/reasoner 0 处 |
| runtime/exploration.py | ExplorationGraph.add_asset | exploration.py:761 | 无 | R4 | `add_asset(` 仅定义处命中 |
| runtime/attack_matrix.py | MatrixBridge.sync | asset_graph.py:1351 | tests/test_attack_matrix.py:408 | R3 | 全仓 grep |
| runtime/exploration.py | ExplorationGraph.add_intent | exploration.py:722 | service.py:1313（无 anchors） | R1（anchors 分支 R4） | … |
