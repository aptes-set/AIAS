"""L6 ⑨ B1（跨环境）功能往返：另一套容器名/端口/卷上跑通 登录 -> 建任务 -> worker 推进。

前置（AIAS-docker 目录）：
    docker compose -p aias-b1 -f docker-compose.yml -f docker-compose.env-b1.local.yml \
        up -d mysql redis rabbitmq qdrant backend ai-platform
    # 后端 http://127.0.0.1:18083，MySQL aias-db-2（3308），AI 容器 aias-ai-2

读的是 B1 自己的 MySQL（docker exec aias-db-2），不是 API 自述，避免"接口说跑了"的自证。
"""
from __future__ import annotations

import subprocess
import sys
import time

import httpx

sys.path.insert(0, "scripts/e2e")
from _lab_auth import login_with_bootstrap  # noqa: E402

BASE = "http://127.0.0.1:18083"
MYSQL = ["docker", "exec", "aias-db-2", "mysql", "-uroot", "-plocal_root_123", "-N", "-B", "-e"]


def sql(query: str) -> str:
    proc = subprocess.run(MYSQL + [query], capture_output=True, text=True, timeout=60,
                          encoding="utf-8", errors="replace")
    return (proc.stdout or "").strip()


def main() -> int:
    with httpx.Client(base_url=BASE, timeout=30, trust_env=False) as client:
        try:
            token, password = login_with_bootstrap(client)
        except Exception as exc:  # noqa: BLE001
            print(f"[BLOCKED] B1 不可用（{BASE}）：{type(exc).__name__}: {exc}")
            return 1
        print("login token:", bool(token), "password:", password)
        if not token:
            return 1
        resp = client.post("/api/v1/tasks", headers={"Authorization": f"Bearer {token}"}, json={
            "target": "http://aias-backend-2:8080/actuator/health",
            "mode": "pentest",
            "scope": {"allow_hosts": ["aias-backend-2", "127.0.0.1"]},
            "authorizationRef": "E2E-B1",
        })
        task_id = str((((resp.json() or {}).get("data") or {}).get("taskId")) or "")
        print("task:", task_id, "http:", resp.status_code)
        if not task_id:
            print("body:", (resp.text or "")[:200])
            return 1
        for _ in range(24):
            steps = sql(f"SELECT COUNT(*) FROM aias.task_event WHERE task_id='{task_id}' AND type='tool_call';")
            state = sql(f"SELECT state FROM aias.task WHERE id='{task_id}';")
            print(f"  steps={steps} state={state}")
            if steps and int(steps.splitlines()[0]) >= 2:
                break
            time.sleep(5)
    final_steps = sql(f"SELECT COUNT(*) FROM aias.task_event WHERE task_id='{task_id}' AND type='tool_call';")
    final_state = sql(f"SELECT state FROM aias.task WHERE id='{task_id}';")
    ok = bool(final_steps) and int(final_steps.splitlines()[0]) >= 2
    print(f"[{'PASS' if ok else 'FAIL'}] B1 round-trip steps={final_steps} state={final_state}")
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
