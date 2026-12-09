"""审计：确认每个 matrix 条目的"证据强度"与它声明的 level 一致（防 L1 冒充 L3）。

规则（docs/acceptance/README.md §1）：
  L1 单测 / L2 集成（真 DB/容器）/ L3 真栈 E2E / L4 未知·变体靶场 / L5 独立复现 / L6 对抗验收

做法：把命令按"是否打真栈"分类，输出与声明 level 的差距，人工复核。
"""
from __future__ import annotations

import json
import pathlib

matrix = json.loads(pathlib.Path("docs/acceptance/matrix.json").read_text(encoding="utf-8"))

# 命令形态 → 实际最强证据类型（保守判断）
def strength(cmd: str) -> str:
    c = (cmd or "").lower()
    if "docker exec" in c and ("/app/scripts/e2e/verify_" in c or "check_sandbox" in c):
        return "L3/L4(容器内真栈)"
    if "docker exec" in c:
        return "L3(容器内检查)"
    if "python scripts/e2e/verify_" in c or "python scripts\\e2e\\verify_" in c:
        return "L3/L4(宿主→真栈 HTTP)"
    if "check_p45_runtime" in c or "check_p45_sandbox" in c:
        return "L1+真栈函数级"
    if "with-mvn-lock" in c:
        return "L2(集成/独立测试库)"
    if "pytest" in c:
        return "L1"
    if "npm test" in c:
        return "L1"
    if "verify-fresh-deploy" in c:
        return "L3"
    return "未知"

rows = []
for stage in matrix["stages"]:
    for item in stage["items"]:
        if item.get("kind") != "cmd":
            continue
        rows.append({
            "stage": stage["name"], "id": item["id"], "level": item["level"],
            "strength": strength(item.get("command", "")),
            "cmd": (item.get("command") or "")[:70],
        })

print(f"{'id':9} {'declared':9} {'evidence':22} cmd")
for r in rows:
    print(f"{r['id']:9} {r['level']:9} {r['strength']:22} {r['cmd']}")

suspicious = [r for r in rows if r["level"] in ("L3", "L4") and r["strength"].startswith("L1")]
print("\n可能的高报（声明 L3/L4 但证据是 L1）:", len(suspicious))
for r in suspicious:
    print("  ", r["id"], r["level"], "->", r["strength"], r["cmd"])
