"""P14 多租户隔离 —— 真栈验收（在 aias-ai 容器内执行）。

为什么必须在容器里跑：
  隔离判定挂在 ``app/kb/retriever.py`` 的检索路径上，租户身份来自 HTTP 头。
  只有真的发 HTTP 到 AI（127.0.0.1:8100）、真的走中间件 → 路由 → 检索 → 治理，
  才能证明"跨租户确实查不到"，而不是脚本里自己写了个 if。

覆盖（docs/acceptance/matrix.json 的 TENANT 阶段）：
  T-01  负向：tenant=engagement:A 写入的知识，用 engagement:B 身份检索拿不到
  T-02  负向：不带 X-Tenant（无 actor）的检索被拒（400 tenant_required，不降级 public）
  T-03  隔离不误伤：public 知识对任何合法 actor 仍可见
  T-04  后端建任务写 engagement_id（归属/状态校验 + 不外泄）

自建自清：
  * Qdrant：跑前记录主集合是否存在；跑完还原（原本没有就删集合）；
  * MySQL：只删本脚本建的 task / engagement 行；跑完 ``SELECT COUNT(*) FROM task`` 应为 0。

用法（宿主或容器内都能跑，宿主会自动 docker exec 进容器）：
    python scripts/e2e/verify_tenant.py
    python scripts/e2e/verify_tenant.py --only T-01
退出码 0 = 全 PASS。
"""
from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
import time
import uuid
from pathlib import Path
from typing import Any

# 允许用"任务原文那条命令"跑（不加 PYTHONPATH）：把 app 包所在目录塞进 sys.path。
# 容器内是 /app（scripts 与 app 同级），宿主上是仓库根。
_SCRIPT_ROOT = Path(__file__).resolve()
for _candidate in (_SCRIPT_ROOT.parents[2], _SCRIPT_ROOT.parents[2] / "ai-platform"):
    if (_candidate / "app" / "__init__.py").is_file() and str(_candidate) not in sys.path:
        sys.path.insert(0, str(_candidate))

RESULTS: list[dict[str, Any]] = []
CREATED_TASKS: list[str] = []
CREATED_ENGAGEMENTS: list[int] = []

CONTAINER = os.getenv("AIAS_AI_CONTAINER", "aias-ai")
AI_BASE = os.getenv("AIAS_AI_BASE", "http://127.0.0.1:8100")
BACKEND_BASE = os.getenv("AIAS_BACKEND_BASE", os.getenv("BACKEND_URL", "http://backend:8080"))
INTERNAL_TOKEN = os.getenv("INTERNAL_API_TOKEN", "local_internal_token_abc")

MYSQL = {
    "host": os.getenv("AIAS_MYSQL_HOST", "mysql"),
    "port": int(os.getenv("AIAS_MYSQL_PORT", "3306")),
    "user": os.getenv("AIAS_MYSQL_USER", "root"),
    "password": os.getenv("AIAS_MYSQL_PASSWORD", "local_root_123"),
    "database": os.getenv("AIAS_MYSQL_DB", "aias"),
    "charset": "utf8mb4",
}
REDIS_URLS = (
    os.getenv("AIAS_CAPTCHA_REDIS_URL", "redis://:local_redis_123@redis:6379/0"),
    "redis://:local_redis_123@redis:6379/1",
)

E2E_USERNAME = os.getenv("E2E_USERNAME", "e2e_runner")
E2E_PASSWORD = os.getenv("E2E_PASSWORD", "E2e!Passw0rd2026")

#: T-01/T-03 用的三个租户；A 是真交战 id（运行时替换），B/C 是合成 id
TENANT_B = "engagement:9102"
TENANT_C = "engagement:9103"


# =====================================================
# 输出（ASCII only：matrix 的 expect.contains 只认 ASCII）
# =====================================================


def check(item: str, name: str, ok: bool, detail: Any = None) -> bool:
    payload = "" if detail is None else " -> " + json.dumps(detail, ensure_ascii=True, default=str)
    RESULTS.append({"item": item, "check": name, "ok": bool(ok), "detail": detail})
    print(f"[{'PASS' if ok else 'FAIL'}] {item} {name}{payload}", flush=True)
    return ok


