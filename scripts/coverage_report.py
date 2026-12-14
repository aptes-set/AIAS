#!/usr/bin/env python
"""ARTEX coverage report - the 26-row denominator from docs/ARTEX-COVERAGE-CHECKLIST.md.

The checklist is the only progress denominator (26 rows: server A1-A9 + 16 modules).
This script never invents numbers: it parses the markdown tables, weights each row by
its Go line count and prints the per-row completion plus the weighted total.

Usage:
    python scripts/coverage_report.py            # full 26-row table + totals
    python scripts/coverage_report.py --brief    # one-line summary (for reports)
    python scripts/coverage_report.py --json     # machine readable

Exit: 0 always (a report is not a gate).
"""
from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys

if sys.platform == "win32":
    for _stream in (sys.stdout, sys.stderr):
        try:
            _stream.reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

REPO = pathlib.Path(__file__).resolve().parents[1]
DOC = REPO / "docs" / "ARTEX-COVERAGE-CHECKLIST.md"

ROW_RE = re.compile(
    r"^\|\s*(?P<id>[AB]\d+)\s*\|(?P<mid>[^|]*)\|(?P<lines>[^|]*)\|(?P<body>[^|]*)\|"
    r"(?P<map>[^|]*)\|(?P<pct>[^|]*)\|(?P<why>[^|]*)\|"
)


def _num(text: str) -> float | None:
    # "19 566" / "25,089" / "**30%**" -> number; thousands may be space or comma separated
    cleaned = text.replace(",", "").replace("%", "").replace("*", "")
    cleaned = cleaned.replace("\u00a0", "").replace(" ", "")
    m = re.search(r"-?\d+(?:\.\d+)?", cleaned)
    return float(m.group(0)) if m else None


def parse() -> list[dict]:
    if not DOC.exists():
        raise SystemExit(f"checklist missing: {DOC}")
    rows: list[dict] = []
    for line in DOC.read_text(encoding="utf-8", errors="replace").splitlines():
        m = ROW_RE.match(line.strip())
        if not m:
            continue
        pct = _num(m.group("pct"))
        lines = _num(m.group("lines"))
        rows.append({
            "id": m.group("id").strip(),
            "name": (m.group("mid") or "").strip(),
            "lines": int(lines) if lines is not None else 0,
            "map": (m.group("map") or "").strip(),
            "pct": pct if pct is not None else 0.0,
            "why": (m.group("why") or "").strip(),
        })
    return rows


def summarize(rows: list[dict]) -> dict:
    server = [r for r in rows if r["id"].startswith("A")]
    modules = [r for r in rows if r["id"].startswith("B")]

    def weight(group: list[dict]) -> tuple[int, int]:
        total = sum(r["lines"] for r in group)
        done = sum(r["lines"] * r["pct"] for r in group) / 100.0
        return total, int(round(done))

    s_lines, s_done = weight(server)
    m_lines, m_done = weight(modules)
    lines = s_lines + m_lines
    done = s_done + m_done
    return {
        "rows": len(rows),
        "server": {"rows": len(server), "lines": s_lines, "done": s_done,
                   "pct": round(100.0 * s_done / s_lines, 1) if s_lines else 0.0},
        "modules": {"rows": len(modules), "lines": m_lines, "done": m_done,
                    "pct": round(100.0 * m_done / m_lines, 1) if m_lines else 0.0},
        "total": {"lines": lines, "done": done,
                  "pct": round(100.0 * done / lines, 1) if lines else 0.0},
        "done_rows": sum(1 for r in rows if r["pct"] >= 100),
        "zero_rows": [r["id"] for r in rows if r["pct"] <= 0],
        "detail": rows,
    }


def main() -> int:
    ap = argparse.ArgumentParser(description="ARTEX 26-row coverage report")
    ap.add_argument("--brief", action="store_true")
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args()

    s = summarize(parse())
    if args.json:
        print(json.dumps(s, ensure_ascii=False, indent=2))
        return 0
    if args.brief:
        print(f"26 行总账 {s['total']['pct']}% "
              f"（server {s['server']['pct']}% / 独立模块 {s['modules']['pct']}%）；"
              f"加权 {s['total']['done']}/{s['total']['lines']} 行；"
              f"满分行 {s['done_rows']}/{s['rows']}；0% 行 {len(s['zero_rows'])}: "
              f"{s['zero_rows']}")
        return 0

    print(f"# ARTEX 26 行覆盖（{DOC.name}）\n")
    print("| # | 组/模块 | Go 行 | 完成度 | 加权 | 理由 |")
    print("|---|---|---:|---:|---:|---|")
    for r in s["detail"]:
        w = int(round(r["lines"] * r["pct"] / 100.0))
        print(f"| {r['id']} | {r['name']} | {r['lines']} | {r['pct']:.0f}% | {w} | {r['why']} |")
    print()
    print(f"server A1–A9  ：{s['server']['done']}/{s['server']['lines']} = {s['server']['pct']}%")
    print(f"独立模块 B1–B16：{s['modules']['done']}/{s['modules']['lines']} = {s['modules']['pct']}%")
    print(f"合计 26 行    ：{s['total']['done']}/{s['total']['lines']} = {s['total']['pct']}%")
    print(f"满分行 {s['done_rows']}/{s['rows']}；0% 行：{s['zero_rows']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
