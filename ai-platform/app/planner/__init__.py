"""原语图与链搜索（P3，ADR-001 / ADR-003）。

模型：
- **事实**：``(predicate, args)``，args 里 ``*`` 表示"任意值"（尚未确定具体路径）；
- **原语**：``preconditions -> effects``，args 里的 ``$var`` 表示"由绑定的变量填充"；
- **规划**：从当前事实集合出发做**前向 A* / 束搜索**，目标是让某个目标谓词成立。

输出不是"一条到终点的长链"，而是 **下一步最优动作 + 为什么 + 预期证据**（ADR-003 §3.4）。
"""
from app.planner.graph import (
    Fact,
    Graph,
    build_graph,
    clause_satisfied,
    default_graph,
    matches,
)
from app.planner.grounding import ground_observations
from app.planner.search import PlanResult, plan_next

__all__ = [
    "Fact",
    "Graph",
    "build_graph",
    "default_graph",
    "clause_satisfied",
    "matches",
    "ground_observations",
    "PlanResult",
    "plan_next",
]
