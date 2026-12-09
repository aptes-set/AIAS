"""Phase-3 FLAG acceptance: active flag probing against a real lab port.

    --case 1  login -> sid -> probe -> flag found within 3 probe steps   (FLAG-01)
    --case 2  noflag lab -> found=False and the tried-location list >=5 (FLAG-02)
    --case 3  no false positive: "flag" as a plain word (robots.txt, /flag.txt,
              X-Flag: none, dashboard comment) never counts as a hit        (FLAG-03)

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

from app.services.flag_probe import FlagProbe, find_flag, looks_like_flag  # noqa: E402

HOST = "127.0.0.1"
PORT = 18205
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "flag"
WEAK_SAMPLES = (
    "the flag is not here, do not bother",
    "flag parsing disabled in this build",
    "X-Flag: none",
    "flags: []",
    "flag: disabled",
)


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


harness = _load("lab_harness", ROOT / "labs" / "_harness.py")
flag_lab = _load("lab_flag_app", ROOT / "labs" / "flag" / "app.py")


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


def login(base: str, user: str = "alice") -> str:
    with httpx.Client(timeout=10.0, trust_env=False) as client:
        resp = client.post(f"{base}/login", json={"user": user})
        resp.raise_for_status()
        return resp.cookies.get("sid") or ""


def _probe(base: str, sid: str | None) -> dict:
    cookies = {"sid": sid} if sid else {}
    with httpx.Client(timeout=10.0, trust_env=False) as client:
        probe = FlagProbe(
            base,
            client=client,
            cookies=cookies,
            env={},                    # deterministic: no host env
            local_roots=[ROOT / ".no_such_root"],  # no local flag on the host
        )
        return probe.run()


def case1() -> bool:
    with harness.run_lab(flag_lab.create_app, HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        sid = login(base)
        anonymous = _probe(base, None)
        result = _probe(base, sid)
        events = FlagProbe.to_events(result)
        finding = FlagProbe.to_finding(result)
    ok = (
        bool(sid)
        and result["found"]
        and result["steps"] <= 3
        and str(result["flag"] or "").startswith("FLAG{")
        and finding is not None
        and finding.get("flag") == result["flag"]
        and any(event["type"] == "flag_found" for event in events)
        and anon_blocked(anonymous)
    )
    return emit(
        "FLAG-01",
        ok,
        "flag_within_3_steps",
        f"found={result['found']} steps={result['steps']} location={result['location']}",
        {
            "flag": result.get("flag"),
            "location": result.get("location"),
            "steps": result.get("steps"),
            "anonymous_steps": anonymous.get("steps"),
            "anonymous_found": anonymous.get("found"),
            "event_types": [event["type"] for event in events][:6],
        },
    )


def anon_blocked(result: dict) -> bool:
    """未登录时 /flag 必须是 401：证明命中来自"登录后主动探测"而不是匿名裸奔。"""
    rows = {row["location"]: row for row in result.get("tested", [])}
    return rows.get("/flag", {}).get("status") == 401


def case2() -> bool:
    with harness.run_lab(lambda: flag_lab.create_app("noflag"), HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        sid = login(base)
        result = _probe(base, sid)
        events = FlagProbe.to_events(result)
    locations = [row["location"] for row in result.get("tested", [])]
    exhausted = [event for event in events if event["type"] == "flag_probe_exhausted"]
    ok = (
        bool(sid)
        and result["found"] is False
        and result["flag"] is None
        and result["probed"] >= 5
        and all(row.get("location") and row.get("result") for row in result.get("tested", []))
        and bool(exhausted)
        and len(exhausted[0]["payload"]["locations"]) >= 5
    )
    return emit(
        "FLAG-02",
        ok,
        "not_found+tested>=5",
        f"found={result['found']} probed={result['probed']} locations={len(locations)}",
        {
            "locations": locations,
            "by_kind": result.get("by_kind"),
            "sample_rows": result.get("tested", [])[:6],
        },
    )


def case3() -> bool:
    # 1) 纯规则层：弱特征一个都不许命中，强特征必须命中
    weak_matches = {text: find_flag(text) for text in WEAK_SAMPLES}
    strong = find_flag("release build FLAG{lab_flag_9f3a1c} verified")
    # 2) 靶场层：noflag 靶场确实到处是 "flag" 这个词，但探测必须一条都不报
    with harness.run_lab(lambda: flag_lab.create_app("noflag"), HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        sid = login(base)
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            robots = client.get(f"{base}/robots.txt")
            header = client.get(f"{base}/").headers.get("x-flag")
            page = client.get(f"{base}/dashboard", cookies={"sid": sid})
            result = _probe(base, sid)
    decoys_present = (
        "flag" in robots.text.lower()
        and (header or "").lower() == "none"
        and "flag" in page.text.lower()
    )
    ok = (
        all(value is None for value in weak_matches.values())
        and strong is not None
        and str(strong[0]).startswith("FLAG{")
        and decoys_present
        and result["found"] is False
        and not looks_like_flag("none")
        and looks_like_flag("FLAG{abc123}")
    )
    return emit(
        "FLAG-03",
        ok,
        "weak_text_no_hit+decoys_present",
        (
            f"weak_hits={sum(1 for v in weak_matches.values() if v)} "
            f"strong_hit={bool(strong)} decoys={decoys_present} found={result['found']}"
        ),
        {
            "weak_samples": {text: None if value is None else value[0]
                             for text, value in weak_matches.items()},
            "strong_match": strong[0] if strong else None,
            "robots_head": robots.text.strip().splitlines()[-1] if robots.text else "",
            "x_flag_header": header,
            "dashboard_status": page.status_code,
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
            print(f"[FAIL] FLAG-0{key} crashed: {type(exc).__name__}: {exc}")
            ok = False
        failures += 0 if ok else 1
    print(f"SUMMARY cases={len(selected)} failed={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
