"""SCAN-01：前端扫描类型必须与 engine 插件一一对应（24 个），防止两边漂移。

比较：
  - engine/plugins/*_plugin.py 里的 `plugin_name = "x"`
  - frontend/src/api/scan.js 里的 `{ value: 'x'`（含 auto_scan_asset 等全部）
"""
from __future__ import annotations

import json
import re
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
ENGINE = ROOT / "engine" / "plugins"
SCAN_JS = ROOT / "frontend" / "src" / "api" / "scan.js"
EVIDENCE = ROOT / "docs" / "evidence" / "acceptance"
RESULTS: list[dict] = []


def check(name: str, ok: bool, detail=None) -> bool:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


def main() -> int:
    engine_types = set()
    for path in ENGINE.glob("*_plugin.py"):
        text = path.read_text(encoding="utf-8", errors="ignore")
        hit = re.search(r'plugin_name\s*=\s*"([a-z0-9_]+)"', text)
        if hit:
            engine_types.add(hit.group(1))

    js = SCAN_JS.read_text(encoding="utf-8", errors="ignore")
    ui_types = set(re.findall(r"\{\s*value:\s*'([a-z0-9_]+)'\s*,\s*label:", js))

    check("SCAN-01 前端列出了全部引擎插件", engine_types <= ui_types,
          {"missing_in_ui": sorted(engine_types - ui_types)})
    check("SCAN-01 前端没有引擎不存在的类型", ui_types <= engine_types,
          {"unknown_in_ui": sorted(ui_types - engine_types)})
    check("SCAN-01 一键资产扫描在列表中", "auto_scan_asset" in ui_types, len(ui_types))
    check("SCAN-01 类型总数 = 引擎插件数（24）", len(ui_types) == len(engine_types) == 24,
          {"ui": len(ui_types), "engine": len(engine_types)})

    summary = {"stage": "SCAN-TYPES", "generated_at": datetime.now(timezone.utc).isoformat(),
               "engine": sorted(engine_types), "ui": sorted(ui_types),
               "results": RESULTS,
               "pass": sum(1 for r in RESULTS if r["ok"]),
               "fail": sum(1 for r in RESULTS if not r["ok"])}
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE / f"scan-types-{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence: {path}")
    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
