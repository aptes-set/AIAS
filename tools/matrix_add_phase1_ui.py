"""One-shot helper: add the Phase-1 UI items (P9-06 / P9-07) to the P9 stage.

Idempotent: rewrites the two items if they already exist.
"""
from __future__ import annotations

import json
import pathlib

MATRIX = pathlib.Path("docs/acceptance/matrix.json")

ITEMS = [
    {
        "id": "P9-06",
        "title": "负向：reports 页错态不得同时渲染空态块（HTTP 200 + code!=200 与真 5xx 都要出错误横幅 + 可点重试）",
        "level": "L2",
        "kind": "cmd",
        "cwd": "frontend",
        "command": "npx --no-install vitest run tests/reports-states.test.js",
        "expect": {"exit": 0, "contains": ["reports-states.test.js", "4 passed"]},
    },
    {
        "id": "P9-07",
        "title": "越权提示条与会话位（无事件只有 1 位 / 注入后出提示条 / 不再提示落 localStorage / 4 位上限 / 删除只删该 label）",
        "level": "L2",
        "kind": "cmd",
        "cwd": "frontend",
        "command": "npx --no-install vitest run tests/authz-hint.test.js",
        "expect": {"exit": 0, "contains": ["authz-hint.test.js", "12 passed"]},
    },
]


def main() -> int:
    data = json.loads(MATRIX.read_text(encoding="utf-8"))
    stage = next((s for s in data["stages"] if s["name"] == "P9"), None)
    if stage is None:
        print("P9 stage missing")
        return 1
    existing = {item["id"]: index for index, item in enumerate(stage["items"])}
    for item in ITEMS:
        if item["id"] in existing:
            stage["items"][existing[item["id"]]] = item
            print(f"replaced {item['id']}")
        else:
            stage["items"].append(item)
            print(f"added {item['id']}")
    data["updated_at"] = "2026-12-10"
    MATRIX.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(f"P9 items now {len(stage['items'])}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
