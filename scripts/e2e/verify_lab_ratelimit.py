"""LAB-RL acceptance: the rate-limit lab.

    --case 1  6 hits -> 6th is 429 and carries Retry-After
    --case 2  6 hits + 4 more -> 10th carries {"captcha_required": true, captcha_id}
    --case 3  wrong captcha -> 429; correct captcha -> 200 and the limiter resets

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

PORT = 18192
HOST = "127.0.0.1"
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "lab-rl"


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


harness = _load("lab_harness", ROOT / "labs" / "_harness.py")
lab = _load("lab_ratelimit_app", ROOT / "labs" / "ratelimit" / "app.py")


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


def _hit(client: httpx.Client, base: str) -> httpx.Response:
    return client.get(f"{base}/api/limited")


def case1() -> bool:
    with harness.run_lab(lab.create_app, HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            codes = [ _hit(client, base).status_code for _ in range(6) ]
            last = _hit(client, base)
    ok = codes[:5] == [200] * 5 and codes[5] == 429 and bool(last.headers.get("Retry-After"))
    return emit(
        "LAB-RL-01",
        ok,
        "5x200_then429+Retry-After",
        f"codes={codes} retry_after={last.headers.get('Retry-After')}",
    )


def case2() -> bool:
    with harness.run_lab(lab.create_app, HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            codes = [_hit(client, base).status_code for _ in range(10)]
            body = _hit(client, base).json()
    ok = (
        codes[:5] == [200] * 5
        and codes[9] == 429
        and body.get("captcha_required") is True
        and bool(body.get("captcha_id"))
    )
    return emit(
        "LAB-RL-02",
        ok,
        "captcha_required_at_10th",
        f"codes={codes} captcha_required={body.get('captcha_required')}",
        {"captcha_id": body.get("captcha_id")},
    )


def case3() -> bool:
    with harness.run_lab(lab.create_app, HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            for _ in range(10):
                _hit(client, base)
            escalated = _hit(client, base).json()
            captcha_id = escalated.get("captcha_id") or ""
            wrong = client.post(
                f"{base}/api/submit",
                json={"captcha_id": captcha_id, "code": "0000"},
            )
            code = lab.captcha_code_for(captcha_id)
            right = client.post(
                f"{base}/api/submit", json={"captcha_id": captcha_id, "code": code}
            )
            after = _hit(client, base)
            image = client.get(f"{base}/api/captcha", params={"captcha_id": captcha_id})
    ok = (
        bool(captcha_id)
        and wrong.status_code == 429
        and right.status_code == 200
        and after.status_code == 200
        and image.status_code == 200
        and image.headers.get("content-type", "").startswith("image/png")
    )
    return emit(
        "LAB-RL-03",
        ok,
        "wrong429_right200_reset",
        f"wrong={wrong.status_code},right={right.status_code},after={after.status_code},png={image.status_code}",
        {"captcha_code": code, "png_bytes": len(image.content)},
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
            print(f"[FAIL] LAB-RL-0{key} crashed: {type(exc).__name__}: {exc}")
            ok = False
        failures += 0 if ok else 1
    print(f"SUMMARY cases={len(selected)} failed={failures}")
    return 0 if failures == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