# =====================================================
# 宿主 → 容器 转发
# =====================================================


def in_container() -> bool:
    return Path("/app/app/__init__.py").is_file() and Path("/app/scripts").is_dir()


def reexec_in_container(argv: list[str]) -> int:
    cmd = [
        "docker", "exec", "-w", "/app", "-e", "PYTHONIOENCODING=utf-8", CONTAINER,
        "python", "scripts/e2e/verify_tenant.py", *argv,
    ]
    print("[INFO] T-00 forwarding into container: " + " ".join(cmd), flush=True)
    try:
        return subprocess.call(cmd)
    except FileNotFoundError:
        print("[FAIL] T-00 docker_not_found (run this inside aias-ai)", flush=True)
        return 1


# =====================================================
# 基础设施客户端
# =====================================================


def http():
    import httpx

    return httpx.Client(timeout=40, trust_env=False)


def mysql_conn():
    import pymysql

    return pymysql.connect(**MYSQL)


def sql_one(conn, statement: str, params: tuple = ()) -> Any:
    with conn.cursor() as cur:
        cur.execute(statement, params)
        return cur.fetchone()


def sql_exec(conn, statement: str, params: tuple = ()) -> int:
    with conn.cursor() as cur:
        cur.execute(statement, params)
        conn.commit()
        return cur.rowcount


def redis_client():
    import redis

    for url in REDIS_URLS:
        try:
            client = redis.Redis.from_url(url, decode_responses=True, socket_timeout=5)
            client.ping()
            return client
        except Exception:  # noqa: BLE001 换下一个库号
            continue
    return None


class Backend:
    """最小后端客户端：验证码走 Redis（产品路径不读码，只有 e2e 取），登录拿 JWT。"""

    def __init__(self) -> None:
        self.client = http()
        self.token = ""

    def login(self, username: str, password: str) -> dict:
        r = self.client.get(f"{BACKEND_BASE}/api/captcha")
        r.raise_for_status()
        captcha_id = r.json().get("captchaId")
        code = ""
        store = redis_client()
        if store is not None:
            code = store.get(f"captcha:{captcha_id}") or ""
        body = self.client.post(f"{BACKEND_BASE}/api/auth/login", json={
            "username": username, "password": password,
            "captchaId": captcha_id, "captchaCode": code,
        }).json()
        if body.get("code") != 200:
            raise RuntimeError(f"login failed: {body}")
        self.token = body["data"]["accessToken"]
        return body["data"]

    def headers(self) -> dict:
        return {"Authorization": f"Bearer {self.token}"}

    def post(self, path: str, payload: dict | None = None):
        return self.client.post(f"{BACKEND_BASE}{path}", headers=self.headers(), json=payload or {})

    def get(self, path: str):
        return self.client.get(f"{BACKEND_BASE}{path}", headers=self.headers())


# =====================================================
# KB 种子（Qdrant：与运行中的 AI 用同一个集合/同一套嵌入签名）
# =====================================================


