#!/usr/bin/env python
"""Phase 5.4：走产品写路径写**一条**证据（收尾验证用：v2 该长 1，v1 该不动）。

由 `phase5_finalize.ps1` 调用；也可以单独跑。
"""
from __future__ import annotations

import json
import subprocess
import sys
import time
import uuid
from pathlib import Path

import httpx

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "e2e"))

from _lab_auth import login_with_bootstrap  # noqa: E402

BACKEND = "http://127.0.0.1:18082"


def main() -> int:
    with httpx.Client(base_url=BACKEND, timeout=30, trust_env=False) as client:
        token, _pw = login_with_bootstrap(client)
        if not token:
            print("[FAIL] 登录失败")
            return 1
        headers = {"Authorization": f"Bearer {token}"}
        # 必须挂在真任务上：http_exchange.task_id 是 bigint（由 _legacy_task_id 从 UUID 映射），
        # 而写接口要求 taskId 非空，所以先建一个一次性任务。
        resp = client.post("/api/v1/tasks", headers=headers, json={
            "target": "http://aias-backend:8080/actuator/health", "mode": "pentest",
            "scope": {"allow_hosts": ["aias-backend", "127.0.0.1"]},
            "authorizationRef": f"E2E-PHASE5-FINALIZE-{time.time()}",
        })
        task_id = str((((resp.json() or {}).get("data") or {}).get("taskId")) or "")
        if not task_id:
            print("[FAIL] 建任务失败")
            return 1

        payload = [{
            "taskUuid": task_id,
            "label": "phase5-finalize",
            "method": "GET",
            "url": f"http://aias-backend:8080/actuator/health?finalize={uuid.uuid4().hex[:8]}",
            "requestHeaders": json.dumps({"Accept": "application/json"}, ensure_ascii=False),
            "responseStatus": 200,
            "responseHeaders": json.dumps({"Content-Type": "application/json"}),
            "responseBody": json.dumps({"finalize": True}),
            "elapsedMs": 7,
        }]
        subprocess.run(["docker", "cp", str(ROOT / "scripts" / "migrate" / "_phase5_writer.py"),
                        "aias-ai:/tmp/_phase5_writer.py"], capture_output=True, text=True)
        proc = subprocess.run(["docker", "exec", "aias-ai", "python", "/tmp/_phase5_writer.py",
                               json.dumps(payload, ensure_ascii=False)],
                              capture_output=True, text=True, timeout=120,
                              encoding="utf-8", errors="replace")
        line = next((item for item in (proc.stdout or "").splitlines()
                     if item.startswith("PHASE5_WRITES=")), "")
        print(line[:400] if line else (proc.stderr or proc.stdout)[:300])
        client.post(f"/api/v1/tasks/{task_id}/stop", headers=headers,
                    json={"reason": "phase5 finalize"})
        return 0 if line and "exchangeId" in line else 1


if __name__ == "__main__":
    sys.exit(main())
