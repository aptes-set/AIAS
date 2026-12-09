#!/usr/bin/env python
"""验收等级审计（LEVEL AUDIT）：把"标称等级"和"实际证据形态"分开核。

为什么需要它（2026-12-09 复审）：
  acceptance.ps1 只回答"这条命令 PASS 了吗"，不回答"这条命令真的证明了它声称的等级吗"。
  实测出现过：P9-01（L4）里 12 条 route shim、P12D-05 判据恒真、P8-04 用确定性 stub 自证。
  所以本脚本做三件事：
    1) 逐阶段统计 matrix 的等级分布 / 负向条数 / manual 条数；
    2) 对每条 cmd 的**脚本文件内容**做关键词扫描，标出 mock/shim/stub/fixture/degraded；
    3) 按固定规则算"实际达到的等级"（木桶：最低那条真实证据决定），并与 matrix.min_level 对比。

规则（写死，避免每次口径漂移）：
  R-REAL   L3/L4 条目的命令必须是产品路径（scripts/e2e/*.py|ps1、容器内脚本、真部署脚本），
           且其脚本不含 mock/shim 关键词（@pytest.mark 与 monkeypatch 只统计不判死，见 mixed）
  R-NEG    每个 L3+ 阶段至少 1 条负向（title 含"负向"/negative）
  R-MAN    manual 条目 = PENDING-HUMAN：不阻塞"核心/L3 完成"，阻塞"L6/发布"
  R-LEVEL  阶段实际等级 = 该阶段"证据形态 real 的 cmd 条目"里的最高等级；
           若 L3+ 条目里出现 mock/shared，则整阶段按最低那条降级

用法：
  python scripts/e2e/audit_level_matrix.py            # 控制台表
  python scripts/e2e/audit_level_matrix.py --json     # 机器可读
退出码始终 0（这是审计器，不是门禁；门禁是 acceptance.ps1）。
"""
from __future__ import annotations

import argparse
import glob
import json
import os
import pathlib
import re
import sys
from datetime import datetime

ROOT = pathlib.Path(__file__).resolve().parents[2]
MATRIX = ROOT / "docs" / "acceptance" / "matrix.json"
EVIDENCE = ROOT / "docs" / "evidence" / "acceptance"
LEVELS = ["L0", "L1", "L2", "L3", "L4", "L5", "L6"]

# 证据形态关键词（大小写不敏感）；命中即标 mixed，命中 page.route/route.fulfill 即 mock
MOCK_PAT = re.compile(r"page\.route|route\.fulfill|route\.abort", re.I)
STUB_PAT = re.compile(r"\bdef toy_model\b|\bfake_chat_text\b|\bstub\b", re.I)
SHIM_PAT = re.compile(r"shim", re.I)
FIXTURE_PAT = re.compile(r"FIXTURE|fixture", re.I)
DEGRADED_PAT = re.compile(r"degraded", re.I)
SCRIPT_PAT = re.compile(r"(scripts[\\/]e2e[\\/][\w_]+\.(?:py|ps1))")


def level_of(item: dict) -> str:
    return str(item.get("level") or "L1").upper()


def is_negative(item: dict) -> bool:
    title = str(item.get("title") or "")
    return "负向" in title or "negative" in title.lower()


def script_of(command: str) -> pathlib.Path | None:
    match = SCRIPT_PAT.search(command or "")
    if not match:
        return None
    path = ROOT / match.group(1).replace("/", os.sep)
    return path if path.is_file() else None


def inspect_script(path: pathlib.Path | None) -> dict:
    if path is None:
        return {"form": "no-script", "hits": []}
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return {"form": "unreadable", "hits": []}
    hits = []
    form = "real"
    if MOCK_PAT.search(text):
        hits.append("route-mock")
        form = "mock"
    if STUB_PAT.search(text):
        hits.append("stub")
        form = "mixed" if form == "real" else form
    if SHIM_PAT.search(text):
        hits.append("shim-mention")
        form = "mixed" if form == "real" else form
    if DEGRADED_PAT.search(text):
        hits.append("degraded-branch")
        form = "mixed" if form == "real" else form
    if FIXTURE_PAT.search(text):
        hits.append("fixture")
        form = "mixed" if form == "real" else form
    return {"form": form, "hits": hits, "script": str(path.relative_to(ROOT))}


