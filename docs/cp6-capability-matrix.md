# CP-6 能力矩阵（业务状态空间 / TDG / 规则违反倒推）

> 口径：**无靶机环境**。只登记"逻辑跑通 + 单测/离线闭环"的能力；真实业务系统结论一律「待验证」。
>
> 版本：Sentinel-X 6.0 · CP-6（2026-10-30 凌晨）

## 1. 能力总览

| 能力 | 模块 | 验证方式 | 判定依据 | 状态 |
|---|---|---|---|---|
| 业务实体建模 | `business/models.py` | 8 套内置模板（order/payment/refund/balance/coupon/cart/inventory/user） | states / transitions / rules | 完成 |
| API 绑定 | 同上 | 从信号提取 URL 与路径，按动作关键词绑定转移 | 未命中的转移记 `unbound`，不编造路径 | 完成 |
| 状态可达性 | `business/state_space.py` | BFS 可达 / 不可达状态 | 图算法 | 完成 |
| 路径与环 | 同上 | `path_between` / `cycles` | 图算法 | 完成 |
| 覆盖计划 | 同上 | 多次"从初始状态出发"的遍历（每次等价新建对象） | `runs` / `covered` / `remaining` | 完成 |
| 非法状态跳跃 | 同上 | 从可达状态直接调用后置动作（如未支付直接发货） | `skip_count` / `skip_steps` | 完成 |
| TDG | `business/tdg.py` | 转移依赖图：状态衔接 + effect/precondition | topo / deps / critical_path / unsatisfiable | 完成 |
| 规则违反倒推 | `business/rules.py` | 从 6 类不变量倒推动作序列（状态绕过/幂等/负数金额/金额篡改/数量/越权赋值） | 步骤 + judge 规格；缺 API 记 missing | 完成 |
| 业务判定 | `business/judges.py` | 状态绕过 / 重复生效 / 余额不变量 / 金额不一致 / 数量 / 角色越权 | 响应状态 + JSON 字段 | 完成 |
| 多步对象 id 传递 | `agents/steps.py` | `{{s1.json.id}}` 占位符从上一响应解析 | 解析失败置空，不把占位符发给目标 | 完成 |
| 规划与接口 | `business/planner.py` / `routers/agent.py` | `/pentest/plan` family=business + `/pentest/business/analyze` | 分支 / 状态空间 / TDG / 假设 | 完成 |

## 2. 安全边界

1. **只做验证动作**：负数金额、重复提交、跳过前置状态；不执行转账/发货/删除等真实业务操作。
2. **不并发**：竞态类只做"顺序重放"（idempotency），不发送并行请求（并行执行器留给后续）。
3. **不改状态机外的系统**：所有请求都是业务 API，不碰数据库/消息队列。
4. **判定 fail-closed**：响应无目标字段、状态码歧义一律 `uncertain`；`success` 仍需 `evidence_ref` 才能进 Finding。
5. **不编造 API**：转移未绑定到信号中的 URL 时，假设标 `missing`、不生成执行分支。

## 3. 接口

| 方法 | 路径 | 说明 |
|---|---|---|
| POST | `/api/v1/agent/users/{uid}/pentest/business/analyze` | 业务模型分析：状态空间 / TDG / 规则假设（纯本地） |
| POST | `/api/v1/agent/users/{uid}/pentest/plan` | `family=business` 时返回业务验证分支；支持自定义 `model` / `entity` |

后端代理：`/api/ai/orchestrator/business/analyze`；前端「分支规划」下拉已加“业务状态”与实体输入。

## 4. 验证证据（本窗口实测）

| 项 | 结果 |
|---|---|
| CP-6 单测子集 | **64 passed**（models/state_space/tdg/rules/judges/steps/planner/concurrency/chain-feedback/api） |
| `scripts/cp6_smoke.py` | **17/17 PASS**（容器内离线） |
| ai-platform 全量 | **718 passed** |
| engine 全量 | **152 passed** |
| 前端 vitest | **15 passed**（CP-6 未改组件逻辑） |
| `scripts/cp6_verify.ps1` | **ALL GREEN** |

复跑：

```powershell
powershell -File D:\projects\sentinel\scripts\cp6_verify.ps1
```

## 5. 待验证（需要真实业务系统）

| 项 | 已就绪 | 待验证 |
|---|---|---|
| 状态绕过 | 非法跳跃检测 + 多步分支 | 真实订单/支付状态机与前置校验 |
| 金额篡改 | create→pay 多步 + 金额对比 | 真实金额校验与支付网关 |
| 重复生效 | 固定幂等键 + 原样重放 | 真实幂等实现 |
| 余额/库存不变量 | before/action/after 三步 | 真实账户与库存服务 |
| 越权赋值 | profile 更新 + 回读 | 真实字段白名单 |

## 6. 已知限制

- 内置模板是**启发式**（电商/支付/账户为主）；非标准业务需要传自定义 `model`。
- API 绑定依赖信号里出现真实 URL；没有创建接口时，状态绕过只能直接调用后置动作（会少一个前置对象）。
- 竞态已支持**真并发**（5 路同组请求），但业务侧仍可能因限流/锁让结果落 uncertain。
- 状态跟踪依赖响应里的对象 id（`{{s1.json.id}}`）；响应不含 id 时后续步骤会退化。

## 7. CP-6 补强（2026-10-30）

| 缺口 | 处理 |
|---|---|
| 竞态只做顺序重放 | `Branch.steps` 增加 `group`：同组步骤 `asyncio.gather` **真并发**；新增 `judge_concurrent`；幂等/库存规则自动生成 5 路并发分支 |
| 攻击链缺口不回喂 | `attack_chain.next_targets`（战术→漏洞类型）+ Orchestrator 中途 `planner.run(gaps=...)`；`stats.next_targets` 落库 |
| 业务 API 绑定 | 已按信号 URL 关键词绑定；未绑定转移记 `unbound`，不编造路径（保持） |
| 模板启发式 | 保留内置模板 + `/pentest/plan` 自定义 `model`（states/transitions/rules） |
