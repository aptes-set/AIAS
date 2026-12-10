"""独立复核：P5 报告是否"真的按数据生成"，以及 PoC 回放是否"真的发了请求"。

两个绿灯最容易造假的点：
1) 九段报告可能只是固定模板 + 全是 insufficient_data（章节齐 ≠ 有内容）；
2) replay 可能只返回上一份 response 的副本（看起来 matched，其实没发请求）。

做法：
- 报告：造 1 条 evidence + 1 个 verified PoC + 1 条 confirmed finding，再 regenerate，
  断言报告里出现这些**具体数据**（标题/请求行/证据 id），而不是只有 insufficient_data。
- 回放：把 PoC 指向 OOB 回调 URL，回放后去 OOB 服务查 callback —— 有回连 = 真发了请求（用 P6 做 oracle）。

用法（宿主机）：
    python scripts/e2e/audit_p5_content.py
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
BASE = os.getenv("AIAS_BASE", "http://127.0.0.1:18082")
LAB = os.getenv("LAB_URL", "http://lab-l1:18100").rstrip("/")
OOB = "http://ai-platform:8100"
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


def in_ai(code: str) -> str:
    out = subprocess.run(
        ["docker", "exec", "-w", "/app", "-e", "PYTHONPATH=/app", AIAS_AI_CONTAINER, "python", "-c", code],
        capture_output=True, encoding="utf-8", errors="replace", timeout=60,
    )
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
            capture_output=True, encoding="utf-8", errors="replace", timeout=30,
        ).stdout.strip()
        body = self.client.post("/api/auth/login", json={
            "username": username, "password": password,
            "captchaId": captcha_id, "captchaCode": code}).json()
        if body.get("code") != 200:
            raise RuntimeError(f"login failed: {body}")
        self.token = body["data"]["accessToken"]

    def h(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def internal(self, path: str, payload: dict) -> tuple[int, Any]:
        headers = {"X-Internal-Token": env_value("INTERNAL_API_TOKEN")}
        resp = self.client.post(path, headers=headers, json=payload)
        try:
            return resp.status_code, resp.json()
        except Exception:  # noqa: BLE001
            return resp.status_code, resp.text

    def data(self, payload: Any) -> Any:
        """兼容两种调用：直接给 JSON dict，或给 (status, body) 元组。"""
        if isinstance(payload, tuple):
            payload = payload[1]
        return payload.get("data") if isinstance(payload, dict) else None


def cleanup(task_ids: list[str]) -> None:
    if not task_ids:
        return
    ids = ",".join(f"'{t}'" for t in task_ids)
    for table in LAYERS:
        mysql(f"DELETE FROM {table} WHERE {'id' if table == 'task' else 'task_id'} IN ({ids});")
    print(f"[cleanup] {len(task_ids)} task(s) remaining="
          f"{mysql(f'SELECT COUNT(*) FROM task WHERE id IN ({ids});')}")


def main() -> int:
    api = Api()
    api.login(env_value("ADMIN_USERNAME", "admin"), env_value("ADMIN_PASSWORD", ""))
    tasks: list[str] = []
    try:
        # ---------------- 1) 报告是否按数据生成
        resp = api.client.post("/api/v1/tasks", headers=api.h(), json={
            "target": f"{LAB}/healthz", "mode": "recon",
            "scope": {"allow_hosts": ["lab-l1", "lab-l1:18100"], "e2e": "AUDIT-P5"}})
        task_id = resp.json()["data"]["taskId"]
        tasks.append(task_id)

        ev_status, ev_body = api.internal(
            f"/api/internal/v1/tasks/{task_id}/tree/evidence",
            {"type": "http_exchange", "source": f"{LAB}/healthz",
             "summary": "AUDIT-EVIDENCE-健康检查未鉴权", "payload": {"status": 200}})
        evidence_id = str(((ev_body or {}).get("data") or {}).get("id") or "")

        poc = api.data(api.client.post(f"/api/v1/tasks/{task_id}/pocs", headers=api.h(), json={
            "name": "AUDIT-POC-未鉴权读取 healthz",
            "request_raw": json.dumps({"method": "GET", "url": f"{LAB}/healthz", "headers": {}}),
            "response_raw": '{"status":"ok"}',
            "reproduce_steps": "curl -s http://lab-l1:18100/healthz",
            "expected_result": "200", "confidence": "high", "verified": True,
            "evidence_ids": [evidence_id],
        }).json()) or {}
        poc_id = str(poc.get("id") or "")

        api.internal(f"/api/internal/v1/tasks/{task_id}/tree/finding", {
            "title": "AUDIT-FINDING-健康检查接口未鉴权", "severity": "medium",
            "status": "confirmed", "evidence_ids": [evidence_id], "poc_id": poc_id})

        report = api.data(api.client.post(f"/api/v1/tasks/{task_id}/report",
                                          headers=api.h(),
                                          json={"reason": "audit", "regenerate": True}).json()) or {}
        markdown = report.get("markdown") or report.get("content") or ""
        check("报告包含真实 finding 标题", "AUDIT-FINDING-健康检查接口未鉴权" in markdown,
              {"chars": len(markdown)})
        check("报告包含真实 PoC 名称与请求行",
              "AUDIT-POC-未鉴权读取 healthz" in markdown and f"{LAB}/healthz" in markdown, None)
        check("报告包含真实 evidence id", evidence_id in markdown, evidence_id)
        check("第五段不是整段 insufficient_data",
              "## 五、发现详情" in markdown
              and "insufficient_data" not in markdown.split("## 五、发现详情")[1].split("## 六")[0],
              None)

        # ---------------- 2) replay 是否真的发请求（OOB 做 oracle）
        # 注意：OOB token 必须挂在**回放所在的 task** 上，否则查询会被跨任务 403 挡住（那是特性，不是 bug）
        api.client.post(f"/api/v1/tasks/{task_id}/stop", headers=api.h(), json={"reason": "audit"})
        resp2 = api.client.post("/api/v1/tasks", headers=api.h(), json={
            "target": f"{LAB}/healthz", "mode": "recon",
            "scope": {"allow_hosts": ["lab-l1", "lab-l1:18100", "ai-platform", "ai-platform:8100"],
                      "e2e": "AUDIT-REPLAY"}})
        task2 = resp2.json()["data"]["taskId"]
        tasks.append(task2)

        token_resp = in_ai(
            "import json,os,urllib.request;t=os.environ.get('INTERNAL_API_TOKEN','');"
            f"body=json.dumps({{'task_id':'{task2}','kind':'http','ttl':300}}).encode();"
            "r=urllib.request.Request('http://127.0.0.1:8100/api/internal/v1/oob/tokens',data=body,"
            "headers={'X-Internal-Token':t,'Content-Type':'application/json'});"
            "print(urllib.request.urlopen(r,timeout=10).read().decode())")
        oob_token = str((json.loads(token_resp or "{}") or {}).get("token") or "")
        check("OOB token 分配（回放 oracle）", bool(oob_token), {"token_len": len(oob_token)})

        before = in_ai(
            "import os,urllib.request;t=os.environ.get('INTERNAL_API_TOKEN','');"
            f"r=urllib.request.Request('http://127.0.0.1:8100/api/internal/v1/oob/callbacks?task_id={task2}&token={oob_token}',headers={{'X-Internal-Token':t}});"
            "print(urllib.request.urlopen(r,timeout=10).read().decode())")
        before_count = len((json.loads(before or "{}") or {}).get("callbacks") or [])

        replay_poc = api.data(api.client.post(f"/api/v1/tasks/{task2}/pocs", headers=api.h(), json={
            "name": "AUDIT-REPLAY-真实回连",
            "request_raw": json.dumps({"method": "GET",
                                       "url": f"{OOB}/oob/http/{oob_token}/audit-replay",
                                       "headers": {}}),
            "expected_result": "200", "confidence": "high",
        }).json()) or {}
        replay = api.data(api.client.post(
            f"/api/v1/tasks/{task2}/pocs/{replay_poc.get('id')}/replay", headers=api.h()).json()) or {}
        after = in_ai(
            "import os,urllib.request;t=os.environ.get('INTERNAL_API_TOKEN','');"
            f"r=urllib.request.Request('http://127.0.0.1:8100/api/internal/v1/oob/callbacks?task_id={task2}&token={oob_token}',headers={{'X-Internal-Token':t}});"
            "print(urllib.request.urlopen(r,timeout=10).read().decode())")
        after_count = len((json.loads(after or "{}") or {}).get("callbacks") or [])

        check("replay 返回 200 且 matched", replay.get("status") == 200 and replay.get("matchedExpected") is True,
              {k: replay.get(k) for k in ("status", "matchedExpected", "url")})
        check("replay 真的发到目标（OOB 回连 +1）", after_count > before_count,
              {"before": before_count, "after": after_count})
    finally:
        cleanup(tasks)

    summary = {"audit": "p5-content-and-replay", "results": RESULTS,
               "pass": sum(1 for r in RESULTS if r["ok"]),
               "fail": sum(1 for r in RESULTS if not r["ok"]),
               "generated_at": datetime.now(timezone.utc).isoformat()}
    out = ROOT / "docs" / "evidence" / "acceptance" / "audit-p5-content.json"
    out.write_text(json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8")
    print(f"evidence: {out}")
    print(f"summary: PASS={summary['pass']} FAIL={summary['fail']}")
    return 0 if summary["fail"] == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
