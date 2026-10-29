"""TDG（Transition Dependency Graph）：转移依赖图 + 拓扑调度。

节点是"状态转移"而不是状态；边表示"必须先完成 u 才能做 v"：
- 状态衔接：u.to == v.from；
- 显式依赖：u 的 effect 出现在 v 的 preconditions 里。

产出：
- topo：可执行顺序（有环时给出环，不强行排序）；
- unsatisfiable：前置状态不可达的转移（说明模型/绑定缺数据）；
- critical_path：最长依赖链（遍历成本下界）；
- plan_to：到达某转移的最短状态路径。
"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Optional

from app.agents.business.models import BusinessModel, Transition
from app.agents.business import state_space


@dataclass
class TransitionNode:
    key: str
    action: str
    from_state: str
    to_state: str
    api: str = ""
    method: str = "POST"
    deps: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key, "action": self.action, "from": self.from_state,
            "to": self.to_state, "api": self.api, "method": self.method,
            "deps": list(self.deps),
        }


@dataclass
class TDG:
    entity: str
    nodes: list[TransitionNode]
    edges: list[dict[str, str]]
    topo: list[str]
    cycles: list[list[str]]
    unsatisfiable: list[str]
    dead_ends: list[str]
    critical_path: list[str]
    _by_key: dict[str, Transition] = field(default_factory=dict)

    def node(self, key: str) -> Optional[TransitionNode]:
        return next((n for n in self.nodes if n.key == key), None)

    def dependencies(self, key: str) -> list[str]:
        seen: set[str] = set()
        stack = [key]
        while stack:
            cur = stack.pop()
            node = self.node(cur)
            if node is None:
                continue
            for d in node.deps:
                if d not in seen:
                    seen.add(d)
                    stack.append(d)
        return sorted(seen)

    def plan_to(self, key: str, model: Optional[BusinessModel] = None) -> list[str]:
        node = self.node(key)
        if node is None or model is None:
            return []
        pre = state_space.path_between(model, model.initial, node.from_state)
        if pre is None:
            return []
        return [t.key for t in pre] + [key]

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity": self.entity,
            "nodes": [n.to_dict() for n in self.nodes],
            "edges": self.edges,
            "topo": self.topo,
            "cycles": self.cycles,
            "unsatisfiable": self.unsatisfiable,
            "dead_ends": self.dead_ends,
            "critical_path": self.critical_path,
        }


def _deps_for(model: BusinessModel, t: Transition) -> list[str]:
    deps: list[str] = []
    for u in model.transitions:
        if u is t:
            continue
        if u.to_state == t.from_state:
            deps.append(u.key)
        elif t.preconditions and any(e in t.preconditions for e in u.effects):
            deps.append(u.key)
    return deps


def build_tdg(model: BusinessModel) -> TDG:
    nodes = [
        TransitionNode(
            key=t.key, action=t.action, from_state=t.from_state, to_state=t.to_state,
            api=t.api, method=t.method, deps=_deps_for(model, t),
        )
        for t in model.transitions
    ]
    edges = [{"from": d, "to": n.key} for n in nodes for d in n.deps]

    indeg = {n.key: 0 for n in nodes}
    by_key = {n.key: n for n in nodes}
    for n in nodes:
        for d in n.deps:
            if d in indeg:
                indeg[n.key] += 1
    queue = [k for k, v in indeg.items() if v == 0]
    topo: list[str] = []
    while queue:
        cur = queue.pop(0)
        topo.append(cur)
        for n in nodes:
            if cur in n.deps:
                indeg[n.key] -= 1
                if indeg[n.key] == 0:
                    queue.append(n.key)

    cycles: list[list[str]] = []
    if len(topo) < len(nodes):
        remaining = [n.key for n in nodes if n.key not in topo]
        # 在剩余子图里找环
        for start in remaining:
            seen = {start}
            path = [start]
            cur = start
            for _ in range(len(remaining) + 1):
                nxt = next((d for d in by_key[cur].deps if d in by_key), None)
                if nxt is None:
                    break
                if nxt in seen:
                    cycles.append(path[path.index(nxt):] + [nxt])
                    break
                seen.add(nxt)
                path.append(nxt)
                cur = nxt
            if cycles:
                break

    reach = state_space.reachable(model)
    unsatisfiable = [n.key for n in nodes if n.from_state not in reach]
    dead_ends = [s for s in model.states if not model.from_state(s)]

    # 最长依赖链（DAG 上的 DP）
    critical: list[str] = []
    if not cycles:
        memo: dict[str, list[str]] = {}

        def longest(key: str, stack: set[str]) -> list[str]:
            if key in memo:
                return memo[key]
            if key in stack:
                return []
            stack.add(key)
            node = by_key.get(key)
            best = [key]
            if node:
                for d in node.deps:
                    if d in by_key:
                        cand = longest(d, stack) + [key]
                        if len(cand) > len(best):
                            best = cand
            stack.discard(key)
            memo[key] = best
            return best

        for n in nodes:
            cand = longest(n.key, set())
            if len(cand) > len(critical):
                critical = cand

    return TDG(
        entity=model.entity, nodes=nodes, edges=edges, topo=topo, cycles=cycles,
        unsatisfiable=unsatisfiable, dead_ends=dead_ends, critical_path=critical,
        _by_key={t.key: t for t in model.transitions},
    )
