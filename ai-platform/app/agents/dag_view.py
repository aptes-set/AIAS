"""DAG 视图数据组装（CP-9 · 9.2，前置到 CP-4 并行做）。

把 backend `/api/internal/attack-state` 的节点行（或内存 Dag 的节点）转成前端
可直接渲染的图：nodes（带 depth）+ edges + 分支树 + 统计 + 攻击树。

纯函数：不访问网络、不依赖 pytest fixture，方便单测与离线演示。
"""
from __future__ import annotations

import json
from typing import Any, Iterable, Mapping, Optional

from app.agents.branches import get_branches, summarize

MAX_PREVIEW = 240


def _loads(value: Any) -> Any:
    if isinstance(value, str):
        text = value.strip()
        if not text:
            return None
        try:
            return json.loads(text)
        except (json.JSONDecodeError, ValueError):
            return None
    return value


def _as_list(value: Any) -> list:
    v = _loads(value)
    return v if isinstance(v, list) else []


def _preview(content: Any) -> str:
    text = str(content or "")
    obj = _loads(text)
    if isinstance(obj, dict):
        if "attack_tree" in obj:
            return "[attack_tree]"
        for key in ("summary", "title", "text", "content", "hypothesis"):
            if isinstance(obj.get(key), str):
                text = obj[key]
                break
    text = " ".join(text.split())
    return text[:MAX_PREVIEW]


def _branches_of(node: Mapping[str, Any]) -> list[dict[str, Any]]:
    plan = node.get("verificationPlan", node.get("verification_plan"))
    items = get_branches(plan)
    if not items:
        return []
    return [b.to_dict() for b in items]


def _branch_summary(branches: list[dict[str, Any]]) -> dict[str, Any]:
    if not branches:
        return {"total": 0, "success": 0, "fail": 0, "uncertain": 0,
                "with_evidence": 0, "types": []}
    from app.agents.branches import Branch

    rebuilt = []
    for b in branches:
        try:
            rebuilt.append(Branch.from_dict(b))
        except Exception:  # noqa: BLE001
            continue
    return summarize(rebuilt)