class Seed:
    def __init__(self) -> None:
        from qdrant_client import QdrantClient

        from app.config import settings
        from app.kb.embeddings import get_embedding_provider

        self.settings = settings
        self.collection = settings.qdrant_collection
        self.provider = get_embedding_provider()
        self.admin = QdrantClient(url=settings.qdrant_url, timeout=20)
        self.admin.get_collections()  # 探活：连不上直接抛
        self.existed_before = bool(self.admin.collection_exists(self.collection))
        self.point_ids: list[str] = []
        self.nonce = uuid.uuid4().hex[:10]

    def _point(self, chunk_id: str, text: str, tenant: str):
        from qdrant_client import models

        payload = {
            "text": text,
            "chunk_id": chunk_id,
            "doc_id": chunk_id,
            "source": f"{chunk_id}.md",
            "title": "tenant accept seed",
            "category": "acceptance",
            "tags": [],
            "tenant": tenant,
            "trust_level": 80,
            "expires_at": "",
            "acl": {"users": [], "roles": [], "tenants": []},
            "version": 1,
            "conflict_group": "",
            "embedding_sig": self.provider.signature,
        }
        point_id = str(uuid.uuid5(uuid.NAMESPACE_DNS, f"tenant-accept-{self.nonce}-{chunk_id}"))
        self.point_ids.append(point_id)
        return models.PointStruct(
            id=point_id,
            vector=self.provider.embed([text])[0],
            payload=payload,
        )

    def write(self, tenant_a: str) -> dict:
        from qdrant_client import models

        if not self.admin.collection_exists(self.collection):
            self.admin.create_collection(
                collection_name=self.collection,
                vectors_config=models.VectorParams(
                    size=len(self.provider.embed(["x"])[0]),
                    distance=models.Distance.COSINE,
                ),
            )
        private_text = f"TENANTACCEPT {self.nonce} beacon private alpha only for tenant A"
        public_text = f"TENANTACCEPT {self.nonce} beacon public shared baseline"
        points = [
            self._point("tenant_acc_private_a", private_text, tenant_a),
            self._point("tenant_acc_public", public_text, "public"),
        ]
        self.admin.upsert(collection_name=self.collection, points=points, wait=True)
        return {
            "collection": self.collection,
            "written": len(points),
            "existed_before": self.existed_before,
            "private_source": "tenant_acc_private_a.md",
            "public_source": "tenant_acc_public.md",
        }

    def query(self) -> str:
        return f"TENANTACCEPT {self.nonce} beacon"

    def cleanup(self) -> None:
        try:
            if not self.existed_before:
                if self.admin.collection_exists(self.collection):
                    self.admin.delete_collection(self.collection)
            elif self.point_ids:
                from qdrant_client import models

                self.admin.delete(
                    collection_name=self.collection,
                    points_selector=models.PointIdsList(points=self.point_ids),
                    wait=True,
                )
        except Exception as exc:  # noqa: BLE001 清理失败要说出来，不能静默
            print(f"[WARN] T-00 qdrant_cleanup_failed -> {type(exc).__name__}: {exc}", flush=True)


# =====================================================
# 产品路径：AI 检索 HTTP
# =====================================================


def ai_search(client, query: str, tenant: str | None, top_k: int = 20) -> dict:
    headers = {"X-Internal-Token": INTERNAL_TOKEN, "Content-Type": "application/json"}
    if tenant:
        headers["X-Tenant"] = tenant
        headers["X-Roles"] = "USER"
        headers["X-User-Id"] = "4"
    r = client.post(f"{AI_BASE}/api/v1/knowledge/search",
                    json={"query": query, "top_k": top_k}, headers=headers)
    body: dict[str, Any]
    try:
        body = r.json()
    except Exception:  # noqa: BLE001
        body = {"raw": r.text[:300]}
    return {"status": r.status_code, "body": body}


def ai_search_v1(client, query: str, tenant: str | None) -> dict:
    """第二条产品路由（/api/v1/search）：证明 fail-closed 不是单点补丁。"""
    headers = {"X-Internal-Token": INTERNAL_TOKEN, "Content-Type": "application/json"}
    if tenant:
        headers["X-Tenant"] = tenant
    r = client.post(f"{AI_BASE}/api/v1/search", json={"query": query, "top_k": 20}, headers=headers)
    return {"status": r.status_code, "body": r.json() if r.text else {}}


def sources_of(payload: dict) -> list[str]:
    out = []
    for hit in payload.get("results") or []:
        meta = hit.get("metadata") or {}
        out.append(str(meta.get("source") or ""))
    return out


# =====================================================
# T-01 负向：跨租户查不到
# =====================================================


def t01(client, seed: Seed, tenant_a: str, seed_info: dict) -> None:
    query = seed.query()
    as_b = ai_search(client, query, TENANT_B)
    b_sources = sources_of(as_b.get("body") or {})
    check("T-01", "cross_tenant_private_not_visible",
          as_b["status"] == 200 and seed_info["private_source"] not in b_sources,
          {"status": as_b["status"], "tenant": TENANT_B, "sources": b_sources})
    check("T-01", "cross_tenant_public_still_visible",
          seed_info["public_source"] in b_sources,
          {"sources": b_sources})

    # 正控：同一份知识对自己的租户必须可见（否则"查不到"可能只是因为压根没写进去）
    as_a = ai_search(client, query, tenant_a)
    a_sources = sources_of(as_a.get("body") or {})
    check("T-01", "owner_tenant_private_visible",
          as_a["status"] == 200 and seed_info["private_source"] in a_sources,
          {"status": as_a["status"], "tenant": tenant_a, "sources": a_sources})
    check("T-01", "tenant_echo_is_caller",
          str((as_a.get("body") or {}).get("tenant") or "") == tenant_a,
          {"echo": (as_a.get("body") or {}).get("tenant"), "expect": tenant_a})


