# 归档测试（P10，2026-12-09）

这些测试覆盖的是**已退役的旧控制面**：旧 `pentest` / `orchestrator` / `branches` /
`verification` API。它们依赖 `app/routers/agent.py`（未挂载的旧路由，P10 已删除）
与被 P12 重写替代的旧 `app.agents` 算法栈。

## 为什么归档而不是删

- 保留“当年断言了什么”的历史，便于对照 P12 新判定器是否覆盖了同样的语义；
- 直接删除会让 `docs/acceptance/known-red.json` 的 27 条预期失败失去出处。

## 现在对应的能力在哪

| 旧测试 | 现行实现 |
|---|---|
| `test_cp4_api.py`（JWT/OAuth/GraphQL/IDOR 旧 API） | P12-A 工具 + 404 契约（`/api/v1/agent/*` 不再注册） |
| `test_cp5_api.py`（upload/LFI/反序列化旧 API） | P12-B 工具 + 判定器 |
| `test_cp6_api.py`（业务模型/TDG 旧 API） | P12-C 工具 + 判定器 |
| `test_pentest_api.py`（旧 pentest 启动/停止） | TaskRuntime `/api/v1/tasks/**` |
| `test_ai_strategy.py` / `test_cve_planner.py`（旧编排策略） | P12-D 机制库 + 攻击链 |

## 恢复方式

```powershell
git mv tests/archive/<file> tests/<file>
# 同时需要恢复被引用的旧模块（app/routers/agent.py 等），否则收集阶段就会报 ModuleNotFoundError
```
