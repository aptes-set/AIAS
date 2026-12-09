#!/usr/bin/env python
"""N-25（前半）验收：pivot 通道放开 POST / PUT / PATCH，DELETE 仍拒，负向不回归。

背景：``pivot_exec`` 原来只支持 GET/HEAD，"登录 / 改密 / 越权写 / 表单注入"这类
必须带 body 的验证一概做不了。本次放开写方法（body 支持 raw/json/form 三种编码），
但 ``DELETE`` 等破坏性方法仍然默认拒绝；"没有 channel 就报 channel_id_required"
的负向用例必须原样保留。

用法（在 aias-ai 容器内跑，真 backend + 真 scope/ROE 判定）：

```
docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 aias-ai \
    python /app/scripts/e2e/verify_pivot.py
```

靶场：脚本自带一个最小回显入口（127.0.0.1:18206，POST/PUT/PATCH 原样回显 body）。
不用 labs/ 里的 lab-l2-edge 是因为它的 /proxy 只接受 GET（`@app.get`），
测不到"写方法 + body 转发"这条新能力。

退出码：0 = 全 PASS；1 = 有 FAIL。
"""
from __future__ import annotations

import json
import os
import sys
import threading
import time
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx

BACKEND = os.getenv("BACKEND_URL", "http://backend:8080").rstrip("/")
ECHO_PORT = int(os.getenv("PIVOT_ECHO_PORT", "18206"))
ECHO_HOST = os.getenv("PIVOT_ECHO_HOST", "127.0.0.1")
REDIS_HOST = os.getenv("REDIS_HOST", "redis")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
REDIS_PASSWORD = os.getenv("REDIS_PASSWORD", "local_redis_123")
MYSQL_HOST = os.getenv("MYSQL_HOST", "mysql")
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_ROOT_PASSWORD = os.getenv("MYSQL_ROOT_PASSWORD", "local_root_123")
MYSQL_DATABASE = os.getenv("MYSQL_DATABASE", "aias")
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "Sentinel@Test2026")

RESULTS: list[dict[str, Any]] = []
CREATED_TASKS: list[str] = []
CREATED_ENGAGEMENTS: list[int] = []


# ---------------------------------------------------------------- 报告


def check(item: str, name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}"
          + ("" if detail is None else f" -> {json.dumps(detail, ensure_ascii=False)[:400]}"))
    return ok


# ---------------------------------------------------------------- 回显靶场


class _Echo(BaseHTTPRequestHandler):
    protocol_version = "HTTP/1.1"

    def _handle(self) -> None:
        length = int(self.headers.get("Content-Length") or 0)
        body = self.rfile.read(length).decode("utf-8", "replace") if length else ""
        envelope = {
            "ok": True,
            "target": "pivot-echo-18206",
            "status": 200,
            "method": self.command,
            "content_type": self.headers.get("Content-Type") or "",
            "body": body,
            "path": self.path,
        }
        payload = json.dumps(envelope, ensure_ascii=False).encode("utf-8")
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(payload)))
        self.end_headers()
        self.wfile.write(payload)

    do_GET = _handle
    do_POST = _handle
    do_PUT = _handle
    do_PATCH = _handle
    do_DELETE = _handle

    def log_message(self, *args) -> None:
        return


def start_echo() -> ThreadingHTTPServer:
    srv = ThreadingHTTPServer((ECHO_HOST, ECHO_PORT), _Echo)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv


# ---------------------------------------------------------------- backend API


def redis_captcha(captcha_id: str) -> str:
    try:
        import redis  # noqa: PLC0415

        for db in range(0, 4):
            client = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, db=db,
                                 password=REDIS_PASSWORD or None,
                                 decode_responses=True, socket_timeout=3)
            try:
                value = client.get(f"captcha:{captcha_id}")
            except Exception:  # noqa: BLE001
                continue
            if value:
                return str(value)
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] redis 读验证码失败: {type(exc).__name__}: {exc}")
    return ""


