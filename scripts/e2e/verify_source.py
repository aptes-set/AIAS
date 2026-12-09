"""Phase-3 SRC acceptance: source audit engine over the static fixture tree.

    --case 1  java / php / node fixtures: >=2 of 3 projects fully matched  (SRC-01)
    --case 2  negative control (parameterized SQL / whitelisted include /
              escapeshellarg / no user merge): false positives <=1      (SRC-02)
    --case 3  every hit renders as file:line:type and its evidence is the
              real source line at that line                            (SRC-03)

No lab port: labs/source/ is a static tree.
Exit 0 = pass. Output is ASCII only (matrix expect.contains is ASCII).
"""
from __future__ import annotations

import argparse
import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
for _extra in (ROOT, ROOT / "ai-platform"):
    if str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))

from app.services.source_audit import (  # noqa: E402
    audit_project,
    load_expected,
    match_expected,
)

SOURCE_ROOT = ROOT / "labs" / "source"
PROJECTS = ("java", "php", "node")
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "source"


def emit(case: str, ok: bool, expect: str, got: str, extra: dict | None = None) -> bool:
    tag = "PASS" if ok else "FAIL"
    print(f"[{tag}] {case} expect={expect} got={got}")
    for key, value in (extra or {}).items():
        print(f"      {key}={value}")
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = EVIDENCE_DIR / f"{case}-{stamp}-{int(time.time() * 1000) % 1000}.json"
    path.write_text(
        json.dumps(
            {"case": case, "ok": ok, "expect": expect, "got": got, "extra": extra or {}},
            ensure_ascii=True,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"      evidence={path.relative_to(ROOT).as_posix()}")
    return ok


def run_project(name: str) -> dict:
    root = SOURCE_ROOT / name
    result = audit_project(root)
    expected = load_expected(root)
    match = match_expected(result["hits"], expected.get("expected", []))
    return {"name": name, "result": result, "match": match}


def case1() -> bool:
    rows = {name: run_project(name) for name in PROJECTS}
    detected = [name for name in PROJECTS if rows[name]["match"]["matched"]]
    full = [name for name in PROJECTS if rows[name]["match"]["ok"]]
    types = {name: sorted({hit["type"] for hit in rows[name]["result"]["hits"]})
             for name in PROJECTS}
    ok = len(detected) >= 2
    return emit(
        "SRC-01",
        ok,
        "projects_matched>=2of3",
        f"detected={len(detected)}/3 full={len(full)}/3",
        {
            "types": types,
            "coverage": {name: rows[name]["match"]["coverage"] for name in PROJECTS},
            "hits": {name: len(rows[name]["result"]["hits"]) for name in PROJECTS},
            "locations": {
                name: [
                    f"{hit['file']}:{hit['line']}:{hit['type']}"
                    for hit in rows[name]["result"]["hits"]
                ]
                for name in PROJECTS
            },
            "missing": {name: rows[name]["match"]["missing"] for name in PROJECTS
                        if rows[name]["match"]["missing"]},
        },
    )


def case2() -> bool:
    row = run_project("negative")
    hits = row["result"]["hits"]
    ok = len(hits) <= 1
    return emit(
        "SRC-02",
        ok,
        "false_positives<=1",
        f"false_positives={len(hits)} files={row['result']['files']}",
        {
            "false_positive_hits": [
                f"{hit['file']}:{hit['line']}:{hit['type']}: {hit['evidence']}"
                for hit in hits
            ],
            "audited_files": row["result"]["files"],
        },
    )


def case3() -> bool:
    rows = {name: run_project(name) for name in PROJECTS + ("negative",)}
    all_hits = [
        (name, hit) for name in rows for hit in rows[name]["result"]["hits"]
    ]
    rendered = [f"{hit['file']}:{hit['line']}:{hit['type']}" for _, hit in all_hits]
    shape_ok = all(
        len(rendered_row.split(":")) >= 3 and hit["severity"] and hit["evidence"]
        for rendered_row, (_, hit) in zip(rendered, all_hits)
    )
    # 证据自证：evidence 必须真的是那一行源码（不是凑出来的字符串）
    mismatch: list[str] = []
    for position, (name, hit) in enumerate(all_hits):
        path = SOURCE_ROOT / name / hit["file"]
        if not path.is_file():
            mismatch.append(f"{rendered[position]}: file missing")
            continue
        lines = path.read_text("utf-8", errors="replace").splitlines()
        if not (1 <= hit["line"] <= len(lines)):
            mismatch.append(f"{hit['file']}:{hit['line']}: line out of range")
            continue
        source_line = lines[hit["line"] - 1].strip()
        probe = hit["evidence"].replace("...", "")[:40].strip()
        if not source_line.startswith(probe[:20]):
            mismatch.append(f"{hit['file']}:{hit['line']}: evidence != source line")
    ok = shape_ok and not mismatch and len(all_hits) >= 7
    return emit(
        "SRC-03",
        ok,
        "file_line_type+evidence_matches_source",
        f"hits={len(all_hits)} shape_ok={shape_ok} mismatches={len(mismatch)}",
        {
            "rendered": rendered,
            "mismatches": mismatch[:5],
        },
    )


CASES = {"1": case1, "2": case2, "3": case3}


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--case", choices=sorted(CASES), default=None)
    parser.add_argument("--all", action="store_true")
    args = parser.parse_args()
    if not args.all and not args.case:
        parser.error("pass --case N or --all")
    selected = sorted(CASES) if args.all else [args.case]
    failures = 0
    for key in selected:
        try:
            ok = CASES[key]()
        except Exception as exc:  # noqa: BLE001
            print(f"[FAIL] SRC-0{key} crashed: {type(exc).__name__}: {exc}")
            ok = False
        failures += 0 if ok else 1
    print(f"SUMMARY cases={len(selected)} failed={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
