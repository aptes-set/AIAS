"""业务状态空间：可达性、路径、环、覆盖计划、非法跳跃（跳过前置状态）。

全部是图算法，不访问网络。`illegal_jumps` 是 CP-6 的核心产出之一：
"从当前状态直接调用后置动作"就是状态绕过（如未支付直接发货）。
"""
from __future__ import annotations

from collections import deque
from typing import Any, Optional

from app.agents.business.models import BusinessModel, Transition


def reachable(model: BusinessModel, start: Optional[str] = None) -> set[str]:
    begin = start or model.initial
    seen = {begin}
    queue = deque([begin])
    while queue:
        state = queue.popleft()
        for t in model.from_state(state):
            if t.to_state not in seen:
                seen.add(t.to_state)
                queue.append(t.to_state)
    return seen


def unreachable(model: BusinessModel) -> list[str]:
    return [s for s in model.states if s not in reachable(model)]


def path_between(model: BusinessModel, src: str, dst: str,
                 max_depth: int = 8) -> Optional[list[Transition]]:
    if src == dst:
        return []
    seen = {src}
    queue: deque[tuple[str, list[Transition]]] = deque([(src, [])])
    while queue:
        state, path = queue.popleft()
        if len(path) >= max_depth:
            continue
        for t in model.from_state(state):
            if t.to_state in seen:
                continue
            new_path = path + [t]
            if t.to_state == dst:
                return new_path
            seen.add(t.to_state)
            queue.append((t.to_state, new_path))
    return None


def cycles(model: BusinessModel, max_cycles: int = 10) -> list[list[str]]:
    """返回状态级别的简单环（去重，按长度排序）。"""
    found: list[list[str]] = []
    seen_keys: set[frozenset[str]] = set()
    color: dict[str, int] = {s: 0 for s in model.states}  # 0=白 1=灰 2=黑
    stack: list[str] = []

    def visit(state: str) -> None:
        color[state] = 1
        stack.append(state)
        for t in model.from_state(state):
            nxt = t.to_state
            if nxt not in color:
                continue
            if color[nxt] == 1:
                idx = stack.index(nxt)
                cyc = stack[idx:] + [nxt]
                key = frozenset(cyc)
                if key not in seen_keys:
                    seen_keys.add(key)
                    found.append(cyc)
            elif color[nxt] == 0:
                visit(nxt)
        stack.pop()
        color[state] = 2

    for s in model.states:
        if color.get(s, 0) == 0:
            visit(s)
    found.sort(key=len)
    return found[:max_cycles]


def _longest_run(model: BusinessModel,
                 remaining: set[str]) -> tuple[list[str], frozenset[str]]:
    """单次遍历能覆盖的最多"剩余转移"；允许把已覆盖转移当 setup 路过。"""
    best_path: list[str] = []
    best_cov: frozenset[str] = frozenset()

    def dfs(state: str, used: set[str], path: list[str],
            covered: frozenset[str], seen_states: set[str]) -> None:
        nonlocal best_path, best_cov
        if (len(covered) > len(best_cov)
                or (len(covered) == len(best_cov) and path and len(path) < len(best_path))):
            best_path, best_cov = list(path), covered
        for t in model.from_state(state):
            if t.key in used or t.to_state in seen_states:
                continue
            new_cov = covered | ({t.key} if t.key in remaining else set())
            dfs(t.to_state, used | {t.key}, path + [t.key],
                frozenset(new_cov), seen_states | {t.to_state})

    dfs(model.initial, set(), [], frozenset(), {model.initial})
    return best_path, best_cov


def coverage_plan(model: BusinessModel) -> dict[str, Any]:
    """覆盖计划：把转移拆成多次"从初始状态出发"的遍历（每次相当于新建一个对象）。"""
    remaining = {t.key for t in model.transitions}
    runs: list[list[str]] = []
    guard = 0
    while remaining and guard <= len(model.transitions) + 2:
        guard += 1
        run, covered = _longest_run(model, remaining)
        if not run or not covered:
            break
        runs.append(run)
        remaining -= set(covered)
    order = [key for run in runs for key in run]
    all_keys = {t.key for t in model.transitions}
    return {
        "runs": runs,
        "order": order,
        "covered": len(set(order) & all_keys),
        "remaining": sorted(remaining),
    }


def illegal_jumps(model: BusinessModel) -> list[dict[str, Any]]:
    """找出"从可达状态 S 直接调用后置转移 T"的跳跃（跳过 S→T.from 的中间状态）。"""
    out: list[dict[str, Any]] = []
    reach = reachable(model)
    for t in model.transitions:
        if not t.api or t.from_state not in model.states:
            continue
        for state in reach:
            if state == t.from_state:
                continue
            skip_path = path_between(model, state, t.from_state)
            if skip_path is None:
                continue
            out.append({
                "transition": t.key,
                "action": t.action,
                "api": t.api,
                "method": t.method,
                "from_state": state,
                "required_state": t.from_state,
                "target_state": t.to_state,
                "skip_count": len(skip_path),
                "skip_steps": [p.action for p in skip_path],
            })
    out.sort(key=lambda x: (x["skip_count"], x["transition"]))
    return out


def to_dict(model: BusinessModel) -> dict[str, Any]:
    reach = sorted(reachable(model))
    return {
        "entity": model.entity,
        "initial": model.initial,
        "terminal": list(model.terminal),
        "states": list(model.states),
        "reachable": reach,
        "unreachable": unreachable(model),
        "cycles": cycles(model),
        "coverage": coverage_plan(model),
        "illegal_jumps": illegal_jumps(model),
    }