# =====================================================
# T-02 负向：无 actor 拒绝（fail-closed）
# =====================================================


def t02(client, seed: Seed) -> None:
    query = seed.query()
    no_actor = ai_search(client, query, None)
    body = no_actor.get("body") or {}
    detail = body.get("detail") if isinstance(body.get("detail"), dict) else body
    check("T-02", "no_tenant_header_rejected",
          no_actor["status"] == 401 and str(detail.get("error") or "") == "tenant_required",
          {"status": no_actor["status"], "body": detail})
    check("T-02", "no_tenant_header_has_no_results",
          not (body.get("results") if isinstance(body, dict) else None),
          {"keys": sorted(body.keys()) if isinstance(body, dict) else str(body)[:120]})

    no_actor_v1 = ai_search_v1(client, query, None)
    check("T-02", "second_route_also_rejected",
          no_actor_v1["status"] == 401
          and str((no_actor_v1.get("body") or {}).get("detail", {}).get("error") or "") == "tenant_required",
          {"status": no_actor_v1["status"], "body": no_actor_v1.get("body")})

    # 正控：带上头就正常（说明拒绝是因为"没身份"，不是路由坏了）
    with_actor = ai_search(client, query, TENANT_C)
    check("T-02", "with_tenant_header_accepted",
          with_actor["status"] == 200,
          {"status": with_actor["status"]})


# ================================================================
# T-03 隔离不误伤：public 知识对任何合法 actor 仍可见
# ================================================================

def t03(client, seed: Seed, tenant_a: str, seed_info: dict) -> None:
    query = seed.query()
    seen: dict[str, Any] = {}
    ok = True
    for tenant in (tenant_a, TENANT_B, TENANT_C):
        r = ai_search(client, query, tenant)
        src = sources_of(r.get("body") or {})
        seen[tenant] = {"status": r["status"], "has_public": seed_info["public_source"] in src}
        ok = ok and r["status"] == 200 and seed_info["public_source"] in src
    check("T-03", "public_visible_to_every_actor", ok, seen)


# =====================================================
# T-04 后端：建任务写 engagement_id（归属/状态校验）
# =====================================================


