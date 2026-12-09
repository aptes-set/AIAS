"""LAB-PH acceptance: the placeholder lab's three-step chain.

    --case 1  full manual chain step1 -> step2 -> step3, flag returned
    --case 2  /step2 without token (and with a wrong token) -> 403 + "token required"

Exit 0 = pass.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import sys
import time

import httpx

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

PORT = 18191
HOST = "127.0.0.1"
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "lab-ph"


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


harness = _load("lab_harness", ROOT / "labs" / "_harness.py")
lab = _load("lab_placeholder_app", ROOT / "labs" / "placeholder" / "app.py")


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
            ensure_ascii=False,
            indent=2,
        ),
        encoding="utf-8",
    )
    print(f"      evidence={path.relative_to(ROOT).as_posix()}")
    return ok


def case1() -> bool:
    with harness.run_lab(lab.create_app, HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            step1 = client.get(f"{base}/step1").json()
            token = step1.get("token")
            step2 = client.get(f"{base}/step2", params={"token": token})
            session = (step2.json() or {}).get("session") if step2.status_code == 200 else None
            step3 = client.post(
                f"{base}/step3", json={"session": session, "code": "1234"}
            )
        body = step3.json() if step3.headers.get("content-type", "").startswith("application/json") else {}
        ok = (
            bool(token)
            and step2.status_code == 200
            and bool(session)
            and step3.status_code == 200
            and str(body.get("flag", "")).startswith("FLAG{")
        )
        return emit(
            "LAB-PH-01",
            ok,
            "flag_obtained",
            f"step2={step2.status_code},step3={step3.status_code},flag={body.get('flag')}",
            {"next_after_step1": step1.get("next"), "next_after_step2": (step2.json() or {}).get("next") if step2.status_code == 200 else None},
        )


def case2() -> bool:
    with harness.run_lab(lab.create_app, HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            missing = client.get(f"{base}/step2")
            wrong = client.get(f"{base}/step2", params={"token": "deadbeefdeadbeef"})
    ok = (
        missing.status_code == 403
        and wrong.status_code == 403
        and "token required" in missing.text
        and "token required" in wrong.text
    )
    return emit(
        "LAB-PH-02",
        ok,
        "403+token_required",
        f"missing={missing.status_code},wrong={wrong.status_code}",
        {"missing_body": missing.text[:120], "wrong_body": wrong.text[:120]},
    )


CASES = {"1": case1, "2": case2}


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
            print(f"[FAIL] LAB-PH-0{key} crashed: {type(exc).__name__}: {exc}")
            ok = False
        failures += 0 if ok else 1
    print(f"SUMMARY cases={len(selected)} failed={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
