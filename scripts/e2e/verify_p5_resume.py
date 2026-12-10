"""P5-10 断点续跑验收（宿主机执行）：杀 worker 后从同一 frontier 继续，重复动作=0。

证据口径（诚实说明）：夜间环境没有 LLM key，模型层用 deterministic reasoner fixture；
ReasoningRuntime / 工具执行 / task_* 持久化 / task_context 记账都是真组件。
所以这是"运行时+持久化的断点续跑"，不是"真模型推理的断点续跑"。

用法：python scripts/e2e/verify_p5_resume.py
退出码 0 = PASS。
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
        capture_output=True, encoding="utf-8", errors="replace", timeout=60,
    )
    return (out.stdout or "").strip()


def check(name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


class Api:
    def __init__(self, base: str = BASE):
        self.client = httpx.Client(base_url=base.rstrip("/"), timeout=120, trust_env=False)
        self.token = ""

    def login(self, username: str, password: str) -> None:
        captcha = self.client.get("/api/captcha").json()
        captcha_id = captcha.get("captchaId")
        code = subprocess.run(
            ["docker", "exec", AIAS_REDIS_CONTAINER, "redis-cli", "-a",
             env_value("REDIS_PASSWORD", "local_redis_123"), "--no-auth-warning",
             "GET", f"captcha:{captcha_id}"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=30,
        ).stdout.strip()
        body = self.client.post("/api/auth/login", json={
            "username": username, "password": password,
            "captchaId": captcha_id, "captchaCode": code,
        }).json()
        if body.get("code") != 200:
            raise RuntimeError(f"login failed: {body}")
        self.token = body["data"]["accessToken"]

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}


def run_worker(task_id: str, marker: str, steps: int, hard_exit: bool) -> tuple[int, dict]:
    cmd = [
        "docker", "exec", "-w", "/app", "-e", "PYTHONPATH=/app",
        "-e", "ALLOW_INTERNAL_TARGETS=1", "-e", "KERNEL_SCOPE_ENABLED=0",
        "-e", "KERNEL_APPROVAL_ENABLED=0", "-e", "KERNEL_BUDGET_ENABLED=0",
        "-e", "RUNTIME_BUDGET_MODE=continuous",
        "-e", "RUNTIME_WORKER_LEASE_SECONDS=5",
        "-e", f"P510_URL={LAB}/healthz",
        AIAS_AI_CONTAINER, "python", "scripts/e2e/_runtime_resume_worker.py",
        "--task-id", task_id, "--marker", marker, "--steps", str(steps),
    ]
    if hard_exit:
        cmd.append("--hard-exit")
    out = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=300)
    payload: dict = {}
    for line in (out.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("{"):
            try:
                payload = json.loads(line)
            except json.JSONDecodeError:
                continue
    if not payload:
        payload = {"raw_stdout": (out.stdout or "")[-600:], "raw_stderr": (out.stderr or "")[-900:]}
    return out.returncode, payload


def main() -> int:
    api = Api()
    api.login(env_value("ADMIN_USERNAME", "admin"), env_value("ADMIN_PASSWORD", ""))
    task_id = ""
    try:
        response = api.client.post("/api/v1/tasks", headers=api.headers(), json={
            "target": f"{LAB}/healthz",
            "mode": "recon",
            "scope": {"allow_hosts": ["lab-l1", "lab-l1:18100"], "e2e": "AIAS-P5-RESUME"},
        })
        body = response.json()
        task_id = str(((body or {}).get("data") or {}).get("taskId") or "")
        check("P5-10 创建续跑任务", response.status_code == 200 and bool(task_id),
              response.status_code)
        if not task_id:
            raise RuntimeError(f"task create failed: {body}")

        rc1, run1 = run_worker(task_id, "run1", 2, hard_exit=True)
        ctx1 = run1.get("context") or {}
        check("P5-10 第一轮 worker 被杀（exit 137，非优雅退出）", rc1 == 137,
              {"rc": rc1, "payload": {k: run1.get(k) for k in ("raw_stderr", "raw_stdout")}})
        check("P5-10 第一轮已落库步数（task_context.steps>=2）",
              int(ctx1.get("steps") or 0) >= 2, ctx1)

        # 模拟真实故障：worker 被 kill 后租约还没到期，新进程要等 TTL 才能接管
        time.sleep(7)
        rc2, run2 = run_worker(task_id, "run2", 2, hard_exit=False)
        before2 = run2.get("context_before") or {}
        ctx2 = run2.get("context") or {}
        check("P5-10 新进程从同一 frontier 继续（起始 steps>=2，不是 0）",
              int(before2.get("steps") or 0) >= 2,
              {"context_before": before2, "payload": {k: run2.get(k) for k in ("raw_stderr",)}})
        check("P5-10 续跑后步数继续累加（steps>=4）",
              int(ctx2.get("steps") or 0) >= 4 and rc2 == 0, {"context": ctx2, "rc": rc2})

        attempts = mysql(f"SELECT COUNT(*) FROM task_attempt WHERE task_id='{task_id}';")
        duplicates = mysql(
            f"SELECT COUNT(*) FROM task_attempt WHERE task_id='{task_id}' "
            f"AND duplicate_of IS NOT NULL;")
        evidence = mysql(f"SELECT COUNT(*) FROM task_evidence WHERE task_id='{task_id}';")
        check("P5-10 四次动作全部入库（attempts=4）", attempts == "4",
              {"attempts": attempts, "run1_records": (run1.get("records") or [])[:2],
               "run2_records": (run2.get("records") or [])[:2]})
        # 同一动作重放：runtime 只执行一次，其余记 duplicate 行 → "重复动作=0 次执行"
        check("P5-10 续跑后重复动作只记账不执行（duplicate=3，证据只有 1 条）",
              duplicates == "3" and evidence == "1",
              {"duplicates": duplicates, "evidence": evidence})
    finally:
        if task_id:
            ids = f"'{task_id}'"
            for table in LAYERS:
                mysql(f"DELETE FROM {table} WHERE "
                      f"{'id' if table == 'task' else 'task_id'} IN ({ids});")
            print(f"[cleanup] task={task_id} "
                  f"remaining={mysql(f'SELECT COUNT(*) FROM task WHERE id IN ({ids});')}")

    summary = {
        "stage": "P5-10",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "note": "model layer = deterministic reasoner fixture (no LLM key at night); "
                "runtime/tools/persistence are real",
        "results": RESULTS,
        "pass": sum(1 for r in RESULTS if r["ok"]),
        "fail": sum(1 for r in RESULTS if not r["ok"]),
    }
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE_DIR / f"p5-resume-{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence: {path}")
    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
