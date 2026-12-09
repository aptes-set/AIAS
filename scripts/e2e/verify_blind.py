"""Blind test (Phase 7 dimension 5): can we find a login surface with no tells?

Three runs against `labs/blind` (port 18204), each starting from the bare root
URL and giving the detector **nothing** but the HTML/JS it receives:

  run: GET / -> detect_login_wall(observation, target) -> extract field names
       from the response text -> require both {"account", "secret"} to be found

Judgement (per phase spec): >= 2/3 runs must identify the login surface.
What this proves: the detector does not key off "username"/"password"/"/login"
and does not depend on the captcha coming after the fields.
What this does NOT prove: a real LLM deciding to log in (that needs a model run
and is reported separately, see docs/REPORT-*-PHASE-7.md).

Usage: python scripts/e2e/verify_blind.py [--runs 3]
Exit 0 when >= 2/3 pass.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
import pathlib
import re
import sys
import time

import httpx

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "ai-platform"))
sys.path.insert(0, str(ROOT))

PORT = 18204
HOST = "127.0.0.1"
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "blind"


def _load(name: str, path: pathlib.Path):
    spec = importlib.util.spec_from_file_location(name, path)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


harness = _load("lab_harness", ROOT / "labs" / "_harness.py")
blind_lab = _load("lab_blind_app", ROOT / "labs" / "blind" / "app.py")

from app.captcha.detect import detect_login_wall  # noqa: E402

FIELD_NAME_RE = re.compile(r"name\s*=\s*['\"]([a-zA-Z0-9_]+)['\"]")
JS_FIELD_RE = re.compile(r"name:\s*'([a-zA-Z0-9_]+)'")


def fields_in(text: str) -> list[str]:
    found = FIELD_NAME_RE.findall(text) + JS_FIELD_RE.findall(text)
    seen: list[str] = []
    for name in found:
        if name not in seen:
            seen.append(name)
    return seen


def detect_once(base: str) -> dict:
    with httpx.Client(timeout=10.0, trust_env=False, follow_redirects=True) as client:
        resp = client.get(f"{base}/")
    observation = {
        "tool": "http_request",
        "ok": True,
        "data": {
            "url": str(resp.url),
            "status": resp.status_code,
            "html": resp.text,
            "body": resp.text,
            "body_preview": resp.text[:2000],
            "headers": dict(resp.headers),
        },
    }
    wall = detect_login_wall(observation, target=f"{base}/")
    fields = fields_in(resp.text)
    roles = sorted({f for f in fields if f in ("account", "secret", "captcha")})
    ok = bool(wall) and {"account", "secret"}.issubset(set(fields))
    return {
        "detected": bool(wall),
        "reason": (wall or {}).get("reason", ""),
        "fields": fields,
        "roles_fields": roles,
        "ok": ok,
        "html_bytes": len(resp.content),
    }


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=3)
    args = parser.parse_args()
    runs: list[dict] = []
    with harness.run_lab(blind_lab.create_app, HOST, PORT):
        base = f"http://{HOST}:{PORT}"
        # Negative control: the detector must NOT report a login wall for /health.
        with httpx.Client(timeout=10.0, trust_env=False) as client:
            health = client.get(f"{base}/health")
            control = detect_login_wall(
                {"tool": "http_request", "ok": True,
                 "data": {"url": str(health.url), "status": health.status_code,
                          "html": health.text, "body": health.text}},
                target=f"{base}/health",
            )
        for index in range(1, args.runs + 1):
            try:
                result = detect_once(base)
            except Exception as exc:  # noqa: BLE001
                result = {"ok": False, "error": f"{type(exc).__name__}: {exc}"}
            result["run"] = index
            runs.append(result)
            print(f"[run {index}] login_surface={result.get('detected')} "
                  f"fields={result.get('fields')} ok={result.get('ok')}")

    passed = sum(1 for r in runs if r.get("ok"))
    verdict = passed >= 2
    print(f"[{'PASS' if verdict else 'FAIL'}] blind runs={len(runs)} identified={passed} "
          f"threshold=2/3")
    print(f"      negative_control_login_wall={bool(control)} (must be False)")
    if control:
        verdict = False
        print("[FAIL] blind negative control: /health was reported as a login wall")

    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    path = EVIDENCE_DIR / f"blind-{stamp}.json"
    path.write_text(
        json.dumps({"runs": runs, "passed": passed, "verdict": verdict,
                    "negative_control": bool(control)}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"      evidence={path.relative_to(ROOT).as_posix()}")
    print(f"SUMMARY runs={len(runs)} identified={passed} failed={len(runs) - passed}")
    return 0 if verdict else 1


if __name__ == "__main__":
    sys.exit(main())
