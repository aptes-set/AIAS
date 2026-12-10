#!/usr/bin/env python
"""Phase 5.4 切读后的冒烟：跑 3 个真任务，证明读切 v2 之后整条链还能跑。

判据（B5 验收②）：
  · 3 个任务都能推进到 ≥6 步（不是"创建成功就算"）；
  · 每个任务都有 task_evidence 落库；
  · 期间 http_exchange 仍双写一致（读切不动写路径，但顺手再采一次）。
"""
from __future__ import annotations

import json
import pathlib
import subprocess
import sys
import time

import httpx

ROOT = pathlib.Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "e2e"))

from _lab_auth import login_with_bootstrap  # noqa: E402

BACKEND = "http://127.0.0.1:18082"
MYSQL = ["docker", "exec", "aias-mysql", "mysql", "-uroot", "-plocal_root_123", "-N", "-B", "-e"]
OUT = ROOT / "docs" / "evidence" / "b5" / "read-switch-smoke.json"


def sql(query: str) -> str:
    proc = subprocess.run(MYSQL + [query], capture_output=True, text=True, timeout=120,
                          encoding="utf-8", errors="replace")
    return (proc.stdout or "").strip()


def first_int(query: str) -> int:
    lines = sql(query).splitlines()
    try:
        return int(lines[0])
    except (IndexError, ValueError):
        return 0


def main() -> int:
    runs = []
    with httpx.Client(base_url=BACKEND, timeout=30, trust_env=False) as client:
        token, _pw = login_with_bootstrap(client)
        if not token:
            print("[BLOCKED] 登录失败")
            return 1
        headers = {"Authorization": f"Bearer {token}"}
        for index in range(1, 4):
            resp = client.post("/api/v1/tasks", headers=headers, json={
                "target": "http://aias-backend:8080/actuator/health", "mode": "pentest",
                "scope": {"allow_hosts": ["aias-backend", "127.0.0.1"]},
                "authorizationRef": f"E2E-PHASE5-SMOKE-{int(time.time())}",
            })
            task_id = str((((resp.json() or {}).get("data") or {}).get("taskId")) or "")
            if not task_id:
                runs.append({"task": "", "error": (resp.text or "")[:200]})
                continue
            deadline = time.time() + 240
            steps = 0
            while time.time() < deadline:
                steps = first_int("SELECT COUNT(*) FROM aias.task_event "
                                  f"WHERE task_id='{task_id}' AND type='tool_call';")
                if steps >= 6:
                    break
                time.sleep(5)
            state = sql(f"SELECT state FROM aias.task WHERE id='{task_id}';").splitlines()
            evidence = first_int("SELECT COUNT(*) FROM aias.task_evidence "
                                 f"WHERE task_id='{task_id}';")
            client.post(f"/api/v1/tasks/{task_id}/stop", headers=headers,
                        json={"reason": "phase5 smoke"})
            runs.append({"task": task_id, "steps": steps,
                         "state": (state[0] if state else ""), "evidence": evidence})
            print(json.dumps(runs[-1], ensure_ascii=False), flush=True)

    v1 = first_int("SELECT COUNT(*) FROM aias.http_exchange;")
    v2 = first_int("SELECT COUNT(*) FROM aias.http_exchange_v2;")
    payload = {
        "batch": "B5",
        "what": "切读 v2 之后的冒烟（3 个真任务）",
        "runs": runs,
        "http_exchange": {"v1": v1, "v2": v2, "delta": v2 - v1},
        "ok": all(int(item.get("steps") or 0) >= 6 and int(item.get("evidence") or 0) > 0
                  for item in runs) and v2 - v1 == 0,
        "timestamp": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(json.dumps(payload, ensure_ascii=False, indent=2), encoding="utf-8")
    print(json.dumps(payload, ensure_ascii=False, indent=2))
    print(f"[{'PASS' if payload['ok'] else 'FAIL'}] read-switch smoke -> {OUT.as_posix()}")
    return 0 if payload["ok"] else 1


if __name__ == "__main__":
    sys.exit(main())