def t04(backend: Backend, conn, engagement_a: int, engagement_foreign: int) -> None:
    # 1) 带 engagementId 建任务 → 视图与 DB 都要有值
    r = backend.post("/api/v1/tasks", {
        "target": f"http://127.0.0.1/tenant-e2e-{uuid.uuid4().hex[:8]}",
        "mode": "recon",
        "engagementId": engagement_a,
        "scope": {"e2e": "TENANT"},
    })
    body = r.json()
    task_id = str((body.get("data") or {}).get("taskId") or "")
    if task_id:
        CREATED_TASKS.append(task_id)
        try:
            backend.post(f"/api/v1/tasks/{task_id}/stop", {"reason": "tenant e2e done"})
        except Exception:  # noqa: BLE001 停不下来不影响断言
            pass
    view_value = (body.get("data") or {}).get("engagementId")
    check("T-04", "create_accepts_engagement_id",
          body.get("code") == 200 and str(view_value) == str(engagement_a),
          {"code": body.get("code"), "view_engagement_id": view_value, "expect": engagement_a})

    db_value = None
    if task_id:
        row = sql_one(conn, "SELECT engagement_id FROM task WHERE id=%s", (task_id,))
        db_value = None if row is None else row[0]
    check("T-04", "engagement_id_persisted",
          str(db_value) == str(engagement_a),
          {"db_engagement_id": db_value, "task": task_id})

    # 2) 不带 engagementId → 保持 NULL（= 公共任务）
    r2 = backend.post("/api/v1/tasks", {
        "target": f"http://127.0.0.1/tenant-e2e-public-{uuid.uuid4().hex[:8]}",
        "mode": "recon",
        "scope": {"e2e": "TENANT"},
    })
    body2 = r2.json()
    task_id2 = str((body2.get("data") or {}).get("taskId") or "")
    if task_id2:
        CREATED_TASKS.append(task_id2)
        try:
            backend.post(f"/api/v1/tasks/{task_id2}/stop", {"reason": "tenant e2e done"})
        except Exception:  # noqa: BLE001
            pass
    db_value2 = None
    if task_id2:
        row2 = sql_one(conn, "SELECT engagement_id FROM task WHERE id=%s", (task_id2,))
        db_value2 = None if row2 is None else row2[0]
    check("T-04", "no_engagement_keeps_null",
          body2.get("code") == 200 and db_value2 is None,
          {"code": body2.get("code"), "db_engagement_id": db_value2})

    # 3) 别人的交战：必须拒绝，且不能留下任务行
    before = sql_one(conn, "SELECT COUNT(*) FROM task")[0]
    r3 = backend.post("/api/v1/tasks", {
        "target": f"http://127.0.0.1/tenant-e2e-foreign-{uuid.uuid4().hex[:8]}",
        "mode": "recon",
        "engagementId": engagement_foreign,
        "scope": {"e2e": "TENANT"},
    })
    body3 = r3.json()
    leaked = str((body3.get("data") or {}).get("taskId") or "")
    if leaked:
        CREATED_TASKS.append(leaked)
    after = sql_one(conn, "SELECT COUNT(*) FROM task")[0]
    check("T-04", "foreign_engagement_rejected",
          body3.get("code") not in (200, None) and after == before,
          {"code": body3.get("code"), "message": str(body3.get("message") or "")[:120],
           "task_rows_before": before, "task_rows_after": after})


# =====================================================
# 夹具：交战行（本脚本自建自清）
# =====================================================


def _make_engagement(conn, user_id: int, tag: str, status: str = "active") -> int:
    start = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() - 3600))
    end = time.strftime("%Y-%m-%d %H:%M:%S", time.localtime(time.time() + 3600 * 6))
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO engagement (user_id, name, authorization_ref, roe, targets, exclusions,"
            " window_start, window_end, risk_profile, data_policy, status, create_time, update_time)"
            " VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,%s,NOW(3),NOW(3))",
            (user_id, f"TENANT-E2E-{tag}-{uuid.uuid4().hex[:6]}", f"AUTH-{tag}",
             "{}", "[]", "[]", start, end, "standard", "{}", status),
        )
        new_id = cur.lastrowid
        conn.commit()
    CREATED_ENGAGEMENTS.append(int(new_id))
    return int(new_id)


def _ensure_e2e_user(client, conn) -> int:
    """按需创建/取回 e2e_runner 的 id（新库上必须能自举，否则 TENANT 全红）。"""
    row = sql_one(conn, "SELECT id FROM user_account WHERE username=%s", (E2E_USERNAME,))
    if row:
        return int(row[0])
    try:
        captcha = client.get(f"{BACKEND_BASE}/api/captcha").json() or {}
        captcha_id = str(captcha.get("captchaId") or "")
        code = ""
        try:
            import redis  # noqa: PLC0415

            for db in range(0, 4):
                value = redis.Redis(
                    host=os.getenv("REDIS_HOST") or "redis", port=6379, db=db,
                    password=os.getenv("REDIS_PASSWORD", "local_redis_123"),
                    decode_responses=True, socket_timeout=3,
                ).get(f"captcha:{captcha_id}")
                if value:
                    code = str(value)
                    break
        except Exception:  # noqa: BLE001
            code = ""
        client.post(f"{BACKEND_BASE}/api/auth/register", json={
            "username": E2E_USERNAME, "password": E2E_PASSWORD,
            "captchaId": captcha_id, "captchaCode": code,
        })
    except Exception:  # noqa: BLE001 注册失败也别把整个 stage 抛掉，下面会给出可读失败
        pass
    # 关键：pymysql 默认 REPEATABLE READ，前面那次 SELECT 已经开了事务快照，
    # 后端刚插入的行在这个连接里看不见 —— 必须结束当前事务再查一次（2026-12-10 实测踩到）。
    try:
        conn.commit()
    except Exception:  # noqa: BLE001
        pass
    row = sql_one(conn, "SELECT id FROM user_account WHERE username=%s", (E2E_USERNAME,))
    if not row:
        raise RuntimeError(
            f"e2e user {E2E_USERNAME!r} missing and auto-register failed "
            "(check /api/auth/register + captcha)")
    return int(row[0])