class Api:
    def __init__(self) -> None:
        self.client = httpx.Client(base_url=BACKEND, timeout=30, trust_env=False)
        self.token = ""

    def login(self) -> bool:
        # /api/captcha 直接返回 CaptchaResult（不套 Result 信封）
        captcha = self.client.get("/api/captcha").json() or {}
        captcha_id = str(captcha.get("captchaId") or "")
        code = redis_captcha(captcha_id) if captcha_id else ""
        body = self.client.post("/api/auth/login", json={
            "username": ADMIN_USERNAME, "password": ADMIN_PASSWORD,
            "captchaId": captcha_id, "captchaCode": code,
        }).json()
        self.token = str(((body.get("data") or {}).get("accessToken")) or "")
        return bool(self.token)

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def create_engagement(self, targets: list[str]) -> int:
        from datetime import datetime, timedelta

        now = datetime.now()
        payload = {
            "name": f"N25 pivot POST {now.strftime('%H%M%S')}",
            "authorizationRef": f"E2E-N25-{uuid.uuid4().hex[:6]}",
            "status": "active",
            "roe": {"read_only": False, "no_dos": True, "rate_limit_rps": 10},
            "targets": [{"type": "host", "value": item, "in_scope": True} for item in targets],
            "windowStart": (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S"),
            "windowEnd": (now + timedelta(hours=4)).strftime("%Y-%m-%dT%H:%M:%S"),
            "riskProfile": "standard",
        }
        data = (self.client.post("/api/engagements", headers=self.headers(),
                                 json=payload).json() or {}).get("data") or {}
        engagement_id = int(data.get("id") or 0)
        if engagement_id:
            CREATED_ENGAGEMENTS.append(engagement_id)
        return engagement_id

    def create_task(self, target: str, scope: dict, engagement_id: int = 0) -> str:
        body: dict[str, Any] = {"target": target, "mode": "pentest", "scope": scope}
        if engagement_id:
            body["engagementId"] = engagement_id
        payload = self.client.post("/api/v1/tasks", headers=self.headers(), json=body).json() or {}
        task_id = str(((payload.get("data") or {}).get("taskId")) or "")
        if task_id:
            CREATED_TASKS.append(task_id)
        return task_id


# ---------------------------------------------------------------- 清理


def cleanup() -> None:
    """删掉本脚本建的任务/交战（主库 task=0 是闸门项，必须可回滚）。"""
    if not CREATED_TASKS and not CREATED_ENGAGEMENTS:
        return
    try:
        import pymysql  # noqa: PLC0415
    except ImportError:
        print("[cleanup] 没有 pymysql，跳过（请在宿主用 mysql 手工清理）")
        return
    try:
        conn = pymysql.connect(host=MYSQL_HOST, port=MYSQL_PORT, user="root",
                               password=MYSQL_ROOT_PASSWORD, database=MYSQL_DATABASE,
                               autocommit=True, connect_timeout=8)
    except Exception as exc:  # noqa: BLE001
        print(f"[cleanup] 连不上 mysql（{type(exc).__name__}: {exc}），请手工清理 "
              f"tasks={CREATED_TASKS} engagements={CREATED_ENGAGEMENTS}")
        return
    tables = ["auth_session", "task_evidence", "task_attempt", "task_tree", "task_finding",
              "task_poc", "task_claim", "task_experiment", "task_report", "task_context",
              "task_event", "task_transition", "task_scope"]
    try:
        with conn.cursor() as cur:
            for table in tables:
                for task_id in CREATED_TASKS:
                    cur.execute(f"DELETE FROM {table} WHERE task_id=%s", (task_id,))
            for task_id in CREATED_TASKS:
                cur.execute("DELETE FROM task WHERE id=%s", (task_id,))
            for engagement_id in CREATED_ENGAGEMENTS:
                cur.execute("DELETE FROM engagement WHERE id=%s", (engagement_id,))
            cur.execute("SELECT COUNT(*) FROM task")
            left = cur.fetchone()[0]
        print(f"[cleanup] tasks={len(CREATED_TASKS)} engagements={len(CREATED_ENGAGEMENTS)} "
              f"main_task_rows_left={left}")
    finally:
        conn.close()


# ---------------------------------------------------------------- 主流程


def main() -> int:
    os.environ.setdefault("BACKEND_URL", BACKEND)
    sys.path.insert(0, "/app")
    from app.agent.pivot_tools import PIVOT_HANDLERS  # noqa: PLC0415
    from app.runtime import pivot as pivot_mod  # noqa: PLC0415

    api = Api()
    if not api.login():
        check("PIVOT", "backend 登录失败（拿不到 token）", False)
        print("FAIL=1")
        return 1
    echo = start_echo()
    try:
        engagement_id = api.create_engagement([ECHO_HOST])
        scope = {"allow_hosts": [ECHO_HOST], "deny_hosts": [], "allow_ports": [ECHO_PORT]}
        task_id = api.create_task(f"http://{ECHO_HOST}:{ECHO_PORT}/", scope, engagement_id)
        if not task_id:
            check("PIVOT-01", "建任务失败（无法验证）", False,
                  {"engagement_id": engagement_id})
            print("FAIL=1")
            return 1

        pivot_mod.reset_channels()
        channel = pivot_mod.PivotChannel(
            channel_id="ch-n25-verify", task_id=task_id, session_id="s-n25",
            entry_url=f"http://{ECHO_HOST}:{ECHO_PORT}/proxy", param="url",
            target=f"http://{ECHO_HOST}:{ECHO_PORT}", label="n25-verify",
            headers={}, cookies={}, expires_at=time.time() + 600,
        )
        pivot_mod._CHANNELS[channel.channel_id] = channel

        import asyncio  # noqa: PLC0415

        def run(**kwargs):
            kwargs.setdefault("task_id", task_id)
            kwargs.setdefault("channel_id", channel.channel_id)
            return asyncio.run(pivot_mod.exec_channel(**kwargs))

        # ① POST：raw body 原样回显
        marker = f"n25-post-{uuid.uuid4().hex[:8]}"
        out = run(method="POST", path="/echo", body=f"marker={marker}&role=admin")
        check("PIVOT-01", "POST 到回显入口 → 200 且 body 原样回显",
              out.get("ok") is True and out.get("upstream_status") == 200
              and marker in str(out.get("body_preview") or ""),
              {"status": out.get("upstream_status"), "method": out.get("method"),
               "encoding": out.get("body_encoding"),
               "preview": str(out.get("body_preview") or "")[:160]})

        # ② PUT：json 编码
        out = run(method="PUT", path="/echo", json_body={"marker": marker, "role": "admin"})
        check("PIVOT-02", "PUT（json body）→ 200 且回显 json",
              out.get("ok") is True and out.get("upstream_status") == 200
              and marker in str(out.get("body_preview") or ""),
              {"status": out.get("upstream_status"),
               "encoding": out.get("body_encoding"),
               "preview": str(out.get("body_preview") or "")[:160]})

        # ③ DELETE 仍被拒（负向，原样保留）
        out = run(method="DELETE", path="/echo")
        check("PIVOT-03", "DELETE 仍被拒（destructive=true，未发出请求）",
              out.get("ok") is False
              and out.get("error") == "method_not_supported_by_channel"
              and out.get("destructive") is True,
              {"error": out.get("error"), "reason": str(out.get("reason") or "")[:160]})

        # ④ 无 channel → channel_id_required（不回归）
        out = asyncio.run(PIVOT_HANDLERS["pivot_exec"]({}, user_id=0, task_id=task_id))
        check("PIVOT-04", "无 channel 调 pivot_exec → 仍报 channel_id_required",
              out.get("ok") is False and out.get("error") == "channel_id_required",
              {"error": out.get("error"), "reason": str(out.get("reason") or "")[:160]})

        # ⑤ PATCH：form 编码（写方法全放开，§4.3 未单列但 N-25 要求）
        out = run(method="PATCH", path="/echo", form={"marker": marker, "op": "patch"})
        check("PIVOT-05", "PATCH（form body）→ 200 且编码为 form",
              out.get("ok") is True and out.get("body_encoding") == "form",
              {"encoding": out.get("body_encoding"),
               "preview": str(out.get("body_preview") or "")[:160]})

        pivot_mod.reset_channels()
    finally:
        echo.shutdown()
        echo.server_close()
        cleanup()

    failed = [row for row in RESULTS if not row["ok"]]
    print(f"PASS={len(RESULTS) - len(failed)} FAIL={len(failed)}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
