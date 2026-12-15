"""Separate the two meanings of 'pivot' in AIAS, and count dead/pivot references.

Usage:
    python scripts/pivot_split.py

Output: line-level counts for hypothesis-tree pivot (to be renamed) vs
internal-network pivot (P7 asset, must not be touched).

Measurement discipline (PLAN-MASTER §0.4): splitlines only. Do NOT use
PowerShell Measure-Object -Line (it returns non-blank lines on this host).
"""
import re
from pathlib import Path

APP = Path(__file__).resolve().parents[1] / "ai-platform" / "app"

TREE_FILES = [
    "runtime/hypotheses.py", "agent/tree.py", "runtime/service.py",
    "runtime/reasoner.py", "reference/legacy/tree_feedback.py", "reference/legacy/planner.py",
    "runtime/critic.py", "runtime/models.py", "agent/executor.py",
]
NET_PIVOT_FILES = [
    "runtime/pivot.py", "agent/pivot_tools.py", "runtime/proto_once.py",
]

DEAD = re.compile(r"\bdead\b|\bDEAD\b|STATUS_DEAD|DEAD_STATUSES", re.I)
PIVOT = re.compile(r"\bpivot\b|\bPIVOT\b", re.I)


def count(path: Path, pattern: re.Pattern) -> tuple[int, int]:
    lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
    hits = sum(1 for line in lines if pattern.search(line))
    return hits, len(lines)


def main() -> int:
    print("=== hypothesis-tree side (rename scope, 阶段 2) ===")
    total_dead = total_pivot = 0
    for rel in TREE_FILES:
        path = APP / rel
        if not path.exists():
            print(f"{rel:32} MISSING")
            continue
        dead, total = count(path, DEAD)
        pivot, _ = count(path, PIVOT)
        total_dead += dead
        total_pivot += pivot
        print(f"{rel:32} dead_lines={dead:4} pivot_lines={pivot:4}  total={total}")
    print(f"{'TOTAL':32} dead_lines={total_dead:4} pivot_lines={total_pivot:4}")

    print()
    print("=== internal network pivot (P7, DO NOT TOUCH) ===")
    for rel in NET_PIVOT_FILES:
        path = APP / rel
        if not path.exists():
            print(f"{rel:32} MISSING")
            continue
        pivot, total = count(path, PIVOT)
        print(f"{rel:32} pivot_lines={pivot:4}  total={total}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
