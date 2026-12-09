#!/usr/bin/env python
"""N-21 验收：MCP 三层（内置清单 / 授权绑定 engagement / 沙箱审计）。

跑在 aias-ai 容器里，走**产品路径**（``app.agent.platform_tools.mcp_call``），
server 用既有的 ``scripts/e2e/mcp_fixture_server.py``（不另造夹具）：

```
docker exec -w /app -e PYTHONPATH=/app aias-ai python /app/scripts/e2e/verify_mcp.py
```

五条断言（对应 PHASE-4 §4.2）：

1. 默认未启用 → 不可用，但错误信息里给出"如何启用"的命令原文；
2. 启用 filesystem → 只读工具能调、写类工具被拒；
3. 无 engagement 调 postgres（非只读 server）→ 拒，且写 mcp_denied 事件；
4. 每次调用都有 task_event(mcp_call)，含 args_hash；
5. server 不在清单里 → 拒绝连接（fail-closed 不变）。

夹具替换说明：清单里 command 是各家规范实现（npx / uvx），验收机器上没有这些包，
所以按"操作者换成本地实现"的正常做法，把 command 换成 fixture server，并把
fixture 的工具名（echo/add）挂进只读集。清单本身的规范实现不动。
"""
from __future__ import annotations

import asyncio
import json
import os
import subprocess
import sys
import time
import uuid
from typing import Any

import httpx

BACKEND = os.getenv("BACKEND_URL", "http://backend:8080").rstrip("/")
CATALOG = os.getenv("MCP_BUILTIN_CONFIG", "/app/config/mcp_builtin.json")
FIXTURE = "/app/scripts/e2e/mcp_fixture_server.py"
STATE_FILE = "/tmp/n21_mcp_state.json"
CONFIG_FILE = "/tmp/n21_mcp_servers.json"
MYSQL_HOST = os.getenv("MYSQL_HOST", "mysql")
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_ROOT_PASSWORD = os.getenv("MYSQL_ROOT_PASSWORD", "local_root_123")
MYSQL_DATABASE = os.getenv("MYSQL_DATABASE", "aias")
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "Sentinel@Test2026")
REDIS_HOST = os.getenv("REDIS_HOST", "redis")
REDIS_PORT = int(os.getenv("REDIS_PORT", "6379"))
REDIS_PASSWORD = os.getenv("REDIS_PASSWORD", "local_redis_123")

RESULTS: list[dict[str, Any]] = []
CREATED_TASKS: list[str] = []
CREATED_ENGAGEMENTS: list[int] = []


def check(item: str, name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}"
          + ("" if detail is None else f" -> {json.dumps(detail, ensure_ascii=False)[:500]}"))
    return ok


# ---------------------------------------------------------------- 夹具配置


def build_fixture_config() -> dict[str, Any]:
    """按清单生成 MCP_CONFIG：只把 command 换成 fixture，工具名映射到 echo/add。"""
    data = json.loads(open(CATALOG, encoding="utf-8").read())
    rows = []
    for row in data.get("servers") or []:
        config_row = {
            "name": row["name"],
            "command": [sys.executable, FIXTURE],
            "timeout": 20,
            "env": {"AIAS_MCP_SERVER": row["name"]},
        }
        if row["name"] == "filesystem":
            # fixture 暴露 echo/add（只读）与 edit_file（写类，不含危险关键词，
            # 这样能落到"engagement 闸门"而不是更早的策略层危险名拦截）
            config_row["allow"] = ["echo", "add", "edit_file"]
        else:
            config_row["allow"] = ["echo", "add", "query"]
        rows.append(config_row)
    return {"servers": rows}


def patch_catalog_for_fixture(path: str) -> str:
    """把清单副本里的工具面映射到 fixture（只改副本，仓库清单不动）。"""
    data = json.loads(open(CATALOG, encoding="utf-8").read())
    for row in data.get("servers") or []:
        row["allow"] = list(row.get("allow") or []) + ["echo", "add"]
        if row["name"] == "filesystem":
            row["read_only_tools"] = list(row.get("read_only_tools") or []) + ["echo", "add"]
    with open(path, "w", encoding="utf-8") as handle:
        json.dump(data, handle, ensure_ascii=False, indent=2)
    return path


# ---------------------------------------------------------------- backend / db


