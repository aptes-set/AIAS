#!/usr/bin/env python
"""N-25（后半）验收：单次协议请求（gopher / redis / mysql），不建持久隧道。

宿主负责起/收真实的 redis 容器并核对 key，容器内跑协议层与 scope/事件：

```
python scripts/e2e/verify_proto.py                 # 宿主：起 redis + 调 inner + redis-cli 核对
docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 aias-ai \
    python /app/scripts/e2e/verify_proto.py --inner
```

四条断言（PHASE-4 §4.4）：

1. gopher 打真 redis 写 key，用 redis-cli 验证 key 存在（真协议、真数据）；
2. 真 MySQL（aias-mysql）读已知表/版本（`LOAD_FILE` 在 secure_file_priv=NULL 下
   返回 NULL，属预期，另记一条）；
3. **第二次请求必须失败**（不建持久连接）—— 这是正确行为，不是缺陷；
4. 目标无服务 → 明确 timeout/refused，不挂住。

端口：redis 用 18207（避开 18181/18182/18191/18192/18201/18202/18203/18206）。

退出码：0 = 全 PASS；1 = 有 FAIL。
"""
from __future__ import annotations

import argparse
import json
import os
import re
import socket
import subprocess
import sys
import time
import uuid
from typing import Any

import httpx
# 2026-12-10 (L6 ⑨)：容器名不再写死，支持 AIAS_*_CONTAINER 覆盖（默认值 = 主栈容器名）。
# 这样同一套验收脚本能在 B1（aias-ai-2 / aias-db-2 / ...）上跑，而不必改脚本。
AIAS_AI_CONTAINER = os.environ.get("AIAS_AI_CONTAINER", "aias-ai")
AIAS_MYSQL_CONTAINER = os.environ.get("AIAS_MYSQL_CONTAINER", "aias-mysql")
AIAS_ENGINE_TOOLS_CONTAINER = os.environ.get("AIAS_ENGINE_TOOLS_CONTAINER", "aias-engine-tools")
AIAS_REDIS_CONTAINER = os.environ.get("AIAS_REDIS_CONTAINER", "aias-redis")
AIAS_BACKEND_CONTAINER = os.environ.get("AIAS_BACKEND_CONTAINER", "aias-backend")

BACKEND = os.getenv("BACKEND_URL", "http://backend:8080").rstrip("/")
AI_CONTAINER = os.getenv("AI_CONTAINER", AIAS_AI_CONTAINER)
REDIS_CONTAINER = os.getenv("PROTO_REDIS_CONTAINER", "proto-redis")
REDIS_PORT = int(os.getenv("PROTO_REDIS_PORT", "18207"))
REDIS_HOST_IN_AI = os.getenv("PROTO_REDIS_HOST", "host.docker.internal")
MYSQL_HOST = os.getenv("MYSQL_HOST", "mysql")
MYSQL_PORT = int(os.getenv("MYSQL_PORT", "3306"))
MYSQL_ROOT_PASSWORD = os.getenv("MYSQL_ROOT_PASSWORD", "local_root_123")
MYSQL_DATABASE = os.getenv("MYSQL_DATABASE", "aias")
REDIS_PASSWORD = os.getenv("REDIS_PASSWORD", "local_redis_123")
REDIS_HOST = os.getenv("REDIS_HOST", "redis")
ADMIN_USERNAME = os.getenv("ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("ADMIN_PASSWORD", "Sentinel@Test2026")
CLOSED_PORT = int(os.getenv("PROTO_CLOSED_PORT", "18299"))

RESULTS: list[dict[str, Any]] = []
CREATED_TASKS: list[str] = []
CREATED_ENGAGEMENTS: list[int] = []


def check(item: str, name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}"
          + ("" if detail is None else f" -> {json.dumps(detail, ensure_ascii=False)[:500]}"))
    return ok


# ---------------------------------------------------------------- 宿主：redis


def docker(args: list[str], timeout: int = 300) -> subprocess.CompletedProcess:
    # 统一 UTF-8 解码：Windows 默认 GBK 会把中文输出/协议字节解成 UnicodeDecodeError
    return subprocess.run(["docker", *args], capture_output=True, text=True,
                          encoding="utf-8", errors="replace", timeout=timeout)


def ensure_redis() -> dict[str, Any]:
    """起 redis:7-alpine 当"内网 redis"（幂等；脚本结束会删掉）。"""
    inspect = docker(["inspect", "-f", "{{.State.Running}}", REDIS_CONTAINER])
    if inspect.returncode == 0 and "true" in inspect.stdout.lower():
        return {"started": False, "reused": True}
    docker(["rm", "-f", REDIS_CONTAINER])
    run = docker(["run", "-d", "--rm", "--name", REDIS_CONTAINER,
                  "-p", f"127.0.0.1:{REDIS_PORT}:6379", "redis:7-alpine"])
    if run.returncode != 0:
        return {"started": False, "error": (run.stderr or "")[-400:]}
    for _ in range(30):
        probe = docker(["exec", REDIS_CONTAINER, "redis-cli", "PING"])
        if probe.returncode == 0 and "PONG" in (probe.stdout or ""):
            return {"started": True, "container": REDIS_CONTAINER, "port": REDIS_PORT}
        time.sleep(0.5)
    return {"started": False, "error": "redis 起来了但 PING 不通"}