def _extract_attack_tree(nodes: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    for n in nodes:
        obj = _loads(n.get("content"))
        if isinstance(obj, dict) and isinstance(obj.get("attack_tree"), dict):
            return obj["attack_tree"]
    return None


def _extract_attack_chain(nodes: list[dict[str, Any]]) -> Optional[dict[str, Any]]:
    for n in nodes:
        obj = _loads(n.get("content"))
        if isinstance(obj, dict) and isinstance(obj.get("attack_chain"), dict):
            return obj["attack_chain"]
    return None


def _depths(node_ids: list[str], parents: Mapping[str, list[str]]) -> dict[str, int]:
    """按父链算层级（取所有父节点最大深度 + 1）；带环/脏数据保护。"""
    memo: dict[str, int] = {}

    def walk(nid: str, stack: set[str]) -> int:
        if nid in memo:
            return memo[nid]
        if nid in stack:
            return 0
        stack.add(nid)
        ps = [p for p in parents.get(nid, []) if p and p != nid]
        depth = 0 if not ps else 1 + max(walk(p, stack) for p in ps)
        stack.discard(nid)
        memo[nid] = depth
        return depth

    for nid in node_ids:
        walk(nid, set())
    return {nid: memo.get(nid, 0) for nid in node_ids}


def build_graph(rows: Any, *, task_id: Any = None, source: str = "persisted") -> dict[str, Any]:
    """rows: attack_state 节点列表（backend 返回的 camelCase dict）。"""
    items: list[dict[str, Any]] = []
    if isinstance(rows, list):
        for r in rows:
            if isinstance(r, dict) and r.get("nodeId"):
                items.append(r)

    ids: list[str] = []
    seen: set[str] = set()
    for r in items:
        nid = str(r["nodeId"])
        if nid not in seen:
            seen.add(nid)
            ids.append(nid)

    parents: dict[str, list[str]] = {}
    for r in items:
        nid = str(r["nodeId"])
        parents[nid] = [str(p) for p in _as_list(r.get("parentIds"))
                        if str(p) in seen and str(p) != nid]
    depth = _depths(ids, parents)

    nodes: list[dict[str, Any]] = []
    edges: list[dict[str, str]] = []
    all_branch_summaries: list[dict[str, Any]] = []
    for r in items:
        nid = str(r["nodeId"])
        branches = _branches_of(r)
        bsum = _branch_summary(branches)
        all_branch_summaries.append(bsum)
        nodes.append({
            "nodeId": nid,
            "nodeType": str(r.get("nodeType") or "intent"),
            "status": str(r.get("status") or "pending"),
            "attempts": int(r.get("attempts") or 0),
            "maxAttempts": int(r.get("maxAttempts") or 20),
            "version": int(r.get("version") or 0),
            "confidence": r.get("confidence"),
            "findingIds": _as_list(r.get("findingIds")),
            "parentIds": parents[nid],
            "depth": depth.get(nid, 0),
            "contentPreview": _preview(r.get("content")),
            "branches": branches,
            "branchSummary": bsum,
            "factType": r.get("factType"),
        })
        for pid in parents[nid]:
            edges.append({"from": pid, "to": nid})

    total = len(nodes)
    counts = {"pending": 0, "verifying": 0, "confirmed": 0, "rejected": 0,
              "needs_human": 0, "other": 0}
    for n in nodes:
        st = n["status"]
        counts[st if st in counts else "other"] += 1

    branch_totals = {"total": 0, "success": 0, "fail": 0, "uncertain": 0,
                     "with_evidence": 0}
    for s in all_branch_summaries:
        for k in branch_totals:
            branch_totals[k] += int(s.get(k) or 0)

    return {
        "task_id": task_id,
        "source": source,
        "nodes": nodes,
        "edges": edges,
        "stats": {
            "total": total,
            "pending": counts["pending"],
            "verifying": counts["verifying"],
            "confirmed": counts["confirmed"],
            "rejected": counts["rejected"],
            "needs_human": counts["needs_human"],
            "other": counts["other"],
            "max_depth": max((n["depth"] for n in nodes), default=0),
        },
        "branch_stats": branch_totals,
        "attack_tree": _extract_attack_tree(items),
        "attack_chain": _extract_attack_chain(items),
    }


def empty_graph(*, task_id: Any = None, source: str = "unavailable",
                reason: str = "") -> dict[str, Any]:
    return {
        "task_id": task_id, "source": source, "reason": reason,
        "nodes": [], "edges": [],
        "stats": {"total": 0, "pending": 0, "verifying": 0, "confirmed": 0,
                  "rejected": 0, "needs_human": 0, "other": 0, "max_depth": 0},
        "branch_stats": {"total": 0, "success": 0, "fail": 0, "uncertain": 0,
                         "with_evidence": 0},
        "attack_tree": None,
        "attack_chain": None,
    }


def graph_from_nodes(nodes: Iterable[Any], *, task_id: Any = None) -> dict[str, Any]:
    """内存 Dag.Node 列表 → 图（离线演示/单测用）。"""
    rows: list[dict[str, Any]] = []
    for n in nodes:
        rows.append({
            "nodeId": getattr(n, "node_id", None) or n.get("node_id"),
            "nodeType": getattr(n, "node_type", None) or n.get("node_type") or "intent",
            "parentIds": list(getattr(n, "parent_ids", None) or n.get("parent_ids") or []),
            "status": getattr(n, "status", None) or n.get("status") or "pending",
            "attempts": getattr(n, "attempts", None) or 0,
            "maxAttempts": getattr(n, "max_attempts", None) or 20,
            "version": getattr(n, "version", None) or 0,
            "content": getattr(n, "content", None) or n.get("content") or "",
        })
    return build_graph(rows, task_id=task_id, source="memory")