def redis_captcha(captcha_id: str) -> str:
    try:
        import redis  # noqa: PLC0415

        for db in range(0, 4):
            client = redis.Redis(host=REDIS_HOST, port=REDIS_PORT, db=db,
                                 password=REDIS_PASSWORD or None, decode_responses=True,
                                 socket_timeout=3)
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
        captcha = self.client.get("/api/captcha").json() or {}
        captcha_id = str(captcha.get("captchaId") or "")
        body = self.client.post("/api/auth/login", json={
            "username": ADMIN_USERNAME, "password": ADMIN_PASSWORD,
            "captchaId": captcha_id,
            "captchaCode": redis_captcha(captcha_id) if captcha_id else "",
        }).json()
        self.token = str(((body.get("data") or {}).get("accessToken")) or "")
        return bool(self.token)

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def create_engagement(self) -> int:
        from datetime import datetime, timedelta

        now = datetime.now()
        payload = {
            "name": f"N21 mcp {now.strftime('%H%M%S')}",
            "authorizationRef": f"E2E-N21-{uuid.uuid4().hex[:6]}",
            "status": "active",
            "roe": {"read_only": False, "no_dos": True, "rate_limit_rps": 10},
            "targets": [{"type": "host", "value": item, "in_scope": True}
                        for item in ("127.0.0.1", "db")],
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

    def create_task(self, target: str, engagement_id: int = 0) -> str:
        body: dict[str, Any] = {
            "target": target, "mode": "pentest",
            "scope": {"allow_hosts": ["127.0.0.1", "db"], "allow_ports": [80, 5432]},
        }
        if engagement_id:
            body["engagementId"] = engagement_id
        payload = self.client.post("/api/v1/tasks", headers=self.headers(),
                                   json=body).json() or {}
        task_id = str(((payload.get("data") or {}).get("taskId")) or "")
        if task_id:
            CREATED_TASKS.append(task_id)
        return task_id


def db_rows(sql: str, params: tuple = ()) -> list[tuple]:
    try:
        import pymysql  # noqa: PLC0415
    except ImportError:
        return []
    try:
        conn = pymysql.connect(host=MYSQL_HOST, port=MYSQL_PORT, user="root",
                               password=MYSQL_ROOT_PASSWORD, database=MYSQL_DATABASE,
                               autocommit=True, connect_timeout=8)
    except Exception as exc:  # noqa: BLE001
        print(f"[warn] mysql 不可用: {type(exc).__name__}: {exc}")
        return []
    try:
        with conn.cursor() as cur:
            cur.execute(sql, params)
            return list(cur.fetchall())
    finally:
        conn.close()


def wait_for_events(task_id: str, event_type: str, timeout: float = 15.0) -> list[dict]:
    """审计是异步写的：轮询到出现（或超时）。"""
    deadline = time.time() + timeout
    while time.time() < deadline:
        rows = db_rows("SELECT type, payload FROM task_event WHERE task_id=%s AND type=%s "
                       "ORDER BY seq", (task_id, event_type))
        if rows:
            out = []
            for _type, payload in rows:
                try:
                    out.append(json.loads(payload))
                except (TypeError, ValueError):
                    out.append({"raw": str(payload)})
            return out
        time.sleep(0.5)
    return []


def cleanup() -> None:
    if not CREATED_TASKS and not CREATED_ENGAGEMENTS:
        return
    tables = ["auth_session", "task_evidence", "task_attempt", "task_tree", "task_finding",
              "task_poc", "task_claim", "task_experiment", "task_report", "task_context",
              "task_event", "task_transition", "task_scope"]
    for task_id in CREATED_TASKS:
        for table in tables:
            db_rows(f"DELETE FROM {table} WHERE task_id=%s", (task_id,))
        db_rows("DELETE FROM task WHERE id=%s", (task_id,))
    for engagement_id in CREATED_ENGAGEMENTS:
        db_rows("DELETE FROM engagement WHERE id=%s", (engagement_id,))
    left = db_rows("SELECT COUNT(*) FROM task")
    print(f"[cleanup] tasks={len(CREATED_TASKS)} engagements={len(CREATED_ENGAGEMENTS)} "
          f"main_task_rows_left={left[0][0] if left else 'unknown'}")


# ---------------------------------------------------------------- 主流程


def main() -> int:
    sys.path.insert(0, "/app")
    os.environ["MCP_USER_STATE"] = STATE_FILE
    os.environ["MCP_BUILTIN_CONFIG"] = patch_catalog_for_fixture("/tmp/n21_catalog.json")
    if os.path.exists(STATE_FILE):
        os.unlink(STATE_FILE)

    from app.agent import platform_tools  # noqa: PLC0415
    from app.kernel.context import task_context  # noqa: PLC0415
    from app.mcp import audit, state  # noqa: PLC0415

    with open(CONFIG_FILE, "w", encoding="utf-8") as handle:
        json.dump(build_fixture_config(), handle, ensure_ascii=False, indent=2)

    api = Api()
    if not api.login():
        check("MCP", "backend 登录失败（拿不到 token）", False)
        print("FAIL=1")
        return 1
    engagement_id = api.create_engagement()
    # 两个任务：A 不绑 engagement（验"无授权只给只读"），B 绑（验"授权后放行"）
    task_plain = api.create_task("http://127.0.0.1:80/")
    task_bound = api.create_task("http://db:5432/", engagement_id)
    if not task_plain or not task_bound:
        check("MCP", "建任务失败（无法验证审计事件）", False,
              {"engagement_id": engagement_id})
        print("FAIL=1")
        return 1

    def call(server: str, tool: str, arguments: dict | None = None,
             task_id: str = "") -> dict:
        return asyncio.run(platform_tools.mcp_call(
            {"server": server, "tool": tool, "arguments": arguments or {},
             "config_path": CONFIG_FILE}, user_id=0, task_id=task_id or task_plain))

    try:
        # ① 默认未启用 → 拒绝，但必须告诉人怎么启用
        disabled = call("filesystem", "echo", {"text": "hi"})
        blob = json.dumps(disabled, ensure_ascii=False)
        check("MCP-01", "默认未启用：mcp_call 拒绝且给出启用命令原文",
              disabled.get("ok") is False
              and "python -m app.mcp.enable filesystem" in blob
              and "mcp_disabled" in blob,
              {"error": disabled.get("error"),
               "reason": str(disabled.get("reason") or "")[:220]})

        # ② 用 CLI 一键启用，然后只读能读、写类被拒
        env = dict(os.environ)
        env["PYTHONPATH"] = "/app"
        cli = subprocess.run([sys.executable, "-m", "app.mcp.enable", "filesystem"],
                             capture_output=True, text=True, env=env, timeout=60)
        enabled_ok = cli.returncode == 0 and state.is_enabled("filesystem")
        read_out = call("filesystem", "echo", {"text": "n21-read"})
        write_out = call("filesystem", "edit_file", {"path": "/work/x"})
        check("MCP-02", "启用 filesystem：只读工具可调，写类工具被拒",
              enabled_ok and read_out.get("ok") is True
              and write_out.get("ok") is False
              and "engagement" in json.dumps(write_out, ensure_ascii=False),
              {"cli_rc": cli.returncode, "cli_out": (cli.stdout or "").strip()[:80],
               "read_ok": read_out.get("ok"),
               "write_error": write_out.get("error"),
               "write_reason": str(write_out.get("reason") or "")[:180]})

        # ③ 无 engagement 调非只读 server（postgres）→ 拒 + mcp_denied 事件
        subprocess.run([sys.executable, "-m", "app.mcp.enable", "postgres"],
                       capture_output=True, text=True, env=env, timeout=60)
        with task_context(task_plain, None):
            denied = call("postgres", "query", {"sql": "select 1"})
            audit.drain(timeout=8)
        denied_events = wait_for_events(task_plain, "mcp_denied")
        check("MCP-03", "无 engagement 调 postgres：拒绝 + 写 mcp_denied 事件",
              denied.get("ok") is False
              and "engagement" in json.dumps(denied, ensure_ascii=False)
              and any(item.get("code") == "engagement_required" for item in denied_events),
              {"error": denied.get("error"),
               "denied_events": [item for item in denied_events][:2]})

        # ④ 有 engagement + 在 scope 内 → 放行，并且每次都写 mcp_call（含 args_hash）
        with task_context(task_bound, engagement_id or 0):
            ok_out = call("postgres", "echo", {"text": "n21-write"}, task_id=task_bound)
            audit.drain(timeout=8)
        call_events = wait_for_events(task_bound, "mcp_call")
        hashed = [item for item in call_events if item.get("args_hash")]
        check("MCP-04", "每次调用写 task_event(mcp_call)，含 args_hash + latency_ms",
              bool(hashed) and all("latency_ms" in item for item in hashed),
              {"gate_result": ok_out.get("ok"),
               "gate_error": ok_out.get("error"),
               "events": hashed[:2]})
        check("MCP-04b", "绑定 engagement + 目标在 scope 内：非只读 server 放行",
              ok_out.get("ok") is True,
              {"ok": ok_out.get("ok"), "error": ok_out.get("error"),
               "reason": str(ok_out.get("reason") or "")[:180]})

        # ⑤ 清单外的 server 一律拒（fail-closed 不变）
        unknown = call("kubernetes", "echo", {})
        check("MCP-05", "清单外 server：拒绝连接（fail-closed 不变）",
              unknown.get("ok") is False
              and "kubernetes" in json.dumps(unknown, ensure_ascii=False),
              {"error": unknown.get("error"),
               "reason": str(unknown.get("reason") or "")[:200]})

        # ⑥ 既有的工具白名单也没被放宽（危险工具仍在策略层被拒）
        danger = call("filesystem", "shell_exec", {"cmd": "id"})
        check("MCP-06", "危险工具名不会因为本次改动被放行",
              danger.get("ok") is False,
              {"error": danger.get("error")})
    finally:
        cleanup()

    failed = [row for row in RESULTS if not row["ok"]]
    print(f"PASS={len(RESULTS) - len(failed)} FAIL={len(failed)}")
    return 0 if not failed else 1


if __name__ == "__main__":
    raise SystemExit(main())
