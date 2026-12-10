"""P4.5 事件级验收（宿主机执行，P45-07 / P45-08 的 L3 证据）。

分工：
- 宿主：建任务（真 API）、跑容器内 runtime、读 task_event/task_context、清理；
- 容器：真实 RuntimeWorker 之外的 ReasoningRuntime + executor + backend 客户端，
  模型用 deterministic reasoner（无 LLM key），它同时记录"runtime 交给模型的上下文"。

断言：
  1) stagnation 事件存在，且任务状态**不是** done/failed/stopped（停滞只提示不终止）；
  2) critic_rejected 事件存在（无证据的 confirmed 被降级），任务状态同上；
  3) reasoner 收到的 projection 非空、有界（<= max_chars）、含必需段 target/budget；
  4) task_context.context.stagnation 已落库（重启可续算）。

用法：python scripts/e2e/verify_p45_events.py
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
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
LAYERS = [
    "task_evidence", "task_attempt", "task_tree", "task_finding", "task_poc",
    "task_claim", "task_experiment", "task_report", "task_event",
    "task_transition", "task_scope", "task_context", "task",
]
RESULTS: list[dict[str, Any]] = []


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
        ["docker", "exec", AIAS_MYSQL_CONTAINER, "mysql", "-uroot", "-plocal_root_123",
         "-D", "aias", "-N", "-B", "-e", sql],
        capture_output=True, encoding="utf-8", errors="replace", timeout=60)
    return (out.stdout or "").strip()


def check(name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + ("" if detail is None else f" -> {detail}"))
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


def main() -> int:
    api = Api()
    api.login(env_value("ADMIN_USERNAME", "admin"), env_value("ADMIN_PASSWORD", ""))
    task_id = ""
    try:
        resp = api.client.post("/api/v1/tasks", headers=api.h(), json={
            "target": f"{LAB}/healthz", "mode": "recon",
            "scope": {"allow_hosts": ["lab-l1", "lab-l1:18100"], "e2e": "P45-EVENTS"}})
        task_id = resp.json()["data"]["taskId"]

        out = subprocess.run(
            ["docker", "exec", "-w", "/app", "-e", "PYTHONPATH=/app",
             "-e", "ALLOW_INTERNAL_TARGETS=1", "-e", "KERNEL_SCOPE_ENABLED=0",
             "-e", "KERNEL_APPROVAL_ENABLED=0", "-e", "KERNEL_BUDGET_ENABLED=0",
             "-e", "RUNTIME_STAGNATION_STEPS=3",
             AIAS_AI_CONTAINER, "python", "scripts/e2e/_runtime_p45_events.py",
             "--task-id", task_id],
            capture_output=True, encoding="utf-8", errors="replace", timeout=300)
        payload: dict = {}
        for line in (out.stdout or "").splitlines():
            line = line.strip()
            if line.startswith("{"):
                try:
                    payload = json.loads(line)
                except json.JSONDecodeError:
                    continue
        if not payload:
            payload = {"raw_stdout": (out.stdout or "")[-800:],
                       "raw_stderr": (out.stderr or "")[-1200:]}

        events = payload.get("event_types") or []
        check("P45-08 容器内 runtime 跑通（产出事件）", bool(events),
              {"events": events[:12],
               "raw_stderr": (payload.get("raw_stderr") or "")[-900:],
               "raw_stdout": (payload.get("raw_stdout") or "")[-400:]})
        check("P45-08 连续 3 步无新证据 → stagnation 事件落库",
              "stagnation" in events, {"events": events[:12]})
        check("P45-08 停滞只提示不终止（任务未 done/failed/stopped）",
              payload.get("task_state") not in ("done", "failed", "stopped"),
              {"state": payload.get("task_state")})
        check("P45-08 停滞计数已写 task_context（重启可续算）",
              bool(payload.get("context_stagnation")),
              payload.get("context_stagnation"))

        critic = payload.get("critic") or {}
        critic_obs = critic.get("observation") or {}
        finding_status = mysql(
            f"SELECT status FROM task_finding WHERE task_id='{task_id}' "
            f"AND title LIKE 'P4.5 critic%' LIMIT 1;")
        check("P45-08 critic 拒绝无证据的 confirmed（降级为 candidate + critic_rejected 事件）",
              "critic_rejected" in events
              and finding_status == "candidate"
              and not critic_obs.get("error"),
              {"finding_status_in_db": finding_status,
               "event_present": "critic_rejected" in events,
               "observation_error": critic_obs.get("error")})

        seen = payload.get("reasoner_seen") or []
        last = seen[-1] if seen else {}
        check("P45-07 reasoner 收到有界 projection（含 target/budget 必需段）",
              bool(last.get("projection_keys"))
              and {"target", "budget"} <= set(last.get("projection_keys") or [])
              and int(last.get("projection_chars") or 0) <= 4000,
              {"keys": last.get("projection_keys"), "chars": last.get("projection_chars")})

        rows = mysql(f"SELECT COUNT(*) FROM task_event WHERE task_id='{task_id}' "
                     f"AND type='stagnation';")
        check("P45-08 DB 里确实有 stagnation 行", rows.isdigit() and int(rows) >= 1, rows)
    finally:
        if task_id:
            ids = f"'{task_id}'"
            for table in LAYERS:
                mysql(f"DELETE FROM {table} WHERE "
                      f"{'id' if table == 'task' else 'task_id'} IN ({ids});")
            print(f"[cleanup] task={task_id} "
                  f"remaining={mysql(f'SELECT COUNT(*) FROM task WHERE id IN ({ids});')}")

    summary = {"stage": "P4.5", "items": ["P45-07", "P45-08"],
               "note": "model layer = deterministic reasoner fixture; runtime/executor/persistence real",
               "results": RESULTS,
               "pass": sum(1 for r in RESULTS if r["ok"]),
               "fail": sum(1 for r in RESULTS if not r["ok"]),
               "generated_at": datetime.now(timezone.utc).isoformat()}
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE_DIR / f"p45-events-{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence: {path}")
    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
