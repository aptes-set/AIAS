"""One-shot: make GLOBAL's G-07 go through the env-aware wrapper (B1 support).

G-06 already runs a product-path script; G-07's matrix command hardcoded
`docker exec ... aias-ai`, which is why GLOBAL could not run against the B1 stack.
"""
from __future__ import annotations

import json
import pathlib

MATRIX = pathlib.Path("docs/acceptance/matrix.json")
NEW_COMMAND = "powershell -NoProfile -ExecutionPolicy Bypass -File scripts/e2e/audit_selfcheck.ps1"


def main() -> int:
    data = json.loads(MATRIX.read_text(encoding="utf-8"))
    stage = next(s for s in data["stages"] if s["name"] == "GLOBAL")
    item = next(i for i in stage["items"] if i["id"] == "G-07")
    before = item["command"]
    item["command"] = NEW_COMMAND
    item["expect"] = {"exit": 0, "contains": ["[PASS] A3", "FAIL=0"]}
    data["updated_at"] = "2026-12-10"
    MATRIX.write_text(json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print("G-07 command:")
    print("  before:", before)
    print("  after :", item["command"])
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
