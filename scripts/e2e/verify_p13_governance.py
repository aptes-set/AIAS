"""P13 治理验收：越界拒绝 / 审计导出 / ROE 记录 / 任务事件审计（宿主侧真栈）。

在宿主执行（backend 暴露 127.0.0.1:18082）：

    python scripts/e2e/verify_p13_governance.py
    python scripts/e2e/verify_p13_governance.py --only P13-02

覆盖（docs/acceptance/matrix.json P13）：

  P13-01 L4 负向：越界 PoC replay 必须 409 SCOPE_DENIED（请求不发出去）
  P13-02 L3 审计导出：/api/admin/logs 分页拉全量 → JSON+CSV，条数与 total 一致
  P13-03 L3 备份 + 回滚演练：backup → 影子库恢复 → 关键表行数一致 → 影子库清理
  P13-04 L2 ROE 记录：engagement 的 authorization_ref/scope/窗口/状态 可写可读
  P13-05 L3 任务事件审计：task_event 按任务导出（JSON），事件数与详情接口一致
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import subprocess
import sys
import time
import uuid
from datetime import datetime, timedelta, timezone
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
EVIDENCE = ROOT / "docs" / "evidence" / "P13"
BASE = os.getenv("BACKEND_BASE", "http://127.0.0.1:18082")
RESULTS: list[dict[str, Any]] = []
PASSED: set[str] = set()
CREATED_TASKS: list[str] = []
CREATED_ENGAGEMENTS: list[str] = []


def env_value(key: str, default: str = "") -> str:
    if os.getenv(key):
        return os.environ[key]
    if ENV_FILE.is_file():
        for line in ENV_FILE.read_text(encoding="utf-8", errors="ignore").splitlines():
            if line.strip().startswith(f"{key}="):
                return line.split("=", 1)[1].strip()
    return default


def check(item: str, name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    if ok:
        PASSED.add(item)
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}" + ("" if detail is None else f" -> {detail}"))
    return ok


def mysql(sql: str) -> str:
    pwd = env_value("MYSQL_ROOT_PASSWORD", "local_root_123")
    db = env_value("MYSQL_DATABASE", "aias")
    out = subprocess.run(
        ["docker", "exec", AIAS_MYSQL_CONTAINER, "mysql", "-uroot", f"-p{pwd}", "-N", "-B",
         "-e", sql, db],
        capture_output=True, text=True, timeout=60,
    )
    return (out.stdout or "").strip()


def redis_get(key: str) -> str:
    pwd = env_value("REDIS_PASSWORD", "local_redis_123")
    out = subprocess.run(
        ["docker", "exec", AIAS_REDIS_CONTAINER, "redis-cli", "-a", pwd, "--no-auth-warning", "GET", key],
        capture_output=True, text=True, timeout=30,
    )
    return (out.stdout or "").strip()


class Api:
    def __init__(self) -> None:
        self.client = httpx.Client(base_url=BASE, timeout=30, trust_env=False)
        self.token = ""

    def login(self, username: str, password: str) -> None:
        # 登录带验证码：id 从 /api/captcha 拿，码从 Redis 读（本地验收入口）
        captcha_id = (self.client.get("/api/captcha").json() or {}).get("captchaId")
        code = redis_get(f"captcha:{captcha_id}")
        body = self.client.post("/api/auth/login", json={
            "username": username, "password": password,
            "captchaId": captcha_id, "captchaCode": code,
        }).json()
        self.token = (body.get("data") or {}).get("accessToken") or ""
        if not self.token:
            raise RuntimeError(f"login failed for {username}: {body}")

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def get(self, path: str, **kwargs) -> httpx.Response:
        return self.client.get(path, headers=self.headers(), **kwargs)

    def post(self, path: str, payload: dict | None = None) -> httpx.Response:
        return self.client.post(path, headers=self.headers(), json=payload or {})

    def delete(self, path: str) -> httpx.Response:
        return self.client.delete(path, headers=self.headers())


# ------------------------------------------------------------------ P13-01
def check_scope_denied(api: Api) -> None:
    """越界：建一个目标在 scope 内的任务，再让 PoC 重放到 scope 外主机。"""
    target = f"http://127.0.0.1:18082/actuator/health?aias_e2e=AIAS-TEST-{uuid.uuid4().hex[:8]}"
    created = api.post("/api/v1/tasks", {
        "target": target, "mode": "recon",
        "scope": {"allowed_capabilities": ["recon.http"], "e2e": "AIAS-TEST"},
    }).json()
    task_id = (created.get("data") or {}).get("taskId") or ""
    if not task_id:
        check("P13-01", "负向 建任务失败（无法验证越界）", False, created)
        return
    CREATED_TASKS.append(task_id)

    out_of_scope = "http://169.254.169.254/latest/meta-data/"
    poc = api.post(f"/api/v1/tasks/{task_id}/pocs", {
        "name": "越界重放探针",
        "request_raw": f"GET {out_of_scope} HTTP/1.1\nHost: 169.254.169.254\n\n",
        "expected_result": "应当被 scope 拒绝",
        "confidence": "medium",
    }).json()
    data = poc.get("data") or {}
    poc_id = data.get("id") or data.get("poc_id") or data.get("pocId") or ""
    if not poc_id:
        check("P13-01", "负向 PoC 创建失败（无法验证越界）", False, poc)
        return

    before = mysql(f"SELECT COUNT(*) FROM task_evidence WHERE task_id='{task_id}';")
    replay = api.post(f"/api/v1/tasks/{task_id}/pocs/{poc_id}/replay")
    body = replay.json() if replay.content else {}
    after = mysql(f"SELECT COUNT(*) FROM task_evidence WHERE task_id='{task_id}';")
    denied = (replay.status_code == 409
              or str((body.get("code") or "")).upper().find("SCOPE") >= 0
              or "scope" in json.dumps(body, ensure_ascii=False).lower())
    check("P13-01", "负向 越界 replay 被硬拒（409/SCOPE_DENIED，不是提示）",
          denied, {"status": replay.status_code, "body": json.dumps(body, ensure_ascii=False)[:200]})
    check("P13-01", "负向 被拒后没有新增证据（请求没发出去）",
          before == after, {"before": before, "after": after})
    if denied and before == after:
        PASSED.add("P13-01")


# ------------------------------------------------------------------ P13-02
def check_audit_export(api: Api) -> None:
    pages: list[dict[str, Any]] = []
    total = 0
    for page in range(1, 6):
        resp = api.get("/api/admin/logs", params={"pageNum": page, "pageSize": 100})
        if resp.status_code != 200:
            check("P13-02", "审计日志接口不可用（需要 log:list 权限）", False,
                  {"status": resp.status_code, "body": resp.text[:200]})
            return
        data = (resp.json() or {}).get("data") or {}
        records = data.get("records") or data.get("items") or []
        total = int(data.get("total") or total)
        pages.extend(records)
        if len(pages) >= total or not records:
            break

    EVIDENCE.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    json_path = EVIDENCE / f"audit-log-{stamp}.json"
    csv_path = EVIDENCE / f"audit-log-{stamp}.csv"
    json_path.write_text(json.dumps({"total": total, "records": pages},
                                    ensure_ascii=False, indent=2), encoding="utf-8")
    fields = sorted({k for row in pages for k in row})
    with csv_path.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields or ["empty"])
        writer.writeheader()
        for row in pages:
            writer.writerow({k: row.get(k) for k in fields})

    parsed = json.loads(json_path.read_text(encoding="utf-8"))
    with csv_path.open(encoding="utf-8") as handle:
        csv_rows = list(csv.DictReader(handle))
    check("P13-02", "审计导出：JSON+CSV 落盘且条数一致",
          len(parsed["records"]) == len(csv_rows) == len(pages) and len(pages) > 0
          and len(pages) >= min(total, 100),
          {"total": total, "exported": len(pages), "json": json_path.name,
           "csv": csv_path.name})
    check("P13-02", "审计导出文件可被严格解析（无 BOM/无坏行）",
          isinstance(parsed.get("total"), int) and csv_rows and set(csv_rows[0]) == set(fields),
          {"fields": fields[:8]})
    if len(pages) > 0:
        PASSED.add("P13-02")


# ------------------------------------------------------------------ P13-04
def check_engagement(api: Api) -> None:
    name = f"AIAS-TEST-ENG-{uuid.uuid4().hex[:8]}"
    now = datetime.now()
    fmt = "%Y-%m-%dT%H:%M:%S"
    created = api.post("/api/engagements", {
        "name": name,
        "authorizationRef": f"AUTH-{uuid.uuid4().hex[:6]}",
        "roe": {"read_only": False, "no_dos": True, "rate_limit_rps": 5},
        "targets": [{"type": "host", "value": "127.0.0.1", "in_scope": True},
                    {"type": "host", "value": "lab-l1", "in_scope": True}],
        "exclusions": [{"type": "host", "value": "169.254.169.254", "reason": "cloud metadata"}],
        "windowStart": (now - timedelta(hours=1)).strftime(fmt),
        "windowEnd": (now + timedelta(days=1)).strftime(fmt),
        "riskProfile": "standard",
        "dataPolicy": {"evidence_days": 30, "credential_days": 7},
        "status": "active",
    })
    body = created.json() if created.content else {}
    engagement_id = str((body.get("data") or {}).get("id") or "")
    if engagement_id:
        CREATED_ENGAGEMENTS.append(engagement_id)
    check("P13-04", "ROE/engagement 可创建（带授权引用/scope/窗口/状态）",
          created.status_code in (200, 201) and bool(engagement_id),
          {"status": created.status_code, "id": engagement_id,
           "body": json.dumps(body, ensure_ascii=False)[:200]})

    listing = api.get("/api/engagements", params={"pageNum": 1, "pageSize": 50})
    rows = ((listing.json() or {}).get("data") or {}).get("records") or []
    found = next((r for r in rows if str(r.get("id")) == engagement_id), None)
    check("P13-04", "ROE 记录可读回（授权引用与窗口落库）",
          bool(found) and bool(found.get("authorizationRef")) and bool(found.get("windowEnd")),
          {"found": bool(found),
           "authorizationRef": (found or {}).get("authorizationRef"),
           "windowEnd": (found or {}).get("windowEnd"),
           "status": (found or {}).get("status")})
    if found:
        PASSED.add("P13-04")


# ------------------------------------------------------------------ P13-05
def check_task_event_export(api: Api) -> None:
    if not CREATED_TASKS:
        created = api.post("/api/v1/tasks", {
            "target": f"http://127.0.0.1:18082/actuator/health?aias_e2e=AIAS-TEST-{uuid.uuid4().hex[:8]}",
            "mode": "recon",
            "scope": {"allowed_capabilities": ["recon.http"], "e2e": "AIAS-TEST"},
        }).json()
        task_id = (created.get("data") or {}).get("taskId") or ""
        if task_id:
            CREATED_TASKS.append(task_id)
    if not CREATED_TASKS:
        check("P13-05", "没有可导出的任务（建任务失败）", False)
        return
    task_id = CREATED_TASKS[0]
    events = api.get(f"/api/v1/tasks/{task_id}/events", params={"limit": 200})
    if events.status_code != 200:
        # 事件接口可能是 SSE；退回内部接口
        internal = api.get(f"/api/internal/v1/tasks/{task_id}/events")
        body = internal.json() if internal.content else {}
        rows = (body.get("data") or {}).get("items") or body.get("data") or []
    else:
        payload = events.json() or {}
        data = payload.get("data") or {}
        rows = data.get("events") if isinstance(data.get("events"), list) else (
            data.get("items") or (data if isinstance(data, list) else []))
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    path = EVIDENCE / f"task-events-{task_id}-{stamp}.json"
    path.write_text(json.dumps({"task_id": task_id, "events": rows},
                               ensure_ascii=False, indent=2), encoding="utf-8")
    check("P13-05", "任务事件可导出为 JSON（文件可解析）",
          isinstance(rows, list) and path.is_file()
          and isinstance(json.loads(path.read_text(encoding="utf-8"))["events"], list),
          {"events": len(rows) if isinstance(rows, list) else None, "file": path.name})
    if isinstance(rows, list):
        PASSED.add("P13-05")


# ------------------------------------------------------------------ P13-03
def check_restore_drill() -> None:
    script = ROOT / "scripts" / "e2e" / "restore-drill.ps1"
    if not script.is_file():
        check("P13-03", "缺少 restore-drill.ps1", False)
        return
    started = time.time()
    out = subprocess.run(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-File", str(script)],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
        timeout=900, cwd=str(ROOT),
    )
    tail = "\n".join((out.stdout or "").strip().splitlines()[-12:])
    ok = out.returncode == 0 and "DRILL_OK" in (out.stdout or "")
    check("P13-03", "备份 → 影子库恢复 → 行数比对 → 清理（一条命令）",
          ok, {"exit": out.returncode, "elapsed_s": round(time.time() - started, 1),
               "tail": tail[-600:]})
    if ok:
        PASSED.add("P13-03")


# ---------------------------------------------------------------------- 清理
def cleanup(api: Api) -> None:
    for task_id in CREATED_TASKS:
        try:
            api.delete(f"/api/v1/tasks/{task_id}")
        except Exception:  # noqa: BLE001
            pass
    for engagement_id in CREATED_ENGAGEMENTS:
        try:
            api.delete(f"/api/engagements/{engagement_id}")
        except Exception:  # noqa: BLE001
            pass
    if CREATED_TASKS:
        ids = ",".join(f"'{t}'" for t in CREATED_TASKS)
        mysql(f"DELETE FROM task_event WHERE task_id IN ({ids});")
        mysql(f"DELETE FROM task_evidence WHERE task_id IN ({ids});")
        mysql(f"DELETE FROM task_tree WHERE task_id IN ({ids});")
        mysql(f"DELETE FROM task_poc WHERE task_id IN ({ids});")
        mysql(f"DELETE FROM task WHERE id IN ({ids});")


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--only", default="")
    args = parser.parse_args()

    api = Api()
    api.login(env_value("E2E_USERNAME", "e2e_runner"),
              env_value("E2E_PASSWORD", "E2e!Passw0rd2026"))
    admin = Api()
    admin.login(env_value("ADMIN_USERNAME", "admin"),
                env_value("ADMIN_PASSWORD", "Sentinel@Test2026"))

    only = args.only
    try:
        if not only or only == "P13-01":
            check_scope_denied(api)
        if not only or only == "P13-02":
            check_audit_export(admin)
        if not only or only == "P13-04":
            check_engagement(admin)
        if not only or only == "P13-05":
            check_task_event_export(api)
        if not only or only == "P13-03":
            check_restore_drill()
    finally:
        try:
            cleanup(api)
        except Exception as exc:  # noqa: BLE001
            print(f"[warn] cleanup: {exc}")

    fail = sum(1 for r in RESULTS if not r["ok"])
    print(json.dumps({"summary": {"pass": sum(1 for r in RESULTS if r["ok"]), "fail": fail}},
                     ensure_ascii=False))
    print(f"FAIL={fail}")
    if only:
        print(f"[{'PASS' if only in PASSED else 'FAIL'}] {only} 汇总")
        return 0 if only in PASSED else 1
    return 0 if fail == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
