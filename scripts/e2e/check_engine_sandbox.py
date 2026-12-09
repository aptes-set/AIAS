"""S0-01：扫描必须真在沙箱里跑（不允许"回退进程内执行"）。

做法：建两个**必然触发多线程**的扫描类型（alive_detect / sensitive_file）→ 等 FINISHED →
检查 engine 最近日志里是否还有回退。python 实现（避免 PowerShell 5.1 的引号/中文编码坑）。

用法：python scripts/e2e/check_engine_sandbox.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT.parent / "AIAS-docker" / ".env"
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "acceptance"
BASE = os.getenv("AIAS_BASE", "http://127.0.0.1:18082")
LAB = os.getenv("LAB_URL", "http://lab-l1:18100").rstrip("/")
RESULTS: list[dict[str, Any]] = []
CREATED: list[str] = []


def env_value(key: str, default: str = "") -> str:
    if os.getenv(key):
        return os.environ[key]
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            line = line.strip()
            if line.startswith(f"{key}="):
                return line.split("=", 1)[1].strip()
    return default


def mysql(sql: str) -> str:
    out = subprocess.run(
        ["docker", "exec", "aias-mysql", "mysql", "-uroot", "-plocal_root_123", "-D", "aias",
         "-N", "-B", "-e", sql],
        capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    return (out.stdout or "").strip()


def check(name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=60, trust_env=False)
    captcha_id = client.get("/api/captcha").json()["captchaId"]
    code = subprocess.run(
        ["docker", "exec", "aias-redis", "redis-cli", "-a",
         env_value("REDIS_PASSWORD", "local_redis_123"), "--no-auth-warning",
         "GET", f"captcha:{captcha_id}"],
        capture_output=True, encoding="utf-8", errors="replace", timeout=30).stdout.strip()
    body = client.post("/api/auth/login", json={
        "username": env_value("ADMIN_USERNAME", "admin"),
        "password": env_value("ADMIN_PASSWORD", ""),
        "captchaId": captcha_id, "captchaCode": code}).json()
    h = {"Authorization": f"Bearer {body['data']['accessToken']}"}

    for scan_type in ("alive_detect", "sensitive_file"):
        created = client.post("/api/scan-tasks", headers=h, json={
            "taskName": f"AUDIT-S0-{scan_type}", "target": f"{LAB}/healthz" if scan_type == "alive_detect" else LAB,
            "scanType": scan_type, "autoReport": False}).json()
        task_id = str(created.get("data") or "")
        if task_id:
            CREATED.append(task_id)
        status = ""
        deadline = time.time() + 120
        while time.time() < deadline:
            detail = (client.get(f"/api/scan-tasks/{task_id}", headers=h).json().get("data") or {})
            status = str(detail.get("status") or "")
            if status in ("FINISHED", "FAILED", "STOPPED"):
                break
            time.sleep(2)
        check(f"S0-01 {scan_type} 扫描完成", status == "FINISHED", {"id": task_id, "status": status})

    logs = subprocess.run(["docker", "logs", "--since", "10m", "aias-engine"],
                          capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    blob = (logs.stdout or "") + (logs.stderr or "")
    fallback = blob.count("回退进程内执行")
    check("S0-01 近 10 分钟无'回退进程内执行'", fallback == 0, {"fallback_lines": fallback})

    for task_id in CREATED:
        mysql(f"DELETE FROM vulnerability WHERE task_id={task_id};")
        mysql(f"DELETE FROM scan_report WHERE task_id={task_id};")
        mysql(f"DELETE FROM scan_task WHERE id={task_id};")
    print(f"[cleanup] scan={len(CREATED)} remaining={mysql('SELECT COUNT(*) FROM scan_task;')}")

    summary = {"stage": "S0", "generated_at": datetime.now(timezone.utc).isoformat(),
               "results": RESULTS,
               "pass": sum(1 for r in RESULTS if r["ok"]),
               "fail": sum(1 for r in RESULTS if not r["ok"])}
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE_DIR / f"engine-sandbox-{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence: {path}")
    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
