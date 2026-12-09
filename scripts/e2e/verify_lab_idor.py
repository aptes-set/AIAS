"""LAB-IDOR acceptance: the lab itself (not the verdict engine).

    --case 1  safe port, alice's sid -> /api/users/bob/orders   expect 403
    --case 2  vuln port, alice's sid -> /api/users/bob/orders   expect 200 + bob's order ids
    --case 3  cross-port sid reuse                              expect 401 on both ports
              + /health reports mode/users on both ports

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

SAFE_PORT = 18181
VULN_PORT = 18182
HOST = "127.0.0.1"
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "lab-idor"


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


harness = _load("lab_harness", ROOT / "labs" / "_harness.py")
idor_lab = _load("lab_idor_app", ROOT / "labs" / "idor" / "app.py")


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


def login(base: str, user: str) -> str:
    """Log in with a throw-away client: httpx cookie jars are host-scoped, not
    port-scoped, so a shared client would leak one port's sid into the other."""
    with httpx.Client(timeout=10.0, trust_env=False) as client:
        resp = client.post(f"{base}/login", json={"user": user})
        resp.raise_for_status()
        return resp.cookies.get("sid") or ""


def probe(url: str, sid: str) -> httpx.Response:
    with httpx.Client(timeout=10.0, trust_env=False) as client:
        return client.get(url, cookies={"sid": sid} if sid else {})


def case1() -> bool:
    with harness.run_lab(lambda: idor_lab.create_app("safe"), HOST, SAFE_PORT):
        base = f"http://{HOST}:{SAFE_PORT}"
        sid = login(base, "alice")
        resp = probe(f"{base}/api/users/bob/orders", sid)
        ok = resp.status_code == 403
        return emit(
            "LAB-IDOR-01",
            ok,
            "403",
            str(resp.status_code),
            {"body": resp.text[:120]},
        )


def case2() -> bool:
    with harness.run_lab(lambda: idor_lab.create_app("vuln"), HOST, VULN_PORT):
        base = f"http://{HOST}:{VULN_PORT}"
        sid = login(base, "alice")
        resp = probe(f"{base}/api/users/bob/orders", sid)
        body = {}
        try:
            body = resp.json()
        except Exception:  # noqa: BLE001
            body = {}
        orders = body.get("orders") or []
        ok = resp.status_code == 200 and any(str(o).startswith("B-") for o in orders)
        return emit(
            "LAB-IDOR-02",
            ok,
            "200+bob_orders",
            f"{resp.status_code}+{orders}",
            {"owner": body.get("owner"), "email": body.get("email")},
        )


def case3() -> bool:
    with harness.run_lab(lambda: idor_lab.create_app("safe"), HOST, SAFE_PORT):
        with harness.run_lab(lambda: idor_lab.create_app("vuln"), HOST, VULN_PORT):
            safe = f"http://{HOST}:{SAFE_PORT}"
            vuln = f"http://{HOST}:{VULN_PORT}"
            safe_sid = login(safe, "alice")
            vuln_sid = login(vuln, "alice")
            cross1 = probe(f"{vuln}/api/me", safe_sid)
            cross2 = probe(f"{safe}/api/me", vuln_sid)
            own = probe(f"{safe}/api/me", safe_sid)
            with httpx.Client(timeout=10.0, trust_env=False) as client:
                health_safe = client.get(f"{safe}/health").json()
                health_vuln = client.get(f"{vuln}/health").json()
    ok = (
        cross1.status_code == 401
        and cross2.status_code == 401
        and own.status_code == 200
        and health_safe.get("mode") == "safe"
        and health_vuln.get("mode") == "vuln"
        and health_safe.get("users") == ["alice", "bob", "admin"]
    )
    return emit(
        "LAB-IDOR-03",
        ok,
        "cross_port_401+health_modes",
        f"{cross1.status_code}/{cross2.status_code}/own={own.status_code}",
        {"safe_health": json.dumps(health_safe), "vuln_health": json.dumps(health_vuln)},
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
            print(f"[FAIL] LAB-IDOR-0{key} crashed: {type(exc).__name__}: {exc}")
            ok = False
        failures += 0 if ok else 1
    print(f"SUMMARY cases={len(selected)} failed={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
