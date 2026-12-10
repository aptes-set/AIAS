"""运维页验收（S4）：引擎心跳/队列 + 操作日志。

覆盖：
  S4-01  /api/monitor/engines 有在线引擎；/api/monitor/queue 有队列数据
  S4-02  /api/admin/logs 分页可查（有记录），详情可取
  S4-03  /api/dashboard/stats 概览数字可用

用法：python scripts/e2e/verify_ops_pages.py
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


def check(name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


def main() -> int:
    client = httpx.Client(base_url=BASE, timeout=60, trust_env=False)
    captcha_id = client.get("/api/captcha").json()["captchaId"]
    code = subprocess.run(
        ["docker", "exec", AIAS_REDIS_CONTAINER, "redis-cli", "-a",
         env_value("REDIS_PASSWORD", "local_redis_123"), "--no-auth-warning",
         "GET", f"captcha:{captcha_id}"],
        capture_output=True, encoding="utf-8", errors="replace", timeout=30).stdout.strip()
    body = client.post("/api/auth/login", json={
        "username": env_value("ADMIN_USERNAME", "admin"),
        "password": env_value("ADMIN_PASSWORD", ""),
        "captchaId": captcha_id, "captchaCode": code}).json()
    token = body["data"]["accessToken"]
    h = {"Authorization": f"Bearer {token}"}

    engines = client.get("/api/monitor/engines", headers=h).json()
    engine_list = engines.get("data") or []
    check("S4-01 引擎心跳在线", bool(engine_list),
          {"count": len(engine_list),
           "first": (engine_list[0] if engine_list else {}).get("engineId", "")[:12]})

    overview = client.get("/api/monitor/overview", headers=h).json().get("data") or {}
    check("S4-01 监控概览有数据", bool(overview), sorted(overview)[:8])

    queue = client.get("/api/monitor/queue", headers=h).json().get("data")
    check("S4-01 队列数据可读", queue is not None, str(queue)[:120])

    logs = client.get("/api/admin/logs", headers=h, params={"pageNum": 1, "pageSize": 5}).json()
    page = logs.get("data") or {}
    records = page.get("records") or []
    check("S4-02 操作日志可查（分页）", bool(records), {"total": page.get("total"), "n": len(records)})
    if records:
        log_id = records[0].get("id")
        detail = client.get(f"/api/admin/logs/{log_id}", headers=h).json()
        check("S4-02 日志详情可取", detail.get("code") == 200 and bool(detail.get("data")), log_id)

    stats = client.get("/api/dashboard/stats", headers=h).json().get("data") or {}
    check("S4-03 仪表盘统计可用", bool(stats), sorted(stats)[:8])

    summary = {"stage": "S4", "generated_at": datetime.now(timezone.utc).isoformat(),
               "results": RESULTS,
               "pass": sum(1 for r in RESULTS if r["ok"]),
               "fail": sum(1 for r in RESULTS if not r["ok"])}
    EVIDENCE_DIR.mkdir(parents=True, exist_ok=True)
    path = EVIDENCE_DIR / f"ops-pages-{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
    path.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence: {path}")
    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
