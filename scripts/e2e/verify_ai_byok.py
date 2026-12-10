"""AI BYOK 验收（S5）：内部 ai-config 端点 + 真模型跑一步 + pause 文件。

前置（lead 执行）：
  1) .env `RUNTIME_WORKER_ENABLED=1`
  2) docker compose up -d ai-platform（让 worker 起来）
  3) 平时用 /tmp/runtime.pause 暂停，验收时临时移除

用法：
  python scripts/e2e/verify_ai_byok.py --only S5-01
  python scripts/e2e/verify_ai_byok.py --only S5-02
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

import httpx
# 2026-12-10 (L6 ⑨)：容器名不再写死，支持 AIAS_*_CONTAINER 覆盖（默认值 = 主栈容器名）。
# 这样同一套验收脚本能在 B1（aias-ai-2 / aias-db-2 / ...）上跑，而不必改脚本。
AIAS_AI_CONTAINER = os.environ.get("AIAS_AI_CONTAINER", "aias-ai")
AIAS_MYSQL_CONTAINER = os.environ.get("AIAS_MYSQL_CONTAINER", "aias-mysql")
AIAS_ENGINE_TOOLS_CONTAINER = os.environ.get("AIAS_ENGINE_TOOLS_CONTAINER", "aias-engine-tools")
AIAS_REDIS_CONTAINER = os.environ.get("AIAS_REDIS_CONTAINER", "aias-redis")
AIAS_BACKEND_CONTAINER = os.environ.get("AIAS_BACKEND_CONTAINER", "aias-backend")

ROOT = Path(__file__).resolve().parents[2]
ENV_FILE = ROOT.parent / "AIAS-docker" / ".env"
EVIDENCE_DIR = ROOT / "docs" / "evidence" / "acceptance"
BASE = os.getenv("AIAS_BASE", "http://127.0.0.1:18082")
LAB = os.getenv("LAB_URL", "http://lab-l1:18100").rstrip("/")
RESULTS: list[dict[str, Any]] = []
TASKS: list[str] = []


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
        ["docker", "exec", AIAS_MYSQL_CONTAINER, "mysql", "-uroot", "-plocal_root_123", "-D", "aias",
         "-N", "-B", "-e", sql],
        capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    return (out.stdout or "").strip()


def check(item: str, name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


class Api:
    def __init__(self) -> None:
        self.client = httpx.Client(base_url=BASE, timeout=120, trust_env=False)
        self.token = ""

    def login(self, username: str, password: str) -> None:
        captcha_id = self.client.get("/api/captcha").json()["captchaId"]
        code = subprocess.run(
            ["docker", "exec", AIAS_REDIS_CONTAINER, "redis-cli", "-a",
             env_value("REDIS_PASSWORD", "local_redis_123"), "--no-auth-warning",
             "GET", f"captcha:{captcha_id}"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=30).stdout.strip()
        body = self.client.post("/api/auth/login", json={
            "username": username, "password": password,
            "captchaId": captcha_id, "captchaCode": code}).json()
        if body.get("code") != 200:
            raise RuntimeError(f"login failed: {body}")
        self.token = body["data"]["accessToken"]

    def h(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def post(self, path: str, payload: Any) -> Any:
        r = self.client.post(path, headers=self.h(), json=payload)
        return r.status_code, r.json()

    def get(self, path: str, **kw) -> Any:
        r = self.client.get(path, headers=self.h(), **kw)
        return r.status_code, r.json()


def internal(path: str, method: str = "GET", payload: Any = None) -> tuple[int, Any]:
    headers = {"X-Internal-Token": env_value("INTERNAL_API_TOKEN")}
    with httpx.Client(base_url=BASE, timeout=60, trust_env=False) as c:
        r = c.request(method, path, headers=headers, json=payload)
    try:
        return r.status_code, r.json()
    except Exception:  # noqa: BLE001
        return r.status_code, r.text


def create_task(api: Api, target: str) -> str:
    st, body = api.post("/api/v1/tasks", {
        "target": target, "mode": "recon",
        "scope": {"allow_hosts": ["lab-l1", "lab-l1:18100"], "e2e": "BYOK-AUDIT"}})
    task_id = str((body.get("data") or {}).get("taskId") or "")
    if task_id:
        TASKS.append(task_id)
    return task_id


def pause_worker(paused: bool) -> str:
    cmd = ("touch /tmp/runtime.pause" if paused else "rm -f /tmp/runtime.pause")
    out = subprocess.run(["docker", "exec", AIAS_AI_CONTAINER, "sh", "-c", cmd],
                         capture_output=True, encoding="utf-8", errors="replace", timeout=30)
    return (out.stdout or out.stderr or "").strip()


def run_s5_01(api: Api) -> None:
    task_id = create_task(api, f"{LAB}/healthz")
    check("S5-01", "创建验收任务", bool(task_id), task_id)
    if not task_id:
        return
    st, body = internal(f"/api/internal/v1/tasks/{task_id}/ai-config")
    payload = body.get("data") if isinstance(body, dict) else None
    ok = st == 200 and isinstance(payload, dict) and "configured" in payload
    check("S5-01 内部 ai-config 端点返回结构", ok, {"status": st, "keys": sorted(payload or {})})
    if ok and payload.get("configured"):
        check("S5-01 配置含 provider/model（不含明文 key 到日志）",
              bool(payload.get("provider")) and bool(payload.get("model")),
              {k: payload.get(k) for k in ("provider", "model", "base_url")})


def run_s5_02(api: Api) -> None:
    pause_worker(False)
    try:
        task_id = create_task(api, f"{LAB}/healthz")
        check("S5-02", "创建任务（worker 未暂停）", bool(task_id), task_id)
        if not task_id:
            return
        steps = 0
        tokens = 0
        deadline = time.time() + 150
        while time.time() < deadline:
            st, body = internal(f"/api/internal/v1/tasks/{task_id}/context")
            data = body.get("data") if isinstance(body, dict) else {}
            steps = int((data or {}).get("steps") or 0)
            tokens = int((data or {}).get("tokens_spent") or 0)
            if steps >= 1 and tokens > 0:
                break
            time.sleep(5)
        check("S5-02", "worker 真跑了至少一步（steps>=1）", steps >= 1, {"steps": steps})
        check("S5-02", "走的是真模型（tokens_spent>0）", tokens > 0, {"tokens": tokens})
        events = mysql(f"SELECT type FROM task_event WHERE task_id='{task_id}' GROUP BY type;").split()
        check("S5-02", "事件里有决策帧（decision_frame）", "decision_frame" in events, events[:10])
    finally:
        pause_worker(True)


def cleanup() -> None:
    for task_id in TASKS:
        for table in ("task_evidence", "task_attempt", "task_tree", "task_finding", "task_poc",
                      "task_claim", "task_experiment", "task_report", "task_event",
                      "task_transition", "task_scope", "task_context"):
            mysql(f"DELETE FROM {table} WHERE task_id='{task_id}';")
        mysql(f"DELETE FROM task WHERE id='{task_id}';")
    print(f"[cleanup] tasks={len(TASKS)} remaining={mysql('SELECT COUNT(*) FROM task;')}")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="all", choices=["all", "S5-01", "S5-02"])
    args = parser.parse_args()

    api = Api()
    api.login(env_value("ADMIN_USERNAME", "admin"), env_value("ADMIN_PASSWORD", ""))
    try:
        if args.only in ("all", "S5-01"):
            run_s5_01(api)
        if args.only in ("all", "S5-02"):
            run_s5_02(api)
    finally:
        cleanup()

    summary = {"stage": "S5", "only": args.only,
               "generated_at": datetime.now(timezone.utc).isoformat(),
               "results": RESULTS,
               "pass": sum(1 for r in RESULTS if r["ok"]),
               "fail": sum(1 for r in RESULTS if not r["ok"])}
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE_DIR / f"ai-byok-{args.only}-{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence: {path}")
    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
