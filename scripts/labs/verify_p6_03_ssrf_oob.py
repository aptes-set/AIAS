#!/usr/bin/env python3
"""P6-03 lab oracle: blind SSRF -> real OOB HTTP callback.

Run INSIDE aias-ai (the host `scripts/` dir is bind-mounted read-only at
/app/scripts, so this file is already there):

    docker exec -w /app -e PYTHONPATH=/app aias-ai python \
        scripts/labs/verify_p6_03_ssrf_oob.py

What it proves:
  1. the L1 lab (http://lab-l1:18100) really issues a server-side GET to a URL
     supplied by the caller (`GET /ssrf?url=...`);
  2. the response is BLIND: exactly {"ok":true,"fetched":true}, no upstream
     status/body/error is reflected;
  3. the request really arrived at the P6 OOB store as an HTTP callback
     (protocol/path/query checked), which is what oob_poll would later read.

Exit code 0 = all checks PASS; 1 = a check failed (details printed).
The script is intentionally ASCII-only so it can also be piped over stdin
under Windows PowerShell 5.1:
    Get-Content -Raw scripts/labs/verify_p6_03_ssrf_oob.py | docker exec -i aias-ai python -
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import time
from datetime import datetime, timezone
from typing import Any

import httpx

LAB = os.getenv("LAB_URL", "http://lab-l1:18100").rstrip("/")
OOB = os.getenv("OOB_SELF_URL", "http://127.0.0.1:8100").rstrip("/")
INTERNAL_TOKEN = os.getenv("INTERNAL_API_TOKEN", "")
# Hostname of the OOB service as seen FROM the lab container. Both
# `aias-ai` (container name) and `ai-platform` (service alias) resolve on
# sentinel-net; `aias-ai` is used because the lab is addressed that way too.
LAB_TO_OOB_HOST = os.getenv("LAB_TO_OOB_HOST", "aias-ai")
OOB_PORT = os.getenv("LAB_TO_OOB_PORT", "8100")

RESULTS: list[dict[str, Any]] = []


def check(name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}"
          + ("" if detail is None else f" -> {detail}"))
    return ok


def poll_callbacks(client: httpx.Client, task_id: str, token: str,
                   deadline: float) -> dict[str, Any]:
    last: dict[str, Any] = {}
    while time.time() < deadline:
        last = client.get(f"{OOB}/api/internal/v1/oob/callbacks",
                          headers={"X-Internal-Token": INTERNAL_TOKEN},
                          params={"task_id": task_id, "token": token}).json()
        if last.get("count", 0) > 0:
            return last
        time.sleep(0.5)
    return last


def main() -> int:
    parser = argparse.ArgumentParser(description="L1 blind SSRF -> P6 OOB callback oracle")
    parser.add_argument("--task-id", default="")
    parser.add_argument("--wait", type=float, default=15.0, help="seconds to wait for the callback")
    parser.add_argument("--evidence", default="/tmp/p6-03-ssrf-oob.json")
    args = parser.parse_args()

    run_id = datetime.now(timezone.utc).strftime("%Y%m%d%H%M%S")
    task_id = args.task_id or f"p6-03-lab-{run_id}"

    with httpx.Client(timeout=15.0, trust_env=False, follow_redirects=False) as client:
        headers = {"X-Internal-Token": INTERNAL_TOKEN}
        try:
            health = client.get(f"{OOB}/api/internal/v1/oob/health", headers=headers)
            healthy = health.status_code == 200 and health.json().get("ok") is True
        except Exception as exc:  # noqa: BLE001
            healthy = False
            health = None
            print(f"[WARN] OOB health request failed: {type(exc).__name__}: {exc}")
        if not check("P6-03 OOB service healthy", healthy,
                     (health.json().get("store") if healthy and health is not None else None)):
            return finish(args.evidence, run_id, task_id, "")

        try:
            created = client.post(f"{OOB}/api/internal/v1/oob/tokens", headers=headers,
                                  json={"task_id": task_id, "kind": "http", "ttl": 600,
                                        "note": "p6-03 lab ssrf oracle"}).json()
        except Exception as exc:  # noqa: BLE001
            created = {}
            print(f"[WARN] token creation failed: {type(exc).__name__}: {exc}")
        token = str(created.get("token") or "")
        templates = created.get("templates") or {}
        if not check("P6-03 OOB token allocated", bool(token),
                     {"token_len": len(token), "http": templates.get("http")}):
            return finish(args.evidence, run_id, task_id, token)

        target = (f"http://{LAB_TO_OOB_HOST}:{OOB_PORT}/oob/http/{token}"
                  "/ssrf-probe?x=p6-03")
        resp_status = 0
        try:
            resp = client.get(f"{LAB}/ssrf", params={"url": target})
            resp_status = resp.status_code
            blind_ok = resp.status_code == 200 and resp.json() == {"ok": True, "fetched": True}
            body_preview = resp.text[:120]
        except Exception as exc:  # noqa: BLE001
            blind_ok = False
            body_preview = f"{type(exc).__name__}: {exc}"
        check("P6-03 lab /ssrf responds blind (no upstream data)",
              blind_ok, {"status": resp_status, "body": body_preview})

        listing = poll_callbacks(client, task_id, token, time.time() + args.wait)
        callbacks = listing.get("callbacks") or []
        first = callbacks[0] if callbacks else {}
        hit = (listing.get("count", 0) >= 1
               and first.get("protocol") == "http"
               and f"/oob/http/{token}/ssrf-probe" in str(first.get("path") or "")
               and first.get("query") == "x=p6-03")
        check("P6-03 callback recorded in OOB store", hit,
              {"count": listing.get("count"),
               "protocol": first.get("protocol"),
               "path": first.get("path"),
               "query": first.get("query"),
               "source_ip": first.get("source_ip")})

    return finish(args.evidence, run_id, task_id, token)


def finish(evidence_path: str, run_id: str, task_id: str, token: str) -> int:
    passed = sum(1 for item in RESULTS if item["ok"])
    summary = {
        "stage": "P6-03",
        "kind": "lab-blind-ssrf-oob",
        "run_id": run_id,
        "task_id": task_id,
        "token": token,
        "lab": LAB,
        "oob": OOB,
        "results": RESULTS,
        "pass": passed,
        "fail": len(RESULTS) - passed,
    }
    try:
        with open(evidence_path, "w", encoding="utf-8") as handle:
            json.dump(summary, handle, ensure_ascii=False, indent=2)
        print(f"evidence: {evidence_path}")
    except OSError as exc:
        print(f"[WARN] evidence write failed: {exc}")
    ok = summary["fail"] == 0 and summary["pass"] > 0
    print(f"RESULT {'PASS' if ok else 'FAIL'} P6-03 (pass={summary['pass']} fail={summary['fail']})")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