def latest_evidence(stage: str) -> dict:
    files = sorted(glob.glob(str(EVIDENCE / f"{stage}-2026*.json")), key=os.path.getmtime)
    if not files:
        return {}
    path = files[-1]
    try:
        data = json.loads(pathlib.Path(path).read_text(encoding="utf-8-sig"))
    except (OSError, ValueError):
        return {"file": os.path.basename(path), "summary": {}, "generated_at": ""}
    return {"file": os.path.basename(path),
            "summary": data.get("summary") or {},
            "generated_at": data.get("generated_at") or ""}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--json", action="store_true")
    args = ap.parse_args(argv)

    matrix = json.loads(MATRIX.read_text(encoding="utf-8"))
    report = []
    for stage in matrix.get("stages", []):
        name = stage.get("name", "?")
        items = stage.get("items") or []
        cdm = [i for i in items if i.get("kind") in ("cmd", "knownred")]
        manual = [i for i in items if i.get("kind") == "manual"]
        todo = [i for i in items if i.get("kind") == "todo"]
        by_level: dict[str, int] = {level: 0 for level in LEVELS}
        for item in items:
            by_level[level_of(item)] = by_level.get(level_of(item), 0) + 1

        rows = []
        for item in cdm:
            info = inspect_script(script_of(item.get("command") or ""))
            rows.append({"id": item.get("id"), "level": level_of(item),
                         "negative": is_negative(item), "form": info["form"],
                         "hits": info.get("hits", []), "script": info.get("script")})

        real_levels = [row["level"] for row in rows if row["form"] in ("real", "no-script")]
        mock_rows = [row for row in rows if row["form"] == "mock"]
        mixed_rows = [row for row in rows if row["form"] == "mixed"]
        achieved = max(real_levels, key=LEVELS.index) if real_levels else "L0"
        # 木桶：有 mock 的 L3+ 条目 → 该阶段不能算达标（降到 mock 条目的下一级）
        capped = achieved
        if mock_rows:
            lowest_mock = min((r["level"] for r in mock_rows), key=LEVELS.index)
            capped = LEVELS[max(0, LEVELS.index(lowest_mock) - 1)]

        min_level = stage.get("min_level") or "L3"
        negatives = [row for row in rows if row["negative"]]
        report.append({
            "stage": name,
            "min_level": min_level,
            "achieved_level": capped,
            "max_real_level": achieved,
            "meets_min_level": LEVELS.index(capped) >= LEVELS.index(min_level),
            "items": len(items), "cmd": len(cdm), "manual": len(manual), "todo": len(todo),
            "by_level": by_level,
            "negatives": len(negatives),
            "has_l3_negative": bool([r for r in negatives if LEVELS.index(r["level"]) >= 3]),
            "mock_items": [r["id"] for r in mock_rows],
            "mixed_items": [f"{r['id']}({','.join(r['hits'])})" for r in mixed_rows],
            "fixture_items": [r["id"] for r in rows if "fixture" in r["hits"]],
            "evidence": latest_evidence(name),
        })

    if args.json:
        print(json.dumps({"generated_at": datetime.now().isoformat(), "stages": report},
                         ensure_ascii=False, indent=2))
        return 0

    header = (f"{'stage':<9}{'min':<4}{'real':<5}{'neg':<5}{'items':<6}"
              f"{'mock':<6}{'mixed':<6}{'evidence(pass/fail/man)':<26}")
    print(header)
    print("-" * len(header))
    for row in report:
        ev = row["evidence"].get("summary") or {}
        evs = f"{ev.get('pass')}/{ev.get('fail')}/{ev.get('manual')}" if ev else "-"
        print(f"{row['stage']:<9}{row['min_level']:<4}{row['achieved_level']:<5}"
              f"{row['negatives']:<5}{row['items']:<6}{len(row['mock_items']):<6}"
              f"{len(row['mixed_items']):<6}{evs:<26}")
        if row["mock_items"]:
            print(f"          !! mock: {row['mock_items']}")
        if row["mixed_items"]:
            print(f"          ~~ mixed: {row['mixed_items']}")
    print()
    print(f"stages={len(report)}  meets_min={sum(1 for r in report if r['meets_min_level'])}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