def redis_get(key: str) -> dict[str, Any]:
    proc = docker(["exec", REDIS_CONTAINER, "redis-cli", "GET", key])
    return {"rc": proc.returncode, "value": (proc.stdout or "").strip(),
            "stderr": (proc.stderr or "").strip()[:200]}


def stop_redis() -> None:
    docker(["rm", "-f", REDIS_CONTAINER])


# ---------------------------------------------------------------- backend / db


def redis_captcha(captcha_id: str) -> str:
    try:
        import redis  # noqa: PLC0415

        for db in range(0, 4):
            client = redis.Redis(host=REDIS_HOST, port=6379, db=db,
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
        # 首次登录（新卷）→ must_change_password：共享 bootstrap 自动改密再登录
        from _lab_auth import login_with_bootstrap  # noqa: PLC0415

        token, _password = login_with_bootstrap(self.client)
        self.token = token
        return bool(self.token)

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def create_engagement(self, targets: list[str]) -> int:
        from datetime import datetime, timedelta

        now = datetime.now()
        payload = {
            "name": f"N25 proto {now.strftime('%H%M%S')}",
            "authorizationRef": f"E2E-N25P-{uuid.uuid4().hex[:6]}",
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


# ---------------------------------------------------------------- 容器内：协议层


def resp_commands(*commands: list[str]) -> bytes:
    out = []
    for command in commands:
        out.append(f"*{len(command)}\r\n".encode())
        for part in command:
            raw = part.encode()
            out.append(b"$" + str(len(raw)).encode() + b"\r\n" + raw + b"\r\n")
    return b"".join(out)


def inner() -> int:
    sys.path.insert(0, "/app")
    from app.runtime import pivot as pivot_mod  # noqa: PLC0415
    from app.runtime import proto_once  # noqa: PLC0415

    api = Api()
    if not api.login():
        check("PROTO", "backend 登录失败（拿不到 token）", False)
        print("FAIL=1")
        return 1
    hosts = [REDIS_HOST_IN_AI, MYSQL_HOST]
    engagement_id = api.create_engagement(hosts)
    scope = {"allow_hosts": hosts, "deny_hosts": [],
             "allow_ports": [REDIS_PORT, MYSQL_PORT, CLOSED_PORT]}
    task_id = api.create_task(f"http://{MYSQL_HOST}:{MYSQL_PORT}/", scope, engagement_id)
    if not task_id:
        check("PROTO", "建任务失败（scope 校验需要任务）", False)
        print("FAIL=1")
        return 1
    import asyncio  # noqa: PLC0415

    def run(**kwargs):
        kwargs.setdefault("task_id", task_id)
        kwargs.setdefault("mode", "proto")
        return asyncio.run(pivot_mod.exec_channel(**kwargs))

    key = f"n25:{uuid.uuid4().hex[:8]}"
    try:
        # ① gopher：手写 RESP 打真 redis（SSRF→Redis 写 key 的原型）
        payload = resp_commands(["SET", key, "gopher-ok"])
        out = run(proto="gopher", proto_target=f"{REDIS_HOST_IN_AI}:{REDIS_PORT}",
                  payload=payload, proto_timeout=8)
        print(f"PROTO_KEY={key}")
        check("PROTO-01", "gopher 单次请求写 redis key（真协议）",
              out.get("ok") is True and int(out.get("bytes_sent") or 0) == len(payload),
              {"ok": out.get("ok"), "sent": out.get("bytes_sent"),
               "recv": out.get("bytes_recv"),
               "preview": str(out.get("response_preview") or "")[:80],
               "error": out.get("error")})

        # ② mysql：真库读已知表（LOAD_FILE 在 secure_file_priv=NULL 下为 NULL，属预期）
        out = run(proto="mysql", proto_target=f"{MYSQL_HOST}:{MYSQL_PORT}",
                  db_user="root", db_passwd=MYSQL_ROOT_PASSWORD,
                  db_path="sql:SELECT COUNT(*) FROM mysql.user", proto_timeout=10)
        check("PROTO-02", "mysql_read_file 单次连接读到已知表内容",
              out.get("ok") is True and str(out.get("content_preview") or "").strip() not in ("", "None"),
              {"ok": out.get("ok"), "mode": out.get("mode"),
               "content": str(out.get("content_preview") or "")[:120],
               "error": out.get("error")})

        if out.get("ok"):
            # LOAD_FILE 在 MySQL 8 默认 secure_file_priv=NULL 下返回 NULL：属预期，记录即可
            load_out = proto_once.mysql_read_file(MYSQL_HOST, MYSQL_PORT, "root",
                                                  MYSQL_ROOT_PASSWORD, "/etc/passwd", timeout=10)
            print(f"[info] LOAD_FILE('/etc/passwd') → ok={load_out.get('ok')} "
                  f"null={load_out.get('null_result')} "
                  f"preview={str(load_out.get('content_preview') or '')[:60]!r}")

        # ③ 第二次请求必须失败（不建持久连接）
        conn = proto_once.OnceConnection(REDIS_HOST_IN_AI, REDIS_PORT, timeout=8)
        conn.open()
        second_error = ""
        second_code = ""
        try:
            conn.send_once(b"*1\r\n$4\r\nPING\r\n", read=False)
            try:
                conn.send_once(b"*1\r\n$4\r\nPING\r\n", read=False)
            except proto_once.ProtoClosed as exc:
                second_error = str(exc)
                second_code = exc.code
        finally:
            conn.close()
        check("PROTO-03", "第二次请求必须失败（单次连接，不建持久隧道）",
              second_code == "session_closed" and "第二次请求必须失败" in second_error,
              {"code": second_code, "second_error": second_error[:160]})

        # ④ 目标无服务 → 明确 timeout/refused，不挂住
        started = time.time()
        out = run(proto="gopher", proto_target=f"{REDIS_HOST_IN_AI}:{CLOSED_PORT}",
                  payload=b"PING\r\n", proto_timeout=3)
        elapsed = round(time.time() - started, 2)
        check("PROTO-04", "目标无服务：明确 refused/timeout，且不挂住",
              out.get("ok") is False and out.get("error") in ("proto_error", "timeout")
              and elapsed < 15,
              {"error": out.get("error"), "reason": str(out.get("reason") or "")[:160],
               "elapsed_s": elapsed})

        # ⑤ 附加：redis_once（RESP 客户端）SET + GET 一次会话
        key2 = f"n25:resp:{uuid.uuid4().hex[:6]}"
        out = run(proto="redis", proto_target=f"{REDIS_HOST_IN_AI}:{REDIS_PORT}",
                  commands=[["SET", key2, "resp-ok"], ["GET", key2]], proto_timeout=8)
        print(f"PROTO_KEY2={key2}")
        check("PROTO-05", "redis_once 用 RESP 发一次、读回一个回复",
              out.get("ok") is True and out.get("reply") == "resp-ok",
              {"ok": out.get("ok"), "reply": out.get("reply"),
               "sent": out.get("bytes_sent"), "recv": out.get("bytes_recv")})

        # ⑥ 事件：每次调用一条 proto_once（含 bytes_sent/bytes_recv）
        rows = db_rows("SELECT payload FROM task_event WHERE task_id=%s AND type=%s",
                       (task_id, "proto_once"))
        events = []
        for (payload,) in rows:
            try:
                events.append(json.loads(payload))
            except (TypeError, ValueError):
                events.append({})
        check("PROTO-06", "每次 proto 调用写 task_event(proto_once)，含 bytes_sent/bytes_recv",
              len(events) >= 3
              and all({"proto", "target", "bytes_sent", "bytes_recv"} <= set(item)
                      for item in events),
              {"count": len(events), "sample": events[:2]})
    finally:
        cleanup()

    failed = [row for row in RESULTS if not row["ok"]]
    print(f"INNER PASS={len(RESULTS) - len(failed)} FAIL={len(failed)}")
    return 0 if not failed else 1


# ---------------------------------------------------------------- 宿主：编排


def host() -> int:
    started = ensure_redis()
    print(f"[redis] {json.dumps(started, ensure_ascii=False)}")
    if not started.get("started") and not started.get("reused"):
        check("PROTO-00", "起 redis:7-alpine 失败（无法验证 gopher/redis 路径）", False,
              started)
        print("FAIL=1")
        return 1
    try:
        proc = docker(["exec", "-w", "/app", "-e", "PYTHONPATH=/app",
                       "-e", "ALLOW_INTERNAL_TARGETS=1",
                       "-e", f"PROTO_REDIS_HOST={REDIS_HOST_IN_AI}",
                       "-e", f"PROTO_REDIS_PORT={REDIS_PORT}",
                       "-e", f"MYSQL_ROOT_PASSWORD={MYSQL_ROOT_PASSWORD}",
                       AI_CONTAINER, "python", "/app/scripts/e2e/verify_proto.py", "--inner"],
                      timeout=1200)
        print((proc.stdout or "").rstrip())
        if (proc.stderr or "").strip():
            print("[inner stderr] " + proc.stderr.strip()[-1200:])
        keys = re.findall(r"^PROTO_KEY2?=(.+)$", proc.stdout or "", re.MULTILINE)
        for key in keys:
            got = redis_get(key)
            check("PROTO-01b", f"redis-cli 核对 key 存在：{key}",
                  got["value"] != "", {"value": got["value"], **got})
        check("PROTO-inner", "容器内协议层断言全绿",
              proc.returncode == 0, {"rc": proc.returncode})
    finally:
        stop_redis()
        print(f"[cleanup] 已删除 redis 容器 {REDIS_CONTAINER}")

    failed = [row for row in RESULTS if not row["ok"]]
    print(f"PASS={len(RESULTS) - len(failed)} FAIL={len(failed)}")
    return 0 if not failed else 1


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--inner", action="store_true", help="容器内：只跑协议层断言")
    args = ap.parse_args(argv)
    return inner() if args.inner else host()


if __name__ == "__main__":
    raise SystemExit(main())
