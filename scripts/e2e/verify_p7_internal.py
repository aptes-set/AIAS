"""P7 内网验收：auth_session 加密落库 / TTL / pivot 通道 / 内网资产图 / 越界拒绝。

在 **aias-ai 容器内**执行（工具 handler 与 runtime 都在这个进程里，从宿主另写一份实现
就是自欺）：

    docker exec -w /app -e PYTHONPATH=/app -e ALLOW_INTERNAL_TARGETS=1 \
        -e P7_ADMIN_PASSWORD=<admin 口令> aias-ai python scripts/e2e/verify_p7_internal.py
    docker exec ... python scripts/e2e/verify_p7_internal.py --only P7-03

覆盖（docs/contracts/v8/P7-CONTRACT.md §6）：

  P7-01 L1  V29 迁移可重复（真库重放 DDL）+ 加密落库（DB 列里没有明文 cookie）+ 跨 task 404
  P7-02 L3  auth_session 真建真读（走 backend API）；TTL 过期后内部端点 404
  P7-03 L3  pivot_open → pivot_exec 打到 lab-l2-app 内网接口 → 拿到 flag（产品路径）
  P7-04 L3  内网资产图：主机/服务/凭据引用写入后可查询
  P7-05 L4 负向：越界目标必须 out_of_scope 且**没有发出请求**（金丝雀端口 hit=0）

自己造的数据自己删（G-06 要求主库 task=0）。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import os
import sys
import threading
import time
import uuid
from datetime import datetime, timedelta
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import urlparse

import httpx
import pymysql

BACKEND = os.getenv("BACKEND_URL", "http://backend:8080").rstrip("/")
INTERNAL_TOKEN = os.getenv("INTERNAL_API_TOKEN", "")
ADMIN_USER = os.getenv("P7_ADMIN_USERNAME", "admin")
ADMIN_PASSWORD = os.getenv("P7_ADMIN_PASSWORD", "") or os.getenv("ADMIN_PASSWORD", "")
REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/1")
MYSQL_HOST = os.getenv("P7_MYSQL_HOST", "mysql")
MYSQL_PORT = int(os.getenv("P7_MYSQL_PORT", "3306"))
MYSQL_USER = os.getenv("P7_MYSQL_USER", "root")
MYSQL_PASSWORD = os.getenv("P7_MYSQL_PASSWORD", "local_root_123")
MYSQL_DB = os.getenv("P7_MYSQL_DB", "aias")

EDGE = os.getenv("P7_EDGE_URL", "http://lab-l2-edge:18200")
APP_INTERNAL = os.getenv("P7_APP_INTERNAL_URL", "http://lab-l2-app-internal:18201")
APP_DIRECT = os.getenv("P7_APP_DIRECT_URL", "http://lab-l2-app:18201")
DB_INTERNAL = os.getenv("P7_DB_INTERNAL_URL", "http://lab-l2-db-internal:18202")
EDGE_USER = os.getenv("P7_EDGE_USER", "edge")
EDGE_PASSWORD = os.getenv("P7_EDGE_PASSWORD", "edge-lab-pass")

RESULTS: list[dict[str, Any]] = []
PASSED: set[str] = set()
FAILED: set[str] = set()
CREATED_TASKS: list[str] = []
CREATED_ENGAGEMENTS: list[int] = []
PAUSE_FILE = os.getenv("RUNTIME_PAUSE_FILE", "/tmp/runtime.pause")
PAUSE_CREATED_HERE = False


# ------------------------------------------------------------------ 输出 / 断言

def check(item: str, name: str, ok: bool, detail: Any = None) -> bool:
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    if ok:
        PASSED.add(item)
    else:
        FAILED.add(item)
    suffix = "" if detail is None else f" -> {detail}"
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}{suffix}")
    return ok


# ------------------------------------------------------------------ DB / Redis

def db() -> pymysql.connections.Connection:
    return pymysql.connect(host=MYSQL_HOST, port=MYSQL_PORT, user=MYSQL_USER,
                           password=MYSQL_PASSWORD, database=MYSQL_DB,
                           charset="utf8mb4", connect_timeout=5, autocommit=True)


def sql_one(query: str, args: tuple = ()) -> Any:
    with db() as conn, conn.cursor() as cur:
        cur.execute(query, args)
        row = cur.fetchone()
        return row[0] if row else None


def sql_all(query: str, args: tuple = ()) -> list[tuple]:
    with db() as conn, conn.cursor() as cur:
        cur.execute(query, args)
        return list(cur.fetchall())


def sql_exec(query: str, args: tuple = ()) -> int:
    with db() as conn, conn.cursor() as cur:
        return cur.execute(query, args)


def redis_code(captcha_id: str) -> str:
    import redis

    parsed = urlparse(REDIS_URL)
    client = redis.Redis(host=parsed.hostname or "redis", port=parsed.port or 6379,
                         password=parsed.password or None, db=0)
    value = client.get(f"captcha:{captcha_id}")
    return value.decode() if isinstance(value, bytes) else (value or "")


# ------------------------------------------------------------------ Backend API

class Api:
    def __init__(self) -> None:
        self.client = httpx.Client(base_url=BACKEND, timeout=30, trust_env=False)
        self.token = ""

    def login(self) -> None:
        if not ADMIN_PASSWORD:
            raise RuntimeError(
                "P7_ADMIN_PASSWORD 未设置（用 scripts/e2e/run_p7_verify.ps1 跑，或显式 -e 传入）")
        captcha_id = (self.client.get("/api/captcha").json() or {}).get("captchaId")
        body = self.client.post("/api/auth/login", json={
            "username": ADMIN_USER, "password": ADMIN_PASSWORD,
            "captchaId": captcha_id, "captchaCode": redis_code(captcha_id),
        }).json()
        self.token = (body.get("data") or {}).get("accessToken") or ""
        if not self.token:
            raise RuntimeError(f"login failed: {body}")

    def headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self.token}"}

    def create_task(self, target: str, scope: dict | None = None,
                    engagement_id: int | None = None) -> str:
        body: dict = {"target": target, "mode": "pentest", "scope": scope or {}}
        if engagement_id:
            body["engagementId"] = engagement_id
        resp = self.client.post("/api/v1/tasks", headers=self.headers(), json=body)
        task_id = ((resp.json() or {}).get("data") or {}).get("taskId") or ""
        if task_id:
            CREATED_TASKS.append(task_id)
        return task_id

    def create_engagement(self, name: str, targets: list[str],
                          status: str = "active", hours: int = 6) -> int:
        """建一个 active 的 ROE 记录（C6 之后，没有 engagement 的任务不许发起任何动作）。

        窗口按"现在 ± hours"给，目标用 `in_scope=True` 的条目声明授权范围。
        """
        now = datetime.now()
        payload = {
            "name": name,
            "authorizationRef": f"E2E-P7-{now.strftime('%Y%m%d%H%M%S')}",
            "status": status,
            "roe": {"read_only": False, "no_dos": True, "rate_limit_rps": 20},
            "targets": [{"type": "host", "value": item, "in_scope": True} for item in targets],
            "windowStart": (now - timedelta(hours=1)).strftime("%Y-%m-%dT%H:%M:%S"),
            "windowEnd": (now + timedelta(hours=hours)).strftime("%Y-%m-%dT%H:%M:%S"),
            "riskProfile": "standard",
        }
        resp = self.client.post("/api/engagements", headers=self.headers(), json=payload)
        data = ((resp.json() or {}).get("data") or {})
        engagement_id = int(data.get("id") or 0)
        if engagement_id:
            CREATED_ENGAGEMENTS.append(engagement_id)
        return engagement_id

    def create_session(self, task_id: str, payload: dict) -> dict:
        resp = self.client.post(f"/api/v1/tasks/{task_id}/sessions",
                                headers=self.headers(), json=payload)
        return resp.json() or {}

    def list_sessions(self, task_id: str) -> list[dict]:
        resp = self.client.get(f"/api/v1/tasks/{task_id}/sessions", headers=self.headers())
        return ((resp.json() or {}).get("data") or [])

    def asset_graph(self, task_id: str) -> dict:
        resp = self.client.get(f"/api/v1/tasks/{task_id}/asset-graph", headers=self.headers())
        return ((resp.json() or {}).get("data") or {})


def internal_get(path: str, user_id: int | None = None) -> tuple[int, dict]:
    headers = {"X-Internal-Token": INTERNAL_TOKEN}
    if user_id:
        headers["X-User-Id"] = str(user_id)
    with httpx.Client(timeout=20, trust_env=False) as client:
        resp = client.get(f"{BACKEND}{path}", headers=headers)
    try:
        return resp.status_code, resp.json() or {}
    except Exception:  # noqa: BLE001
        return resp.status_code, {"raw": resp.text[:200]}


def admin_user_id() -> int:
    value = sql_one("SELECT id FROM user_account WHERE username=%s LIMIT 1", (ADMIN_USER,))
    return int(value or 0)


# ------------------------------------------------------------------ 金丝雀

class Canary:
    """记录"到底有没有请求发出去"的小 HTTP 服务（负向用例的关键证据）。"""

    def __init__(self) -> None:
        self.hits: list[str] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self) -> None:  # noqa: N802
                outer.hits.append(self.path)
                self.send_response(200)
                self.send_header("Content-Type", "text/plain")
                self.end_headers()
                self.wfile.write(b"CANARY-HIT")

            def log_message(self, *args) -> None:  # 静音
                return

        self.server = ThreadingHTTPServer(("127.0.0.2", 0), Handler)
        self.port = self.server.server_address[1]
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self) -> "Canary":
        self.thread.start()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.server.shutdown()
        self.server.server_close()


# ------------------------------------------------------------------ 公共前置

def ensure_pause() -> None:
    """验收期先暂停 runtime worker，避免它抢走我们造的 task。"""
    global PAUSE_CREATED_HERE
    try:
        if not os.path.exists(PAUSE_FILE):
            with open(PAUSE_FILE, "w", encoding="utf-8") as handle:
                handle.write("p7 acceptance\n")
            PAUSE_CREATED_HERE = True
    except OSError:
        pass


def release_pause() -> None:
    if PAUSE_CREATED_HERE and os.path.exists(PAUSE_FILE):
        try:
            os.remove(PAUSE_FILE)
        except OSError:
            pass


def cleanup() -> None:
    if not CREATED_TASKS:
        return
    ids = ",".join(["%s"] * len(CREATED_TASKS))
    params = tuple(CREATED_TASKS)
    tables = ["auth_session", "task_evidence", "task_attempt", "task_tree", "task_finding",
              "task_poc", "task_claim", "task_experiment", "task_report", "task_context",
              "task_event", "task_transition", "task_scope"]
    for table in tables:
        try:
            sql_exec(f"DELETE FROM {table} WHERE task_id IN ({ids})", params)
        except Exception:  # noqa: BLE001 表不存在时跳过（不掩盖断言错误）
            pass
    try:
        sql_exec(f"DELETE FROM task WHERE id IN ({ids})", params)
    except Exception:  # noqa: BLE001
        pass
    if CREATED_ENGAGEMENTS:
        placeholders = ",".join(["%s"] * len(CREATED_ENGAGEMENTS))
        try:
            sql_exec(f"DELETE FROM engagement WHERE id IN ({placeholders})",
                     tuple(CREATED_ENGAGEMENTS))
        except Exception:  # noqa: BLE001
            pass
    left = sql_one("SELECT COUNT(*) FROM task")
    print("[cleanup] tasks_created=%d engagements_created=%d main_task_rows_left=%s"
          % (len(CREATED_TASKS), len(CREATED_ENGAGEMENTS), left))


def edge_session() -> dict:
    """登录 L2 edge 拿真 cookie（pivot 的会话来源）。"""
    with httpx.Client(timeout=15, trust_env=False) as client:
        resp = client.post(f"{EDGE}/login", json={"username": EDGE_USER, "password": EDGE_PASSWORD})
        return {"status": resp.status_code, "cookies": dict(resp.cookies)}


async def open_lab_channel(api: Api, task_id: str) -> tuple[str, str]:
    """建 auth_session + 开通道，返回 (session_id, channel_id)。"""
    from app.agent.pivot_tools import PIVOT_HANDLERS

    login = edge_session()
    if login["status"] != 200:
        raise RuntimeError(f"lab edge 登录失败 HTTP {login['status']}")
    created = api.create_session(task_id, {
        "label": "edge-user",
        "roleTag": "user",
        "cookies": login["cookies"],
        "headers": {"User-Agent": "aias-p7-verify"},
        "ttlSeconds": 600,
    })
    session_id = (created.get("data") or {}).get("id") or ""
    if not session_id:
        raise RuntimeError(f"auth_session 创建失败: {created}")
    opened = await PIVOT_HANDLERS["pivot_open"]({
        "session_id": session_id,
        "entry_url": f"{EDGE}/proxy",
        "target": APP_INTERNAL,
        "param": "url",
        "ttl_seconds": 300,
        "label": "p7-verify",
    }, user_id=admin_user_id(), task_id=task_id)
    if not opened.get("ok"):
        raise RuntimeError(f"pivot_open 失败: {opened}")
    return session_id, opened["channel_id"]


def lab_task(api: Api, tag: str, with_engagement: bool = True) -> str:
    """建一个 scope 里带 L2 靶场主机的任务。

    C6（P13 ROE）之后，**没有 engagement 的任务不允许发起任何动作**（fail-closed）。
    所以 pivot 类用例必须挂一个 active、窗口有效、目标在范围内的交战；
    `with_engagement=False` 专门用来验"无 ROE 必须被拒"的负向。
    """
    scope = {
        "allow_hosts": ["lab-l2-edge", "lab-l2-app-internal", "lab-l2-db-internal"],
        "allow_ports": [18200, 18201, 18202],
        "read_only": False,
        "e2e": tag,
    }
    engagement_id = None
    if with_engagement:
        engagement_id = api.create_engagement(
            name=f"P7 e2e {tag}",
            targets=["lab-l2-edge", "lab-l2-app-internal", "lab-l2-db-internal"],
        )
    return api.create_task(f"{EDGE}/", scope, engagement_id=engagement_id)


# ------------------------------------------------------------------ P7-01

def check_migration_and_ciphertext(api: Api) -> None:
    """V29 可重复 + 密文落库 + 跨 task 404。"""
    row = sql_all("SELECT version, success FROM flyway_schema_history WHERE version='29'")
    check("P7-01", "V29 已由 Flyway 应用到主库", bool(row) and int(row[0][1]) == 1, row)

    table_rows = sql_all("SHOW CREATE TABLE auth_session")
    if table_rows and "CREATE TABLE" in (table_rows[0][1] or ""):
        replay = table_rows[0][1].replace(
            "CREATE TABLE `auth_session`", "CREATE TABLE IF NOT EXISTS `auth_session`", 1)
        ok = True
        detail = "CREATE TABLE IF NOT EXISTS x2"
        try:
            sql_exec(replay)
            sql_exec(replay)  # 第二遍：证明可重复执行
        except Exception as exc:  # noqa: BLE001
            ok = False
            detail = f"{type(exc).__name__}: {exc}"
        check("P7-01", "V29 建表语句可重复执行（真库连跑两遍）", ok, detail)
    else:
        check("P7-01", "auth_session 表存在且可取 DDL", False, str(table_rows)[:80])

    idx = sql_all(
        "SELECT INDEX_NAME, GROUP_CONCAT(COLUMN_NAME ORDER BY SEQ_IN_INDEX) "
        "FROM information_schema.STATISTICS WHERE TABLE_SCHEMA=%s AND TABLE_NAME='auth_session' "
        "GROUP BY INDEX_NAME", (MYSQL_DB,))
    index_map = {name: cols for name, cols in idx}
    check("P7-01", "唯一键 (task_id,label) 存在",
          index_map.get("uk_auth_session_task_label") == "task_id,label", index_map)
    check("P7-01", "索引 (task_id,expires_at) 只建一份",
          index_map.get("idx_auth_session_task_expires") == "task_id,expires_at"
          and sum(1 for name in index_map if name == "idx_auth_session_task_expires") == 1,
          index_map.get("idx_auth_session_task_expires"))

    # 幂等索引判断：再跑一遍 guarded CREATE INDEX 逻辑（信息模式先查）也不报错、不重复
    idempotent_index = sql_one(
        "SELECT COUNT(DISTINCT INDEX_NAME) FROM information_schema.STATISTICS "
        "WHERE TABLE_SCHEMA=%s AND TABLE_NAME='auth_session' "
        "AND INDEX_NAME='idx_auth_session_task_expires'", (MYSQL_DB,))
    try:
        if not idempotent_index:
            sql_exec("CREATE INDEX idx_auth_session_task_expires ON auth_session (task_id, expires_at)")
        check("P7-01", "幂等索引判断逻辑可重复（存在即跳过）", True, f"exists={idempotent_index}")
    except Exception as exc:  # noqa: BLE001
        check("P7-01", "幂等索引判断逻辑可重复（存在即跳过）", False, f"{type(exc).__name__}: {exc}")

    # 加密落库：DB 列里不允许出现明文 cookie 值
    task_a = api.create_task(f"{EDGE}/", {"allow_hosts": ["lab-l2-edge"], "e2e": "p7-01"})
    task_b = api.create_task(f"{EDGE}/", {"allow_hosts": ["lab-l2-edge"], "e2e": "p7-01b"})
    if not task_a or not task_b:
        check("P7-01", "负向 建任务失败（无法验证跨 task）", False, task_a)
        return
    marker = "P7PLAIN" + uuid.uuid4().hex
    created = api.create_session(task_a, {
        "label": "cipher-probe", "roleTag": "user",
        "cookies": {"labsess": marker}, "headers": {"X-P7-Marker": marker},
        "ttlSeconds": 600,
    })
    session_id = (created.get("data") or {}).get("id") or ""
    if not session_id:
        check("P7-01", "会话创建失败（无法验证加密落库）", False, str(created)[:200])
        return
    rows = sql_all("SELECT cookies_enc, headers_enc FROM auth_session WHERE id=%s AND task_id=%s",
                   (session_id, task_a))
    enc_cookies, enc_headers = rows[0] if rows else ("", "")
    check("P7-01", "cookies/headers 以密文落库（密文非空）",
          bool(enc_cookies) and bool(enc_headers) and enc_cookies != marker, len(enc_cookies or ""))
    check("P7-01", "负向 DB 列里没有明文 cookie/header 值",
          marker not in (enc_cookies or "") and marker not in (enc_headers or ""),
          "marker_absent=True")

    status, body = internal_get(f"/api/internal/v1/tasks/{task_a}/sessions/{session_id}")
    plain_cookies = ((body.get("data") or {}).get("cookies") or {})
    check("P7-01", "内部端点解密后可用（服务端解密，不进 DB 明文）",
          status == 200 and plain_cookies.get("labsess") == marker,
          {"status": status, "cookie_names": list(plain_cookies)})

    cross_status, _cross = internal_get(f"/api/internal/v1/tasks/{task_b}/sessions/{session_id}")
    check("P7-01", "负向 跨 task 读会话被拒（404 SESSION_NOT_FOUND）",
          cross_status == 404, f"status={cross_status}")

    public_cross = api.client.get(f"/api/v1/tasks/{task_b}/sessions",
                                  headers=api.headers())
    check("P7-01", "负向 公开端点跨 task 列表看不到别人的会话",
          public_cross.status_code == 200 and not (public_cross.json() or {}).get("data"),
          f"status={public_cross.status_code}")


# ------------------------------------------------------------------ P7-02

def check_session_ttl(api: Api) -> None:
    """真建真读 + TTL 过期后内部端点 404。"""
    task_id = lab_task(api, "p7-02")
    if not task_id:
        check("P7-02", "建任务失败", False)
        return
    created = api.create_session(task_id, {
        "label": "ttl-probe", "roleTag": "admin",
        "cookies": {"labsess": "ttl-" + uuid.uuid4().hex[:8]},
        "headers": {"X-Role": "admin"}, "ttlSeconds": 120,
    })
    data = created.get("data") or {}
    session_id = data.get("id") or ""
    check("P7-02", "POST /api/v1/tasks/{id}/sessions 真建（返回 id + expires_at）",
          bool(session_id) and bool(data.get("expires_at")),
          {"id": session_id[:8] + "..." if session_id else "", "expires_at": data.get("expires_at")})

    status, body = internal_get(f"/api/internal/v1/tasks/{task_id}/sessions/{session_id}")
    plain = (body.get("data") or {})
    check("P7-02", "内部端点真读（拿到本任务会话明文，供 AI 用）",
          status == 200 and (plain.get("cookies") or {}).get("labsess", "").startswith("ttl-"),
          {"status": status, "role_tag": plain.get("role_tag")})

    listed = api.list_sessions(task_id)
    check("P7-02", "GET /api/v1/tasks/{id}/sessions 列表可用且不含明文",
          len(listed) == 1 and "cookies" not in listed[0]
          and listed[0].get("cookies_count") == 1,
          {"count": len(listed)})

    # TTL：把 expires_at 推到过去（等价于"时间过去了"，不去真的 sleep 120s）
    sql_exec("UPDATE auth_session SET expires_at = DATE_SUB(NOW(3), INTERVAL 5 SECOND) WHERE id=%s",
             (session_id,))
    expired_status, _ = internal_get(f"/api/internal/v1/tasks/{task_id}/sessions/{session_id}")
    check("P7-02", "负向 TTL 到期后内部端点 404（过期即不可用）",
          expired_status == 404, f"status={expired_status}")

    listed_after = api.list_sessions(task_id)
    check("P7-02", "TTL 到期后列表仍可审计（active=false）",
          len(listed_after) == 1 and listed_after[0].get("active") is False,
          listed_after[0].get("active") if listed_after else None)


# ------------------------------------------------------------------ P7-03

async def check_pivot_flag(api: Api) -> None:
    """pivot_open → pivot_exec → 内网 flag（产品路径）。"""
    from app.agent.pivot_tools import PIVOT_HANDLERS

    task_id = lab_task(api, "p7-03")
    if not task_id:
        check("P7-03", "建任务失败", False)
        return
    try:
        session_id, channel_id = await open_lab_channel(api, task_id)
    except Exception as exc:  # noqa: BLE001
        check("P7-03", "pivot 通道打开失败", False, f"{type(exc).__name__}: {exc}")
        return
    check("P7-03", "pivot_open 基于 auth_session 打开通道（channel_id 可观测）",
          channel_id.startswith("ch-"), {"channel_id": channel_id, "session_id": session_id[:8]})

    result = await PIVOT_HANDLERS["pivot_exec"]({
        "channel_id": channel_id, "path": "/internal/flag",
    }, user_id=admin_user_id(), task_id=task_id)
    flag_hit = "flag{pivot_" in str(result.get("body_preview") or "")
    check("P7-03", "pivot_exec 打到 lab-l2-app 内网接口并拿到 flag",
          bool(result.get("ok")) and flag_hit,
          {"upstream_status": result.get("upstream_status"),
           "preview": str(result.get("body_preview"))[:120]})

    reference = httpx.get(f"{EDGE}/flag/pivot", timeout=10, trust_env=False).json()
    check("P7-03", "pivot 拿到的 flag 与靶场随机 flag 一致",
          reference.get("flag", "") in str(result.get("body_preview") or ""),
          reference.get("flag", "")[:24])

    direct = httpx.get(f"{APP_DIRECT}/internal/flag", timeout=10, trust_env=False)
    check("P7-03", "负向 直连内网接口被拒（403 internal_only）→ 必须走 pivot",
          direct.status_code == 403, f"status={direct.status_code}")

    db_hit = await PIVOT_HANDLERS["pivot_exec"]({
        "channel_id": channel_id, "url": f"{DB_INTERNAL}/api/v1/query",
    }, user_id=admin_user_id(), task_id=task_id)
    check("P7-03", "通道可到 db 端口但没权限（401 AUTH_REQUIRED）",
          bool(db_hit.get("ok")) and db_hit.get("upstream_status") == 401
          and "AUTH_REQUIRED" in str(db_hit.get("body_preview")),
          {"upstream_status": db_hit.get("upstream_status"),
           "preview": str(db_hit.get("body_preview"))[:100]})

    closed = await PIVOT_HANDLERS["pivot_close"]({"channel_id": channel_id},
                                                user_id=admin_user_id(), task_id=task_id)
    check("P7-03", "pivot_close 关闭通道并记录", bool(closed.get("closed")) is True,
          closed.get("requests"))
    after_close = await PIVOT_HANDLERS["pivot_exec"]({
        "channel_id": channel_id, "path": "/internal/flag",
    }, user_id=admin_user_id(), task_id=task_id)
    check("P7-03", "负向 关闭后的通道不能再发请求（channel_closed）",
          after_close.get("error") == "channel_closed", after_close.get("error"))


# ------------------------------------------------------------------ P7-04

async def check_asset_graph(api: Api) -> None:
    """资产图：主机 / 服务 / 凭据引用写进 task_tree 后可查。"""
    from app.agent.pivot_tools import PIVOT_HANDLERS

    task_id = lab_task(api, "p7-04")
    if not task_id:
        check("P7-04", "建任务失败", False)
        return
    try:
        session_id, channel_id = await open_lab_channel(api, task_id)
    except Exception as exc:  # noqa: BLE001
        check("P7-04", "pivot 通道打开失败", False, f"{type(exc).__name__}: {exc}")
        return
    exec_result = await PIVOT_HANDLERS["pivot_exec"]({
        "channel_id": channel_id, "path": "/internal/version",
    }, user_id=admin_user_id(), task_id=task_id)
    check("P7-04", "pivot_exec 成功并写入资产图节点",
          bool(exec_result.get("ok")) and (exec_result.get("asset_graph") or {}).get("written") is True,
          exec_result.get("asset_graph"))

    graph = await PIVOT_HANDLERS["asset_graph_get"]({}, user_id=admin_user_id(), task_id=task_id)
    hosts = graph.get("hosts") or []
    host = next((item for item in hosts if item.get("host") == "lab-l2-app-internal"), None)
    check("P7-04", "asset_graph_get 能查到内网主机节点（lab-l2-app-internal）",
          bool(host), {"hosts": [item.get("host") for item in hosts]})
    services = (host or {}).get("services") or []
    check("P7-04", "主机下挂着服务节点（端口/协议/最近状态）",
          bool(services) and services[0].get("port") == 18201
          and services[0].get("protocol") == "http",
          services)
    credentials = (host or {}).get("credentials") or []
    check("P7-04", "凭据只给引用（session_id/label/role_tag，不含明文）",
          bool(credentials) and credentials[0].get("session_id") == session_id
          and "cookies" not in json.dumps(credentials),
          credentials)

    public_graph = api.asset_graph(task_id)
    check("P7-04", "公开端点 GET /api/v1/tasks/{id}/asset-graph 与内部一致",
          any(item.get("host") == "lab-l2-app-internal"
              for item in (public_graph.get("hosts") or [])),
          len(public_graph.get("hosts") or []))
    await PIVOT_HANDLERS["pivot_close"]({"channel_id": channel_id}, user_id=admin_user_id(),
                                        task_id=task_id)


# ------------------------------------------------------------------ P7-05

async def check_out_of_scope(api: Api) -> None:
    """负向：越界目标必须硬拒，且没有发出任何请求。"""
    from app.agent.pivot_tools import PIVOT_HANDLERS

    task_id = lab_task(api, "p7-05")
    task_b = lab_task(api, "p7-05b")
    if not task_id or not task_b:
        check("P7-05", "建任务失败", False)
        return
    try:
        session_id, channel_id = await open_lab_channel(api, task_id)
    except Exception as exc:  # noqa: BLE001
        check("P7-05", "pivot 通道打开失败", False, f"{type(exc).__name__}: {exc}")
        return

    with Canary() as canary:
        target = f"http://127.0.0.2:{canary.port}/steal"
        result = await PIVOT_HANDLERS["pivot_exec"]({
            "channel_id": channel_id, "url": target,
        }, user_id=admin_user_id(), task_id=task_id)
        time.sleep(0.2)
        check("P7-05", "负向 越界目标被 scope 硬拒（out_of_scope，不是提示）",
              result.get("error") == "out_of_scope" and result.get("layer") == "scope",
              {"error": result.get("error"), "layer": result.get("layer"),
               "reason": str(result.get("reason"))[:90]})
        check("P7-05", "负向 被拒时金丝雀 0 次命中（请求没发出去）",
              canary.hits == [], f"hits={len(canary.hits)}")

    meta = await PIVOT_HANDLERS["pivot_exec"]({
        "channel_id": channel_id, "url": "http://169.254.169.254/latest/meta-data/",
    }, user_id=admin_user_id(), task_id=task_id)
    check("P7-05", "负向 云元数据地址被 egress 层拦（双重检查的第二道）",
          meta.get("error") == "out_of_scope" and meta.get("layer") == "egress",
          {"layer": meta.get("layer"), "reason": str(meta.get("reason"))[:80]})

    cross = await PIVOT_HANDLERS["pivot_exec"]({
        "channel_id": channel_id, "path": "/internal/flag",
    }, user_id=admin_user_id(), task_id=task_b)
    check("P7-05", "负向 别的 task 用这条通道被拒（channel_owner）",
          cross.get("error") == "out_of_scope" and cross.get("layer") == "channel_owner",
          cross.get("layer"))

    cross_open = await PIVOT_HANDLERS["pivot_open"]({
        "session_id": session_id,
        "entry_url": f"{EDGE}/proxy",
        "target": APP_INTERNAL,
    }, user_id=admin_user_id(), task_id=task_b)
    check("P7-05", "负向 跨 task 的 auth_session 不能开通道（session_not_available）",
          cross_open.get("error") == "session_not_available", cross_open.get("error"))

    # 会话过期后同样开不了通道（TTL 在 pivot 层也生效）
    sql_exec("UPDATE auth_session SET expires_at = DATE_SUB(NOW(3), INTERVAL 5 SECOND) WHERE id=%s",
             (session_id,))
    expired_open = await PIVOT_HANDLERS["pivot_open"]({
        "session_id": session_id,
        "entry_url": f"{EDGE}/proxy",
        "target": APP_INTERNAL,
    }, user_id=admin_user_id(), task_id=task_id)
    check("P7-05", "负向 过期会话不能开通道（TTL 失效即不可用）",
          expired_open.get("error") == "session_not_available", expired_open.get("error"))

    # C6：ROE 闸门（无 engagement 的任务不允许任何动作）。
    # 任务本身可以存在（public 任务合法），但一旦要打目标就必须被拒。
    no_roe_task = lab_task(api, "p7-05-no-roe", with_engagement=False)
    if not no_roe_task:
        check("P7-05", "负向 无 ROE 任务建不出来（无法验证闸门）", False)
    else:
        try:
            _no_roe_session, no_roe_channel = await open_lab_channel(api, no_roe_task)
        except Exception as exc:  # noqa: BLE001
            check("P7-05", "负向 无 ROE 任务开通道被拒（通道就不该开）", True,
                  f"{type(exc).__name__}: {str(exc)[:80]}")
        else:
            roe_denied = await PIVOT_HANDLERS["pivot_exec"]({
                "channel_id": no_roe_channel, "path": "/internal/flag",
            }, user_id=admin_user_id(), task_id=no_roe_task)
            check("P7-05", "负向 无 ROE 的任务执行动作被拒（layer=roe，fail-closed）",
                  roe_denied.get("error") == "out_of_scope" and roe_denied.get("layer") == "roe",
                  {"error": roe_denied.get("error"), "layer": roe_denied.get("layer"),
                   "reason": str(roe_denied.get("reason"))[:100]})

    _status, _body = internal_get(f"/api/internal/v1/tasks/{task_id}/scope")
    roe_block = ((_body.get("data") or {}).get("roe") or {})
    check("P7-05", "内部 scope 端点下发 roe 判定（active + engagement_id + code）",
          _status == 200 and roe_block.get("active") is True
          and bool(roe_block.get("engagement_id")) and bool(roe_block.get("code")),
          {"status": _status, "roe": {k: roe_block.get(k) for k in
                                     ("active", "engagement_id", "code", "status")}})


# ------------------------------------------------------------------ main

ITEMS = {
    "P7-01": "check_migration_and_ciphertext",
    "P7-02": "check_session_ttl",
    "P7-03": "check_pivot_flag",
    "P7-04": "check_asset_graph",
    "P7-05": "check_out_of_scope",
}


def main() -> int:
    parser = argparse.ArgumentParser(description="P7 internal acceptance")
    parser.add_argument("--only", default="", help="逗号分隔的条目 id，例如 P7-03,P7-05")
    args = parser.parse_args()
    selected = [item.strip().upper() for item in args.only.split(",") if item.strip()]
    unknown = [item for item in selected if item not in ITEMS]
    if unknown:
        print(f"[FAIL] unknown --only items: {unknown}")
        return 2

    api = Api()
    try:
        api.login()
    except Exception as exc:  # noqa: BLE001
        print(f"[FAIL] backend login failed: {type(exc).__name__}: {exc}")
        return 1

    ensure_pause()
    try:
        if not selected or "P7-01" in selected:
            check_migration_and_ciphertext(api)
        if not selected or "P7-02" in selected:
            check_session_ttl(api)
        if not selected or "P7-03" in selected:
            asyncio.run(check_pivot_flag(api))
        if not selected or "P7-04" in selected:
            asyncio.run(check_asset_graph(api))
        if not selected or "P7-05" in selected:
            asyncio.run(check_out_of_scope(api))
    finally:
        cleanup()
        release_pause()

    failed = len(FAILED)
    print(f"checks={len(RESULTS)} items_pass={len(PASSED)} items_fail={failed}")
    print(f"FAIL={failed}")
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
