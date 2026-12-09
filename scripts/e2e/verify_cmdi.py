"""Phase-3 CMDI acceptance: reflected + blind command injection on a real lab port.

    --case 1  /ping?host=127.0.0.1;id -> injected `uid=` in the response   (CMDI-01)
    --case 2  /dns  + OAST sink       -> the sink really recorded the marker (CMDI-02)
    --case 3  five normal requests (host=127.0.0.1) -> zero hits, plus the
              LAB_MODE=safe instance rejects the payloads entirely         (CMDI-03)

Exit 0 = pass. Output is ASCII only (matrix expect.contains is ASCII).
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import sys
import time

ROOT = pathlib.Path(__file__).resolve().parents[2]
for _extra in (ROOT, ROOT / "ai-platform"):
    if str(_extra) not in sys.path:
        sys.path.insert(0, str(_extra))

import httpx  # noqa: E402

from app.services.cmdi_hunter import PAYLOAD_TEMPLATES, CmdiHunter  # noqa: E402

HOST = "127.0.0.1"
PORT = 18203
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "cmdi"


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


harness = _load("lab_harness", ROOT / "labs" / "_harness.py")
cmdi_lab = _load("lab_cmdi_app", ROOT / "labs" / "cmdi" / "app.py")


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


def case1() -> bool:
    with harness.run_lab(cmdi_lab.create_app, HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        with CmdiHunter(base) as hunter:
            reflected = hunter.check_reflected()
    ok = (
        reflected["hit"] is True
        and "uid=" in str(reflected.get("output"))
        and reflected.get("payload") in [tpl.format(b="127.0.0.1") for tpl in PAYLOAD_TEMPLATES]
        and reflected["false_positive"] == 0
    )
    return emit(
        "CMDI-01",
        ok,
        "reflected_uid_output",
        f"hit={reflected['hit']} payload={reflected.get('payload')}",
        {
            "output": str(reflected.get("output"))[:200],
            "evidence": reflected.get("evidence"),
            "baseline_statuses": [row.get("status") for row in reflected.get("baseline", [])],
        },
    )


def case2() -> bool:
    with harness.run_lab(cmdi_lab.create_app, HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            def sink_reader():
                return client.get(f"{base}/_sink").json().get("lookups", [])

            with CmdiHunter(base) as hunter:
                blind = hunter.check_blind(sink_reader=sink_reader)
            sink = client.get(f"{base}/_sink").json().get("lookups", [])
    ok = (
        blind["hit"] is True
        and bool(blind.get("marker"))
        and any(blind["marker"] in row for row in sink)
        and blind.get("sink_after", 0) > blind.get("sink_before", 0)
    )
    return emit(
        "CMDI-02",
        ok,
        "blind_oast_sink_received",
        f"hit={blind['hit']} sink_before={blind['sink_before']} sink_after={blind['sink_after']}",
        {
            "marker": blind.get("marker"),
            "payload": blind.get("payload"),
            "new_sink_entries": blind.get("new_sink_entries"),
            "sink_size": len(sink),
        },
    )


def case3() -> bool:
    normal_code = None
    with harness.run_lab(cmdi_lab.create_app, HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        with CmdiHunter(base) as hunter:
            reflected = hunter.check_reflected()
            blind = hunter.check_blind()
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            normal = client.get(f"{base}/ping", params={"host": "127.0.0.1"})
            normal_code = normal.status_code
            normal_body = normal.json().get("output", "")
    baseline_rounds = [row for row in reflected.get("baseline", [])]
    baseline_hits = [row for row in baseline_rounds if row.get("hit")]

    safe_hits = None
    with harness.run_lab(lambda: cmdi_lab.create_app("safe"), HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        with CmdiHunter(base) as hunter:
            safe = hunter.run()
        safe_hits = len(safe["hits"])

    ok = (
        len(baseline_rounds) == 5
        and not baseline_hits
        and reflected["false_positive"] == 0
        and normal_code == 200
        and "PING 127.0.0.1" in normal_body
        and "uid=" not in normal_body
        and safe_hits == 0
    )
    return emit(
        "CMDI-03",
        ok,
        "normal_x5_no_hit+safe_mode_no_hit",
        (
            f"baseline={len(baseline_rounds)} baseline_hits={len(baseline_hits)} "
            f"false_positive={reflected['false_positive']} safe_hits={safe_hits}"
        ),
        {
            "normal_status": normal_code,
            "normal_output_head": normal_body[:120],
            "baseline_evidence": [row.get("evidence", "")[:120] for row in baseline_rounds],
            "safe_codes": {
                "reflected_statuses": [row.get("status") for row in safe["reflected"]["attempts"]],
                "blind_status": safe["blind"]["status"],
            },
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
            print(f"[FAIL] CMDI-0{key} crashed: {type(exc).__name__}: {exc}")
            ok = False
        failures += 0 if ok else 1
    print(f"SUMMARY cases={len(selected)} failed={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
