"""P6-03 盲 SSRF → OOB 回连 → task_evidence 验收（宿主机执行）。

分工：
- 宿主机负责"真栈前置"：登录、建任务（真 API）、清理（按 id 清子表，保证 task=0）；
- 容器内 runner 负责"真工具"：oob_probe / oob_poll 是服务进程里的 Python handler，
  注入靶场后用真 UDP/HTTP 回连产生证据。

用法：python scripts/e2e/verify_p6_ssrf.py
退出码 0 = PASS。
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
        password_redis = env_value("REDIS_PASSWORD", "local_redis_123")
        code = subprocess.run(
            ["docker", "exec", AIAS_REDIS_CONTAINER, "redis-cli", "-a", password_redis,
             "--no-auth-warning", "GET", f"captcha:{captcha_id}"],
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


def run_runner(task_id: str) -> tuple[int, dict]:
    cmd = [
        "docker", "exec", "-w", "/app", "-e", "PYTHONPATH=/app",
        "-e", "ALLOW_INTERNAL_TARGETS=1", AIAS_AI_CONTAINER,
        "python", "scripts/e2e/_oob_ssrf_runner.py", "--task-id", task_id, "--lab", LAB,
    ]
    out = subprocess.run(cmd, capture_output=True, encoding="utf-8", errors="replace", timeout=120)
    payload: dict = {}
    for line in reversed((out.stdout or "").splitlines()):
        line = line.strip()
        if line.startswith("{"):
            try:
                payload = json.loads(line)
                break
            except json.JSONDecodeError:
                continue
    if not payload:
        payload = {"stdout": out.stdout[-800:], "stderr": out.stderr[-800:]}
    return out.returncode, payload


def main() -> int:
    api = Api()
    # 2026-12-10：原来默认值是空串，未导出 ADMIN_PASSWORD 时一定 20002（P6-03 长期红的真因之一）
    api.login(env_value("ADMIN_USERNAME", "admin"),
              env_value("ADMIN_PASSWORD", "Sentinel@Test2026"))
    task_id = ""
    try:
        response = api.client.post("/api/v1/tasks", headers=api.headers(), json={
            "target": f"{LAB}/ssrf",
            "mode": "recon",
            "scope": {"allow_hosts": ["lab-l1", "lab-l1:18100"], "e2e": "AIAS-P6"},
        })
        status = response.status_code
        body = response.json() if response.headers.get("content-type", "").startswith("application/json") else {}
        task_id = str(((body or {}).get("data") or {}).get("taskId") or "")
        check("P6-03 创建 OOB 验收任务", status == 200 and bool(task_id), status)
        if not task_id:
            raise RuntimeError(f"task create failed: {body}")

        rc, payload = run_runner(task_id)
        poll = payload.get("poll") or {}
        check("P6-03 oob_probe 分配 token 并注入靶场",
              bool(payload.get("token")) and (payload.get("ssrf") or {}).get("status") == 200,
              {"ssrf": payload.get("ssrf"), "token_len": len(payload.get("token") or "")})
        check("P6-03 靶场盲 SSRF 收到 OOB 回连（hit=true）",
              bool(poll.get("hit")) and poll.get("count", 0) >= 1,
              {"count": poll.get("count"), "callbacks": poll.get("callbacks")})
        evidence_ids = poll.get("evidence_ids") or []
        check("P6-03 oob_poll 写入 task_evidence", bool(evidence_ids) and rc == 0,
              {"evidence_ids": evidence_ids, "rc": rc, "verdict": poll.get("verdict")})

        rows = mysql(
            f"SELECT COUNT(*) FROM task_evidence WHERE task_id='{task_id}' "
            f"AND evidence_type='oob_callback';")
        check("P6-03 库中证据行真实存在（evidence_type=oob_callback）",
              rows.isdigit() and int(rows) >= 1, rows)

        # 靶场侧探针：宿主机解析不到容器名，必须从 sentinel-net 内的容器去看
        hits_out = subprocess.run(
            ["docker", "exec", AIAS_AI_CONTAINER, "python", "-c",
             f"import httpx;print(httpx.get('{LAB}/_lab/ssrf_hits',timeout=10).text)"],
            capture_output=True, encoding="utf-8", errors="replace", timeout=60,
        ).stdout
        try:
            hits = json.loads(hits_out.strip().splitlines()[-1])
        except Exception:  # noqa: BLE001
            hits = {"count": 0, "raw": hits_out[-200:]}
        check("P6-03 靶场侧记录到服务端真实 fetch", hits.get("count", 0) >= 1,
              {"count": hits.get("count")})
    finally:
        if task_id:
            ids = f"'{task_id}'"
            for table in LAYERS:
                mysql(f"DELETE FROM {table} WHERE "
                      f"{'id' if table == 'task' else 'task_id'} IN ({ids});")
            print(f"[cleanup] task={task_id} remaining={mysql(f'SELECT COUNT(*) FROM task WHERE id IN ({ids});')}")

    summary = {
        "stage": "P6-03",
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "base": BASE,
        "lab": LAB,
        "results": RESULTS,
        "pass": sum(1 for r in RESULTS if r["ok"]),
        "fail": sum(1 for r in RESULTS if not r["ok"]),
    }
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE_DIR / f"p6-ssrf-{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence: {path}")
    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
