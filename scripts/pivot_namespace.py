"""pivot namespace separation: file-level ownership + symbol-level rules + explicit adjudication.

Why this file exists (PLAN-MASTER section 0.3)
----------------------------------------------
In AIAS, "pivot" has two unrelated meanings:

  (a) hypothesis-tree pivot  -- "change direction after a failed hypothesis".
                                 Renamed / removed in stage 2.
  (b) internal-network pivot -- the P7 delivered asset (channel + routing + catalog +
                                 realization + arg hints + MCP gateway). Must not be
                                 touched. Touching it fails SILENTLY: the model can no
                                 longer route to pivot_* tools, while regression tests
                                 may still pass (assertions match the capability string,
                                 and both sides change together).

So the no-touch zone cannot be a *file* whitelist (it misses the routing layer).
It must be a *symbol* whitelist -- but symbols alone are not enough either, because the
same literal "pivot" means different things in different files:

    catalog/predicates.py:105    evidence_schema={"kind": "pivot"}      -> internal
    runtime/models.py:23         EdgeType = Literal[..., "pivot", ...]  -> tree

Hence three layers: explicit adjudication, symbol rules, file-level ownership.

Usage
-----
    python scripts/pivot_namespace.py            # classification report
    python scripts/pivot_namespace.py --strict   # exit 1 unless conflict==0 and unclassified==0
                                                 # (this is the S2-02 gate)
"""
from __future__ import annotations

import re
import sys
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "ai-platform" / "app"

# ---------------------------------------------------------------- layer 3: file ownership
FILE_LEVEL: dict[str, str] = {
    # internal-network pivot (P7, do not rename)
    "runtime/pivot.py": "internal",
    "runtime/proto_once.py": "internal",
    "agent/pivot_tools.py": "internal",
    "catalog/predicates.py": "mixed",
    "catalog/primitives.py": "mixed",
    "planner/realize.py": "mixed",
    "mcp/gate.py": "mixed",
    "runtime/arg_hints.py": "mixed",
    "runtime/compile_args.py": "mixed",
    # hypothesis-tree pivot (rename scope)
    "runtime/hypotheses.py": "tree",
    "agent/tree.py": "tree",
    "reference/legacy/tree_feedback.py": "tree",
    # mixed: decided by symbol rules
    "runtime/service.py": "mixed",
    "reference/legacy/planner.py": "mixed",
    "agent/executor.py": "mixed",
    "runtime/models.py": "mixed",
    "runtime/reasoner.py": "mixed",
}

# ---------------------------------------------------------------- layer 2: symbol rules
INTERNAL_RE = re.compile(
    r"network\.pivot|pivot_open|pivot_exec|pivot_close|asset_graph_get"
    r"|pivot\.blackbox|has_pivot|PIVOT_HANDLERS|PIVOT_TOOL_SCHEMAS"
    r"|TOOL_PIVOT_(OPEN|EXEC|CLOSE)|_PIVOT_TOOL_SPECS|_PIVOT_DESCRIPTIONS"
    r"|_pivot_blackbox|app\.runtime\.pivot|app\.agent\.pivot_tools"
    r"|PivotChannel|open_channel|exec_channel|close_channel"
    r"|proto_once|read_asset_graph|write_asset_node"
    r"|PIVOT_HTTP_TIMEOUT|kind\"?\s*[:=]\s*[\"']pivot[\"']"
    r"|P7[^\n]{0,40}pivot|pivot[^\n]{0,20}P7"
    r"|PIVOT[^\n]{0,12}channel|pivot[^\n]{0,20}channel_id"
    r"|lab-l2|\\u5185\\u7f51",
    re.I,
)
TREE_RE = re.compile(
    r"pivot_hypothesis|apply_pivot|pivot_edge|_pivot_reason|RELATION_PIVOT"
    r"|dimension\"?\s*[:=]\s*[\"']pivot[\"']"
    r"|Pivot:|pivot-\{?|dead|STATUS_DEAD|DEAD_STATUSES"
    r"|pivot\s*=\s*add_hypothesis|add_hypothesis\("
    r"|pivot\.get\(|EdgeType|\"pivot\",\s*\"escalation\""
    r"|!=\s*\"pivot\"",
    re.I,
)
PIVOT_ANY = re.compile(r"pivot", re.I)