def cleanup(conn) -> None:
    for task_id in CREATED_TASKS:
        for table, column in (
            ("task_report", "task_id"), ("task_tree", "task_id"), ("task_attempt", "task_id"),
            ("task_evidence", "task_id"), ("task_finding", "task_id"), ("task_event", "task_id"),
            ("task_transition", "task_id"), ("task_scope", "task_id"), ("task_context", "task_id"),
        ):
            try:
                sql_exec(conn, f"DELETE FROM {table} WHERE {column}=%s", (task_id,))
            except Exception:  # noqa: BLE001 老库可能没这张表
                pass
        sql_exec(conn, "DELETE FROM task WHERE id=%s", (task_id,))
    for engagement_id in CREATED_ENGAGEMENTS:
        try:
            sql_exec(conn, "DELETE FROM engagement WHERE id=%s", (engagement_id,))
        except Exception:  # noqa: BLE001
            pass


def main() -> int:
    parser = argparse.ArgumentParser(description="P14 tenant isolation acceptance (real stack)")
    parser.add_argument("--only", default="", help="run a single item, e.g. T-01")
    parser.add_argument("--keep", action="store_true", help="keep seeded rows/points for debugging")
    args = parser.parse_args()

    if not in_container():
        return reexec_in_container([a for a in sys.argv[1:]])

    only = (args.only or "").strip().upper()
    wanted = {only} if only else {"T-01", "T-02", "T-03", "T-04"}

    client = http()
    conn = mysql_conn()
    seed = Seed()
    tenant_a = ""

    try:
        # 2026-12-10：`e2e_runner` 这个专用账号在新库（down -v 之后）并不存在，
        # 旧脚本直接 sql_one(...)[0] 会 TypeError: 'NoneType' —— TENANT 4 条全红的真因。
        # 这里先按需注册（走后端 /api/auth/register，密码由后端 BCrypt 加密），再取 id。
        admin_id = _ensure_e2e_user(client, conn)
        engagement_a = _make_engagement(conn, admin_id, "A")
        engagement_foreign = _make_engagement(conn, 3, "FOREIGN")
        tenant_a = f"engagement:{engagement_a}"
        seed_info = seed.write(tenant_a)

        if "T-01" in wanted:
            t01(client, seed, tenant_a, seed_info)
        if "T-02" in wanted:
            t02(client, seed)
        if "T-03" in wanted:
            t03(client, seed, tenant_a, seed_info)
        if "T-04" in wanted:
            backend = Backend()
            backend.login(E2E_USERNAME, E2E_PASSWORD)
            check("T-04", "e2e_user_login", bool(backend.token), {"user": E2E_USERNAME})
            t04(backend, conn, engagement_a, engagement_foreign)
    finally:
        if not args.keep:
            cleanup(conn)
            seed.cleanup()
        try:
            task_rows = sql_one(conn, "SELECT COUNT(*) FROM task")[0]
        except Exception:  # noqa: BLE001
            task_rows = -1
        conn.close()
        if not args.keep:
            check(only or "T-00", "main_db_task_rows_zero", int(task_rows) == 0,
                  {"task_rows": task_rows})

    passed = sum(1 for r in RESULTS if r["ok"])
    failed = len(RESULTS) - passed
    print(f"TOTAL={len(RESULTS)} PASS={passed} FAIL={failed}", flush=True)
    print(f"FAIL={failed}", flush=True)
    return 0 if failed == 0 else 1


if __name__ == "__main__":
    sys.exit(main())
