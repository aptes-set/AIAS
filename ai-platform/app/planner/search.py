"""前向搜索：从当前事实到目标谓词的最短可验证路径（ADR-001）。

算法：**带成本的 BFS/束搜索**（默认束宽 24、深度 ≤6）。
为什么不用 A*：在这里成本和"距离目标"的启发都不准，A* 的启发函数还不如
"先按成本排序 + 限制深度"来得稳；等有了真实成本数据再换。

输出契约（ADR-003 §3.4）：

    {"found": true,  "path": [...], "next": {...}, "cost": n}
    {"found": false, "blocked": [{"primitive": ..., "missing": [...]}]}
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field
from itertools import islice

from app.planner.graph import Fact, Graph, clause_satisfied, default_graph, matches

MAX_DEPTH = 6
BEAM_WIDTH = 24


@dataclass
class Step:
    primitive: str
    name: str
    risk: str
    produces: list[dict] = field(default_factory=list)
    cost: int = 0
    verification: dict = field(default_factory=dict)

    def as_dict(self) -> dict:
        return {
            "primitive": self.primitive,
            "name": self.name,
            "risk": self.risk,
            "produces": self.produces,
            "cost": self.cost,
            "verification": self.verification,
        }


@dataclass
class PlanResult:
    found: bool
    goal: dict
    path: list[Step] = field(default_factory=list)
    cost: int = 0
    blocked: list[dict] = field(default_factory=list)
    reason: str = ""

    # ---------------------------------------------------------------- 输出

    def next_action(self) -> dict:
        if not self.found or not self.path:
            return {}
        head = self.path[0]
        return {
            "primitive": head.primitive,
            "name": head.name,
            "risk": head.risk,
            "expected_evidence": head.verification,
            "why": f"执行它可以产出 {', '.join(p['predicate'] for p in head.produces)}",
        }

    def as_dict(self) -> dict:
        return {
            "found": self.found,
            "goal": self.goal,
            "path": [s.as_dict() for s in self.path],
            "next": self.next_action(),
            "cost": self.cost,
            "blocked": self.blocked,
            "reason": self.reason,
        }


def _state_key(facts: list[Fact]) -> tuple:
    return tuple(sorted(f"{f.predicate}|{f.args}" for f in facts))


def _merge(existing: list[Fact], new: list[Fact]) -> tuple[list[Fact], bool]:
    """合并事实：已存在的（同谓词且参数兼容）不重复加。返回 (合并后, 是否有新增)。"""
    merged = list(existing)
    changed = False
    for fact in new:
        if any(f.predicate == fact.predicate and _compatible(f, fact) for f in merged):
            continue
        merged.append(fact)
        changed = True
    return merged, changed


def _compatible(a: Fact, b: Fact) -> bool:
    return matches(a, {"predicate": b.predicate, "args": b.args_dict}) and \
        matches(b, {"predicate": a.predicate, "args": a.args_dict})


def plan_next(
    facts: list[Fact],
    goal: dict,
    *,
    graph: Graph | None = None,
    max_depth: int = MAX_DEPTH,
    beam_width: int = BEAM_WIDTH,
    excluded: frozenset[str] = frozenset(),
) -> PlanResult:
    """找一条从 ``facts`` 到 ``goal`` 的最短路径（按成本近似）。

    ``excluded``：已被证否/失败过的原语 id，搜索时直接剪枝（负经验）。
    """
    graph = graph or default_graph()
    if not goal or not goal.get("predicate"):
        return PlanResult(False, goal, reason="goal 未指定")

    if clause_satisfied(goal, facts):
        return PlanResult(True, goal, path=[], cost=0)

    start = _state_key(facts)
    queue: deque[tuple[list[Fact], list[Step], int]] = deque([(list(facts), [], 0)])
    visited = {start}

    while queue:
        current_facts, path, cost = queue.popleft()
        if len(path) >= max_depth:
            continue

        candidates = [p for p in graph.applicable(current_facts) if p.id not in excluded]
        candidates.sort(key=lambda p: (p.cost_requests, len(p.effects)))

        for prim in islice(candidates, beam_width):
            effects = graph.apply(prim, current_facts)
            merged, changed = _merge(current_facts, effects)
            if not changed:
                continue
            key = _state_key(merged)
            if key in visited:
                continue
            visited.add(key)

            step = Step(
                primitive=prim.id,
                name=prim.name,
                risk=prim.risk,
                produces=[{"predicate": e["predicate"], "args": e.get("args", {})}
                          for e in prim.effects],
                cost=prim.cost_requests,
                verification={"signal": prim.signal, "control_required": prim.control_required},
            )
            new_path = path + [step]
            new_cost = cost + prim.cost_requests

            if clause_satisfied(goal, merged):
                return PlanResult(True, goal, path=new_path, cost=new_cost)
            queue.append((merged, new_path, new_cost))

    return PlanResult(False, goal, blocked=_blocked_hints(graph, facts, goal),
                      reason="在当前事实下找不到可执行路径")


def explain_gap(
    goal: dict,
    facts: list[Fact],
    *,
    graph: Graph | None = None,
    depth: int = 2,
    max_items: int = 6,
) -> list[str]:
    """反向规划（从目标倒推）：即使走不通，也告诉人"先拿什么"。

    例：`has_session(admin) ← auth.session_forge（还缺 has_secret）`
        `  has_secret ← http.read_file（还缺 can_control_input）`
    """
    graph = graph or default_graph()
    lines: list[str] = []

    def visit(clause: dict, level: int, seen: frozenset[str]) -> None:
        if len(lines) >= max_items or not isinstance(clause, dict):
            return
        predicate = clause.get("predicate")
        if not predicate or clause_satisfied(clause, facts):
            return
        # 已有同名谓词但参数不匹配：这比"没有生产者"更有信息量
        same = [f for f in facts if f.predicate == predicate]
        if same:
            have = ", ".join(f"{k}={v}" for k, v in same[0].args) or "-"
            want = ", ".join(f"{k}={v}" for k, v in (clause.get("args") or {}).items()) or "-"
            lines.append("  " * level + f"{predicate}：已有（{have}），但需要（{want}）")
            return
        producers = sorted(graph.producers(predicate), key=lambda p: (p.cost_requests, len(p.preconditions)))
        if not producers:
            lines.append("  " * level + f"{predicate}：目录里没有能产出它的原语")
            return
        prim = producers[0]
        missing = [c for c in prim.preconditions if not clause_satisfied(c, facts)]
        suffix = ""
        if missing:
            suffix = "（还缺 " + ", ".join(c.get("predicate", "?") for c in missing) + "）"
        lines.append("  " * level + f"{predicate} ← {prim.id}{suffix}")
        if level >= depth:
            return
        for clause_missing in missing[:3]:
            name = clause_missing.get("predicate") or ""
            if name in seen:
                continue
            visit(clause_missing, level + 1, seen | {predicate})

    visit(goal, 0, frozenset())
    return lines[:max_items]


def _blocked_hints(graph: Graph, facts: list[Fact], goal: dict) -> list[dict]:
    """没找到路径时，告诉调用方"缺什么"——这比一句"失败了"有用得多。"""
    hints: list[dict] = []
    for prim in graph.producers(goal.get("predicate", ""))[:5]:
        missing = graph.missing(prim, facts)
        hints.append({
            "primitive": prim.id,
            "name": prim.name,
            "missing": [{"predicate": c["predicate"], "args": c.get("args", {})} for c in missing],
        })
    if not hints:
        hints.append({"primitive": "", "missing": [goal], "why": "没有任何原语能产出该目标"})
    return hints