# ---------------------------------------------------------------- layer 1: adjudication
# Regex has edges. Boundary cases are not fixed by more regex: they are adjudicated
# explicitly, with a reason, and this table is the classification-debt registry.
ADJUDICATED: dict[tuple[str, int], str] = {
    # P7 freeze-period review comment (internal channel)
    ("mcp/gate.py", 81): "internal",
    # exploration-graph edge type: edge.type == "pivot" is hypothesis-tree semantics
    ("runtime/service.py", 89): "tree",
    # realization docstring: "internal pivot (application layer)" -> P7 semantics
    ("planner/realize.py", 294): "internal",
    # S5/P4 新增模块的词汇边界（2026-12-14，S2-02 复跑时抓到，逐行裁决）：
    # labs/lab_verifier.py 的 L2 条目描述的是**真实 L2 靶场**（labs/L2/app_internal.py:5
    # 真的回 flag{pivot_...}），判据必须逐字匹配该 flag 形态，故属 P7 内网侧，不得改名。
    ("labs/lab_verifier.py", 403): "internal",
    ("labs/lab_verifier.py", 408): "internal",
    ("labs/lab_verifier.py", 409): "internal",
    # coldgraph 的关键词→阶段表里 "pivot" 是通用"横向/转向"语义（与 sandbox/kernel/egress 并列），
    # 不是 P7 通道资产，按 tree 处置（将来若改名属 S2-02 范围）。
    ("runtime/coldgraph.py", 138): "tree",
}


def classify(rel: str, line: str, line_no: int | None = None) -> str:
    if line_no is not None:
        adj = ADJUDICATED.get((rel, line_no))
        if adj:
            return adj
    has_i = bool(INTERNAL_RE.search(line))
    has_t = bool(TREE_RE.search(line))
    if has_i and has_t:
        return "conflict"
    if has_i:
        return "internal"
    if has_t:
        return "tree"
    if not PIVOT_ANY.search(line):
        return "none"
    level = FILE_LEVEL.get(rel, "")
    if level == "internal":
        return "internal"
    if level == "tree":
        return "tree"
    return "unclassified"


def scan() -> dict[str, list[tuple[str, int, str]]]:
    buckets: dict[str, list[tuple[str, int, str]]] = {
        "internal": [], "tree": [], "conflict": [], "unclassified": [],
    }
    for f in sorted(APP.rglob("*.py")):
        if "__pycache__" in str(f):
            continue
        try:
            lines = f.read_text(encoding="utf-8", errors="replace").splitlines()
        except Exception:
            continue
        rel = str(f.relative_to(APP)).replace(chr(92), "/")
        for i, line in enumerate(lines, 1):
            kind = classify(rel, line, i)
            if kind in buckets:
                buckets[kind].append((rel, i, line.strip()[:110]))
    return buckets


def main(argv: list[str]) -> int:
    strict = "--strict" in argv
    b = scan()

    print("=== file-level ownership ===")
    for k in ("internal", "tree", "mixed"):
        n = sum(1 for v in FILE_LEVEL.values() if v == k)
        print("  %-9s %d files" % (k, n))
    print("  (files not listed: decided by symbol rules only)")

    print()
    print("=== full-repo classification (line level) ===")
    for k in ("internal", "tree", "conflict", "unclassified"):
        files = len({x[0] for x in b[k]})
        print("  %-14s lines=%4d  files=%3d" % (k, len(b[k]), files))

    for k in ("conflict", "unclassified"):
        if b[k]:
            print()
            print("--- %s (must reach 0 before S2-02 starts) ---" % k)
            for rel, i, t in b[k][:30]:
                print("   %s:%d  %s" % (rel, i, t))

    verdict = "PASS" if not b["conflict"] and not b["unclassified"] else "FAIL"
    print()
    print("=== gate: %s ===" % verdict)
    if strict and verdict != "PASS":
        print("S2-02 blocked: classify or adjudicate until conflict=0 and unclassified=0")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
